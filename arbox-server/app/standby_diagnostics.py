"""Read-only, account/studio-scoped evidence. Never probes a booking or resends."""
from zoneinfo import ZoneInfo
from .standby_policy import now, scope, class_policy, preview


async def decision(engine, local, state, **details):
    await engine.store.set_meta(f"standby_decision:{scope(engine)}:{local['schedule_id']}", {
        'state': state, 'at': now().isoformat(),
        **{k: v for k, v in details.items() if k in ('reason', 'deadline', 'notification', 'receipt')},
    })


async def poll(engine, **details):
    key = 'standby_poll:' + scope(engine)
    previous = await engine.store.get_meta(key) or {}
    await engine.store.set_meta(key, {**previous, **details})


async def view(engine):
    account = scope(engine)
    rows = []
    for local in await engine.store.get_sessions(date_from=now().astimezone(ZoneInfo(engine.settings.timezone)).date().isoformat(), mine=True):
        if local.get('user_in_standby') is None:
            continue
        selected = await class_policy(engine, local)
        rows.append({'schedule_id': local['schedule_id'], 'category_name': local.get('category_name'),
            'date': local['date'], 'start_time': local.get('start_time'),
            'position': local.get('stand_by_position'), 'source': selected['source'],
            'policy': selected['effective_policy'], 'preview': preview(engine, local, selected['effective_policy']),
            'last_decision': await engine.store.get_meta(f"standby_decision:{account}:{local['schedule_id']}")})
    # Fixed prefix, bounded scan. Old receipts without an account/studio stamp
    # cannot be attributed safely and are intentionally absent here.
    cur = await engine.store.db.execute("SELECT key,value FROM meta WHERE key LIKE 'native_notice:%' ORDER BY rowid DESC LIMIT 200")
    import json
    notices = []
    delivery = getattr(getattr(engine, 'notifier', None), 'discord_delivery', None)
    for row in await cur.fetchall():
        try:
            item = json.loads(row['value'])
        except (TypeError, ValueError):
            continue
        if item.get('account_scope') != account:
            continue
        evidence = []
        receipt_key = row['key']
        receipt = item
        for _ in range(4):
            if not receipt.get('alias_of'):
                break
            linked = await engine.store.get_meta(receipt['alias_of']) or {}
            if linked.get('account_scope') != account:
                break
            receipt_key, receipt = receipt['alias_of'], linked
        if delivery is not None and delivery.db is not None:
            found = await delivery.db.execute('SELECT state,message_id FROM delivery WHERE event_id=?', (receipt_key,))
            evidence = [{'state': r['state'], 'has_provider_receipt': bool(r['message_id'])} for r in await found.fetchall()]
        notices.append({k: item.get(k) for k in ('event_kind', 'event_id', 'at', 'state', 'duplicates')})
        notices[-1]['discord'] = evidence
        if len(notices) == 20:
            break
    recent = []
    cur = await engine.store.db.execute('SELECT key,value FROM meta WHERE key LIKE ? ORDER BY rowid DESC LIMIT 100',
                                        ('standby_decision:' + account + ':%',))
    for row in await cur.fetchall():
        try:
            saved = json.loads(row['value'])
            local = await engine.store.get_session(int(row['key'].rsplit(':', 1)[1]))
        except (ValueError, TypeError):
            continue
        if local:
            if local.get('user_booked') is not None and saved.get('state') not in ('booked', 'auto_booked'):
                saved = {**saved, 'state':'booked', 'at':now().isoformat(), 'reason':'כעת קיימת הרשמה מאומתת בנתוני הסטודיו; מצב ההצעה הישן אינו מצב ההרשמה הנוכחי'}
            recent.append({**saved, **{k:local.get(k) for k in ('schedule_id','category_name','date','start_time')}})
    recent.sort(key=lambda item:item.get('at', ''), reverse=True)
    from .upstream_health import view as upstream_view
    upstream = await upstream_view(engine)
    channels = engine.notifier._eligible('standby')
    return {'studio_id': engine.syncer.box_id, 'server_now': now().isoformat(),
        'timezone': engine.settings.timezone, 'poll_interval_seconds': 60,
        'poll': await engine.store.get_meta('standby_poll:' + account),
        'waiting': rows, 'recent_decisions':recent[:20], 'channels': channels, 'notices': notices,
        'upstream_notifications_enabled': bool(engine.settings.upstream_notifications_enabled),
        'upstream_sources':upstream}
