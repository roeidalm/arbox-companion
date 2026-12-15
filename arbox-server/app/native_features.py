"""Member workflows recovered from Moveom 7.2.0's shipped Hermes bytecode.

Only the zero-price payForSlot branch writes bookings. Paid checkout remains
with the studio: payLater is not a safe replacement for a payment gateway.
"""
from __future__ import annotations

import hashlib
import base64
import binascii
import json
import re
import secrets
import time
from decimal import Decimal, InvalidOperation
from typing import Literal
from urllib.parse import urlencode

from fastapi import APIRouter, Header, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from .arbox_client import ArboxError
from .attendees import avatar_url
from .studio_context import StudioContextRoute
from .upstream_notices import send_notice

router = APIRouter(prefix="/api", route_class=StudioContextRoute)
OFFER_SECONDS = 180


def text(value, default=""):
    return value[:5000] if isinstance(value, str) else default


def zero_price(value) -> bool:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return False
    try:
        number = Decimal(str(value))
        return number.is_finite() and number == 0
    except InvalidOperation:
        return False


def identity(row: dict, *, raw=False):
    return [row.get("id" if raw else "schedule_id"), row.get("date"),
            str(row.get("time" if raw else "start_time") or "")[:5], str(row.get("end_time") or "")[:5],
            (row.get("box_categories") or {}).get("id") if raw else row.get("category_id"),
            (row.get("coach") or {}).get("id") if raw else row.get("coach_id")]


def offer_product(raw: dict, location_id: int) -> dict | None:
    """Follow getPayForSlotMembershipType: exact location, first service only.

    Multiple matching products are ambiguous; leave the decision to Moveom.
    Never infer an offer from the category's price, its name or available seats.
    """
    if raw.get("booking_option") != "insertScheduleUser":
        return None
    products = (raw.get("box_categories") or {}).get("membership_types")
    if not isinstance(products, list):
        return None
    matches = [p for p in products if isinstance(p, dict)
               and type(p.get("location_box_fk")) is int and p["location_box_fk"] == location_id]
    if len(matches) != 1:
        return None
    product = matches[0]
    if (type(product.get("id")) is not int or product["id"] <= 0
            or product.get("type") != "service"):
        return None
    return product


def product_digest(product):
    return hashlib.sha256(json.dumps(product, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


async def fresh_class(s, local):
    await s.syncer.ensure_identity()
    rows = await s.client.schedule_between(s.syncer.box_id, s.syncer.location_id,
                                          local["date"], local["date"])
    raw = next((r for r in rows if r.get("id") == local["schedule_id"]), None)
    if (not raw or raw.get("box_fk") != s.syncer.box_id
            or raw.get("locations_box_fk") != s.syncer.location_id
            or identity(raw, raw=True) != identity(local)):
        raise HTTPException(409, "פרטי השיעור או הסטודיו השתנו. רעננו את התצוגה")
    return raw


def state_for(request, key):
    from .api import require_key
    require_key(request, key)
    return request.app.state


@router.get('/diagnostics')
async def diagnostics(request: Request, x_api_key: str | None = Header(None)):
    from .standby_diagnostics import view
    return await view(state_for(request, x_api_key).rules_engine)


@router.get("/standby-policy")
async def standby_policy(request: Request, x_api_key: str | None = Header(None)):
    from .standby_policy import get_policy
    s = state_for(request, x_api_key)
    return {"studio_id": s.syncer.box_id, "policy": await get_policy(s.rules_engine)}


@router.put("/standby-policy")
async def update_standby_policy(request: Request, x_api_key: str | None = Header(None)):
    from .standby_policy import save_policy
    s = state_for(request, x_api_key)
    try:
        policy = await save_policy(s.rules_engine, await request.json())
    except (ValueError, TypeError):
        raise HTTPException(422, "יש לבחור אופן אישור ומספר שעות תקין בין 0 ל־720")
    return {"studio_id": s.syncer.box_id, "policy": policy}


async def class_policy_view(s, schedule_id):
    from .standby_policy import class_policy, preview
    local = await s.store.get_session(schedule_id)
    if not local or local.get('box_id') != s.syncer.box_id:
        raise HTTPException(404, "השיעור לא נמצא בסטודיו הזה")
    selected = await class_policy(s.rules_engine, local)
    return local, {'studio_id': s.syncer.box_id, 'schedule_id': schedule_id,
        'session': {k: local.get(k) for k in ('date', 'start_time', 'end_time', 'category_name', 'coach_name')},
        **selected, "preview": preview(s.rules_engine, local, selected["effective_policy"])}


@router.get("/schedule/{schedule_id}/standby-policy")
async def read_class_standby_policy(schedule_id: int, request: Request,
                                    x_api_key: str | None = Header(None)):
    s = state_for(request, x_api_key)
    _, result = await class_policy_view(s, schedule_id)
    return result


@router.put("/schedule/{schedule_id}/standby-policy")
async def update_class_standby_policy(schedule_id: int, request: Request,
                                      x_api_key: str | None = Header(None)):
    from .standby_policy import save_class_policy
    s = state_for(request, x_api_key)
    local, current = await class_policy_view(s, schedule_id)
    try:
        value = await request.json()
        if not isinstance(value, dict):
            raise ValueError('Expected object')
        token = value.pop('occurrence_token', None)
        if token != current['occurrence_token']:
            raise HTTPException(409, "פרטי השיעור השתנו. פתחו מחדש את בחירת ההמתנה")
        updated = await save_class_policy(s.rules_engine, local, value)
    except (ValueError, TypeError):
        raise HTTPException(422, "יש לבחור ברירת מחדל או אופן אישור וסף שעות תקין")
    from .standby_policy import preview
    return {**current, **updated, "preview": preview(s.rules_engine, local, updated["effective_policy"])}


@router.get("/schedule/{schedule_id}/registration-options")
async def registration_options(schedule_id: int, request: Request,
                               x_api_key: str | None = Header(None)):
    s = state_for(request, x_api_key)
    local = await s.store.get_session(schedule_id)
    if not local:
        raise HTTPException(404, "השיעור לא נמצא")
    try:
        raw = await fresh_class(s, local)
    except ArboxError:
        raise HTTPException(502, "לא ניתן לבדוק אפשרויות הרשמה מול Arbox")
    product = offer_product(raw, s.syncer.location_id)
    options = []
    if product:
        free = zero_price(product.get("price"))
        item = {"name": text(product.get("name") or product.get("membership_name"), "הרשמה לשיעור בודד"),
                "price": product.get("price"), "kind": "single_class", "available": free,
                "reason": "ללא ניקוב מהמנוי" if free else "רכישה בתשלום מתבצעת באפליקציית הסטודיו"}
        if free:
            token = secrets.token_urlsafe(24)
            await s.store.add_prompt(token, schedule_id, "single_class_offer", payload=json.dumps({
                "studio": s.syncer.box_id, "account": s.rules_engine.membership_policy.key(0),
                "identity": identity(local), "product": product_digest(product), "at": time.time(),
            }))
            item["token"] = token
        options.append(item)
    return {"studio_id": s.syncer.box_id, "schedule_id": schedule_id, "options": options}


class SingleClassBody(BaseModel):
    token: str = Field(min_length=20, max_length=100)


@router.post("/schedule/{schedule_id}/single-class")
async def single_class(schedule_id: int, body: SingleClassBody, request: Request,
                       x_api_key: str | None = Header(None)):
    s = state_for(request, x_api_key)
    # StudioContextRoute already serializes this with sync and other bookings.
    prompt = await s.store.peek_prompt(body.token)
    try:
        offer = json.loads(prompt["payload"]) if prompt else {}
    except (ValueError, TypeError):
        offer = {}
    local = await s.store.get_session(schedule_id)
    if (not prompt or prompt["action"] != "single_class_offer" or prompt["answered_at"]
            or prompt["schedule_id"] != schedule_id or not local
            or offer.get("studio") != s.syncer.box_id
            or offer.get("account") != s.rules_engine.membership_policy.key(0)
            or offer.get("identity") != identity(local)
            or not 0 <= time.time() - offer.get("at", 0) <= OFFER_SECONDS):
        raise HTTPException(409, "אפשרות ההרשמה השתנתה או פגה. פתחו אותה מחדש")
    pending_key = s.rules_engine.membership_policy.key(0) + ":uncertain"
    pending = await s.store.get_meta(pending_key) or {}
    if str(schedule_id) in pending:
        raise HTTPException(409, "תוצאת הרשמה קודמת עדיין בבירור. לא נשלחה הרשמה נוספת")
    outcome = await s.store.get_training_outcome(schedule_id)
    if outcome and outcome["status"] in ("cancelled_studio", "cancelled_unknown"):
        raise HTTPException(409, "נדרש בירור לגבי ביטול קודם לפני הרשמה חדשה")
    try:
        raw = await fresh_class(s, local)
        product = offer_product(raw, s.syncer.location_id)
        if (raw.get("user_booked") is not None or raw.get("user_in_standby") is not None
                or not product or not zero_price(product.get("price"))
                or product_digest(product) != offer.get("product")):
            raise HTTPException(409, "ההרשמה או המחיר השתנו. לא בוצעה רכישה")
        if not await s.store.take_prompt(body.token):
            raise HTTPException(409, "אפשרות ההרשמה כבר נוצלה")
        pending[str(schedule_id)] = {"membership_user_id": None, "action": "book",
                                    "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "session": local}
        await s.store.set_meta(pending_key, pending)
        updated = await s.client.book_single_class(schedule_id, product, s.syncer.box_id)
    except ArboxError as err:
        if not err.transient:
            pending.pop(str(schedule_id), None)
            await s.store.set_meta(pending_key, pending)
        raise HTTPException(502, "ההרשמה לא אושרה. בדקו את מצבה לפני ניסיון נוסף")
    if (not isinstance(updated, dict) or updated.get("id") != schedule_id
            or type(updated.get("user_booked")) is not int or updated["user_booked"] <= 0):
        raise HTTPException(409, "תוצאת ההרשמה אינה ידועה. לא יבוצע ניסיון נוסף אוטומטי")
    updated["_confirmed_entry_cost"] = 0
    await s.store.upsert_sessions([updated])
    await s.store.record_booking_success(schedule_id, "book", "single_class")
    pending.pop(str(schedule_id), None)
    await s.store.set_meta(pending_key, pending)
    await s.store.set_meta("quota_cache", None)
    await s.store.log_event("info", "booking", "הרשמה לשיעור בודד ב־0 ₪", "ללא ניקוב מהמנוי", schedule_id)
    fresh = await s.store.get_session(schedule_id)
    if fresh:
        fresh.pop("raw_json", None)
    return {"ok": True, "studio_id": s.syncer.box_id, "schedule_id": schedule_id,
            "entry_cost": 0, "price": 0, "session": fresh,
            "calendar_url": f"/api/calendar/event/{schedule_id}.ics",
            "google_url": f"/api/calendar/event/{schedule_id}/google"}


def flag(value):
    return bool(value) if type(value) in (int, bool) and value in (0, 1) else None


def friend(row, *, existing=False, current_user_id=None):
    connection = row.get("friend_connection", row)
    if not isinstance(connection, dict):
        return None
    user = connection.get("user", connection.get("friend_user", row))
    if not isinstance(user, dict) or type(user.get("id")) is not int or user["id"] <= 0:
        return None
    relation = row.get("our_relation", user.get("our_relation"))
    status, mine = None, False
    if isinstance(relation, dict):
        status, mine = relation.get("status"), flag(relation.get("my_request"))
        if status == 0 and mine is None:
            status = None
    elif existing:
        status = connection.get("status")
        if status == 0:
            sender, recipient = connection.get("users_id"), connection.get("friend_users_id")
            if type(current_user_id) is int and current_user_id in (sender, recipient):
                mine = sender == current_user_id
            else:
                status = None  # A pending relation without its direction has no safe action.
    if type(status) is not int:
        status = None
    actions = (["removeFriend"] if status == 1 else
               ["abortFriendRequest"] if status == 0 and mine else
               ["approveFriend"] if status == 0 else ["addFriend"] if relation is None and not existing else [])
    name = user.get('full_name') or ' '.join(v for v in (user.get('first_name'), user.get('last_name') or user.get('last_name_shorten')) if isinstance(v, str) and v.strip())
    if user.get('is_user') is False:
        actions = []
    return {"id": user["id"], "name": text(name, "מתאמן/ת"),
            "image_url": avatar_url(user.get("image")), "actions": actions,
            "status": "friends" if status == 1 else "sent" if status == 0 and mine else
                      "received" if status == 0 else "none"}


@router.get("/community/friends")
async def friends(request: Request, query: str = Query("", max_length=100),
                  x_api_key: str | None = Header(None)):
    s = state_for(request, x_api_key)
    query = query.strip()
    if query and len(query) < 2:
        raise HTTPException(422, "הקלידו לפחות שני תווים")
    try:
        from .friends import catalog, preference, display_names
        known = await catalog(s.rules_engine, fresh=True)
        named = await display_names(s.rules_engine, list(known.values()))
        rows = await s.client.search_friends(query) if query else []
        if not isinstance(rows, list):
            raise ArboxError("Unexpected friend list")
        items = named if not query else [row for row in named
            if row['nickname'] and query.casefold() in row['nickname'].casefold()]
        if query:
            rows = await s.client.friend_relations([r['id'] for r in rows if isinstance(r,dict) and type(r.get('id')) is int and r['id'] > 0][:100])
        for row in rows:
            item = friend(row, current_user_id=s.client.user_id) if isinstance(row, dict) else None
            if item and item['id'] != s.client.user_id:
                items.append(known.get(item['id'], item))
    except ArboxError:
        raise HTTPException(502, "רשימת החברים אינה זמינה כרגע")
    response = {"studio_id": s.syncer.box_id,
                "friends": await display_names(s.rules_engine, list({r['id']:r for r in items}.values())),
                "preferences": await preference(s.rules_engine), "poll_minutes": 3}
    return response


class FriendPreferences(BaseModel):
    notify_shared_classes: bool = Field(strict=True)


@router.put('/community/friends/preferences')
async def friend_preferences(body: FriendPreferences, request: Request, x_api_key: str | None = Header(None)):
    from .standby_policy import scope
    s = state_for(request, x_api_key)
    await s.store.set_meta('friend_policy:' + scope(s.rules_engine), body.model_dump())
    return {'studio_id':s.syncer.box_id, 'preferences':body.model_dump()}



class FriendNickname(BaseModel):
    nickname: str = Field(strict=True, max_length=60)


@router.put('/community/friends/{user_id}/nickname')
async def friend_nickname(user_id: int, body: FriendNickname, request: Request,
                          x_api_key: str | None = Header(None)):
    from .friends import catalog, nicknames, nickname_key
    s = state_for(request, x_api_key)
    if user_id <= 0 or user_id == s.client.user_id:
        raise HTTPException(422, 'יש לבחור חבר אחר')
    saved = await nicknames(s.rules_engine)
    nickname = ' '.join(body.nickname.split())
    if nickname and str(user_id) not in saved:
        try:
            known = await catalog(s.rules_engine)
        except ArboxError:
            raise HTTPException(502, 'לא ניתן לבדוק את רשימת החברים כרגע') from None
        if user_id not in known:
            raise HTTPException(409, 'החבר אינו ברשימת החברים או הבקשות. רעננו את הרשימה')
    if nickname:
        saved[str(user_id)] = nickname
    else:
        saved.pop(str(user_id), None)
    await s.store.set_meta(nickname_key(s.rules_engine), saved)
    return {'studio_id':s.syncer.box_id, 'user_id':user_id, 'nickname':nickname or None}


class FriendBody(BaseModel):
    action: Literal["addFriend", "approveFriend", "abortFriendRequest", "removeFriend"]


class FriendInviteBody(BaseModel):
    friend_user_id: int = Field(strict=True, gt=0)
    occurrence_token: str = Field(pattern=r'^[a-f0-9]{32}$')


@router.get('/schedule/{schedule_id}/friend-invites')
async def friend_invite_options(schedule_id: int, request: Request, x_api_key: str | None = Header(None)):
    from .friend_invites import options
    return await options(state_for(request, x_api_key), schedule_id)


@router.post('/schedule/{schedule_id}/friend-invites')
async def invite_class_friend(schedule_id: int, body: FriendInviteBody, request: Request,
                              x_api_key: str | None = Header(None)):
    from .friend_invites import send
    return await send(state_for(request, x_api_key), schedule_id, body.friend_user_id, body.occurrence_token)


@router.post("/community/friends/{user_id}")
async def change_friend(user_id: int, body: FriendBody, request: Request,
                        x_api_key: str | None = Header(None)):
    s = state_for(request, x_api_key)
    if user_id <= 0 or user_id == s.client.user_id:
        raise HTTPException(422, "יש לבחור חבר אחר")
    try:
        relations = await s.client.friend_relations([user_id])
        target = next((friend(r, current_user_id=s.client.user_id) for r in relations if r.get('id') == user_id), None)
        if not target or body.action not in target['actions']:
            raise HTTPException(409, 'מצב החברות השתנה. רעננו את הרשימה לפני הפעולה')
        # Retain the target before a possibly uncertain write. Subsequent reads
        # resolve its real status; they never retry the request automatically.
        if body.action in ('addFriend','approveFriend'):
            from .standby_policy import scope
            target_key = 'friend_targets:' + scope(s.rules_engine)
            targets = set(await s.store.get_meta(target_key) or [])
            await s.store.set_meta(target_key, sorted(targets | {user_id}))
        result = await s.client.friend_action(user_id, body.action)
    except ArboxError:
        raise HTTPException(502, "הפעולה לא אושרה. רעננו את הרשימה לפני ניסיון נוסף")
    if not isinstance(result, dict) or result.get("error") or result.get("data") is None:
        raise HTTPException(502, "Arbox לא אישר את הפעולה")
    from .standby_policy import scope
    targets_key = 'friend_targets:' + scope(s.rules_engine)
    targets = set(await s.store.get_meta(targets_key) or [])
    if body.action in ('addFriend','approveFriend'):
        targets.add(user_id)
    else:
        targets.discard(user_id)
    await s.store.set_meta(targets_key, sorted(targets))
    s.rules_engine._friend_catalog = {}
    return {"ok": True, "studio_id": s.syncer.box_id}


NOTIFICATION_LABELS = {"boxMessage": "הודעה מהסטודיו", "friendRequest": "בקשת חברות",
                       "friendRequestAccepted": "בקשת החברות אושרה",
                       "standbyEntranceApproval": "נדרש אישור כניסה מרשימת המתנה"}


def notifications(data):
    result = []
    for kind, values in data.items():
        if not isinstance(values, (dict, list)):
            continue
        for row in values if isinstance(values, list) else [values]:
            if not isinstance(row, dict) or type(row.get("id")) not in (int, str):
                continue
            # Home-feed card removal is independent of messagesCenter history.
            # Personal reminders can have feeds_deleted_at at creation time.
            if flag(row.get("removed")) is True or row.get("deleted_at"):
                continue
            action = row.get("action") or kind
            if not isinstance(action, str):
                continue
            result.append({"id": str(row["id"]), "kind": action,
                           "title": NOTIFICATION_LABELS.get(action, "עדכון מ־Arbox"),
                           "message": text(row.get("message") or row.get("subject")),
                           "created_at": text(row.get("created_at")) or None,
                           "has_read": flag(row.get("has_read"))})
    return result


@router.get("/community/notifications")
async def notification_inbox(request: Request, x_api_key: str | None = Header(None)):
    s = state_for(request, x_api_key)
    try:
        rows = notifications(await s.client.notification_center())
    except ArboxError:
        raise HTTPException(502, "מרכז ההתראות אינו זמין כרגע")
    return {"studio_id": s.syncer.box_id, "notifications": rows, "native_push": False}


@router.post("/community/notifications/{notification_id}/forward")
async def forward_studio_notification(notification_id: int, request: Request,
                                       x_api_key: str | None = Header(None)):
    """Forward one freshly verified real studio message at most once.

    An explicit selection can forward historical content without replaying
    the whole inbox or resetting background seen ids.
    """
    s = state_for(request, x_api_key)
    if not s.settings.upstream_notifications_enabled:
        raise HTTPException(409, "העברת התראות Arbox כבויה")
    try:
        data = await s.client.notification_center()
    except ArboxError:
        raise HTTPException(502, "לא ניתן לאמת את הודעת המקור")
    source_rows = data.get("data")
    if not isinstance(source_rows, list):
        raise HTTPException(502, "מבנה מרכז ההתראות אינו מוכר")
    raw = next((row for row in source_rows if isinstance(row, dict)
                and row.get("id") == notification_id and row.get("action") == "boxMessage"
                and row.get("box_fk") == s.syncer.box_id), None)
    projected = notifications({"data": [raw]}) if raw else []
    if not projected:
        raise HTTPException(404, "הודעת המקור אינה זמינה בסטודיו הנבחר")
    row = projected[0]
    from .standby_lifecycle import route_offer_message
    routed = await route_offer_message(s.rules_engine, raw)
    if routed is not None:
        return {"studio_id": s.syncer.box_id, "notification_id": notification_id, **routed}
    result = await send_notice(s.rules_engine, "boxMessage", row["id"],
        "📢 הודעה מהסטודיו:\n" + row["message"] +
        ("\n\nתאריך הודעת המקור: " + row["created_at"] if row["created_at"] else ""))
    return {"studio_id": s.syncer.box_id, "notification_id": notification_id, **result}


async def forward_notifications(engine):
    """Opt-in five-minute inbox bridge; leave the phone's Expo token untouched.

    The first read seeds silently. Claim before delivery to avoid a crash or
    uncertain transport result sending the same personal update repeatedly.
    """
    if not engine.settings.upstream_notifications_enabled:
        return
    account = f"{engine.client.user_id}:{engine.client.email}:{engine.client.whitelabel}"
    key = "arbox_inbox_seen:" + hashlib.sha256(account.encode()).hexdigest()[:24]
    try:
        inbox = await engine.client.notification_center()
        rows = notifications(inbox)
    except ArboxError as error:
        from .upstream_health import record
        await record(engine, 'inbox', error)
        return
    from .upstream_health import record
    await record(engine, 'inbox')
    raw_by_id = {str(row.get('id')): row for values in inbox.values() if isinstance(values, (dict, list))
                 for row in (values if isinstance(values, list) else [values]) if isinstance(row, dict)}
    # Personal boxMessage reminders can be absent from the public studio feed.
    # Seed that newly covered group separately on existing installations.
    # Standby offers have one dedicated consumer, with their own routing kind.
    groups = [(key, [r for r in rows if r["kind"] not in ("boxMessage", "standbyEntranceApproval")]),
              (key + ":boxMessage", [r for r in rows if r["kind"] == "boxMessage"])]
    for group_key, group in groups:
        ids = [f"{row['kind']}:{row['id']}" for row in group]
        seen = await engine.store.get_meta(group_key)
        if seen is None:
            await engine.store.set_meta(group_key, list(dict.fromkeys(ids)))
            continue
        for row, identifier in zip(group, ids):
            if identifier in seen:
                continue
            seen = [*seen, identifier]
            await engine.store.set_meta(group_key, seen)
            from .standby_lifecycle import route_offer_message
            if await route_offer_message(engine, raw_by_id.get(row['id'], {})) is not None:
                continue
            result = await send_notice(engine, row["kind"], row["id"], "🔔 " + row["title"] +
                ("\n" + row["message"] if row["message"] else ""))
            if result["state"] == "unconfirmed":
                await engine.store.log_event("warn", "studio", "לא אושרה מסירת התראת Arbox",
                                             "העדכון זמין במרכז ההתראות; לא נשלחת הודעה כפולה")


SHOP_KINDS = ("plan", "session", "trial", "regular", "item")
CHECKOUT_SECONDS = 48 * 3600


def owned_memberships(rows):
    """Inventory evidence only; never expose the stored payment-card fields."""
    return [{k: row.get(k) for k in ('id', 'membership_type_id', 'plan', 'active',
             'start', 'end', 'sessions_left', 'sessions_on_purchase', 'recurring')}
            for row in rows if isinstance(row, dict) and type(row.get('id')) is int and row['id'] > 0]


def checkout_key(s):
    from .standby_policy import scope
    return 'shop_checkout:' + scope(s.rules_engine)


MAX_RECEIPT_BYTES = 512 * 1024


def receipt_scope(s):
    from .standby_policy import scope
    return scope(s.rules_engine)


class ReceiptBody(BaseModel):
    membership_id: int = Field(strict=True, gt=0)
    title: str = Field(min_length=1, max_length=100)
    content_base64: str = Field(min_length=12, max_length=4 * ((MAX_RECEIPT_BYTES + 2) // 3))


@router.get('/community/receipts')
async def receipts(request: Request, response: Response, x_api_key: str | None = Header(None)):
    from .invoice_sync import view
    s = state_for(request, x_api_key)
    response.headers['Cache-Control'] = 'no-store'
    return {'studio_id': s.syncer.box_id, 'receipts': await s.store.purchase_receipts(receipt_scope(s)),
            'memberships': owned_memberships(await s.store.get_meta('memberships') or []),**await view(s.rules_engine)}


@router.post('/community/receipts')
async def save_receipt(body: ReceiptBody, request: Request, response: Response,
                       x_api_key: str | None = Header(None)):
    """Archive a user-provided original PDF, without fetching third-party URLs.

    A saved document is not provider-verified proof of payment. The bytes are
    never rendered by the server or served unauthenticated on the app origin.
    """
    s = state_for(request, x_api_key)
    title = body.title.strip()
    if not title:
        raise HTTPException(422, 'יש לתת לחשבונית שם או מספר')
    member = next((m for m in owned_memberships(await s.store.get_meta('memberships') or [])
                   if m['id'] == body.membership_id), None)
    if not member:
        raise HTTPException(409, 'הכרטיסייה אינה בחשבון ובסטודיו הנבחרים. רעננו את הכרטיסיות')
    try:
        pdf = base64.b64decode(body.content_base64, validate=True)
    except (ValueError, binascii.Error):
        raise HTTPException(422, 'קובץ החשבונית אינו תקין')
    if (len(pdf) > MAX_RECEIPT_BYTES or not pdf.startswith(b'%PDF-')
            or b'%%EOF' not in pdf[-1024:]):
        raise HTTPException(422, 'יש לבחור קובץ PDF בגודל עד 512 KB')
    saved = await s.store.save_purchase_receipt(receipt_scope(s), member, title,
        hashlib.sha256(pdf).hexdigest(), time.time(), pdf)
    if saved['membership_id'] != member['id']:
        raise HTTPException(409, 'החשבונית הזאת כבר שמורה בחשבון לצד כרטיסייה אחרת')
    response.headers['Cache-Control'] = 'no-store'
    return {'studio_id': s.syncer.box_id, 'receipt_id': saved['id'],
            'receipts': await s.store.purchase_receipts(receipt_scope(s))}


@router.get('/community/receipts/{receipt_id}')
async def receipt_file(receipt_id: int, request: Request, response: Response,
                       x_api_key: str | None = Header(None)):
    s = state_for(request, x_api_key)
    saved = await s.store.purchase_receipt(receipt_scope(s), receipt_id)
    if not saved:
        raise HTTPException(404, 'החשבונית לא נמצאה בחשבון ובסטודיו הנבחרים')
    response.headers['Cache-Control'] = 'no-store'
    return {'studio_id': s.syncer.box_id, 'receipt_id': saved['id'],
            'filename': f'arbox-invoice-{saved["id"]}.pdf',
            'content_base64': base64.b64encode(saved['pdf']).decode('ascii')}


async def pending_checkout(s):
    saved = await s.store.get_meta(checkout_key(s))
    if not isinstance(saved, dict) or not 0 <= time.time() - saved.get('created', 0) < CHECKOUT_SECONDS:
        return None
    return saved


def checkout_view(saved):
    return {k: saved.get(k) for k in ('token', 'item', 'portal_url', 'created', 'state', 'matched')}


def shop_products(data, studio_id, location_id):
    """Project the account-visible catalog, including class-linked trial variants."""
    items = []
    for kind in SHOP_KINDS:
        rows = data.get(kind)
        if not isinstance(rows, list):
            continue
        for row in rows:
            if (not isinstance(row, dict) or type(row.get("id")) is not int or row["id"] <= 0
                    or (row.get("box_fk") is not None and row["box_fk"] != studio_id)
                    or (row.get("location_box_fk") is not None and row["location_box_fk"] != location_id)
                    or flag(row.get("active")) is False or row.get("deleted_at")):
                continue
            limits = row.get("limitations")
            items.append({"id": row["id"], "kind": kind, "name": text(row.get("name") or row.get("membership_name"), "פריט"),
                          "price": row.get("price"), "sessions": row.get("sessions"),
                          "description": text(row.get("description")),
                          "recurring": flag(row.get("is_recurring_payment")),
                          "limitations": [{"header": text(section.get("header")),
                                           "values": [text(v) for v in section.get("values", []) if isinstance(v, str)]
                                                     if isinstance(section.get("values"), list) else []}
                                          for section in limits or [] if isinstance(section, dict)]
                                         if isinstance(limits, list) else [],
                          "requires_class_selection": kind in ("trial", "regular")})
    return items


@router.get("/community/shop")
async def shop(request: Request, x_api_key: str | None = Header(None)):
    from .invoice_sync import view
    s = state_for(request, x_api_key)
    await s.syncer.ensure_identity()
    try:
        data = await s.client.shop(s.syncer.box_id, s.syncer.location_id)
    except ArboxError:
        raise HTTPException(502, "החנות אינה זמינה כרגע")
    items = shop_products(data, s.syncer.box_id, s.syncer.location_id)
    portal = None
    try:
        portal = official_portal(await s.client.studio_locations(), s.syncer.box_id,
                                 s.syncer.location_id, s.client.whitelabel)
    except ArboxError:
        pass  # The catalog remains useful even when portal metadata is absent.
    pending = await pending_checkout(s)
    return {"studio_id": s.syncer.box_id, "items": items, "checkout": "studio_portal" if portal else "studio_app",
            "portal_url": portal, "product_portal_url": portal.replace('/membership?', '/shop?') if portal else None,
            "memberships": owned_memberships(await s.store.get_meta('memberships') or []),
            "inventory_checked_at": await s.store.get_meta(checkout_key(s) + ':checked'),
            "receipts": await s.store.purchase_receipts(receipt_scope(s)),
            "pending_checkout": checkout_view(pending) if pending else None,**await view(s.rules_engine)}


@router.post('/community/shop/refresh')
async def refresh_shop(request: Request, x_api_key: str | None = Header(None)):
    s = state_for(request, x_api_key)
    try:
        await s.rules_engine.refresh_membership_inventory(force=True)
    except ArboxError:
        raise HTTPException(502, 'לא ניתן לרענן כרטיסיות כרגע. נסו שוב; אין צורך לרכוש מחדש')
    await s.store.set_meta(checkout_key(s) + ':checked', time.time())
    return await shop(request, x_api_key)


@router.post('/community/shop/{product_id}/checkout')
async def prepare_checkout(product_id: int, request: Request, x_api_key: str | None = Header(None)):
    """Remember a fresh inventory before handing payment to the public portal.

    This never calls a purchase/payment endpoint and never handles card data.
    The portal does not expose a verified product-selection URL, so its user
    must select the same named product and finish payment there.
    """
    s = state_for(request, x_api_key)
    details = await shop_details(product_id, request, x_api_key)
    item = details['item']
    if item['kind'] not in ('session', 'plan'):
        raise HTTPException(409, 'בחרו כרטיסייה או מנוי. אפשרויות לפי שיעור נרכשות מתוך השיעור')
    try:
        portal = official_portal(await s.client.studio_locations(), s.syncer.box_id,
                                 s.syncer.location_id, s.client.whitelabel)
        if not portal:
            raise HTTPException(409, 'לא נמצא אתר רכישה רשמי לסטודיו הזה')
        previous = await pending_checkout(s)
        if previous and previous['item']['id'] == product_id and previous['state'] == 'pending':
            previous.update(item=item, portal_url=portal)
            await s.store.set_meta(checkout_key(s), previous)
            return {'studio_id': s.syncer.box_id, **checkout_view(previous)}
        await s.rules_engine.refresh_membership_inventory(force=True)
    except ArboxError:
        raise HTTPException(502, 'לא ניתן להכין את הרכישה כרגע. לא בוצע חיוב')
    saved = {'token': secrets.token_urlsafe(24), 'item': item, 'portal_url': portal,
             'created': time.time(), 'state': 'pending', 'matched': [],
             'before_ids': [m['id'] for m in owned_memberships(await s.store.get_meta('memberships') or [])]}
    await s.store.set_meta(checkout_key(s), saved)
    await s.store.set_meta(checkout_key(s) + ':checked', time.time())
    return {'studio_id': s.syncer.box_id, **checkout_view(saved)}


class CheckoutCheckBody(BaseModel):
    token: str = Field(min_length=20, max_length=100)


@router.post('/community/shop/checkout/check')
async def check_checkout(body: CheckoutCheckBody, request: Request, x_api_key: str | None = Header(None)):
    s = state_for(request, x_api_key)
    saved = await pending_checkout(s)
    if not saved or not secrets.compare_digest(saved['token'], body.token):
        raise HTTPException(409, 'בדיקת הכרטיסייה השתנתה או פגה. רעננו את החנות ובדקו את הכרטיסיות שלכם')
    try:
        await s.rules_engine.refresh_membership_inventory(force=True)
    except ArboxError:
        raise HTTPException(502, 'לא ניתן לבדוק כעת מול הסטודיו. אין צורך לשלם שוב; נסו לבדוק מאוחר יותר')
    members = owned_memberships(await s.store.get_meta('memberships') or [])
    # Existing cards, changed balances and same-name products do not establish
    # a new card. This verifies inventory, not a payment-provider receipt.
    matched = [m for m in members if m['id'] not in saved['before_ids']
               and type(m.get('membership_type_id')) is int and m['membership_type_id'] == saved['item']['id']]
    saved.update(state='found' if matched else 'pending', matched=matched)
    await s.store.set_meta(checkout_key(s), saved)
    await s.store.set_meta(checkout_key(s) + ':checked', time.time())
    return {'studio_id': s.syncer.box_id, **checkout_view(saved), 'memberships': members}


@router.post('/community/shop/checkout/dismiss')
async def dismiss_checkout(body: CheckoutCheckBody, request: Request, x_api_key: str | None = Header(None)):
    s = state_for(request, x_api_key)
    saved = await pending_checkout(s)
    if not saved or not secrets.compare_digest(saved['token'], body.token):
        raise HTTPException(409, 'בדיקת הכרטיסייה השתנתה או פגה. רעננו את החנות')
    await s.store.set_meta(checkout_key(s), None)
    return {'studio_id': s.syncer.box_id, 'ok': True}


@router.get("/community/shop/{product_id}")
async def shop_details(product_id: int, request: Request, x_api_key: str | None = Header(None)):
    s = state_for(request, x_api_key)
    await s.syncer.ensure_identity()
    try:
        catalog = shop_products(await s.client.shop(s.syncer.box_id, s.syncer.location_id),
                                s.syncer.box_id, s.syncer.location_id)
        selected = next((row for row in catalog if row["id"] == product_id), None)
        if not selected:
            raise HTTPException(404, "המוצר אינו מוצע בסטודיו הנבחר")
        details = await s.client.membership_details(product_id, s.syncer.location_id)
        if (details.get("id") != product_id or details.get("box_fk") != s.syncer.box_id
                or details.get("location_box_fk") != s.syncer.location_id):
            raise HTTPException(409, "פרטי המוצר או הסטודיו השתנו")
        projected = shop_products({selected["kind"]: [details]}, s.syncer.box_id, s.syncer.location_id)
        if not projected:
            raise HTTPException(409, "המוצר אינו מוצע עוד")
        return {"studio_id": s.syncer.box_id, "item": projected[0]}
    except ArboxError:
        raise HTTPException(502, "לא ניתן לקרוא את תנאי המוצר כרגע")


def official_portal(locations, studio_id, location_id, whitelabel):
    """generateSiteV2Link's production host, using only returned studio identity.

    Open the public studio portal, where its own UI performs member selection,
    pricing and payment. No password, account token or Companion key in the URL.
    """
    matches = [row for row in locations if isinstance(row, dict) and row.get("id") == studio_id]
    if len(matches) != 1:
        return None
    studio = matches[0]
    slug = studio.get("external_url_id")
    if not isinstance(slug, str) or not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", slug):
        return None
    if not any(isinstance(row, dict) and row.get("id") == location_id for row in studio.get("locations_box") or []):
        return None
    query = urlencode({"lang": "he", "whitelabel": whitelabel, "location": location_id})
    return f"https://{slug.lower()}.web.arboxapp.com/membership?{query}"
