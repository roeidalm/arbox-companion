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
  around the queue. Offers requiring confirmation direct the user to the
  studio app; automatic acceptance is not enabled.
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
uncertain delivery and a store restart. They do not establish a natural live
promotion before a place becomes available.

Polling is not an Expo push subscription. The one-minute waitlist and calendar
cadences are nominal; network failures can delay them. Provider acceptance does
not prove a phone displayed a push. The live delivery check reads the actual
Discord message back and counts records; it does not fake an Arbox promotion.
