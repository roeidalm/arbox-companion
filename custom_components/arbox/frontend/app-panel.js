import { feedbackTemplate, mountFeedback } from "./feedback-form.js?v=3.5.4";
import {renderCalendar, calendarRange, calendarSignature} from './panel-calendar.js?v=3.4.4';
import {renderJournal, journalSignature} from './panel-journal.js?v=3.4.0';
import {policySummary, policyEditor} from './membership-policy.js?v=3';
import {quotaSummary, quotaRow, membershipDisclosure} from './membership-ui.js?v=2';
import {membershipChoice} from './membership-choice.js?v=2';
import {calendarLinks} from './session-calendar.js?v=1';
import {filterPicker, workoutSummary} from './filter-picker.js?v=2';
import './attendees.js?v=5';
import './cancel-confirmation.js?v=1';
import './native-features.js?v=15';

const TABS = [
  ["overview", "◈", "סקירה"],
  ["schedule", "▦", "לוח"],
  ["mine", "♡", "שלי"],
  ["journal", "▤", "יומן"],
  ["automations", "↻", "אוטומציות"],
];
const REASONS = {
  none: "ללא סיבה",
  work: "עבודה",
  illness: "מחלה",
  injury: "פציעה",
  personal: "אילוץ אישי / משפחתי",
  fatigue: "עייפות / התאוששות",
  plans_changed: "שינוי תוכניות",
  other: "אחר",
};
const STATUS = {
  attended: "הגעתי",
  missed: "לא הגעתי",
  pending: "ממתין לאישור הגעה",
  cancelled_safe: "בוטל",
  cancelled_unknown: "שינוי בהרשמה — בבירור",
  cancelled_studio: "בוטל/הוסר על ידי הסטודיו",
  cancelled_late: "ביטול מאוחר",
  standby_cancelled: "המתנה שבוטלה",
  standby: "המתנה ללא הרשמה",
};
const node = (tag, text, cls) => {
  const n = document.createElement(tag);
  if (text != null) n.textContent = text;
  if (cls) n.className = cls;
  return n;
};
const button = (text, run, cls = "") => {
  const n = node("button", text, cls);
  n.type = "button";
  n.onclick = (event) => {
    // Action handlers display errors in the panel; rejected writes are never replayed.
    Promise.resolve(run(event)).catch(() => {});
  };
  return n;
};
const iso = (d) =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const plus = (date, days) => {
  const d = new Date(`${date}T12:00:00`);
  d.setDate(d.getDate() + days);
  return iso(d);
};
const fmtDate = (date) =>
  date
    ? new Date(`${date}T12:00:00`).toLocaleDateString("he-IL", {
        weekday: "long",
        day: "numeric",
        month: "numeric",
      })
    : "";
const hasFeedback = (row) =>
  !!(
    row.class_feedback ||
    row.coach_feedback ||
    row.notes ||
    row.exercises?.length
  );
export function sessionStatus(s) {
  if (s.status)
    return [STATUS[s.status] || s.status, hasFeedback(s) ? "reviewed" : ""];
  if (s.user_booked != null) return ["✓ מוזמן" + (s.entry_cost === 0 ? ' · ללא ניקוב' : ''), "booked"];
  if (s.user_in_standby != null) return [globalThis.ArboxNative.waitlistLabel(s.stand_by_position), "waiting"];
  if (s.automation_skipped && s.planning?.state === 'uncertain') return ['⏭ דולג הפעם · ניסיון קודם בבירור', 'skipped'];
  if (s.planning && !['ready', 'free_pending'].includes(s.planning.state)) return ["⚠ דורש בדיקה", "warning"];
  if (s.watched) return ["⏳ מתוזמן", "planned"];
  if (s.automation_skipped) return ["⏭ דולג הפעם", "skipped"];
  if (s.autobook_blocked_by_vacation) return ["🏖 חופשה", "vacation"];
  if (s.planning_source === "autobook" || s.autobook_match)
    return ["🤖 אוטומטי", "automatic"];
  if (s.status) return [STATUS[s.status] || s.status, ""];
  return [
    s.registration_open
      ? s.free > 0
        ? `${s.free} מקומות פנויים`
        : "מלא"
      : s.registration_note || "ההרשמה טרם נפתחה",
    "",
  ];
}
export class ArboxAppPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._data = {};
    this._contexts = {};
    this._tab = "overview";
    this._date = iso(new Date());
    this._view = "day";
    this._filters = {};
    this._friendsOnly = false;
      this._filtersByTab = {};
      this._calendarFilterSearch = {};
      this._calendarFilterOpen = {};
    this._generation = 0;
    this._onLocation = () => this.navigateFromURL();
    this._visibility = () => {
      if (!document.hidden) this.load();
    };
  }
  set hass(value) {
    const was = this._hass?.connected;
    this._hass = value;
    this.style.colorScheme = value.themes?.darkMode ? "dark" : "light";
    if (this._menu) this._menu.hass = value;
    if (this._built && value.connected === false) {
      this._attendees?.close();
      this._nativeFeatures?.close();
      this._standbyPolicy?.close();
      this.connectionError(
        "החיבור ל־Home Assistant נותק. הנתונים המוצגים הם מהטעינה האחרונה.",
      );
    }
    if (was === false && value.connected !== false && this._built) this.load();
    this.start();
  }
  set panel(value) {
    this._panel = value;
    this.start();
  }
  set narrow(value) {
    this._narrow = value;
    if (this._menu) this._menu.narrow = value;
  }
  connectedCallback() {
    window.addEventListener("hashchange", this._onLocation);
    window.addEventListener("location-changed", this._onLocation);
    document.addEventListener("visibilitychange", this._visibility);
    this._timer = setInterval(() => {
      if (!document.hidden) this.load();
    }, 30000);
    this.start();
  }
  disconnectedCallback() {
    this._nativeFeatures?.close();
    this._standbyPolicy?.close();
    this._attendees?.destroy();
    clearInterval(this._timer);
    window.removeEventListener("hashchange", this._onLocation);
    window.removeEventListener("location-changed", this._onLocation);
    document.removeEventListener("visibilitychange", this._visibility);
    this._generation++;
    this._built = false;
  }
  async start() {
    if (this._built || !this.isConnected || !this._hass || !this._panel) return;
    this._built = true;
    this.build();
    try {
      const result = await this._hass.callWS({ type: "arbox/panel/entries" });
      this._entries = result.entries || [];
      if (!this._entries.length)
        throw new Error(
          "אין חיבור Arbox מורשה. מנהל Home Assistant יכול להגדיר הרשאות באפשרויות האינטגרציה.",
        );
      this._entry =
        this._entries.find(
          (e) => e.entry_id === this._panel.config?.entry_id,
        ) || this._entries[0];
      this._entrySelect.replaceChildren(
        ...this._entries.map((e) => new Option(e.title, e.entry_id)),
      );
      this._entrySelect.value = this._entry.entry_id;
      this._entrySelect.hidden = this._entries.length < 2;
      this.navigateFromURL();
    } catch (e) {
      this.connectionError(e.message || "לא ניתן לפתוח את Arbox.");
    }
  }
  build() {
    const css = node("link");
    css.rel = "stylesheet";
    css.href = new URL("./app-panel.css?v=3.6.0", import.meta.url).href;
    this._shell = node("div", null, "app");
    this._shell.dir = "rtl";
    this._shell.lang = "he";
    const header = node("header", null, "toolbar");
    this._menu = document.createElement("ha-menu-button");
    this._menu.hass = this._hass;
    this._menu.narrow = this._narrow;
    header.append(
      this._menu,
      Object.assign(document.createElement("img"), {src: new URL("./brand/icon.svg", import.meta.url).href, alt: "", width: 36, height: 36}),
      node("b", "Arbox Companion", "brand"),
      node("span", "התנועה שלך, במקום אחד", "tagline"),
    );
    this._entrySelect = node("select");
    this._entrySelect.setAttribute("aria-label", "חשבון Arbox");
    this._entrySelect.onchange = () => {
      if (this._dialog?.open) {
        this._entrySelect.value = this._entry.entry_id;
        this.toast("סגרו את הטופס לפני החלפת חשבון.");
        return;
      }
      this._entry = this._entries.find(
        (e) => e.entry_id === this._entrySelect.value,
      );
      this._attendees?.close();
      this._nativeFeatures?.close();
      this._standbyPolicy?.close();
      this._data = {};
      this._contexts = {};
      this._currentContext = null;
      this._journalState = null;
      this._filters = {};
      this._friendsOnly = false;
      this._filtersByTab = {};
      this._calendarFilterSearch = {};
      this._calendarFilterOpen = {};
      this._generation++;
      this.load();
    };
    header.append(this._entrySelect);
    this._sync = button("↻ רענון", async () => {
      this._sync.disabled = true;
      try {
        await this.act("refresh", {}, this.context());
        this.toast("הסנכרון הושלם. האימונים עודכנו מהמערכת.");
      } catch {
      } finally {
        this._sync.disabled = !this.canWrite();
      }
    });
    header.append(button("סטודיו", () => this.navigate("studio")), this._sync);
    this._meta = node("p", null, "sync-meta");
    this._error = node("div", null, "error");
    this._error.setAttribute("role", "alert");
    this._error.hidden = true;
    this._notice = node("div", null, "notice");
    this._notice.setAttribute("role", "status");
    this._notice.hidden = true;
    this._content = node("main");
    this._content.id = "content";
    this._nav = node("nav");
    this._nav.setAttribute("aria-label", "Arbox Companion");
    for (const [id, icon, label] of TABS) {
      const b = button("", () => this.navigate(id));
      b.dataset.tab = id;
      b.append(node("span", icon, "nav-icon"), node("span", label));
      this._nav.append(b);
    }
    this._shell.append(
      header,
      this._meta,
      this._error,
      this._notice,
      this._content,
      this._nav,
    );
    const membershipCSS = node('link'); membershipCSS.rel = 'stylesheet';
    membershipCSS.href = new URL('./membership-ui.css?v=4', import.meta.url).href;
    const attendeesCSS = node('link'); attendeesCSS.rel = 'stylesheet';
    attendeesCSS.href = new URL('./attendees.css?v=3', import.meta.url).href;
    const nativeCSS = node('link'); nativeCSS.rel = 'stylesheet';
    nativeCSS.href = new URL('./native-features.css?v=6', import.meta.url).href;
    this._attendees?.destroy();
    this.shadowRoot.replaceChildren(css, membershipCSS, attendeesCSS, nativeCSS, this._shell);
    this._attendees = globalThis.Attendees.create({document, mount: this.shadowRoot,
      getStudio: () => this.context().studio_id,
      canWrite: () => this.canWrite(), confirm: message => globalThis.confirm(message),
      friendAction: (id,action,studio) => this.nativeRequest(`/api/community/friends/${id}`,studio,{method:'POST',body:JSON.stringify({action})}),
      request: (id, studio) => this.readAttendees(id, studio),
    });
  }
  async readAttendees(scheduleId, studioId) {
    const entry = this._entry.entry_id;
    const result = await this.read('attendees', {schedule_id: scheduleId, studio_id: studioId});
    if (entry !== this._entry.entry_id || studioId !== this.context().studio_id
        || result.context?.studio_id !== studioId)
      throw new Error('הסטודיו השתנה. פתחו את רשימת הנרשמים מחדש');
    return result.data;
  }
  attendeesButton(s, label = '👥 נרשמים') {
    const entry = this._entry.entry_id, studio = this.context().studio_id;
    const trigger = button(label, () => {
      if (entry !== this._entry.entry_id || studio !== this.context().studio_id) {
        this.toast('הסטודיו השתנה. פתחו את האימון מחדש'); return;
      }
      return this._attendees.open(s, studio,
        `${s.category_name || 'אימון'}${s.coach_name ? ' · ' + s.coach_name : ''}\n${fmtDate(s.date)} · \u2066${s.start_time}–${s.end_time || ''}\u2069`);
    }, 'attendees-trigger');
    trigger.setAttribute('aria-haspopup', 'dialog');
    trigger.setAttribute('aria-label', `הצגת נרשמים · ${s.category_name || 'אימון'} · ${s.date} ${s.start_time}`);
    return trigger;
  }
  navigate(tab) {
    window.history.replaceState(null, "", `#${tab}`);
    this.navigateFromURL();
  }
  navigateFromURL() {
    const parts = window.location.hash.slice(1).split("/");
    const previousTab = this._tab;
    this._tab = parts[0] === "studio" || TABS.some((t) => t[0] === parts[0]) ? parts[0] : "overview";
    if (previousTab !== this._tab) {
      this._friendsOnly = false;
      this._attendees?.close();
      this._nativeFeatures?.close();
      this._standbyPolicy?.close();
      this._filtersByTab ||= {};
      this._filtersByTab[previousTab] = this._filters;
      this._filters = this._filtersByTab[this._tab] || {};
      this._calendarFilterSearch = {};
      this._calendarFilterOpen = {};
    }
    if (previousTab !== this._tab) this._resetScroll = true;
    this._focusId = Number(parts[1]) || null;
    this._nav
      ?.querySelectorAll("button")
      .forEach((b) =>
        b.setAttribute(
          "aria-current",
          b.dataset.tab === this._tab ? "page" : "false",
        ),
      );
    this.load();
  }
  studioNow() {
    const parts = new Intl.DateTimeFormat("sv-SE", {
      timeZone:
        this.context().timezone ||
        this._data.summary?.timezone ||
        "Asia/Jerusalem",
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hour12: false,
    }).format(new Date());
    return parts.replace(" ", "T");
  }
  context() {
    return (
      this._currentContext ||
      this._contexts.summary ||
      Object.values(this._contexts)[0] ||
      {}
    );
  }
  canWrite() {
    return this._entry?.can_write === true && this._hass?.connected !== false;
  }
  connectionError(text) {
    this._error.textContent = text;
    this._error.hidden = false;
  }
  toast(text) {
    this._notice.textContent = text;
    this._notice.hidden = false;
    clearTimeout(this._toastTimer);
    this._toastTimer = setTimeout(() => (this._notice.hidden = true), 9000);
  }
  async read(resource, params = {}) {
    const result = await this._hass.callWS({
      type: "arbox/panel/read",
      entry_id: this._entry.entry_id,
      resource,
      params,
    });
    return result;
  }
  async load() {
    const key = `${this._entry?.entry_id}:${this._tab}:${this._date}:${this._view}`;
    if (this._loadKey === key && this._loading) return this._loading;
    this._loadKey = key;
    const pending = this.loadData();
    this._loading = pending;
    try {
      return await pending;
    } finally {
      if (this._loading === pending) this._loading = null;
    }
  }
  async loadData() {
    if (!this._entry || !this._built || document.hidden) return;
    const generation = ++this._generation;
    const tab = this._tab;
    const resources = {
      overview: ["summary", "me", "journal", "membership_policies", "watchlist"],
      schedule: ["summary", "schedule", "facets", "watchlist"],
      mine: ["summary", "me", "membership_policies", "watchlist", ...(this._mineHistoryOpen ? ['history'] : [])],
      studio: ["summary", "membership_policies"],
      journal: ["summary", "history", "journal"],
      automations: ["summary", "rules", "vacations", "facets"],
    }[tab];
    if (!Object.keys(this._data).length)
      this._content.replaceChildren(node("p", "טוענים את האימונים…", "empty"));
    try {
      const results = await Promise.all(
        resources.map(async (resource) => [
          resource,
          await this.read(
            resource,
            resource === "schedule"
              ? calendarRange(this._date, this._view)
              : {},
          ),
        ]),
      );
      if (generation !== this._generation) return;
      const studioIds = new Set(
        results.map(([, result]) => result.context?.studio_id),
      );
      if (studioIds.size !== 1)
        throw new Error("הסטודיו השתנה בזמן הטעינה. רעננו את הנתונים.");
      const nextContext = results[0][1].context || {};
      if (this._currentContext?.studio_id !== nextContext.studio_id) {
        this._attendees?.close();
        this._nativeFeatures?.close();
        this._standbyPolicy?.close();
        this._data = {};
        this._contexts = {};
        this._journalState = null;
        this._filters = {};
        this._friendsOnly = false;
      this._filtersByTab = {};
      this._calendarFilterSearch = {};
      this._calendarFilterOpen = {};
      }
      this._currentContext = nextContext;
      for (const [resource, result] of results) {
        this._data[resource] = result.data;
        this._contexts[resource] = result.context || {};
      }
      if (results.every(([, result]) => typeof result.can_write === "boolean"))
        this._entry.can_write = results.every(([, result]) => result.can_write);
      this._error.hidden = true;
      this._sync.disabled = !this.canWrite();
      this.render();
      if (this._focusId && !this._dialog?.open) {
        const s = this.rows().find(
          (r) => Number(r.schedule_id) === this._focusId,
        );
        this._focusId = null;
        if (s) this.openSession(s);
      }
    } catch (e) {
      if (generation === this._generation) {
        if (e.code === "forbidden") {
          this._attendees?.close();
          this._nativeFeatures?.close();
          this._standbyPolicy?.close();
          this._data = {};
          this._contexts = {};
          this._currentContext = null;
      this._journalState = null;
      this._filters = {};
      this._friendsOnly = false;
      this._filtersByTab = {};
      this._calendarFilterSearch = {};
      this._calendarFilterOpen = {};
          this._entry.can_write = false;
          this._dialog?.close();
          this._content.replaceChildren();
        }
        this.connectionError(
          e.message || "לא ניתן לעדכן את הנתונים. המידע האחרון נשמר על המסך.",
        );
      }
    }
  }
  rows() {
    return (
      (this._tab === "journal"
        ? this._data.history
        : this._tab === "schedule"
          ? this._data.schedule
          : this._data.me
      )?.sessions || []
    );
  }
  render() {
    const last = this._data.summary?.last_sync || this.context().last_sync;
    this._meta.textContent = [
      this.context().name || this.context().studio_name || this._entry.title,
      last
        ? `סנכרון אחרון: ${new Date(last).toLocaleString("he-IL")}`
        : "עדיין אין זמן סנכרון",
      !this.canWrite() ? "צפייה בלבד" : "",
    ]
      .filter(Boolean)
      .join(" · ");
    const dialogScope = JSON.stringify([this._entry.entry_id, this.context().studio_id,
      this._tab, this.canWrite()]);
    const nativeDialogs = [this._nativeFeatures, this._standbyPolicy];
    // Polls still refresh data, but must not remount the dialog's owner and
    // discard a draft. Account, studio, view or permission changes close it.
    if (this._nativeDialogScope === dialogScope && nativeDialogs.some(ui => ui?.isOpen())) return;
    if (this._nativeDialogScope !== dialogScope) nativeDialogs.forEach(ui => ui?.close());
    this._nativeDialogScope = dialogScope;
    if (this._inlineEditor?.isConnected) {
      const draft = this._inlineContext;
      if (draft?.entry === this._entry.entry_id && draft?.studio === this.context().studio_id && draft?.tab === this._tab && this.canWrite()) return;
      this._inlineEditor.remove(); this._inlineEditor = null;
    }
    const signature = JSON.stringify({
      entry: this._entry.entry_id,
      tab: this._tab,
      data: this._data,
      context: this.context(),
      canWrite: this.canWrite(),
      date: this._date,
      view: this._view,
      filters: this._filters,
      selectedDay: this._selectedDay,
      period: this._period,
      feedbackFilter: this._feedbackFilter,
      mineHistoryOpen: this._mineHistoryOpen,
      calendar: calendarSignature(this),
      journal: journalSignature(this),
    });
    if (signature === this._renderSignature) return;
    this._renderSignature = signature;
    const focused = this.shadowRoot.activeElement;
    const restoreFocus =
      !this._resetScroll && focused && this._content.contains(focused);
    const focusKey = restoreFocus ? focused.dataset.focusKey : null;
    const focusLabel = restoreFocus
      ? focused.getAttribute("aria-label") || focused.textContent
      : null;
    const focusTag = restoreFocus ? focused.tagName : null;
    const selection =
      restoreFocus && typeof focused.selectionStart === "number"
        ? [focused.selectionStart, focused.selectionEnd]
        : null;
    const title = {
      overview: "נעים לחזור לתנועה",
      schedule: "לוח האימונים",
      mine: "האימונים שלי",
      journal: "יומן האימונים",
      automations: "התכנון שלי",
      studio: "המנויים בסטודיו",
    }[this._tab];
    this._content.replaceChildren(
      node("p", fmtDate(this._date), "eyebrow"),
      node("h1", title),
    );
    this[`render_${this._tab}`]();
    if (restoreFocus) {
      const candidate = Array.from(
        this._content.querySelectorAll("button,input,select,summary,a"),
      ).find((el) =>
        focusKey
          ? el.dataset.focusKey === focusKey
          : el.tagName === focusTag &&
            (el.getAttribute("aria-label") || el.textContent) === focusLabel,
      );
      if (candidate) {
        candidate.focus({ preventScroll: true });
        if (selection && candidate.setSelectionRange)
          candidate.setSelectionRange(...selection);
      }
    }
    if (this._resetScroll) {
      this._shell.scrollTop = 0;
      this._resetScroll = false;
    }
  }
  list(rows, parent = this._content) {
    if (!rows.length) {
      parent.append(node("p", "אין אימונים להצגה בתקופה הזו.", "empty"));
      return;
    }
    const list = node("div", null, "session-list");
    let date;
    for (const s of rows) {
      if (date !== s.date) {
        date = s.date;
        list.append(node("h3", fmtDate(date), "date-heading"));
      }
      list.append(this.card(s));
    }
    parent.append(list);
  }
  card(s) {
    if (this._tab === "mine") return this.mineCard(s);
    const withRoster = this._tab === 'schedule';
    const card = withRoster ? node('article', null, 'session-card session-roster-card')
      : button("", () => this.openSession(s), "session-card");
    const main = withRoster ? button('', () => this.openSession(s), 'session-open') : card;
    main.dataset.focusKey = `session-${s.schedule_id}`;
    const time = node("div", null, "session-time");
    time.append(
      node("b", s.start_time?.slice(0, 5) || "—"),
      node("small", s.end_time?.slice(0, 5) || ""),
    );
    const info = node("div", null, "session-copy");
    info.append(
      node("strong", s.category_name || "אימון"),
      node("span", s.coach_name || ""),
    );
    const friendText = globalThis.Attendees.friendLabel(s);
    if (friendText && this._tab !== 'journal') info.append(node('small',friendText,'friends-class-badge'+(s.user_booked == null ? ' friends-class-invitation' : '')));
    const [label, cls] = sessionStatus(s);
    if (this._tab !== "journal" && cls) card.classList.add(`state-${cls}`);
    if (this._tab !== "journal" && ["planned", "automatic"].includes(cls) && s.registration_note)
      info.append(node("small", s.registration_note, "planning-note"));
    if (this._tab === 'schedule') {
      if (s.planning && !['ready', 'free_pending'].includes(s.planning.state)) info.append(node('small', s.planning.reason, 'warning'));
    }
    if (this._tab === "journal")
      info.append(
        node("small", hasFeedback(s) ? "משוב נשמר" : "ללא משוב", "muted"),
      );
    main.append(
      time,
      info,
      node("span", label, `badge ${cls}`),
      node("span", "‹", "chevron"),
    );
    if (withRoster) {
      card.append(main, this.attendeesButton(s,
        `👥 ${s.registered ?? '—'}/${s.max_users ?? '—'} רשומים${s.free > 0 ? ` · ${s.free} פנויים` : ''} ›`));
      const invite=this.inviteFriendButton(s);if(invite)card.append(invite);
    }
    if (this._tab === "journal") {
      card.classList.add("journal-card");
      const details = node("div", null, "journal-preview");
      const labels = {
        positive: "מעולה ★",
        neutral: "בסדר",
        negative: "פחות",
        not_applicable: "ללא דירוג",
      };
      for (const [key, title] of [
        ["class_feedback", "שיעור"],
        ["coach_feedback", "מאמן/ת"],
      ]) {
        if (s[key])
          details.append(
            node(
              "span",
              `${title}: ${labels[s[key]] || s[key]}`,
              "badge booked",
            ),
          );
      }
      if (s.notes) details.append(node("p", s.notes, "journal-note"));
      for (const exercise of (s.exercises || []).slice(0, 2)) {
        details.append(
          node(
            "p",
            [
              exercise.name,
              exercise.sets != null ? `${exercise.sets} סטים` : "",
              exercise.reps != null ? `${exercise.reps} חזרות` : "",
              exercise.weight != null ? `${exercise.weight} ק״ג` : "",
              exercise.duration_seconds != null
                ? `${exercise.duration_seconds} שניות`
                : "",
              exercise.distance != null ? `${exercise.distance} מ׳` : "",
              exercise.attempts != null ? `${exercise.attempts} ניסיונות` : "",
            ]
              .filter(Boolean)
              .join(" · "),
            "exercise-preview",
          ),
        );
      }
      details.append(
        node(
          "span",
          this.canWrite()
            ? hasFeedback(s)
              ? "פרטים ועריכת המשוב ←"
              : "פרטים ומילוי משוב ←"
            : "פרטי האימון ←",
          "journal-link",
        ),
      );
      card.append(details);
    }
    return card;
  }
  mineCard(s) {
    const card = node('article', null, 'session-card mine-card');
    const [status, kind] = sessionStatus(s);
    if (kind) card.classList.add(`state-${kind}`);
    const info = button('', () => this.openSession(s), 'mine-heading');
    info.dataset.focusKey = `session-${s.schedule_id}`;
    const time = node('b', `${s.start_time?.slice(0,5) || ''}–${s.end_time?.slice(0,5) || ''}`, 'mine-time'); time.dir = 'ltr';
    info.append(time, node('strong', s.category_name));
    if (s.planning_change?.before) info.append(node('small',
      s.planning_change.before.category_name !== s.category_name
        ? `קודם: ${s.planning_change.before.category_name}` : 'עודכן', 'previous-name'));
    info.append(node('span', s.coach_name, 'muted'));
    card.append(info, node('span', status, `badge ${kind}`));
    const planning = s.planning || this._data.summary?.quota?.plan_states?.[String(s.schedule_id)];
    const mid = planning?.membership_user_id ?? s.membership_user_id;
    const member = this._data.summary?.memberships?.find(m => m.id === mid);
    if (s.entry_cost === 0 || member) card.append(node('small', s.entry_cost === 0 ? 'שיעור בודד · ללא ניקוב' : member.plan, 'mine-member muted'));
    if (planning && !['ready', 'free_pending'].includes(planning.state)) card.append(node('p', planning.reason, 'mine-reason warning'));
    const actions = node('div', null, 'mine-actions');
    actions.append(this.attendeesButton(s));
    const invite=this.inviteFriendButton(s);if(invite)actions.append(invite);
    if (s.user_booked == null) actions.append(this.standbyPolicyButton(s));
    const entry = this._entry.entry_id, studio = this.context().studio_id;
    if (!s.automation_skipped) actions.append(calendarLinks(s, async () => {
      if (entry !== this._entry.entry_id || studio !== this.context().studio_id) throw new Error('הסטודיו השתנה. פתחו את האימון מחדש');
      const result = await this.read('calendar_export', {schedule_id:s.schedule_id});
      if (entry !== this._entry.entry_id || studio !== this.context().studio_id || result.context?.studio_id !== studio) throw new Error('הסטודיו השתנה. פתחו את האימון מחדש');
      return result.data;
    }, text => this.toast(text)));
    const context = {...this.context()};
    const inlineHost = node('div', null, 'mine-inline-host');
    const inspect = () => this.openSession(s, inlineHost);
    if (this.canWrite()) {
      if (s.user_booked != null || s.user_in_standby != null) actions.append(button(s.user_booked != null ? 'ביטול הרשמה' : 'יציאה מההמתנה', inspect, 'danger'));
      else if (planning?.state === 'uncertain') {
        actions.append(button('בדיקת מצב ההזמנה', inspect));
        if (s.planning_source === 'autobook' || s.autobook_match) actions.append(this.actionButton(s.automation_skipped ? 'החזרת המועד' : 'דילוג על המועד', s.automation_skipped ? 'restore' : 'skip', {schedule_id:s.schedule_id}, context));
      }
      else {
        if (s.watched) actions.append(this.actionButton('ביטול תזמון', 'unwatch', {schedule_id:s.schedule_id}, context));
        else if (s.automation_skipped) actions.append(this.actionButton('החזרת המועד', 'restore', {schedule_id:s.schedule_id}, context));
        else if (s.planning_source === 'autobook' || s.autobook_match) actions.append(this.actionButton('דילוג על המועד', 'skip', {schedule_id:s.schedule_id}, context));
        actions.append(button(planning && !['ready', 'free_pending'].includes(planning.state) ? 'בדיקה כאן' : 'בחירת מנוי לאימון', inspect));
      }
    }
    card.append(actions, inlineHost); return card;
  }
  quota() {
    const wrap = node('section', null, 'quota-card quota-compact');
    wrap.append(quotaSummary(this._data.summary?.quota, () => this.navigate('studio'), () => this.openPassShop()));
    wrap.append(button('חברים ובקשות חברות',()=>this.openPassShop(true)));
    return wrap;
  }
  openPassShop(friends = false) {
    this._nativeFeatures?.close();
    this._nativeFeatures = globalThis.ArboxNative.mount({document, mount:this.shadowRoot,
      getStudio:()=>this.context().studio_id, canWrite:()=>this.canWrite(),
      request:(path,studio,options)=>this.nativeRequest(path,studio,options),
      confirm:message=>globalThis.confirm(message), toast:message=>this.toast(message), onFriendsChanged:()=>this.load()});
    return friends ? this._nativeFeatures.openFriends() : this._nativeFeatures.openShop();
  }
  keepInline(editor) {
    this._inlineEditor = editor;
    this._inlineContext = {entry: this._entry.entry_id, studio: this.context().studio_id, tab: this._tab};
  }
  closeInline() {
    this._inlineEditor?.remove(); this._inlineEditor = null;
    this._renderSignature = null;
  }
  render_studio() {
    this._nativeFeatures?.close();
    this._standbyPolicy?.close();
    const nativeHost = node('section'); this._content.append(nativeHost);
    this._nativeFeatures = globalThis.ArboxNative.mount({document, host: nativeHost, mount: this.shadowRoot,
      getStudio: () => this.context().studio_id, canWrite: () => this.canWrite(),
      request: (path, studio, options) => this.nativeRequest(path, studio, options),
      confirm: message => globalThis.confirm(message), toast: message => this.toast(message), onFriendsChanged:()=>this.load()});
    this._content.append(node('p', 'פתחו מנוי כדי לראות ולערוך את סוגי השיעורים והמכסה שלו.', 'muted'));
    if (this.canWrite()) this._content.append(this.actionButton('רענון מנויים', 'membership_refresh', {}, {...this.context()}));
    for (const configured of this._data.membership_policies?.memberships || []) {
      const data = this._data.summary?.quota?.memberships?.find(m => m.id === configured.id);
      const member = {...configured, ...data};
      const body = node('div'); body.append(quotaRow(member));
      if (data?.period_start) body.append(node('small', `${data.period_start} – ${data.period_end}`, 'muted'));
      const editorHost = node('div');
      const edit = () => {
        if (editorHost.childElementCount) return;
        const context = {...this.context()}, entry = this._entry.entry_id;
        const editor = policyEditor({member: configured, categories: this._data.membership_policies?.categories || [],
          save: async data => {
            if (entry !== this._entry.entry_id) throw new Error('חיבור Arbox השתנה. פתחו את ההגדרה מחדש');
            return this.act('membership_policy_save', {...data, membership_id: member.id}, context, {close: false});
          }, close: () => { this.closeInline(); this.render(); }});
        editorHost.append(editor); this.keepInline(editor);
        editor.querySelector('input,button')?.focus();
      };
      body.append(policySummary(member, this.canWrite() ? edit : null), editorHost);
      this._studioOpen ||= {};
      this._content.append(membershipDisclosure(member, body, {
        open: !!this._studioOpen[member.id], onToggle: value => {this._studioOpen[member.id] = value;},
      }));
    }
  }
  render_overview() {
    const next = this._data.summary?.next_class;
    if (next) {
      const hero = node("section", null, "hero");
      hero.append(
        node("p", "האימון הבא שלך", "eyebrow"),
        node("h2", next.category_name),
        node("p", [fmtDate(next.date), next.start_time?.slice(0, 5), next.coach_name]
          .filter(Boolean).join(" · ")),
        button("לפרטי האימון", () => this.openSession(next), "primary"),
      );
      this._content.append(hero);
    } else {
      const empty = node("section", null, "next-workout-empty");
      empty.append(
        node("span", "אין כרגע אימון מוזמן"),
        button("ללוח האימונים ←", () => this.navigate("schedule"), "text-button"),
      );
      this._content.append(empty);
    }
    this._content.append(this.quota());
    const pending = (this._data.journal?.entries || []).filter(
      (r) => !hasFeedback(r) && !r.dismissed_at,
    );
    if (pending.length) {
      const section = node("section", null, "pending");
      section.append(
        node("h2", `${pending.length} אימונים מחכים למילה שלך`),
        node("p", "רגע קצר של משוב, כדי לזכור מה עבד טוב."),
      );
      for (const row of pending.slice(0, 3))
        section.append(
          button(
            `${row.category_name} · ${fmtDate(row.date)} ←`,
            () =>
              this.canWrite() ? this.openJournal(row) : this.openSession(row),
            "text-button",
          ),
        );
      this._content.append(section);
    }
    this.googleCalendarCard();
    this._content.append(node("h2", "האימונים הקרובים"));
    this.list(
      (this._data.me?.sessions || [])
        .filter((s) => !s.automation_skipped)
        .slice(0, 5),
    );
  }
  googleCalendarCard() {
    const data=this._data.summary?.google_calendar;
    if(!data)return;
    const card=node('section',null,'google-calendar-status');
    const states={active:'סנכרון פעיל',paused:'הסנכרון מושהה',disconnected:'Google לא מחובר',error:'נדרשת תשומת לב',unavailable:'החיבור אינו זמין'};
    card.append(node('h2','Google Calendar'),node('p',states[data.state]||'מצב לא ידוע'));
    if(data.last_sync)card.append(node('p','סנכרון אחרון: '+new Date(data.last_sync).toLocaleString('he-IL'),'muted'));
    if(data.error)card.append(node('p',data.error,'error'));
    const actions=node('div',null,'google-calendar-actions');
    const context={...this.context()};
    const sync=button('סנכרון עכשיו',async()=>{
      sync.disabled=true;sync.textContent='מסנכרן…';
      try{await this.act('google_calendar_sync',{},context,{close:false});}
      finally{sync.disabled=!this.canWrite()||!data.enabled||!data.connected;sync.textContent='סנכרון עכשיו';}
    });
    sync.disabled=!this.canWrite()||!data.enabled||!data.connected;
    actions.append(sync);
    try {
      const url=new URL(data.settings_url);
      if(['http:','https:'].includes(url.protocol)){
        const link=node('a','הגדרות החיבור באתר');link.href=url.href;link.target='_blank';link.rel='noopener noreferrer';actions.append(link);
      }
    }catch(_){}
    card.append(actions);this._content.append(card);
  }
  select(label, options, value, onchange) {
    const wrap = node("label", label, "field");
    const select = node("select");
    select.dataset.focusKey = `filter-${label}`;
    select.append(...options.map(([v, t]) => new Option(t, v)));
    select.value = value || "";
    select.onchange = () => onchange(select.value);
    wrap.append(select);
    return wrap;
  }
  render_schedule() { renderCalendar(this); }
  render_mine() {
    const quota=this.quota(),combined=node('div',null,'my-overview');
    const range=calendarRange(this._date||this.studioNow().slice(0,10),this._mineView||'all');
    const rows=this.rows().filter(r=>!range.date_from||r.date>=range.date_from&&r.date<=range.date_to);
    combined.append(...quota.childNodes,workoutSummary(rows,{filters:this._filters,open:!!this._mineSummaryOpen,toggle:open=>{this._mineSummaryOpen=open;},change:patch=>{this._filters={...this._filters,...patch};this.render();}}));quota.append(combined);
    this._content.append(quota);
    renderCalendar(this, {mine: true});
    this.renderMineHistory();
  }
  renderMineHistory() {
    const wrap = node('details', null, 'mine-history'), heading = node('summary', 'היסטוריית אימונים');
    wrap.open = !!this._mineHistoryOpen;
    wrap.append(heading);
    wrap.ontoggle = () => {
      if (!wrap.isConnected || this._tab !== 'mine' || wrap.open === !!this._mineHistoryOpen) return;
      this._mineHistoryOpen = wrap.open;
      if (wrap.open) this.load();
    };
    if (wrap.open) {
      const data = this._data.history;
      if (!data) wrap.append(node('p', 'טוענים היסטוריה…', 'muted'));
      else {
        const labels = {planning_changed:'זוהה שינוי באימון', planning_change_accepted:'השינוי אושר',
          planning_change_cancelled:'התכנון בוטל בעקבות השינוי', booked:'הוזמן', rebooked:'הוזמן מחדש',
          standby_joined:'נכנס להמתנה', standby_rejoined:'נכנס שוב להמתנה', reason_updated:'הסיבה עודכנה', ...STATUS};
        const rows = [...(data.sessions || [])];
        for (const decision of data.decisions || []) if (!rows.some(r => r.schedule_id === decision.schedule_id))
          rows.push({...decision, status: decision.result?.startsWith('skipped — vacation') ? 'חופשה — לא הוזמן' :
            decision.result?.startsWith('failed') ? 'התכנון נכשל' : 'התכנון לא בוצע'});
        for (const change of data.changes || []) if (!rows.some(r => r.schedule_id === change.schedule_id)) rows.push(change);
        rows.sort((a,b) => `${b.date} ${b.start_time}`.localeCompare(`${a.date} ${a.start_time}`));
        for (const row of rows) {
          const item = node('details', null, 'history-entry'), title = node('summary');
          this._mineHistoryExpanded ||= new Set();
          item.open = this._mineHistoryExpanded.has(row.schedule_id);
          item.ontoggle = () => { if (item.isConnected) item.open
            ? this._mineHistoryExpanded.add(row.schedule_id) : this._mineHistoryExpanded.delete(row.schedule_id); };
          const compact = {planning_changed:'השיעור השתנה', planning_change_accepted:'השינוי אושר',
            planning_change_cancelled:'בוטל בעקבות שינוי'};
          const day = row.date ? new Date(`${row.date}T12:00:00`).toLocaleDateString('he-IL',{day:'numeric',month:'numeric'}) : '';
          title.append(node('strong', `${day} · ${(row.start_time || '').slice(0,5)} · ${row.category_name || 'אימון'} · ${row.coach_name || ''}`),
            node('span', ` · ${compact[row.status] || labels[row.status] || row.status || ''}`, 'muted'));
          item.append(title);
          const change = (data.changes || []).find(c => c.schedule_id === row.schedule_id);
          const events = (data.events || []).filter(e => e.schedule_id === row.schedule_id);
          if (change && !events.some(e => e.change)) item.append(node('p', change.reason_text, 'muted'));
          if (change && !compact[row.status]) title.append(node('small', ' · עודכן', 'muted'));
          for (const event of events) {
            item.append(node('p', `${event.occurred_at} · ${labels[event.event_type] || event.event_type}`
              + (event.reason_text ? ` · ${event.reason_text}` : ''), 'muted'));
          }
          wrap.append(item);
        }
        if (!rows.length) wrap.append(node('p', 'עדיין אין היסטוריה', 'muted'));
      }
    }
    this._content.append(wrap);
  }
  render_journal() { renderJournal(this); }
  render_automations() {
    const heading = node("div", null, "section-heading");
    heading.append(node("h2", "כללים קבועים"));
    if (this.canWrite())
      heading.append(button("＋ כלל חדש", () => this.ruleEditor(), "primary"));
    this._content.append(heading);
    const rules = this._data.rules?.rules || [];
    if (!rules.length)
      this._content.append(
        node(
          "p",
          "אין עדיין כללים. צרו כלל כדי לתכנן את השבוע בדרך שלכם.",
          "empty",
        ),
      );
    for (const r of rules) {
      const card = node("article", null, "rule-card");
      card.append(
        node("h3", r.name),
        node(
          "span",
          r.mode === "autobook" ? "הרשמה אוטומטית" : "התראה",
          "badge",
        ),
        node(
          "p",
          [
            r.enabled ? "פעיל" : "כבוי",
            (r.categories || []).join(", ") || "כל השיעורים",
            (r.coaches || []).join(", ") || "כל המאמנים",
            (r.weekdays || [])
              .map(
                (d) =>
                  ["שני", "שלישי", "רביעי", "חמישי", "שישי", "שבת", "ראשון"][d],
              )
              .join(", ") || "כל הימים",
            [r.time_from, r.time_to].filter(Boolean).join("–"),
            `לפחות פעם בכל ${r.recurrence_weeks || 1} שבועות`,
          ]
            .filter(Boolean)
            .join(" · "),
        ),
      );
      const gaps = (r.monitor?.periods || []).filter(p => p.attention);
      if (gaps.length) card.append(node('p', gaps.map(p => `${p.start}–${p.end}: ${p.state === 'missing' ? 'לא נמצא אימון מתאים' : 'הלוח טרם אומת'}`).join(' · '), 'muted'));
      else if (r.validation?.message) card.append(node('p', r.validation.message, 'muted'));
      if (this.canWrite()) for (const p of gaps) card.append(button(`השתק בדיקת חוסר: ${p.start}–${p.end}`, () => this.confirm('להשתיק לתקופה הזו בלבד? ההרשמות והאוטומציה נשארות פעילות.', () => this.act('rule_skip_period', {rule_id:r.id, period_start:p.start}, this.context()))));
      if (this.canWrite()) {
        card.append(
          button("עריכה", () => this.ruleEditor(r)),
          button(r.enabled ? "כיבוי" : "הפעלה", () =>
            this.act(
              "rule_save",
              this.rulePayload({ ...r, enabled: !r.enabled }),
              this.context(),
            ),
          ),
          button(
            "מחיקה",
            () =>
              this.confirm("למחוק את הכלל הקבוע?", () =>
                this.act("rule_delete", { rule_id: r.id }, this.context()),
              ),
            "danger",
          ),
        );
      }
      this._content.append(card);
    }
    const vh = node("div", null, "section-heading");
    vh.append(node("h2", "חופשות"));
    if (this.canWrite())
      vh.append(button("＋ חופשה", () => this.vacationEditor()));
    this._content.append(vh);
    const vacations = this._data.vacations || {};
    const draw = (v) => {
      const card = node("article", null, "rule-card");
      card.append(
        node("h3", `${fmtDate(v.date_from)} — ${fmtDate(v.date_to)}`),
        node(
          "p",
          [
            v.block_autobook ? "עוצרת הרשמה אוטומטית" : "",
            v.block_notify ? "משהה התראות" : "",
          ]
            .filter(Boolean)
            .join(" · "),
        ),
      );
      if (this.canWrite())
        card.append(
          button("עריכה", () => this.vacationEditor(v)),
          button(
            "מחיקה",
            () =>
              this.confirm("למחוק חופשה ולחדש את התכנון במועדים האלה?", () =>
                this.act("vacation_delete", { vac_id: v.id }, this.context()),
              ),
            "danger",
          ),
        );
      return card;
    };
    if (!vacations.active?.length)
      this._content.append(node("p", "אין חופשות מתוכננות.", "muted"));
    for (const v of vacations.active || []) this._content.append(draw(v));
    if (vacations.history?.length) {
      const d = node("details");
      d.append(node("summary", "חופשות קודמות"));
      for (const v of vacations.history) d.append(draw(v));
      this._content.append(d);
    }
  }
  dialog(title) {
    this._dialog?.close();
    this._dialog?.remove();
    const d = node("dialog", null, "sheet");
    d.dir = "rtl";
    d.lang = "he";
    const h = node("div", null, "sheet-heading");
    const heading = node("h2", title);
    heading.id = "sheet-title";
    h.append(
      heading,
      button("✕", () => d.close(), "close"),
    );
    h.lastChild.setAttribute("aria-label", "סגירה");
    d.setAttribute("aria-labelledby", "sheet-title");
    const body = node("div", null, "sheet-body");
    d.append(h, body);
    d.addEventListener("close", () => {
      d.remove();
      if (this._dialog === d) this._dialog = null;
    });
    this.shadowRoot.append(d);
    this._dialog = d;
    d.showModal();
    return body;
  }
  confirm(text, run) {
    const parent = this._dialog;
    const d = node("dialog", null, "confirm");
    d.dir = "rtl";
    d.lang = "he";
    d.append(node("h2", "אישור פעולה"), node("p", text));
    const b = button(
      "אישור",
      async () => {
        b.disabled = true;
        try {
          await run();
          d.close();
        } catch (e) {
          d.append(node("p", e.message, "error"));
          b.disabled = false;
        }
      },
      "primary",
    );
    d.append(
      b,
      button("חזרה", () => d.close()),
    );
    d.onclose = () => {
      d.remove();
      parent?.querySelector("button")?.focus();
    };
    this.shadowRoot.append(d);
    d.showModal();
  }
  async act(action, data, context, { close = true, refresh = true, quiet = false } = {}) {
    if (!this.canWrite()) throw new Error("אין הרשאה לביצוע פעולה.");
    if (this._writing) throw new Error("פעולה אחרת עדיין מתבצעת.");
    this._writing = true;
    const entry = this._entry.entry_id;
    try {
      const result = await this._hass.callWS({
        type: "arbox/panel/action",
        entry_id: entry,
        action,
        studio_id: context.studio_id,
        data,
      });
      const response = result.data ?? result;
      if (response.needs_confirm) {
        const flag =
          response.confirm_kind === "unmatched_rule" ? "confirm_unmatched" : response.confirm_kind === "vacation"
            ? "ignore_vacation"
            : "confirm_over_quota";
        this.confirm(response.conflict, () =>
          this.act(action, { ...data, [flag]: true }, context, { close, refresh, quiet }),
        );
        return response;
      }
      if (response.ok === false || (action === "google_calendar_sync" && response.error))
        throw new Error(response.error || "הפעולה לא הושלמה.");
      if (close) { this._dialog?.close(); this.closeInline(); }
      if(!quiet)this.toast(action === "google_calendar_sync" ? "הסנכרון עם Google הושלם" : response.quota_note || "השינוי נשמר");
      if (refresh) { await this._loading; await this.load(); }
      return response;
    } catch (error) {
      let detail = error.message;
      try {
        detail = JSON.parse(detail);
      } catch {}
      const message =
        typeof detail === "string"
          ? detail
          : detail?.message ||
            JSON.stringify(detail) ||
            "לא התקבל אישור מהשרת. בדקו את מצב האימון לפני ניסיון נוסף.";
      if (message.includes("late_cancel_required")) {
        this.confirm(
          "תנאי הביטול השתנו: זהו כעת ביטול מאוחר שעלול להיחשב כניסה במנוי. לבטל בכל זאת?",
          () =>
            this.act(action, { ...data, late_cancel: true }, context, {
              close, refresh, quiet,
            }),
        );
        return;
      }
      this.toast(message);
      throw error;
    } finally {
      this._writing = false;
    }
  }
  async cancelSession(s, getReason, context) {
    if (!this.canWrite() || this._cancelPreparing || this._writing) return;
    this._cancelPreparing = true;
    const entry = this._entry.entry_id;
    try {
      const reason = getReason();
      const result = await this.read('cancellation_preview', {schedule_id:s.schedule_id, studio_id:context.studio_id});
      if (entry !== this._entry.entry_id || context.studio_id !== this.context().studio_id ||
          result.context?.studio_id !== context.studio_id) throw new Error('החיבור השתנה. פתחו את האימון מחדש');
      const preview = globalThis.ArboxCancellation.validate(result.data, s, context.studio_id);
      this.confirm(globalThis.ArboxCancellation.message(s, preview), () => this.act('cancel', {
        schedule_id:s.schedule_id, booking_id:preview.booking_id,
        late_cancel:preview.late_cancel, ...reason,
      }, context));
    } catch (error) { this.toast(error.message); }
    finally { this._cancelPreparing = false; }
  }
  inviteFriendButton(s) {
    if(!this.canWrite() || !s.date || s.date < this.studioNow().slice(0,10) || s.booking_option === 'past' || s.status === 'cancelled_studio')return null;
    const entry=this._entry.entry_id, studio=this.context().studio_id;
    return button('הזמנת חבר',()=>{
      if(entry !== this._entry.entry_id || studio !== this.context().studio_id || !this.canWrite())return;
      this._nativeFeatures?.close();
      this._nativeFeatures=globalThis.ArboxNative.mount({document,mount:this.shadowRoot,
        getStudio:()=>this.context().studio_id,canWrite:()=>entry === this._entry.entry_id && this.canWrite(),
        request:(path,target,options)=>this.nativeRequest(path,target,options)});
      return this._nativeFeatures.openInvite(s);
    },'invite-friend-button');
  }
  standbyPolicyButton(s) {
    const entry = this._entry.entry_id, studio = this.context().studio_id;
    return button('אישור מקום בהמתנה', () => {
      if (entry !== this._entry.entry_id || studio !== this.context().studio_id) return;
      this._standbyPolicy?.close();
      this._standbyPolicy = globalThis.ArboxNative.openStandbyPolicy({document, mount: this.shadowRoot, session: s,
        getStudio: () => this.context().studio_id,
        canWrite: () => entry === this._entry.entry_id && this.canWrite(),
        request: (path, target, options) => this.nativeRequest(path, target, options), toast: text => this.toast(text)});
    }, 'standby-policy-button');
  }
  async nativeRequest(path, studio, options = {}) {
    const entry = this._entry.entry_id;
    if (studio !== this.context().studio_id) throw Error('הסטודיו השתנה. פתחו את החלון מחדש');
    const url = new URL(path, 'http://arbox.invalid');
    if (url.pathname === '/api/calendar/location') {
      const result = options.method === 'PUT'
        ? await this.act('calendar_location_save',JSON.parse(options.body),this.context(),{close:false,refresh:false,quiet:true})
        : (await this.read('calendar_location',{studio_id:studio})).data;
      if(entry!==this._entry.entry_id||studio!==this.context().studio_id||result.studio_id!==studio)throw Error('החיבור השתנה. פתחו מחדש');
      return result;
    }
    const invitation=url.pathname.match(/^\/api\/schedule\/(\d+)\/friend-invites$/);
    if(invitation) {
      const result=options.method === 'POST'
        ? await this.act('friend_invite',{schedule_id:Number(invitation[1]),...JSON.parse(options.body)},this.context(),{close:false,refresh:false,quiet:true})
        : (await this.read('friend_invite_options',{studio_id:studio,schedule_id:Number(invitation[1])})).data;
      if(entry !== this._entry.entry_id || studio !== this.context().studio_id || result.studio_id !== studio)throw Error('החיבור השתנה. פתחו את החלון מחדש');
      return result;
    }
    const classPolicy = url.pathname.match(/^\/api\/schedule\/(\d+)\/standby-policy$/);
    if (classPolicy) {
      if (options.method === 'PUT')
        return this.act('class_standby_policy_save', {schedule_id: Number(classPolicy[1]), ...JSON.parse(options.body)}, this.context(), {close: false});
      const result = await this.read('class_standby_policy', {studio_id: studio, schedule_id: Number(classPolicy[1])});
      if (entry !== this._entry.entry_id || studio !== this.context().studio_id || result.context?.studio_id !== studio)
        throw Error('החיבור השתנה. פתחו את החלון מחדש');
      return result.data;
    }
    if (url.pathname === '/api/diagnostics' && !options.method) {
      const result = await this.read('diagnostics', {studio_id:studio});
      if (entry !== this._entry.entry_id || studio !== this.context().studio_id || result.context?.studio_id !== studio) throw Error('החיבור השתנה. פתחו את החלון מחדש');
      return result.data;
    }
    if (url.pathname === '/api/community/friends/preferences' && options.method === 'PUT')
      return this.act('friend_preferences',JSON.parse(options.body),this.context(),{close:false});
    const nickname = url.pathname.match(/^\/api\/community\/friends\/(\d+)\/nickname$/);
    if (nickname && options.method === 'PUT') {
      const result = await this.act('friend_nickname',{user_id:Number(nickname[1]),...JSON.parse(options.body)},this.context(),{close:false,refresh:false});
      if (entry !== this._entry.entry_id || studio !== this.context().studio_id || result.studio_id !== studio)
        throw Error('החיבור השתנה. פתחו את החלון מחדש');
      return result;
    }
    if (url.pathname === '/api/standby-policy') {
      if (options.method === 'PUT')
        return this.act('standby_policy_save', JSON.parse(options.body), this.context(), {close: false});
      const result = await this.read('community_standby_policy', {studio_id: studio});
      if (entry !== this._entry.entry_id || studio !== this.context().studio_id || result.context?.studio_id !== studio)
        throw Error('החיבור השתנה. פתחו את החלון מחדש');
      return result.data;
    }
    if (url.pathname === '/api/community/receipts/policy' && options.method === 'PUT')
      return this.act('receipt_policy', JSON.parse(options.body), this.context(), {close:false});
    if (options.method === 'DELETE' && /^\/api\/community\/receipts(\/\d+)?$/.test(url.pathname)) {
      const id = url.pathname.match(/\/(\d+)$/);
      return this.act(id ? 'receipt_delete' : 'receipt_clear', id ? {receipt_id:Number(id[1])} : {}, this.context(), {close:false});
    }
    if (options.method === 'POST') {
      if (url.pathname === '/api/community/receipts/refresh')
        return this.act('receipt_refresh', {}, this.context(), {close:false});
      if (url.pathname === '/api/community/receipts/source')
        return this.act('receipt_source', JSON.parse(options.body), this.context(), {close:false});
      if (url.pathname === '/api/community/receipts')
        return this.act('receipt_save', JSON.parse(options.body), this.context(), {close:false});
      if (url.pathname === '/api/community/shop/refresh')
        return this.act('shop_refresh', {}, this.context(), {close:false});
      if (url.pathname === '/api/community/shop/checkout/check')
        return this.act('shop_checkout_check', JSON.parse(options.body), this.context(), {close:false});
      if (url.pathname === '/api/community/shop/checkout/dismiss')
        return this.act('shop_checkout_dismiss', JSON.parse(options.body), this.context(), {close:false});
      const checkout = url.pathname.match(/^\/api\/community\/shop\/(\d+)\/checkout$/);
      if (checkout)
        return this.act('shop_checkout', {product_id:Number(checkout[1])}, this.context(), {close:false});
      const friend = url.pathname.match(/^\/api\/community\/friends\/(\d+)$/);
      if (!friend) throw Error('פעולה לא נתמכת');
      return this.act('friend_action', {user_id: Number(friend[1]), ...JSON.parse(options.body)}, this.context(), {close: false});
    }
    const registration = url.pathname.match(/^\/api\/schedule\/(\d+)\/registration-options$/);
    const community = url.pathname.match(/^\/api\/community\/(friends|notifications|shop|receipts)$/);
    const product = url.pathname.match(/^\/api\/community\/shop\/(\d+)$/);
    const receipt = url.pathname.match(/^\/api\/community\/receipts\/(\d+)$/);
    if (!registration && !community && !product && !receipt) throw Error('בקשה לא נתמכת');
    const result = await this.read(registration ? 'registration_options' : product ? 'community_shop_detail' : receipt ? 'community_receipt_file' : 'community_' + community[1], {
      studio_id: studio, ...(registration ? {schedule_id: Number(registration[1])} : {}),
      ...(product ? {product_id: Number(product[1])} : {}),
      ...(receipt ? {receipt_id: Number(receipt[1])} : {}),
      ...(url.searchParams.has('query') ? {query: url.searchParams.get('query')} : {}),
    });
    if (entry !== this._entry.entry_id || studio !== this.context().studio_id || result.context?.studio_id !== studio)
      throw Error('החיבור השתנה. פתחו את החלון מחדש');
    return result.data;
  }
  async registerSession(s, payload, context) {
    if (!this.canWrite() || this._registrationPreparing || this._writing) return;
    this._registrationPreparing = true;
    const entry = this._entry.entry_id;
    try {
      const choice = await globalThis.ArboxNative.chooseRegistration({document, mount: this.shadowRoot,
        session: s, studio: context.studio_id, getStudio: () => this.context().studio_id,
        request: (path, studio) => this.nativeRequest(path, studio)});
      if (!choice || entry !== this._entry.entry_id || context.studio_id !== this.context().studio_id) return;
      const free = choice.kind === 'single_class';
      this.confirm(`${s.category_name || 'שיעור'} · ${fmtDate(s.date)} ${s.start_time}\n` +
        (free ? 'הרשמה ב־0 ₪ ללא ניקוב מהמנוי?' : 'להירשם באמצעות המנוי שנבחר?'),
        () => this.act(free ? 'single_class' : 'book', free ? {schedule_id: s.schedule_id, token: choice.token} : payload(), context));
    } catch (error) { this.toast(error.message); }
    finally { this._registrationPreparing = false; }
  }
  actionButton(label, action, data, context) {
    const b = button(
      label,
      async () => {
        b.disabled = true;
        try {
          await this.act(
            action,
            typeof data === "function" ? data() : data,
            context,
          );
        } catch {
        } finally {
          b.disabled = !this.canWrite();
        }
      },
      "primary",
    );
    return b;
  }
  input(parent, label, name, type = "text", value = "") {
    const wrap = node("label", label, "field");
    const input = node("input");
    input.name = name;
    input.type = type;
    input.value = value ?? "";
    wrap.append(input);
    parent.append(wrap);
    return input;
  }
  reasons(parent) {
    const select = node("select");
    select.name = "reason_code";
    for (const [k, v] of Object.entries(REASONS))
      select.append(new Option(v, k));
    const label = node("label", "סיבת ההיעדרות / הביטול", "field");
    label.append(select);
    parent.append(label);
    const other = this.input(parent, "פירוט (לסיבה ״אחר״)", "reason_text");
    other.maxLength = 500;
    other.parentElement.hidden = true;
    select.onchange = () => {
      other.parentElement.hidden = select.value !== "other";
      other.required = select.value === "other";
    };
    return () => ({
      reason_code: select.value,
      reason_text: other.value.trim() || null,
    });
  }
  openSession(s, inlineHost = null) {
    if (inlineHost) {
      if (inlineHost.childElementCount) return;
      this.closeInline();
    }
    const body = inlineHost ? node('section', null, 'mine-inline') : this.dialog(s.category_name || "פרטי האימון"),
      context = { ...this.context() };
    if (!inlineHost && s.status !== 'cancelled_studio') body.append(this.attendeesButton(s));
    if (inlineHost) {
      body.append(button('סגירה', () => {this.closeInline(); this.render();}));
      inlineHost.append(body); this.keepInline(body);
    }
    if (!inlineHost) body.append(
      node(
        "p",
        [
          fmtDate(s.date),
          `${s.start_time || ""}–${s.end_time || ""}`,
          s.coach_name,
        ]
          .filter(Boolean)
          .join(" · "),
        "detail-meta",
      ),
      node("span", sessionStatus(s)[0], "badge"),
      node("p", s.category_bio || "הסטודיו לא הוסיף תיאור לשיעור הזה."),
    );
    if (s.status === 'cancelled_studio') {
      body.append(node('p', s.reason_text || 'האימון הוסר מהלוח על ידי הסטודיו'));
      body.append(node('p', 'אין צורך בפעולה. האוטומציות למועדים הבאים ממשיכות כרגיל.'));
      return;
    }
    const planning = s.planning || this._data.summary?.quota?.plan_states?.[String(s.schedule_id)];
    const past =
      this._tab === "journal" ||
      s.booking_option === "past" ||
      `${s.date}T${s.end_time || s.start_time}` < this.studioNow();
    if (past && planning?.state !== 'uncertain') {
      const saved =
        (this._data.journal?.entries || []).find(
          (r) => r.schedule_id === s.schedule_id,
        ) || s;
      body.append(node("p", STATUS[s.status] || "סטטוס הגעה לא ידוע"));
      const ratings = {
        positive: "מעולה 🤩",
        neutral: "בסדר 🙂",
        negative: "פחות 😕",
        not_applicable: "ללא דירוג",
      };
      if (saved.class_feedback)
        body.append(
          node(
            "p",
            `השיעור: ${ratings[saved.class_feedback] || saved.class_feedback}`,
          ),
        );
      if (saved.coach_feedback)
        body.append(
          node(
            "p",
            `המאמן/ת: ${ratings[saved.coach_feedback] || saved.coach_feedback}`,
          ),
        );
      if (s.reason_code)
        body.append(
          node(
            "p",
            `סיבה: ${s.reason_code === "other" ? s.reason_text : REASONS[s.reason_code] || s.reason_code}`,
          ),
        );
      if (saved.notes) body.append(node("blockquote", saved.notes));
      for (const e of saved.exercises || [])
        body.append(
          node(
            "p",
            [
              e.name,
              e.sets != null ? `${e.sets} סטים` : "",
              e.reps != null ? `${e.reps} חזרות` : "",
              e.weight != null ? `${e.weight} ק״ג` : "",
              e.duration_seconds != null ? `${e.duration_seconds} שניות` : "",
              e.attempts != null ? `${e.attempts} ניסיונות` : "",
              e.distance != null ? `${e.distance} מ׳` : "",
              e.notes,
            ]
              .filter(Boolean)
              .join(" · "),
          ),
        );
      if (this.canWrite()) {
        body.append(
          button(
            hasFeedback(saved) ? "עריכת המשוב" : "מילוי משוב",
            () => this.openJournal({ ...s, ...saved }),
            "primary",
          ),
        );
        const getReason = this.reasons(body);
        body.append(
          this.actionButton(
            "הגעתי",
            "attendance",
            { schedule_id: s.schedule_id, status: "attended" },
            context,
          ),
          this.actionButton(
            "לא הגעתי",
            "attendance",
            () => ({
              schedule_id: s.schedule_id,
              status: "missed",
              ...getReason(),
            }),
            context,
          ),
        );
      }
      return;
    }
    if (!inlineHost) body.append(
      node(
        "p",
        `${s.registered ?? "—"} / ${s.max_users ?? "—"} רשומים${s.free > 0 ? ` · ${s.free} מקומות פנויים` : ""}`,
      ),
      node("p", s.registration_note || ""),
    );
    if (s.user_booked == null) body.append(this.standbyPolicyButton(s));
    const invite=this.inviteFriendButton(s);if(invite)body.append(invite);
    if (!this.canWrite()) {
      body.append(node("p", "החשבון שלך מוגדר לצפייה בלבד.", "muted"));
      return;
    }
    if (planning) {
      const label = this._data.summary?.memberships?.find(m => m.id === planning.membership_user_id)?.plan;
      body.append(node("p", [planning.reason, label].filter(Boolean).join(" · "), ["ready", "free_pending"].includes(planning.state) ? "muted" : "warning"));
      if (planning.state === 'session_changed') {
        body.append(node('p', 'התכנון מושהה · נדרש אישור מחדש', 'warning'),
          button('אישור האימון המעודכן', () => this.confirm(`${planning.reason}\n\nלהשאיר את התכנון לאימון המעודכן?`,
            () => this.act('planning_confirm_change', {schedule_id:s.schedule_id, expected_token:planning.token}, context))),
          this.actionButton('ביטול התכנון הזה', s.planning_source === 'autobook' && !s.watched ? 'skip' : 'unwatch', {schedule_id:s.schedule_id}, context));
        return;
      }
      if (planning.state === 'uncertain') {
        body.append(node('p', 'זהו בירור של ניסיון הרשמה קודם. אין צורך באישור מנוי נוסף.', 'muted'),
          button('בדיקת מצב ההזמנה', () => this.act('planning_reconcile', {schedule_id:s.schedule_id}, context)),
          button('בדקתי בארבוקס: שחרור הבירור', () => this.confirm((s.automation_skipped ? 'לשחרר את הבירור? הדילוג החד־פעמי יישמר.' : 'לשחרר את הבירור ולחדש את התכנון?') + ' יש לאשר רק אחרי שבדקתם בארבוקס שאין הרשמה או המתנה לאימון.',
            () => this.act('planning_reconcile', {schedule_id:s.schedule_id, confirm_not_booked:true}, context))));
        if (s.planning_source === 'autobook' || s.autobook_match) body.append(this.actionButton(s.automation_skipped ? 'החזרת המועד' : 'דלג על האימון הזה בלבד', s.automation_skipped ? 'restore' : 'skip', {schedule_id:s.schedule_id}, context));
        return;
      }
    }
    let strategy;
    if (s.user_booked == null && s.user_in_standby == null) {
      strategy = node('select'); strategy.setAttribute('aria-label', 'מסלול הרשמה לשיעור הזה');
      strategy.append(new Option('המנוי הרגיל', 'membership'), new Option('שיעור בודד ב־0 ₪ בלבד — ללא ניקוב', 'free_service'));
      const watched = this._data.watchlist?.watchlist?.find(w => w.schedule_id === s.schedule_id && !w.result);
      strategy.value = watched?.booking_strategy || s.planning?.booking_strategy || 'membership';
      const wrap = node('label', 'מסלול הרשמה לשיעור הזה', 'field'); wrap.append(strategy); body.append(wrap,
        node('p', 'מסלול 0 ₪ יאומת מול הסטודיו לפני הרשמה ואינו עובר למנוי או להמתנה באמצעותו.', 'muted'));
      if (s.watched || s.planning_source === 'autobook') body.append(this.actionButton('שמירת מסלול לשיעור הזה', 'watch', () => ({schedule_id:s.schedule_id,
        booking_strategy:strategy.value, membership_user_id:strategy.value === 'free_service' ? null : watched?.membership_user_id || null,
        allow_standby:strategy.value !== 'free_service' && !!watched?.allow_standby, ignore_vacation:!!watched?.ignore_vacation}), context));
    }
    let membership;
    const members = (this._data.summary?.memberships || []).filter(
      (m) =>
        m.active !== false &&
        (!m.start || m.start <= s.date) &&
        (!m.end || m.end >= s.date),
    );
    const planned = s.watched || s.planning_source === 'autobook' || s.autobook_match;
    if (planned && s.planning?.booking_strategy !== 'free_service' && !s.automation_skipped && s.user_booked == null && s.user_in_standby == null) {
      const entry = this._entry.entry_id;
      const current = () => body.isConnected && entry === this._entry.entry_id && context.studio_id === this.context().studio_id && this.canWrite();
      const request = async (action, data) => {
        if (!current()) throw new Error('החיבור השתנה. פתחו את האימון מחדש');
        const result = await this._hass.callWS({type:'arbox/panel/action', entry_id:entry,
          action, studio_id:context.studio_id, data:{schedule_id:s.schedule_id, ...data}});
        if (!current()) throw new Error('החיבור השתנה. פתחו את האימון מחדש');
        return result.data ?? result;
      };
      body.append(membershipChoice({
        load: () => request('planning_membership_options', {refresh:true}),
        save: data => request('planning_membership_assign', data),
        isCurrent: current,
        onInventory: inventory => { if (this._data.summary) this._data.summary.memberships = inventory; },
        onSaved: async () => { this.toast('המנוי עודכן לאימון הזה'); this._dialog?.close(); this.closeInline(); await this.load(); },
      }));
      if (inlineHost) return;
    } else if (members.length && s.user_booked == null && s.user_in_standby == null && !planned) {
      const wrap = node("label", "באיזה מנוי להשתמש?", "field");
      membership = node("select");
      membership.append(new Option("בחירה אוטומטית של המערכת", ""));
      for (const m of members)
        membership.append(new Option(m.plan || String(m.id), String(m.id)));
      const watched = this._data.watchlist?.watchlist?.find(w => w.schedule_id === s.schedule_id && !w.result);
      membership.value = watched?.membership_user_id == null ? '' : String(watched.membership_user_id);
      wrap.append(membership);
      body.append(wrap);
      if (s.watched) body.append(this.actionButton('עדכון המנוי לאימון', 'watch_membership', () => ({schedule_id:s.schedule_id, membership_user_id: membership.value ? Number(membership.value) : null}), context));
    }
    const payload = () => ({
      schedule_id: s.schedule_id,
      membership_user_id: membership?.value ? Number(membership.value) : null,
    });
    if (s.user_booked != null || s.user_in_standby != null) {
      const getReason = this.reasons(body);
      body.append(
        button(
          s.user_booked != null ? "ביטול הרשמה" : "יציאה מההמתנה",
          () => this.cancelSession(s, getReason, context),
          "danger",
        ),
      );
    } else if (s.watched)
      body.append(
        this.actionButton(
          "ביטול התזמון",
          "unwatch",
          { schedule_id: s.schedule_id },
          context,
        ),
      );
    else if (s.automation_skipped)
      body.append(
        this.actionButton(
          "החזרת האימון לאוטומציה",
          "restore",
          { schedule_id: s.schedule_id },
          context,
        ),
      );
    else {
      if (s.planning_source === "autobook" || s.autobook_match)
        body.append(
          this.actionButton(
            "דלג על האימון הזה בלבד",
            "skip",
            { schedule_id: s.schedule_id },
            context,
          ),
        );
      if (!s.blocked) {
        if (s.registration_open && s.booking_option === "insertScheduleUser")
          body.append(
            button("הרשמה לאימון", () => this.registerSession(s, payload, context), "primary"),
          );
        else if (s.registration_open && s.booking_option === "insertStandby")
          body.append(
            this.actionButton("כניסה להמתנה", "standby", payload, context),
          );
        else if (!s.registration_open) {
          const allow = node("label", null, "check");
          const cb = node("input");
          cb.type = "checkbox";
          allow.append(
            cb,
            document.createTextNode("אפשר להצטרף להמתנה כשהאימון מלא"),
          );
          body.append(
            allow,
            this.actionButton(
              "תזמון הרשמה עם פתיחת החלון",
              "watch",
              () => ({ ...payload(), booking_strategy:strategy?.value || 'membership', membership_user_id:strategy?.value === 'free_service' ? null : payload().membership_user_id, allow_standby:strategy?.value !== 'free_service' && cb.checked }),
              context,
            ),
          );
        }
      }
    }
    body.append(
      button("יצירת כלל קבוע מהאימון", () =>
        this.ruleEditor({
          name: s.category_name,
          categories: [s.category_name],
          coaches: s.coach_name ? [s.coach_name] : [],
          weekdays: [(new Date(`${s.date}T12:00:00`).getDay() + 6) % 7],
          time_from: s.start_time,
          time_to: s.start_time,
          mode: "autobook",
          enabled: true,
        }),
      ),
    );
  }
  async openJournal(row) {
    if (!this.canWrite()) {
      this.openSession(row);
      return;
    }
    const body = this.dialog("משוב על האימון"),
      context = { ...this.context() },
      entry = this._entry.entry_id;
    const root = node("div", null, "feedback-root");
    const shadow = root.attachShadow({ mode: "open" });
    const css = node("link");
    css.rel = "stylesheet";
    css.href = new URL("./feedback.css?v=3.1.0", import.meta.url).href;
    const content = node("div");
    content.dir = "rtl";
    content.innerHTML = feedbackTemplate;
    shadow.append(css, content);
    body.append(root);
    await mountFeedback(content, async (method, feedback) => {
      if (method === "GET") {
        const journal = this._data.journal || (await this.read("journal")).data;
        return {
          session: row,
          saved: row,
          level: "full",
          catalogue: journal.catalogue || [],
          metric_labels: journal.metric_labels || {},
          demo: false,
        };
      }
      if (entry !== this._entry.entry_id)
        throw new Error("החשבון השתנה. פתחו את המשוב מחדש.");
      return this.act(
        "journal_save",
        { schedule_id: row.schedule_id, ...feedback },
        context,
        { close: false },
      );
    });
  }
  rulePayload(r) {
    return Object.fromEntries(
      [
        "id",
        "name",
        "enabled",
        "coaches",
        "categories",
        "weekdays",
        "time_from",
        "time_to",
        "mode",
        "booking_strategy",
        "recurrence_weeks",
        "recurrence_anchor",
      ]
        .filter((k) => r[k] !== undefined)
        .map((k) => [k, r[k]]),
    );
  }
  ruleEditor(rule = {}) {
    const body = this.dialog(rule.id ? "עריכת כלל" : "כלל חדש"),
      context = { ...this.context() },
      form = node("form");
    const name = this.input(form, "שם הכלל", "name", "text", rule.name);
    name.required = true;
    name.maxLength = 160;
    const mode = node("select");
    mode.name = "mode";
    mode.append(
      new Option("הרשמה אוטומטית", "autobook"),
      new Option("התראה בלבד", "notify"),
    );
    mode.value = rule.mode || "notify";
    const ml = node("label", "מה יקרה כשמתפנה מקום?", "field");
    ml.append(mode);
    form.append(ml);
    const strategy = node('select'); strategy.name = 'booking_strategy';
    strategy.append(new Option('המנוי הרגיל', 'membership'), new Option('שיעור בודד ב־0 ₪ בלבד — ללא ניקוב', 'free_service'));
    strategy.value = rule.booking_strategy || 'membership';
    const sl = node('label', 'מסלול הרשמה בהזמנה אוטומטית', 'field'); sl.append(strategy); form.append(sl,
      node('p', 'במסלול 0 ₪ נבדוק הצעה ומחיר לפני הרשמה. כשאין הצעה חינמית או שהשיעור מלא, נמתין ונודיע. אין מעבר למנוי רגיל או לרכישה בתשלום.', 'muted'));
    const selected = {};
    for (const [key, label] of [
      ["categories", "שיעורים"],
      ["coaches", "מאמנים"],
    ]) {
      const field = node("fieldset");
      field.append(node("legend", `${label} · ללא בחירה = הכול`));
      const available = [
        ...new Set([
          ...(this._data.facets?.[key] || []).map((x) =>
            typeof x === "string" ? x : x.name,
          ),
          ...(rule[key] || []),
        ]),
      ].filter(Boolean);
      selected[key] = available.map(value=>({value,checked:(rule[key]||[]).includes(value)}));
      field.append(filterPicker({label,key,values:this._data.facets?.[key]||available,selected:rule[key]||[],change:values=>{selected[key]=values.map(value=>({value,checked:true}));}}));
      if (!available.length) {
        const input = this.input(field, "שמות מופרדים בפסיק", key);
        selected[key] = input;
      }
      form.append(field);
    }
    const days = node("fieldset");
    days.append(node("legend", "ימים · ללא בחירה = כל השבוע"));
    const checks = [];
    for (const [d, label] of [
      [6, "ראשון"],
      [0, "שני"],
      [1, "שלישי"],
      [2, "רביעי"],
      [3, "חמישי"],
      [4, "שישי"],
      [5, "שבת"],
    ]) {
      const cb = node("input");
      cb.type = "checkbox";
      cb.value = String(d);
      cb.checked = (rule.weekdays || []).includes(d);
      checks.push(cb);
      const l = node("label", null, "check");
      l.append(cb, document.createTextNode(label));
      days.append(l);
    }
    form.append(days);
    const from = this.input(form, "משעה", "time_from", "time", rule.time_from),
      to = this.input(form, "עד שעה", "time_to", "time", rule.time_to);
    const cadence = this.input(form, "מצופה לפחות פעם בכל כמה שבועות?", "recurrence_weeks", "number", rule.recurrence_weeks || 1);
    cadence.min = 1; cadence.max = 8; cadence.required = true;
    const anchor = this.input(form, "שבוע התחלה לספירה", "recurrence_anchor", "date", rule.recurrence_anchor || rule.monitor?.anchor || "");
    form.append(node("p", "המחזוריות משמשת לאיתור אימונים חסרים ואינה משנה את תנאי ההרשמה. לכיבוי או לשמירה כטיוטה, בטלו את הסימון הבא.", "muted"));
    const enabled = node("input");
    enabled.type = "checkbox";
    enabled.checked = rule.enabled ?? true;
    const label = node("label", null, "check");
    label.append(enabled, document.createTextNode("הכלל פעיל"));
    form.append(label);
    const save = node("button", "שמירת הכלל", "primary");
    save.type = "submit";
    form.append(save);
    form.onsubmit = async (e) => {
      e.preventDefault();
      save.disabled = true;
      try {
        await this.act(
          "rule_save",
          {
            id: rule.id || null,
            name: name.value.trim(),
            mode: mode.value,
            booking_strategy: strategy.value,
            recurrence_weeks: Number(cadence.value),
            recurrence_anchor: anchor.value || null,
            enabled: enabled.checked,
            categories: Array.isArray(selected.categories)
              ? selected.categories.filter((x) => x.checked).map((x) => x.value)
              : selected.categories.value
                  .split(",")
                  .map((x) => x.trim())
                  .filter(Boolean),
            coaches: Array.isArray(selected.coaches)
              ? selected.coaches.filter((x) => x.checked).map((x) => x.value)
              : selected.coaches.value
                  .split(",")
                  .map((x) => x.trim())
                  .filter(Boolean),
            weekdays: checks
              .filter((x) => x.checked)
              .map((x) => Number(x.value)),
            time_from: from.value || null,
            time_to: to.value || null,
          },
          context,
        );
      } catch {
      } finally {
        save.disabled = false;
      }
    };
    body.append(form);
  }
  vacationEditor(v = {}) {
    const body = this.dialog(v.id ? "עריכת חופשה" : "חופשה חדשה"),
      context = { ...this.context() },
      form = node("form");
    const from = this.input(
        form,
        "מיום",
        "date_from",
        "date",
        v.date_from || this._date,
      ),
      to = this.input(
        form,
        "עד יום",
        "date_to",
        "date",
        v.date_to || this._date,
      );
    from.required = to.required = true;
    const checks = {};
    for (const [key, title] of [
      ["block_autobook", "השהיית הרשמות אוטומטיות"],
      ["block_notify", "השהיית התראות"],
    ]) {
      const cb = node("input");
      cb.type = "checkbox";
      cb.checked = v[key] ?? true;
      checks[key] = cb;
      const label = node("label", null, "check");
      label.append(cb, document.createTextNode(title));
      form.append(label);
    }
    const save = node("button", "שמירת החופשה", "primary");
    save.type = "submit";
    form.append(save);
    form.onsubmit = async (e) => {
      e.preventDefault();
      if (to.value < from.value) {
        to.setCustomValidity("תאריך הסיום צריך להיות אחרי ההתחלה");
        to.reportValidity();
        return;
      }
      to.setCustomValidity("");
      save.disabled = true;
      try {
        await this.act(
          "vacation_save",
          {
            id: v.id || null,
            date_from: from.value,
            date_to: to.value,
            block_notify: checks.block_notify.checked,
            block_autobook: checks.block_autobook.checked,
          },
          context,
        );
      } catch {
      } finally {
        save.disabled = false;
      }
    };
    to.oninput = () => to.setCustomValidity("");
    body.append(form);
  }
}
if (!customElements.get("arbox-app-panel"))
  customElements.define("arbox-app-panel", ArboxAppPanel);
