"""Durable waitlist follow-up and verified aliases for native offer messages."""
from datetime import datetime
from zoneinfo import ZoneInfo
import json
import re

from .arbox_client import ArboxError
from . import standby_policy as policy
from .upstream_notices import alias_notice, notice_key

OFFER_TEXT = re.compile(
    r"Great news!\s+You've got a spot available for (?P<name>.{1,200}?), "
    r"scheduled on (?P<time>\d{2}:\d{2}) on (?P<date>\d{2}/\d{2}/\d{4})\. "
    r"To secure your participation, please enter the application and confirm "
    r"before the deadline of (?P<deadline>\d{2}:\d{2})", re.IGNORECASE)


async def remember_offer(engine, local, pending):
    key = policy.offer_key(engine, local, pending)
    meta_key = f'standby_offer_evidence:{policy.scope(engine)}:{key}'
    previous = await engine.store.get_meta(meta_key) or {}
    await engine.store.set_meta(meta_key, {
        'key': key, 'schedule_id': local['schedule_id'],
        'occurrence_token': policy.occurrence_token(local),
        'waiting_id': pending['waiting_id'], 'deadline': pending['deadline'].isoformat(),
        'start': pending['start'].isoformat(),
        'first_seen': previous.get('first_seen') or policy.now().isoformat(),
    })
    return key


def parsed_message(engine, raw):
    if (raw.get('action') != 'boxMessage' or raw.get('type') != 'push'
            or raw.get('box_fk') != engine.syncer.box_id
            or type(raw.get('user_fk')) is not int or raw.get('user_fk') != engine.client.user_id
            or (raw.get('locations_box') or {}).get('id') not in (None, engine.syncer.location_id)):
        return None
    match = OFFER_TEXT.fullmatch(str(raw.get('message') or '').strip())
    if not match:
        return None
    try:
        result = match.groupdict()
        result['date'] = datetime.strptime(result['date'], '%d/%m/%Y').date().isoformat()
        result['created'] = policy.instant(raw.get('created_at'), ZoneInfo(engine.settings.timezone))
        datetime.strptime(result['time'], '%H:%M')
        datetime.strptime(result['deadline'], '%H:%M')
        return result
    except (ValueError, TypeError):
        return None


async def route_offer_message(engine, raw):
    """A native notification is an alias, never authority to accept a place."""
    parsed = parsed_message(engine, raw)
    if not parsed:
        return None
    locals_ = [s for s in await engine.store.get_sessions(date_from=parsed['date'], date_to=parsed['date'])
               if s.get('box_id') == engine.syncer.box_id and s.get('category_name') == parsed['name']
               and str(s.get('start_time'))[:5] == parsed['time']]
    if len(locals_) != 1:
        return None
    local = locals_[0]
    tz = ZoneInfo(engine.settings.timezone)
    cur = await engine.store.db.execute('SELECT value FROM meta WHERE key LIKE ?',
                                       (f'standby_offer_evidence:{policy.scope(engine)}:%',))
    matches = []
    for row in await cur.fetchall():
        item = json.loads(row['value'])
        if item.get('schedule_id') != local['schedule_id'] or item.get('occurrence_token') != policy.occurrence_token(local):
            continue
        try:
            deadline = policy.instant(item['deadline'], tz)
            seen = policy.instant(item['first_seen'], tz)
            if (deadline.astimezone(tz).strftime('%H:%M') == parsed['deadline']
                    and parsed['created'] < deadline
                    and abs((seen - parsed['created']).total_seconds()) <= 900):
                matches.append(item)
        except (ValueError, TypeError, KeyError):
            continue
    fresh = None
    if not matches and policy.positive(local.get('user_in_standby')):
        try:
            rows = await engine.client.schedule_between(engine.syncer.box_id, engine.syncer.location_id,
                                                        local['date'], local['date'])
        except ArboxError:
            return None  # Preserve the original notice when verification is unavailable.
        fresh = next((r for r in rows if r.get('id') == local['schedule_id']), None)
        pending = policy.offer(engine, fresh, local)
        if (pending and pending['deadline'].astimezone(tz).strftime('%H:%M') == parsed['deadline']
                and parsed['created'] < pending['deadline']
                and abs((policy.now() - parsed['created']).total_seconds()) <= 900):
            key = await remember_offer(engine, local, pending)
            matches = [{'key': key}]
    if len(matches) != 1:
        return None
    key = matches[0]['key']
    existed = await alias_notice(engine, 'boxMessage', raw['id'], 'standbyOffer', key)
    if fresh is not None:
        # Only the existing acceptance path can act, after fresh native
        # allocation, account, occurrence, deadline and effective-policy checks.
        await policy.process_offers(engine, [local], [fresh])
    target_key = notice_key(engine, 'standbyOffer', key)
    receipt = await engine.store.get_meta(target_key) or {}
    current = await engine.store.get_session(local['schedule_id']) or {}
    if not receipt and policy.positive(current.get('user_booked')):
        promoted = notice_key(engine, 'standbyPromotion', f"{local['schedule_id']}:{current['user_booked']}")
        if await engine.store.get_meta(promoted):
            receipt = {'state':'aliased','account_scope':policy.scope(engine),'event_kind':'standbyOffer',
                       'event_id':key,'at':policy.now().isoformat(),'alias_of':promoted,'duplicates':0}
            await engine.store.claim_notice(target_key, receipt)
    return {'state': 'duplicate' if existed else 'submitted' if receipt.get('state') in ('submitted', 'aliased') else 'unconfirmed',
            'previous_state': receipt.get('state')}


async def followups(engine):
    """Retain an observed queue entry across a transient unbooked response.

    Any sync source can consume the instantaneous wait -> booked transition.
    The append-only lifecycle, rather than that edge, remains authoritative.
    Existing bookings are reconciled silently on first upgrade.
    """
    from .standby_diagnostics import decision
    today = policy.now().astimezone(ZoneInfo(engine.settings.timezone)).date().isoformat()
    sessions = await engine.store.get_sessions(date_from=today)
    for session in sessions:
        if policy.positive(session.get('user_in_standby')) and session.get('user_booked') is None:
            await engine.store.record_booking_success(session['schedule_id'], 'standby', 'standby_sync', session.get('membership_user_id'))
    latest = await engine.store.pending_standby_followups()
    indexed = {s['schedule_id']: s for s in sessions}
    seed_key = 'standby_followups_seeded:' + policy.scope(engine)
    seeded = bool(await engine.store.get_meta(seed_key))
    watching = []
    for event in latest:
        local = indexed.get(event['schedule_id'])
        if not local or not policy.positive(event.get('booking_id')):
            continue
        try:
            start = policy.instant(f"{local['date']}T{local['start_time']}", ZoneInfo(engine.settings.timezone))
        except (ValueError, TypeError, KeyError):
            continue
        if policy.positive(local.get('user_booked')):
            if seeded:
                await engine.on_standby_promoted(local)
            else:
                await engine.store.record_booking_success(local['schedule_id'], 'book', 'standby_reconciliation', local.get('membership_user_id'))
                await decision(engine, local, 'booked', reason='הרשמה קיימת אומתה מול הסטודיו; תיעוד ההמתנה עודכן ללא שליחה היסטורית')
        elif start > policy.now():
            watching.append({**local, 'user_in_standby': local.get('user_in_standby') or event['booking_id']})
    await engine.store.set_meta(seed_key, True)
    return watching
