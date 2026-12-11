"""Durable identities shared by native-feed and inbox notification paths."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime


async def send_notice(engine, event_kind, event_id, message, *, kind="studio", schedule_id=None):
    # Branded connections share user and event ids. Keep personal text out of
    # the receipt, and claim atomically before any external delivery attempt.
    identity = [engine.client.user_id, engine.client.email, event_kind, str(event_id)]
    key = "native_notice:" + hashlib.sha256(json.dumps(identity).encode()).hexdigest()
    receipt = {"state": "claimed", "event_kind": event_kind, "event_id": str(event_id),
               "at": datetime.now().isoformat(timespec="seconds")}
    if not await engine.store.claim_notice(key, receipt):
        prior = await engine.store.get_meta(key) or {}
        return {"state": "duplicate", "previous_state": prior.get("state")}
    try:
        accepted = await engine.notifier.send(message, kind=kind)
    except Exception:
        receipt["state"] = "unconfirmed"
        await engine.store.set_meta(key, receipt)
        raise
    # True can mean durably queued. Provider receipts prove actual delivery.
    receipt["state"] = "submitted" if accepted else "unconfirmed"
    await engine.store.set_meta(key, receipt)
    await engine.store.log_event("info" if accepted else "warn", "notify",
        "התראת מקור הועברה לערוצים" if accepted else "מסירת התראת מקור לא אושרה",
        f"{event_kind}:{event_id} · אין ניסיון שליחה כפול", schedule_id)
    return {"state": receipt["state"]}
