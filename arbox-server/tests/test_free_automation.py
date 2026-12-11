"""Synthetic accounts only: no live booking, payment, queue changes or messages."""
import copy
from datetime import date, timedelta
from unittest.mock import AsyncMock

import pytest

from test_native_features import client, booking, api_key
from test_membership_policy import plan, member
from app.arbox_client import ArboxError
from app.quota_planner import plan_quota
from app.rules import PlanningBlocked, RulesEngine


def ready(client, booking):
    booking.raw['enable_registration_time'] = 0
    booking.write.return_value = {**copy.deepcopy(booking.raw), 'user_booked': 123, 'booking_option': 'cancelScheduleUser'}
    client.portal.call(booking.state.store.upsert_sessions, [booking.raw])
    return client.portal.call(booking.state.store.get_session, 701)


def test_explicit_free_pin_books_without_membership_and_never_double_submits(client, booking, monkeypatch):
    local = ready(client, booking)
    engine = booking.state.rules_engine
    monkeypatch.setattr(engine, 'review_plans', AsyncMock())
    monkeypatch.setattr(engine, 'send_calendar_file', AsyncMock())
    regular = AsyncMock(); monkeypatch.setattr(engine, 'perform_membership_action', regular)
    for _ in range(2):
        result = client.post('/api/watchlist', headers=booking.headers,
            json={'schedule_id':701, 'booking_strategy':'free_service', 'allow_standby':False})
        assert result.status_code == 200, result.text
    booking.write.assert_awaited_once_with(701, booking.product, 10)
    regular.assert_not_awaited()
    assert client.portal.call(booking.state.store.get_session, 701)['entry_cost'] == 0


@pytest.mark.parametrize('change', ['price', 'unknown_price', 'multiple', 'location', 'coach', 'duration', 'full', 'closed', 'booked'])
def test_free_automation_fails_closed_without_using_a_membership(client, booking, change):
    local = ready(client, booking)
    if change == 'price': booking.product['price'] = .01
    elif change == 'unknown_price': booking.product.pop('price')
    elif change == 'multiple': booking.raw['box_categories']['membership_types'].append(copy.deepcopy(booking.product))
    elif change == 'location': booking.raw['locations_box_fk'] = 21
    elif change == 'coach': booking.raw['coach']['id'] = 8
    elif change == 'duration': booking.raw['end_time'] = '21:00'
    elif change == 'full': booking.raw['booking_option'] = 'insertStandby'
    elif change == 'closed': booking.raw['enable_registration_time'] = 1
    else: booking.raw['user_booked'] = 99
    with pytest.raises(PlanningBlocked): client.portal.call(booking.state.rules_engine.perform_free_action, local)
    booking.write.assert_not_awaited()


@pytest.mark.parametrize('result', [ArboxError('timeout', transient=True), {'id':701}, 'wrong_studio'])
def test_uncertain_free_write_is_durable_across_new_engine_and_manual_path(client, booking, result):
    local = ready(client, booking)
    if isinstance(result, Exception): booking.write.side_effect = result
    else: booking.write.return_value = ({**booking.write.return_value, 'box_fk':11} if result == 'wrong_studio' else result)
    with pytest.raises((PlanningBlocked, ArboxError)):
        client.portal.call(booking.state.rules_engine.perform_free_action, local)
    e = booking.state.rules_engine
    restarted = RulesEngine(e.store, e.client, e.syncer, e.notifier)
    with pytest.raises(PlanningBlocked): client.portal.call(restarted.perform_free_action, local)
    token = client.get('/api/schedule/701/registration-options', headers=booking.headers).json()['options'][0]['token']
    assert client.post('/api/schedule/701/single-class', headers=booking.headers, json={'token':token}).status_code == 409
    assert booking.write.await_count == 1


def test_free_plan_reserves_no_membership_capacity_but_stays_visible():
    quota = plan_quota([member(10,[1],quota=1)], [], [plan(1,booking_strategy='free_service'),plan(2)], '2026-09')
    assert quota['plan_allocations'] == {'2':10}
    assert quota['plan_states']['1']['state'] == 'free_pending'
    assert quota['planned'] == 2 and quota['planned_without_entry'] == 1
    assert quota['memberships'][0]['planned'] == 1
    assert plan_quota([], [], [plan(1,booking_strategy='free_service')], '2026-09')['plan_states']['1']['state'] == 'free_pending'
    unknown = plan_quota([], [], [plan(1,booking_strategy='free_service')], '2026-09', {'1':{}})
    assert unknown['plan_states']['1']['state'] == 'uncertain'


def test_rules_default_to_membership_and_conflicting_rules_cannot_select_a_payment_route(client, booking):
    local = ready(client, booking)
    regular = {'id':1, 'name':'a', 'mode':'autobook', 'enabled':True, 'categories':['Movement']}
    free = {**regular, 'id':2, 'booking_strategy':'free_service'}
    assert RulesEngine._booking_strategy([regular], local) == 'membership'
    assert RulesEngine._booking_strategy([free], local) == 'free_service'
    assert RulesEngine._booking_strategy([regular,free], local) == 'conflict'
    before = RulesEngine._intent_rule_signature([regular],local)
    assert before == RulesEngine._intent_rule_signature([{**regular,'booking_strategy':'membership'}],local)
    assert before != RulesEngine._intent_rule_signature([free],local)
    result = plan_quota([],[],[plan(1,booking_strategy='conflict')],'2026-09')
    assert result['plan_states']['1']['state'] == 'strategy_conflict'


def test_pin_and_rule_roundtrip_preserve_opt_in_and_reject_invalid_strategy(client, booking, monkeypatch):
    ready(client, booking); e = booking.state.rules_engine
    for method in ('review_plans','watchlist_tick','reconcile_planned_quota'):
        monkeypatch.setattr(e, method, AsyncMock())
    for strategy in ('free_service','membership'):
        assert client.post('/api/watchlist', headers=booking.headers, json={'schedule_id':701,'booking_strategy':strategy}).status_code == 200
        assert client.portal.call(booking.state.store.list_watchlist)[0]['booking_strategy'] == strategy
        rid = client.portal.call(booking.state.store.save_rule, {'name':'Test','booking_strategy':strategy})
        assert next(r for r in client.portal.call(booking.state.store.list_rules) if r['id']==rid)['booking_strategy'] == strategy
    for payload in ({'booking_strategy':'paid'}, {'booking_strategy':'free_service','membership_user_id':99}):
        assert client.post('/api/watchlist', headers=booking.headers, json={'schedule_id':701,**payload}).status_code == 422
    assert client.post('/api/rules', headers=booking.headers, json={'name':'bad','booking_strategy':'paid'}).status_code == 422


def test_recurring_free_rule_uses_free_path_and_no_membership_preflight(client, booking, monkeypatch):
    ready(client, booking); e = booking.state.rules_engine
    client.portal.call(e.store.save_rule, {'name':'Free Movement','mode':'autobook','categories':['Movement'],'booking_strategy':'free_service'})
    regular = AsyncMock(); monkeypatch.setattr(e, 'perform_membership_action', regular)
    monkeypatch.setattr(e, 'send_calendar_file', AsyncMock())
    client.portal.call(e.autobook_tick); client.portal.call(e.autobook_tick)
    booking.write.assert_awaited_once(); regular.assert_not_awaited()
    assert client.portal.call(e.store.get_session, 701)['entry_cost'] == 0


def test_free_pin_has_priority_over_membership_rule_even_when_no_free_offer(client, booking, monkeypatch):
    ready(client, booking); e = booking.state.rules_engine
    booking.product['price'] = 20
    client.portal.call(e.store.save_rule, {'name':'Regular','mode':'autobook','categories':['Movement']})
    client.portal.call(e.store.watch, 701, True, False, None, 'free_service')
    regular = AsyncMock(); monkeypatch.setattr(e, 'perform_membership_action', regular)
    client.portal.call(e.watchlist_tick); client.portal.call(e.autobook_tick)
    booking.write.assert_not_awaited(); regular.assert_not_awaited()
    quota = client.portal.call(e.quota_status)
    assert quota['plan_states']['701']['booking_strategy'] == 'free_service'
    assert quota['plan_allocations'] == {}
