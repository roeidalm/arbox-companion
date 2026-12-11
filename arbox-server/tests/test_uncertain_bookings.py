from copy import deepcopy
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.arbox_client import ArboxError
from app.api import PlanningReconcileBody, reconcile_uncertain_booking
from app.uncertain_bookings import reconcile
from test_membership_policy import engine, member, raw, seed_policies

NOW = datetime(2026, 9, 8, 12)


async def seed(engine, day='2026-09-06'):
    store = engine.store
    await store.set_meta('memberships', [member(10, [1], quota=4)])
    rows = [raw(70, day=day, locations_box_fk=42),
            raw(71, day='2026-09-01', user_booked=171, membership_user_fk=10,
                _selected_membership_id=10),
            raw(72, day='2026-09-15', user_booked=172, membership_user_fk=10,
                _selected_membership_id=10),
            raw(73, day='2026-09-22', user_booked=173, membership_user_fk=10,
                _selected_membership_id=10), raw(74, day='2026-09-29')]
    await store.upsert_sessions(rows, box_id=73)
    await seed_policies(engine, [{'count': 4, 'period': 'month'}])
    await store.watch(70, membership_user_id=10)
    await store.watch(74, membership_user_id=10)
    operation = {'membership_user_id': 10, 'action': 'book',
                 'session': await store.get_session(70), 'at': day + 'T09:00:00'}
    key = engine.membership_policy.key(0) + ':uncertain'
    await store.set_meta(key, {'70': operation})
    groups = {'past': [rows[1]], 'future': rows[2:4], 'lateCancellation': []}
    engine.client.membership_schedules = AsyncMock(return_value=groups)
    engine.client.schedule_between = AsyncMock(return_value=[rows[0]])
    return key, operation, rows, groups


@pytest.mark.asyncio
async def test_verified_old_attempt_releases_only_its_hold_and_unblocks_fourth_class(engine):
    key, operation, rows, groups = await seed(engine)
    before = await engine.quota_status(read_only=True)
    assert before['memberships'][0]['uncertain'] == 1
    assert before['plan_states']['74']['state'] == 'no_capacity'
    await engine.refresh_planning_evidence(force_history=True)
    after = await engine.quota_status(read_only=True)
    assert await engine.store.get_meta(key) == {}
    assert after['plan_states']['74']['state'] == 'ready'
    m = after['memberships'][0]
    assert (m['used'], m['reserved'], m['planned'], m['uncertain']) == (1, 2, 1, 0)
    assert not after['overcommitted'] and after['available_after_planned'] == 0
    assert await engine.store.get_training_outcome(70) is None
    assert await engine.store.autobook_attempted(70)
    watches = await engine.store.list_watchlist()
    assert next(w for w in watches if w['schedule_id'] == 70)['result'] == 'not_booked'
    assert next(w for w in watches if w['schedule_id'] == 74)['result'] is None
    audit = await engine.store.get_meta(engine.membership_policy.key(0) + ':uncertain_resolved:70')
    assert audit['membership_ids'] == [10] and audit['session']['schedule_id'] == 70
    await engine.refresh_planning_evidence(force_history=True)
    assert engine.client.schedule_between.await_count == 2
    assert len(await engine.store.list_events(source='quota')) == 1
    engine.client.book.assert_not_awaited()
    engine.client.join_standby.assert_not_awaited()
    engine.notifier.send.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('case', [
    'future', 'settling', 'recent_attempt', 'missing_attempt_time', 'bad_attempt_time',
    'missing_snapshot', 'missing_end', 'changed_identity',
    'empty_day', 'missing_target', 'duplicate_target', 'missing_personal_status',
    'booked', 'standby', 'second_read_booked', 'wrong_studio', 'wrong_location',
    'read_error', 'history_error', 'missing_group', 'empty_history',
    'wrong_history_member', 'wrong_history_studio', 'past_registration',
    'future_registration', 'late_charge', 'known_outcome', 'known_booking',
    'scope_changed', 'different_pending_studio',
])
async def test_ambiguous_or_charged_attempt_keeps_capacity_without_retry(engine, case):
    day = '2026-09-24' if case == 'future' else '2026-09-08' if case == 'settling' else '2026-09-06'
    key, operation, rows, groups = await seed(engine, day)
    if case == 'missing_snapshot': operation.pop('session')
    if case == 'recent_attempt': operation['at'] = NOW.isoformat()
    if case == 'missing_attempt_time': operation.pop('at')
    if case == 'bad_attempt_time': operation['at'] = 'unknown'
    if case == 'missing_end': operation['session']['end_time'] = None
    if case == 'different_pending_studio': operation['session']['box_id'] = 999
    await engine.store.set_meta(key, {'70': operation})
    target = deepcopy(rows[0])
    if case == 'changed_identity': target['time'] = '09:30'
    if case == 'empty_day': engine.client.schedule_between.return_value = []
    if case == 'missing_target': target['id'] = 999
    if case == 'duplicate_target': engine.client.schedule_between.return_value = [target, target]
    if case == 'missing_personal_status': target.pop('user_in_standby')
    if case == 'booked': target['user_booked'] = 170
    if case == 'standby': target['user_in_standby'] = 170
    if case == 'wrong_studio': target['box_fk'] = 999
    if case == 'wrong_location': target['locations_box_fk'] = 999
    if case == 'second_read_booked':
        engine.client.schedule_between.side_effect = [[rows[0]], [{**target, 'user_booked':170}]]
    if case == 'read_error': engine.client.schedule_between.side_effect = ArboxError('offline')
    if case == 'history_error': engine.client.membership_schedules.side_effect = ArboxError('offline')
    if case == 'missing_group': groups.pop('lateCancellation')
    if case == 'empty_history': groups = {'past': [], 'future': [], 'lateCancellation': []}
    if case == 'wrong_history_member': groups['past'][0]['membership_user_fk'] = 999
    if case == 'wrong_history_studio': groups['past'][0]['box_fk'] = 999
    if case in ('past_registration', 'future_registration', 'late_charge'):
        group = {'past_registration':'past', 'future_registration':'future', 'late_charge':'lateCancellation'}[case]
        groups[group].append({**rows[0], 'user_booked':170, 'membership_user_fk':10})
    if case == 'known_outcome': await engine.store.set_training_outcome(70, 'cancelled_unknown', 'external_sync')
    if case == 'known_booking': await engine.store._insert_training_event(70, 'booked', 'test', booking_id=170)
    if case == 'scope_changed':
        async def change_scope(*args):
            engine.store.active_box_id = 74
            return [target]
        engine.client.schedule_between.side_effect = change_scope
    if case not in ('empty_day', 'duplicate_target'):
        engine.client.schedule_between.return_value = [target]
    engine.client.membership_schedules.return_value = groups
    await reconcile(engine, {}, now=NOW)
    assert await engine.store.get_meta(key) == {'70': operation}
    assert await engine.store.get_meta(engine.membership_policy.key(0) + ':uncertain_resolved:70') is None
    engine.client.book.assert_not_awaited()
    engine.client.join_standby.assert_not_awaited()


@pytest.mark.asyncio
async def test_another_membership_charge_is_not_ignored(engine):
    key, operation, rows, groups = await seed(engine)
    await engine.store.set_meta('memberships', [member(10, [1], quota=4), member(20, [1])])
    async def histories(mid):
        if mid == 10:
            return groups
        return {'past': [], 'future': [], 'lateCancellation': [
            {**rows[0], 'membership_user_fk':20, 'user_booked':170}]}
    engine.client.membership_schedules.side_effect = histories
    await reconcile(engine, {}, now=NOW)
    assert await engine.store.get_meta(key) == {'70': operation}
    assert {call.args[0] for call in engine.client.membership_schedules.await_args_list} == {10,20}


@pytest.mark.asyncio
async def test_failed_evidence_is_throttled_and_studio_keys_remain_separate(engine):
    key, operation, rows, groups = await seed(engine)
    engine.client.schedule_between.side_effect = ArboxError('offline')
    await reconcile(engine, {}, now=NOW)
    await reconcile(engine, {}, now=NOW)
    engine.client.schedule_between.assert_awaited_once()
    assert await engine.store.get_meta(key) == {'70':operation}
    engine.store.active_box_id = 74
    await reconcile(engine, {}, now=NOW)
    engine.client.schedule_between.assert_awaited_once()
    assert await engine.store.get_meta(key) == {'70':operation}


@pytest.mark.asyncio
async def test_failed_checks_do_not_starve_other_old_attempts(engine):
    key, operation, rows, groups = await seed(engine)
    pending = {'70': operation}
    for sid in (75, 76):
        await engine.store.upsert_sessions([raw(sid, day='2026-09-06')], box_id=73)
        pending[str(sid)] = {**operation, 'session':await engine.store.get_session(sid)}
    await engine.store.set_meta(key, pending)
    engine.client.schedule_between.side_effect = ArboxError('offline')
    await reconcile(engine, {}, now=NOW)
    assert engine.client.schedule_between.await_count == 2
    await reconcile(engine, {}, now=NOW)
    assert engine.client.schedule_between.await_count == 3
    checks = await engine.store.get_meta(engine.membership_policy.key(0) + ':uncertain_checks')
    assert set(checks) == {'70', '75', '76'}


@pytest.mark.asyncio
async def test_positive_booking_still_resolves_without_negative_reads(engine):
    key, operation, rows, groups = await seed(engine)
    await engine.store.upsert_sessions([{**rows[0], 'user_booked':170}], box_id=73)
    await reconcile(engine, {}, now=NOW)
    assert await engine.store.get_meta(key) == {}
    engine.client.schedule_between.assert_not_awaited()
    engine.client.membership_schedules.assert_not_awaited()


@pytest.mark.asyncio
async def test_regular_pending_check_resolves_hold_even_with_healthy_history(engine):
    key, operation, rows, groups = await seed(engine)
    await engine.refresh_pending_evidence()
    assert await engine.store.get_meta(key) == {}
    engine.syncer.refresh_membership.assert_not_awaited()
    engine.client.book.assert_not_awaited()


@pytest.mark.asyncio
async def test_reconcile_button_reports_verified_release_without_another_confirmation(engine):
    key, operation, rows, groups = await seed(engine)
    engine.syncer.exclusive = lambda: engine._membership_lock
    engine.syncer.sync_range = AsyncMock()
    engine.schedule_openings = AsyncMock()
    state = SimpleNamespace(store=engine.store, rules_engine=engine,
                            syncer=engine.syncer, settings=engine.settings)
    request = SimpleNamespace(app=SimpleNamespace(state=state))
    result = await reconcile_uncertain_booking(request, 70, PlanningReconcileBody(), engine.settings.api_key)
    assert result['ok'] and 'השריון במכסה שוחרר' in result['quota_note']
    assert await engine.store.get_meta(key) == {}
    engine.client.book.assert_not_awaited()
