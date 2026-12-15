from types import SimpleNamespace
import json
import pytest
from app import upstream_health as health
from app.arbox_client import ArboxError
from app.native_features import forward_notifications
from app.store import Store
from test_upstream_notices import engine


@pytest.fixture
def clock(monkeypatch):
    value=[1_800_000_000]
    monkeypatch.setattr(health,'time',SimpleNamespace(time=lambda:value[0]))
    return value


async def events(e,level=None):
    rows=await e.store.list_events()
    return [r for r in rows if r.get('tag')=='upstream:feed' and (level is None or r['level']==level)]


async def test_one_transient_failure_is_visible_without_warning_and_never_erases_cached_messages(engine,clock):
    e=engine
    await e.store.set_meta('seen_box_messages',[42])
    await e.store.set_meta('activity',{'attended':8})
    await e.store.save_box_messages([{'id':42,'message':'Archived original'}])
    e.client.feed.side_effect=ArboxError('private token or upstream body',status=500)
    await e.studio_messages_tick()
    state=(await health.view(e))['feed']
    assert state['state']=='failed' and state['status_code']==500 and state['failures']==1
    assert not await events(e,'warn')
    assert await e.store.get_meta('seen_box_messages')==[42]
    assert await e.store.get_meta('activity')=={'attended':8}
    assert (await e.store.list_box_messages())[0]['message']=='Archived original'
    assert 'private token' not in json.dumps([state,await events(e)])
    e.notifier.send.assert_not_awaited()


async def test_persistent_failure_warns_once_after_grace_survives_restart_and_recovers_once(engine,clock):
    e=engine;error=ArboxError('secret',status=500)
    for elapsed in [0,300,600,900,3600]:
        clock[0]=1_800_000_000+elapsed
        await health.record(e,'feed',error)
    assert len(await events(e,'warn'))==1
    cur=await e.store.db.execute('PRAGMA database_list');path=(await cur.fetchone())[2]
    await e.store.close();e.store=Store(path);await e.store.open()
    await health.record(e,'feed',error)
    assert len(await events(e,'warn'))==1
    await health.record(e,'feed');await health.record(e,'feed')
    state=(await health.view(e))['feed']
    assert state['state']=='ok' and state['failures']==0 and state['last_success_at']
    assert sum('חזר לפעול' in r['message'] for r in await events(e))==1
    clock[0]+=300;await health.record(e,'feed',error)
    assert len(await events(e,'warn'))==1


async def test_feed_failure_does_not_block_inbox_delivery_or_duplicate_after_feed_recovery(engine,clock):
    e=engine;e.client.feed.side_effect=ArboxError('down',status=500)
    e.client.notification_center.return_value={'data':[]};await forward_notifications(e)
    await e.studio_messages_tick()
    e.client.notification_center.return_value={'data':[{'id':42,'action':'boxMessage','message':'Fresh source'}]}
    await forward_notifications(e);await forward_notifications(e)
    e.notifier.send.assert_awaited_once()
    assert (await health.view(e))['inbox']['state']=='ok'
    e.client.feed.side_effect=None;e.client.feed.return_value={'boxMessage':[{'id':42,'message':'Fresh source'}]}
    await e.store.set_meta('seen_box_messages',[])
    await e.studio_messages_tick()
    assert e.notifier.send.await_count==1


async def test_source_failure_is_scoped_and_auth_failure_is_not_hidden_by_grace(engine,clock):
    e=engine;await health.record(e,'feed',ArboxError('private',status=401))
    assert len(await events(e,'warn'))==1
    assert (await health.view(e))['inbox'] is None
    e.syncer.box_id=11
    assert (await health.view(e))['feed'] is None
    e.syncer.box_id=10;e.client.user_id=99
    assert (await health.view(e))['feed'] is None


async def test_inbox_outage_does_not_seed_seen_ids_or_emit_repeated_warnings(engine,clock):
    e=engine;e.client.notification_center.side_effect=ArboxError('provider secret',status=503)
    for elapsed in [0,300,600,900]:
        clock[0]=1_800_000_000+elapsed;await forward_notifications(e)
    state=(await health.view(e))['inbox']
    assert state['state']=='failed' and state['failures']==4
    rows=[r for r in await e.store.list_events() if r.get('tag')=='upstream:inbox']
    assert sum(r['level']=='warn' for r in rows)==1
    assert 'provider secret' not in json.dumps(rows)
    e.client.notification_center.side_effect=None
    e.client.notification_center.return_value={'data':[{'id':45,'action':'friendRequest','message':'Existing'}]}
    await forward_notifications(e)
    e.notifier.send.assert_not_awaited()  # First successful read still seeds silently.


async def test_login_rejection_without_http_status_warns_immediately(engine,clock):
    from app.arbox_client import ArboxAuthError
    await health.record(engine,'feed',ArboxAuthError('private credential response'))
    state=(await health.view(engine))['feed']
    assert state['warned'] is True and state['status_code'] is None
    assert len(await events(engine,'warn'))==1
    assert 'private credential' not in json.dumps(state)
