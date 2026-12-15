"""Synthetic allocations only: no real bookings or provider messages."""
import asyncio
import copy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from zoneinfo import ZoneInfo

import pytest

from app import standby_policy as policy
from app.arbox_client import ArboxClient, ArboxError
from app.rules import RulesEngine
from app.settings import Settings
from app.store import Store
from test_api import client, api_key


@pytest.fixture
async def offer_engine(tmp_path, monkeypatch):
    store = Store(str(tmp_path / 'waiting.db')); await store.open(); store.active_box_id = 10
    moment = datetime(2026, 12, 12, 12, tzinfo=timezone.utc)  # 14:00 Jerusalem
    monkeypatch.setattr(policy, 'now', lambda: moment)
    raw = {'id': 701, 'box_fk': 10, 'locations_box_fk': 20, 'date': '2026-12-12',
           'time': '18:00:00', 'end_time': '19:15:00', 'coach': {'id': 7},
           'box_categories': {'id': 3, 'name': 'Movement'}, 'user_booked': None,
           'user_in_standby': 99, 'schedule_stand_by': [
               {'id': 5, 'schedule_standby_id': 88, 'standby_state': 2, 'time_to_approval': '2026-12-12T18:00:00+02:00'},
               {'id': 7, 'schedule_standby_id': 99, 'standby_state': 2, 'time_to_approval': '2026-12-12T14:10:00+02:00'}]}
    await store.upsert_sessions([raw], box_id=10)
    client = SimpleNamespace(user_id=7, email='member@example.test', whitelabel='Moveom',
        schedule_between=AsyncMock(side_effect=lambda *a: [copy.deepcopy(raw)]),
        approve_standby=AsyncMock(return_value={**raw, 'user_booked': 123, 'user_in_standby': None}),
        feed=AsyncMock(return_value={'standbyEntranceApproval': [{'id': 456}]}))
    async def refresh(rows, *, raw_out=None):
        if raw_out is not None: raw_out.append(copy.deepcopy(raw))
        return {701}
    syncer = SimpleNamespace(box_id=10, location_id=20, refresh_selected=AsyncMock(side_effect=refresh),
                            refresh_membership=AsyncMock(return_value=[]))
    notifier = SimpleNamespace(settings=Settings(str(tmp_path)), send=AsyncMock(return_value=True))
    engine = RulesEngine(store, client, syncer, notifier)
    # Retain the actual promotion path without a background membership task.
    engine.spawn_in_studio = Mock()
    engine.raw, engine.moment = raw, moment
    engine.local = await store.get_session(701)
    yield engine
    await engine.store.close()


async def process(e):
    await policy.process_offers(e, [e.local], [copy.deepcopy(e.raw)])


async def test_default_manual_is_once_and_never_calls_acceptance(offer_engine):
    e = offer_engine
    await e.standby_watch_tick(); await e.standby_watch_tick()
    e.client.approve_standby.assert_not_awaited()
    e.notifier.send.assert_awaited_once()
    assert 'אישור ידני' in e.notifier.send.call_args.args[0]
    e.client.feed.assert_not_awaited()  # no duplicate from its offer card
    assert (await e.store.get_session(701))['user_booked'] is None


@pytest.mark.parametrize('mode,hours,expected', [
    ('notify', 0, False), ('always', 720, True),
    ('before_cutoff', 4.01, False), ('before_cutoff', 4, True),
    ('before_cutoff', 3.99, True), ('before_cutoff', .5, True),
])
async def test_modes_and_inclusive_cutoff(offer_engine, mode, hours, expected):
    e = offer_engine
    await policy.save_policy(e, {'mode': mode, 'min_hours_before': hours})
    await process(e); await process(e)
    assert e.client.approve_standby.await_count == int(expected)
    e.notifier.send.assert_awaited_once()
    fresh = await e.store.get_session(701)
    assert fresh['user_booked'] == (123 if expected else None)
    if expected:
        assert 'עלית מרשימת ההמתנה' in e.notifier.send.call_args.args[0]
        assert e.client.approve_standby.call_args.args == (701, 99)
        assert e.client.approve_standby.call_args.kwargs['not_after'] <= e.moment.timestamp() + 600


async def test_cutoff_is_rechecked_after_slow_fresh_read(offer_engine, monkeypatch):
    e = offer_engine
    await policy.save_policy(e, {'mode': 'before_cutoff', 'min_hours_before': 4})
    async def slow(*args):
        monkeypatch.setattr(policy, 'now', lambda: e.moment + timedelta(seconds=1))
        return [e.raw]
    e.client.schedule_between.side_effect = slow
    await process(e)
    e.client.approve_standby.assert_not_awaited()
    assert 'חלף סף הזמן' in e.notifier.send.call_args.args[0]


@pytest.mark.parametrize('change', ['state', 'own_id', 'waiting', 'booked', 'expired', 'unknown_deadline',
                                  'studio', 'location', 'start', 'coach', 'policy', 'account'])
async def test_changed_or_unallocated_offers_never_accept(offer_engine, change):
    e = offer_engine
    await policy.save_policy(e, {'mode': 'always', 'min_hours_before': 4})
    async def changed(*args):
        r = copy.deepcopy(e.raw)
        if change == 'state': r['schedule_stand_by'][1]['standby_state'] = 0
        elif change == 'own_id': r['schedule_stand_by'][1]['id'] = 8
        elif change == 'waiting': r['user_in_standby'] = 100
        elif change == 'booked': r['user_booked'] = 777
        elif change == 'expired': r['schedule_stand_by'][1]['time_to_approval'] = e.moment.isoformat()
        elif change == 'unknown_deadline': r['schedule_stand_by'][1]['time_to_approval'] = 600
        elif change == 'studio': r['box_fk'] = 11
        elif change == 'location': r['locations_box_fk'] = 21
        elif change == 'start': r['time'] = '17:00:00'
        elif change == 'coach': r['coach'] = {'id': 8}
        elif change == 'policy': await policy.save_policy(e, dict(policy.DEFAULT))
        else: e.client.user_id = 8
        return [r]
    e.client.schedule_between.side_effect = changed
    await process(e)
    e.client.approve_standby.assert_not_awaited()


async def test_ordinary_waiting_is_never_interpreted_as_an_offer(offer_engine):
    e = offer_engine
    await policy.save_policy(e, {'mode': 'always', 'min_hours_before': 4})
    e.raw['schedule_stand_by'][1].update(standby_state=0, time_to_approval=None)
    await e.standby_watch_tick()
    e.client.approve_standby.assert_not_awaited(); e.notifier.send.assert_not_awaited()


@pytest.mark.parametrize('failure', [ArboxError('timeout', transient=True), TimeoutError(), {'id': 701}])
async def test_uncertain_write_is_not_retried_even_after_restart(offer_engine, failure):
    e = offer_engine
    await policy.save_policy(e, {'mode': 'always', 'min_hours_before': 4})
    if isinstance(failure, Exception): e.client.approve_standby.side_effect = failure
    else: e.client.approve_standby.return_value = failure
    await process(e)
    filename = (await (await e.store.db.execute('PRAGMA database_list')).fetchone())[2]
    await e.store.close(); e.store = Store(filename); await e.store.open(); e.store.active_box_id = 10
    await process(e)
    e.client.approve_standby.assert_awaited_once()
    e.notifier.send.assert_awaited_once()
    assert (await e.store.get_session(701))['user_booked'] is None


async def test_concurrent_detection_claims_only_one_upstream_write(offer_engine):
    e = offer_engine
    await policy.save_policy(e, {'mode': 'always', 'min_hours_before': 4})
    await asyncio.gather(process(e), process(e), process(e))
    e.client.approve_standby.assert_awaited_once(); e.notifier.send.assert_awaited_once()


async def test_extended_deadline_cannot_retry_uncertain_write(offer_engine):
    e = offer_engine
    await policy.save_policy(e, {'mode': 'always', 'min_hours_before': 4})
    e.client.approve_standby.side_effect = ArboxError('timeout', transient=True)
    await process(e)
    e.raw['schedule_stand_by'][1]['time_to_approval'] = '2026-12-12T14:20:00+02:00'
    await process(e)
    e.client.approve_standby.assert_awaited_once()


async def test_policy_is_bound_to_account_studio_and_location(offer_engine):
    e = offer_engine
    await policy.save_policy(e, {'mode': 'always', 'min_hours_before': .5})
    for obj, key, new in [(e.client, 'user_id', 8), (e.syncer, 'box_id', 11), (e.syncer, 'location_id', 21)]:
        old = getattr(obj, key); setattr(obj, key, new)
        assert await policy.get_policy(e) == policy.DEFAULT
        setattr(obj, key, old)
    assert (await policy.get_policy(e))['mode'] == 'always'


@pytest.mark.parametrize('studio,override,expected', [
    ({'mode': 'always', 'min_hours_before': 4}, {'mode': 'notify', 'min_hours_before': 4}, False),
    ({'mode': 'notify', 'min_hours_before': 4}, {'mode': 'always', 'min_hours_before': 4}, True),
    ({'mode': 'before_cutoff', 'min_hours_before': 4}, {'mode': 'before_cutoff', 'min_hours_before': 5}, False),
    ({'mode': 'before_cutoff', 'min_hours_before': 5}, {'mode': 'before_cutoff', 'min_hours_before': 4}, True),
])
async def test_occurrence_override_controls_the_actual_acceptance(offer_engine, studio, override, expected):
    e = offer_engine
    await policy.save_policy(e, studio)
    await policy.save_class_policy(e, e.local, override)
    await process(e)
    assert e.client.approve_standby.await_count == int(expected)


async def test_inheritance_is_live_but_explicit_class_choice_is_independent(offer_engine):
    e = offer_engine
    other = {**e.local, 'schedule_id': 702}
    assert (await policy.class_policy(e, e.local))['source'] == 'studio'
    await policy.save_class_policy(e, e.local, {'mode': 'notify', 'min_hours_before': 2})
    await policy.save_policy(e, {'mode': 'always', 'min_hours_before': 4})
    assert (await policy.class_policy(e, e.local))['effective_policy']['mode'] == 'notify'
    assert (await policy.class_policy(e, other))['effective_policy']['mode'] == 'always'
    result = await policy.save_class_policy(e, e.local, {'mode': 'inherit'})
    assert result['source'] == 'studio' and result['policy'] is None
    assert result['effective_policy']['mode'] == 'always'
    await policy.save_policy(e, {'mode': 'before_cutoff', 'min_hours_before': 7})
    assert (await policy.class_policy(e, e.local))['effective_policy']['min_hours_before'] == 7


async def test_changed_occurrence_does_not_inherit_automatic_studio_default(offer_engine):
    e = offer_engine
    await policy.save_policy(e, {'mode': 'always', 'min_hours_before': 4})
    await policy.save_class_policy(e, e.local, {'mode': 'always', 'min_hours_before': 4})
    e.local['start_time'] = '17:00:00'; e.raw['time'] = '17:00:00'
    assert (await policy.class_policy(e, e.local))['source'] == 'changed'
    await process(e)
    e.client.approve_standby.assert_not_awaited()
    assert 'אישור ידני' in e.notifier.send.call_args.args[0]


async def test_class_policy_changed_during_refresh_stops_acceptance(offer_engine):
    e = offer_engine
    await policy.save_policy(e, {'mode': 'always', 'min_hours_before': 4})
    async def changed(*args):
        await policy.save_class_policy(e, e.local, {'mode': 'notify', 'min_hours_before': 4})
        return [e.raw]
    e.client.schedule_between.side_effect = changed
    await process(e)
    e.client.approve_standby.assert_not_awaited()


async def test_class_override_is_persistent_and_scoped_to_member_studio_and_location(offer_engine):
    e = offer_engine
    await policy.save_class_policy(e, e.local, {'mode': 'always', 'min_hours_before': .5})
    for obj, name, value in [(e.client, 'user_id', 8), (e.syncer, 'box_id', 11), (e.syncer, 'location_id', 21)]:
        old = getattr(obj, name); setattr(obj, name, value)
        assert (await policy.class_policy(e, e.local))['source'] == 'studio'
        setattr(obj, name, old)
    filename = (await (await e.store.db.execute('PRAGMA database_list')).fetchone())[2]
    await e.store.close(); e.store = Store(filename); await e.store.open(); e.store.active_box_id = 10
    assert (await policy.class_policy(e, e.local))['effective_policy']['mode'] == 'always'


def test_local_time_and_dst_are_handled_without_server_timezone_assumptions():
    tz = ZoneInfo('Asia/Jerusalem')
    assert policy.instant('2026-12-12 18:00:00', tz) == datetime(2026, 12, 12, 16, tzinfo=timezone.utc)
    assert policy.instant('2026-07-12T18:00:00', tz).hour == 15
    with pytest.raises(ValueError): policy.instant('2026-10-25T01:30:00', tz)
    with pytest.raises(ValueError): policy.instant('2026-03-27T02:30:00', tz)


async def test_transport_refuses_late_write_after_session_initialization(tmp_path, monkeypatch):
    c = ArboxClient(str(tmp_path)); c._access_token = 'synthetic'
    session = SimpleNamespace(request=Mock())
    c._ensure_session = AsyncMock(return_value=session)
    monkeypatch.setattr('app.arbox_client.time.time', lambda: 101)
    with pytest.raises(ArboxError, match='cutoff'):
        await c.approve_standby(701, 99, not_after=100)
    session.request.assert_not_called()


async def test_native_acceptance_payload_has_no_group_or_purchase_fields(tmp_path):
    c = ArboxClient(str(tmp_path)); c._access_token = 'synthetic'
    c._request = AsyncMock(return_value={'data': {'id': 701, 'user_booked': 123}})
    await c.approve_standby(701, 99, not_after=100)
    c._request.assert_awaited_once_with('POST', '/api/v2/scheduleStandby/approvalResponse',
        {'schedule_stand_by_id': 99, 'schedule_id': 701, 'response': True}, _retry=False, _not_after=100)


def test_policy_api_is_authenticated_validated_and_studio_bound(client):
    s = client.app.state; s.syncer.box_id = 10; s.syncer.location_id = 20
    headers = {'X-Api-Key': api_key(client), 'X-Arbox-Studio-Id': '10'}
    assert client.get('/api/standby-policy').status_code == 401
    assert client.put('/api/standby-policy', json=policy.DEFAULT).status_code == 401
    assert client.get('/api/standby-policy', headers=headers).json()['policy'] == policy.DEFAULT
    value = {'mode': 'before_cutoff', 'min_hours_before': .5}
    assert client.put('/api/standby-policy', json=value, headers=headers).json()['policy'] == value
    assert client.get('/api/standby-policy', headers=headers).json()['policy'] == value
    for patch in [{'mode': 'unknown'}, {'min_hours_before': True}, {'min_hours_before': '4'},
                  {'min_hours_before': -1}, {'min_hours_before': 721}, {'mode': []}, {'extra': True}]:
        assert client.put('/api/standby-policy', json={**value, **patch}, headers=headers).status_code == 422
        assert client.get('/api/standby-policy', headers=headers).json()['policy'] == value
    assert client.put('/api/standby-policy', json=value,
                      headers={**headers, 'X-Arbox-Studio-Id': '11'}).status_code == 409


def test_occurrence_api_requires_current_details_and_can_restore_inheritance(client):
    s = client.app.state; s.syncer.box_id = 10; s.syncer.location_id = 20; s.store.active_box_id = 10
    headers = {'X-Api-Key': api_key(client), 'X-Arbox-Studio-Id': '10'}
    raw = {'id': 701, 'box_fk': 10, 'date': '2026-12-12', 'time': '18:00',
           'end_time': '19:15', 'box_categories': {'id': 3, 'name': 'Movement'}}
    client.portal.call(s.store.upsert_sessions, [raw])
    path = '/api/schedule/701/standby-policy'
    assert client.get(path).status_code == 401
    assert client.put(path, json={'mode': 'inherit'}).status_code == 401
    view = client.get(path, headers=headers).json()
    assert view['source'] == 'studio' and view['policy'] is None
    assert view['session']['category_name'] == 'Movement' and 'raw_json' not in view
    token = view['occurrence_token']
    value = {'mode': 'before_cutoff', 'min_hours_before': .5, 'occurrence_token': token}
    assert client.put(path, headers=headers, json=value).json()['source'] == 'class'
    assert client.get('/api/standby-policy', headers=headers).json()['policy'] == policy.DEFAULT
    assert client.put(path, headers={**headers, 'X-Arbox-Studio-Id': '11'}, json=value).status_code == 409
    assert client.get('/api/schedule/999/standby-policy', headers=headers).status_code == 404
    assert client.put(path, headers=headers, json={**value, 'extra': True}).status_code == 422
    client.portal.call(s.store.upsert_sessions, [{**raw, 'time': '17:00'}])
    assert client.put(path, headers=headers, json=value).status_code == 409
    view = client.get(path, headers=headers).json(); assert view['source'] == 'changed'
    response = client.put(path, headers=headers, json={'mode': 'inherit', 'occurrence_token': view['occurrence_token']})
    assert response.status_code == 200 and response.json()['policy'] is None


async def test_fresh_waitlist_offer_is_processed_even_when_studio_feed_is_down(offer_engine):
    from app.arbox_client import ArboxError
    e=offer_engine
    e.client.feed.side_effect=ArboxError('upstream feed unavailable',status=500)
    await policy.save_policy(e,{'mode':'always','min_hours_before':0})
    await e.standby_watch_tick()
    e.client.approve_standby.assert_awaited_once()
    e.client.feed.assert_not_awaited()
