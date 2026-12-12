# Moveom waitlist and notification verification

Inspected Moveom 7.2.0 on 11 December 2026. The installed Hermes bundle hash
and inventory are recorded in [the parity investigation](moveom-parity.md).
REA statically analyzed five extracted, never-executed decompiler functions:
Evidence `ev_d94aca0a023d432781e2a72c0710b8830e72a64bdff187e1500b8fe7113efe93`.
All five excerpts parsed. This graph does not prove server behavior. Contracts
were checked against the Hermes disassembly and authenticated read-only responses.

## Observed contracts

* Joining uses `scheduleStandBy/insert` with `schedule_id`,
  `membership_user_id` and `extras.spot`. A waitlist entry is distinct from
  an approved `user_booked` receipt.
* Native function 40746 finds the current user in `schedule_stand_by`.
  `standby_state == 2` with `time_to_approval` enables an approval countdown.
  State 0 with no deadline is ordinary waiting.
* Function 40792 accepts an allocated offer with
  `{schedule_stand_by_id, schedule_id, response: true}`. Function 31496
  posts it to `scheduleStandby/approvalResponse` and explicitly handles
  `approval time expired`.
* Functions 34511/34512 distinguish acceptance and rejection in feed cards.
  A pending offer must not be announced as a booking.
* `messagesCenter` includes personal `boxMessage` reminders absent from
  `user/feed.boxMessage`. Ignoring that inbox kind loses real notifications.
  Its `feeds_deleted_at` removes a home-feed card, not the inbox notification;
  personal reminders can already carry that timestamp when created.

No place was freed artificially, no other participant was modified and no
approval or booking was submitted during this investigation.

## Companion behavior

* While a future waitlist entry exists, refresh its actual class dates once
  per minute, including classes outside the old 48-hour horizon. Detect an
  actual transition to a booking and refresh membership capacity.
* Arbox owns queue order and automatic promotion. Companion does not book
  around the queue. Settings → Studio → “כשמתפנה מקום בהמתנה” chooses
  notification only (the default), automatic acceptance at any time, or
  automatic acceptance only when at least X hours remain until class. The
  preference is separate for each account, studio and location; changing the
  account cannot silently inherit automatic acceptance.
* Each class occurrence can inherit that studio default or override it with
  its own mode and cutoff. Class settings are available in the schedule and
  My classes. An explicit choice remains independent of later studio changes;
  restoring inheritance follows the current default. A rescheduled or otherwise
  changed occurrence with an override falls back to notification only until
  reviewed, and saving requires the current occurrence identity.
* Accept only an allocated offer for the current member and exact waitlist
  entry with a valid future approval deadline. Re-read the class and recheck
  the policy and cutoff immediately before submission. The HTTP transport
  checks the cutoff again after initializing its session and never retries
  this write or refreshes authentication during it.
* Claim each allocation durably before its acceptance attempt. An uncertain
  result is never blindly submitted again, including after restart. Only a
  valid upstream booking receipt announces registration; normal sync can
  reconcile an uncertain outcome. Calendar sync updates the existing event.
* The selected cutoff controls Companion's response to an approval request.
  It cannot prevent studios from promoting directly without asking the member
  for confirmation. Those promotions still produce a booking notice.
* Approval notifications have one consumer using the `standby` channel kind.
  The general inbox bridge excludes that action to avoid duplicate alerts.
* Studio messages and the inbox are checked every five minutes. Personal
  studio reminders now participate. A separate first seed for this newly
  covered group prevents historical inbox flooding.
* An account-bound native-event receipt is inserted atomically before sending.
  Manual forwarding, feed/inbox polling, concurrent calls and restarts share
  its identity. Uncertain delivery is retained rather than blindly repeated.
  Discord's durable queue still owns safe retries.
* A keyed, studio-bound endpoint can forward an existing message after
  verifying it again. It cannot accept arbitrary message text or replay the
  entire inbox. The source date is displayed.

## Validation limits

Synthetic tests cover actual promotion, pending approval, upstream failure,
concurrent consumers, overlapping inbox/feed/manual paths, account isolation,
uncertain delivery and a store restart. Policy tests cover the inclusive hour
cutoff, a cutoff crossed during network I/O, DST, expired or changed offers,
wrong members and studios, concurrent acceptance, uncertain write results,
account isolation and the final transport deadline check. They do not establish a natural live
promotion before a place becomes available.

Polling is not an Expo push subscription. The one-minute waitlist and calendar
cadences are nominal; network failures can delay them. Provider acceptance does
not prove a phone displayed a push. The live delivery check reads the actual
Discord message back and counts records; it does not fake an Arbox promotion.


## Personal offer messages and durable completion (1.70.2)

Moveom can also represent an allocated waitlist offer as a personal `boxMessage` push. Its English template names the class, class date/time and approval deadline; its action alone does not identify it as `standbyEntranceApproval`. Correlation requires the current recipient and studio, one exact occurrence, a matching freshly verified native allocation or retained allocation evidence, the same displayed deadline, and a compatible creation instant. Unknown templates or ambiguous identities retain the original notification path. An inbox message alone never authorizes acceptance.

Both source identities reserve the same delivery before transport. Shared receipts include the original provider attempt, including uncertain outcomes; aliases never turn an unknown attempt into a new send. Allocation evidence survives restarts and expiry so a late inbox copy is not another offer. Automatic approval continues through the existing fresh-read, policy, occurrence and transport-deadline gates.

A prior queue join remains in the append-only lifecycle until confirmed booking, explicit cancellation, or the occurrence starts. This closes a gap where another sync or an intermediate response consumed the instantaneous waiting-to-booked transition. The first upgrade reconciles already-confirmed registrations without replaying historical notifications. Diagnostic state reflects a current confirmed booking rather than retaining a superseded expired-offer state. Observation timestamps do not establish when the member clicked in Moveom.
