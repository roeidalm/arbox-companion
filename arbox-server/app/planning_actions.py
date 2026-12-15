"""Scoped, one-use planning actions shared by Telegram and HA notifications.

Navigation only reads the local ledger. Confirmation never calls Arbox book:
it updates planning intent, which still passes the normal booking gates.
"""
from __future__ import annotations

import hashlib
import json
import secrets
import time

from .membership_policy import eligible, fingerprint
from .arbox_client import ArboxError
from .notification_reply import NotificationReply
from .store import NO_SCHEDULE
from .planning_intent import snapshot, token as intent_token


POLICY_DIGEST_VERSION = 'terms-v1:'


def policy_digest(policy):
    """Bind confirmation to eligibility terms, not evidence refresh metadata.

    get() combines effective permissions with timestamps, raw shop sections and
    booking evidence. Only the effective terms below govern eligibility/quota.
    Balances and commitments are deliberately checked again by member_option().
    The prefix invalidates prompts created with the old whole-record hash.
    """
    terms = {key: bool(policy.get(key)) for key in (
        'categories_known', 'quota_known', 'contradiction')}
    terms.update(state=policy.get('state'), manual=policy.get('source') == 'manual')
    for key in ('category_ids', 'confirmed_category_ids', 'booked_category_ids',
                'preflight_category_ids', 'denied_category_ids'):
        terms[key] = sorted(set(policy.get(key) or []))
    # Order and duplicate restrictions do not change the effective limits.
    terms['limits'] = sorted({json.dumps(limit, sort_keys=True)
                              for limit in policy.get('limits') or []})
    return POLICY_DIGEST_VERSION + hashlib.sha256(
        json.dumps(terms, sort_keys=True).encode()).hexdigest()


def session_identity(session):
    return snapshot(session)


class PlanningActions:
    def __init__(self, engine):
        self.e = engine

    async def button(self, text, operation, context, **extra):
        cid = secrets.token_urlsafe(12)
        payload = {**context, **extra, 'operation': operation}
        await self.e.store.add_prompt(cid, context.get('schedule_id', NO_SCHEDULE), 'planning_action',
                                      batch_id=context.get('group'),
                                      payload=json.dumps(payload))
        return {'text': text, 'data': f'plan:{cid}',
                'notification_tag': context['tag'], 'authentication_required': True}

    def label(self, session):
        from .rules import fmt_when
        return f"{fmt_when(session)}\n{session.get('category_name') or 'שיעור'} · {session.get('coach_name') or ''}".strip(' ·')

    async def notice_buttons(self, problems, *, force_list=False):
        problems = [p for p in problems if p[1].get('state') != 'sync_pending']
        if not problems:
            return []
        tag = 'arbox-plan-' + secrets.token_urlsafe(12)
        context = {'studio': self.e.store.active_box_id,
                   'account': self.e.membership_policy.key(0),
                   'tag': tag, 'created': time.time()}
        items = []
        for plan, _, _ in problems:
            session = await self.e.store.get_session(plan['schedule_id']) or plan
            items.append({**context, 'schedule_id': plan['schedule_id'],
                          'identity': session_identity(session),
                          'selected': plan.get('membership_user_id'),
                          'group': secrets.token_urlsafe(12)})
        if len(items) == 1 and not force_list:
            return await self.actions(items[0])
        return [[await self.button('בחירת אימון לתיקון', 'list', context, items=items, page=0)]]

    async def actions(self, context):
        session = await self.e.store.get_session(context['schedule_id'])
        pending = await self.e.store.get_meta(self.e.membership_policy.key(0) + ':uncertain') or {}
        if str(context['schedule_id']) in pending:
            return [[await self.button('פרטי הבירור', 'uncertain_info', context),
                     await self.button('דילוג על האימון הזה', 'skip_once', context)]]
        if session and await self.e.store.intent_change(session):
            return [[await self.button('אישור האימון המעודכן', 'keep_change', context),
                     await self.button('ביטול התכנון הזה', 'drop_change', context)]]
        return [[await self.button('התעלם מסוג השיעור', 'ignore', context),
                 await self.button('בחירת מנוי', 'members', context, page=0)]]

    def reply(self, context, text, buttons=None, *, result=None):
        return NotificationReply(text, buttons or [], context.get('tag'), result)

    async def membership_options(self, schedule_id, *, refresh=True):
        """The same guarded choices in the web app, HA and notifications."""
        from .rules import date, datetime
        async with self.e._tick_lock:
            pending = await self.e.store.get_meta(self.e.membership_policy.key(0) + ':uncertain') or {}
            if str(schedule_id) in pending:
                raise ValueError('תוצאת ניסיון ההרשמה בבירור. יש לבדוק את מצב ההזמנה ב׳שלי׳; אין צורך באישור מנוי נוסף')
            if refresh:
                await self.e.refresh_membership_inventory()
            session = await self.e.store.get_session(schedule_id)
            plans = await self.e._planned_sessions(date.today().isoformat(), '9999-12-31')
            plan = next((p for p in plans if p['schedule_id'] == schedule_id), None)
            if (not session or not plan or session.get('user_booked') is not None
                    or session.get('user_in_standby') is not None
                    or datetime.fromisoformat(f"{session['date']}T{session['start_time']}") <= datetime.now()):
                raise ValueError('האימון כבר אינו ממתין לתכנון. רעננו את הרשימה')
            if await self.e.store.intent_change(session):
                raise ValueError('פרטי האימון השתנו — יש לאשר את האימון לפני בחירת מנוי')
            context = {'studio': self.e.store.active_box_id,
                       'account': self.e.membership_policy.key(0),
                       'tag': 'arbox-plan-ui-' + secrets.token_urlsafe(12),
                       'created': time.time(), 'schedule_id': schedule_id,
                       'identity': session_identity(session),
                       'selected': plan.get('membership_user_id'),
                       'group': secrets.token_urlsafe(12), 'origin': 'panel'}
            members = await self.e.store.get_meta('memberships') or []
            options = []
            if plan.get('membership_user_id') is not None:
                button = await self.button('בחירה אוטומטית', 'assign_auto', context)
                options.append({'id': None, 'name': 'בחירה אוטומטית של המערכת',
                                'available': True, 'manual': False,
                                'token': button['data'].split(':', 1)[1]})
            for member in members:
                if not self.e._membership_valid_on(member, session['date']):
                    reason = (f"מתחיל ב־{member['start']} — אחרי האימון" if member.get('start') and member['start'] > session['date'] else
                              f"מסתיים ב־{member['end']} — לפני האימון" if member.get('end') and member['end'] < session['date'] else 'המנוי אינו פעיל')
                    options.append({'id': member['id'], 'name': member.get('plan') or 'מנוי',
                                    'available': False, 'reason': reason, 'manual': False})
                    continue
                option = await self.member_option(context, session, member)
                choice = {k: option.get(k) for k in ('available', 'reason', 'manual', 'preflight')}
                choice.update(id=member['id'], name=member.get('plan') or 'מנוי',
                              start=member.get('start'), end=member.get('end'),
                              entries=member.get('sessions_on_purchase'),
                              selected=plan.get('membership_user_id') == member['id'])
                quota = option.get('quota') or {}
                choice['remaining_after'] = quota.get('available_after_planned')
                if option['available']:
                    button = await self.button('אישור ושיוך', 'assign', context,
                        member_id=member['id'], fingerprint=fingerprint(member),
                        policy_digest=policy_digest(option['policy']),
                        requires_confirmation=bool(option.get('manual')))
                    choice['token'] = button['data'].split(':', 1)[1]
                options.append(choice)
            return {'schedule_id': schedule_id, 'category_name': session['category_name'],
                    'options': options, 'memberships': members}

    async def submit_membership(self, schedule_id, token, *, confirm_category=False):
        async with self.e._tick_lock:
            prompt = await self.e.store.peek_prompt(token)
            try:
                context = json.loads(prompt['payload']) if prompt else {}
            except (TypeError, ValueError, KeyError):
                context = {}
            if (not prompt or prompt.get('action') != 'planning_action'
                    or context.get('operation') not in ('assign', 'assign_auto')
                    or context.get('schedule_id') != schedule_id):
                raise ValueError('הבחירה אינה תקפה. רעננו את רשימת המנויים')
            if context.get('requires_confirmation') and not confirm_category:
                raise ValueError('נדרש אישור מפורש שהמנוי כולל את סוג השיעור')
            if prompt.get('answered_at'):
                raise ValueError('הבקשה כבר טופלה. רעננו את הרשימה')
            if context.get('operation') == 'assign' and not str(
                    context.get('policy_digest', '')).startswith(POLICY_DIGEST_VERSION):
                raise ValueError('הבחירה נוצרה לפני עדכון המערכת. רעננו ובחרו שוב את המנוי')
            # Date/activation changes made in Arbox since opening the picker
            # must be checked before the explicit selection is saved.
            await self.e.refresh_membership_inventory(force=True)
            reply = await self.callback(token)
            if not reply.result or not reply.result.get('ok'):
                raise ValueError(reply.text)
            return {**reply.result, 'message': reply.text}

    async def callback(self, cid):
        # The same lock also serializes studio switches and every booking tick.
        async with self.e._tick_lock:
            prompt = await self.e.store.peek_prompt(cid)
            if not prompt or prompt.get('action') != 'planning_action':
                return NotificationReply('הבקשה כבר טופלה או שפגה.')
            try:
                c = json.loads(prompt['payload'])
            except (TypeError, ValueError, KeyError):
                return NotificationReply('הבקשה אינה תקינה.')
            if prompt.get('answered_at'):
                return self.reply(c, 'הבקשה כבר טופלה.')
            if (c.get('studio') != self.e.store.active_box_id
                    or c.get('studio') != self.e.syncer.box_id
                    or c.get('account') != self.e.membership_policy.key(0)
                    or time.time() - c.get('created', 0) > 14 * 86400):
                return self.reply(c, 'הבקשה כבר לא שייכת לחיבור הפעיל או שפגה. לא בוצע שינוי.')
            if c['operation'] == 'list':
                reply = await self.choose_session(c)
                await self.e.store.take_prompt(cid)
                return reply
            session = await self.e.store.get_session(c['schedule_id'])
            if not session or session_identity(session) != c['identity']:
                return self.reply(c, 'פרטי האימון השתנו. פתחו את האימון המעודכן לפני פעולה.')
            from .rules import date, datetime
            if datetime.fromisoformat(f"{session['date']}T{session['start_time']}") <= datetime.now():
                return self.reply(c, 'האימון כבר התחיל. לא בוצע שינוי.')
            plans = await self.e._planned_sessions(date.today().isoformat(), '9999-12-31')
            plan = next((p for p in plans if p['schedule_id'] == c['schedule_id']), None)
            if (not plan or session.get('user_booked') is not None
                    or session.get('user_in_standby') is not None or self.e._blocked(session)):
                return self.reply(c, 'האימון כבר אינו ממתין לתכנון הזה. לא בוצע שינוי.')
            if plan.get('membership_user_id') != c.get('selected'):
                return self.reply(c, 'בחירת המנוי כבר השתנתה. פתחו את התכנון המעודכן.')
            op = c['operation']
            pending = await self.e.store.get_meta(self.e.membership_policy.key(0) + ':uncertain') or {}
            if str(session['schedule_id']) in pending:
                await self.e.store.take_prompt(cid)
                if op == 'skip_once':
                    # Stop future intent without erasing a possible upstream
                    # write or its conservative quota hold.
                    await self.e.store.set_automation_skip(session['schedule_id'], True)
                    await self.e.store.unwatch(session['schedule_id'])
                    await self.e.store.answer_batch(c.get('group'))
                    await self.e.reconcile_planned_quota()
                    await self.e.schedule_openings()
                    return self.reply(c, '✓ דילוג חד־פעמי נשמר. האוטומציה לשאר האימונים נשארת פעילה.\nניסיון ההרשמה הקודם נשאר בבירור; הרשמה קיימת לא בוטלה.')
                return self.reply(c, 'תוצאת ניסיון ההרשמה עדיין בבירור. אין צורך באישור מנוי נוסף.\nאפשר לבדוק את מצב ההזמנה ב׳שלי׳ או לדלג על האימון הזה.', await self.actions(c))
            if op in ('uncertain_info', 'skip_once'):
                return self.reply(c, 'הבירור כבר הסתיים. פתחו את מצב האימון המעודכן.')
            if op in ('keep_change', 'drop_change'):
                if not await self.e.store.intent_change(session):
                    return self.reply(c, 'השינוי כבר טופל. לא בוצע שינוי נוסף.')
                if op == 'keep_change':
                    try:
                        result = await self.e.confirm_plan_change(session['schedule_id'], intent_token(session))
                    except ArboxError as err:
                        return self.reply(c, str(err))
                    message = '✓ האימון המעודכן אושר.\n' + result.get('reason', 'התכנון נשמר')
                else:
                    if plan.get('planning_source') == 'autobook':
                        await self.e.store.set_automation_skip(session['schedule_id'], True)
                    else:
                        await self.e.store.unwatch(session['schedule_id'])
                    message = '✓ התכנון הזה בוטל.'
                await self.e.store.take_prompt(cid)
                await self.e.store.answer_batch(c.get('group'))
                return self.reply(c, message)
            if op in ('open', 'ignore', 'members'):
                # Opening the correction flow is an answer too: stop the
                # notifier from escalating the original notice to another channel.
                await self.e.store.take_prompt(cid)
            if op == 'open':
                change = await self.e.store.intent_change(session)
                detail = change['reason'] + '\nהתכנון מושהה · נדרש אישור' if change else 'איך לטפל באימון?'
                return self.reply(c, self.label(session) + '\n\n' + detail, await self.actions(c))
            if op == 'ignore':
                return self.reply(c, f"להפסיק לתכנן {session['category_name']} בסטודיו הזה?\n\nהרשמות קיימות לא יבוטלו.",
                    [[await self.button('כן, התעלם מהסוג הזה', 'ignore_confirm', c),
                      await self.button('חזרה', 'open', c)]])
            if op == 'ignore_confirm':
                if not await self.e.store.take_prompt(cid):
                    return self.reply(c, 'הבקשה כבר טופלה.')
                self.e.settings.block_category(session['category_name'])
                for row in plans:
                    if row.get('category_name') == session['category_name']:
                        await self.e.store.unwatch(row['schedule_id'])
                await self.e.store.answer_batch(c.get('group'))
                await self.e.reconcile_planned_quota()
                await self.e.schedule_openings()
                await self.e.store.log_event('info', 'planning',
                    f"התעלמות מסוג שיעור · {session['category_name']}",
                    'לבקשת המשתמש מההתראה; התכנונים הוסרו מהמכסה', session['schedule_id'])
                return self.reply(c, f"✓ {session['category_name']} נוסף להתעלמות.\nהתכנונים הוסרו מהמכסה. ניתן לשנות זאת בהגדרות הסטודיו.")
            if op == 'members':
                return await self.choose_member(c, session)
            if op in ('member', 'assign'):
                return await self.assign(c, session, cid, confirm=op == 'assign')
            if op == 'assign_auto':
                if not await self.e.store.take_prompt(cid):
                    return self.reply(c, 'הבקשה כבר טופלה.')
                await self.e.store.set_watch_membership(session['schedule_id'], None)
                await self.e.store.answer_batch(c.get('group'))
                await self.e.reconcile_planned_quota()
                await self.e.schedule_openings()
                return self.reply(c, 'הבחירה האוטומטית הוחזרה לאימון הזה.',
                                  result={'ok': True, 'membership_user_id': None})
            return self.reply(c, 'פעולה לא מוכרת.')

    async def choose_session(self, c):
        page = int(c.get('page', 0))
        items = c['items']
        buttons = []
        for item in items[page:page + 2]:
            session = await self.e.store.get_session(item['schedule_id'])
            if session:
                text = f"{session['date'][8:10]}.{session['date'][5:7]} · {session['start_time'][:5]} · {session['category_name']}"
                buttons.append([await self.button(text[:80], 'open', item)])
        if len(items) > 2:
            buttons.append([await self.button('אימונים נוספים', 'list', c,
                                               page=(page + 2) % len(items))])
        return self.reply(c, 'איזה אימון לבדוק?', buttons)

    async def member_option(self, c, session, member):
        policy = await self.e.membership_policy.get(member)
        category = session.get('category_id')
        compatible = eligible({**member, 'policy': policy}, session)
        manual = bool(category is not None and not compatible
                      and not policy.get('categories_known')
                      and not policy.get('contradiction')
                      and category not in policy.get('denied_category_ids', [])
                      and policy.get('quota_known'))
        if not compatible and not manual:
            reason = policy.get('reason') or 'נדרשת השלמת אימות המנוי'
            if category in policy.get('denied_category_ids', []):
                reason = 'Arbox דחה את סוג השיעור עבור המנוי'
            elif policy.get('categories_known') and category not in set(policy.get('category_ids', [])) | set(policy.get('booked_category_ids', [])) | set(policy.get('preflight_category_ids', [])):
                reason = 'לא כולל את סוג השיעור'
            return {'member': member, 'policy': policy, 'available': False,
                    'reason': reason}
        proposed = dict(policy)
        if manual:
            proposed.update(state='ready', confirmed_category_ids=[*policy.get('confirmed_category_ids', []), category])
        quota = await self.e.quota_status(target_date=session['date'],
            extra_plans=[{**session, 'membership_user_id': member['id']}],
            policy_overrides={member['id']: proposed}) or {}
        state = quota.get('plan_states', {}).get(str(session['schedule_id']), {})
        return {'member': member, 'policy': policy, 'manual': manual,
                'available': state.get('state') == 'ready', 'reason': state.get('reason'),
                'preflight': category in policy.get('preflight_category_ids', []),
                'quota': next((m for m in quota.get('memberships', []) if m['id'] == member['id']), {})}

    async def choose_member(self, c, session):
        members = [m for m in await self.e.store.get_meta('memberships') or []
                   if self.e._membership_valid_on(m, session['date'])]
        options = [await self.member_option(c, session, m) for m in members]
        lines = [self.label(session), '', 'בחירת מנוי לאימון הזה:']
        for option in options:
            status = ('דרוש אישור שהשיעור כלול' if option.get('manual') else 'מתאים · המכסה מספיקה') if option['available'] else option['reason']
            lines += [f"• {option['member'].get('plan') or 'מנוי'} — {status}"]
        selectable = [o for o in options if o['available']]
        page = int(c.get('page', 0))
        buttons = []
        for o in selectable[page:page + 2]:
            buttons.append([await self.button(o['member'].get('plan') or 'מנוי', 'member', c,
                member_id=o['member']['id'], fingerprint=fingerprint(o['member']),
                policy_digest=policy_digest(o['policy']))])
        if len(selectable) > 2:
            buttons.append([await self.button('מנויים נוספים', 'members', c, page=(page + 2) % len(selectable))])
        else:
            buttons.append([await self.button('חזרה', 'open', c)])
        if not selectable:
            lines += ['', 'אין כרגע מנוי שניתן לשייך בבטחה. התכנון נשאר מושהה.']
        return self.reply(c, '\n'.join(lines), buttons)

    async def assign(self, c, session, cid, *, confirm):
        if not str(c.get('policy_digest', '')).startswith(POLICY_DIGEST_VERSION):
            return self.reply(c, 'הבחירה נוצרה לפני עדכון המערכת. פתחו מחדש את בחירת המנוי.',
                              await self.actions(c))
        members = await self.e.store.get_meta('memberships') or []
        member = next((m for m in members if m['id'] == c.get('member_id')), None)
        if (not member or fingerprint(member) != c.get('fingerprint')
                or not self.e._membership_valid_on(member, session['date'])):
            return self.reply(c, 'פרטי המנוי השתנו. בחרו מחדש.', await self.actions(c))
        option = await self.member_option(c, session, member)
        if policy_digest(option['policy']) != c.get('policy_digest'):
            return self.reply(c, 'תנאי הזכאות או מגבלות השימוש במנוי השתנו. רעננו ובחרו שוב את המנוי.',
                              await self.actions(c))
        if not option['available']:
            return self.reply(c, f"לא ניתן לשייך: {option['reason']}\nהתכנון נשאר מושהה.", await self.actions(c))
        if not confirm:
            extra = (f"נדרש אישורך לפי מידע מהסטודיו: המנוי כולל {session['category_name']}.\n" if option.get('manual') else '')
            return self.reply(c, f"{self.label(session)}\n\nלשייך ל־{member.get('plan')}?\n{extra}המכסה נבדקה ומספיקה לאימון.",
                [[await self.button('מאשר ומשייך', 'assign', c), await self.button('חזרה', 'members', c, page=0)]])
        if not await self.e.store.take_prompt(cid):
            return self.reply(c, 'הבקשה כבר טופלה.')
        if option.get('manual'):
            await self.e.membership_policy.confirm_category(member, session['category_id'], c['fingerprint'])
        # Pinning an automatic occurrence makes this membership choice explicit
        # for this occurrence only; it never changes the recurring rule/default.
        watches = await self.e.store.list_watchlist(pending_only=True)
        watch = next((w for w in watches if w['schedule_id'] == session['schedule_id']), None)
        if watch:
            await self.e.store.set_watch_membership(session['schedule_id'], member['id'])
        else:
            await self.e.store.watch(session['schedule_id'], membership_user_id=member['id'])
        await self.e.store.answer_batch(c.get('group'))
        await self.e.reconcile_planned_quota()
        await self.e.schedule_openings()
        await self.e.store.log_event('info', 'planning',
                                     'מנוי שויך לאימון' if c.get('origin') == 'panel' else 'מנוי שויך מההתראה',
                                     member.get('plan'), session['schedule_id'])
        return self.reply(c, f"✓ האימון שויך ל־{member.get('plan')}.\nהתכנון פעיל, בכפוף לבדיקת ההתאמה והמכסה בעת ההרשמה.",
                          result={'ok': True, 'membership_user_id': member['id']})
