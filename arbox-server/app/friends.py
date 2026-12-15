"""Account/studio-scoped friendships and privacy-respecting class presence.

Only accepted friends count. Baselines never send historical join notices.
Stored presence contains ids and occurrence fingerprints, not member profiles.
"""
from __future__ import annotations
import hashlib
import json
import time
from datetime import date, datetime, timedelta

from .arbox_client import ArboxError
from .attendees import roster
from .standby_policy import scope
from .upstream_notices import send_notice

INTERVAL_MINUTES = 3
FRESH_SECONDS = 10 * 60


def nickname_key(engine):
    # A personal name follows the same member across studios in this account.
    identity = [engine.client.user_id, engine.client.email, engine.client.whitelabel]
    return 'friend_nicknames:' + hashlib.sha256(json.dumps(identity).encode()).hexdigest()


async def nicknames(engine):
    return await engine.store.get_meta(nickname_key(engine)) or {}


async def display_names(engine, rows, *, id_field='id'):
    saved = await nicknames(engine)
    return [{**row, 'original_name': row.get('original_name', row['name']),
             'nickname': saved.get(str(row.get(id_field))),
             'name': saved.get(str(row.get(id_field))) or row.get('original_name', row['name'])}
            for row in rows]


def positive(value):
    return type(value) is int and value > 0


def occurrence(row, *, raw=False):
    values = [row.get('id' if raw else 'schedule_id'), row.get('date'),
              str(row.get('time' if raw else 'start_time') or '')[:5], str(row.get('end_time') or '')[:5],
              (row.get('box_categories') or {}).get('id') if raw else row.get('category_id'),
              (row.get('coach') or {}).get('id') if raw else row.get('coach_id')]
    return hashlib.sha256(json.dumps(values).encode()).hexdigest()[:32]


async def catalog(engine, *, fresh=False):
    from .native_features import friend
    key = scope(engine)
    cache = getattr(engine, '_friend_catalog', {})
    saved = cache.get(key)
    if not fresh and saved and time.time() - saved['at'] < FRESH_SECONDS:
        return saved['rows']
    raw = await engine.client.friend_connections()
    if not isinstance(raw, list):
        raise ArboxError('Unexpected friend list')
    result = {}
    for row in raw:
        item = friend(row, existing=True, current_user_id=engine.client.user_id) if isinstance(row, dict) else None
        if item and item['id'] != engine.client.user_id:
            result[item['id']] = item
    # Profile lists only accepted friends. The inbox supplies candidate ids,
    # never proof that a historical request is still pending. Resolve each
    # candidate through the native read-only relationship endpoint.
    center = await engine.client.notification_center()
    messages = center.get('data') if isinstance(center, dict) else None
    if not isinstance(messages, list):
        raise ArboxError('Unexpected friend request inbox')
    candidates = set(result)
    for message in messages:
        if (isinstance(message, dict) and message.get('action') in ('friendRequest','friendRequestAccepted')
                and not message.get('deleted_at') and not message.get('removed')):
            uid = (message.get('friend_user') or {}).get('id')
            if positive(uid) and uid != engine.client.user_id:
                candidates.add(uid)
    candidates.update(await engine.store.get_meta('friend_targets:' + key) or [])
    for offset in range(0, len(candidates), 100):
        requested = sorted(candidates)[offset:offset+100]
        resolved = await engine.client.friend_relations(requested)
        for row in resolved:
            item = friend(row, current_user_id=engine.client.user_id) if isinstance(row, dict) else None
            if item and item['id'] in requested:
                if item['status'] in ('friends','sent','received'):
                    result[item['id']] = item
                else:
                    result.pop(item['id'], None)
    cache[key] = {'at': time.time(), 'rows': result}
    engine._friend_catalog = cache
    return result


async def preference(engine):
    saved = await engine.store.get_meta('friend_policy:' + scope(engine))
    return saved if isinstance(saved, dict) else {'notify_shared_classes': True}


async def observe(engine, rows, *, known=None):
    """Consume a verified schedule read, holding the shared studio lock."""
    if not isinstance(rows, list):
        raise ArboxError('Unexpected schedule')
    known = known if known is not None else await catalog(engine)
    accepted = {row['id']: row for row in await display_names(engine, list(known.values()))
                if row['status'] == 'friends'}
    key = scope(engine)
    previous = await engine.store.get_meta('friend_presence:' + key) or {}
    now = time.time()
    old_catalog = set(previous.get('friend_ids', []))
    recent = 0 <= now - previous.get('at', 0) < FRESH_SECONDS
    sessions = dict(previous.get('sessions', {}))
    notices = []
    for row in rows:
        if (not isinstance(row, dict) or not positive(row.get('id'))
                or row.get('box_fk') != engine.syncer.box_id
                or row.get('locations_box_fk') != engine.syncer.location_id):
            continue
        sid = str(row['id']); fingerprint = occurrence(row, raw=True)
        visible = roster(row)
        found = sorted({p['user_id'] for p in visible['attendees']
                        if p.get('user_id') in accepted}) if visible['status'] == 'available' else []
        mine = row.get('user_booked') is not None
        old = sessions.get(sid) or {}
        if (recent and visible['status'] == 'available' and old.get('status') == 'available'
                and old.get('occurrence') == fingerprint and mine
                and str(row.get('date', '')) + 'T' + str(row.get('time', '')) > datetime.now().isoformat()):
            for uid in set(found) - set(old.get('ids', [])):
                if uid in old_catalog:
                    notices.append((row, uid, fingerprint))
        sessions[sid] = {'occurrence': fingerprint, 'date': row.get('date'), 'ids': found,
                         'mine': mine, 'status': visible['status'], 'at': now}
    # Bound the persisted snapshot to the currently useful horizon.
    start = date.today().isoformat(); end = (date.today() + timedelta(days=31)).isoformat()
    sessions = {sid: row for sid, row in sessions.items() if start <= str(row.get('date', '')) <= end}
    await engine.store.set_meta('friend_presence:' + key,
        {'at': now, 'friend_ids': sorted(accepted), 'sessions': sessions})
    if not (await preference(engine))['notify_shared_classes']:
        return
    for row, uid, fingerprint in notices:
        person = accepted[uid]['name']
        category = (row.get('box_categories') or {}).get('name') or 'האימון'
        message = (f"{person} נרשם/ה גם לאימון שלך 👥\n{category}\n"
                   f"{row['date']} · {str(row.get('time') or '')[:5]}")
        # One notice per accepted friend and exact class occurrence, including
        # after restart, cancellation/rejoining, and repeated polling.
        await send_notice(engine, 'friend_joined_class', f'{key}:{fingerprint}:{uid}', message,
                          kind='studio', schedule_id=row['id'])


async def annotate(engine, rows):
    """Only owner-authorized callers may expose personal friend presence."""
    key = scope(engine)
    cache = getattr(engine, '_friend_catalog', {}).get(key) or {}
    known = cache.get('rows', {})
    accepted = {row['id']: row for row in await display_names(engine, list(known.values()))
                if row['status'] == 'friends'}
    saved = await engine.store.get_meta('friend_presence:' + key) or {}
    for row in rows:
        row.pop('friends', None)
        item = saved.get('sessions', {}).get(str(row['schedule_id'])) or {}
        age = time.time() - item.get('at', 0)
        if (item.get('occurrence') != occurrence(row) or item.get('status') != 'available'
                or not 0 <= age < FRESH_SECONDS):
            continue
        people = [{'id': uid, 'name': accepted[uid]['name']} for uid in item.get('ids', []) if uid in accepted]
        if people:
            row['friends'] = {'count': len(people), 'people': people, 'checked_at': item['at'],
                              'together': row.get('user_booked') is not None}
    return rows


async def refresh(engine):
    known = await catalog(engine, fresh=True)
    if not any(r['status'] == 'friends' for r in known.values()):
        await engine.store.set_meta('friend_presence:' + scope(engine),
            {'at': time.time(), 'friend_ids': [], 'sessions': {}})
        return
    start = date.today(); end = start + timedelta(days=30)
    rows = await engine.client.schedule_between(engine.syncer.box_id, engine.syncer.location_id,
                                               start.isoformat(), end.isoformat())
    await observe(engine, rows, known=known)
