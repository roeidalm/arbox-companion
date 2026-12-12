"""Captured shape, synthetic identity and transport; no live actions."""
import copy,json
from datetime import timedelta
from unittest.mock import AsyncMock

import pytest

from app import standby_policy as policy
from app.standby_lifecycle import route_offer_message, followups
from app.native_features import forward_notifications
from app.upstream_notices import send_notice, notice_key
from app.standby_diagnostics import view
from test_standby_policy import offer_engine


def message(e):
    return {'id':42,'action':'boxMessage','type':'push','box_fk':10,'user_fk':7,
        'created_at':(e.moment-timedelta(seconds=30)).isoformat(),
        'message':"Great news!  You've got a spot available for Movement, scheduled on 18:00 on 12/12/2026. To secure your participation, please enter the application and confirm before the deadline of 14:10"}


@pytest.mark.parametrize('first',['schedule','inbox'])
async def test_native_box_message_and_schedule_offer_share_one_delivery_in_both_orders(offer_engine,first):
    e=offer_engine;e.settings.update({'upstream_notifications_enabled':True});e.client.notification_center=AsyncMock(return_value={'data':[]})
    await forward_notifications(e)
    e.client.notification_center.return_value={'data':[message(e)]}
    if first=='schedule':await policy.process_offers(e,[e.local],[e.raw])
    await forward_notifications(e)
    await policy.process_offers(e,[e.local],[e.raw])
    await forward_notifications(e)
    e.notifier.send.assert_awaited_once()
    assert e.notifier.send.call_args.kwargs['kind']=='standby'
    e.client.approve_standby.assert_not_awaited()
    alias=await e.store.get_meta(notice_key(e,'boxMessage',42))
    assert alias['state']=='aliased' and alias['alias_of'].startswith('native_notice:')


async def test_prior_native_source_delivery_is_not_followed_by_another_formatted_offer(offer_engine):
    e=offer_engine
    await send_notice(e,'boxMessage',42,message(e)['message'])
    await route_offer_message(e,message(e))
    await policy.process_offers(e,[e.local],[e.raw])
    e.notifier.send.assert_awaited_once()


@pytest.mark.parametrize('change',['account','studio','action','type','name','time','date','deadline','unknown_template'])
async def test_unknown_or_unrelated_source_is_never_silently_aliased(offer_engine,change):
    e=offer_engine;raw=message(e)
    if change=='account':raw['user_fk']=8
    elif change=='studio':raw['box_fk']=11
    elif change=='action':raw['action']='friendRequest'
    elif change=='type':raw['type']='email'
    elif change=='name':raw['message']=raw['message'].replace('Movement','Other')
    elif change=='time':raw['message']=raw['message'].replace('18:00','19:00')
    elif change=='date':raw['message']=raw['message'].replace('12/12/2026','13/12/2026')
    elif change=='deadline':raw['message']=raw['message'].replace('14:10','14:11')
    else:raw['message']='Ordinary studio announcement'
    assert await route_offer_message(e,raw) is None
    assert await e.store.get_meta(notice_key(e,'boxMessage',42)) is None
    e.notifier.send.assert_not_awaited()
    e.client.approve_standby.assert_not_awaited()


async def test_late_inbox_copy_of_already_observed_offer_is_suppressed_after_expiry(offer_engine,monkeypatch):
    e=offer_engine
    await policy.process_offers(e,[e.local],[e.raw])
    monkeypatch.setattr(policy,'now',lambda:e.moment+timedelta(hours=1))
    assert (await route_offer_message(e,message(e)))['state']=='duplicate'
    e.notifier.send.assert_awaited_once()


async def test_promotion_consumed_by_another_read_is_still_recorded_and_announced_once(offer_engine):
    e=offer_engine
    await followups(e)
    await e.store.upsert_sessions([{**e.raw,'user_booked':123,'user_in_standby':None}],box_id=10)
    await e.standby_watch_tick();await e.standby_watch_tick()
    assert e.notifier.send.await_count==1
    assert 'עלית מרשימת ההמתנה' in e.notifier.send.call_args.args[0]
    events=[r for r in await e.store.training_events() if r['schedule_id']==701]
    assert [r['event_type'] for r in events].count('booked')==1
    e.notifier._eligible=lambda kind:['discord']
    result=await view(e)
    assert result['recent_decisions'][0]['state']=='booked'


async def test_transient_missing_queue_is_followed_until_native_booking_is_confirmed(offer_engine):
    e=offer_engine
    await followups(e)
    await e.store.upsert_sessions([{**e.raw,'user_booked':None,'user_in_standby':None}],box_id=10)
    pending=await followups(e)
    assert len(pending)==1 and pending[0]['user_in_standby']==99
    e.notifier.send.assert_not_awaited()
    await e.store.upsert_sessions([{**e.raw,'user_booked':123,'user_in_standby':None}],box_id=10)
    assert await followups(e)==[]
    e.notifier.send.assert_awaited_once()
    assert await followups(e)==[]
    assert e.notifier.send.await_count==1


async def test_existing_live_booking_is_reconciled_on_upgrade_without_replaying_a_notification(offer_engine):
    e=offer_engine
    await e.store.record_booking_success(701,'standby','manual')
    await e.store.upsert_sessions([{**e.raw,'user_booked':123,'user_in_standby':None}],box_id=10)
    await e.store.set_meta('standby_decision:'+policy.scope(e)+':701',{'state':'expired','at':e.moment.isoformat()})
    assert await followups(e)==[]
    assert await followups(e)==[]
    e.notifier.send.assert_not_awaited()
    history=await e.store.training_events()
    assert history[-1]['event_type']=='booked' and history[-1]['source']=='standby_reconciliation'
    assert (await e.store.get_meta('standby_decision:'+policy.scope(e)+':701'))['state']=='booked'


async def test_explicit_queue_cancellation_stops_followup_and_no_offer_is_treated_as_a_booking(offer_engine):
    e=offer_engine
    await followups(e)
    await e.store.upsert_sessions([{**e.raw,'user_in_standby':None}],box_id=10)
    await e.store.set_training_outcome(701,'standby_cancelled','cancellation',booking_id=99,counts_entry=False)
    assert await followups(e)==[]
    await e.on_standby_promoted({**e.local,'user_booked':None})
    e.notifier.send.assert_not_awaited()


async def test_inbox_only_auto_policy_still_requires_native_offer_and_links_confirmation_receipt(offer_engine):
    e=offer_engine
    await policy.save_policy(e,{'mode':'always','min_hours_before':4})
    result=await route_offer_message(e,message(e))
    assert result['state']=='submitted'
    e.client.approve_standby.assert_awaited_once()
    e.notifier.send.assert_awaited_once()
    assert 'עלית מרשימת ההמתנה' in e.notifier.send.call_args.args[0]
    assert (await e.store.get_session(701))['user_booked']==123


async def test_interrupted_alias_reservation_cannot_create_a_delivery_cycle(offer_engine):
    from app.upstream_notices import alias_notice
    e=offer_engine
    assert not await alias_notice(e,'boxMessage',42,'standbyOffer','pending')
    assert not await alias_notice(e,'boxMessage',42,'standbyOffer','pending')
    assert await e.store.get_meta(notice_key(e,'standbyOffer','pending')) is None
    result=await send_notice(e,'standbyOffer','pending','Verified pending offer',kind='standby')
    assert result['state']=='submitted';e.notifier.send.assert_awaited_once()


async def test_native_message_template_handles_commas_in_the_real_category_shape(offer_engine):
    e=offer_engine;e.raw['box_categories']['name']='HS, Mobility & Strength'
    await e.store.upsert_sessions([e.raw],box_id=10);e.local=await e.store.get_session(701)
    raw=message(e);raw['message']=raw['message'].replace('Movement','HS, Mobility & Strength')
    assert (await route_offer_message(e,raw))['state']=='submitted'
    await policy.process_offers(e,[e.local],[e.raw]);e.notifier.send.assert_awaited_once()


async def test_diagnostics_alias_points_to_the_same_single_provider_receipt(offer_engine,tmp_path):
    import aiosqlite
    from types import SimpleNamespace
    e=offer_engine
    await policy.process_offers(e,[e.local],[e.raw]);await route_offer_message(e,message(e))
    original=await e.store.get_meta(notice_key(e,'boxMessage',42))
    db=await aiosqlite.connect(tmp_path/'delivery.db');db.row_factory=aiosqlite.Row
    await db.execute('CREATE TABLE delivery (event_id TEXT,state TEXT,message_id TEXT)')
    await db.execute('INSERT INTO delivery VALUES (?,?,?)',(original['alias_of'],'sent','provider-receipt-1'));await db.commit()
    e.notifier.discord_delivery=SimpleNamespace(db=db);e.notifier._eligible=lambda kind:['discord']
    try:
        report=await view(e)
        assert len(report['notices'])==2
        assert sorted(n['state'] for n in report['notices'])==['aliased','submitted']
        assert all(n['discord']==[{'state':'sent','has_provider_receipt':True}] for n in report['notices'])
        assert (await (await db.execute('SELECT count(*) FROM delivery')).fetchone())[0]==1
        e.notifier.send.assert_awaited_once()
    finally:await db.close()
