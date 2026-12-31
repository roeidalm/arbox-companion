const test = require('node:test'), assert = require('node:assert/strict');
const {validOffer, chooseRegistration, mount, openStandbyPolicy} = require('../frontend/native-features.js');
class Element {
  constructor(tag) { this.tagName = tag; this.children = []; this.events = {}; this.attributes = {}; this.textContent = ''; this.checked = false; }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  setAttribute(name, value) { this.attributes[name] = value; }
  addEventListener(name, run) { this.events[name] = run; }
  showModal() { this.open = true; }
  close() { this.open = false; this.events.close?.(); }
  remove() { this.removed = true; }
}
const document = () => ({body: new Element('body'), createElement: tag => new Element(tag)});
const descend = node => [node, ...(node.children || []).filter(n => typeof n === 'object').flatMap(descend)];
const offer = () => ({kind: 'single_class', name: 'שלם על Movement', price: 0, available: true, token: 'x'.repeat(32)});
const response = () => ({studio_id: 10, schedule_id: 701, options: [offer()]});
const deferred = () => {let resolve; const promise = new Promise(r => resolve = r); return {promise, resolve};};

test('calendar address editor previews, saves and resets only after an explicit click', async () => {
  const doc=document(), calls=[];
  const view={studio_id:10,studio_name:'Studio',address:'',original_address:'Original'};
  const ui=mount({document:doc,getStudio:()=>10,request:async(path,studio,options)=>{
    calls.push({path,studio,options});return {...view,address:options?JSON.parse(options.body).address:''};
  }});
  await ui.openCalendarLocation();
  const nodes=descend(doc.body), input=nodes.find(n=>n.type==='text');
  input.value='Personal';input.oninput();
  assert.ok(nodes.some(n=>n.textContent==='מיקום בזימון: Studio, Personal'));
  assert.equal(calls.length,1);
  await nodes.find(n=>n.textContent==='שמירת כתובת').onclick();
  assert.deepEqual(calls[1],{path:'/api/calendar/location',studio:10,options:{method:'PUT',body:'{"address":"Personal"}'}});
  await nodes.find(n=>n.textContent==='חזרה לכתובת המקורית').onclick();
  assert.equal(JSON.parse(calls[2].options.body).address,'');
  assert.ok(nodes.some(n=>n.textContent==='מיקום בזימון: Studio, Original'));
});

test('calendar address cannot write in read-only mode or after changing studios', async () => {
  for(const readonly of [true,false]){
    const doc=document(), calls=[];let studio=10;
    const ui=mount({document:doc,getStudio:()=>studio,canWrite:()=>!readonly,
      request:async(...args)=>{calls.push(args);return {studio_id:10,address:'',original_address:'Original'};}});
    await ui.openCalendarLocation();
    studio=11;
    await descend(doc.body).find(n=>n.textContent==='שמירת כתובת').onclick();
    assert.equal(calls.length,1);
  }
});

const classView = () => ({studio_id: 10, schedule_id: 701, occurrence_token: 'current-details',
  session: {category_name: 'Movement', date: '2026-12-12', start_time: '18:00'},
  source: 'studio', policy: null, studio_policy: {mode: 'notify', min_hours_before: 4},
  effective_policy: {mode: 'notify', min_hours_before: 4}});

test('per-class selector offers inheritance and writes only the occurrence path and current identity', async () => {
  const doc = document(), calls = [];
  const ui = openStandbyPolicy({document: doc, session: {schedule_id: 701}, getStudio: () => 10,
    request: async (path, studio, options) => {calls.push({path, studio, options}); return classView();}});
  await ui.ready;
  assert.equal(ui.isOpen(), true);
  const nodes = descend(doc.body), radios = nodes.filter(n => n.type === 'radio');
  assert.equal(radios.length, 4); assert.equal(radios[0].value, 'inherit'); assert.equal(radios[0].checked, true);
  const form = nodes.find(n => n.tagName === 'form'), hours = nodes.find(n => n.type === 'number');
  radios[0].checked = false; radios[3].checked = true; radios[3].onchange(); hours.value = '.5';
  await form.onsubmit({preventDefault() {}});
  assert.deepEqual(calls[1], {path: '/api/schedule/701/standby-policy', studio: 10,
    options: {method: 'PUT', body: JSON.stringify({mode: 'before_cutoff', min_hours_before: .5, occurrence_token: 'current-details'})}});
  radios[3].checked = false; radios[0].checked = true; radios[0].onchange();
  await form.onsubmit({preventDefault() {}});
  assert.deepEqual(JSON.parse(calls[2].options.body), {mode: 'inherit', occurrence_token: 'current-details'});
  assert.ok(calls.every(c => c.path === '/api/schedule/701/standby-policy'));
  ui.close(); assert.equal(ui.isOpen(), false);
});

test('class choices cannot render after a studio switch or for a mismatched occurrence', async () => {
  for (const mismatch of [false, true]) {
    const doc = document(), data = deferred(); let studio = 10;
    const ui = openStandbyPolicy({document: doc, session: {schedule_id: 701}, getStudio: () => studio, request: () => data.promise});
    if (!mismatch) studio = 11;
    data.resolve({...classView(), ...(mismatch ? {schedule_id: 702} : {})}); await ui.ready;
    assert.equal(descend(doc.body).filter(n => n.type === 'radio').length, 0);
  }
});

test('waitlist policy keeps manual default and sends only the selected studio preference', async () => {
  const doc = document(), host = new Element('section'), calls = [];
  mount({document: doc, host, getStudio: () => 10, request: async (path, studio, options) => {
    calls.push({path, studio, options});
    return {studio_id: 10, policy: {mode: 'notify', min_hours_before: 4}};
  }});
  await host.children[2].children[3].onclick();
  const nodes = descend(doc.body), radios = nodes.filter(n => n.type === 'radio');
  assert.equal(radios.length, 3); assert.equal(radios[0].checked, true);
  const hours = nodes.find(n => n.type === 'number'); assert.equal(hours.disabled, true);
  radios[0].checked = false; radios[2].checked = true; radios[2].onchange();
  assert.equal(hours.disabled, false); hours.value = '.5';
  await nodes.find(n => n.tagName === 'form').onsubmit({preventDefault() {}});
  assert.deepEqual(calls[1], {path: '/api/standby-policy', studio: 10,
    options: {method: 'PUT', body: JSON.stringify({mode: 'before_cutoff', min_hours_before: .5})}});
});

test('HA read-only waitlist preference cannot be saved and stale reads cannot render', async () => {
  for (const stale of [false, true]) {
    const doc = document(), host = new Element('section'), data = deferred(); let studio = 10;
    mount({document: doc, host, getStudio: () => studio, canWrite: () => false, request: () => data.promise});
    const pending = host.children[2].children[3].onclick();
    if (stale) studio = 20;
    data.resolve({studio_id: 10, policy: {mode: 'always', min_hours_before: 4}}); await pending;
    const nodes = descend(doc.body);
    assert.equal(nodes.some(n => n.textContent === 'שמירת התנהגות בהמתנה'), false);
    assert.ok(nodes.filter(n => n.type === 'radio').every(n => n.disabled));
    if (stale) assert.equal(nodes.filter(n => n.type === 'radio').length, 0);
  }
});

test('only explicit zero-price server tokens can enable a single-class choice', () => {
  assert.equal(validOffer(offer()), true);
  for (const patch of [{price: 1}, {price: null}, {price: ''}, {price: false}, {token: ''}, {available: false}, {kind: 'membership'}])
    assert.equal(validOffer({...offer(), ...patch}), false);
});
test('zero-price registration requires a deliberate radio choice and confirmation', async () => {
  const doc = document();
  const pending = chooseRegistration({document: doc, session: {schedule_id: 701}, studio: 10,
    getStudio: () => 10, request: async () => response()});
  await Promise.resolve();
  const dialog = doc.body.children[0], radios = descend(dialog).filter(n => n.tagName === 'input');
  assert.equal(radios[0].checked, true); assert.equal(radios[1].checked, false);
  radios[0].checked = false; radios[1].checked = true;
  dialog.returnValue = 'confirm'; dialog.close();
  assert.deepEqual(await pending, {kind: 'single_class', token: offer().token});
  assert.equal(dialog.removed, true);
});
test('closing or switching studio never returns a usable purchase token', async () => {
  for (const switchStudio of [false, true]) {
    const doc = document(); let studio = 10;
    const pending = chooseRegistration({document: doc, session: {schedule_id: 701}, studio,
      getStudio: () => studio, request: async () => response()});
    await Promise.resolve();
    const dialog = doc.body.children[0];
    if (switchStudio) {studio = 20; dialog.returnValue = 'confirm';}
    dialog.close(); assert.equal(await pending, null);
  }
});
test('mismatched or late studio responses cannot open a chooser', async () => {
  const doc = document(), data = deferred(); let studio = 10;
  const pending = chooseRegistration({document: doc, session: {schedule_id: 701}, studio,
    getStudio: () => studio, request: () => data.promise});
  studio = 20; data.resolve(response());
  await assert.rejects(pending, /הסטודיו השתנה/); assert.equal(doc.body.children.length, 0);
});
test('friend names render as text and HA view-only users receive no action controls', async () => {
  const doc = document(), shadow = new Element('shadow-root'), host = new Element('section');
  const name = '<img src=x onerror=alert(1)>';
  const ui = mount({document: doc, mount: shadow, host, getStudio: () => 10, canWrite: () => false,
    request: async () => ({studio_id: 10, friends: [{id: 42, name, status: 'none', actions: ['addFriend']}]}),
    confirm: () => {throw Error('view-only');}, toast: () => {}});
  await host.children[2].children[0].onclick();
  const nodes = descend(shadow);
  assert.equal(nodes.find(n => n.tagName === 'strong').textContent, name);
  assert.equal(nodes.some(n => n.tagName === 'button' && n.textContent === 'שליחת בקשת חברות'), false);
  assert.equal(doc.body.children.length, 0);
  ui.close(); assert.equal(shadow.children[0].removed, true);
});

test('catalog keeps solo/couple and class-linked options distinct and reads product terms on demand', async () => {
  const doc = document(), host = new Element('section'), calls = [];
  const items = [{id: 1, kind: 'plan', name: 'Solo', price: 100, recurring: true},
    {id: 2, kind: 'plan', name: 'Couple', price: 150},
    {id: 3, kind: 'trial', name: 'Trial for two', price: 0, requires_class_selection: true}];
  mount({document: doc, host, getStudio: () => 10, request: async path => {
    calls.push(path);
    return path.endsWith('/1') ? {studio_id: 10, item: {...items[0], limitations: [
      {header: 'Frequency Limitations', values: ['Up to 4 sessions per month']}]}}
      : {studio_id: 10, items, portal_url: 'https://test.web.arboxapp.com/membership?location=20',
        product_portal_url: 'https://test.web.arboxapp.com/shop?location=20'};
  }});
  await host.children[2].children[2].onclick();
  let nodes = descend(doc.body);
  assert.deepEqual(nodes.filter(n => n.tagName === 'a').map(n => new URL(n.href).pathname), ['/membership', '/shop']);
  assert.deepEqual(nodes.filter(n => n.tagName === 'strong').map(n => n.textContent), ['Solo', 'Couple', 'Trial for two']);
  assert.equal(nodes.filter(n => n.tagName === 'details').length, 1);
  assert.equal(nodes.some(n => n.textContent.includes('חיוב מתחדש')), true);
  await nodes.find(n => n.tagName === 'button' && n.textContent === 'פרטים מלאים מהסטודיו').onclick();
  assert.deepEqual(calls, ['/api/community/shop', '/api/community/shop/1']);
  assert.equal(descend(doc.body).find(n => n.tagName === 'li').textContent, 'Up to 4 sessions per month');
});

test('late product details cannot appear after a studio change', async () => {
  const doc = document(), host = new Element('section'), data = deferred(); let studio = 10;
  mount({document: doc, host, getStudio: () => studio, request: async path => path.endsWith('/1') ? data.promise
    : {studio_id: 10, items: [{id: 1, kind: 'plan', name: 'Solo'}]}});
  await host.children[2].children[2].onclick();
  const button = descend(doc.body).find(n => n.tagName === 'button' && n.textContent === 'פרטים מלאים מהסטודיו');
  const pending = button.onclick(); studio = 20;
  data.resolve({studio_id: 10, item: {id: 1, description: 'LATE PRIVATE TERMS'}}); await pending;
  assert.equal(descend(doc.body).some(n => n.textContent === 'LATE PRIVATE TERMS'), false);
});

test('pass purchase waits for exact inventory evidence, retains a pending flow and never submits payment data', async () => {
  const doc=document(), host=new Element('section'), calls=[];
  const item={id:8,kind:'session',name:'Jam Pass (x1)',price:45};
  const pending={studio_id:10,token:'t'.repeat(32),item,portal_url:'https://studio.web.arboxapp.com/membership?location=20',state:'pending'};
  let found=false;
  mount({document:doc,host,getStudio:()=>10,request:async (path,studio,options)=>{
    calls.push({path,studio,options});
    if(path.endsWith('/check')) return {...pending,state:found?'found':'pending',matched:found?[{id:102,plan:item.name,sessions_left:1}]:[],memberships:[]};
    if(path.endsWith('/checkout')) return pending;
    return {studio_id:10,items:[item],memberships:[{id:101,plan:'Old card',sessions_left:0,end:'2026-12-31'}]};
  }});
  await host.children[2].children[2].onclick();
  const all=()=>descend(doc.body), buy=()=>all().find(n=>n.textContent==='רכישת כרטיסייה');
  assert.ok(all().some(n=>n.textContent==='0 כניסות נותרו לפי Arbox'));
  await buy().onclick();
  assert.equal(calls.length,2); // Preparing alone is not a purchase or a success.
  assert.equal(all().some(n=>n.textContent==='הכרטיסייה נוספה לחשבון'),false);
  assert.equal(all().find(n=>n.tagName==='a').href,pending.portal_url);
  await all().find(n=>n.textContent==='סיימתי לשלם — בדיקת הכרטיסייה').onclick();
  assert.ok(all().some(n=>n.textContent.includes('עדיין לא נמצאה כרטיסייה חדשה')));
  found=true;
  await all().find(n=>n.textContent==='סיימתי לשלם — בדיקת הכרטיסייה').onclick();
  assert.ok(all().some(n=>n.textContent==='הכרטיסייה נוספה לחשבון'));
  assert.ok(calls.every(c=>c.studio===10 && (!c.options || c.options.method==='POST')));
  assert.deepEqual(calls.slice(1).map(c=>c.path),['/api/community/shop/8/checkout','/api/community/shop/checkout/check','/api/community/shop/checkout/check']);
  assert.deepEqual(JSON.parse(calls[2].options.body),{token:pending.token});
});

test('a restored checkout stays scoped and read-only HA cannot prepare or check a purchase', async () => {
  for(const writable of [false,true]) {
    const doc=document(),host=new Element('section'),calls=[];
    mount({document:doc,host,getStudio:()=>10,canWrite:()=>writable,request:async path=>{
      calls.push(path);return {studio_id:10,items:[{id:8,kind:'session',name:'Jam Pass'}],
        pending_checkout:{token:'t'.repeat(32),item:{id:8,name:'Jam Pass'},state:'pending',portal_url:'https://studio.web.arboxapp.com/membership'}};
    }});
    await host.children[2].children[2].onclick();
    const nodes=descend(doc.body);
    assert.equal(nodes.some(n=>n.textContent==='רכישת כרטיסייה'),writable);
    assert.equal(nodes.some(n=>n.textContent==='סיימתי לשלם — בדיקת הכרטיסייה'),writable);
    assert.deepEqual(calls,['/api/community/shop']);
  }
});

test('receipt attachment saves the selected card and original bytes without a payment call', async () => {
  const doc=document(), host=new Element('section'), calls=[];
  const members=[{id:101,plan:'Monthly'},{id:102,plan:'Jam Pass'}];
  mount({document:doc,host,getStudio:()=>10,request:async(path,studio,options)=>{
    calls.push({path,studio,options});return {studio_id:10,items:[],memberships:members,receipts:[]};
  }});
  await host.children[2].children[2].onclick();
  const nodes=descend(doc.body), bytes=new TextEncoder().encode('%PDF-1.7\noriginal\n%%EOF');
  const input=nodes.find(n=>n.type==='file'); input.files=[{size:bytes.length,arrayBuffer:async()=>bytes.buffer}];
  nodes.find(n=>n.attributes['aria-label']==='שם או מספר החשבונית').value='Invoice 13586';
  nodes.find(n=>n.attributes['aria-label']==='הכרטיסייה שאליה לצרף את החשבונית').value='102';
  await nodes.find(n=>n.tagName==='form').onsubmit({preventDefault(){}});
  assert.equal(calls.length,2);assert.equal(calls[1].path,'/api/community/receipts');
  assert.equal(calls[1].studio,10);
  assert.deepEqual(JSON.parse(calls[1].options.body),{membership_id:102,title:'Invoice 13586',content_base64:Buffer.from(bytes).toString('base64')});
  assert.ok(descend(doc.body).some(n=>n.textContent.includes('החשבונית נשמרה לצד הכרטיסייה')));
});

test('receipt upload stops after a studio switch during file reading and read-only HA offers downloads only', async () => {
  const doc=document(),host=new Element('section'), file=deferred(),calls=[];let studio=10;
  mount({document:doc,host,getStudio:()=>studio,request:async path=>{
    calls.push(path);return {studio_id:10,items:[],memberships:[{id:102,plan:'Jam Pass'}]};
  }});
  await host.children[2].children[2].onclick();
  const nodes=descend(doc.body);nodes.find(n=>n.type==='file').files=[{size:40,arrayBuffer:()=>file.promise}];
  nodes.find(n=>n.attributes['aria-label']==='שם או מספר החשבונית').value='Invoice';
  const writing=nodes.find(n=>n.tagName==='form').onsubmit({preventDefault(){}});
  studio=11;file.resolve(new ArrayBuffer(40));await writing;
  assert.deepEqual(calls,['/api/community/shop']);
  const readDoc=document(), readHost=new Element('section');
  mount({document:readDoc,host:readHost,getStudio:()=>10,canWrite:()=>false,request:async()=>({studio_id:10,
    receipts:[{id:7,title:'Invoice 13586',membership_name:'Jam Pass',created:1797077000}]})});
  await readHost.children[2].children[2].onclick();
  const readNodes=descend(readDoc.body);
  assert.equal(readNodes.some(n=>n.type==='file'),false);
  assert.equal(readNodes.some(n=>n.textContent==='הורדת חשבונית'),true);
});

test('shop search includes verified class eligibility and filters product kinds', async () => {
  const doc=document(),host=new Element('section');
  mount({document:doc,host,getStudio:()=>10,request:async()=>({studio_id:10,items:[
    {id:1,kind:'session',name:'Entry card',limitations:[{header:'Available Classes',values:['Open Jam']}]},
    {id:2,kind:'plan',name:'Monthly acro'}]})});
  await host.children[2].children[2].onclick();
  const search=descend(doc.body).find(n=>n.type==='search'),filter=descend(doc.body).find(n=>n.attributes['aria-label']==='סוג מוצר בחנות');
  search.value='open jam';search.oninput();
  assert.equal(descend(doc.body).filter(n=>n.tagName==='article').length,1);
  filter.value='plan';filter.onchange();
  assert.equal(descend(doc.body).filter(n=>n.tagName==='article').length,0);
});

test('notification inbox displays only known read state and rejects unsafe portal links', async () => {
  const doc = document(), host = new Element('section');
  mount({document: doc, host, getStudio: () => 10, request: async () => ({studio_id: 10,
    notifications: [{id: '1', title: 'Request', has_read: false}, {id: '2', title: 'Old', has_read: true},
      {id: '3', title: 'Unknown', has_read: null}], items: [], portal_url: 'https://evil.example/'})});
  await host.children[2].children[1].onclick();
  assert.deepEqual(descend(doc.body).filter(n => n.className === 'native-read-state').map(n => n.textContent), ['טרם נקראה', 'נקראה']);
  await host.children[2].children[2].onclick();
  assert.equal(descend(doc.body).some(n => n.tagName === 'a'), false);
});

test('hypothetical preview uses the server clock and inclusive threshold, including immediate acceptance', () => {
  const {previewDecision} = require('../frontend/native-features.js');
  const preview = {server_now:'2026-12-12T12:00:00Z', start_at:'2026-12-12T16:00:00Z'};
  assert.match(previewDecision(preview,{mode:'before_cutoff',min_hours_before:4}), /תאושר אוטומטית/);
  assert.match(previewDecision(preview,{mode:'before_cutoff',min_hours_before:4},1), /אישור ידני/);
  assert.match(previewDecision(preview,{mode:'always',min_hours_before:720},4*3600000-1), /תאושר אוטומטית/);
  assert.match(previewDecision(preview,{mode:'always',min_hours_before:0},4*3600000), /כבר התחיל/);
  assert.match(previewDecision(preview,{mode:'before_cutoff',min_hours_before:''}), /סף שעות תקין/);
});

test('class preview updates draft without writing and retains the saved decision until save', async () => {
  const doc = document(), calls = [];
  const response = {...classView(), preview:{server_now:'2099-12-12T12:00:00Z', start_at:'2099-12-12T16:00:00Z'}};
  const ui = openStandbyPolicy({document:doc, session:{schedule_id:701},getStudio:()=>10,
    request:async (...args)=>{calls.push(args);return response;}});
  await ui.ready;
  const nodes = descend(doc.body), radios = nodes.filter(n=>n.type==='radio');
  radios[0].checked = false; radios[2].checked = true; radios[2].onchange();
  assert.match(nodes.find(n=>n.textContent.startsWith('בתצוגה הנוכחית:')).textContent,/תאושר אוטומטית/);
  assert.match(nodes.find(n=>n.textContent.startsWith('הבחירה השמורה:')).textContent,/אישור ידני/);
  assert.equal(calls.length,1); ui.close();
});

test('diagnostics reads scoped evidence and does not turn queued messages into delivery proof', async () => {
  const doc=document(), host=new Element('section'), calls=[];
  const ui=mount({document:doc, host, getStudio:()=>10, request:async (...args)=>{calls.push(args);return {
    studio_id:10,server_now:'2026-12-12T12:00:00Z',timezone:'Asia/Jerusalem',poll:{status:'ok',watching:1},channels:['discord'],waiting:[{schedule_id:701,category_name:'Movement',date:'2026-12-12',position:3,policy:{mode:'notify',min_hours_before:4}}],
    notices:[{event_id:'42',event_kind:'reminder',state:'submitted',duplicates:2,discord:[]}]
  };}});
  await host.children[2].children[4].onclick();
  assert.deepEqual(calls, [['/api/diagnostics',10]]);
  const copies=descend(doc.body).map(n=>n.textContent).join('\n');
  assert.match(copies,/אין עדיין קבלת מסירה מקושרת/);
  assert.match(copies,/2 ניסיונות כפולים נחסמו/);
  assert.match(copies,/בהמתנה · מקום 3/);
  ui.close();
});

test('waitlist label renders only a verified positive integer, including first place',()=>{
 const {waitlistLabel}=require('../frontend/native-features.js');
 assert.equal(waitlistLabel(1),'בהמתנה · מקום 1');
 assert.equal(waitlistLabel(3),'בהמתנה · מקום 3');
 for(const value of [null,undefined,0,-1,NaN,Infinity,true,'3',{}]) assert.equal(waitlistLabel(value),'בהמתנה');
});

test('invoice controls persist the selected opt-in, require deletion confirmation and keep download-only distinct', async () => {
  const doc=document(),host=new Element('section'),calls=[];let approval=false;
  const row={id:7,title:'Invoice',membership_name:'Jam',created:1797077000};
  const data={studio_id:10,items:[],memberships:[],receipts:[row],invoice_policy:{auto_save:false},
    source_documents:[{id:'a'.repeat(32),title:'Source',issued:'2026-12-12',amount:45,disposition:'available'}]};
  mount({document:doc,host,getStudio:()=>10,confirm:()=>approval,request:async(path,studio,options)=>{
    calls.push({path,studio,options});return {...data,
      ...(options?.method==='DELETE'?{receipts:[]}:{}),
      ...(path.endsWith('/policy')?{invoice_policy:JSON.parse(options.body)}:{}),
      ...(path.endsWith('/source')?{provider_url:'https://arboxinvoice.co.il/api/document',error:'provider_blocked'}:{})};
  }});
  await host.children[2].children[2].onclick();
  const find=text=>descend(doc.body).find(n=>n.textContent===text);
  const toggle=descend(doc.body).find(n=>n.type==='checkbox');
  toggle.checked=true;await toggle.onchange();
  assert.equal(calls.at(-1).path,'/api/community/receipts/policy');
  assert.deepEqual(JSON.parse(calls.at(-1).options.body),{auto_save:true});
  await find('הורדה בלבד — בלי לשמור במערכת').onclick();
  assert.deepEqual(JSON.parse(calls.at(-1).options.body),{source_id:'a'.repeat(32),action:'download_only'});
  const provider=find('להורדה אצל ספק החשבונית');
  assert.equal(provider.target,'_blank');assert.equal(provider.rel,'noopener noreferrer');
  let count=calls.length;await find('מחיקת חשבונית שמורה').onclick();assert.equal(calls.length,count);
  approval=true;await find('מחיקת חשבונית שמורה').onclick();
  assert.equal(calls.at(-1).path,'/api/community/receipts/7');assert.equal(calls.at(-1).options.method,'DELETE');
  assert.ok(find('העותק הפעיל נמחק. הוא לא יישמר שוב אוטומטית'));
});

test('read-only invoice panel exposes no saving, source download reservation or deletion actions', async () => {
  const doc=document(),host=new Element('section');
  mount({document:doc,host,getStudio:()=>10,canWrite:()=>false,request:async()=>({studio_id:10,
    receipts:[{id:7,title:'Invoice',created:1797077000}],
    source_documents:[{id:'a'.repeat(32),title:'Source',disposition:'available'}]})});
  await host.children[2].children[2].onclick();
  const nodes=descend(doc.body);
  assert.equal(nodes.some(n=>n.type==='checkbox'),false);
  assert.equal(nodes.some(n=>['שמירת מסמך מהסטודיו','הורדה בלבד — בלי לשמור במערכת','מחיקת חשבונית שמורה'].includes(n.textContent)),false);
  assert.equal(nodes.some(n=>n.textContent==='הורדת חשבונית'),true);
});

test('friend management separates incoming, outgoing and accepted relations and refreshes after a deliberate action', async () => {
  const doc=document(),host=new Element('section'),calls=[];
  const response={studio_id:10,preferences:{notify_shared_classes:true},friends:[
    {id:42,name:'Incoming',status:'received',actions:['approveFriend']},
    {id:43,name:'Outgoing',status:'sent',actions:['abortFriendRequest']},
    {id:44,name:'Accepted',status:'friends',actions:['removeFriend']}]};
  const ui=mount({document:doc,host,getStudio:()=>10,confirm:()=>true,request:async(path,studio,options)=>{
    calls.push({path,studio,options});return response;}});
  await ui.openFriends();
  const nodes=descend(doc.body);
  assert.ok(nodes.some(n=>n.textContent==='בקשות שהתקבלו · 1'));
  assert.ok(nodes.some(n=>n.textContent==='בקשות שנשלחו · 1'));
  await nodes.find(n=>n.textContent==='אישור חברות').onclick();
  assert.equal(calls[1].path,'/api/community/friends/42');
  assert.deepEqual(JSON.parse(calls[1].options.body),{action:'approveFriend'});
  assert.equal(calls[2].path,'/api/community/friends');
});

test('personal nickname edits save the exact friend and clearing restores the original name immediately', async () => {
  const doc=document(),host=new Element('section'),calls=[];let changed=0;
  const original='Long Native Name',alias='<img src=x onerror=alert(1)>';
  const ui=mount({document:doc,host,getStudio:()=>10,onFriendsChanged:()=>{changed++;},request:async(path,studio,options)=>{
    calls.push({path,studio,options});
    if(options?.method==='PUT') return {studio_id:10,user_id:42,nickname:JSON.parse(options.body).nickname || null};
    return {studio_id:10,friends:[{id:42,name:original,original_name:original,nickname:null,status:'friends',actions:[]}]};
  }});
  await ui.openFriends();
  const find=text=>descend(doc.body).find(n=>n.textContent===text);
  const form=descend(doc.body).find(n=>n.className==='native-nickname-editor');
  assert.equal(form.hidden,true);find('עריכת כינוי').onclick();assert.equal(form.hidden,false);
  const input=descend(form).find(n=>n.type==='text');assert.equal(input.value,'');assert.equal(input.placeholder,original);
  input.value=alias;await form.onsubmit({preventDefault(){}});
  assert.deepEqual(calls.at(-1),{path:'/api/community/friends/42/nickname',studio:10,options:{method:'PUT',body:JSON.stringify({nickname:alias})}});
  assert.ok(find(alias));assert.ok(find('הכינוי נשמר'));assert.equal(descend(form).some(n=>n.tagName==='img'),false);
  await find('חזרה לשם מהאפליקציה').onclick();
  assert.equal(JSON.parse(calls.at(-1).options.body).nickname,'');assert.ok(find(original));assert.equal(input.value,'');
  assert.ok(find('השם מהאפליקציה מוצג שוב'));assert.equal(changed,0);
  ui.close();assert.equal(changed,1);
});

test('class invitations require an explicit exact friend choice and send only one native invitation',async()=>{
  const doc=document(),calls=[];
  const rows=[{id:42,name:'גל',original_name:'Native A',can_invite:true,invite_state:'ready'},
    {id:45,name:'גל',original_name:'Native B',can_invite:true,invite_state:'ready'},
    {id:46,name:'Booked',can_invite:false,invite_state:'booked'}];
  const data={studio_id:10,schedule_id:701,occurrence_token:'a'.repeat(32),session:{category_name:'Movement',date:'2026-12-20',start_time:'18:30'},friends:rows};
  const pending=deferred();
  const ui=mount({document:doc,getStudio:()=>10,request:async(path,studio,options)=>{
    calls.push({path,studio,options});return options?.method==='POST' ? pending.promise : data;
  }});
  await ui.openInvite({schedule_id:701});
  let nodes=descend(doc.body),radios=nodes.filter(n=>n.type==='radio'),send=nodes.find(n=>n.textContent==='שליחת הזמנה');
  assert.equal(radios.length,3);assert.ok(radios.every(n=>!n.checked));assert.equal(radios[2].disabled,true);
  assert.equal(send.disabled,true);await send.onclick();assert.equal(calls.length,1);
  radios[1].checked=true;radios[1].onchange();assert.equal(send.textContent,'שליחת הזמנה ל־גל');
  const submitted=send.onclick();await send.onclick();assert.equal(calls.length,2);
  assert.deepEqual(calls[1],{path:'/api/schedule/701/friend-invites',studio:10,options:{method:'POST',body:JSON.stringify({friend_user_id:45,occurrence_token:'a'.repeat(32)})}});
  pending.resolve({studio_id:10,schedule_id:701,friend_user_id:45,state:'sent',message:'Arbox accepted'});await submitted;
  nodes=descend(doc.body);radios=nodes.filter(n=>n.type==='radio');
  assert.equal(radios.find(n=>n.value==='45').disabled,true);assert.equal(radios.find(n=>n.value==='42').disabled,false);
  assert.equal(send.disabled,true);assert.ok(nodes.some(n=>n.textContent==='Arbox accepted'));
});

test('invitation search clears a prior choice and read-only or switched-studio users cannot send',async()=>{
  const response={studio_id:10,schedule_id:701,occurrence_token:'a'.repeat(32),session:{},friends:[{id:42,name:'Alias',can_invite:true,invite_state:'ready'}]};
  const doc=document(),calls=[];let studio=10,write=true;
  const ui=mount({document:doc,getStudio:()=>studio,canWrite:()=>write,request:async(...args)=>{calls.push(args);return response;}});
  await ui.openInvite({schedule_id:701});
  let nodes=descend(doc.body),radio=nodes.find(n=>n.type==='radio'),send=nodes.find(n=>n.textContent==='שליחת הזמנה');
  radio.checked=true;radio.onchange();assert.equal(send.disabled,false);
  const search=nodes.find(n=>n.type==='search');search.value='Another';search.oninput();assert.equal(send.disabled,true);
  search.value='';search.oninput();radio=descend(doc.body).find(n=>n.type==='radio');radio.checked=true;radio.onchange();
  studio=11;await send.onclick();assert.equal(calls.length,1);
  ui.close();studio=10;write=false;await ui.openInvite({schedule_id:701});
  nodes=descend(descend(doc.body).find(n=>n.tagName==='dialog' && n.open));assert.ok(nodes.filter(n=>n.type==='radio').every(n=>n.disabled));
  await nodes.find(n=>n.textContent==='שליחת הזמנה').onclick();assert.equal(calls.length,2);
});

test('uncertain invitation acknowledgement disables resending and stale previews cannot select a recipient',async()=>{
  const doc=document();let studio=10;
  const data={studio_id:10,schedule_id:701,occurrence_token:'a'.repeat(32),session:{},friends:[{id:42,name:'Friend',can_invite:true,invite_state:'ready'}]};
  const ui=mount({document:doc,getStudio:()=>studio,request:async(path,target,options)=>options?.method==='POST'
    ? {studio_id:10,schedule_id:701,friend_user_id:42,state:'unconfirmed',message:'No second attempt'} : data});
  await ui.openInvite({schedule_id:701});
  const radio=descend(doc.body).find(n=>n.type==='radio');radio.checked=true;radio.onchange();
  await descend(doc.body).find(n=>n.textContent==='שליחת הזמנה ל־Friend').onclick();
  assert.equal(descend(doc.body).find(n=>n.type==='radio').disabled,true);
  assert.ok(descend(doc.body).some(n=>n.textContent==='No second attempt'));
  ui.close();const pending=deferred();
  const stale=mount({document:doc,getStudio:()=>studio,request:()=>pending.promise});
  const opening=stale.openInvite({schedule_id:701});studio=11;pending.resolve(data);await opening;
  assert.equal(descend(doc.body).filter(n=>n.open).length,1);
  assert.equal(descend(doc.body).filter(n=>n.tagName==='dialog' && n.open).flatMap(descend).some(n=>n.type==='radio'),false);
});

test('view-only nickname controls are absent and stale studio saves cannot change visible names', async () => {
  const response={studio_id:10,friends:[{id:42,name:'Native',original_name:'Native',status:'friends',actions:[]}]};
  const doc=document(),host=new Element('section');
  const readonly=mount({document:doc,host,getStudio:()=>10,canWrite:()=>false,request:async()=>response});
  await readonly.openFriends();assert.equal(descend(doc.body).some(n=>n.textContent==='עריכת כינוי'),false);
  readonly.close();
  let studio=10;const pending=deferred(),calls=[];
  const ui=mount({document:doc,getStudio:()=>studio,request:async(path,...args)=>{
    calls.push(path);return path.endsWith('/nickname') ? pending.promise : response;
  }});
  await ui.openFriends();
  const form=descend(doc.body).filter(n=>!n.removed).find(n=>n.className==='native-nickname-editor');
  descend(form).find(n=>n.type==='text').value='Alias';
  const save=form.onsubmit({preventDefault(){}});studio=11;
  pending.resolve({studio_id:10,user_id:42,nickname:'Alias'});await save;
  assert.equal(descend(doc.body).some(n=>n.textContent==='Alias'),false);
  const count=calls.length;await form.onsubmit({preventDefault(){}});assert.equal(calls.length,count);
});

test('diagnostics distinguishes an unavailable feed from a healthy independent inbox without hiding coverage limits', async () => {
  const doc=document(),host=new Element('section');
  mount({document:doc,host,getStudio:()=>10,request:async()=>({studio_id:10,timezone:'Asia/Jerusalem',
    channels:['discord'],upstream_notifications_enabled:true,waiting:[],notices:[],upstream_sources:{
      feed:{state:'failed',checked_at:'2026-12-15T12:00:00+00:00',error:'שגיאת שרת אצל Arbox',status_code:500,failures:3},
      inbox:{state:'ok',checked_at:'2026-12-15T12:00:00+00:00'}}})});
  await host.children[2].children[4].onclick();
  const nodes=descend(doc.body);
  assert.ok(nodes.some(n=>n.textContent==='פיד ההודעות של Arbox'));
  assert.ok(nodes.some(n=>n.textContent.includes('HTTP 500')));
  assert.ok(nodes.some(n=>n.textContent==='מרכז ההתראות של Arbox'));
  assert.ok(nodes.some(n=>n.textContent.includes('בפיד בלבד עשויות להתעכב')));
});
