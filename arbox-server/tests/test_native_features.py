"""No live bookings, messages, purchases or account credentials are used."""
import copy
import json
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from test_api import client, api_key
from app.arbox_client import ArboxClient, ArboxError
from app.native_features import friend, forward_notifications, notifications, offer_product, zero_price, official_portal, shop_products
from app.quota_planner import plan_quota


@pytest.fixture
def booking(client, monkeypatch):
    state = client.app.state
    state.syncer.box_id, state.syncer.location_id = 10, 20
    state.store.active_box_id = 10
    monkeypatch.setattr(state.syncer, 'ensure_identity', AsyncMock())
    product = {'id': 90, 'name': 'שלם על Movement', 'type': 'service', 'price': 0,
               'location_box_fk': 20}
    raw = {'id': 701, 'box_fk': 10, 'locations_box_fk': 20,
           'date': (date.today() + timedelta(days=3)).isoformat(), 'time': '18:30', 'end_time': '20:00',
           'coach': {'id': 7}, 'box_categories': {'id': 3, 'name': 'Movement', 'membership_types': [product]},
           'booking_option': 'insertScheduleUser', 'user_booked': None, 'user_in_standby': None}
    client.portal.call(state.store.upsert_sessions, [raw])
    read = AsyncMock(return_value=[raw])
    write = AsyncMock(return_value={**raw, 'booking_option': 'cancelScheduleUser', 'user_booked': 123})
    monkeypatch.setattr(state.client, 'schedule_between', read)
    monkeypatch.setattr(state.client, 'book_single_class', write)
    return SimpleNamespace(state=state, raw=raw, product=product, read=read, write=write,
                           headers={'X-Api-Key': api_key(client), 'X-Arbox-Studio-Id': '10'})


def preview(client, booking):
    response = client.get('/api/schedule/701/registration-options', headers=booking.headers)
    assert response.status_code == 200, response.text
    return response.json()['options'][0]['token']


def test_free_service_is_a_separate_option_and_receipt_does_not_debit_memberships(client, booking):
    token = preview(client, booking)
    booking.read.assert_awaited_once_with(10, 20, booking.raw['date'], booking.raw['date'])
    booking.write.assert_not_awaited()
    response = client.post('/api/schedule/701/single-class', headers=booking.headers, json={'token': token})
    assert response.status_code == 200, response.text
    assert response.json()['entry_cost'] == 0
    assert 'raw_json' not in response.json()['session']
    assert response.json()['calendar_url'] == '/api/calendar/event/701.ics'
    assert response.json()['session']['membership_user_id'] is None  # product id is not a user's card
    booking.write.assert_awaited_once_with(701, booking.product, 10)
    # A normal sync of the SAME booking retains the receipt.
    synced = {**booking.raw, 'user_booked': 123, 'booking_option': 'cancelScheduleUser'}
    client.portal.call(booking.state.store.upsert_sessions, [synced])
    assert client.portal.call(booking.state.store.get_session, 701)['entry_cost'] == 0
    # A later booking of this occurrence must never inherit the old zero cost.
    client.portal.call(booking.state.store.upsert_sessions, [{**synced, 'user_booked': 456}])
    assert client.portal.call(booking.state.store.get_session, 701)['entry_cost'] is None


@pytest.mark.parametrize('change', ['price', 'location', 'category', 'coach', 'duration', 'already_booked', 'product_name'])
def test_changed_offer_cannot_submit_any_purchase(client, booking, change):
    token = preview(client, booking)
    if change == 'price': booking.product['price'] = '0.01'
    elif change == 'location': booking.raw['locations_box_fk'] = 21
    elif change == 'category': booking.raw['box_categories']['id'] = 4
    elif change == 'coach': booking.raw['coach'] = {'id': 8}
    elif change == 'duration': booking.raw['end_time'] = '20:30'
    elif change == 'already_booked': booking.raw['user_booked'] = 999
    else: booking.product['name'] = 'Changed product'
    response = client.post('/api/schedule/701/single-class', headers=booking.headers, json={'token': token})
    assert response.status_code == 409
    booking.write.assert_not_awaited()


def test_preview_and_confirmation_are_authenticated_studio_bound_and_one_shot(client, booking):
    assert client.get('/api/schedule/701/registration-options').status_code == 401
    token = preview(client, booking)
    assert client.post('/api/schedule/701/single-class', json={'token': token}).status_code == 401
    wrong = {**booking.headers, 'X-Arbox-Studio-Id': '99'}
    assert client.post('/api/schedule/701/single-class', headers=wrong, json={'token': token}).status_code == 409
    for expected in (200, 409):
        assert client.post('/api/schedule/701/single-class', headers=booking.headers,
                           json={'token': token}).status_code == expected
    assert booking.write.await_count == 1


@pytest.mark.parametrize('uncertain', [ArboxError('timeout', transient=True), {'id': 701}])
def test_uncertain_write_survives_a_new_preview_and_cannot_be_retried(client, booking, uncertain):
    token = preview(client, booking)
    if isinstance(uncertain, Exception): booking.write.side_effect = uncertain
    else: booking.write.return_value = uncertain
    response = client.post('/api/schedule/701/single-class', headers=booking.headers, json={'token': token})
    assert response.status_code in (409, 502)
    another = preview(client, booking)
    assert client.post('/api/schedule/701/single-class', headers=booking.headers,
                       json={'token': another}).status_code == 409
    assert booking.write.await_count == 1
    key = booking.state.rules_engine.membership_policy.key(0) + ':uncertain'
    assert '701' in client.portal.call(booking.state.store.get_meta, key)


def test_expired_preview_cannot_write(client, booking):
    token = preview(client, booking)
    prompt = client.portal.call(booking.state.store.peek_prompt, token)
    payload = json.loads(prompt['payload']); payload['at'] -= 181
    client.portal.call(booking.state.store.add_prompt, token, 701, 'single_class_offer', False, None, None, json.dumps(payload))
    assert client.post('/api/schedule/701/single-class', headers=booking.headers,
                       json={'token': token}).status_code == 409
    booking.write.assert_not_awaited()


@pytest.mark.parametrize('value', [None, '', True, False, 'NaN', 'Infinity', '-1', '0.01', {}, []])
def test_only_an_explicit_numeric_zero_is_free(value):
    assert not zero_price(value)


def test_zero_price_does_not_create_an_offer_without_an_exact_service_and_location():
    product = {'id': 90, 'type': 'service', 'price': 0, 'location_box_fk': 20}
    row = {'booking_option': 'insertScheduleUser', 'box_categories': {'price': 0}}
    assert offer_product(row, 20) is None
    row['box_categories']['membership_types'] = [product]
    assert offer_product(row, 20) == product
    assert offer_product(row, 21) is None
    row['box_categories']['membership_types'].append(copy.deepcopy(product))
    assert offer_product(row, 20) is None


@pytest.mark.asyncio
async def test_native_free_payload_uses_the_service_id_and_separate_purchase_extras(tmp_path):
    api = ArboxClient(str(tmp_path))
    api._request = AsyncMock(return_value={'data': {'id': 701, 'user_booked': 123}})
    product = {'id': 90, 'type': 'service', 'price': '0.00', 'location_box_fk': 20}
    await api.book_single_class(701, product, 10)
    method, path, payload = api._request.call_args.args
    assert (method, path) == ('POST', '/api/v2/scheduleUser/insert')
    assert payload == {'schedule_id': 701, 'membership_user_id': 90,
        'extras': {'spot': None, 'invited_by': None, 'payForSlot': True, 'purchaseData': {
            'boxes_id': 10, 'payment_object': {'payment_details': {}, 'payLater': True},
            'cart': [{**product, 'quantity': 1}]}}}
    api._request.reset_mock()
    with pytest.raises(ValueError): await api.book_single_class(701, {**product, 'price': 1}, 10)
    api._request.assert_not_awaited()


def test_free_receipt_is_counted_as_a_workout_without_using_or_blocking_a_card():
    from test_membership_policy import member, plan
    card = member(10, [1], quota=1, card=True)
    free = plan(1, commitment='used', membership_user_id=None, entry_cost=0)
    quota = plan_quota([card], [free], [plan(2)], '2026-09')
    assert quota['plan_allocations'] == {'2': 10}
    assert quota['unattributed_sessions'] == []
    assert quota['memberships'][0]['used'] == 0
    assert quota['without_entry'] == 1
    assert quota['used'] == 1


def test_friend_projection_preserves_pending_direction_and_limits_exposed_data():
    row = {'id': 42, 'full_name': '<script>name</script>', 'email': 'private@example.test',
           'our_relation': {'status': 0, 'my_request': True}}
    projected = friend(row)
    assert projected['actions'] == ['abortFriendRequest']
    assert 'email' not in projected
    assert friend({**row, 'our_relation': {'status': 0, 'my_request': False}})['actions'] == ['approveFriend']
    assert friend({**row, 'our_relation': {'status': 1}})['actions'] == ['removeFriend']
    assert friend({'id': 42})['actions'] == ['addFriend']
    assert friend({'user': {'id': 42}}, existing=True)['actions'] == []
    assert friend({**row, 'our_relation': {'status': 0}})['actions'] == []


def test_profile_friend_connection_derives_direction_from_the_current_account():
    row = {'id': 5, 'user': {'id': 42, 'full_name': 'Test'}, 'status': 0,
           'users_id': 17, 'friend_users_id': 42}
    assert friend(row, existing=True, current_user_id=17)['actions'] == ['abortFriendRequest']
    assert friend(row, existing=True, current_user_id=42)['actions'] == ['approveFriend']
    assert friend(row, existing=True, current_user_id=99)['actions'] == []
    assert friend({**row, 'status': 1}, existing=True, current_user_id=42)['actions'] == ['removeFriend']


def test_community_routes_are_keyed_and_use_the_selected_studio(client, booking, monkeypatch):
    api = booking.state.client
    monkeypatch.setattr(api, 'search_friends', AsyncMock(return_value=[{'id': 42, 'full_name': 'Test'}]))
    monkeypatch.setattr(api, 'friend_connections', AsyncMock(return_value=[]))
    monkeypatch.setattr(api, 'friend_relations', AsyncMock(return_value=[{'id':42,'full_name':'Test','our_relation':None}]))
    monkeypatch.setattr(api, 'friend_action', AsyncMock(return_value={'data': {'status': 0}}))
    monkeypatch.setattr(api, 'notification_center', AsyncMock(return_value={'data': []}))
    monkeypatch.setattr(api, 'shop', AsyncMock(return_value={'session': [{'id': 8, 'name': 'Card', 'price': 100}]}))
    monkeypatch.setattr(api, 'studio_locations', AsyncMock(return_value=[]))
    for path in ('friends', 'notifications', 'shop'):
        assert client.get('/api/community/' + path).status_code == 401
        assert client.get('/api/community/' + path + ('?query=Test' if path == 'friends' else ''),
                          headers=booking.headers).status_code == 200
    api.shop.assert_awaited_once_with(10, 20)
    assert client.post('/api/community/friends/42', headers=booking.headers,
                       json={'action': 'addFriend'}).status_code == 200
    api.friend_action.assert_awaited_once_with(42, 'addFriend')
    assert client.post('/api/community/friends/42', headers=booking.headers,
                       json={'action': 'sendMessage'}).status_code == 422
    assert api.friend_action.await_count == 1


def test_friend_list_uses_selected_client_not_sanitized_discovery_profile(client, booking, monkeypatch):
    api = booking.state.client
    monkeypatch.setattr(api, 'friend_connections', AsyncMock(return_value=[
        {'status': 1, 'user': {'id': 42, 'full_name': 'Test friend'}}]))
    monkeypatch.setattr(api, 'profile', AsyncMock(return_value={'users_boxes': []}))
    monkeypatch.setattr(api, 'notification_center', AsyncMock(return_value={'data':[]}))
    monkeypatch.setattr(api, 'friend_relations', AsyncMock(return_value=[{'id':42,'full_name':'Test friend','our_relation':{'status':1}}]))
    result = client.get('/api/community/friends', headers=booking.headers)
    assert result.status_code == 200
    assert result.json()['friends'][0]['id'] == 42
    api.friend_connections.assert_awaited_once()
    api.profile.assert_not_awaited()


def test_real_studio_message_forward_is_verified_and_never_sent_twice(client, booking, monkeypatch):
    booking.state.settings.update({'upstream_notifications_enabled': True})
    center = AsyncMock(return_value={'data': [{'id': 42, 'action': 'boxMessage', 'box_fk': 10,
        'message': 'Real studio update', 'created_at': '2026-12-10T12:00:00Z'}]})
    monkeypatch.setattr(booking.state.client, 'notification_center', center)
    send = AsyncMock(return_value=True); monkeypatch.setattr(booking.state.notifier, 'send', send)
    path = '/api/community/notifications/42/forward'
    assert client.post(path).status_code == 401
    first = client.post(path, headers=booking.headers)
    assert first.status_code == 200 and first.json()['state'] == 'submitted'
    second = client.post(path, headers=booking.headers)
    assert second.status_code == 200 and second.json()['state'] == 'duplicate'
    send.assert_awaited_once()
    assert 'Real studio update' in send.call_args.args[0]
    assert '2026-12-10' in send.call_args.args[0]
    center.return_value['data'][0]['box_fk'] = 11
    assert client.post(path, headers=booking.headers).status_code == 404
    center.return_value['data'][0]['box_fk'] = 10
    center.return_value['data'][0]['removed'] = 1
    assert client.post(path, headers=booking.headers).status_code == 404
    booking.state.settings.update({'upstream_notifications_enabled': False})
    assert client.post(path, headers=booking.headers).status_code == 409
    assert send.await_count == 1


@pytest.mark.asyncio
async def test_notification_bridge_is_opt_in_seeds_without_flood_and_deduplicates(tmp_path):
    from app.settings import Settings
    from app.store import Store
    store = Store(str(tmp_path / 'inbox.db')); await store.open()
    try:
        settings = Settings(str(tmp_path))
        center = AsyncMock(return_value={'friendRequest': [{'id': n} for n in range(601)]})
        e = SimpleNamespace(settings=settings, store=store,
            syncer=SimpleNamespace(box_id=10,location_id=20),
            client=SimpleNamespace(user_id=1, email='test@example.test', whitelabel='Moveom', notification_center=center),
            notifier=SimpleNamespace(send=AsyncMock(return_value=True)))
        await forward_notifications(e); center.assert_not_awaited()
        settings.update({'upstream_notifications_enabled': True})
        await forward_notifications(e); e.notifier.send.assert_not_awaited()
        center.return_value['friendRequest'].append({'id': 999, 'message': 'New'})
        await forward_notifications(e); await forward_notifications(e)
        e.notifier.send.assert_awaited_once_with('🔔 בקשת חברות\nNew', kind='studio')
        center.return_value['boxMessage'] = [{'id': 888, 'message': 'Already archived separately'}]
        await forward_notifications(e)
        await forward_notifications(e)
        assert e.notifier.send.await_count == 2
    finally:
        await store.close()


def test_notification_projection_does_not_expose_account_tokens_or_invent_read_state():
    projected = notifications({'friendRequest': [{'id': 42, 'token': 'secret'}], 'count': 1})
    assert projected == [{'id': '42', 'kind': 'friendRequest', 'title': 'בקשת חברות',
                          'message': '', 'created_at': None, 'has_read': None}]


def test_live_inbox_wrapper_flags_and_deleted_rows():
    rows = notifications({'data': [
        {'id': 1, 'action': 'friendRequest', 'has_read': 0, 'removed': 0},
        {'id': 2, 'action': 'boxMessage', 'has_read': 1},
        {'id': 3, 'action': 'boxMessage', 'removed': 1},
        {'id': 4, 'action': 'boxMessage', 'deleted_at': '2026-12-01'},
        {'id': 5, 'action': 'boxMessage', 'feeds_deleted_at': '2026-12-01'},
        {'id': 6, 'action': 'friendRequest', 'has_read': '1'},
    ]})
    assert [(r['id'], r['kind'], r['has_read']) for r in rows] == [
        ('1', 'friendRequest', False), ('2', 'boxMessage', True),
        ('5', 'boxMessage', None), ('6', 'friendRequest', None)]


def test_official_shop_handoff_requires_returned_studio_and_location_and_cannot_leak_credentials():
    data = [{'id': 10, 'external_url_id': 'test-studio', 'locations_box': [{'id': 20}]}]
    assert official_portal(data, 10, 20, 'Acro by Joe') == (
        'https://test-studio.web.arboxapp.com/membership?lang=he&whitelabel=Acro+by+Joe&location=20')
    data[0]['external_url_id'] = 'MixedCase123'
    assert official_portal(data, 10, 20, 'Moveom').startswith('https://mixedcase123.web.arboxapp.com/membership?')
    assert official_portal(data, 10, 21, 'Moveom') is None
    assert official_portal(data, 11, 20, 'Moveom') is None
    for slug in ['evil.example/path', '../secret', 'x@evil.example', 'x.web.arboxapp.com', '']:
        data[0]['external_url_id'] = slug
        assert official_portal(data, 10, 20, 'Moveom') is None


def test_catalog_preserves_variants_and_terms_without_inventing_eligibility():
    common = {'box_fk': 10, 'location_box_fk': 20, 'active': 1, 'price': 100}
    rows = shop_products({
        'plan': [{**common, 'id': 1, 'name': 'Solo', 'is_recurring_payment': 1,
                  'limitations': [{'header': 'Frequency Limitations', 'values': ['Up to 4 sessions per month'], 'secret': 'omit'}]},
                 {**common, 'id': 2, 'name': 'Couple', 'is_recurring_payment': 0}],
        'trial': [{**common, 'id': 3, 'name': 'Trial for two', 'limitations': []}],
        'regular': [{**common, 'id': 4, 'name': 'Selected class'}],
        'item': [{**common, 'id': 5, 'box_fk': 11}, {**common, 'id': 6, 'location_box_fk': 21},
                 {**common, 'id': 7, 'active': 0}, {**common, 'id': 8, 'deleted_at': '2026-12-01'}],
    }, 10, 20)
    assert [r['id'] for r in rows] == [1, 2, 3, 4]
    assert [r['recurring'] for r in rows] == [True, False, None, None]
    assert [r['requires_class_selection'] for r in rows] == [False, False, True, True]
    assert rows[0]['limitations'] == [{'header': 'Frequency Limitations', 'values': ['Up to 4 sessions per month']}]
    assert rows[2]['limitations'] == []


def test_catalog_detail_is_allowlisted_to_selected_studio(client, booking, monkeypatch):
    api = booking.state.client
    product = {'id': 8, 'box_fk': 10, 'location_box_fk': 20, 'name': 'Card', 'price': 100}
    monkeypatch.setattr(api, 'shop', AsyncMock(return_value={'session': [product]}))
    monkeypatch.setattr(api, 'membership_details', AsyncMock(return_value={**product,
        'limitations': [{'header': 'Classes', 'values': ['Test class']}]}))
    monkeypatch.setattr(api, 'studio_locations', AsyncMock(return_value=[{
        'id': 10, 'external_url_id': 'TestStudio', 'locations_box': [{'id': 20}]}]))
    assert client.get('/api/community/shop/8').status_code == 401
    result = client.get('/api/community/shop', headers=booking.headers).json()
    assert '/membership?' in result['portal_url']
    assert '/shop?' in result['product_portal_url']
    result = client.get('/api/community/shop/8', headers=booking.headers)
    assert result.status_code == 200
    assert result.json()['item']['limitations'][0]['values'] == ['Test class']
    api.membership_details.assert_awaited_once_with(8, 20)
    assert client.get('/api/community/shop/9', headers=booking.headers).status_code == 404
    assert api.membership_details.await_count == 1
    api.membership_details.return_value = {**product, 'location_box_fk': 21}
    assert client.get('/api/community/shop/8', headers=booking.headers).status_code == 409
    api.membership_details.return_value = {**product, 'active': 0}
    assert client.get('/api/community/shop/8', headers=booking.headers).status_code == 409


def test_rejected_settings_patch_cannot_enable_notification_delivery(client):
    settings = client.app.state.settings
    with pytest.raises(ValueError):
        settings.update({'upstream_notifications_enabled': True, 'notify': {'order': ['unknown']}})
    assert settings.upstream_notifications_enabled is False


def test_free_late_cancellation_does_not_become_a_card_charge_after_sync(client, booking):
    token = preview(client, booking)
    assert client.post('/api/schedule/701/single-class', headers=booking.headers, json={'token': token}).status_code == 200
    store = booking.state.store
    async def cancel_and_sync():
        await store.set_training_outcome(701, 'cancelled_late', 'cancellation', booking_id=123, counts_entry=False)
        await store.upsert_sessions([{**booking.raw, 'user_booked': None}])
        return await store.quota_commitments('0001-01-01', '9999-12-31', '9999-01-01 00:00')
    rows = client.portal.call(cancel_and_sync)
    assert rows[0]['entry_cost'] == 0


@pytest.mark.parametrize('outcome', ['attended', 'external_late'])
def test_free_booking_receipt_survives_missing_booking_in_later_sync(client, booking, outcome):
    token = preview(client, booking)
    assert client.post('/api/schedule/701/single-class', headers=booking.headers, json={'token': token}).status_code == 200
    store = booking.state.store
    async def reconcile():
        if outcome == 'attended':
            await store.set_training_outcome(701, 'attended', 'attendance')
        await store.upsert_sessions([{**booking.raw, 'user_booked': None}])
        if outcome == 'external_late':
            await store.record_external_cancellation(701, 123, confirmed_late=True)
        return await store.quota_commitments('0001-01-01', '9999-12-31', '9999-01-01 00:00')
    rows = client.portal.call(reconcile)
    assert rows[0]['entry_cost'] == 0
    assert rows[0]['commitment'] == 'used'
