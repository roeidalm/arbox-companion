"""Explicit zero-price automation. Never falls back to a purchased membership."""
from datetime import datetime

from fastapi import HTTPException

from .arbox_client import ArboxError
from .native_features import fresh_class, offer_product, zero_price, identity
from .store import flatten_session
from .rules import PlanningBlocked, registration_open


async def book(engine, local):
    sid = local['schedule_id']
    account = engine.membership_policy.key(0)
    key = account + ':uncertain'
    pending = await engine.store.get_meta(key) or {}
    if str(sid) in pending:
        raise PlanningBlocked('תוצאת הרשמה קודמת בבירור — לא נשלח ניסיון נוסף')
    outcome = await engine.store.get_training_outcome(sid)
    if outcome and outcome['status'] in ('cancelled_studio', 'cancelled_unknown'):
        raise PlanningBlocked('נדרש בירור לגבי ביטול קודם לפני הרשמה חדשה')
    if await engine.store.intent_change(local):
        raise PlanningBlocked('פרטי האימון השתנו — נדרש אישור מחדש')
    try:
        raw = await fresh_class(engine, local)
    except HTTPException as err:
        raise PlanningBlocked(str(err.detail)) from err
    fresh = flatten_session(raw, box_id=engine.syncer.box_id)
    if (raw.get('user_booked') is not None or raw.get('user_in_standby') is not None
            or not registration_open(fresh, datetime.now())[0]):
        raise PlanningBlocked('ההרשמה אינה פתוחה או שכבר קיימת הרשמה/המתנה')
    if engine.membership_policy.key(0) != account:
        raise PlanningBlocked('החשבון השתנה — נדרש לבדוק את התכנון מחדש')
    product = offer_product(raw, engine.syncer.location_id)
    if not product or not zero_price(product.get('price')):
        raise PlanningBlocked('אין כרגע הצעת שיעור מאומתת ב־0 ₪. לא ייעשה שימוש במנוי ולא תתבצע רכישה בתשלום')
    # Persist before the only write. Timeouts and process termination cannot
    # turn the next tick into another purchase; manual booking uses this key too.
    pending[str(sid)] = {'membership_user_id': None, 'action': 'book',
        'booking_strategy': 'free_service', 'at': datetime.now().isoformat(),
        'session': {k: v for k, v in local.items() if k != 'raw_json'}}
    await engine.store.set_meta(key, pending)
    try:
        updated = await engine.client.book_single_class(sid, product, engine.syncer.box_id)
    except ArboxError as err:
        if not err.transient:
            pending.pop(str(sid), None)
            await engine.store.set_meta(key, pending)
        raise
    if (not isinstance(updated, dict) or identity(updated, raw=True) != identity(local)
            or updated.get('box_fk') != engine.syncer.box_id
            or updated.get('locations_box_fk') != engine.syncer.location_id
            or type(updated.get('user_booked')) is not int or updated['user_booked'] <= 0):
        raise PlanningBlocked('תוצאת ההרשמה אינה ודאית — לא יישלח ניסיון נוסף')
    updated['_confirmed_entry_cost'] = 0
    await engine.store.upsert_sessions([updated])
    await engine.store.record_booking_success(sid, 'book', 'single_class')
    pending.pop(str(sid), None)
    await engine.store.set_meta(key, pending)
    await engine.store.set_meta('quota_cache', None)
    return updated, None
