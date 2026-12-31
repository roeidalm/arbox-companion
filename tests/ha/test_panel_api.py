"""Panel authorization, fixed transport, studio binding and concurrent reads."""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from custom_components.arbox import panel_api as api
from test_feedback import coordinator, Response


class PanelTests(unittest.IsolatedAsyncioTestCase):
    async def test_native_workflows_keep_view_action_permissions_and_studio_binding(self):
        calls = []
        async def request(server, method, path, *args, **kwargs):
            calls.append((method, path, args, kwargs))
            return {'studio_id': 8} if path == '/panel/context' else {'ok': True}
        self.entry.options[api.VIEW_USERS] = ['user']
        with patch.object(api, 'request', request):
            for resource, path, params in [
                ('registration_options', '/schedule/123/registration-options', {'schedule_id': 123}),
                ('friend_invite_options', '/schedule/123/friend-invites', {'schedule_id':123}),
                ('class_standby_policy', '/schedule/123/standby-policy', {'schedule_id': 123}),
                ('community_friends', '/community/friends', {'query': 'Test'}),
                ('community_shop', '/community/shop', {}),
                ('community_shop_detail', '/community/shop/42', {'product_id': 42}),
                ('community_receipts', '/community/receipts', {}),
                ('community_receipt_file', '/community/receipts/7', {'receipt_id': 7}),
                ('community_notifications', '/community/notifications', {}),
                ('community_standby_policy', '/standby-policy', {}),
                ('diagnostics', '/diagnostics', {}),
                ('calendar_location', '/calendar/location', {}),
            ]:
                await api.ws_read.__wrapped__(self.hass, self.conn, {
                    'id': 1, 'entry_id': 'one', 'resource': resource,
                    'params': {'studio_id': 8, **params}})
                self.assertEqual(calls[-1][1], path)
                self.assertEqual(calls[-1][2], (8,))
            calls.clear()
            for action, data in [('single_class', {'schedule_id': 123, 'token': 'opaque'}),
                                 ('receipt_save', {'membership_id': 42, 'title': 'Invoice', 'content_base64': 'encoded'}),
                                 ('friend_action', {'user_id': 42, 'action': 'addFriend'}),
                                 ('friend_invite', {'schedule_id':123,'friend_user_id':42,'occurrence_token':'a'*32})]:
                await api.ws_action.__wrapped__(self.hass, self.conn, {
                    'id': 2, 'entry_id': 'one', 'action': action, 'studio_id': 8, 'data': data})
            self.assertEqual(calls, [])
            self.entry.options[api.ACTION_USERS] = ['user']
            await api.ws_action.__wrapped__(self.hass, self.conn, {
                'id': 3, 'entry_id': 'one', 'action': 'single_class', 'studio_id': 8,
                'data': {'schedule_id': 123, 'token': 'opaque'}})
            self.assertEqual(calls[-1], ('POST', '/schedule/123/single-class', (8,), {'data': {'token': 'opaque'}}))
            await api.ws_action.__wrapped__(self.hass, self.conn, {
                'id': 4, 'entry_id': 'one', 'action': 'receipt_save', 'studio_id': 8,
                'data': {'membership_id': 42, 'title': 'Invoice', 'content_base64': 'encoded'}})
            self.assertEqual(calls[-1], ('POST', '/community/receipts', (8,),
                {'data': {'membership_id': 42, 'title': 'Invoice', 'content_base64': 'encoded'}}))

    async def test_invoice_preferences_and_cleanup_are_fixed_scoped_actions(self):
        actions=[('calendar_location_save','PUT','/calendar/location',{'address':'Personal street'},{'address':'Personal street'}),
                 ('friend_preferences','PUT','/community/friends/preferences',{'notify_shared_classes':False},{'notify_shared_classes':False}),
                 ('friend_invite','POST','/schedule/123/friend-invites',{'schedule_id':123,'friend_user_id':42,'occurrence_token':'a'*32},{'friend_user_id':42,'occurrence_token':'a'*32}),
                 ('friend_nickname','PUT','/community/friends/42/nickname',{'user_id':42,'nickname':'גל'},{'nickname':'גל'}),
                 ('receipt_policy','PUT','/community/receipts/policy',{'auto_save':True},{'auto_save':True}),
                 ('receipt_refresh','POST','/community/receipts/refresh',{},{}),
                 ('receipt_source','POST','/community/receipts/source',{'source_id':'a'*32,'action':'download_only'},{'source_id':'a'*32,'action':'download_only'}),
                 ('receipt_delete','DELETE','/community/receipts/7',{'receipt_id':7},{}),
                 ('receipt_clear','DELETE','/community/receipts',{}, {})]
        calls=[]
        async def request(server,method,path,*args,**kwargs):
            calls.append((method,path,args,kwargs))
            return {'studio_id':8}
        self.entry.options[api.VIEW_USERS]=['user']
        with patch.object(api,'request',request):
            for action,method,path,data,body in actions:
                await api.ws_action.__wrapped__(self.hass,self.conn,{'id':1,'entry_id':'one','action':action,'studio_id':8,'data':data})
                self.assertEqual(self.conn.send_error.call_args.args[1],'forbidden')
            self.assertEqual(calls,[])
            self.entry.options[api.ACTION_USERS]=['user']
            for action,method,path,data,body in actions:
                await api.ws_action.__wrapped__(self.hass,self.conn,{'id':2,'entry_id':'one','action':action,'studio_id':8,'data':data})
                self.assertEqual(calls[-1],(method,path,(8,),{'data':body}))

    async def test_receipt_download_rejects_paths_and_requires_view_access(self):
        for params in ({'studio_id':8}, {'studio_id':8,'receipt_id':True},
                       {'studio_id':8,'receipt_id':'../other'}, {'studio_id':8,'receipt_id':-1}):
            self.entry.options[api.VIEW_USERS] = ['user']
            await api.ws_read.__wrapped__(self.hass,self.conn,{'id':1,'entry_id':'one',
                'resource':'community_receipt_file','params':params})
            self.assertEqual(self.conn.send_error.call_args.args[1], 'invalid_input')
        self.server._session.request.assert_not_called()
        self.entry.options.clear()
        await api.ws_read.__wrapped__(self.hass,self.conn,{'id':2,'entry_id':'one',
            'resource':'community_receipt_file','params':{'studio_id':8,'receipt_id':7}})
        self.assertEqual(self.conn.send_error.call_args.args[1], 'forbidden')

    async def test_free_strategy_crosses_only_fixed_write_routes_and_diagnostics_rejects_stale_studio(self):
        calls = []
        async def request(server, method, path, *args, **kwargs):
            calls.append((method, path, args, kwargs))
            return {'studio_id': 8} if path == '/panel/context' else {'ok': True}
        self.entry.options[api.ACTION_USERS] = ['user']
        with patch.object(api, 'request', request):
            await api.ws_action.__wrapped__(self.hass, self.conn, {'id': 2, 'entry_id': 'one',
                'action': 'watch', 'studio_id': 8, 'data': {'schedule_id': 123, 'booking_strategy': 'free_service'}})
            self.assertEqual(calls[-1][3]['data']['booking_strategy'], 'free_service')
            await api.ws_action.__wrapped__(self.hass, self.conn, {'id': 3, 'entry_id': 'one',
                'action': 'rule_save', 'studio_id': 8, 'data': {'name': 'Free', 'booking_strategy': 'free_service'}})
            self.assertEqual(calls[-1][3]['data']['booking_strategy'], 'free_service')
            await api.ws_read.__wrapped__(self.hass, self.conn, {'id': 4, 'entry_id': 'one',
                'resource': 'diagnostics', 'params': {'studio_id': 9}})
            self.assertEqual(self.conn.send_error.call_args.args[1], 'conflict')
            self.assertFalse(any(c[1] == '/diagnostics' for c in calls))

    async def test_shop_details_reject_invalid_product_and_stale_studio(self):
        self.entry.options[api.VIEW_USERS] = ['user']
        for params in ({'studio_id': 8}, {'studio_id': 8, 'product_id': True},
                       {'studio_id': 8, 'product_id': '../other'}, {'studio_id': 8, 'product_id': -1}):
            await api.ws_read.__wrapped__(self.hass, self.conn, {'id': 1, 'entry_id': 'one',
                'resource': 'community_shop_detail', 'params': params})
            self.assertEqual(self.conn.send_error.call_args.args[1], 'invalid_input')
        self.server._session.request.assert_not_called()
        with patch.object(api, 'request', return_value={'studio_id': 9}) as req:
            await api.ws_read.__wrapped__(self.hass, self.conn, {'id': 1, 'entry_id': 'one',
                'resource': 'community_shop_detail', 'params': {'studio_id': 8, 'product_id': 42}})
            self.assertEqual(self.conn.send_error.call_args.args[1], 'conflict')
            req.assert_called_once()

    def setUp(self):
        self.entry = SimpleNamespace(domain="arbox", title="My Arbox", options={})
        self.server = coordinator()
        self.hass = SimpleNamespace(data={"arbox": {"one": self.server}},
            config_entries=SimpleNamespace(async_get_entry=lambda key: self.entry if key == "one" else None))
        self.user = SimpleNamespace(id="user", is_active=True, is_admin=False)
        self.conn = SimpleNamespace(user=self.user, send_error=Mock(), send_result=Mock())

    async def test_permissions_admin_view_action_and_unconfigured(self):
        self.assertFalse(api.authorized(self.hass, None, "one"))
        self.assertFalse(api.authorized(self.hass, self.user, "one"))
        self.entry.options[api.VIEW_USERS] = ["user"]
        self.assertTrue(api.authorized(self.hass, self.user, "one"))
        self.assertFalse(api.authorized(self.hass, self.user, "one", True))
        self.entry.options[api.ACTION_USERS] = ["user"]
        self.assertTrue(api.authorized(self.hass, self.user, "one", True))
        self.user.is_admin = True
        self.entry.options = {}
        self.assertTrue(api.authorized(self.hass, self.user, "one", True))
        self.assertFalse(api.authorized(self.hass, self.user, "other"))
        self.user.is_active = False
        self.assertFalse(api.authorized(self.hass, self.user, "one"))

    async def test_cancellation_preview_and_confirmed_booking_use_fixed_scoped_transport(self):
        calls = []
        async def request(server, method, path, *args, **kwargs):
            calls.append((method, path, args, kwargs))
            return {'studio_id': 8} if path == '/panel/context' else {'ok': True}
        self.entry.options[api.VIEW_USERS] = ['user']
        with patch.object(api, 'request', request):
            await api.ws_read.__wrapped__(self.hass, self.conn, {
                'id': 1, 'entry_id': 'one', 'resource': 'cancellation_preview',
                'params': {'schedule_id': 123, 'studio_id': 8}})
            self.assertEqual(calls[-1], ('GET', '/schedule/123/cancellation', (8,), {'params': {}}))
            calls.clear()
            msg = {'id':2,'entry_id':'one','action':'cancel','studio_id':8,
                   'data':{'schedule_id':123,'booking_id':456,'late_cancel':True,'reason_code':'work'}}
            await api.ws_action.__wrapped__(self.hass, self.conn, msg)
            self.assertEqual(calls, [])
            self.entry.options[api.ACTION_USERS] = ['user']
            await api.ws_action.__wrapped__(self.hass, self.conn, msg)
            self.assertEqual(calls[-1], ('POST', '/cancel', (8,), {'data': msg['data']}))
    async def test_entries_do_not_disclose_unauthorized_accounts(self):
        await api.ws_entries.__wrapped__(self.hass, self.conn, {"id": 1})
        self.assertEqual(self.conn.send_result.call_args.args[1], {"entries": []})
        self.entry.options[api.VIEW_USERS] = ["user"]
        await api.ws_entries.__wrapped__(self.hass, self.conn, {"id": 2})
        self.assertEqual(self.conn.send_result.call_args.args[1], {"entries": [
            {"entry_id": "one", "title": "My Arbox", "can_write": False}]})

    async def test_google_sync_requires_action_permission_and_frozen_studio(self):
        msg = {'id':1, 'entry_id':'one', 'action':'google_calendar_sync', 'studio_id':8, 'data':{}}
        self.entry.options[api.VIEW_USERS] = ['user']
        await api.ws_action.__wrapped__(self.hass, self.conn, msg)
        self.server._session.request.assert_not_called()
        self.entry.options[api.ACTION_USERS] = ['user']
        await api.ws_action.__wrapped__(self.hass, self.conn, msg)
        args,kw = self.server._session.request.call_args
        self.assertEqual(args, ('POST','http://internal-arbox:8000/api/calendar/google/sync'))
        self.assertEqual(kw['headers']['X-Arbox-Studio-Id'], '8')
        self.assertEqual(kw['json'], {})

    async def test_fixed_mutation_endpoint_with_studio_header(self):
        self.entry.options[api.ACTION_USERS] = ["user"]
        await api.ws_action.__wrapped__(self.hass, self.conn, {"id": 1, "entry_id": "one",
            "action": "skip", "studio_id": 8, "data": {"schedule_id": 123}})
        args, kw = self.server._session.request.call_args
        self.assertEqual(args, ("PUT", "http://internal-arbox:8000/api/automations/occurrences/123/skip"))
        self.assertEqual(kw["headers"]["X-Arbox-Studio-Id"], "8")
        self.assertFalse(kw["allow_redirects"])
        self.assertNotIn("must-never-leave-ha", str(self.conn.send_result.call_args))
        self.server._session.request.reset_mock()
        for data in ({"schedule_id": "../../settings"}, {"schedule_id": 1, "url": "http://evil"}):
            await api.ws_action.__wrapped__(self.hass, self.conn, {"id": 1, "entry_id": "one",
                "action": "skip", "studio_id": 8, "data": data})
        self.server._session.request.assert_not_called()

    async def test_changed_workout_confirmation_is_action_only_and_scoped(self):
        self.entry.options[api.VIEW_USERS] = ['user']
        msg = {'id':1, 'entry_id':'one', 'action':'planning_confirm_change', 'studio_id':8,
               'data':{'schedule_id':123, 'expected_token':'details-reviewed'}}
        await api.ws_action.__wrapped__(self.hass, self.conn, msg)
        self.server._session.request.assert_not_called()
        self.entry.options[api.ACTION_USERS] = ['user']
        await api.ws_action.__wrapped__(self.hass, self.conn, msg)
        args,kw = self.server._session.request.call_args
        self.assertEqual(args, ('POST','http://internal-arbox:8000/api/planning/123/confirm-change'))
        self.assertEqual(kw['json'], {'expected_token':'details-reviewed'})
        self.assertEqual(kw['headers']['X-Arbox-Studio-Id'], '8')

    async def test_calendar_export_is_a_scoped_read_without_arbitrary_urls(self):
        self.entry.options[api.VIEW_USERS] = ['user']
        calls = []
        async def request(server, method, path, *args, **kwargs):
            calls.append((method, path, args, kwargs))
            return {'studio_id': 8} if path == '/panel/context' else {'ics': 'BEGIN:VCALENDAR', 'google': 'https://calendar.google.com/'}
        msg = {'id': 1, 'entry_id': 'one', 'resource': 'calendar_export', 'params': {'schedule_id': 123}}
        with patch.object(api, 'request', request):
            await api.ws_read.__wrapped__(self.hass, self.conn, msg)
            self.assertEqual(calls[-1], ('GET', '/calendar/export', (8,), {'params': {'schedule_id': 123}}))
            self.assertFalse(self.conn.send_result.call_args.args[1]['can_write'])
            calls.clear()
            await api.ws_read.__wrapped__(self.hass, self.conn, {**msg, 'params': {'url': 'https://example.com'}})
            self.assertEqual(calls, [])
            self.entry.options = {}
            await api.ws_read.__wrapped__(self.hass, self.conn, msg)
            self.assertEqual(calls, [])

    async def test_attendees_is_on_demand_view_read_bound_to_requested_studio(self):
        self.entry.options[api.VIEW_USERS] = ['user']
        calls = []
        roster = {'studio_id': 8, 'schedule_id': 123, 'status': 'available',
                  'attendees': [{'name': 'Member', 'image_url': 'https://res.cloudinary.com/arbox/image/upload/member.jpg'}]}
        async def request(server, method, path, *args, **kwargs):
            calls.append((method, path, args, kwargs))
            return {'studio_id': 8} if path == '/panel/context' else roster
        msg = {'id': 1, 'entry_id': 'one', 'resource': 'attendees',
               'params': {'schedule_id': 123, 'studio_id': 8}}
        with patch.object(api, 'request', request):
            for _ in range(2):
                await api.ws_read.__wrapped__(self.hass, self.conn, msg)
                self.assertEqual(calls[-1], ('GET', '/schedule/123/attendees', (8,), {'params': {}}))
                self.assertEqual(self.conn.send_result.call_args.args[1]['data'], roster)
                self.assertFalse(self.conn.send_result.call_args.args[1]['can_write'])
            self.assertEqual(sum(path == '/schedule/123/attendees' for _, path, _, _ in calls), 2)
            calls.clear()
            await api.ws_read.__wrapped__(self.hass, self.conn,
                {**msg, 'params': {'schedule_id': 123, 'studio_id': 9}})
            self.assertEqual([call[1] for call in calls], ['/panel/context'])
            self.assertEqual(self.conn.send_error.call_args.args[1], 'conflict')
            calls.clear()
            for params in [{}, {'schedule_id': 123}, {'schedule_id': True, 'studio_id': 8},
                           {'schedule_id': '../../settings', 'studio_id': 8},
                           {'schedule_id': 123, 'studio_id': 0},
                           {'schedule_id': 123, 'studio_id': 8, 'url': 'https://example.test'}]:
                await api.ws_read.__wrapped__(self.hass, self.conn, {**msg, 'params': params})
                self.assertEqual(self.conn.send_error.call_args.args[1], 'invalid_input')
            self.assertEqual(calls, [])
            self.entry.options = {}
            await api.ws_read.__wrapped__(self.hass, self.conn, msg)
            self.assertEqual(calls, [])
            self.assertEqual(self.conn.send_error.call_args.args[1], 'forbidden')

    async def test_waitlist_policy_is_studio_bound_and_requires_action_access_to_save(self):
        self.entry.options[api.VIEW_USERS] = ['user']
        msg = {'id': 1, 'entry_id': 'one', 'action': 'standby_policy_save', 'studio_id': 8,
               'data': {'mode': 'before_cutoff', 'min_hours_before': .5}}
        await api.ws_action.__wrapped__(self.hass, self.conn, msg)
        self.server._session.request.assert_not_called()
        self.entry.options[api.ACTION_USERS] = ['user']
        await api.ws_action.__wrapped__(self.hass, self.conn, msg)
        args, kw = self.server._session.request.call_args
        self.assertEqual(args, ('PUT', 'http://internal-arbox:8000/api/standby-policy'))
        self.assertEqual(kw['headers']['X-Arbox-Studio-Id'], '8')
        self.assertEqual(kw['json'], msg['data'])
        self.assertEqual(api.READS['community_standby_policy'], ('/standby-policy', {'studio_id'}))
        self.server._session.request.reset_mock()
        msg.update(action='class_standby_policy_save', data={
            'schedule_id': 123, 'mode': 'inherit', 'occurrence_token': 'current-details'})
        await api.ws_action.__wrapped__(self.hass, self.conn, msg)
        args, kw = self.server._session.request.call_args
        self.assertEqual(args, ('PUT', 'http://internal-arbox:8000/api/schedule/123/standby-policy'))
        self.assertEqual(kw['json'], {'mode': 'inherit', 'occurrence_token': 'current-details'})

    async def test_membership_editor_requires_action_access_and_uses_fixed_path(self):
        self.entry.options[api.VIEW_USERS] = ['user']
        msg = {'id':1, 'entry_id':'one', 'action':'membership_policy_save', 'studio_id':8,
               'data':{'membership_id':20, 'category_ids':[1], 'limits':[{'count':5,'period':'month'}], 'fingerprint':'revision'}}
        await api.ws_action.__wrapped__(self.hass,self.conn,msg)
        self.server._session.request.assert_not_called()
        self.entry.options[api.ACTION_USERS] = ['user']
        await api.ws_action.__wrapped__(self.hass,self.conn,msg)
        args,kw = self.server._session.request.call_args
        self.assertEqual(args,('PUT','http://internal-arbox:8000/api/membership-policies/20'))
        self.assertEqual(kw['headers']['X-Arbox-Studio-Id'],'8')
        self.assertEqual(kw['json']['fingerprint'],'revision')
        self.server._session.request.assert_called_once()

    async def test_membership_repair_and_refresh_require_action_access(self):
        actions = [
            ('membership_refresh', {}, '/memberships/refresh'),
            ('shop_refresh', {}, '/community/shop/refresh'),
            ('shop_checkout', {'product_id':42}, '/community/shop/42/checkout'),
            ('shop_checkout_check', {'token':'scoped'}, '/community/shop/checkout/check'),
            ('shop_checkout_dismiss', {'token':'scoped'}, '/community/shop/checkout/dismiss'),
            ('planning_membership_options', {'schedule_id':123,'refresh':True}, '/planning/123/membership-options'),
            ('planning_membership_assign', {'schedule_id':123,'token':'scoped','confirm_category':True}, '/planning/123/membership'),
        ]
        for action,data,path in actions:
            self.entry.options = {api.VIEW_USERS:['user']}
            self.server._session.request.reset_mock()
            msg = {'id':1,'entry_id':'one','action':action,'studio_id':8,'data':data}
            await api.ws_action.__wrapped__(self.hass,self.conn,msg)
            self.server._session.request.assert_not_called()
            self.entry.options[api.ACTION_USERS] = ['user']
            await api.ws_action.__wrapped__(self.hass,self.conn,msg)
            args,kw = self.server._session.request.call_args
            self.assertEqual(args, ('POST','http://internal-arbox:8000/api'+path))
            self.assertEqual(kw['headers']['X-Arbox-Studio-Id'], '8')
            self.assertNotIn('schedule_id', kw['json'])
            self.assertNotIn('product_id', kw['json'])

    async def test_read_cannot_trigger_refresh_and_readonly_cannot_mutate(self):
        self.entry.options[api.VIEW_USERS] = ["user"]
        await api.ws_read.__wrapped__(self.hass, self.conn, {"id": 1, "entry_id": "one",
            "resource": "schedule", "params": {"refresh": True}})
        await api.ws_action.__wrapped__(self.hass, self.conn, {"id": 2, "entry_id": "one",
            "action": "refresh", "studio_id": 8, "data": {}})
        self.server._session.request.assert_not_called()
        self.assertEqual(self.conn.send_error.call_args.args[1], "forbidden")

    async def test_coalesced_reads_recheck_revocation(self):
        self.entry.options[api.VIEW_USERS] = ["user"]
        started, finish = asyncio.Event(), asyncio.Event()
        calls = []
        async def request(server, method, path, *args, **kwargs):
            calls.append(path)
            if path == "/panel/context":
                await asyncio.sleep(.01)
                return {"studio_id": 8}
            started.set()
            await finish.wait()
            return {"sessions": []}
        msg = {"id": 1, "entry_id": "one", "resource": "me", "params": {}}
        with patch.object(api, "request", request):
            first = asyncio.create_task(api.ws_read.__wrapped__(self.hass, self.conn, msg))
            second = asyncio.create_task(api.ws_read.__wrapped__(self.hass, self.conn, {**msg, "id": 2}))
            await started.wait()
            self.entry.options = {}
            finish.set()
            await asyncio.gather(first, second)
        self.assertEqual(calls.count("/me"), 1)
        self.conn.send_result.assert_not_called()
        self.assertEqual(self.conn.send_error.call_count, 2)

    async def test_timeout_uncertain_without_retry_and_structured_conflict(self):
        self.server._session.request.side_effect = TimeoutError()
        with self.assertRaises(api.PanelError) as raised:
            await api.request(self.server, "POST", "/book", 8, data={"schedule_id": 1})
        self.assertEqual(raised.exception.code, "uncertain")
        self.assertEqual(self.server._session.request.call_count, 1)
        self.server._session.request.side_effect = None
        self.server._session.request.return_value = Response(409, {"detail": {"code": "studio_changed", "studio_id": 9}})
        with self.assertRaises(api.PanelError) as raised:
            await api.request(self.server, "POST", "/book", 8, data={"schedule_id": 1})
        self.assertIn('"studio_changed"', str(raised.exception))


class OptionsTests(unittest.IsolatedAsyncioTestCase):
    async def test_options_select_active_users_and_preserve_other_options(self):
        from custom_components.arbox.config_flow import ArboxOptionsFlow
        from unittest.mock import AsyncMock
        entry = SimpleNamespace(options={"other": True, api.VIEW_USERS: ["deleted"]})
        flow = ArboxOptionsFlow()
        flow.handler = "one"
        flow.hass = SimpleNamespace(
            auth=SimpleNamespace(async_get_users=AsyncMock(return_value=[
                SimpleNamespace(id="person", name="Person", is_active=True, system_generated=False),
                SimpleNamespace(id="internal", name="System", is_active=True, system_generated=True)])),
            config_entries=SimpleNamespace(async_get_known_entry=lambda key: entry))
        form = await flow.async_step_init()
        self.assertEqual(form["type"], "form")
        self.assertEqual(form["data_schema"]({})[api.VIEW_USERS], [])
        invalid = await flow.async_step_init({api.VIEW_USERS: ["internal"]})
        self.assertEqual(invalid["errors"]["base"], "invalid_user")
        result = await flow.async_step_init({api.ACTION_USERS: ["person"]})
        self.assertEqual(result["data"], {"other": True, api.VIEW_USERS: [], api.ACTION_USERS: ["person"]})
