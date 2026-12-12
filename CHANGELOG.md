# Changelog

This file describes user-facing changes. Published artifacts and generated commit
lists are available in [GitHub Releases](https://github.com/roeidalm/arbox-companion/releases).

## 1.71.0

- Open cards and the studio shop directly from My Workouts in the website and HA. Show the account's card balance, active status and validity dates separately from products for sale; missing balances and expiry dates stay unknown. Search products by name or their returned class eligibility and filter cards, plans or products.
- Prepare a studio/account-bound purchase handoff with freshly verified product terms and a membership inventory snapshot. Complete payment in the official studio website, then check that a new membership of the exact product type appeared in Arbox. Pending flows survive closed dialogs, browser restarts and server restarts for 48 hours.
- An existing card, a changed balance, a same-name product or returning from the payment page never counts as a newly added card. Inventory verification is separate from the studio's payment receipt and class registration. No card details or paid purchase request pass through Companion. Integration 3.11.0 adds the same flow with action permissions.

## 1.70.2

- Correlate a verified native waitlist offer with the personal `boxMessage` push that describes the same class and approval deadline. Feed, inbox and manual forwarding share a durable receipt; the first delivery attempt wins in either order. Unrecognized messages retain their normal forwarding behavior.
- Keep following an observed queue entry through an intermediate response with no queue or booking. Confirmed registrations discovered by another sync are recorded once, close the pending diagnostic state, and receive one completion notice. Existing registrations are reconciled silently on upgrade.
- Diagnostics resolve shared Discord receipts and show a confirmed booking instead of an old expired-offer state. No notification, clock or policy can replace the fresh native allocation and receipt required for an automatic acceptance. Integration 3.10.2 includes the updated diagnostic labels.

## 1.70.1

- Show the member's actual waitlist position in Home Assistant class cards/details/calendar, website status labels and the shared diagnostic screen. Unknown positions remain unknown; no queue rank is inferred from availability. Integration 3.10.1 refreshes the affected frontend assets. Keep a selected free-registration intent marked as planned in the HA calendar while its offer awaits verification.

## 1.70.0

- Opt into a zero-price single-class booking strategy for recurring rules or individual scheduled classes. Revalidate the exact studio, occurrence, service offer, price and registration window before writing. Never substitute a membership, paid purchase or membership waitlist. Individual pins take priority over recurring rules; conflicting rule strategies pause for review.
- Reserve no membership entries for a selected free strategy, while clearly labelling it as awaiting offer verification. Only a verified booking receipt records zero entry cost. Persist uncertain writes to prevent repeated purchases across ticks, restarts and the manual booking path.
- Preview each occurrence's saved and draft waitlist policy against the server clock, studio timezone and inclusive hours threshold. Inheritance and immediate automatic approval remain explicit choices; drafts do not change the active policy.
- Add read-only diagnostics for the latest waitlist poll, failures, per-class decisions, active channels, source deduplication and linked Discord provider receipts. Queued, unconfirmed and provider-confirmed messages are distinguished. Opening diagnostics never books or resends.
- Integration 3.10.0 includes both interfaces and fixed permission-checked API routes. Preserve existing booking strategies, studio/class acceptance policies and notification channel settings.

## 1.69.2

- Release a stuck registration hold only after both the class and attempt are at least a day old, two scoped calendar reads explicitly show no booking or waitlist, and fresh membership histories show no registration or late charge. Keep incomplete, changed or conflicting evidence unresolved.
- Recheck interrupted attempts on the existing five-minute read-only cycle. Record the verified resolution, close only the old occurrence and retain a terminal marker so it cannot be retried automatically. Future plans regain the released capacity without changing membership limits or confirmed usage.
- Report an automatically verified resolution correctly from the existing registration-check action, without asking for an additional manual confirmation or sending a new push notification.

## 1.69.1

- Keep Home Assistant's studio, shop, inbox and waitlist dialogs open during background polling, preserving unsaved mode and hour choices. Close them when the account, studio, view or action permission changes.
- Integration 3.9.1 refreshes the panel module URL so existing browsers load the updated frontend. Bootstrap HA before validation imports in the test harness for compatibility with HA 2026.12.

## 1.69.0

- Set waitlist approval separately for each class occurrence from the schedule or My classes, with an explicit option to follow the studio default. Class choices override the default, and returning to inheritance follows later studio changes.
- Scope occurrence choices to the member, studio and location. Recheck the effective policy before accepting. Changed class details pause automatic acceptance until the current occurrence is reviewed, and stale editors cannot save over rescheduled classes.
- Home Assistant integration 3.9.0 includes the same occurrence selector and existing read/action permissions.

## 1.68.0

- Choose per account and studio whether a waitlist offer requires a manual response, is always accepted automatically, or is accepted only when at least the selected number of hours remain before class. The default is notification only.
- Recheck the allocated offer, exact member, approval deadline and class start before accepting. Enforce the cutoff again at the HTTP transport and reserve each write durably before submission, so uncertain responses and restarts never cause blind retries.
- Send one offer notice through the enabled channels when manual approval is needed. Confirm a booking only from an upstream booking receipt; the existing calendar sync then updates the same event.
- Home Assistant integration 3.8.0 includes the same studio-specific choice with existing view/action permissions. Studio-controlled promotions that do not ask for approval remain outside this setting.

## 1.65.5

- Update Python to 3.15 and refresh the fully hashed server and test dependencies, including FastAPI, Uvicorn, aiohttp and timezone data. Resolve test dependencies against the runtime lock so validation uses the shipped versions.
- Make builds reject stale input pins and dependency versions without compatible binary wheels. Remove bundled installers independently of the Python minor version.
- Teach Renovate to regenerate both dependency locks within the single grouped update PR instead of changing only the input requirements.

## 1.65.4

- Check cancellation conditions before the single confirmation in the website and Home Assistant. Include the late-entry warning there, carry the approved booking ID to the write, and reject changed booking identities or a newly crossed cancellation deadline.
- Recognize Arbox's verified late-cancellation refusal from `checkLateCancel` as a late window instead of a server outage. Unrelated failures still block cancellation.
- Persist authenticated cancellation intent before upstream I/O, scoped to the studio and exact booking. When sync later observes that cancellation, retain the supplied reason without asking who cancelled again; intent alone never proves cancellation or a fee.
- Home Assistant integration 3.6.3 adds the same one-confirmation flow. Existing HA installations require the HACS update to display it.

## 1.65.3

- Start recurring-rule monitoring at the validated anchor week instead of reporting missing classes before a new rule begins. Keep vacation exclusions and detection of later schedule gaps intact.
- Let workout membership confirmations survive inventory refreshes when eligibility and usage limits are unchanged. Compare normalized permission and limit terms rather than timestamps or raw evidence, while rechecking current membership validity and remaining capacity before saving.
- Ask users to reopen membership choices issued before this fix, and explain when actual eligibility or usage limits have changed. The existing shared website, Home Assistant and notification flows retain explicit category confirmation and one-use actions.

## 1.65.2

- Restore “Ignore studio” separately from removal. Ignored studios remain visible in grey with a cancel-ignore action; removal hides them from the picker and still requires confirmation.
- Persist monitoring and removal independently. Both stop background work and pending registration jobs, while restoring a previously ignored studio keeps monitoring paused until explicitly resumed.
- Preserve existing ignored preferences, history, memberships and bookings. Require an active replacement before ignoring the default studio.

## 1.65.1

- Place studio management at the top of Settings › Studio so removal and restoration controls are visible before connection and membership details.

## 1.65.0

- Keep connected studios without active memberships visible as disabled entries in the website studio picker, with an availability explanation.
- Add confirmed studio removal and explicit restoration in Settings, with a replacement picker when removing the default. Keep at least one active studio; preserve history, upstream memberships and existing bookings.
- Stop background work and pending opening jobs for removed studios, preserve temporary selection when removing another studio, and roll back failed identity validation. Preferences no longer trigger registration preflights.

## 1.64.5

- Label confirmed studio cancellations as "בוטל על ידי הסטודיו" in the Google Calendar event title, so the cancellation source is visible without opening the event.

## 1.64.4

- Distinguish a removed studio class from a missing personal registration using two scoped, nonempty day reads and fresh membership history. Ambiguous responses and confirmed late fees remain unresolved rather than being treated as free cancellations.
- Close the cancelled occurrence, obsolete prompts and quota commitments; preserve recurring rules and all other dates. Reconcile recent unresolved cancellations after upgrade.
- Show studio cancellations in web/HA history and Google Calendar without attendance actions or calendar reminders. Send one informational studio notice instead of asking whether the user cancelled.
- Update the Home Assistant integration to 3.6.2.

## 1.64.3

- Enlarge attendee profile photos on click in the website and Home Assistant; dismiss outside the photo or with Escape while keeping the roster open.
- Update the Home Assistant integration to 3.6.1.

## 1.64.2

- Add the attendee list and profile photos to the Home Assistant panel in Mine, the schedule and workout details; update the integration to 3.6.0.
- Share the roster component with the standalone app and route on-demand reads through HA permissions with explicit workout and studio checks. Close and clear the list on account changes, disconnection or revoked access.

## 1.64.0

- Show Arbox profile photos beside names in the on-demand attendee list in Mine and the schedule, with initials when a photo is missing or fails to load.
- Load photos only from Arbox’s image account without sending the page referrer; preserve studio roster visibility rules and discard the list on close.

## 1.63.0

- Remove occupancy learning, waiting thresholds and per-workout timing overrides from settings, Mine, automations and scheduling. Automatic and pinned workouts register when booking opens, subject to the existing eligibility checks.
- Stop the background sampler and remove its historical samples, observation windows, decisions and run records across studios on upgrade. Bookings, automations, planned workouts and the personal journal remain intact.

## 1.62.0

- Open the workout's registered members from the existing schedule count or the new “נרשמים” action in Mine; use a dialog on desktop and a bottom sheet on phones.
- Fetch names only on demand through the selected studio's connection, respect roster visibility settings, and discard names when the dialog closes. Empty, hidden and unavailable lists have distinct messages.

## 1.61.2

- Share the existing Google Calendar connection and preferences across the account's studios without reconnecting or duplicating existing events; reconcile each studio independently.
- Open fresh or restored pages at the default studio while preserving manual studio switching during the current visit.

## 1.61.1

- Open and reload the schedule at today in the studio timezone while retaining day, week or month mode.
- Keep the actual day as the calendar anchor when switching from weekly to daily view; omit a fixed date from today’s URL and preserve deliberate in-page history navigation.

## 1.61.0

- Connect additional branded Arbox apps from the existing Studio settings and add verified studios to the existing selector.
- Keep independent credentials per connection and route membership, schedule and booking calls to the verified studio owner.
- Run background automation for all enabled studios while preserving the selected panel and default membership.
- Bind notification actions and deferred jobs to their original studio; isolate cached metadata and deduplication state.

## 1.60.5

- Make explicit membership refresh bypass the daily permission cache while retaining click debouncing.
- Clear stale category denials when fresh studio permissions explicitly include the category ID; preserve restrictions on failed reads.

## 1.60.4

- Preserve independent shop category evidence when another class is rejected; use exact category IDs when supplied.
- Check unresolved categories individually and retain successful early checks alongside known categories.
- Show explicit Arbox category denials separately from missing verification.

## 1.60.3

- Learn membership eligibility from confirmed upstream bookings with matching membership, studio and category IDs, even when shop names are outdated.
- Preserve explicit restrictions, membership revision checks and quota limits.

## 1.60.2

- Combine recurring-rule warnings and unused-entry reminders with the nightly digest, using its notification routing.
- Summarize each rule once with its nearest affected period; keep all periods in the app and suppress repeats for continuing incidents.
- Acknowledge reminders only after successful combined delivery.

## 1.60.1

- Resolve repeated shop class names when every same-name category is listed, preserving explicit denials and quota limits.
- Explain unresolved membership category mapping in paused-registration messages.

## 1.60.0

Validate recurring automation expectations and simplify attendance feedback.

- Validate enabled automation and nightly monitoring rules against published future classes; support drafts and explicit overrides.
- Monitor anchored weekly or multiweek expectations before the nightly report, respecting closed studio days, vacations and acknowledged exceptions.
- Add optional remaining-entry reminders with configurable lead time and inclusive threshold, accounting for planned usage.
- Combine attendance with post-workout feedback and add a did-not-attend option.
- Update the Home Assistant integration to 3.5.4.
## 1.59.1

- Simplify system activity on mobile: one current-status summary, optional connection details, and warnings/errors shown first.
- Browse weeks and months with a compact period selector and arrows; open date selection only to jump to another period or choose a custom range.
- Collapse event details and source filters, with clear empty states and access to all routine activity.

## 1.59.0

- Filter system activity by day, week, month, all history, or a custom date range; navigate periods and load older entries without losing filters.
- Restore Discord connection status after gateway resume. Separate current delivery health from historical errors and record delivery receipts per destination.
- Report persistent bot disconnects, delivery failures, stale synchronization, and failed scheduler jobs through another enabled system-alert channel; deduplicate incidents and report recovery.
- Add optional per-message destinations under advanced notification settings. Empty destinations inherit the primary target; optional copies retain it. Preserve routing in delayed delivery and Discord retries.
- Add warning/error test actions that use the actual system-event filters and routing. Keep receipt confirmation distinct from phone notification display.

## 1.58.5

- Collapse routine registration and learning explanations on workout and automation cards; keep fast-fill warnings and active waiting visible, with full details available on demand.

## 1.58.4

- Keep Discord cancellation reason choices in the original message, remove redundant ephemeral acknowledgements, and preserve the workout and chosen reason in the final confirmation.

## 1.58.3

- Refresh cached calendar/history interface assets and keep notification history links open across initial navigation.

## 1.58.2

- Bind cancellation explanation callbacks and saves to the active studio as well as the original cancellation cycle.

## 1.58.1 — External cancellation reconciliation

- Import Arbox late cancellations into the existing training history and charge ledger without duplicate usage; preserve cancellation reasons across syncs.
- Detect vanished future bookings as unresolved changes, retain evidence and block automatic rebooking while uncertain.
- Notify with confirmation/reason and investigation buttons; reuse the existing reason choices and support editing in history.
- Show cancelled Google events in red, free and without reminders, including corrections for the previous 30 days. Discovery time is never presented as the cancellation time.

## 1.58.0

- Show registration mode, occupancy-learning evidence and fast-fill recommendations directly in My Classes, automation cards and the automation editor.
- Preview guidance before pinning a class and save an optional immediate-registration preference with the pin. Allow scoped immediate/default choices inline, without enabling global waiting.
- Link directly to relevant learning histories, distinguish unavailable data from missing history, and show actual planning/booking status ahead of recommendations.

## 1.57.2

- Stop observing an opening once the class is seen full; persist that stop across restarts while continuing to observe other classes.
- Show the stop reason and evidence-based fast-fill warnings, comparing the observed occupancy-threshold-to-full margin with the sampling/response interval. Recommend immediate booking without changing policies automatically.

## 1.57.1

- Give learning its own configurable 1–120 minute window, defaulting to 30 minutes, independently of the ten-minute waiting timeout.
- Randomize observation scheduling between 20 and 40 seconds and collect a closing observation after the window.
- Preserve every observation without automatic age deletion, snapshot each opening's policy, and show occupancy percentages and threshold/timeout simulations separately from actual waiting releases. Incomplete history is labeled explicitly.

## 1.57.0

- Add optional registration learning: observe occupancy every 30 seconds during the first ten minutes after opening, with persisted history and explicit coverage gaps. Broad learning observes the active studio; otherwise only planned targets are sampled.
- Add a separate, disabled-by-default occupancy waiting policy, inherited by scheduled sessions and automations, with configurable threshold, timeout and scoped overrides. Existing immediate booking remains the default.
- Show learning controls and per-class observations in Settings → Registration and learning. Recommend collecting two weeks of observations before enabling waiting.

## 1.56.2

- Render calendar notification captions using Discord formatting instead of showing Telegram HTML tags.

## 1.56.1

- Keep the other workout buttons available after acting on one workout in a Discord digest.

## 1.56.0

- Add a Discord bot connection inside the existing server, with native action buttons, text-entry dialogs and message updates using the shared booking/planning handlers.
- Restrict interactions to the configured user, server and channel, validate signed buttons, and show bot connection status. Keep webhook-only notifications available.

## 1.55.1

- Add ordered broadcast spacing: deliver to every selected channel at a configurable interval, independently of whether a previous copy was answered. Preserve unanswered-only escalation as a separate option.

## 1.55.0

- Add optional Discord webhook notifications with per-event selection, secret-file support, persistent delivery records and bounded retries.
- Allow reordering Telegram, Home Assistant and Discord with drag-and-drop or accessible move buttons. Preserve existing broadcast/escalation preferences and try the next channel immediately if the first fails.
- Discord notifications link to the application; Telegram/HA action callbacks remain unchanged.

## 1.54.17

- Use the full Arbox Companion name in application headers, browser titles, home-screen metadata, feedback, notifications and Home Assistant/HACS branding. References to the upstream Arbox service remain unchanged.

## 1.54.15

- Adopt the Arbox summit logo across the web app, feedback, read-only viewer, browser tabs and home-screen icons.
- Bundle local Home Assistant brand assets and update the Arbox panel header (integration 3.5.2).

## 1.54.14

- Add a generic read-only API and viewer for dashboards: sessions, memberships,
  planning, calendar, history, feedback ratings and sanitized event metadata.
- Provide a separate revocable read credential, pagination and freshness metadata.
  Read projections do not refresh upstream services or write planning state.
- Include integration documentation and a Homepage example.

## 1.54.13

- Add a local Google Calendar privacy information page and link it from setup,
  including accurate retention and disconnect behavior. Clarify the required
  Branding fields shown by Google without changing reverse-proxy access rules.

## 1.54.12

- Simplify personal Google setup into six compact steps with project-aware links,
  exact callback copying, remembered progress, and automatic project detection
  from saved credentials or uploaded JSON. Clarify which Google approvals remain
  manual and distinguish temporary Testing from permanent Production setup.

## 1.54.11

- Make Google Production setup explicit in the calendar wizard, explain the
  seven-day Testing expiry, and link existing connections to their project
  audience settings without replacing credentials or calendars.

## 1.54.10

- Refresh cached frontend assets so existing browsers load the new address and
  Google callback settings immediately.

## 1.54.9

- Preserve membership history after confirmed bookings and immediately reconcile
  balances. Retry pending verification and notify persistent or urgent failures
  without treating a temporary sync gap as a membership eligibility problem.
- Configure separate internal and external server addresses. Notification links
  prefer the external address while Home Assistant keeps its internal API URL.
- Migrate the Google OAuth callback without replacing the existing calendar,
  events, or credentials, and provide a reconnect action to verify the new URL.

## 1.54.8

- Home Assistant integration 3.5.1 removes the one-tap Cancel next class button
  and cleans up its existing entity on integration setup. Cancellation remains
  available through explicit class selection and the existing cancellation flow.

## 1.54.7

- Home Assistant integration 3.5.0 adds Google Calendar status, last sync and
  errors to Overview, with a permitted sync action and link to website settings.
- Expose a Google Calendar status sensor and sync button for HA dashboards and
  automations. Connection setup and calendar preferences stay on the website.

## 1.54.6

- Save the current calendar preferences before manual sync. Show unsaved changes,
  progress and completion beside the action buttons.

## 1.54.5

- Choose reminder amounts in minutes, hours or days in Google Calendar settings,
  with readable reminder labels and automatic conversion.

## 1.54.4

- Show the actual Google calendar event palette as accessible color swatches,
  including all 24 default colors and custom label names. Use Google event labels
  for syncing these colors, preserving existing event identities and preferences.

## 1.54.3

- Include the original class description, attendance counts and waiting-list
  notice in synced Google events, using the same content as calendar files.
  Existing future events receive the missing description on the next sync.
- Verify that changing a status color patches existing events without duplicates.

## 1.54.2

- Return from Google OAuth to the validated browser origin, preserving sign-in
  when setup starts on a local hostname alias. Offer an explicit Google link if
  automatic browser navigation does not complete.

## 1.54.1

- Put manual calendar settings first and align Google Calendar setup with the
  existing settings cards. Collapse the optional wizard and preview, shorten
  instructions, and use a single-column layout with touch-friendly controls on phones.

## 1.54.0

- Add optional Google Calendar sync with an in-app setup wizard and OAuth JSON
  upload. Each Arbox account/studio can connect its own dedicated calendar.
- Customize colors, availability and up to five reminders for scheduled,
  automated, booked, waiting-list and review events; booked events default to
  60- and 30-minute reminders. Existing manual calendar exports remain available.
- Reconcile future events with deterministic inserts, ownership checks, safe
  retries and cancellation/replanning support. Pause or disconnect preserves
  existing events. OAuth secrets remain in private server storage.

## 1.53.5

- Clear an older class-type denial when refreshed Arbox membership details
  explicitly allow that exact, uniquely identified class type. Failed reads,
  omitted or ambiguous class lists and unrelated denials retain their safeguards;
  quota and workout-date validity checks still apply.

## 1.53.4

- Reuse established membership/class eligibility across weeks and restarts without
  age-based expiry or repeated early booking attempts.
- Invalidate eligibility on changed membership details or explicit upstream denial;
  preserve the daily workout review and final identity, validity and quota checks.
- Preserve established class eligibility when refreshed metadata omits its class
  list; an explicit new list still replaces the previous one.

## 1.53.3

- Accept a complete timing-only early-registration refusal for the checked
  membership revision and class type. Reuse cached checks for seven days;
  preserve explicit denials, dates, quota and final booking checks.
- Review existing plans when refreshing memberships and keep other confirmed
  class types in the quota calculation before any early attempt.
- Keep the fallback confirmation beside the selected membership on narrow
  screens, with explicit native checkbox styling and refreshed asset versions.
- Update dependency locks to include the merged uvicorn 0.53.0 and tzdata 2026.4 updates.

## 1.53.2

- Choose a membership for an automatic occurrence directly in My, on desktop,
  mobile and HA panel 3.4.2. Preserve the recurring rule and allow restoring
  automatic membership selection for the occurrence.
- Refresh inventory and evidence when opening the picker, with an explicit
  Refresh memberships button there and in Studio so new cards can be selected.
- Require explicit class-type confirmation when Arbox omits eligibility. Keep
  denial, quota and history checks; report missing eligibility rather than full
  capacity when an unverified extra card has available entries.
- Disable memberships outside the workout date's validity and re-read inventory
  before saving. Bind confirmations to the account, studio, workout and current
  membership revision, with one-use actions and no automatic write retry.

## 1.53.1

- Keep original workout details for planned occurrences. Pause on changes to
  class type, coach or time, including automatic occurrences that stop matching
  their rule. Require fresh, scoped confirmation before resuming; quota still applies.
- Review only My workouts once daily immediately before the nightly digest.
  Include changes in that message, with Telegram/HA confirmation or cancellation,
  and prevent duplicate daily sends across restarts. Background syncs remain quiet
  about changed workout details; a fresh check guards every booking/probe.
- Keep one HA daily notification even with many actions; full class actions remain
  in Telegram and the panel. Reject stale notification buttons after a replacement.
- Keep disappeared planned workouts visible for review. Preserve unknown booking
  outcomes and existing registrations. Initialize old pins from cached details.
- Add in-place confirmation to My and HA panel 3.4.1; install through HACS normally.
- Preserve detected changes, acceptance and cancellation in the existing workout
  history, including before/after details, reason and detection/decision time.
  Accepted plans show the new class name with the former name beside it in My.
  Cancellation removes the active plan without deleting history or consuming quota.

## 1.53.0

- Share colored, searchable multi-select filters across the calendar, My,
  journal and automation editor in the app and HA panel 3.4.0. Selected items
  stay first across searches; Everything clears the current filter group.
- Show compact workout/coach counts beside membership quotas on desktop,
  with an expandable summary row on phones. My workouts remain visible.
- Resolve planning notices directly in Telegram and HA: confirm ignoring a
  class type in the active studio, or choose a membership for one occurrence.
  Preserve booked workouts and recurring rules; recheck eligibility, quota,
  membership revision and studio before accepting each confirmation.
- Partial user confirmation allows only the selected class type when studio
  eligibility is unknown. Explicit studio restrictions and quota limits still
  take precedence. Do not probe a class type already confirmed by the user.
- Edit the source Telegram message and replace the HA notification by tag.
  Update the HA webhook relay/template as described in dashboard/README.md;
  existing callback forwarding remains compatible. Existing notices retain
  their old buttons; new actions appear on newly issued notices.

## 1.52.1

- Keep My workouts and actions visible; move membership editing to Studio.
  Include the free remainder in every quota track, and retain day/week/month
  calendar views with multi-select coach and class filters.

## 1.51.1

- Make planning notices easier to read: separate workout details, show the
  relevant monthly capacity, and offer one clear review action. Keep the footer
  short and preserve notification deduplication when upgrading.

## 1.51.0

- Match each planned workout to an eligible membership before reserving its
  capacity. Count bookings, pending pins and recurring occurrences together,
  deduplicate workouts and retain uncovered intentions for correction.
- Reconcile actual membership attribution from the owned-membership schedule
  history. Punch cards retain their lifetime allowance across month boundaries;
  recurring limits require explicit evidence or a manual definition.
- Add the shared membership policy editor to My in the app and HA panel 3.2.0.
  Show evidence, unresolved category names, missing quotas and paused plans.
  Update the server first, then HACS, and review membership definitions.
- Review newly discovered plans before registration opens, with bounded early
  attempts only for desired classes outside a verified closed window. Preserve
  ambiguous results across restarts and require reconciliation before retrying.
- Record missed-window decisions once, keep notification state across restarts,
  and include existing future plans in the nightly digest's same-day section.
- Remove only legacy automatic global category blocks identified in log evidence.
  New eligibility evidence is scoped to account, studio and membership instance.

## 1.48.1

- Arbox integration 2.9.0 includes the feedback form inside Home Assistant. The
  phone uses its existing authenticated HA connection; only HA contacts the
  private Arbox server. VPN and HTTPS reverse-proxy access are supported.
- Update the integration through HACS and restart HA before enabling
  Settings → Home Assistant → Open feedback inside Home Assistant. The default
  remains direct links for compatibility. HA 2024.8 or newer is required.
- Server and HA share the same form assets. Added HA transport/authentication
  and frontend tests to the release workflow.

## 1.47.1

- Expanded release history shows only notes not already visible in the summary.

## 1.47.0

- Workout feedback opens in one phone-friendly form from Telegram or Home Assistant.
  Rate the class and coach, optionally add notes and exercises, and save once to the
  workout journal. A rehearsal uses the same form without saving a workout.
- My classes includes projected automatic registrations. Skip a single occurrence
  or restore it without changing the recurring automation; quota planning respects
  the exception.
- A short “What's new” card introduces changes after upgrading. Reopen it in
  Settings → Advanced → What's new. Dismissal is remembered per browser and server
  origin, per installed version. Clearing browser storage or using another device
  shows it again; no server-wide acknowledgement hides news from other people.

## 1.46.0

- Added end-to-end workout feedback rehearsals for Telegram and Home Assistant,
  without adding demo workouts to the journal.

## Maintaining in-app release notes

The image contains `arbox-server/frontend/release-notes.json`. Keep `current.notes`
to three concise Hebrew user-facing items, describing what people can now do.
Each item has a `kind`: `added`, `changed`, `removed`, or `action` (requires user
action), plus `title` and `text`. Optional `href` and `link_label` point to one of
the supported application pages. Record detailed changes here as well.

No release number is invented in source: the card uses the immutable installed
version from `/api/health`, baked by the existing tag-triggered GitHub workflow.
`current.after` is the last published version before these changes; the current
summary only applies to a newer installed release. Local `dev` and `local-demo`
builds explicitly say that the changes are in development. Other unknown build
identifiers do not automatically show a release announcement.

Before preparing the next feature release, move the previously shipped current
notes into `releases` with their actual version, update `current.after`, and give
the new current block a new stable `id`. This keeps archived notes tied to their
real release. Do this for maintenance releases too, so old feature announcements
do not appear as newly added. The `id` also identifies a local development preview.
If a user skips versions, archived action-required and removal notices since their
last acknowledgement are prioritized in the three-item summary. The expandable
history always contains all available notes through the installed version.

Validation: `node --test arbox-server/tests/test_release_notes.cjs`. The normal
pytest release checks also validate the manifest. Build and publish releases only
through the existing GitHub tag workflow.
