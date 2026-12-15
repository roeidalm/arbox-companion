import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app import standby_policy as policy
from app.standby_diagnostics import view
from app.upstream_notices import send_notice
from app.notification_context import native_notice
from test_standby_policy import offer_engine
from test_native_features import client, booking, api_key


def test_preview_is_hypothetical_and_obeys_exact_cutoff_and_studio_timezone():
    engine = SimpleNamespace(settings=SimpleNamespace(timezone='Asia/Jerusalem'))
    local = {'date':'2026-12-12', 'start_time':'18:00:00'}
    from unittest.mock import patch
    with patch.object(policy, 'now', return_value=datetime(2026,12,12,12,tzinfo=timezone.utc)):
        value = policy.preview(engine, local, {'mode':'before_cutoff','min_hours_before':4})
        assert value['decision'] == 'auto' and value['hours_until_start'] == 4
        assert value['hypothetical'] and value['start_at'] == '2026-12-12T16:00:00+00:00'
        assert policy.preview(engine,local,{'mode':'before_cutoff','min_hours_before':4.01})['decision'] == 'notify'
        assert policy.preview(engine,local,{'mode':'always','min_hours_before':720})['decision'] == 'auto'
        assert policy.preview(engine,local,{'mode':'notify','min_hours_before':0})['decision'] == 'notify'
    with patch.object(policy, 'now', return_value=datetime(2026,12,12,16,tzinfo=timezone.utc)):
        assert policy.preview(engine,local,{'mode':'always','min_hours_before':0})['decision'] == 'inactive'
    assert 'start_at' not in policy.preview(engine,{'date':'2026-03-27','start_time':'02:30'},policy.DEFAULT)


async def test_diagnostics_records_real_poll_failure_waiting_and_manual_decision_without_writes(offer_engine, monkeypatch):
    e = offer_engine
    monkeypatch.setattr('app.standby_diagnostics.now', policy.now)
    e.notifier._eligible = Mock(return_value=['discord'])
    await e.standby_watch_tick()
    result = await view(e)
    assert result['poll']['status'] == 'ok' and result['poll']['watching'] == 1
    assert result['waiting'][0]['last_decision']['state'] == 'manual'
    assert result['waiting'][0]['preview']['hypothetical']
    count = e.notifier.send.await_count
    await view(e); await view(e)
    assert e.notifier.send.await_count == count
    e.client.approve_standby.assert_not_awaited()
    from app.arbox_client import ArboxError
    e.syncer.refresh_selected.side_effect = ArboxError('contains-sensitive-body')
    await e.standby_watch_tick()
    result = await view(e)
    assert result['poll']['status'] == 'failed'
    assert result['poll']['last_success_at']
    assert result['poll']['error'] == 'ArboxError'
    assert 'contains-sensitive-body' not in json.dumps(result)


async def test_source_receipts_link_to_provider_without_replaying_and_are_scope_bound(offer_engine, tmp_path):
    e = offer_engine
    import aiosqlite
    db = await aiosqlite.connect(tmp_path/'provider.db'); db.row_factory = aiosqlite.Row
    await db.execute('CREATE TABLE delivery (event_id TEXT,state TEXT,message_id TEXT)')
    e.notifier.discord_delivery = SimpleNamespace(db=db)
    e.notifier._eligible = Mock(return_value=['discord'])
    keys = []
    async def accepted(*args, **kwargs):
        keys.append(native_notice.get()); return True
    e.notifier.send.side_effect = accepted
    assert (await send_notice(e,'reminder','source-42','private text'))['state'] == 'submitted'
    assert native_notice.get() is None
    assert (await send_notice(e,'reminder','source-42','private text'))['state'] == 'duplicate'
    assert len(keys) == 1
    result = await view(e)
    assert result['notices'][0]['discord'] == []  # submitted is not delivered
    await db.execute('INSERT INTO delivery VALUES (?,?,?)',(keys[0],'sent','provider-123')); await db.commit()
    result = await view(e)
    assert result['notices'][0]['duplicates'] == 1
    assert result['notices'][0]['discord'] == [{'state':'sent','has_provider_receipt':True}]
    assert 'private text' not in json.dumps(result)
    e.client.user_id = 8
    assert (await view(e))['notices'] == []
    assert (await view(e))['poll'] is None
    e.client.user_id = 7; e.syncer.location_id = 21
    assert (await view(e))['notices'] == []
    await db.close()


def test_class_preview_and_diagnostics_are_authenticated_studio_bound_read_only(client, booking):
    response = client.get('/api/schedule/701/standby-policy', headers=booking.headers)
    assert response.status_code == 200
    assert response.json()['preview']['decision'] == 'notify'
    for path in ('/api/schedule/701/standby-policy','/api/diagnostics'):
        assert client.get(path).status_code == 401
        assert client.get(path, headers={**booking.headers,'X-Arbox-Studio-Id':'11'}).status_code == 409
    result = client.get('/api/diagnostics', headers=booking.headers)
    assert result.status_code == 200, result.text
    assert result.json()['poll'] is None
    booking.write.assert_not_awaited(); booking.read.assert_not_awaited()
