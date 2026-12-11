"""Release old failed-attempt holds only after corroborated, scoped reads.

An absent registration before class is never permission to retry a write.
After both the class and attempt are a day old, two unbooked calendar reads plus
all membership histories can close an attempt with no booking/charge evidence.
"""
import logging
import time
from datetime import datetime, timedelta

from .arbox_client import ArboxError
from .planning_intent import snapshot
from .store import flatten_session

_LOGGER = logging.getLogger(__name__)
SETTLEMENT_DELAY = timedelta(days=1)
CHECK_INTERVAL = 300


def _settled(session, attempted_at, now):
    try:
        start = datetime.fromisoformat(f"{session['date']}T{session['start_time']}")
        end = datetime.fromisoformat(f"{session['date']}T{session['end_time']}")
        if end <= start:
            end += timedelta(days=1)
        attempted = datetime.fromisoformat(attempted_at)
        return max(end, attempted) + SETTLEMENT_DELAY <= now
    except (KeyError, TypeError, ValueError):
        return False


def _unbooked(rows, session, studio, location):
    if not isinstance(rows, list) or not rows:
        return False
    for row in rows:
        if (not isinstance(row, dict) or type(row.get('id')) is not int
                or row.get('box_fk') != studio or row.get('date') != session['date']
                or row.get('locations_box_fk', location) != location):
            return False
    matches = [r for r in rows if r['id'] == session['schedule_id']]
    return (len(matches) == 1
            and all(key in matches[0] and matches[0][key] is None
                    for key in ('user_booked', 'user_in_standby'))
            and snapshot(flatten_session(matches[0], box_id=studio)) == snapshot(session))


async def _confirm(engine, session, mids, histories):
    studio, location = engine.store.active_box_id, engine.syncer.location_id
    if not studio or not location or session.get('box_id') != studio or engine.syncer.box_id != studio:
        return False
    sid, day = session['schedule_id'], session['date']
    if await engine.store.get_training_outcome(sid):
        return False  # Existing attendance/cancellation facts have their own reconciliation.
    cur = await engine.store.db.execute(
        "SELECT 1 FROM training_events WHERE schedule_id=? "
        "AND event_type IN ('booked','rebooked','attended','missed','cancelled_late') LIMIT 1", (sid,))
    if await cur.fetchone():
        return False
    first = await engine.client.schedule_between(studio, location, day, day)
    if not _unbooked(first, session, studio, location):
        return False
    nonempty_history = False
    for mid in sorted(mids):
        groups = histories.get(mid)
        if groups is None:
            groups = await engine.client.membership_schedules(mid)
            histories[mid] = groups
        if not isinstance(groups, dict):
            return False
        for key in ('past', 'future', 'lateCancellation'):
            rows = groups.get(key)
            if not isinstance(rows, list):
                return False
            for row in rows:
                if (not isinstance(row, dict) or type(row.get('id')) is not int
                        or not row.get('date') or row.get('box_fk') != studio
                        or row.get('membership_user_fk') != mid):
                    return False
                nonempty_history = True
                if row['id'] == sid:
                    return False
    if not nonempty_history:
        return False  # A completely empty history can be a degraded upstream response.
    second = await engine.client.schedule_between(studio, location, day, day)
    return (engine.store.active_box_id == studio and engine.syncer.box_id == studio
            and _unbooked(second, session, studio, location))


async def reconcile(engine, histories, *, now):
    """Caller owns the studio/write lock. Never books, cancels or sends a push."""
    store = engine.store
    prefix = engine.membership_policy.key(0)
    key = prefix + ':uncertain'
    pending = await store.get_meta(key) or {}
    if not pending:
        return
    checks_key = prefix + ':uncertain_checks'
    checks = await store.get_meta(checks_key) or {}
    members = await store.get_meta('memberships') or []
    known_mids = {m['id'] for m in members if type(m.get('id')) is int and m['id'] > 0}
    checked = 0
    for sid, operation in sorted(pending.items(), key=lambda item: checks.get(item[0], 0)):
        current = await store.get_session(int(sid)) or {}
        if current.get('user_booked') is not None or current.get('user_in_standby') is not None:
            pending.pop(sid)
            continue
        session = operation.get('session') or {}
        mid = operation.get('membership_user_id')
        if (operation.get('action') not in ('book', 'standby', 'preflight')
                or type(mid) is not int or mid <= 0 or session.get('schedule_id') != int(sid)
                or not _settled(session, operation.get('at'), now) or checked >= 2
                or time.time() - checks.get(sid, 0) < CHECK_INTERVAL):
            continue
        checks[sid] = time.time()
        checked += 1
        try:
            confirmed = await _confirm(engine, session, known_mids | {mid}, histories)
        except (ArboxError, KeyError, TypeError, ValueError) as err:
            _LOGGER.warning('Could not reconcile booking attempt %s: %s', sid, type(err).__name__)
            continue
        if not confirmed:
            continue
        await store.set_meta(prefix + ':uncertain_resolved:' + sid, {
            'checked_at': now.isoformat(), 'session': snapshot(session),
            'membership_user_id': mid, 'action': operation['action'],
            'attempted_at': operation['at'],
            'evidence': 'two_unbooked_day_reads_and_memberships',
            'membership_ids': sorted(known_mids | {mid}),
        })
        # Terminal bookkeeping prevents this old occurrence being retried if
        # the studio later reuses its ID. No attendance or cancellation is invented.
        await store.mark_watch(int(sid), 'not_booked')
        if not await store.autobook_attempted(int(sid)):
            await store.mark_autobook(int(sid), 'not_booked')
        pending.pop(sid)
        await store.set_meta(key, pending)
        await store.log_event('info', 'quota', 'ניסיון הרשמה ישן נסגר והשריון במכסה שוחרר',
            f"{session['date']} · {session['start_time']} · לא נמצאה הרשמה או חיוב בבדיקות Arbox",
            int(sid), notified=True)
    await store.set_meta(key, pending)
    await store.set_meta(checks_key, {sid: stamp for sid, stamp in checks.items() if sid in pending})
