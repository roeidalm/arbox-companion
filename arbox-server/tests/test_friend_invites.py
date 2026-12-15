"""No live invitations, messages, registrations or friendship writes."""
from unittest.mock import AsyncMock
import pytest

from test_native_features import client, booking
from test_friends import feed
from app.arbox_client import ArboxClient, ArboxError

PATH='/api/schedule/701/friend-invites'


@pytest.fixture
def invitations(client,booking,feed,monkeypatch):
    s,*_=feed
    booking.raw.update(registered=0,booked_users=[])
    write=AsyncMock(return_value='OK');monkeypatch.setattr(s.client,'invite_friend',write)
    return write


def preview(client,booking):
    response=client.get(PATH,headers=booking.headers)
    assert response.status_code==200,response.text
    return response.json()


def submit(client,booking,token,uid=42):
    return client.post(PATH,headers=booking.headers,json={'friend_user_id':uid,'occurrence_token':token})


@pytest.mark.parametrize('ack',['OK',None,{'data':'OK'}])
def test_exact_selected_friend_gets_one_native_invitation_and_no_registration(client,booking,feed,invitations,ack):
    s,_,_,friend_write,notify=feed
    data=preview(client,booking)
    assert [r['id'] for r in data['friends']]==[42]  # Pending contacts and unrelated search hits are excluded.
    assert data['friends'][0]['can_invite'] is True
    invitations.assert_not_awaited()
    invitations.return_value=ack
    result=submit(client,booking,data['occurrence_token'])
    assert result.status_code==200 and result.json()['state']=='sent'
    invitations.assert_awaited_once_with(701,42)
    booking.write.assert_not_awaited();friend_write.assert_not_awaited();notify.assert_not_awaited()
    assert preview(client,booking)['friends'][0]['invite_state']=='sent'
    client.portal.call(s.store.close);client.portal.call(s.store.open)
    result=submit(client,booking,data['occurrence_token'])
    assert result.json()['duplicate'] is True and result.json()['state']=='sent'
    assert invitations.await_count==1


@pytest.mark.parametrize('failure',[ArboxError('private provider detail',transient=True),{'error':'rejected'},{'statusCode':500,'data':None},False,{},'unexpected'])
def test_uncertain_or_unknown_response_never_claims_delivery_or_sends_again(client,booking,feed,invitations,failure):
    data=preview(client,booking)
    if isinstance(failure,Exception):invitations.side_effect=failure
    else:invitations.return_value=failure
    result=submit(client,booking,data['occurrence_token'])
    assert result.status_code==200 and result.json()['state']=='unconfirmed'
    assert 'private provider detail' not in result.text
    row=preview(client,booking)['friends'][0]
    assert row['invite_state']=='unconfirmed' and row['can_invite'] is False
    assert submit(client,booking,data['occurrence_token']).json()['duplicate'] is True
    assert invitations.await_count==1


def test_booked_friends_are_disabled_and_hidden_rosters_do_not_reveal_attendance(client,booking,feed,invitations):
    booking.raw.update(registered=1,booked_users=[{'id':42,'full_name':'Native friend','is_user':True}])
    data=preview(client,booking)
    assert data['friends'][0]['invite_state']=='booked' and data['friends'][0]['can_invite'] is False
    assert submit(client,booking,data['occurrence_token']).status_code==409
    invitations.assert_not_awaited()
    booking.raw['disable_pages_app']=[{'area':'schedule','section_name':'whoIsBooked'}]
    data=preview(client,booking)
    assert data['roster_status']=='hidden' and data['friends'][0]['invite_state']=='ready'


def test_names_use_personal_nicknames_and_refresh_relationship_before_sending(client,booking,feed,invitations):
    s,people,*_=feed
    assert client.put('/api/community/friends/42/nickname',headers=booking.headers,json={'nickname':'גל'}).status_code==200
    data=preview(client,booking)
    assert data['friends'][0]['name']=='גל' and data['friends'][0]['original_name']=='Friend 42 F.'
    people[42]['our_relation']=None;s.client.friend_connections.return_value=[]
    assert submit(client,booking,data['occurrence_token']).status_code==409
    invitations.assert_not_awaited()


@pytest.mark.parametrize('change',['time','coach','category','location','id','past','private'])
def test_changed_past_or_unsupported_classes_cannot_send(client,booking,feed,invitations,change):
    data=preview(client,booking)
    if change=='time':booking.raw['time']='19:30'
    elif change=='coach':booking.raw['coach']={'id':8}
    elif change=='category':booking.raw['box_categories']['id']=4
    elif change=='location':booking.raw['locations_box_fk']=21
    elif change=='id':booking.raw['id']=702
    elif change=='past':
        from datetime import date,timedelta
        booking.raw['date']=(date.today()-timedelta(days=1)).isoformat()
    else:booking.raw['box_categories']['type']=2
    assert submit(client,booking,data['occurrence_token']).status_code==409
    invitations.assert_not_awaited()


def test_owner_studio_body_and_exact_friend_are_required(client,booking,feed,invitations):
    data=preview(client,booking);body={'friend_user_id':42,'occurrence_token':data['occurrence_token']}
    assert client.get(PATH).status_code==401
    assert client.post(PATH,json=body).status_code==401
    wrong={**booking.headers,'X-Arbox-Studio-Id':'11'}
    assert client.get(PATH,headers=wrong).status_code==409
    assert client.post(PATH,headers=wrong,json=body).status_code==409
    for patch in [{'friend_user_id':True},{'friend_user_id':'42'},{'friend_user_id':0},{'occurrence_token':'invalid'}]:
        assert client.post(PATH,headers=booking.headers,json={**body,**patch}).status_code==422
    for uid in (43,45,999):assert submit(client,booking,data['occurrence_token'],uid).status_code==409
    assert submit(client,booking,'a'*32).status_code==409
    invitations.assert_not_awaited()


@pytest.mark.asyncio
async def test_native_transport_uses_the_recovered_payload_without_booking_fields():
    api=ArboxClient('/unused');api._request=AsyncMock(return_value='OK')
    assert await api.invite_friend(701,42)=='OK'
    api._request.assert_awaited_once_with('POST','/api/v2/userToUser/schedule/invite',{'schedule_id':701,'friend_users_id':42})
