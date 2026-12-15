"""Persist source availability separately from notification delivery receipts."""
from __future__ import annotations

import time
from datetime import datetime, timezone

from .standby_policy import scope
from .arbox_client import ArboxAuthError

GRACE_SECONDS = 10 * 60
LABELS = {'feed': 'פיד ההודעות של Arbox', 'inbox': 'מרכז ההתראות של Arbox'}


def timestamp(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat(timespec='seconds')


async def record(engine, source, error=None):
    if source not in LABELS:
        raise ValueError('Unknown upstream source')
    key = 'upstream_health:' + scope(engine) + ':' + source
    previous = await engine.store.get_meta(key) or {}
    now = time.time()
    current = {**previous, 'checked_at':timestamp(now)}
    if error is None:
        current.update(state='ok', last_success_at=timestamp(now), failures=0,
                       first_failure=None, warned=False, error=None, status_code=None)
        await engine.store.set_meta(key, current)
        if previous.get('warned'):
            await engine.store.log_event('info', 'studio', LABELS[source] + ' חזר לפעול',
                'הקריאה הבאה הצליחה. המידע שנשמר בזמן התקלה לא נמחק', tag='upstream:'+source)
        return current
    code = getattr(error, 'status', None)
    # Never persist an upstream body, URL, token or exception text here.
    urgent = code in (401,403) or isinstance(error,ArboxAuthError)
    description = ('שגיאת שרת אצל Arbox' if isinstance(code,int) and code >= 500
                   else 'ההתחברות ל־Arbox דורשת בדיקה' if urgent
                   else 'לא התקבלה תשובה תקינה מ־Arbox')
    current.update(state='failed', last_failure_at=timestamp(now),
                   failures=previous.get('failures',0)+1,
                   first_failure=previous.get('first_failure') if previous.get('state') == 'failed' else now,
                   error=description, status_code=code if isinstance(code,int) else None)
    should_warn = not previous.get('warned') and (urgent or (
        current['failures'] >= 3 and now - current['first_failure'] >= GRACE_SECONDS))
    current['warned'] = bool(previous.get('warned') or should_warn)
    # Persist before notifying, so another poll/restart cannot repeat this warning.
    await engine.store.set_meta(key,current)
    detail = description + (f' (HTTP {code})' if isinstance(code,int) else '') + '. הבדיקה תתבצע שוב במחזור הבא'
    if should_warn:
        await engine.store.log_event('warn','studio',
            LABELS[source] + (' דורש התחברות מחדש' if urgent else ' אינו זמין כבר כמה בדיקות רצופות'),
            detail, tag='upstream:'+source)
    elif previous.get('state') != 'failed':
        await engine.store.log_event('info','studio','תקלה זמנית בקריאת ' + LABELS[source],
            detail, tag='upstream:'+source)
    return current


async def view(engine):
    result = {}
    for source in LABELS:
        value = await engine.store.get_meta('upstream_health:' + scope(engine) + ':' + source)
        result[source] = value
    return result
