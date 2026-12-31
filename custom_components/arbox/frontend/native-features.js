/* Member workflows: every upstream operation stays on the authenticated server. */
(function (root) {
  const actionLabels = {addFriend: 'שליחת בקשת חברות', approveFriend: 'אישור חברות',
    abortFriendRequest: 'ביטול בקשת חברות', removeFriend: 'הסרת חברות'};
  const relationLabels = {friends: 'חברים', sent: 'בקשה נשלחה', received: 'בקשה ממתינה לאישור', none: ''};
  const element = (document, tag, text, className) => {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
  };
  function portalURL(href) {
    try {
      const url = new URL(href);
      if (url.protocol === 'https:' && /^[a-z0-9-]+\.web\.arboxapp\.com$/.test(url.hostname)
          && !url.username && !url.password && ['/membership', '/shop'].includes(url.pathname)) return url.href;
    } catch (_) {}
    return null;
  }
  function productTerms(document, target, row, full = false) {
    target.replaceChildren(element(document, 'p', row.description || '', 'hint'));
    for (const section of row.limitations || []) {
      target.append(element(document, 'strong', section.header));
      const list = element(document, 'ul');
      for (const value of section.values || []) list.append(element(document, 'li', value));
      target.append(list);
    }
    if (full && !row.limitations?.length)
      target.append(element(document, 'p', 'לא הוחזרו מגבלות מפורטות. בדקו התאמה ותנאים לפני התשלום באתר הסטודיו.', 'hint'));
  }
  function inventoryRows(document, target, members) {
    target.replaceChildren();
    for (const member of members || []) {
      const item = element(document, 'article', undefined, 'native-owned-pass');
      item.append(element(document, 'strong', member.plan || 'כרטיסייה'));
      const left = member.sessions_left;
      item.append(element(document, 'p', typeof left === 'number' && Number.isFinite(left)
        ? `${left} כניסות נותרו לפי Arbox` : 'יתרת כניסות לא נמסרה מהסטודיו', 'native-pass-balance'));
      const date = value => typeof value === 'string' && /^\d{4}-\d{2}-\d{2}/.test(value) ? value.slice(0,10).split('-').reverse().join('.') : null;
      const start = date(member.start), end = date(member.end);
      item.append(element(document, 'p', [member.active === false ? 'לא פעיל' : 'פעיל בחשבון',
        member.recurring ? 'חיוב מתחדש' : null, start ? 'מתאריך ' + start : null,
        end ? 'בתוקף עד ' + end : 'תאריך תוקף לא נמסר'].filter(Boolean).join(' · '), 'hint'));
      target.append(item);
    }
    if (!members?.length) target.append(element(document, 'p', 'לא נמצאו כרטיסיות או מנויים בחשבון הזה. אפשר לבחור כרטיסייה לרכישה למטה.', 'hint'));
  }
  function waitlistLabel(position) {
    return Number.isSafeInteger(position) && position > 0 ? `בהמתנה · מקום ${position}` : 'בהמתנה';
  }
  function validOffer(option) {
    return option.kind === 'single_class' && option.available === true
      && ['number', 'string'].includes(typeof option.price)
      && String(option.price).trim() !== '' && Number(option.price) === 0
      && typeof option.token === 'string' && /^[A-Za-z0-9_-]{20,100}$/.test(option.token);
  }
  function previewDecision(preview, policy, elapsed = 0) {
    const moment = Date.parse(preview?.server_now) + elapsed;
    const start = Date.parse(preview?.start_at);
    if (!Number.isFinite(moment) || !Number.isFinite(start)) return 'זמן השיעור לא אומת — נדרש אישור ידני';
    if (moment >= start) return 'השיעור כבר התחיל — לא יבוצע אישור אוטומטי';
    const hours = Number(policy.min_hours_before);
    if (policy.mode === 'before_cutoff' && (String(policy.min_hours_before).trim() === '' || !Number.isFinite(hours) || hours < 0 || hours > 720)) return 'יש להזין סף שעות תקין';
    const auto = policy.mode === 'always' || policy.mode === 'before_cutoff' && start - moment >= hours * 3600000;
    const remaining = Math.max(0, (start - moment) / 3600000).toLocaleString('he-IL', {maximumFractionDigits: 2});
    return `${auto ? 'הצעה תקפה תאושר אוטומטית' : 'תישלח הודעה לאישור ידני'} · נותרו ${remaining} שעות לשיעור`;
  }

  async function chooseAutomation({document, mount = document.body, studio, getStudio, selected = 'membership'}) {
    const dialog = element(document, 'dialog'); dialog.dir = 'rtl'; dialog.className = 'native-dialog';
    dialog.setAttribute('aria-label', 'מסלול לתזמון השיעור');
    const form = element(document, 'form'); form.method = 'dialog';
    form.append(element(document, 'h2', 'באיזה מסלול לתזמן?'));
    const select = element(document, 'select'); select.setAttribute('aria-label', 'מסלול הרשמה לאוטומציה');
    for (const [value, title] of [['membership', 'המנוי הרגיל'], ['free_service', 'שיעור בודד ב־0 ₪ בלבד — ללא ניקוב']]) {
      const option = element(document, 'option', title); option.value = value; select.append(option);
    }
    select.value = selected;
    form.append(select, element(document, 'p', 'במסלול 0 ₪ נבדוק הצעה ומחיר מול הסטודיו לפני הרשמה. אם אין הצעה חינמית או שהשיעור מלא, נמתין ונודיע; לא נעבור למנוי ולא נצטרף להמתנה באמצעותו.', 'hint'));
    const cancel = element(document, 'button', 'חזרה'); cancel.value = 'cancel';
    const save = element(document, 'button', 'תזמון השיעור', 'primary'); save.value = 'confirm';
    form.append(cancel, save); dialog.append(form); mount.append(dialog); dialog.showModal();
    return new Promise(resolve => dialog.addEventListener('close', () => {
      const result = dialog.returnValue === 'confirm' && getStudio() === studio ? select.value : null;
      dialog.remove(); resolve(result);
    }, {once:true}));
  }

  async function chooseRegistration({document, mount = document.body, session, studio, getStudio, request, membershipLabel = 'המנוי שנבחר'}) {
    const response = await request(`/api/schedule/${session.schedule_id}/registration-options`, studio);
    if (getStudio() !== studio || response.studio_id !== studio || response.schedule_id !== session.schedule_id)
      throw Error('הסטודיו השתנה. פתחו את האימון מחדש');
    if (!response.options?.length) return {kind: 'membership'};
    const dialog = element(document, 'dialog'); dialog.dir = 'rtl'; dialog.className = 'native-dialog';
    dialog.setAttribute('aria-label', 'אפשרויות הרשמה');
    const form = element(document, 'form'); form.method = 'dialog';
    form.append(element(document, 'h2', 'איך להירשם לשיעור?'),
      element(document, 'p', session.category_name || 'שיעור', 'hint'));
    const regular = element(document, 'input'); regular.type = 'radio'; regular.name = 'registration'; regular.checked = true;
    const regularLabel = element(document, 'label', undefined, 'native-option');
    regularLabel.append(regular, ' שימוש ב־' + membershipLabel); form.append(regularLabel);
    const choices = [];
    for (const option of response.options) {
      const row = element(document, 'label', undefined, 'native-option');
      const radio = element(document, 'input'); radio.type = 'radio'; radio.name = 'registration'; radio.disabled = !validOffer(option);
      choices.push({radio, option});
      const copy = element(document, 'span'); copy.append(element(document, 'strong', option.name),
        element(document, 'small', `${option.price ?? 'מחיר לא זמין'} ₪ · ${option.reason || ''}`, 'hint'));
      row.append(radio, copy); form.append(row);
    }
    const actions = element(document, 'div', undefined, 'dialog-actions');
    const cancel = element(document, 'button', 'חזרה'); cancel.value = 'cancel';
    const accept = element(document, 'button', 'המשך'); accept.value = 'confirm'; accept.className = 'primary';
    actions.append(cancel, accept); form.append(actions); dialog.append(form); mount.append(dialog); dialog.showModal();
    return new Promise(resolve => dialog.addEventListener('close', () => {
      const selected = choices.find(choice => choice.radio.checked && validOffer(choice.option));
      const result = dialog.returnValue !== 'confirm' || getStudio() !== studio ? null
        : selected ? {kind: 'single_class', token: selected.option.token} : {kind: 'membership'};
      dialog.remove(); resolve(result);
    }, {once: true}));
  }

  function mount({document, host, mount: target = document.body, getStudio, request, confirm, toast, onFriendsChanged, canWrite = () => true}) {
    const buttons = element(document, 'div', undefined, 'dialog-actions');
    if (host) {
      host.replaceChildren(element(document, 'h2', 'החשבון באפליקציית הסטודיו'));
      host.append(element(document, 'p', 'נתונים מהחשבון באפליקציית הסטודיו הנבחרת.', 'hint'), buttons);
    }
    let currentDialog = null;
    async function open(kind, session = null) {
      currentDialog?.close();
      const studio = getStudio(), dialog = element(document, 'dialog'); currentDialog = dialog;
      dialog.dir = 'rtl'; dialog.className = 'native-dialog';
      const titles = {calendar_location:'כתובת לזימונים', invite:'הזמנת חבר לשיעור', friends: 'חברים', notifications: 'מרכז ההתראות של Arbox', shop: 'החנות של הסטודיו', diagnostics: 'אבחון המתנה והתראות', policy: session ? 'אישור מקום בשיעור הזה' : 'כשמתפנה מקום בהמתנה'};
      dialog.setAttribute('aria-label', titles[kind]);
      const heading = element(document, 'h2', titles[kind]), close = element(document, 'button', 'סגירה');
      close.onclick = () => dialog.close();
      const content = element(document, 'div'), status = element(document, 'p', 'טוען…', 'hint'); status.setAttribute('role', 'status');
      dialog.append(heading, close);
      const current = () => currentDialog === dialog && dialog.open && getStudio() === studio;
      let friendsChanged = false;
      if (kind === 'calendar_location') {
        const label = element(document,'label','כתובת לזימונים בסטודיו הזה'), input = element(document,'input');
        input.type='text';input.maxLength=500;input.setAttribute('aria-label','כתובת לזימונים');input.disabled=true;
        label.append(input);
        const original=element(document,'p','','hint'), preview=element(document,'p','','hint');
        const save=element(document,'button','שמירת כתובת','primary'), reset=element(document,'button','חזרה לכתובת המקורית');
        save.type=reset.type='button';save.disabled=reset.disabled=true;
        let data=null,busy=false;
        const show=()=>{if(data){original.textContent='כתובת הסטודיו: '+(data.original_address||'לא צוינה');
          preview.textContent='מיקום בזימון: '+[data.studio_name,input.value.trim()||data.original_address].filter(Boolean).join(', ');}};
        const update=async address=>{
          if(!current()||!canWrite()||busy||!data)return;
          busy=true;input.disabled=save.disabled=reset.disabled=true;status.textContent='שומר…';
          try {
            const response=await request('/api/calendar/location',studio,{method:'PUT',body:JSON.stringify({address})});
            if(!current())return;
            if(response.studio_id!==studio)throw Error('הסטודיו השתנה. פתחו מחדש');
            data=response;input.value=data.address||'';show();
            status.textContent=data.sync_queued?'הכתובת נשמרה. אירועי Google המסונכרנים מתעדכנים.':'הכתובת נשמרה ותופיע בזימונים הבאים';
          } catch(error){if(current())status.textContent=error.message;}
          finally {if(current()){busy=false;input.disabled=save.disabled=reset.disabled=!canWrite();}}
        };
        input.oninput=show;save.onclick=()=>update(input.value);reset.onclick=()=>update('');
        dialog.append(label,original,preview,element(document,'p','אפשר לשנות בכל רגע או לחזור לכתובת המקורית. אירועי Google מסונכרנים מתעדכנים; זימון שנוסף ידנית מקובץ צריך להוריד מחדש.','hint'),save,reset,status);
        dialog.addEventListener('close',()=>{dialog.remove();if(currentDialog===dialog)currentDialog=null;},{once:true});
        target.append(dialog);dialog.showModal();
        try {
          const response=await request('/api/calendar/location',studio);
          if(!current())return;
          if(response.studio_id!==studio)throw Error('הסטודיו השתנה. פתחו מחדש');
          data=response;input.value=data.address||'';input.placeholder=data.original_address||'הזינו כתובת';show();
          input.disabled=save.disabled=reset.disabled=!canWrite();status.textContent=canWrite()?'':'החשבון מוגדר לצפייה בלבד';
        } catch(error){if(current())status.textContent=error.message;}
        return;
      }
      if (kind === 'invite') {
        dialog.className += ' native-friend-invite';
        const meta=element(document,'p','','hint'), search=element(document,'input');
        search.type='search';search.placeholder='חיפוש חבר לפי שם או כינוי';search.maxLength=100;
        search.value='';
        search.setAttribute('aria-label','חיפוש חבר להזמנה');
        const selectedText=element(document,'p','יש לבחור חבר אחד לשליחת ההזמנה'), send=element(document,'button','שליחת הזמנה','primary');
        send.type='button';send.disabled=true;
        let data=null, selected=null, busy=false, version=0;
        const resetSelection=()=>{selected=null;send.disabled=true;send.textContent='שליחת הזמנה';selectedText.textContent='יש לבחור חבר אחד לשליחת ההזמנה';};
        const renderFriends=()=>{
          content.replaceChildren();
          const query=search.value.trim().toLocaleLowerCase();
          const rows=(data?.friends || []).filter(row=>(row.name+' '+(row.original_name || '')).toLocaleLowerCase().includes(query));
          for(const row of rows) {
            const label=element(document,'label',undefined,'native-option'), radio=element(document,'input');
            radio.type='radio';radio.name='class-invite-friend';radio.value=String(row.id);
            radio.disabled=busy || !canWrite() || row.can_invite !== true;
            const copy=element(document,'span');copy.append(element(document,'strong',row.name));
            const states={booked:'כבר רשום/ה לשיעור',sent:'כבר נשלחה הזמנה',unconfirmed:'אין אישור לשליחה קודמת; לא נשלח שוב'};
            if(states[row.invite_state])copy.append(element(document,'small',states[row.invite_state],'hint'));
            radio.onchange=()=>{
              if(!current() || !canWrite() || busy || radio.disabled || !radio.checked)return;
              selected=row;selectedText.textContent='ההזמנה תישלח ל־'+row.name;
              send.textContent='שליחת הזמנה ל־'+row.name;send.disabled=false;
            };
            label.append(radio,copy);content.append(label);
          }
          if(!rows.length)content.append(element(document,'p',data?.friends?.length ? 'לא נמצאו חברים בשם הזה' : 'אין עדיין חברים מאושרים להזמנה. אפשר להוסיף ולאשר חברים בניהול החברים.','hint'));
        };
        const load=async()=>{
          const revision=++version;resetSelection();data=null;content.replaceChildren();status.textContent='טוען את השיעור והחברים…';
          try {
            const response=await request(`/api/schedule/${session.schedule_id}/friend-invites`,studio);
            if(!current() || revision !== version)return;
            if(response.studio_id !== studio || response.schedule_id !== session.schedule_id)throw Error('החיבור או השיעור השתנו. פתחו מחדש');
            data=response;const item=response.session || {};
            meta.textContent=[item.category_name,item.date,(item.start_time || '').slice(0,5),item.coach_name].filter(Boolean).join(' · ');
            renderFriends();status.textContent=canWrite() ? '' : 'החשבון מוגדר לצפייה בלבד';
          } catch(error){if(current() && revision === version)status.textContent=error.message;}
        };
        search.oninput=()=>{if(busy)return;resetSelection();renderFriends();};
        send.onclick=async()=>{
          if(!current() || !canWrite() || busy || send.disabled || !selected || !data)return;
          const recipient=selected;busy=true;send.disabled=true;search.disabled=true;
          for(const input of content.querySelectorAll?.('input') || [])input.disabled=true;
          try {
            const result=await request(`/api/schedule/${session.schedule_id}/friend-invites`,studio,{method:'POST',body:JSON.stringify({friend_user_id:recipient.id,occurrence_token:data.occurrence_token})});
            if(!current())return;
            if(result.studio_id !== studio || result.schedule_id !== session.schedule_id || result.friend_user_id !== recipient.id || !['sent','unconfirmed'].includes(result.state))throw Error('לא התקבל אישור תקין לשליחה. רעננו את הרשימה לפני ניסיון נוסף');
            recipient.invite_state=result.state;recipient.can_invite=false;
            resetSelection();renderFriends();status.textContent=result.message;
          } catch(error){
            if(current()){await load();if(current())status.textContent=error.message+' · לא בוצע ניסיון שליחה נוסף';}
          } finally {if(current()){busy=false;search.disabled=false;resetSelection();renderFriends();}}
        };
        const refresh=element(document,'button','רענון רשימת החברים');refresh.type='button';refresh.onclick=()=>{if(!busy)return load();};
        dialog.append(meta,element(document,'p','הזמנה לחבר אחד שתבחר. החבר יוכל לבחור אם להירשם באפליקציית הסטודיו.','hint'),search,content,selectedText,send,status,refresh);
        dialog.addEventListener('close',()=>{version++;dialog.remove();if(currentDialog === dialog)currentDialog=null;},{once:true});
        target.append(dialog);dialog.showModal();await load();return;
      }
      if (kind === 'shop') {
        dialog.className += ' native-pass-shop';
        const owned = element(document, 'section'), inventory = element(document, 'div');
        owned.setAttribute('aria-label', 'הכרטיסיות והמנויים שלי');
        owned.append(element(document, 'h3', 'הכרטיסיות והמנויים שלי'), inventory);
        const checkout = element(document, 'section', undefined, 'native-checkout');
        checkout.setAttribute('aria-label', 'המשך רכישת כרטיסייה'); checkout.hidden = true;
        const controls = element(document, 'div', undefined, 'native-shop-controls');
        const search = element(document, 'input'); search.type = 'search'; search.placeholder = 'למשל Jam או שם השיעור';
        search.setAttribute('aria-label', 'חיפוש כרטיסייה או שיעור');
        const filter = element(document, 'select'); filter.setAttribute('aria-label', 'סוג מוצר בחנות');
        for (const [value, label] of [['all','כל האפשרויות'],['session','כרטיסיות'],['plan','מנויים'],['item','מוצרים'],['class','אפשרויות לפי שיעור']]) {
          const option = element(document, 'option', label); option.value = value; filter.append(option);
        }
        filter.value = 'all'; search.value = ''; controls.append(search, filter);
        const links = element(document, 'div', undefined, 'dialog-actions');
        const refresh = element(document, 'button', 'רענון כרטיסיות והחנות'); refresh.type = 'button';
        let sequence = 0, catalog = [], preparing = false;
        const receipts = element(document, 'section'), receiptList = element(document, 'div');
        receipts.setAttribute('aria-label', 'חשבוניות וקבלות');
        const receiptStatus = element(document, 'p', '', 'hint'); receiptStatus.setAttribute('role', 'status');
        const receiptRefresh = element(document, 'button', 'רענון חשבוניות שמורות'); receiptRefresh.type = 'button';
        const sourceList = element(document, 'div'), sourceRefresh = element(document, 'button', 'בדיקת חשבוניות מהסטודיו'); sourceRefresh.type = 'button';
        const autoLabel = element(document, 'label'), autoSave = element(document, 'input'); autoSave.type = 'checkbox';
        autoSave.setAttribute('aria-label', 'שמירה אוטומטית של חשבוניות חדשות');
        autoLabel.append(autoSave, ' שמירה אוטומטית של חשבוניות חדשות מהסטודיו הזה');
        const clearReceipts = element(document, 'button', 'מחיקת כל החשבוניות השמורות מהסטודיו הזה'); clearReceipts.type = 'button';
        const attachment = element(document, 'form'), memberChoice = element(document, 'select');
        memberChoice.setAttribute('aria-label', 'הכרטיסייה שאליה לצרף את החשבונית');
        const receiptTitle = element(document, 'input'); receiptTitle.type = 'text'; receiptTitle.maxLength = 100;
        receiptTitle.placeholder = 'למשל חשבונית 13586'; receiptTitle.setAttribute('aria-label', 'שם או מספר החשבונית');
        const receiptPDF = element(document, 'input'); receiptPDF.type = 'file'; receiptPDF.accept = 'application/pdf,.pdf';
        receiptPDF.setAttribute('aria-label', 'קובץ החשבונית מהסטודיו');
        const receiptSave = element(document, 'button', 'שמירת חשבונית'); receiptSave.type = 'submit';
        attachment.append(element(document, 'p', 'צרפו את קובץ ה־PDF שהורדתם מהסטודיו (עד 512 KB). בחרו את הכרטיסייה המתאימה ותנו למסמך שם או מספר.', 'hint'),
          memberChoice, receiptTitle, receiptPDF, receiptSave);
        receipts.append(element(document, 'h3', 'חשבוניות וקבלות'), receiptList, receiptRefresh, receiptStatus);
        if (canWrite()) receipts.append(autoLabel, element(document, 'p', 'כשהשמירה האוטומטית כבויה, מסמכים חדשים זמינים להורדה בלבד או לשמירה לפי בחירה. ההפעלה חלה על מסמכים שיגיעו מכאן והלאה; אפשר לשמור מסמכים קודמים בנפרד.', 'hint'),
          sourceRefresh, clearReceipts, element(document, 'p', 'מחיקה מסירה את העותק הפעיל ומונעת שמירה אוטומטית חוזרת שלו. גיבויים קיימים וקבצים שכבר הורדו למכשיר נשארים בנפרד.', 'hint'), attachment);
        receipts.append(element(document, 'h4', 'מסמכים מהסטודיו'), sourceList);
        let receiptMembers = [], receiptRows = [];
        const downloadFile = result => {
          const bytes = Uint8Array.from(atob(result.content_base64), c => c.charCodeAt(0));
          const url = URL.createObjectURL(new Blob([bytes], {type:'application/pdf'}));
          const a = element(document, 'a'); a.href = url; a.download = result.filename;
          target.append(a); a.click(); a.remove();
          // A native Save dialog can remain open arbitrarily long. The page
          // lifetime owns this URL; revoking on a timer can interrupt saving.
        };
        const showSources = data => {
          if (data.invoice_policy) autoSave.checked = data.invoice_policy.auto_save === true;
          sourceList.replaceChildren();
          for (const row of data.source_documents || []) {
            const article = element(document, 'article', undefined, 'native-item');
            article.append(element(document, 'strong', row.title), element(document, 'p', `${row.issued} · ${row.amount} ₪`, 'hint'));
            if (row.receipt_id) article.append(element(document, 'p', 'עותק שמור מופיע ברשימה למעלה', 'hint'));
            else if (canWrite()) for (const [action,title] of [['download_only','הורדה בלבד — בלי לשמור במערכת'],['save','שמירת מסמך מהסטודיו']]) {
              const button = element(document, 'button', title); button.type = 'button';
              button.onclick = async () => {
                if (!current() || !canWrite() || button.disabled) return;
                button.disabled = true; receiptStatus.textContent = 'קורא את המסמך מהספק…';
                try {
                  const result = await request('/api/community/receipts/source', studio, {method:'POST',body:JSON.stringify({source_id:row.id,action})});
                  if (!current()) return;
                  if (result.studio_id !== studio) throw Error('הסטודיו השתנה. פתחו את החשבוניות מחדש');
                  showReceipts(result.receipts); showSources(result);
                  if (result.content_base64) {downloadFile(result); receiptStatus.textContent = 'הקובץ נשלח להורדה בלי לשמור עותק במערכת';}
                  else if (result.provider_url) {
                    const url = new URL(result.provider_url);
                    if (url.protocol !== 'https:' || url.hostname !== 'arboxinvoice.co.il' || url.username || url.password || !url.pathname.startsWith('/api/')) throw Error('כתובת מסמך אינה תקינה');
                    const link = element(document, 'a', 'להורדה אצל ספק החשבונית'); link.href = url.href; link.target = '_blank'; link.rel = 'noopener noreferrer';
                    receiptStatus.replaceChildren('הספק דורש פתיחה בדפדפן. לא נשמר עותק: ', link);
                  } else receiptStatus.textContent = result.source_documents?.find(r=>r.id===row.id)?.disposition === 'saved'
                    ? 'המסמך המקורי נשמר במערכת' : 'הספק לא מסר PDF תקין. המסמך טרם נשמר; אפשר לפתוח להורדה בלבד אצל הספק';
                } catch (error) {if (current()) receiptStatus.textContent = error.message;}
                finally {if (current()) button.disabled = false;}
              }; article.append(button);
            }
            if (row.error) article.append(element(document, 'p', row.error === 'provider_blocked'
              ? 'ספק המסמכים חוסם כרגע משיכה אוטומטית. אפשר לפתוח את המקור בהורדה בלבד.' : 'קובץ PDF עדיין אינו זמין מהספק.', 'hint'));
            sourceList.append(article);
          }
          if (!data.source_documents?.length) sourceList.append(element(document, 'p', 'אפשר לבדוק מסמכים מהסטודיו בלי לרכוש שוב.', 'hint'));
          if (data.invoice_sync?.state === 'unavailable') sourceList.append(element(document, 'p', 'רשימת החשבוניות אינה זמינה כרגע. העותקים השמורים נשארים זמינים.', 'hint'));
        };
        autoSave.onchange = async () => {
          if (!current() || !canWrite() || autoSave.disabled) return;
          const selected = autoSave.checked; autoSave.disabled = true;
          try {
            const result = await request('/api/community/receipts/policy', studio, {method:'PUT',body:JSON.stringify({auto_save:selected})});
            if (!current()) return;
            if (result.studio_id !== studio) throw Error('הסטודיו השתנה');
            showSources(result); receiptStatus.textContent = selected ? 'השמירה האוטומטית הופעלה למסמכים חדשים' : 'השמירה האוטומטית כבויה. אפשר להוריד בלי לשמור';
          } catch (error) {if (current()) {autoSave.checked = !selected; receiptStatus.textContent = error.message;}}
          finally {if (current()) autoSave.disabled = false;}
        };
        sourceRefresh.onclick = async () => {
          if (!current() || !canWrite() || sourceRefresh.disabled) return;
          sourceRefresh.disabled = true;
          try {
            const result = await request('/api/community/receipts/refresh', studio, {method:'POST',body:'{}'});
            if (!current()) return;
            if (result.studio_id !== studio) throw Error('הסטודיו השתנה');
            showReceipts(result.receipts); showSources(result); receiptStatus.textContent = result.invoice_sync?.state === 'unavailable' ? 'הרשימה אינה זמינה כרגע' : 'רשימת המסמכים נבדקה מול הסטודיו';
          } catch (error) {if (current()) receiptStatus.textContent = error.message;}
          finally {if (current()) sourceRefresh.disabled = false;}
        };
        const removeReceipts = async (id, title) => {
          if (!current() || !canWrite() || !confirm?.(`למחוק ${title} מהעותקים השמורים במערכת? קבצים שהורדת וגיבויים קיימים נשארים בנפרד.`)) return;
          const result = await request('/api/community/receipts'+(id ? '/'+id : ''), studio, {method:'DELETE',body:'{}'});
          if (!current()) return;
          if (result.studio_id !== studio) throw Error('הסטודיו השתנה');
          showReceipts(result.receipts); showSources(result); receiptStatus.textContent = 'העותק הפעיל נמחק. הוא לא יישמר שוב אוטומטית';
        };
        clearReceipts.onclick = async () => {
          if (clearReceipts.disabled) return;
          clearReceipts.disabled = true;
          try {await removeReceipts(null,'את כל החשבוניות של הסטודיו הזה');}
          catch (error) {if (current()) receiptStatus.textContent = error.message;}
          finally {if (current()) clearReceipts.disabled = !receiptRows.length;}
        };
        const showReceipts = (rows, members = receiptMembers) => {
          receiptRows = rows || []; const selectedMember = memberChoice.value;
          receiptMembers = members || []; receiptList.replaceChildren(); memberChoice.replaceChildren();
          for (const member of receiptMembers) {
            const option = element(document, 'option', `${member.plan || 'כרטיסייה'} · ${member.id}`);
            option.value = String(member.id); memberChoice.append(option);
          }
          memberChoice.value = receiptMembers.some(m => String(m.id) === selectedMember)
            ? selectedMember : String(receiptMembers[0]?.id || '');
          receiptSave.disabled = !receiptMembers.length;
          clearReceipts.disabled = !receiptRows.length;
          for (const row of rows || []) {
            const article = element(document, 'article', undefined, 'native-item');
            article.append(element(document, 'strong', row.title), element(document, 'p',
              `${row.membership_name} · נשמרה ב־${new Date(row.created * 1000).toLocaleDateString('he-IL')}`, 'hint'));
            const download = element(document, 'button', 'הורדת חשבונית'); download.type = 'button';
            download.onclick = async () => {
              if (!current() || download.disabled) return;
              download.disabled = true;
              try {
                const result = await request(`/api/community/receipts/${row.id}`, studio);
                if (!current()) return;
                if (result.studio_id !== studio || result.receipt_id !== row.id) throw Error('החיבור השתנה. פתחו את החשבוניות מחדש');
                downloadFile(result);
                receiptStatus.textContent = 'החשבונית נשלחה להורדה';
              } catch (error) {if (current()) receiptStatus.textContent = error.message;}
              finally {if (current()) download.disabled = false;}
            };
            article.append(download); receiptList.append(article);
            if (canWrite()) {
              const remove = element(document, 'button', 'מחיקת חשבונית שמורה'); remove.type = 'button';
              remove.onclick = async () => {
                if (!current() || !canWrite() || remove.disabled) return;
                remove.disabled = true;
                try {await removeReceipts(row.id, row.title);}
                catch (error) {if (current()) receiptStatus.textContent = error.message;}
                finally {if (current()) remove.disabled = false;}
              }; article.append(remove);
            }
          }
          if (!rows?.length) receiptList.append(element(document, 'p', 'עדיין לא נשמרו כאן חשבוניות מהסטודיו הזה.', 'hint'));
        };
        receiptRefresh.onclick = async () => {
          if (!current() || receiptRefresh.disabled) return;
          receiptRefresh.disabled = true;
          try {
            const result = await request('/api/community/receipts', studio);
            if (!current()) return;
            if (result.studio_id !== studio) throw Error('הסטודיו השתנה. פתחו את החשבוניות מחדש');
            showReceipts(result.receipts, result.memberships); showSources(result); receiptStatus.textContent = 'החשבוניות השמורות נטענו';
          } catch (error) {if (current()) receiptStatus.textContent = error.message;}
          finally {if (current()) receiptRefresh.disabled = false;}
        };
        attachment.onsubmit = async event => {
          event.preventDefault();
          if (!current() || !canWrite() || receiptSave.disabled) return;
          const file = receiptPDF.files?.[0], title = receiptTitle.value?.trim(), membershipId = Number(memberChoice.value);
          if (!receiptMembers.some(m => m.id === membershipId) || !file || !title || !file.size || file.size > 512 * 1024) {
            receiptStatus.textContent = 'בחרו כרטיסייה, שם לחשבונית וקובץ PDF בגודל עד 512 KB'; return;
          }
          receiptSave.disabled = true; receiptStatus.textContent = 'שומר את המסמך המקורי…';
          try {
            const bytes = new Uint8Array(await file.arrayBuffer()); let binary = '';
            for (let offset = 0; offset < bytes.length; offset += 4096)
              binary += String.fromCharCode(...bytes.subarray(offset, offset + 4096));
            if (!current() || !canWrite()) return;
            const result = await request('/api/community/receipts', studio, {method:'POST',body:JSON.stringify({
              membership_id:membershipId, title, content_base64:btoa(binary)})});
            if (!current()) return;
            if (result.studio_id !== studio) throw Error('הסטודיו השתנה. פתחו את החשבוניות מחדש');
            showReceipts(result.receipts); receiptPDF.value = ''; receiptTitle.value = '';
            receiptStatus.textContent = 'החשבונית נשמרה לצד הכרטיסייה. אפשר להוריד אותה גם בהמשך';
          } catch (error) {if (current()) receiptStatus.textContent = error.message;}
          finally {if (current()) receiptSave.disabled = !receiptMembers.length;}
        };
        const link = (href, title, host) => {
          const safe = portalURL(href); if (!safe) return;
          const a = element(document, 'a', title, 'native-shop-link');
          a.href = safe; a.target = '_blank'; a.rel = 'noopener noreferrer'; host.append(a);
        };
        const showCheckout = (data, checked = false) => {
          checkout.replaceChildren(); checkout.hidden = !data;
          if (!data) return;
          const dismiss = element(document, 'button', data.state === 'found' ? 'סיום' : 'סגירת בדיקת הרכישה'); dismiss.type = 'button';
          dismiss.onclick = async () => {
            const version = sequence;
            if (!current() || !canWrite() || dismiss.disabled) return;
            dismiss.disabled = true;
            try {
              const result = await request('/api/community/shop/checkout/dismiss', studio,
                {method:'POST',body:JSON.stringify({token:data.token})});
              if (!current() || version !== sequence) return;
              if (result.studio_id !== studio || result.ok !== true) throw Error('הבדיקה השתנתה. רעננו את החנות');
              showCheckout(null); status.textContent = 'בדיקת הרכישה נסגרה. הכרטיסיות בחשבון נשארו ללא שינוי';
            } catch (error) {if (current()) {status.textContent = error.message; dismiss.disabled = false;}}
          };
          checkout.append(element(document, 'h3', data.state === 'found' ? 'הכרטיסייה נוספה לחשבון' : 'המשך רכישת הכרטיסייה'));
          checkout.append(element(document, 'strong', data.item.name),
            element(document, 'p', `${data.item.price ?? 'מחיר לא זמין'} ₪${data.item.recurring ? ' · חיוב מתחדש' : ''}. המחיר והתנאים הסופיים מוצגים באתר הסטודיו.`, 'hint'));
          if (data.state === 'found') {
            const found = element(document, 'div'); inventoryRows(document, found, data.matched); checkout.append(found);
            checkout.append(element(document, 'p', 'הרישום ב־Arbox אומת. אפשר לצרף למטה את החשבונית שמתקבלת מהסטודיו. הרשמה לשיעור מתבצעת בנפרד.', 'hint'));
            if (canWrite()) checkout.append(dismiss);
            return;
          }
          checkout.append(element(document, 'p', `בחרו באתר הרשמי את ״${data.item.name}״ והתחברו עם אותו חשבון Arbox. פרטי האשראי מוזנים באתר התשלום. לאחר מכן חזרו לכאן לבדיקת הכרטיסייה.`, 'hint'));
          link(data.portal_url, 'לבחירה ולתשלום באתר הסטודיו', checkout);
          const check = element(document, 'button', 'סיימתי לשלם — בדיקת הכרטיסייה', 'primary'); check.type = 'button';
          const outcome = element(document, 'p', checked ? 'עדיין לא נמצאה כרטיסייה חדשה מהסוג שבחרתם. אם שילמתם, אין צורך לשלם שוב: בדקו שהשתמשתם באותו חשבון ונסו לבדוק שוב מאוחר יותר. אם הסטודיו חידש כרטיסייה קיימת, השוו את היתרה והתוקף ברשימה.' : 'פתיחת אתר התשלום אינה אישור רכישה. נבדוק שהכרטיסייה נוספה לחשבון.', 'hint');
          outcome.setAttribute('role', 'status');
          check.onclick = async () => {
            const version = sequence;
            if (!current() || !canWrite() || check.disabled) return;
            check.disabled = true; outcome.textContent = 'בודק מול הסטודיו…';
            try {
              const result = await request('/api/community/shop/checkout/check', studio,
                {method:'POST', body:JSON.stringify({token:data.token})});
              if (!current() || version !== sequence) return;
              if (result.studio_id !== studio || result.token !== data.token) throw Error('הבדיקה השתנתה. רעננו את החנות');
              inventoryRows(document, inventory, result.memberships); showReceipts(receiptRows, result.memberships); showCheckout(result, true);
            } catch (error) {if (current()) {outcome.textContent = error.message; check.disabled = false;}}
          };
          if (canWrite()) checkout.append(check);
          checkout.append(outcome);
          if (canWrite()) checkout.append(dismiss, element(document, 'p', 'סגירת הבדיקה כאן אינה מבטלת רכישה שבוצעה באתר הסטודיו.', 'hint'));
        };
        const render = () => {
          content.replaceChildren();
          const query = search.value.trim().toLocaleLowerCase();
          const rows = catalog.filter(row => (filter.value === 'all' || filter.value === row.kind
              || filter.value === 'class' && row.requires_class_selection)
            && [row.name, ...(row.limitations || []).flatMap(section => section.values || [])].join(' ').toLocaleLowerCase().includes(query));
          const groups = new Map();
          for (const row of [...rows].sort((a,b) => (a.kind === 'session' ? 0 : 1) - (b.kind === 'session' ? 0 : 1))) {
            if (!groups.has(row.kind)) {
              const linked = row.requires_class_selection === true;
              const group = element(document, linked ? 'details' : 'section', undefined, 'native-shop-group');
              group.append(element(document, linked ? 'summary' : 'h3', {session:'כרטיסיות לרכישה',plan:'מנויים לרכישה',item:'מוצרים',trial:'אפשרויות ניסיון לפי שיעור',regular:'אפשרויות נוספות לפי שיעור'}[row.kind] || 'אפשרויות נוספות'));
              if (linked) group.append(element(document, 'p', 'אפשרויות אלה משויכות לשיעורים מסוימים. בחרו את השיעור בלוח כדי לבדוק הרשמה ותשלום.', 'hint'));
              groups.set(row.kind, group); content.append(group);
            }
            const item = element(document, 'article', undefined, 'native-item');
            item.append(element(document, 'strong', row.name), element(document, 'p', `${row.price ?? 'מחיר לא זמין'} ₪${Number(row.sessions) > 0 ? ' · ' + row.sessions + ' כניסות' : ''}${row.recurring ? ' · חיוב מתחדש' : ''}`, 'native-pass-price'));
            const info = element(document, 'div'); productTerms(document, info, row); item.append(info);
            const details = element(document, 'button', 'פרטים מלאים מהסטודיו'); details.type = 'button';
            details.onclick = async () => {
              const version = sequence;
              if (!current() || details.disabled) return;
              details.disabled = true;
              try {
                const result = await request(`/api/community/shop/${row.id}`, studio);
                if (!current() || version !== sequence) return;
                if (result.studio_id !== studio || result.item?.id !== row.id) throw Error('פרטי המוצר השתנו. רעננו את החנות');
                productTerms(document, info, result.item, true); details.remove();
              } catch (error) {if (current()) {status.textContent = error.message; details.disabled = false;}}
            };
            item.append(details);
            if (canWrite() && ['session','plan'].includes(row.kind)) {
              const buy = element(document, 'button', row.kind === 'session' ? 'רכישת כרטיסייה' : 'רכישת מנוי'); buy.type = 'button';
              buy.onclick = async () => {
                const version = sequence;
                if (!current() || buy.disabled || preparing) return;
                preparing = true; buy.disabled = true; status.textContent = 'בודק את פרטי הכרטיסייה והחשבון…';
                try {
                  const result = await request(`/api/community/shop/${row.id}/checkout`, studio, {method:'POST',body:'{}'});
                  if (!current() || version !== sequence) return;
                  if (result.studio_id !== studio || result.item?.id !== row.id || !portalURL(result.portal_url)) throw Error('לא ניתן לאמת את אתר הרכישה. רעננו את החנות');
                  showCheckout(result); checkout.scrollIntoView?.({block:'nearest',behavior:'instant'}); status.textContent = '';
                } catch (error) {if (current()) status.textContent = error.message;}
                finally {preparing = false; if (current()) buy.disabled = false;}
              };
              item.append(buy);
            }
            groups.get(row.kind).append(item);
          }
          if (!rows.length) content.append(element(document, 'p', query ? 'לא נמצאו מוצרים בחיפוש הזה. נסו שם אחר או בחרו את כל האפשרויות.' : 'לא הוחזרו מוצרים מהסוג הזה.', 'hint'));
        };
        const load = async (fresh = false) => {
          const version = ++sequence; refresh.disabled = true; status.textContent = 'טוען…';
          try {
            const response = await request(fresh && canWrite() ? '/api/community/shop/refresh' : '/api/community/shop', studio,
              fresh && canWrite() ? {method:'POST',body:'{}'} : undefined);
            if (!current() || version !== sequence) return;
            if (response.studio_id !== studio) throw Error('הסטודיו השתנה. פתחו את החנות מחדש');
            catalog = response.items || []; inventoryRows(document, inventory, response.memberships);
            showReceipts(response.receipts, response.memberships);
            showSources(response);
            showCheckout(response.pending_checkout); links.replaceChildren();
            link(response.portal_url, 'בחירת מנוי באתר הרשמי', links);
            link(response.product_portal_url, 'מוצרים בחנות הרשמית', links);
            render(); status.textContent = response.inventory_checked_at ? 'הכרטיסיות נבדקו מול הסטודיו ב־' + new Date(response.inventory_checked_at * 1000).toLocaleString('he-IL') : 'יתרות ותוקף מהרישום האחרון ב־Arbox. אפשר לרענן כדי לבדוק עדכון.';
          } catch (error) {if (current() && version === sequence) status.textContent = error.message;}
          finally {if (current()) refresh.disabled = false;}
        };
        search.oninput = render; filter.onchange = render; refresh.onclick = () => load(true);
        dialog.append(element(document, 'p', 'בחרו כרטיסייה, השלימו תשלום באתר הרשמי של הסטודיו וחזרו לכאן כדי לבדוק שהיא נוספה לחשבון.', 'hint'),
          owned, refresh, status, checkout, receipts, controls, content, links);
        dialog.addEventListener('close', () => {sequence++; dialog.remove(); if (currentDialog === dialog) currentDialog = null;}, {once:true});
        target.append(dialog); dialog.showModal(); await load(); return;
      }
      if (kind === 'diagnostics') {
        dialog.append(status, content);
        const states = {running:'בבדיקה', ok:'הבדיקה הושלמה', failed:'הבדיקה נכשלה', waiting:'ממתין — אין הצעה לאישור', unavailable:'לא נמצא בבדיקה', awaiting_sync:'ממתין לאימות ההרשמה', aliased:'נכללה בהתראת המקום שהתפנה', manual:'ממתין לאישור ידני', offer:'הצעה התקבלה', auto_booked:'ההרשמה אושרה אוטומטית', booked:'ההרשמה אומתה', expired:'ההצעה פגה', unverified_offer:'פרטי הצעה לא אומתו', free_blocked:'מסלול 0 ₪ מושהה', claimed:'ניסיון שליחה נשמר', submitted:'התקבלה לשליחה', unconfirmed:'תוצאת שליחה אינה ודאית', pending:'ממתינה בתור Discord', sending:'בשליחה ל־Discord', sent:'Discord אישר מסירה', unknown:'תוצאת מסירה אינה ודאית'};
        const time = (value, timezone) => value ? new Date(value).toLocaleString('he-IL', {timeZone:timezone}) : 'טרם נבדק';
        const refresh = element(document, 'button', 'רענון האבחון'); refresh.type = 'button';
        refresh.onclick = async () => {
          refresh.disabled = true; status.textContent = 'טוען…';
          try {
            const response = await request('/api/diagnostics', studio);
            if (!current()) return;
            if (response.studio_id !== studio) throw Error('הסטודיו השתנה. פתחו את החלון מחדש');
            content.replaceChildren();
            const add = (title, copy) => {const row = element(document, 'section', undefined, 'native-item'); row.append(element(document, 'strong', title), element(document, 'p', copy, 'hint')); content.append(row);};
            const p = response.poll;
            add('בדיקת ההמתנה האחרונה', p ? `${states[p.status] || p.status} · ${time(p.finished_at || p.started_at, response.timezone)} · ${p.watching ?? 0} שיעורים בהמתנה${p.status === 'failed' ? ' · תקלה: ' + (p.error || 'לא ידועה') : ''}` : 'לא נשמרה עדיין בדיקה. הבדיקה האוטומטית רצה בכל דקה');
            if (p?.last_success_at) add('בדיקה מוצלחת אחרונה', time(p.last_success_at, response.timezone));
            add('ערוצים פעילים להתראות המתנה', response.channels?.join(', ') || 'אין ערוץ פעיל לסוג ההתראה הזה');
            add('העברת הודעות מקור מהסטודיו', response.upstream_notifications_enabled ? 'פעילה' : 'כבויה');
            for (const [key,title] of [['feed','פיד ההודעות של Arbox'],['inbox','מרכז ההתראות של Arbox']]) {
              const source=response.upstream_sources?.[key];
              add(title, !source ? 'טרם נשמרה תוצאת בדיקה' :
                `${source.state === 'ok' ? 'זמין' : 'הקריאה האחרונה נכשלה'} · ${time(source.checked_at,response.timezone)}`+
                (source.last_success_at ? ` · הצלחה אחרונה: ${time(source.last_success_at,response.timezone)}` : '')+
                (source.state === 'failed' ? ` · ${source.error || 'לא התקבלה תשובה'}${source.status_code ? ' (HTTP '+source.status_code+')' : ''} · ${source.failures} בדיקות רצופות` : ''));
            }
            if (response.upstream_sources?.feed?.state === 'failed') add('משמעות התקלה בפיד',
              'הודעות שמופיעות בפיד בלבד עשויות להתעכב. מרכז ההתראות נבדק בנפרד; הודעות קודמות נשמרות. בדיקות החברים וההרשמה לשיעורים אינן מסתמכות על פיד ההודעות.');
            for (const row of response.waiting || []) {
              const d = row.last_decision;
              add(`${row.category_name || 'שיעור'} · ${row.date} ${(row.start_time || '').slice(0,5)}`, `${waitlistLabel(row.position)}\n${d ? (states[d.state] || d.state) + ' · ' + time(d.at, response.timezone) + ' · ' + (d.reason || '') : 'טרם נשמרה החלטה למועד הזה'}\nאם תתקבל הצעה כעת: ${previewDecision(row.preview, row.policy)}${d?.deadline ? '\nמועד אחרון לאישור: ' + time(d.deadline, response.timezone) : ''}`);
            }
            if (!response.waiting?.length) add('שיעורים בהמתנה', 'אין כרגע שיעורים בהמתנה בסטודיו הזה');
            for (const d of response.recent_decisions || []) {
              if ((response.waiting || []).some(row => row.schedule_id === d.schedule_id)) continue;
              add(`${d.category_name || 'שיעור'} · ${d.date} · החלטה אחרונה`, `${states[d.state] || d.state} · ${time(d.at, response.timezone)} · ${d.reason || ''}`);
            }
            for (const item of response.notices || []) {
              const provider = item.discord?.length ? item.discord.map(r => r.state === 'sent' && r.has_provider_receipt ? 'Discord אישר מסירה' : r.state === 'sent' ? 'אין קבלת מסירה מאומתת' : states[r.state] || r.state).join(' · ') : 'אין עדיין קבלת מסירה מקושרת מ־Discord';
              add(`${item.event_kind} · ${item.event_id}`, `${time(item.at, response.timezone)} · ${states[item.state] || item.state} · ${provider} · ${item.duplicates || 0} ניסיונות כפולים נחסמו`);
            }
            add('משמעות האבחון', 'קבלות מסירה מקושרות נשמרות מהעדכון הזה; הודעות קודמות עשויות לא להופיע. התצוגה מבוססת על הבדיקות וקבלות המסירה שנשמרו. רענון המסך אינו שולח הודעה או מבצע הרשמה. הודעה שהתקבלה לשליחה אינה הוכחה שהגיעה למכשיר.');
            status.textContent = `נכון ל־${time(response.server_now, response.timezone)}`;
          } catch (error) {if (current()) status.textContent = error.message;}
          finally {if (current()) refresh.disabled = false;}
        };
        dialog.append(refresh); dialog.addEventListener('close', () => {dialog.remove(); if (currentDialog === dialog) currentDialog = null;}, {once:true});
        target.append(dialog); dialog.showModal(); await refresh.onclick(); return;
      }
      if (kind === 'policy') {
        const path = session ? `/api/schedule/${session.schedule_id}/standby-policy` : '/api/standby-policy';
        const describe = value => value.mode === 'notify' ? 'הודעה בלבד' : value.mode === 'always' ? 'אישור אוטומטי בכל זמן' : `אישור אוטומטי לפחות ${value.min_hours_before} שעות לפני`;
        dialog.append(element(document, 'p', session ? 'הבחירה חלה רק על מועד השיעור הזה.' : 'ברירת המחדל חלה על שיעורים שאין להם בחירה אישית.', 'hint'));
        dialog.append(element(document, 'p', 'מה לעשות כשהסטודיו מציע לך מקום בשיעור שכבר נרשמת להמתנה אליו?', 'hint'), status, content);
        dialog.addEventListener('close', () => {dialog.remove(); if (currentDialog === dialog) currentDialog = null;}, {once: true});
        target.append(dialog); dialog.showModal();
        try {
          const response = await request(path, studio);
          if (!current()) return;
          if (response.studio_id !== studio) throw Error('הסטודיו השתנה. פתחו את החלון מחדש');
          if (session && response.schedule_id !== session.schedule_id) throw Error('השיעור השתנה. פתחו את החלון מחדש');
          if (session) {
            const details = response.session;
            content.append(element(document, 'p', `${details.category_name || 'שיעור'} · ${details.date} · ${(details.start_time || '').slice(0,5)}`, 'hint'));
            if (response.source === 'changed') content.append(element(document, 'p', 'פרטי השיעור השתנו. האישור האוטומטי מושהה עד שתשמרו בחירה למועד המעודכן.', 'hint'));
          }
          const form = element(document, 'form'), choices = [], previewHost = element(document, 'section');
          if (session) form.append(previewHost);
          for (const [mode, title, description] of [
            ...(session ? [['inherit', 'לפי ברירת המחדל של הסטודיו', describe(response.studio_policy) + ' · יתעדכן עם הגדרות הסטודיו']] : []),
            ['notify', 'הודעה בלבד — אני אאשר', 'לא נאשר את ההצעה עבורך. האישור מתבצע באפליקציית הסטודיו.'],
            ['always', 'אישור אוטומטי בכל זמן', 'כולל הצעות סמוך לשיעור, גם כשביטול עלול לעלות בניקוב.'],
            ['before_cutoff', 'אישור אוטומטי עד סף שעות', 'כשנשאר פחות זמן מהסף שבחרת — הודעה בלבד.'],
          ]) {
            const label = element(document, 'label', undefined, 'native-option'), radio = element(document, 'input');
            radio.type = 'radio'; radio.name = 'standby-policy'; radio.value = mode;
            radio.checked = (response.policy?.mode || 'inherit') === mode; radio.disabled = !canWrite();
            const copy = element(document, 'span'); copy.append(element(document, 'strong', title), element(document, 'small', description, 'hint'));
            label.append(radio, copy); form.append(label); choices.push(radio);
          }
          const hoursLabel = element(document, 'label', 'לפחות כמה שעות לפני תחילת השיעור?'), hours = element(document, 'input');
          hours.type = 'number'; hours.min = '0'; hours.max = '720'; hours.step = 'any'; hours.inputMode = 'decimal';
          hours.value = String((response.policy || response.effective_policy).min_hours_before); hours.setAttribute('aria-label', 'סף שעות לפני השיעור');
          let updatePreview = () => {}, savedPreviewUpdate = () => {};
          const setHours = () => {updatePreview(); hours.disabled = !canWrite() || !choices.find(choice => choice.value === 'before_cutoff').checked;};
          for (const radio of choices) radio.onchange = setHours;
          setHours(); hoursLabel.append(hours); form.append(hoursLabel,
            element(document, 'p', 'לדוגמה: סף של 4 שעות מאפשר אישור 5 שעות לפני השיעור, אבל שעה לפני תישלח רק הודעה. ההגדרה נשמרת בנפרד לחשבון ולסטודיו הזה. התראות נשלחות לערוצים הפעילים שהגדרת.', 'hint'),
            element(document, 'p', 'אם הסטודיו עצמו משבץ אוטומטית בלי לבקש אישור, ההגדרה הזאת לא יכולה למנוע את השיבוץ. נודיע לך כשהשיבוץ יתגלה.', 'hint'));
          if (session) {
            const baseline = Date.now(), live = element(document, 'p', undefined, 'native-item'); live.setAttribute('role', 'status');
            const saved = element(document, 'p', 'הבחירה השמורה: ' + previewDecision(response.preview, response.effective_policy), 'hint');
            previewHost.append(element(document, 'h3', 'אם תתקבל הצעה עכשיו'), saved, live,
              element(document, 'p', 'זו הדמיה של הצעה תקפה שהסטודיו הקצה לך. היא אינה מעידה שהתפנה מקום. שינוי הבחירה בתצוגה ייכנס לתוקף רק לאחר שמירה.', 'hint'));
            updatePreview = () => {
              const mode = choices.find(choice => choice.checked)?.value;
              const policy = mode === 'inherit' ? response.studio_policy : {mode, min_hours_before:hours.value};
              live.textContent = 'בתצוגה הנוכחית: ' + previewDecision(response.preview, policy, Math.max(0, Date.now() - baseline));
              savedPreviewUpdate();
            };
            savedPreviewUpdate = () => {saved.textContent = 'הבחירה השמורה: ' + previewDecision(response.preview, response.effective_policy, Math.max(0, Date.now() - baseline));};
            hours.oninput = updatePreview; updatePreview();
            const timer = setInterval(updatePreview, 1000); timer.unref?.();
            dialog.addEventListener('close', () => clearInterval(timer), {once:true});
          }
          if (canWrite()) {
            const save = element(document, 'button', 'שמירת התנהגות בהמתנה', 'primary'); save.type = 'submit'; form.append(save);
            form.onsubmit = async event => {
              event.preventDefault();
              if (!current() || !canWrite() || save.disabled) return;
              const mode = choices.find(choice => choice.checked)?.value;
              const number = Number(hours.value);
              const min_hours_before = mode === 'before_cutoff' ? number : Number.isFinite(number) && number >= 0 && number <= 720 && hours.value.trim() !== '' ? number : 4;
              if (!mode || mode === 'before_cutoff' && (hours.value.trim() === '' || !Number.isFinite(min_hours_before) || min_hours_before < 0 || min_hours_before > 720)) {
                status.textContent = 'יש להזין מספר שעות בין 0 ל־720'; return;
              }
              save.disabled = true; status.textContent = 'שומר…';
              try {
                const body = mode === 'inherit' ? {mode} : {mode, min_hours_before};
                if (session) body.occurrence_token = response.occurrence_token;
                const result = await request(path, studio, {method: 'PUT', body: JSON.stringify(body)});
                if (!current()) return;
                if (result.studio_id !== studio || session && result.schedule_id !== session.schedule_id) throw Error('הסטודיו השתנה. פתחו את החלון מחדש');
                if (session) {response.effective_policy = result.effective_policy; response.studio_policy = result.studio_policy; updatePreview();}
                status.textContent = session ? 'הבחירה נשמרה למועד השיעור הזה' : 'ברירת המחדל נשמרה לסטודיו הזה'; toast?.(status.textContent);
              } catch (error) {if (current()) status.textContent = error.message;}
              finally {if (current()) save.disabled = false;}
            };
          }
          content.append(form); status.textContent = '';
        } catch (error) {if (current()) status.textContent = error.message;}
        return;
      }
      let sequence = 0;
      const preference = element(document, 'input'); preference.type = 'checkbox';
      preference.setAttribute('aria-label','התראה כשחבר מצטרף לאימון שלי');
      preference.disabled = !canWrite();
      preference.onchange = async () => {
        if (!current() || !canWrite() || preference.disabled) return;
        const selected = preference.checked; preference.disabled = true;
        try {
          const result = await request('/api/community/friends/preferences',studio,{method:'PUT',body:JSON.stringify({notify_shared_classes:selected})});
          if (!current()) return;
          if (result.studio_id !== studio) throw Error('הסטודיו השתנה');
          preference.checked = result.preferences.notify_shared_classes;
          status.textContent = selected ? 'התראות על אימון משותף פעילות' : 'התראות על אימון משותף כבויות';
        } catch (error) {if(current()){preference.checked=!selected;status.textContent=error.message;}}
        finally {if(current())preference.disabled=!canWrite();}
      };
      if (kind === 'friends') {
        const label=element(document,'label');label.append(preference,' התראה כשחבר מצטרף לאימון שאני רשום אליו');
        dialog.append(label,element(document,'p','החברים שייכים לחשבון באפליקציית הסטודיו שנבחרה. נוכחות חברים נבדקת כל 3 דקות; התראות נשלחות לערוצים הפעילים של הודעות מהסטודיו.','hint'));
      }
      const load = async (query = '') => {
        const version = ++sequence; status.textContent = 'טוען…'; content.replaceChildren();
        try {
          const response = await request(`/api/community/${kind}${query ? '?query=' + encodeURIComponent(query) : ''}`, studio);
          if (!current() || version !== sequence) return;
          if (response.studio_id !== studio) throw Error('הסטודיו השתנה. פתחו את החלון מחדש');
          const rows = response[kind] || [];
          if (kind === 'friends') preference.checked = response.preferences?.notify_shared_classes !== false;
          status.textContent = rows.length ? '' : kind === 'friends' ? (query ? 'לא נמצאו מתאמנים בשם הזה' : 'אין עדיין חברים או בקשות. אפשר לחפש חבר חדש לפי שם.') : 'אין פריטים להצגה';
          const groups = {};
          if (kind === 'friends' && !query) for(const [key,title] of [['received','בקשות שהתקבלו'],['sent','בקשות שנשלחו'],['friends','החברים שלי']]) {
            const group=element(document,'section');group.setAttribute('aria-label',title);
            group.append(element(document,'h3',`${title} · ${rows.filter(r=>r.status===key).length}`));
            content.append(group);groups[key]=group;
          }
          for (const row of rows) {
            const item = element(document, 'article', undefined, 'native-item');
            const name = element(document, 'strong', row.name || row.title || 'עדכון'); item.append(name);
            if (kind === 'friends') {
              item.append(element(document, 'p', relationLabels[row.status] || '', 'hint'));
              if (canWrite() && (['friends','sent','received'].includes(row.status) || row.nickname)) {
                const edit = element(document,'button','עריכת כינוי'); edit.type = 'button';
                edit.setAttribute('aria-label',`עריכת כינוי · ${row.name}`);
                const form = element(document,'form',undefined,'native-nickname-editor'); form.hidden = true;
                const label = element(document,'label','כינוי אישי'), input = element(document,'input');
                const original = row.original_name || row.name;
                input.type = 'text'; input.dir = 'auto'; input.maxLength = 60;
                input.value = row.nickname || ''; input.placeholder = original;
                input.setAttribute('aria-label',`כינוי אישי · ${original}`); label.append(input);
                const save = element(document,'button','שמירת כינוי','primary'); save.type = 'submit';
                const reset = element(document,'button','חזרה לשם מהאפליקציה'); reset.type = 'button'; reset.disabled = !row.nickname;
                const feedback = element(document,'p','','hint'); feedback.setAttribute('role','status');
                const saveNickname = async value => {
                  if (!current() || version !== sequence || !canWrite() || save.disabled) return;
                  input.disabled = save.disabled = reset.disabled = true;
                  try {
                    const result = await request(`/api/community/friends/${row.id}/nickname`,studio,
                      {method:'PUT',body:JSON.stringify({nickname:value})});
                    if (!current() || version !== sequence) return;
                    if (result.studio_id !== studio || result.user_id !== row.id) throw Error('החיבור השתנה. רעננו את הרשימה');
                    row.nickname = result.nickname; row.name = result.nickname || original;
                    name.textContent = row.name; input.value = result.nickname || '';
                    edit.setAttribute('aria-label',`עריכת כינוי · ${row.name}`);
                    feedback.textContent = result.nickname ? 'הכינוי נשמר' : 'השם מהאפליקציה מוצג שוב';
                    friendsChanged = true;
                  } catch(error) {if (current() && version === sequence) feedback.textContent = error.message;}
                  finally {if(current() && version === sequence) {input.disabled = save.disabled = false; reset.disabled = !row.nickname;}}
                };
                form.onsubmit = event => {event.preventDefault(); return saveNickname(input.value);};
                reset.onclick = () => saveNickname('');
                edit.onclick = () => {form.hidden = !form.hidden; if (!form.hidden) input.focus?.();};
                form.append(label,element(document,'p',`השם באפליקציה: ${original}`,'hint'),
                  element(document,'p','הכינוי אישי ומופיע אצלך גם בלוח ובהתראות על אימון משותף. שמירת שדה ריק מחזירה לשם מהאפליקציה.','hint'),save,reset,feedback);
                item.append(edit,form);
              }
              for (const action of canWrite() ? row.actions || [] : []) {
                if (!actionLabels[action]) continue;
                const button = element(document, 'button', actionLabels[action]);
                button.onclick = async () => {
                  if (!current() || !canWrite() || button.disabled || !confirm(`${actionLabels[action]} · ${row.name}?`)) return;
                  button.disabled = true;
                  try {
                    await request(`/api/community/friends/${row.id}`, studio, {method: 'POST', body: JSON.stringify({action})});
                    if (!current()) return;
                    toast?.('הפעולה אושרה ב־Arbox'); await load(query);
                  } catch (error) { if (current()) status.textContent = error.message + ' · רעננו את הרשימה לפני ניסיון נוסף'; }
                };
                item.append(button);
              }
            } else {
              item.append(element(document, 'p', row.message || ''), element(document, 'small', row.created_at || '', 'hint'));
              if (typeof row.has_read === 'boolean') item.append(element(document, 'small', row.has_read ? 'נקראה' : 'טרם נקראה', 'native-read-state'));
            }
            (groups[row.status] || content).append(item);
          }
        } catch (error) { if (current() && version === sequence) status.textContent = error.message; }
      };
      if (kind === 'friends') {
        const form = element(document, 'form'), input = element(document, 'input'); input.type = 'search'; input.placeholder = 'חיפוש חברים לפי שם'; input.maxLength = 100;
        input.setAttribute('aria-label', 'חיפוש חברים');
        const search = element(document, 'button', 'חיפוש'); search.type = 'submit';
        const all = element(document, 'button', 'החברים שלי'); all.type = 'button'; all.onclick = () => {input.value = ''; load();};
        form.onsubmit = event => {event.preventDefault(); const text = input.value.trim(); if (text.length >= 2) load(text); else status.textContent = 'הקלידו לפחות שני תווים';};
        form.append(input, search, all); dialog.append(element(document,'h3','הוספת חבר חדש'), form);
      }
      if (kind === 'notifications') dialog.append(element(document, 'p', 'מרכז העדכונים של Arbox. זהו רענון מהשרת; התראות לטלפון נשלחות דרך הערוצים שהגדרת.', 'hint'));
      const refresh = element(document, 'button', 'רענון'); refresh.onclick = () => load();
      dialog.append(status, content, refresh); target.append(dialog);
      dialog.addEventListener('close', () => {
        sequence++; content.replaceChildren(); dialog.remove(); if (currentDialog === dialog) currentDialog = null;
        if (friendsChanged && getStudio() === studio) Promise.resolve(onFriendsChanged?.()).catch(() => {});
      }, {once: true});
      dialog.showModal(); await load();
    }
    for (const [kind, title] of [['friends', 'חברים'], ['notifications', 'מרכז התראות'], ['shop', 'חנות ומנויים'], ['policy', 'כשמתפנה מקום בהמתנה'], ['diagnostics', 'אבחון המתנה והתראות'], ['calendar_location','כתובת לזימונים']]) {
      const button = element(document, 'button', title); button.type = 'button'; button.onclick = () => open(kind); buttons.append(button);
    }
    return {close: () => currentDialog?.close(), isOpen: () => currentDialog?.open === true,
      openShop: () => open('shop'),
      openFriends: () => open('friends'),
      openCalendarLocation: () => open('calendar_location'),
      openInvite: session => open('invite', session),
      openPolicy: session => open('policy', session)};
  }
  function openStandbyPolicy(options) {
    const ui = mount(options); ui.ready = ui.openPolicy(options.session); return ui;
  }
  const api = {validOffer, waitlistLabel, previewDecision, chooseAutomation, chooseRegistration, mount, openStandbyPolicy};
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.ArboxNative = api;
})(typeof globalThis === 'object' ? globalThis : this);
