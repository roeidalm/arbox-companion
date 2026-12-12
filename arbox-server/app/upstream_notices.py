"""Durable identities shared by native-feed and inbox notification paths."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime


def notice_key(engine, event_kind, event_id):
    identity = [engine.client.user_id, engine.client.email, event_kind, str(event_id)]
    return "native_notice:" + hashlib.sha256(json.dumps(identity).encode()).hexdigest()


async def alias_notice(engine, source_kind, source_id, target_kind, target_id):
    """Reserve both identities before delivery; the first real attempt wins.

    Never overwrite a real provider attempt, including an uncertain one.
    The caller holds the studio lock and has verified the same native offer.
    """
    from .standby_policy import scope
    source = notice_key(engine, source_kind, source_id)
    target = notice_key(engine, target_kind, target_id)
    prior_source = await engine.store.get_meta(source)
    prior_target = await engine.store.get_meta(target)
    common = {'account_scope': scope(engine), 'state': 'aliased', 'duplicates': 0,
              'at': datetime.now().isoformat(timespec='seconds')}
    dangling_alias = bool(prior_source and prior_source.get('state') == 'aliased' and prior_source.get('alias_of') == target)
    if prior_source and not prior_target and not dangling_alias:
        await engine.store.claim_notice(target, {**common, 'event_kind': target_kind,
            'event_id': str(target_id), 'alias_of': source})
    elif not prior_source:
        await engine.store.claim_notice(source, {**common, 'event_kind': source_kind,
            'event_id': str(source_id), 'alias_of': target})
    return bool(prior_target or prior_source and not dangling_alias)


async def send_notice(engine, event_kind, event_id, message, *, kind="studio", schedule_id=None):
    # Branded connections share user and event ids. Keep personal text out of
    # the receipt, and claim atomically before any external delivery attempt.
    key = notice_key(engine, event_kind, event_id)
    from .standby_policy import scope
    from .notification_context import native_notice
    try:
        account_scope = scope(engine)
    except AttributeError:
        account_scope = None  # A legacy/initializing caller cannot attribute diagnostics.
    receipt = {"account_scope": account_scope, "duplicates": 0, "state": "claimed", "event_kind": event_kind, "event_id": str(event_id),
               "at": datetime.now().isoformat(timespec="seconds")}
    if not await engine.store.claim_notice(key, receipt):
        prior = await engine.store.get_meta(key) or {}
        prior["duplicates"] = prior.get("duplicates", 0) + 1
        await engine.store.set_meta(key, prior)
        return {"state": "duplicate", "previous_state": prior.get("state")}
    token = native_notice.set(key)
    try:
        accepted = await engine.notifier.send(message, kind=kind)
    except Exception:
        receipt["state"] = "unconfirmed"
        await engine.store.set_meta(key, receipt)
        raise
    finally:
        native_notice.reset(token)
    # True can mean durably queued. Provider receipts prove actual delivery.
    receipt["state"] = "submitted" if accepted else "unconfirmed"
    await engine.store.set_meta(key, receipt)
    await engine.store.log_event("info" if accepted else "warn", "notify",
        "התראת מקור הועברה לערוצים" if accepted else "מסירת התראת מקור לא אושרה",
        f"{event_kind}:{event_id} · אין ניסיון שליחה כפול", schedule_id)
    return {"state": receipt["state"]}
