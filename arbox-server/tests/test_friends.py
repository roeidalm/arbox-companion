import copy
from unittest.mock import AsyncMock
import pytest
from test_native_features import client, booking
from app import friends
from app.arbox_client import ArboxError
from app.standby_policy import scope


def person(uid, status=1, mine=False):
    return {'id':uid,'first_name':'Friend '+str(uid),'last_name_shorten':'F.',
            'our_relation':{'status':status,'my_request':mine},'is_user':True}


@pytest.fixture
def feed(client,booking,monkeypatch):
    s=booking.state
    people={42:person(42),43:person(43,0),44:person(44,0,True),45:{**person(45),'our_relation':None}}
    monkeypatch.setattr(s.client,'friend_connections',AsyncMock(return_value=[{'status':1,'user':person(42)}]))
    monkeypatch.setattr(s.client,'notification_center',AsyncMock(return_value={'data':[
        {'action':'friendRequest','friend_user':{'id':43}},
        {'action':'friendRequest','friend_user':{'id':45}}]}))
    lookup=AsyncMock(side_effect=lambda ids:[copy.deepcopy(people[i]) for i in ids if i in people])
    monkeypatch.setattr(s.client,'friend_relations',lookup)
    monkeypatch.setattr(s.client,'search_friends',AsyncMock(return_value=[{'id':42,'first_name':'Friend 42','is_user':True},
        {'id':45,'first_name':'Friend 45','is_user':True}]))
    write=AsyncMock(return_value={'data':True});monkeypatch.setattr(s.client,'friend_action',write)
    send=AsyncMock(return_value=True);monkeypatch.setattr(s.rules_engine.notifier,'send',send)
    return s,people,lookup,write,send


def test_pending_request_missing_from_profile_is_resolved_from_native_inbox_and_historical_requests_are_not_pending(client,booking,feed):
    s,people,lookup,*_=feed
    data=client.get('/api/community/friends',headers=booking.headers).json()
    assert {r['id']:r['status'] for r in data['friends']}=={42:'friends',43:'received'}
    pending=next(r for r in data['friends'] if r['id']==43)
    assert pending['actions']==['approveFriend'] and pending['name']=='Friend 43 F.'
    assert data['preferences']['notify_shared_classes'] is True
    assert 'email' not in str(data)


def test_search_resolves_existing_relationship_and_does_not_offer_a_duplicate_request(client,booking,feed):
    data=client.get('/api/community/friends?query=Friend',headers=booking.headers).json()
    assert {r['id']:r['actions'] for r in data['friends']}=={42:['removeFriend'],45:['addFriend']}


def test_stale_or_wrong_direction_actions_are_rejected_and_sent_requests_remain_manageable(client,booking,feed):
    s,people,lookup,write,_=feed
    for uid,action in [(42,'addFriend'),(43,'abortFriendRequest'),(45,'approveFriend')]:
        assert client.post(f'/api/community/friends/{uid}',headers=booking.headers,json={'action':action}).status_code==409
    write.assert_not_awaited()
    assert client.post('/api/community/friends/45',headers=booking.headers,json={'action':'addFriend'}).status_code==200
    people[45]=person(45,0,True)
    data=client.get('/api/community/friends',headers=booking.headers).json()
    assert next(r for r in data['friends'] if r['id']==45)['actions']==['abortFriendRequest']
    assert client.post('/api/community/friends/43',headers=booking.headers,json={'action':'approveFriend'}).status_code==200
    assert write.await_count==2


def observe(client,feed,row):
    s,*_=feed
    return client.portal.call(friends.observe,s.rules_engine,[row])


def test_shared_class_notification_is_seeded_once_and_deduplicated_across_restart_and_rejoining(client,booking,feed):
    s,people,lookup,write,send=feed
    row={**booking.raw,'user_booked':77,'registered':1,'booked_users':[{'id':99,'full_name':'Me'}]}
    observe(client,feed,row);send.assert_not_awaited()
    row['booked_users']=[{'id':42,'full_name':'Friend 42','schedule_user_id':777,'is_user':True}]
    observe(client,feed,row);assert send.await_count==1
    assert 'Friend 42' in send.call_args.args[0] and send.call_args.kwargs['kind']=='studio'
    observe(client,feed,row);assert send.await_count==1
    s.rules_engine._friend_catalog={}
    observe(client,feed,{**row,'booked_users':[{'id':99,'full_name':'Me'}]})
    observe(client,feed,row);assert send.await_count==1
    write.assert_not_awaited();booking.write.assert_not_awaited()


def test_unbooked_classes_are_marked_without_notifications_pending_contacts_never_count_and_private_rosters_never_count(client,booking,feed):
    s,people,lookup,write,send=feed
    row={**booking.raw,'registered':2,'booked_users':[{'id':42,'full_name':'Friend'},{'id':43,'full_name':'Pending'}]}
    observe(client,feed,row)
    client.portal.call(s.store.upsert_sessions,[row])
    rows=client.portal.call(s.store.get_sessions)
    client.portal.call(friends.annotate,s.rules_engine,rows)
    assert rows[0]['friends']['count']==1 and rows[0]['friends']['together'] is False
    send.assert_not_awaited()
    private={**row,'disable_pages_app':[{'area':'schedule','section_name':'whoIsBooked'}]}
    observe(client,feed,private)
    rows=client.portal.call(s.store.get_sessions);client.portal.call(friends.annotate,s.rules_engine,rows)
    assert 'friends' not in rows[0]
    observe(client,feed,{**row,'user_booked':77});send.assert_not_awaited()


def test_presence_does_not_cross_accounts_studios_occurrence_changes_or_stale_snapshots(client,booking,feed,monkeypatch):
    s,*_=feed;row={**booking.raw,'registered':1,'booked_users':[{'id':42,'full_name':'Friend'}]}
    observe(client,feed,row);client.portal.call(s.store.upsert_sessions,[row])
    for change in ['stale','occurrence','account']:
        rows=client.portal.call(s.store.get_sessions)
        if change=='stale':
            saved=client.portal.call(s.store.get_meta,'friend_presence:'+scope(s.rules_engine))
            saved['sessions']['701']['at']=0;client.portal.call(s.store.set_meta,'friend_presence:'+scope(s.rules_engine),saved)
        elif change=='occurrence':rows[0]['start_time']='19:00'
        else:monkeypatch.setattr(s.client.legacy,'user_id',999)
        client.portal.call(friends.annotate,s.rules_engine,rows)
        assert 'friends' not in rows[0]


def test_preferences_require_owner_actions_and_correct_studio_and_disable_delivery(client,booking,feed):
    s,*_,send=feed;path='/api/community/friends/preferences'
    assert client.put(path,json={'notify_shared_classes':False}).status_code==401
    assert client.put(path,headers={**booking.headers,'X-Arbox-Studio-Id':'11'},json={'notify_shared_classes':False}).status_code==409
    assert client.put(path,headers=booking.headers,json={'notify_shared_classes':'yes'}).status_code==422
    assert client.put(path,headers=booking.headers,json={'notify_shared_classes':False}).status_code==200
    row={**booking.raw,'user_booked':77,'registered':1,'booked_users':[{'id':99,'full_name':'Me'}]};observe(client,feed,row)
    observe(client,feed,{**row,'booked_users':[{'id':42,'full_name':'Friend'}]});send.assert_not_awaited()


def test_roster_identity_uses_person_ids_and_never_booking_ids_or_lead_ids():
    from app.attendees import roster
    data=roster({'registered':2,'schedule_user':[{'id':9999,'user_fk':42,'full_name':'Member'},
        {'id':43,'full_name':'Unknown'}]})
    assert data['attendees'][0]['user_id']==42 and 'user_id' not in data['attendees'][1]
    assert 'user_id' not in roster({'registered':1,'booked_users':[{'id':44,'full_name':'Lead','is_user':False}]})['attendees'][0]


def test_uncertain_friend_request_is_not_retried_and_remains_discoverable(client,booking,feed):
    s,people,lookup,write,_=feed
    async def uncertain(*_):
        people[45]=person(45,0,True)
        raise ArboxError('private transport detail')
    write.side_effect=uncertain
    response=client.post('/api/community/friends/45',headers=booking.headers,json={'action':'addFriend'})
    assert response.status_code==502 and 'private transport detail' not in response.text
    data=client.get('/api/community/friends',headers=booking.headers).json()
    assert next(r for r in data['friends'] if r['id']==45)['status']=='sent'
    assert write.await_count==1


def test_friend_presence_is_only_returned_to_authenticated_schedule_reads(client,booking,feed):
    row={**booking.raw,'registered':1,'booked_users':[{'id':42,'full_name':'Friend'}]}
    observe(client,feed,row)
    authenticated=client.get('/api/schedule',headers=booking.headers)
    assert authenticated.status_code==200 and authenticated.json()['sessions'][0]['friends']['count']==1
    anonymous=client.get('/api/schedule')
    assert anonymous.status_code==200 and 'friends' not in anonymous.json()['sessions'][0]
