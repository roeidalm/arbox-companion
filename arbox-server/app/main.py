"""Arbox server — FastAPI app wiring.

DATA_DIR (default /data) holds credentials.json, settings.json and arbox.db —
all runtime state, all outside any git worktree.
"""

from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from functools import wraps

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.events import EVENT_JOB_ERROR, EVENT_JOB_MISSED, EVENT_JOB_EXECUTED
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from fastapi import FastAPI
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from .api import router
from .native_features import router as native_features_router
from .browser_session import router as browser_session_router
from .invoice_sync import router as invoice_sync_router
from .google_calendar import GoogleCalendar
from .google_calendar_api import router as google_router, HideOAuthQuery
from .feedback_form import router as feedback_router
from .arbox_client import ArboxClient, ArboxError
from .notify import Notifier
from .notification_health import NotificationHealth
from .rules import RulesEngine
from .settings import Settings
from .store import Store
from .sync import Syncer
from .connections import Connections
from .studio_runtime import StudioRuntime

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
_LOGGER = logging.getLogger(__name__)

DATA_DIR = os.environ.get("DATA_DIR", "/data")
FRONTEND_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "frontend")


async def _startup_sync(store, syncer, rules_engine=None) -> None:
    """Window sync on boot, skipped when the last one is fresh (<30 min)."""
    if rules_engine:
        # seeds the studio-message dedupe list on the very first ever run
        try:
            await rules_engine.studio_messages_tick()
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Startup studio-message check failed: %s", err)
        try:
            await rules_engine.membership_check()
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Startup membership check failed: %s", err)
    fresh = False
    last = await store.get_meta("last_sync")
    if last:
        try:
            fresh = datetime.now() - datetime.fromisoformat(last) < timedelta(minutes=30)
        except ValueError:
            pass
    if fresh:
        _LOGGER.info("Startup sync skipped — last sync %s is fresh", last)
    else:
        try:
            await syncer.window_sync()
        except ArboxError as err:
            _LOGGER.error("Startup sync failed (will retry on schedule): %s", err)
            await store.log_event(
                "error", "sync", "סנכרון בעלייה נכשל", f"{err} · ננסה שוב בתזמון הבא")
    # Always re-arm, even when the sync was skipped: the one-shot grab jobs
    # live in the scheduler, which a restart empties. Returning early here
    # meant a deploy within 30 minutes of a sync left every pending grab
    # unarmed until the next half-hourly sweep — and a restart shortly
    # before an opening would miss it entirely, falling back to the 5-minute
    # tick, which for a class that fills in seconds is far too late.
    if rules_engine:
        await rules_engine.schedule_openings()
        # Establish attendance tracking immediately and catch a prompt that
        # became due while the container was restarting; do not wait for the
        # first one-minute scheduler interval.
        try:
            await rules_engine.attendance_tick()
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Startup attendance check failed: %s", err)
        try:
            await rules_engine.journal_tick()
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Startup journal check failed: %s", err)
        try:
            await rules_engine.friends_tick()
        except Exception as err:
            _LOGGER.warning("Startup friend check failed: %s", type(err).__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    os.makedirs(DATA_DIR, exist_ok=True)

    settings = Settings(DATA_DIR)
    # before anything reads a clock: the scheduler's triggers, every
    # datetime.now(), and SQLite's 'localtime' all follow the process TZ
    _LOGGER.info("Timezone: %s (now %s)", settings.apply_timezone(),
                 datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    store = Store(os.path.join(DATA_DIR, "arbox.db"))
    await store.open()
    await store.enable_studio_metadata()
    legacy_client = ArboxClient(DATA_DIR, whitelabel=os.environ.get("WHITELABEL", "Arbox"))
    client = Connections(DATA_DIR, legacy_client)
    client.active_box_id = lambda: store.active_box_id
    notifier = Notifier(settings)
    notifier.log_event = store.log_event
    notification_health = NotificationHealth(store, notifier)
    await notification_health.start()
    app.state.notification_health = notification_health
    await notifier.discord_delivery.start()
    syncer = Syncer(client, store, settings=settings)
    notifier.studio_context = lambda: (syncer.studio_name, syncer.studio_count)
    # Capture before Store detaches the coroutine and the runtime restores the
    # panel selection. Delivery must retain the originating studio's label.
    store.on_event = lambda *args: notifier.push_event(
        *args, studio=(syncer.studio_name, syncer.studio_count))
    rules_engine = RulesEngine(store, client, syncer, notifier)
    runtime = StudioRuntime(syncer, rules_engine, settings, store)
    rules_engine.studio_runtime = runtime

    def in_studios(function):
        @wraps(function)
        async def run():
            if not client.configured:
                return
            if not syncer.box_id:
                await syncer.ensure_identity()
            results = await runtime.run_all(function)
            expected = {row['id'] for row in await runtime._studios()}
            failed = expected - results.keys()
            if failed:
                # Healthy studios have already run; keep the scheduler's
                # existing health incident open for this failed operation.
                raise RuntimeError('Studio operation failed: ' + ', '.join(map(str, sorted(failed))))
            return results
        return run

    async def discover_connections():
        if client.configured:
            async with syncer.exclusive():
                await client.discover()
                await syncer.discover_studios()

    async def check_notification_health():
        # Health reads the selected studio's last_sync. Do not sample one of
        # the temporary scopes while another background job is running.
        async with syncer.exclusive():
            await notification_health.tick()
    syncer.on_standby_promoted = rules_engine.on_standby_promoted
    syncer.on_sync = rules_engine.review_plans

    app.state.settings = settings
    app.state.store = store
    app.state.client = client
    app.state.connections = client
    app.state.studio_runtime = runtime
    app.state.notifier = notifier
    app.state.syncer = syncer
    app.state.rules_engine = rules_engine
    google_calendar = GoogleCalendar(DATA_DIR, rules_engine)
    app.state.google_calendar = google_calendar

    # APScheduler's default misfire_grace_time is one second: a paused VM, a
    # redeploy, or a busy host at 20:00 discards the digest for that day
    # rather than running it late. An hour of grace is the difference between
    # "the message came a bit late" and "there was no message and no error".
    scheduler = AsyncIOScheduler(
        timezone=settings.timezone,
        job_defaults={"misfire_grace_time": 3600, "coalesce": True},
    )
    # Explicit ids on every cron job: _reschedule_cron matches by id, and
    # APScheduler's generated ids are uuid4 hex, which no name can match — a
    # timezone change used to move only the two jobs that had ids.
    scheduler.add_job(in_studios(syncer.window_sync), CronTrigger(hour="7,15"),
                      id="window_sync")
    scheduler.add_job(in_studios(syncer.nightly_roll), CronTrigger(hour=3, minute=5),
                      id="nightly_roll")
    scheduler.add_job(in_studios(syncer.near_term_sync), IntervalTrigger(minutes=30))
    scheduler.add_job(in_studios(syncer.mid_range_sync), IntervalTrigger(hours=2))
    scheduler.add_job(discover_connections, CronTrigger(hour=2, minute=50), id='connection_discovery')
    scheduler.add_job(
        in_studios(syncer.far_range_sync),
        CronTrigger(hour=(settings.digest_hour - 1) % 24, minute=30),
        id="far_range_sync",
    )
    scheduler.add_job(
        in_studios(rules_engine.membership_check),
        CronTrigger(hour=(settings.digest_hour - 1) % 24, minute=0),
        id="membership_check")
    scheduler.add_job(
        in_studios(rules_engine.nightly_digest),
        CronTrigger(hour=settings.digest_hour, minute=0),
        id="digest",  # rescheduled live by /api/settings when the hour changes
    )
    # Two minutes after the nightly message: on the first evening its future
    # registration section goes quiet, explain why. Existing-class reminders
    # may still have arrived at 20:00; on a vacation's last day this rides just
    # below them.
    scheduler.add_job(
        in_studios(rules_engine.vacation_announce_tick),
        CronTrigger(hour=settings.digest_hour, minute=2),
        id="vacation_announce",
    )
    scheduler.add_job(in_studios(rules_engine.refresh_pending_evidence), IntervalTrigger(minutes=5))
    scheduler.add_job(in_studios(rules_engine.autobook_tick), IntervalTrigger(minutes=5))
    # pinned classes: same 5-min safety net, plus exact-moment jobs below
    scheduler.add_job(in_studios(rules_engine.watchlist_tick), IntervalTrigger(minutes=5))
    # refresh the one-shot opening jobs as the window rolls forward
    scheduler.add_job(in_studios(rules_engine.schedule_openings), IntervalTrigger(minutes=30))
    # fast standby watch: no-ops instantly unless a waitlist spot is held
    scheduler.add_job(in_studios(rules_engine.standby_watch_tick), IntervalTrigger(minutes=1),
                      id="standby_watch")
    scheduler.add_job(in_studios(rules_engine.studio_messages_tick), IntervalTrigger(minutes=5),
                      id="studio_messages")
    scheduler.add_job(in_studios(rules_engine.upstream_notifications_tick), IntervalTrigger(minutes=5),
                      id="upstream_notifications")
    scheduler.add_job(in_studios(rules_engine.friends_tick), IntervalTrigger(minutes=3), id='friend_presence')
    scheduler.add_job(in_studios(rules_engine.invoice_tick), IntervalTrigger(minutes=5), id='invoice_sync')
    # no-ops instantly unless a pre-class reminder is configured
    scheduler.add_job(in_studios(rules_engine.class_reminder_tick), IntervalTrigger(minutes=5))
    # Local-only check: one-minute cadence makes the yes/no question land
    # within the five minutes before class without adding any Arbox traffic.
    scheduler.add_job(in_studios(rules_engine.attendance_tick), IntervalTrigger(minutes=1))
    # Post-class journal is opt-in and local-only; five minutes is precise
    # enough around the fixed 30-minute delay without extra Arbox traffic.
    scheduler.add_job(in_studios(rules_engine.journal_tick), IntervalTrigger(minutes=5))
    # no-ops instantly unless a late-cancel lead time is configured
    scheduler.add_job(in_studios(rules_engine.late_cancel_tick), IntervalTrigger(minutes=5))
    scheduler.add_job(in_studios(google_calendar.sync), IntervalTrigger(minutes=1), id="google_calendar")
    scheduler.add_job(check_notification_health, IntervalTrigger(seconds=30), id="notification_health")
    def report_job(event):
        if event.job_id == 'notification_health':
            return
        failed = event.code in (EVENT_JOB_ERROR, EVENT_JOB_MISSED)
        job = scheduler.get_job(event.job_id)
        name = job.name if job else event.job_id
        task = asyncio.create_task(notification_health.incident('job:' + name,
                                   failed, 'משימת רקע: ' + name))
        store._push_tasks.add(task)
        task.add_done_callback(store._push_tasks.discard)
    scheduler.add_listener(report_job, EVENT_JOB_ERROR | EVENT_JOB_MISSED | EVENT_JOB_EXECUTED)
    scheduler.start()
    app.state.scheduler = scheduler
    rules_engine.scheduler = scheduler

    notifier.start_telegram_poller()
    notifier.discord_bot.start()

    if client.configured:
        # in the background: the HTTP server (health, UI, HA) must not wait
        # on Arbox, and a restart right after a sync shouldn't re-pull at all
        async def startup():
            await syncer.ensure_identity()
            await runtime.run_all(_startup_sync, store, syncer, rules_engine)
        startup_sync = asyncio.create_task(startup())
    else:
        startup_sync = None
        _LOGGER.info("No credentials yet — waiting for /api/setup")

    yield

    if startup_sync:
        startup_sync.cancel()

    scheduler.shutdown(wait=False)
    await google_calendar.close()
    await notifier.close()
    await client.close()
    await store.close()


app = FastAPI(title="Arbox Companion", lifespan=lifespan)


@app.middleware("http")
async def _host_guard(request, call_next):
    """Refuse requests whose Host header is not this server.

    Without it, any page the user visits can rebind its own hostname to this
    server's address and read the open endpoints from inside the tailnet —
    the browser treats it as same-origin, so the VPN boundary the security
    model rests on does not apply.

    Deliberately permissive until base_url is set: it defaults to empty on a
    fresh install, and an allowlist built from it would lock the user out of
    their own setup page before they could fill it in.
    """
    configured = [request.app.state.settings.base_url, request.app.state.settings.external_url]
    if any(configured):
        from urllib.parse import urlsplit

        want = {(urlsplit(url).hostname or "").lower() for url in configured if url}
        host = (request.headers.get("host") or "").split(":")[0].lower()
        # Rebinding needs a name an attacker can put in public DNS, which
        # means a registrable domain — so anything with a dot is checked, and
        # everything else is let through:
        #   - an IP literal is not a name and resolves to itself
        #   - a single-label name ("arbox-server", "homeassistant") only
        #     exists on a local network. Home Assistant reaches this server by
        #     exactly such a name over the shared Docker network, so rejecting
        #     those would break the integration to stop an attack they cannot
        #     carry.
        allowed = want | {"localhost", ""}
        if host not in allowed and "." in host and not _is_ip(host):
            _LOGGER.warning("Rejected request for Host %r (expected %r)",
                            host, want)
            return PlainTextResponse("bad host", status_code=400)
    return await call_next(request)


def _is_ip(host: str) -> bool:
    import ipaddress

    try:
        ipaddress.ip_address(host.strip("[]"))
        return True
    except ValueError:
        return False


from .view_api import router as view_router, admin as view_admin
app.include_router(view_router)
app.include_router(view_admin)
app.include_router(router)
app.include_router(native_features_router)
app.include_router(browser_session_router)
app.include_router(invoice_sync_router)
app.include_router(google_router)
logging.getLogger("uvicorn.access").addFilter(HideOAuthQuery())


@app.middleware('http')
async def api_browser_boundary(request, call_next):
    response = await call_next(request)
    if request.url.path.startswith('/api/'):
        # A gateway's expired-session 401 must not look like rejection of the
        # owner's key. Private JSON also must not survive in shared caches.
        response.headers['X-Arbox-Response'] = '1'
        response.headers['Cache-Control'] = 'no-store'
    return response


@app.middleware("http")
async def google_privacy(request, call_next):
    response = await call_next(request)
    if request.url.path.startswith("/api/calendar/google/"):
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'"
    return response

app.include_router(feedback_router)


@app.middleware("http")
async def feedback_privacy(request, call_next):
    response = await call_next(request)
    if request.url.path == "/feedback" or request.url.path.startswith("/api/feedback"):
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'self'; base-uri 'none'; form-action 'self'"
    return response


@app.get("/feedback")
async def feedback_page():
    return FileResponse(os.path.join(FRONTEND_DIR, "feedback.html"))


@app.get("/")
async def index():
    return FileResponse(os.path.join(FRONTEND_DIR, "index.html"))


# Path-per-page so a refresh keeps you where you were; the SPA reads the path.
# Must stay in step with VIEW_PATHS in frontend/app.js — a view added there and
# not here loads fine by tab click and 404s on refresh.
SPA_PAGES = ("schedule", "mine", "automations", "journal", "system", "settings")


@app.get("/{page}")
async def page_route(page: str):
    if page == "favicon.ico":
        return FileResponse(os.path.join(FRONTEND_DIR, "brand", "favicon.ico"))
    if page == "view":
        return FileResponse(os.path.join(FRONTEND_DIR, "view.html"))
    if page in SPA_PAGES:
        return FileResponse(os.path.join(FRONTEND_DIR, "index.html"))
    from fastapi import HTTPException as _HTTPException
    raise _HTTPException(404, "not found")


app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")
