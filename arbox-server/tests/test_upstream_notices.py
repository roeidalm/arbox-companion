"""Native source events, shared-path dedupe and waitlist state transitions."""
import asyncio
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.arbox_client import ArboxError
from app.native_features import forward_notifications
from app.rules import RulesEngine
from app.settings import Settings
from app.store import Store
from app.upstream_notices import send_notice


@pytest.fixture
async def engine(tmp_path):
    store = Store(str(tmp_path / 'events.db')); await store.open()
    settings = Settings(str(tmp_path)); settings.update({'upstream_notifications_enabled': True})
    client = SimpleNamespace(user_id=7, email='member@example.test', whitelabel='Moveom',
        feed=AsyncMock(return_value={'boxMessage': []}), notification_center=AsyncMock(return_value={}))
    notifier = SimpleNamespace(settings=settings, on_callback=None, on_message=None,
                               send=AsyncMock(return_value=True))
    syncer = SimpleNamespace(box_id=10, location_id=20, refresh_selected=AsyncMock(), refresh_membership=AsyncMock(return_value=[]))
    e = RulesEngine(store, client, syncer, notifier)
    yield e
    await e.store.close()


async def test_native_event_is_claimed_atomically_and_survives_another_connection(engine):
    results = await asyncio.gather(*(send_notice(engine, 'boxMessage', 42, 'Real source') for _ in range(4)))
    assert sorted(r['state'] for r in results) == ['duplicate'] * 3 + ['submitted']
    engine.notifier.send.assert_awaited_once_with('Real source', kind='studio')
    engine.client.whitelabel = 'OtherBrand'
    assert (await send_notice(engine, 'boxMessage', '42', 'Same source'))['state'] == 'duplicate'
    assert engine.notifier.send.await_count == 1
    engine.client.user_id = 8
    assert (await send_notice(engine, 'boxMessage', 42, 'Other account'))['state'] == 'submitted'


async def test_uncertain_delivery_is_not_blindly_retried(engine):
    engine.notifier.send.side_effect = TimeoutError()
    with pytest.raises(TimeoutError): await send_notice(engine, 'boxMessage', 42, 'Source')
    result = await send_notice(engine, 'boxMessage', 42, 'Source')
    assert result == {'state': 'duplicate', 'previous_state': 'unconfirmed'}
    assert engine.notifier.send.await_count == 1


async def test_studio_feed_and_manual_forward_share_the_same_receipt(engine):
    await engine.store.set_meta('seen_box_messages', [])
    await forward_notifications(engine)
    engine.client.feed.return_value = {'boxMessage': [{'id': 42, 'message': 'Real source'}]}
    engine.client.notification_center.return_value = {'data': [
        {'id': 42, 'action': 'boxMessage', 'message': 'Real source'}]}
    await send_notice(engine, 'boxMessage', '42', 'Real source')
    await engine.studio_messages_tick(); await engine.studio_messages_tick()
    await forward_notifications(engine); await forward_notifications(engine)
    assert engine.notifier.send.await_count == 1


async def test_personal_studio_reminder_absent_from_public_feed_is_forwarded_once(engine):
    engine.client.notification_center.return_value = {'data': [
        {'id': 1, 'action': 'boxMessage', 'message': 'Historical reminder'}]}
    await forward_notifications(engine)
    engine.notifier.send.assert_not_awaited()
    engine.client.notification_center.return_value['data'].append(
        {'id': 2, 'action': 'boxMessage', 'message': 'New class reminder',
         'removed': 0, 'deleted_at': None, 'feeds_deleted_at': '2026-12-11 17:00:00'})
    await forward_notifications(engine); await forward_notifications(engine)
    engine.notifier.send.assert_awaited_once_with('🔔 הודעה מהסטודיו\nNew class reminder', kind='studio')


async def test_approval_is_not_forwarded_twice_from_feed_and_inbox(engine):
    await engine.store.set_meta('arbox_inbox_seen:unused', [])
    engine.client.notification_center.return_value = {'data': []}
    await forward_notifications(engine)  # seed silently
    engine.client.notification_center.return_value = {'data': [
        {'id': 42, 'action': 'standbyEntranceApproval', 'message': 'Confirm your place'}]}
    await forward_notifications(engine)
    engine.notifier.send.assert_not_awaited()


async def test_standby_watch_refreshes_far_waiting_class_and_announces_real_promotion_once(engine):
    raw = {'id': 701, 'box_fk': 10, 'date': (date.today()+timedelta(days=5)).isoformat(),
           'time': '18:00', 'end_time': '19:00', 'box_categories': {'id': 3, 'name': 'Movement'},
           'user_in_standby': 99, 'user_booked': None}
    await engine.store.upsert_sessions([raw])
    async def refresh(rows, *, raw_out=None):
        assert rows[0]['schedule_id'] == 701
        await engine.store.upsert_sessions([{**raw, 'user_in_standby': None, 'user_booked': 123}])
        return {701}
    engine.syncer.refresh_selected.side_effect = refresh
    await engine.standby_watch_tick()
    await engine.standby_watch_tick()
    engine.syncer.refresh_selected.assert_awaited_once()
    assert engine.notifier.send.await_count == 1
    assert engine.notifier.send.call_args.kwargs['kind'] == 'standby'
    # A second detection path sees the same upstream booking receipt.
    await engine.on_standby_promoted(await engine.store.get_session(701))
    assert engine.notifier.send.await_count == 1
    await asyncio.sleep(0)


async def test_pending_offer_is_not_misreported_as_a_booking(engine):
    # Keep the class in the future even when the suite runs after 18:00.
    raw = {'id': 701, 'box_fk': 10, 'date': (date.today() + timedelta(days=1)).isoformat(), 'time': '18:00',
           'box_categories': {'id': 3, 'name': 'Movement'}, 'user_in_standby': 99}
    await engine.store.upsert_sessions([raw])
    engine.syncer.refresh_selected.return_value = {701}
    engine.client.feed.return_value = {'standbyEntranceApproval': [{'id': 42}]}
    await engine.standby_watch_tick(); await engine.standby_watch_tick()
    engine.notifier.send.assert_awaited_once()
    assert 'מחכה לאישור' in engine.notifier.send.call_args.args[0]
    assert (await engine.store.get_session(701))['user_booked'] is None


async def test_standby_watch_does_not_treat_an_upstream_failure_as_empty_waitlist(engine):
    await engine.store.upsert_sessions([{'id': 701, 'date': date.today().isoformat(), 'time': '18:00', 'user_in_standby': 99}])
    engine.syncer.refresh_selected.side_effect = ArboxError('offline')
    await engine.standby_watch_tick()
    engine.notifier.send.assert_not_awaited()
    assert (await engine.store.get_session(701))['user_in_standby'] == 99


async def test_claim_survives_a_store_restart(engine):
    await send_notice(engine, 'boxMessage', 42, 'Source')
    cur = await engine.store.db.execute('PRAGMA database_list')
    filename = (await cur.fetchone())[2]
    await engine.store.close()
    reopened = Store(filename); await reopened.open(); engine.store = reopened
    assert (await send_notice(engine, 'boxMessage', 42, 'Source'))['state'] == 'duplicate'
    assert engine.notifier.send.await_count == 1
