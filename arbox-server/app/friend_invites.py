"""One deliberately selected friend, using Moveom's native invitation route.

Recovered from Moveom 7.2.0 function 30628; this never registers either person.
An uncertain provider response is retained and cannot automatically send again.
"""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from .arbox_client import ArboxError
from .attendees import roster
from .friends import catalog, display_names, occurrence
from .standby_policy import scope


def receipt_key(engine, token, friend_id):
    return f'friend_invite:{scope(engine)}:{token}:{friend_id}'


async def options(s, schedule_id):
    from .native_features import fresh_class
    local = await s.store.get_session(schedule_id)
    if not local or local.get('box_id') != s.syncer.box_id:
        raise HTTPException(404, 'השיעור לא נמצא בסטודיו הזה')
    if local.get('status') == 'cancelled_studio':
        raise HTTPException(409, 'השיעור בוטל על ידי הסטודיו')
    try:
        raw = await fresh_class(s, local)
        known = await catalog(s.rules_engine, fresh=True)
        visible = roster(raw)
    except ArboxError:
        raise HTTPException(502, 'לא ניתן לבדוק את השיעור ורשימת החברים מול Arbox כרגע') from None
    try:
        start = datetime.fromisoformat(str(raw['date'])[:10] + 'T' + str(raw['time'])[:8])
        start = start.replace(tzinfo=ZoneInfo(s.settings.timezone))
    except (KeyError, TypeError, ValueError):
        raise HTTPException(409, 'זמן השיעור לא אומת') from None
    if start <= datetime.now(start.tzinfo):
        raise HTTPException(409, 'אפשר להזמין חבר רק לשיעור שעדיין לא התחיל')
    if raw.get('availability_id') or (raw.get('box_categories') or {}).get('type') == 2:
        raise HTTPException(409, 'האפליקציה אינה מציעה הזמנת חבר לסוג המפגש הזה')
    token = occurrence(raw, raw=True)
    booked = {r.get('user_id') for r in visible['attendees']} if visible['status'] == 'available' else set()
    people = await display_names(s.rules_engine, [r for r in known.values() if r['status'] == 'friends'])
    result = []
    for row in people:
        receipt = await s.store.get_meta(receipt_key(s.rules_engine, token, row['id']))
        state = ('sent' if receipt.get('state') == 'sent' else 'unconfirmed') if receipt else 'ready'
        if row['id'] in booked:
            state = 'booked'
        result.append({k:row.get(k) for k in ('id','name','original_name','nickname','image_url')})
        result[-1].update(invite_state=state, can_invite=state == 'ready')
    return {'studio_id':s.syncer.box_id, 'schedule_id':schedule_id, 'occurrence_token':token,
            'session':{'date':raw['date'], 'start_time':raw['time'], 'end_time':raw.get('end_time'),
                'category_name':(raw.get('box_categories') or {}).get('name') or local.get('category_name'),
                'coach_name':(raw.get('coach') or {}).get('full_name') or (raw.get('coach') or {}).get('name') or local.get('coach_name')},
            'friends':result, 'roster_status':visible['status']}


async def send(s, schedule_id, friend_id, token):
    current = await options(s, schedule_id)
    if current['occurrence_token'] != token:
        raise HTTPException(409, 'פרטי השיעור השתנו. פתחו את ההזמנה מחדש')
    friend = next((r for r in current['friends'] if r['id'] == friend_id), None)
    if not friend or friend_id == s.client.user_id:
        raise HTTPException(409, 'יש לבחור חבר מאושר מהרשימה העדכנית')
    key = receipt_key(s.rules_engine, token, friend_id)
    prior = await s.store.get_meta(key)
    if prior:
        return reply(current, friend_id, prior, duplicate=True)
    if friend['invite_state'] == 'booked':
        raise HTTPException(409, 'החבר כבר רשום לשיעור הזה')
    receipt = {'state':'pending', 'at':datetime.now(timezone.utc).isoformat(timespec='seconds')}
    if not await s.store.claim_notice(key, receipt):
        return reply(current, friend_id, await s.store.get_meta(key) or receipt, duplicate=True)
    try:
        result = await s.client.invite_friend(schedule_id, friend_id)
        # Native function 30628 accepts OK or a successful HTTP null response.
        value = (result.get('data') if isinstance(result, dict) and not result.get('error')
                 and result.get('statusCode',200) == 200 and 'data' in result else result)
        receipt['state'] = 'sent' if value is None or value == 'OK' else 'unconfirmed'
    except ArboxError:
        receipt['state'] = 'unconfirmed'
    await s.store.set_meta(key, receipt)
    return reply(current, friend_id, receipt)


def reply(current, friend_id, receipt, *, duplicate=False):
    state = 'sent' if receipt.get('state') == 'sent' else 'unconfirmed'
    return {'studio_id':current['studio_id'], 'schedule_id':current['schedule_id'],
            'friend_user_id':friend_id, 'state':state, 'duplicate':duplicate,
            'message':'Arbox אישר את שליחת ההזמנה. החבר יוכל לבחור אם להירשם' if state == 'sent' else
                'לא התקבל אישור מ־Arbox. ייתכן שההזמנה נשלחה; למניעת כפילות לא נשלח אותה שוב'}
