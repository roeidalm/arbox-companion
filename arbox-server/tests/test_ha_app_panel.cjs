const assert = require("node:assert/strict");
const test = require("node:test");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");
function harness() {
  const file = path.resolve(
    __dirname,
    "../../custom_components/arbox/frontend/app-panel.js",
  );
  let Panel;
  const context = {
    ArboxNative: require("../frontend/native-features.js"),
    calendarRange: (date) => ({date_from:date,date_to:date}),
    calendarSignature: () => ({}),
    journalSignature: () => ({}),
    HTMLElement: class {
      attachShadow() {}
    },
    customElements: {
      get() {},
      define(_, ctor) {
        Panel = ctor;
      },
    },
    window: {},
    document: { hidden: false },
    URL,
    Intl,
    Date,
    Option: class {},
    setTimeout,
    clearTimeout,
  };
  vm.runInNewContext(
    fs
      .readFileSync(file, "utf8")
      .replace(/^import .*;\n/gm, "")
      .replaceAll("export ", "")
      .replaceAll(
        "import.meta.url",
        JSON.stringify("https://ha.example/arbox_frontend/app-panel.js"),
      ),
    context,
  );
  const panel = new Panel(),
    calls = [];
  panel._entry = { entry_id: "account-1", can_write: true };
  panel._hass = {
    connected: true,
    callWS: async (message) => {
      calls.push(message);
      return { data: { ok: true } };
    },
  };
  panel.load = async () => {};
  panel.toast = () => {};
  return { panel, calls, context };
}
test("mutations use only HA websocket with frozen studio and entry context", async () => {
  const { panel, calls } = harness();
  await panel.act(
    "book",
    { schedule_id: 41, membership_user_id: 2 },
    { studio_id: 7 },
  );
  assert.deepEqual(JSON.parse(JSON.stringify(calls)), [
    {
      type: "arbox/panel/action",
      entry_id: "account-1",
      action: "book",
      studio_id: 7,
      data: { schedule_id: 41, membership_user_id: 2 },
    },
  ]);
});

test('calendar addresses use fixed HA transport and reject writes from read-only users', async () => {
  const {panel,calls}=harness();panel._currentContext={studio_id:7};
  panel._hass.callWS=async msg=>{calls.push(msg);return {data:{studio_id:7,address:'Street'}};};
  await panel.nativeRequest('/api/calendar/location',7);
  await panel.nativeRequest('/api/calendar/location',7,{method:'PUT',body:'{"address":"Street"}'});
  assert.deepEqual(JSON.parse(JSON.stringify(calls)),[
    {type:'arbox/panel/read',entry_id:'account-1',resource:'calendar_location',params:{studio_id:7}},
    {type:'arbox/panel/action',entry_id:'account-1',action:'calendar_location_save',studio_id:7,data:{address:'Street'}}]);
  panel._entry.can_write=false;
  await assert.rejects(panel.nativeRequest('/api/calendar/location',7,{method:'PUT',body:'{"address":"Other"}'}));
  assert.equal(calls.length,2);
});
test("view-only and offline clients never send a mutation", async () => {
  const { panel, calls } = harness();
  panel._entry.can_write = false;
  await assert.rejects(panel.act("book", { schedule_id: 1 }, { studio_id: 7 }));
  panel._entry.can_write = true;
  panel._hass.connected = false;
  await assert.rejects(panel.act("book", { schedule_id: 1 }, { studio_id: 7 }));
  assert.equal(calls.length, 0);
});
test('attendees use HA read transport with frozen workout and studio, including view-only users', async () => {
  const {panel, calls} = harness();
  panel._entry.can_write = false;
  panel._currentContext = {studio_id: 7};
  const roster = {studio_id: 7, schedule_id: 41, status: 'available', attendees: [{name: 'Member'}]};
  panel._hass.callWS = async message => { calls.push(message); return {data: roster, context: {studio_id: 7}}; };
  assert.equal(await panel.readAttendees(41, 7), roster);
  assert.deepEqual(JSON.parse(JSON.stringify(calls)), [{type: 'arbox/panel/read', entry_id: 'account-1',
    resource: 'attendees', params: {schedule_id: 41, studio_id: 7}}]);
  for (const change of ['entry', 'studio', 'response']) {
    panel._entry.entry_id = 'account-1'; panel._currentContext = {studio_id: 7};
    let finish;
    panel._hass.callWS = () => new Promise(resolve => finish = resolve);
    const pending = panel.readAttendees(41, 7);
    if (change === 'entry') panel._entry.entry_id = 'account-2';
    if (change === 'studio') panel._currentContext = {studio_id: 8};
    finish({data: roster, context: {studio_id: change === 'response' ? 8 : 7}});
    await assert.rejects(pending, /הסטודיו השתנה/);
  }
});
test("uncertain mutation is never retried automatically", async () => {
  const { panel, calls } = harness();
  panel._hass.callWS = async (msg) => {
    calls.push(msg);
    throw { code: "uncertain", message: "connection lost" };
  };
  await assert.rejects(panel.act("book", { schedule_id: 1 }, { studio_id: 7 }));
  assert.equal(calls.length, 1);
  assert.equal(panel._writing, false);
});
test("duplicate click is refused while first write is pending", async () => {
  const { panel } = harness();
  let finish;
  panel._hass.callWS = () => new Promise((resolve) => (finish = resolve));
  const first = panel.act("book", { schedule_id: 1 }, { studio_id: 7 });
  await assert.rejects(panel.act("book", { schedule_id: 1 }, { studio_id: 7 }));
  finish({ data: { ok: true } });
  await first;
});
test("vacation and quota continuation wait for explicit confirmation", async () => {
  const { panel, calls } = harness();
  let confirm;
  panel.confirm = (text, run) => (confirm = run);
  panel._hass.callWS = async (msg) => {
    calls.push(msg);
    return {
      data:
        calls.length === 1
          ? {
              needs_confirm: true,
              confirm_kind: "vacation",
              conflict: "vacation",
            }
          : { ok: true },
    };
  };
  await panel.act("watch", { schedule_id: 1 }, { studio_id: 7 });
  assert.equal(calls.length, 1);
  assert.equal(typeof confirm, "function");
  await confirm();
  assert.equal(calls[1].data.ignore_vacation, true);
  assert.equal(calls[1].studio_id, 7);
});
test("late cancellation waits for explicit confirmation", async () => {
  const { panel, calls } = harness();
  let confirm;
  panel.confirm = (text, run) => (confirm = run);
  panel._hass.callWS = async (msg) => {
    calls.push(msg);
    if (calls.length === 1)
      throw { message: JSON.stringify("late_cancel_required: confirm") };
    return { data: { ok: true } };
  };
  await panel.act(
    "cancel",
    { schedule_id: 1, reason_code: "illness" },
    { studio_id: 7 },
  );
  assert.equal(calls.length, 1);
  await confirm();
  assert.equal(calls[1].data.late_cancel, true);
  assert.equal(calls[1].data.reason_code, "illness");
});
test('HA reads cancellation conditions before one explicit confirmation and one mutation', async()=>{
  const {panel,context,calls}=harness();
  context.ArboxCancellation=require('../frontend/cancel-confirmation.js');
  panel.context=()=>({studio_id:7});
  const session={schedule_id:1,user_booked:22,category_name:'HS',date:'2026-11-12',start_time:'18:30'};
  panel.read=async(resource,params)=>{
    assert.equal(resource,'cancellation_preview');assert.equal(params.studio_id,7);
    return {context:{studio_id:7},data:{studio_id:7,schedule_id:1,booking_id:22,late_cancel:true,standby:false}};
  };
  let confirmations=0,confirm;
  panel.confirm=(text,run)=>{confirmations++;assert.match(text,/ביטול מאוחר/);confirm=run;};
  await panel.cancelSession(session,()=>({reason_code:'illness'}),{studio_id:7});
  assert.equal(confirmations,1);assert.equal(calls.length,0);
  await confirm();assert.equal(calls.length,1);assert.equal(calls[0].data.late_cancel,true);
  assert.equal(calls[0].data.booking_id,22);assert.equal(confirmations,1);
});
test("hidden pages do not read or redraw", async () => {
  const { panel, context, calls } = harness();
  panel.load = Object.getPrototypeOf(panel).load;
  panel._built = true;
  context.document.hidden = true;
  await panel.load();
  assert.equal(calls.length, 0);
});

test("overlapping refreshes coalesce without invalidating slow reads", async () => {
  const { panel } = harness();
  panel.load = Object.getPrototypeOf(panel).load;
  panel._built = true;
  panel._data = { summary: {} };
  panel._error = {};
  panel._sync = {};
  panel.render = () => {};
  let resolve;
  const waiting = new Promise((r) => (resolve = r));
  const reads = [];
  panel.read = async (resource) => {
    reads.push(resource);
    await waiting;
    return { data: {}, context: { studio_id: 8 }, can_write: true };
  };
  const first = panel.load();
  const firstBatch = [...reads];
  assert.ok(firstBatch.includes("watchlist"));
  assert.equal(new Set(firstBatch).size, firstBatch.length);
  const second = panel.load();
  assert.deepEqual(reads, firstBatch, "overlapping refresh must reuse the pending batch");
  resolve();
  await Promise.all([first, second]);
  assert.deepEqual(reads, firstBatch, "completion must not trigger duplicate reads");
  assert.deepEqual(Object.keys(panel._data), firstBatch);
  assert.equal(panel.context().studio_id, 8);
});

test("switching studio clears cached data from inactive tabs while preserving open draft", async () => {
  const { panel } = harness();
  panel.load = Object.getPrototypeOf(panel).load;
  panel._built = true;
  panel._data = { summary: {}, rules: { rules: ["old studio"] } };
  panel._currentContext = { studio_id: 7 };
  panel._error = {};
  panel._sync = {};
  panel.render = () => {};
  const draft = { open: true, notes: "keep this" };
  panel._dialog = draft;
  panel.read = async () => ({
    data: {},
    context: { studio_id: 8 },
    can_write: true,
  });
  await panel.load();
  assert.equal(panel._data.rules, undefined);
  assert.equal(panel._dialog, draft);
  assert.equal(panel.context().studio_id, 8);
});

test("a mixed studio batch is refused instead of merging accounts", async () => {
  const { panel } = harness();
  panel.load = Object.getPrototypeOf(panel).load;
  panel._built = true;
  panel._data = { summary: { old: true } };
  let error;
  panel.connectionError = (message) => (error = message);
  panel.read = async (resource) => ({
    data: {},
    context: { studio_id: resource === "summary" ? 7 : 8 },
  });
  await panel.load();
  assert.ok(error);
  assert.equal(panel._data.summary.old, true);
});

test("unchanged polling data does not detach focused DOM controls", () => {
  const { panel, context } = harness();
  context.document.createElement = () => ({});
  panel.shadowRoot = { activeElement: null };
  panel._meta = {};
  let replacements = 0;
  panel._content = { replaceChildren: () => replacements++ };
  panel.render_overview = () => {};
  panel.render();
  panel.render();
  assert.equal(replacements, 1);
  panel._data.summary = { last_sync: "2026-09-05T12:00:00" };
  panel.render();
  assert.equal(replacements, 2);
});

function nativeDialogHarness(field) {
  const {panel, context} = harness();
  context.document.createElement = () => ({});
  panel.shadowRoot = {activeElement: null}; panel._meta = {};
  panel._tab = 'studio'; panel._currentContext = {studio_id: 7};
  let replacements = 0, open = false;
  panel._content = {replaceChildren: () => replacements++};
  panel[field] = {isOpen: () => open, close: () => {open = false;}};
  panel.render_studio = panel.render_mine = () => {panel[field].close();};
  panel.render(); open = true;
  return {panel, isOpen: () => open, replacements: () => replacements};
}

test('uncertain automatic occurrence can be skipped without confirming membership or clearing the hold', async () => {
  const {panel,context,calls}=harness();
  const make=tag=>({tag,childNodes:[],dataset:{},classList:{add(){}},append(...nodes){this.childNodes.push(...nodes);}});
  context.document.createElement=make;context.calendarLinks=()=>make('span');
  panel._currentContext={studio_id:7};
  panel.attendeesButton=()=>make('span');panel.inviteFriendButton=()=>null;panel.standbyPolicyButton=()=>make('span');
  const flatten=n=>n && typeof n==='object' ? [n,...(n.childNodes||[]).flatMap(flatten)] : [];
  const s={schedule_id:41,date:'2026-12-18',start_time:'13:00',end_time:'14:15',category_name:'HS',autobook_match:true,planning:{state:'uncertain',reason:'Unknown attempt'}};
  const card=panel.mineCard(s);
  const skip=flatten(card).find(n=>n.textContent==='דילוג על המועד');
  assert.ok(skip);await skip.onclick();
  assert.equal(calls.length,1);assert.equal(calls[0].action,'skip');assert.equal(calls[0].studio_id,7);
  assert.equal(calls[0].data.schedule_id,41);
  const skipped=flatten(panel.mineCard({...s,automation_skipped:true}));
  assert.ok(skipped.some(n=>n.textContent?.includes('דולג הפעם · ניסיון קודם בבירור')));
  assert.ok(skipped.some(n=>n.textContent==='החזרת המועד'));
  panel._entry.can_write=false;
  assert.ok(!flatten(panel.mineCard(s)).some(n=>n.textContent==='דילוג על המועד'));
});

test('changed polling data preserves an open native dialog and its owner', () => {
  for (const field of ['_nativeFeatures', '_standbyPolicy']) {
    const h = nativeDialogHarness(field);
    h.panel._data.summary = {last_sync: '2026-12-11T18:30:00'};
    h.panel.render();
    assert.equal(h.isOpen(), true);
    assert.equal(h.replacements(), 1);
  }
});

test('account, studio, view and permission changes close native dialogs before rendering', () => {
  for (const field of ['_nativeFeatures', '_standbyPolicy']) for (const change of ['account', 'studio', 'view', 'permission']) {
    const h = nativeDialogHarness(field);
    if (change === 'account') h.panel._entry.entry_id = 'account-2';
    if (change === 'studio') h.panel._currentContext.studio_id = 8;
    if (change === 'view') h.panel._tab = 'mine';
    if (change === 'permission') h.panel._entry.can_write = false;
    h.panel.render();
    assert.equal(h.isOpen(), false, `${field} ${change}`);
    assert.equal(h.replacements(), 2);
  }
});

test('My history is read lazily and keeps cancelled and accepted changes visible', async () => {
  const { panel, context } = harness();
  const make = tag => ({tag, childNodes:[], append(...children){this.childNodes.push(...children);}});
  context.document.createElement = make;
  const content = n => typeof n === 'string' ? n : [n.textContent || '', ...n.childNodes.map(content)].join(' ');
  panel._content = make('main');
  panel._tab = 'mine';
  panel._data.history = {sessions:[], changes:[{
    schedule_id:1, date:'2026-09-22', start_time:'20:15', category_name:'Modern dance', coach_name:'Noa',
    status:'planning_change_cancelled', reason_text:'Cancelled after HS changed to Modern dance',
  }, {
    schedule_id:2, date:'2026-09-24', start_time:'10:00', category_name:'Updated class',
    status:'planning_change_accepted', reason_text:'Accepted change from Original class',
  }], events:[]};
  panel.renderMineHistory();
  assert.ok(!content(panel._content).includes('Modern dance'));
  const section = panel._content.childNodes[0];
  let loads = 0; panel.load = async () => loads++;
  section.isConnected = true; section.open = true; section.ontoggle();
  assert.equal(loads, 1);
  panel._content = make('main');
  panel.renderMineHistory();
  const visible = content(panel._content);
  for (const text of ['Modern dance','Noa','HS','Original class','השינוי אושר','בוטל בעקבות שינוי'])
    assert.ok(visible.includes(text), text);
});


test('Google sync is studio scoped and backend errors are not shown as success',async()=>{
 const {panel,calls}=harness();
 await panel.act('google_calendar_sync',{}, {studio_id:7});
 assert.equal(calls[0].action,'google_calendar_sync');assert.equal(calls[0].studio_id,7);
 const messages=[];panel.toast=text=>messages.push(text);
 panel._hass.callWS=async()=>({data:{error:'Google rejected sync'}});
 await assert.rejects(panel.act('google_calendar_sync',{}, {studio_id:7}),/Google rejected sync/);
 assert.ok(messages.every(text=>!text.includes('הושלם')));
});

test('unmatched rule requires explicit confirmation and preserves recurrence and studio', async () => {
  const {panel, calls} = harness();
  let confirm;
  panel.confirm = (_, run) => confirm = run;
  panel._hass.callWS = async msg => {
    calls.push(msg);
    return {data: calls.length === 1 ? {ok:false, needs_confirm:true, confirm_kind:'unmatched_rule', conflict:'אין התאמה'} : {ok:true}};
  };
  const body = panel.rulePayload({name:'Flex', mode:'notify', recurrence_weeks:2, recurrence_anchor:'2026-10-05'});
  await panel.act('rule_save', body, {studio_id:7});
  assert.equal(calls.length, 1);
  await confirm();
  assert.equal(calls[1].data.confirm_unmatched, true);
  assert.equal(calls[1].data.recurrence_weeks, 2);
  assert.equal(calls[1].data.recurrence_anchor, '2026-10-05');
  assert.equal(calls[1].studio_id, 7);
});

test('nickname editing uses a fixed HA action and preserves the open editor until it is closed',async()=>{
  const {panel,calls}=harness();panel._currentContext={studio_id:7};let loads=0;
  panel.load=async()=>{loads++;};
  panel._hass.callWS=async msg=>{calls.push(msg);return {studio_id:7,user_id:42,nickname:'גל'};};
  const result=await panel.nativeRequest('/api/community/friends/42/nickname',7,{method:'PUT',body:JSON.stringify({nickname:'גל'})});
  assert.equal(result.nickname,'גל');assert.equal(loads,0);
  assert.deepEqual(JSON.parse(JSON.stringify(calls[0])),{type:'arbox/panel/action',entry_id:'account-1',action:'friend_nickname',studio_id:7,data:{user_id:42,nickname:'גל'}});
  panel._entry.can_write=false;
  await assert.rejects(panel.nativeRequest('/api/community/friends/42/nickname',7,{method:'PUT',body:JSON.stringify({nickname:''})}));
  assert.equal(calls.length,1);
});

test('class invitations use scoped HA reads and one explicit action without generic success toasts or editor reload',async()=>{
  const {panel,calls}=harness();panel._currentContext={studio_id:7};let loads=0,toasts=0;
  panel.load=async()=>{loads++;};panel.toast=()=>{toasts++;};
  panel._hass.callWS=async msg=>{calls.push(msg);return msg.type==='arbox/panel/read'
    ? {context:{studio_id:7},data:{studio_id:7,schedule_id:701,friends:[]}}
    : {studio_id:7,schedule_id:701,friend_user_id:42,state:'unconfirmed'};};
  await panel.nativeRequest('/api/schedule/701/friend-invites',7);
  await panel.nativeRequest('/api/schedule/701/friend-invites',7,{method:'POST',body:JSON.stringify({friend_user_id:42,occurrence_token:'a'.repeat(32)})});
  assert.equal(loads,0);assert.equal(toasts,0);
  assert.equal(calls[0].resource,'friend_invite_options');assert.equal(calls[0].params.studio_id,7);
  assert.equal(calls[1].action,'friend_invite');assert.equal(calls[1].data.friend_user_id,42);assert.equal(calls[1].data.schedule_id,701);
  await assert.rejects(panel.nativeRequest('/api/schedule/701/friend-invites',8),/הסטודיו השתנה/);
  panel._entry.can_write=false;
  await assert.rejects(panel.nativeRequest('/api/schedule/701/friend-invites',7,{method:'POST',body:JSON.stringify({friend_user_id:42,occurrence_token:'a'.repeat(32)})}));
  assert.equal(calls.length,2);
});
