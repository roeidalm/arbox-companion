# Running the server

Two compose files, no secrets in either. Pick one:

| file | when |
| --- | --- |
| `docker-compose.yml` | just the server — Portainer, a NAS, any Docker host |
| `docker-compose.homeassistant.yml` | Home Assistant in Docker on the same host, so it can reach the server by name |

## Portainer

Stacks → **Add stack** → **Web editor** → paste the file → Deploy.

Optionally set `TZ` and `ARBOX_PORT` under *Environment variables*; both have
defaults, so a stack with nothing filled in also works.

## Command line

```bash
docker compose up -d
```

## First run

Open `http://<host>:8177`. The setup page asks for three things:

- **whitelabel** — your studio's branded app name (the name on the app you
  normally book through). Plain `Arbox` if it is not rebranded.
- **email / password** — the same ones you use in that app.

They are written to the data volume with `0600` permissions and used only to
talk to Arbox. They are never in the compose file, the image, the environment
or the logs — which is why this file is safe to paste anywhere.

The page then hands you an API key. Keep it: the browser stores it, and Home
Assistant needs it.

## Upgrades

### Local feedback rehearsal with Podman

Use the existing published image as a dependency runtime and mount local code;
this does not build or publish a release. The simulator sends Telegram and HA
HTTP requests to local mock endpoints, while callbacks use the real handlers.
It requires no account credentials and keeps its data in temporary memory.

```bash
podman run -d --name arbox-journal-local \
  -p 127.0.0.1:8178:8000 --read-only --cap-drop=ALL \
  --security-opt=no-new-privileges \
  --tmpfs /tmp:rw,noexec,nosuid,size=32m \
  --tmpfs /data:rw,nosuid,mode=1777,size=32m \
  -v "$PWD/arbox-server:/work:ro" -w /work -e PYTHONPATH=/work \
  ghcr.io/roeidalm/arbox-server:1.45.0 python scripts/local_journal_demo.py
```

Run from the repository root. When using a non-default Podman machine, add
`--connection <machine-name>` immediately after `podman`.
Open `http://localhost:8178/dev`, then follow its Settings link and select
Tracking. The two test buttons deliver to the simulator page. This validates
the application flow, not actual phone delivery or the phone's layout.
Do not enter real credentials into the simulator. Restart the container after
Python changes; reload the browser after frontend changes.

### Release and managed Compose deployment

New release images are built only by `.github/workflows/release.yml`, triggered
by a new `v*` tag. Validate locally before creating that tag.

The deployed `openclaw-vm` stack is managed in `/root/apps/home-docker-stack`:

1. Update the image tag in `stacks/smart-home/arbox/docker-compose.yml` in that
   repository after the release workflow has published it.
2. Commit the desired state and run `./deploy.sh` from the stack repository root.
   It pulls Git with `--ff-only`, pulls images, and converges the root Compose
   project. Never deploy from the individual app directory or replace the
   container manually.
3. Verify `/api/health` reports the intended version and revision.

The script also installs repo-managed HA configuration and may restart HA if
that configuration changed. Check the pending stack changes before running it.
HACS integration updates remain managed by Home Assistant itself; do not copy
integration files into the running HA container.

`latest` moves on every release. To approve each one instead, pin a version
(`image: ghcr.io/roeidalm/arbox-server:1.32.1`) and, if you run Watchtower,
uncomment the label at the bottom of the file so it skips this container. The
server runs SQLite migrations on startup, which is the argument for pinning.

### Safe version before additional studio connections

The production baseline before 1.61.0 is **1.60.5**, commit
`4e576c99dad0e7a958f279b90eb3848d5a692b10`, retained by the annotated Git tag
`safe/pre-multi-connections-2026-10-07`. The consistent SQLite backup plus
settings, credentials and version metadata are stored on `openclaw-vm` in
`/root/backups/arbox/safe-v1.60.5-before-connections-2026-10-07` (root only).

For a code rollback, pin the managed stack image to
`ghcr.io/roeidalm/arbox-server:1.60.5`, commit it and run the stack deploy script.
Additional connections use their own credential files; the original login and
original studio metadata remain available to that version. Select the original
studio/default before rolling back. The new prompt column is additive.
Do not restore an old database for a routine code rollback: that would discard
new local decisions and history, and would not undo bookings already made in Arbox.

Additional connections are managed under **Settings → Studio**. Discovery
checks Arbox and saved app names; candidates are enabled explicitly. The nightly
connection check refreshes saved connections without enrolling new studios.

### Upgrading past 1.33.0 — one-time permission fix

From 1.33.0 the server runs as `nobody` (uid 65534) instead of root. A volume
created by an older version is owned by root, and the new container cannot
write to it. It does not limp along: it exits immediately with

```
PermissionError: [Errno 13] Permission denied: '/data/settings.json'
```

and, with `restart: unless-stopped`, keeps restarting into the same error.
Hand the data over once, with the container stopped:

```bash
docker run --rm -v arbox-data:/data alpine chown -R 65534:65534 /data
```

For a **bind mount** rather than a named volume, chown the host directory
instead — `chown -R 65534:65534 /your/path`. Fresh installs need neither: a
new volume inherits the ownership from the image.

Do it in this order — stop, chown, start — so the container never comes up
against data it cannot read.

## Studio address in calendar invitations

Settings → Studio → **כתובת לזימונים** sets a personal calendar address for
the selected studio. The same editor is available in the HA Studio tab. The
preview includes the studio name; leaving the field empty, or choosing reset,
restores the address supplied by Arbox. This changes calendar output only and
does not modify the studio, booking location or upstream profile.

The address applies to authenticated calendar exports, notification attachments,
Google Calendar links, managed Google events and HA calendar entities. Managed
Google events keep their existing IDs when their address changes. Files already
imported manually need to be downloaded again. Anonymous public class links
continue to use the studio's original address.

## Backup

Everything worth keeping is in the `arbox-data` volume: credentials, settings,
booking history, the event log.

```bash
docker run --rm -v arbox-data:/data -v "$PWD":/out alpine \
  tar czf /out/arbox-backup.tar.gz -C /data .
```

## What the container is allowed to do

Very little, and the compose files enforce it:

| | |
| --- | --- |
| user | `nobody` (65534) — never root |
| root filesystem | read-only; `/data` is the only writable path |
| capabilities | all dropped |
| privilege escalation | blocked (`no-new-privileges`) |
| installers | pip, setuptools and wheel removed from the image |

The server reads and writes its own data directory and talks to Arbox over
HTTPS. It has no reason to touch the operating system, so it cannot.

## Exposing it

The UI is protected by an API key, not a login page. Reach it over a VPN
(Tailscale, WireGuard) or behind a reverse proxy with its own auth — not by
forwarding the port from the internet.

## Notification health and destinations

System warnings and errors follow each channel's **System events** selection and
severity. The warning/error test buttons exercise these same filters; provider
acceptance does not prove that a phone displayed a push notification.

Under Notifications → Advanced, an optional destination can replace the primary
for each message type, or receive a copy alongside it. Blank or missing means the
primary destination. Discord bot destinations are channel IDs; webhook targets
are supported too. Buttons require the configured bot, guild and authorized user.
Telegram destinations are numeric chat IDs; HA destinations are webhook URLs.
Use a bot that already has access to the destination and test it after saving.
Webhook-only Discord destinations deliver links rather than interactive buttons.

The system log defaults to the current week (Sunday–Saturday, server timezone).
Date filters and source/severity filters apply to events and counts, while current
channel status remains independent of the selected historical period. Delivery
receipts begin when 1.59.0 is installed; earlier errors remain in the activity log.

Connection incidents have a two-minute grace period; confirmed delivery failures
are checked every 30 seconds. Alerts use other enabled System events channels,
bypassing delivery spacing. Incidents survive restarts, with at most one reminder
per six hours after a successful report and a separate recovery notice. Failed
reporting retries after five minutes and cannot recursively create alerts.
Old delivery failures leave the current failure indicator after 24 hours, but do
not generate a recovery notice without a successful delivery. Removed routes are
excluded from current status. The dashboard shows when all enabled channels fail.

The internal monitor also reports synchronization older than two hours and
scheduler failures/missed jobs. An external uptime service must monitor
`/api/health` to detect a complete host or process outage: a stopped server cannot
send its own alert. Keep that monitoring on a different host/transport.

## Recurring rule checks and unused entries

New and edited enabled rules are checked against a fresh studio schedule before
saving. No matching workout, an unavailable schedule, or a published gap in the
chosen cadence requires explicit confirmation; the rule can instead be saved as
a disabled draft. Existing rules remain enabled on upgrade and default to a
weekly expectation. The rule editor supports a fixed starting week and a period
of 1–8 weeks. Cadence means **at least one match per period**; it does not change
which matching workouts the booking rule can book.

Before the nightly digest, active booking and notification rules are checked
independently of schedule IDs, using a read-only upstream request covering up to
62 days. Published periods with no match are summarized once per rule in the combined nightly digest. Empty days inside that published horizon are exempt;
a completely empty response or the unpublished tail is unverified, not a closure.
If verification is still unavailable before the expected registration window
(known advance notice plus a day, at least eight days), an uncertainty alert is sent. Holidays do not need a separate calendar. Configured
vacations and explicit occurrence decisions are respected. Each incident is
acknowledged only after successful digest delivery, including across restarts.
Overlapping periods of the same continuing incident do not produce new pushes. The rule card can suppress a period's missing-workout check without
changing bookings or disabling the rule.

Notifications settings also offer an opt-in, studio-specific balance reminder:
lead time (1–60 days) and an inclusive free-entry threshold. Monthly memberships
use their calendar-month end (or earlier expiry); cards use their expiry. The
existing quota ledger subtracts reservations, waitlists and allocated plans once.
Only verified balances produce reminders. Delivery is included in the nightly digest and uses its channels, with one successful reminder per membership period; failed
sends retry on the next nightly run. This reminder never books a workout.
