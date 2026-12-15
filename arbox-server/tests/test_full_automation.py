"""A full class is a capacity wait, never a request to reconfirm membership."""
import pytest

from app.rules import PlanningBlocked
from test_membership_policy import engine, raw


@pytest.mark.asyncio
@pytest.mark.parametrize('availability', [
    {'booking_option': 'insertStandby'},
    {'booking_option': 'insertScheduleUser', 'free': 0, 'max_users': 16},
])
async def test_full_class_never_writes_or_creates_an_uncertain_attempt(engine, availability):
    await engine.store.upsert_sessions([raw(**availability)], box_id=73)
    session = await engine.store.get_session(77)
    for _ in range(2):
        with pytest.raises(PlanningBlocked, match='השיעור מלא'):
            await engine.perform_membership_action(session, 'book')
    assert not await engine.store.get_meta(engine.membership_policy.key(0) + ':uncertain')
    engine.client.book.assert_not_awaited()
    engine.client.join_standby.assert_not_awaited()
    engine.notifier.send.assert_not_awaited()


@pytest.mark.asyncio
async def test_place_fills_between_cache_and_write_then_reopens(engine):
    cached = await engine.store.get_session(77)

    async def became_full(rows):
        await engine.store.upsert_sessions([raw(booking_option='insertStandby')], box_id=73)
        return {77}

    engine.syncer.refresh_selected.side_effect = became_full
    with pytest.raises(PlanningBlocked, match='מלא'):
        await engine.perform_membership_action(cached, 'book')
    engine.client.book.assert_not_awaited()
    assert not await engine.store.get_meta(engine.membership_policy.key(0) + ':uncertain')

    async def reopened(rows):
        await engine.store.upsert_sessions([raw(free=1, max_users=16)], box_id=73)
        return {77}

    engine.syncer.refresh_selected.side_effect = reopened
    result, _ = await engine.perform_membership_action(cached, 'book')
    assert result['user_booked'] == 88
    engine.client.book.assert_awaited_once()
    engine.client.join_standby.assert_not_awaited()


@pytest.mark.asyncio
async def test_repeated_full_automation_checks_are_quiet_and_preserve_rule(engine):
    rid = await engine.store.save_rule({'name': 'Gal on Friday', 'mode': 'autobook', 'categories': ['Class 1']})
    await engine.store.upsert_sessions([raw(booking_option='insertStandby')], box_id=73)
    session = await engine.store.get_session(77)
    for _ in range(3):
        await engine._try_autobook(session)
    assert not await engine.store.autobook_attempted(77)
    assert next(r for r in await engine.store.list_rules() if r['id'] == rid)['enabled']
    assert (await engine.quota_status())['plan_states']['77']['state'] == 'ready'
    engine.client.book.assert_not_awaited()
    engine.notifier.send.assert_not_awaited()


@pytest.mark.asyncio
async def test_explicit_waitlist_request_for_full_class_still_works(engine):
    await engine.store.upsert_sessions([raw(booking_option='insertStandby', free=0, max_users=16)], box_id=73)
    engine.client.join_standby.return_value = raw(user_in_standby=99)
    result, mid = await engine.perform_membership_action(await engine.store.get_session(77), 'standby')
    assert result['user_in_standby'] == 99
    engine.client.join_standby.assert_awaited_once_with(77, mid)
    engine.client.book.assert_not_awaited()


@pytest.mark.asyncio
async def test_zero_capacity_sentinel_does_not_block_unlimited_native_booking(engine):
    await engine.store.upsert_sessions([raw(free=0, max_users=0)], box_id=73)
    await engine.perform_membership_action(await engine.store.get_session(77), 'book')
    engine.client.book.assert_awaited_once()


@pytest.mark.asyncio
async def test_uncertain_attempt_offers_details_and_skip_instead_of_membership_confirmation(engine):
    await engine.store.watch(77)
    plan = (await engine._planned_sessions('2026-09-01', '9999-12-31'))[0]
    # Retain a legacy membership button, then simulate an unknown write.
    old = await engine.planning_actions.notice_buttons([(plan, {}, {})])
    key = engine.membership_policy.key(0) + ':uncertain'
    pending = {'77': {'membership_user_id': 20, 'action': 'book', 'session': plan}}
    await engine.store.set_meta(key, pending)
    with pytest.raises(ValueError, match='אין צורך באישור מנוי נוסף'):
        await engine.planning_actions.membership_options(77, refresh=False)
    reply = await engine.handle_callback(old[0][1]['data'], source_channel='discord')
    assert 'אין צורך באישור מנוי נוסף' in reply.text
    assert [b['text'] for row in reply.buttons for b in row] == ['פרטי הבירור', 'דילוג על האימון הזה']
    result = await engine.handle_callback(reply.buttons[0][1]['data'], source_channel='discord')
    assert 'דילוג חד־פעמי נשמר' in result.text
    assert 77 in await engine.store.automation_skip_ids()
    assert not await engine.store.list_watchlist(pending_only=True)
    assert await engine.store.get_meta(key) == pending
    engine.client.book.assert_not_awaited()
    engine.client.join_standby.assert_not_awaited()


@pytest.mark.asyncio
async def test_known_category_with_unverified_quota_does_not_claim_category_is_excluded(engine):
    member = (await engine.store.get_meta('memberships'))[0]
    key = engine.membership_policy.key(member['id'])
    saved = await engine.store.get_meta(key)
    saved['limits'] = []
    await engine.store.set_meta(key, saved)
    option = await engine.planning_actions.member_option({}, await engine.store.get_session(77), member)
    assert not option['available']
    assert 'לא כולל' not in option['reason']
    assert 'המכסה' in option['reason']
