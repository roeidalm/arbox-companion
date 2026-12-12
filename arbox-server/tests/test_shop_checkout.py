"""The hosted-payment handoff never buys anything or treats a return as payment."""
from unittest.mock import AsyncMock
import pytest
from test_native_features import client, api_key, booking
from app import native_features as native
from app.arbox_client import ArboxError


@pytest.fixture
def shop_flow(client, booking, monkeypatch):
    s = booking.state
    product = {'id': 8, 'box_fk': 10, 'location_box_fk': 20, 'name': 'Jam Pass (x1)',
               'price': 45, 'sessions': 1, 'active': 1}
    monkeypatch.setattr(s.client, 'shop', AsyncMock(return_value={'session':[product]}))
    monkeypatch.setattr(s.client, 'membership_details', AsyncMock(return_value=product))
    monkeypatch.setattr(s.client, 'studio_locations', AsyncMock(return_value=[{
        'id':10,'external_url_id':'Studio','locations_box':[{'id':20}]}]))
    old = {'id':101,'membership_type_id':8,'plan':'Jam Pass (x1)','sessions_left':0,
           'active':True,'card_ends':'sensitive','card_exp':'sensitive'}
    client.portal.call(s.store.set_meta, 'memberships', [old])
    refresh = AsyncMock()
    monkeypatch.setattr(s.rules_engine, 'refresh_membership_inventory', refresh)
    return s, product, old, refresh


def prepare(client, booking):
    result = client.post('/api/community/shop/8/checkout',headers=booking.headers,json={})
    assert result.status_code == 200,result.text
    return result.json()


def check(client, booking, token):
    return client.post('/api/community/shop/checkout/check',headers=booking.headers,json={'token':token})


def test_catalog_and_handoff_do_not_expose_payment_cards_or_buy(client, booking, shop_flow):
    s, product, old, refresh = shop_flow
    response = client.get('/api/community/shop',headers=booking.headers)
    assert response.status_code == 200
    assert 'sensitive' not in response.text and 'card_ends' not in response.text
    data = prepare(client,booking)
    assert data['state']=='pending' and data['item']['id']==8
    assert data['portal_url']=='https://studio.web.arboxapp.com/membership?lang=he&whitelabel=Arbox&location=20'
    assert set(data)=={'studio_id','token','item','portal_url','created','state','matched'}
    refresh.assert_awaited_once_with(force=True)
    booking.write.assert_not_awaited()
    # Reopening the app retains the pending purchase without a browser token.
    restored = client.get('/api/community/shop',headers=booking.headers).json()['pending_checkout']
    assert restored['token']==data['token'] and 'before_ids' not in restored


def test_only_new_exact_product_inventory_is_reported_as_added(client, booking, shop_flow):
    s, product, old, refresh = shop_flow
    data = prepare(client,booking)
    for members in [[old], [{**old,'sessions_left':5}], [{**old,'id':102,'membership_type_id':9}],
                    [{**old,'id':102,'membership_type_id':'8'}]]:
        client.portal.call(s.store.set_meta,'memberships',members)
        result = check(client,booking,data['token'])
        assert result.status_code==200,result.text
        assert result.json()['state']=='pending' and result.json()['matched']==[]
    client.portal.call(s.store.set_meta,'memberships',[old,{**old,'id':103,'sessions_left':1}])
    for _ in range(2):
        result = check(client,booking,data['token'])
        assert result.json()['state']=='found'
        assert [m['id'] for m in result.json()['matched']]==[103]
        assert 'sensitive' not in result.text
    booking.write.assert_not_awaited()


def test_retry_keeps_original_baseline_even_if_new_card_arrives(client, booking, shop_flow):
    s, product, old, refresh = shop_flow
    first=prepare(client,booking)
    client.portal.call(s.store.set_meta,'memberships',[old,{**old,'id':102}])
    product['price']=50
    second=prepare(client,booking)
    assert first['token']==second['token'] and second['item']['price']==50
    refresh.assert_awaited_once()
    assert check(client,booking,first['token']).json()['state']=='found'


def test_unauthenticated_other_studio_account_or_stale_intent_cannot_check(client, booking, shop_flow, monkeypatch):
    s, *_ = shop_flow
    data=prepare(client,booking)
    assert client.post('/api/community/shop/8/checkout',json={}).status_code==401
    assert client.post('/api/community/shop/checkout/check',json={'token':data['token']}).status_code==401
    wrong={**booking.headers,'X-Arbox-Studio-Id':'11'}
    assert client.post('/api/community/shop/checkout/check',headers=wrong,json={'token':data['token']}).status_code==409
    original=s.client.user_id
    monkeypatch.setattr(s.client.legacy,'user_id',9876)
    assert check(client,booking,data['token']).status_code==409
    monkeypatch.setattr(s.client.legacy,'user_id',original)
    assert check(client,booking,'x'*32).status_code==409
    moment=data['created']
    monkeypatch.setattr(native.time,'time',lambda:moment+native.CHECKOUT_SECONDS)
    assert check(client,booking,data['token']).status_code==409


@pytest.mark.parametrize('change',['other_product','other_studio','other_location','deleted','class_linked','no_portal','refresh_failed'])
def test_invalid_checkout_never_produces_a_payment_or_saved_intent(client,booking,shop_flow,change):
    s,product,old,refresh=shop_flow
    if change=='other_product':s.client.shop.return_value={}
    elif change=='other_studio':s.client.membership_details.return_value={**product,'box_fk':11}
    elif change=='other_location':s.client.membership_details.return_value={**product,'location_box_fk':21}
    elif change=='deleted':product['deleted_at']='2026-12-01'
    elif change=='class_linked':s.client.shop.return_value={'trial':[product]}
    elif change=='no_portal':s.client.studio_locations.return_value=[]
    else:refresh.side_effect=ArboxError('offline')
    result=client.post('/api/community/shop/8/checkout',headers=booking.headers,json={})
    assert result.status_code in (404,409,502),result.text
    assert client.portal.call(s.store.get_meta,native.checkout_key(s)) is None
    booking.write.assert_not_awaited()


def test_refresh_failure_leaves_pending_intent_recoverable(client,booking,shop_flow):
    s,product,old,refresh=shop_flow
    data=prepare(client,booking)
    refresh.side_effect=ArboxError('offline')
    result=check(client,booking,data['token'])
    assert result.status_code==502 and 'אין צורך לשלם שוב' in result.json()['detail']
    assert client.portal.call(s.store.get_meta,native.checkout_key(s))['token']==data['token']


def test_dismissing_only_clears_the_matching_comparison_and_never_cancels_a_card(client,booking,shop_flow):
    s,product,old,refresh=shop_flow
    data=prepare(client,booking)
    path='/api/community/shop/checkout/dismiss'
    assert client.post(path,headers=booking.headers,json={'token':'wrong'*8}).status_code==409
    assert client.post(path,headers=booking.headers,json={'token':data['token']}).status_code==200
    assert client.portal.call(s.store.get_meta,native.checkout_key(s)) is None
    assert client.portal.call(s.store.get_meta,'memberships')==[old]
    refresh.assert_awaited_once()
    booking.write.assert_not_awaited()
