"""Member-selected acceptance of an allocated waitlist offer.

Moveom 7.2.0: own standby_state=2 + time_to_approval, then
scheduleStandby/approvalResponse. An empty place is never an offer.
"""
from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from .arbox_client import ArboxError
from .upstream_notices import send_notice

DEFAULT = {"mode": "notify", "min_hours_before": 4.0}
MODES = {"notify", "always", "before_cutoff"}


def now():
    return datetime.now(timezone.utc)


def scope(engine):
    identity = [engine.client.user_id, engine.client.email,
                engine.client.whitelabel, engine.syncer.box_id, engine.syncer.location_id]
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()


async def get_policy(engine):
    value = await engine.store.get_meta("standby_policy:" + scope(engine))
    try:
        return validate(value)
    except ValueError:
        return dict(DEFAULT)


def validate(value):
    if (not isinstance(value, dict) or set(value) != set(DEFAULT)
            or not isinstance(value.get("mode"), str) or value["mode"] not in MODES):
        raise ValueError("יש לבחור אופן אישור תקין")
    hours = value["min_hours_before"]
    if type(hours) not in (int, float) or not math.isfinite(hours) or not 0 <= hours <= 720:
        raise ValueError("מספר השעות חייב להיות בין 0 ל־720")
    return {"mode": value["mode"], "min_hours_before": float(hours)}


async def save_policy(engine, value):
    policy = validate(value)
    await engine.store.set_meta("standby_policy:" + scope(engine), policy)
    return policy


def occurrence_token(local):
    fields = [local['schedule_id'], local['date'], str(local.get('start_time'))[:5],
              str(local.get('end_time'))[:5], local.get('category_id'), local.get('coach_id')]
    return hashlib.sha256(json.dumps(fields).encode()).hexdigest()


def class_key(engine, local):
    return f"standby_class_policy:{scope(engine)}:{local['schedule_id']}"


async def class_policy(engine, local):
    studio = await get_policy(engine)
    saved = await engine.store.get_meta(class_key(engine, local))
    result = {'studio_policy': studio, 'policy': None, 'effective_policy': studio, 'source': 'studio',
              'occurrence_token': occurrence_token(local)}
    if saved is not None:
        try:
            override = validate(saved['policy'])
            if saved['occurrence_token'] != result['occurrence_token']:
                raise ValueError('Class changed')
            result.update(policy=override, effective_policy=override, source='class')
        except (ValueError, TypeError, KeyError):
            # A changed occurrence must not silently inherit an automatic
            # studio default. Ask for a new decision on its current details.
            result.update(policy=dict(DEFAULT), effective_policy=dict(DEFAULT), source='changed')
    return result


async def save_class_policy(engine, local, value):
    if value == {'mode': 'inherit'}:
        await engine.store.set_meta(class_key(engine, local), None)
    else:
        override = validate(value)
        await engine.store.set_meta(class_key(engine, local), {
            'policy': override, 'occurrence_token': occurrence_token(local)})
    return await class_policy(engine, local)


def instant(value, tz):
    if not isinstance(value, str) or len(value) > 50 or "T" not in value and " " not in value:
        raise ValueError("Unknown instant")
    result = datetime.fromisoformat(value)
    # The native app parses unzoned deadlines in local time, just like class
    # start times. Fail closed for nonexistent or ambiguous DST wall times.
    if result.tzinfo is None:
        a, b = result.replace(tzinfo=tz, fold=0), result.replace(tzinfo=tz, fold=1)
        if a.utcoffset() != b.utcoffset():
            raise ValueError("Ambiguous local time")
        if a.astimezone(timezone.utc).astimezone(tz).replace(tzinfo=None) != result:
            raise ValueError("Nonexistent local time")
        result = a
    return result.astimezone(timezone.utc)


def preview(engine, local, policy):
    """Hypothetical allocated offer now; not evidence of a vacant place."""
    moment = now()
    result = {'server_now': moment.isoformat(), 'timezone': engine.settings.timezone,
              'decision': 'notify', 'reason': 'לפי הבחירה השמורה תישלח הודעה לאישור ידני',
              'hypothetical': True}
    try:
        start = instant(f"{local['date']}T{local['start_time']}", ZoneInfo(engine.settings.timezone))
    except (ValueError, TypeError, KeyError):
        return {**result, 'reason': 'לא ניתן לאמת את זמן השיעור — נדרש אישור ידני'}
    cutoff = start - timedelta(hours=policy['min_hours_before'])
    result.update(start_at=start.isoformat(), cutoff_at=cutoff.isoformat(),
                  hours_until_start=(start - moment).total_seconds() / 3600)
    if start <= moment:
        result.update(decision='inactive', reason='השיעור כבר התחיל — לא יבוצע אישור אוטומטי')
    elif policy['mode'] == 'always' or policy['mode'] == 'before_cutoff' and moment <= cutoff:
        result.update(decision='auto', reason='לפי הבחירה השמורה הצעה תקפה תאושר אוטומטית כעת')
    elif policy['mode'] == 'before_cutoff':
        result['reason'] = 'חלף סף השעות שבחרת — תישלח הודעה לאישור ידני'
    return result


def positive(value):
    return type(value) is int and value > 0


def class_matches(engine, raw, local):
    return (isinstance(raw, dict) and raw.get("id") == local["schedule_id"]
            and raw.get("box_fk") == engine.syncer.box_id
            and raw.get("locations_box_fk") == engine.syncer.location_id
            and raw.get("date") == local["date"]
            and str(raw.get("time"))[:5] == str(local.get("start_time"))[:5]
            and str(raw.get("end_time"))[:5] == str(local.get("end_time"))[:5]
            and (raw.get("box_categories") or {}).get("id") == local.get("category_id")
            and (raw.get("coach") or {}).get("id") == local.get("coach_id"))


def offer(engine, raw, local):
    if (not class_matches(engine, raw, local) or raw.get("user_booked") is not None
            or not positive(raw.get("user_in_standby"))
            or raw["user_in_standby"] != local.get("user_in_standby")):
        return None
    rows = raw.get("schedule_stand_by")
    if not isinstance(rows, list):
        return None
    own = [r for r in rows if isinstance(r, dict)
           and r.get("schedule_standby_id") == raw["user_in_standby"]
           and r.get("id") == engine.client.user_id]
    if len(own) != 1 or type(own[0].get("standby_state")) is not int or own[0]["standby_state"] != 2:
        return None
    try:
        tz = ZoneInfo(engine.settings.timezone)
        deadline = instant(own[0].get("time_to_approval"), tz)
        start = instant(f"{raw['date']}T{raw['time']}", tz)
    except (ValueError, TypeError, KeyError):
        return None
    if deadline <= now() or start <= now():
        return None
    return {"waiting_id": raw["user_in_standby"], "deadline": deadline, "start": start}


def allowed(policy, pending, moment):
    if moment >= pending["deadline"] or moment >= pending["start"]:
        return False
    return policy["mode"] == "always" or (policy["mode"] == "before_cutoff"
        and (pending["start"] - moment).total_seconds() >= policy["min_hours_before"] * 3600)


def offer_key(engine, local, pending):
    # One write attempt per allocation, across ticks, restarts and reconnects.
    value = [scope(engine), local["schedule_id"], pending["waiting_id"], pending["deadline"].isoformat()]
    return hashlib.sha256(json.dumps(value).encode()).hexdigest()


async def announce(engine, local, pending, key, reason=""):
    tz = ZoneInfo(engine.settings.timezone)
    deadline = pending["deadline"].astimezone(tz)
    from .standby_diagnostics import decision
    result = await send_notice(engine, "standbyOffer", key,
        f"⚠️ התפנה מקום · {local.get('category_name') or 'שיעור'}\n"
        f"{local['date']} · {local.get('start_time', '')[:5]}\n"
        f"נדרש אישור ידני באפליקציית הסטודיו עד {deadline:%d/%m %H:%M}.\n"
        f"{reason or 'לפי הבחירה שלך, לא בוצע אישור אוטומטי.'}",
        kind="standby", schedule_id=local["schedule_id"])
    await decision(engine, local, "manual", reason=reason or "לפי הבחירה שלך נדרש אישור ידני",
                   deadline=pending["deadline"].isoformat(), notification=result["state"])


async def process_offers(engine, watching, raw_rows):
    """The caller holds the same studio/booking lock as API policy changes."""
    if not raw_rows:
        return
    from .standby_diagnostics import decision
    account = scope(engine)
    for local in watching:
        policy = (await class_policy(engine, local))['effective_policy']
        raw = next((r for r in raw_rows if r.get("id") == local["schedule_id"]), None)
        if raw and raw.get('user_booked') is not None:
            await decision(engine, local, 'booked', reason='ההרשמה מאומתת בלוח הסטודיו')
            continue
        pending = offer(engine, raw, local)
        if not pending:
            await decision(engine, local, 'awaiting_sync' if raw and raw.get('user_in_standby') is None else 'waiting' if raw else 'unavailable',
                reason='ממשיכים לבדוק את ההרשמה אחרי ההמתנה; עדיין אין אישור הרשמה' if raw and raw.get('user_in_standby') is None else 'אין כרגע הצעה מאומתת שמחכה לאישור' if raw else 'השיעור לא נמצא בבדיקה האחרונה')
            # Native shape/time changes must fall back to a manual notice,
            # rather than guessing a deadline or approving somebody else.
            own = next((r for r in ((raw or {}).get("schedule_stand_by") or [])
                        if isinstance(r, dict) and r.get("id") == engine.client.user_id
                        and r.get("schedule_standby_id") == local.get("user_in_standby")
                        and r.get("standby_state") == 2), None)
            if own and raw.get("user_booked") is None:
                try:
                    if instant(own.get("time_to_approval"), ZoneInfo(engine.settings.timezone)) <= now():
                        await decision(engine, local, "expired", reason="מועד האישור של ההצעה חלף")
                        continue
                except (ValueError, TypeError):
                    pass
                key = hashlib.sha256(json.dumps([account, local["schedule_id"],
                    local.get("user_in_standby"), own.get("time_to_approval")]).encode()).hexdigest()
                await decision(engine, local, "unverified_offer", reason="פרטי הצעת הסטודיו אינם ניתנים לאימות")
                await send_notice(engine, "standbyOffer", key,
                    "⚠️ הסטודיו מחכה לאישור שלך להצעה מרשימת ההמתנה. "
                    "לא ניתן לאמת את פרטי ההצעה; פתחו את אפליקציית הסטודיו ובדקו את המועד לפני אישור.", kind="standby")
            continue
        from .standby_lifecycle import remember_offer
        key = await remember_offer(engine, local, pending)
        await decision(engine, local, "offer", deadline=pending["deadline"].isoformat())
        if not allowed(policy, pending, now()):
            await announce(engine, local, pending, key,
                "השיעור קרוב יותר מסף השעות שבחרת; לא בוצע אישור אוטומטי."
                if policy["mode"] == "before_cutoff" else "")
            continue
        # Refresh the allocation again immediately before the write. The
        # original schedule row or a notification alone cannot authorize it.
        rows = await engine.client.schedule_between(engine.syncer.box_id, engine.syncer.location_id,
                                                     local["date"], local["date"])
        fresh = next((r for r in rows if r.get("id") == local["schedule_id"]), None)
        current = offer(engine, fresh, local)
        latest_policy = (await class_policy(engine, local))['effective_policy']
        if (scope(engine) != account or current != pending or latest_policy != policy):
            await announce(engine, local, pending, key, "פרטי ההצעה השתנו; יש לבדוק באפליקציית הסטודיו.")
            continue
        if not allowed(policy, current, now()):
            await announce(engine, local, pending, key, "חלף סף הזמן שבחרת; נדרש אישור ידני.")
            continue
        # A changed/extended deadline must not retry an uncertain write for
        # the same queue entry. A new join has a new native waiting id.
        write_identity = [account, local["schedule_id"], current["waiting_id"]]
        receipt_key = "standby_accept:" + hashlib.sha256(json.dumps(write_identity).encode()).hexdigest()
        receipt = {"state": "claimed", "schedule_id": local["schedule_id"], "at": now().isoformat()}
        if not await engine.store.claim_notice(receipt_key, receipt):
            prior = await engine.store.get_meta(receipt_key) or {}
            try:
                abandoned = (now() - datetime.fromisoformat(prior["at"])).total_seconds() > 120
            except (KeyError, ValueError, TypeError):
                abandoned = True
            if prior.get("state") == "unconfirmed" or prior.get("state") == "claimed" and abandoned:
                await announce(engine, local, pending, key,
                    "כבר נשמר ניסיון אישור לרשומת ההמתנה הזאת שתוצאתו אינה ודאית. בדקו באפליקציית הסטודיו; לא יישלח ניסיון אוטומטי נוסף.")
            continue
        latest = current["deadline"] - timedelta(milliseconds=1)
        latest = min(latest, current["start"] - timedelta(milliseconds=1))
        if policy["mode"] == "before_cutoff":
            latest = min(latest, current["start"] - timedelta(hours=policy["min_hours_before"]))
        try:
            # The transport checks the cutoff once more after opening its
            # HTTP session, without retrying or refreshing auth on this write.
            updated = await engine.client.approve_standby(local["schedule_id"],
                current["waiting_id"], not_after=latest.timestamp())
            if not class_matches(engine, updated, local) or not positive(updated.get("user_booked")):
                raise ArboxError("Waitlist acceptance has no verified booking receipt")
            await engine.store.upsert_sessions([updated], box_id=engine.syncer.box_id)
            await engine.store.record_booking_success(local["schedule_id"], "book", "standby_approval")
            await engine.store.set_meta("quota_cache", None)
            receipt["state"] = "booked"
            await engine.store.set_meta(receipt_key, receipt)
        except (ArboxError, TimeoutError):
            # A timeout can mean the server accepted the write. Never retry
            # an uncertain acceptance; normal sync reconciles the real state.
            receipt["state"] = "unconfirmed"
            await engine.store.set_meta(receipt_key, receipt)
            await announce(engine, local, pending, key,
                "לא התקבל אישור הרשמה ודאי. בדקו באפליקציית הסטודיו; לא יישלח ניסיון אוטומטי נוסף להצעה הזאת.")
            continue
        await decision(engine, local, "auto_booked", reason="התקבל אישור הרשמה מהסטודיו", receipt="booked")
        await engine.on_standby_promoted(await engine.store.get_session(local["schedule_id"]))
