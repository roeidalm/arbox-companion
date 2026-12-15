# Moveom and Arbox Companion: investigation and implementation

Inspected 11 December 2026: installed Moveom **7.2.0**, build 7200000,
bundle `com.arboxapp.moveom`, Hermes bytecode version 96.
`main.jsbundle` SHA-256:
`8a5b07199dea3d072b5cf605e158528cf7f37c5531edd63d72dfe11891836880`.

REA inventoried the application without executing it. Inventory Evidence:
`ev_263c96fc590148e9b8193836d5971846b14e95b3ff208c72823e959b386ee1c8`.
This proves artifact inventory, not feature behavior. The feature contracts
below were recovered independently with hermes-dec 0.1.8 and checked against
the disassembly. No application implementation or account data is bundled here.

Authenticated read-only checks against the existing Companion connection and
public studio portals on the same date verified the response shapes described
below. GitHub access and portal inspection used the user's connected external
browser. Only redacted findings are recorded here.

## Single-class registration and zero-price Movement

The supplied screenshot shows an existing trial card alongside **שלם על Movement**,
described as a single purchase costing **0 ₪**. These are different registration
instruments. A zero purchase price does not make an existing card unlimited.

Observed static contracts:

* `getPayForSlotMembershipType`, function 34014: take service products from the
  class's `box_categories.membership_types` matching `location_box_fk` to the
  class location. Only an `insertScheduleUser` occurrence offers this branch.
* `isPayForSlotSelected`, function 34016: the selected product's type is `service`.
* `handlePayForSlot`, function 40805: positive-price services can enter payment
  checkout; a zero price takes the `payLater` branch.
* `payLater` / `onPurchaseData` / `insert`, functions 40808–40811 and 40799:
  one service product, quantity 1, `payment_object.payment_details = {}`,
  `payment_object.payLater = true`, and `boxes_id` go in `extras.purchaseData`;
  `extras.payForSlot = true`. The selected product id occupies
  `membership_user_id` in the final request to `scheduleUser/insert`
  (function 30877). It is not an existing membership-user instance id.

Implemented: an explicit manual choice in the web app and HA panel. The server
reads the exact class before offering and again before submitting; a short-lived,
single-use token binds account, studio, class identity and complete service offer.
Changed price, location, class, coach, offer or existing booking refuses the write.
Only a verified zero price is supported. An uncertain receipt reserves the
occurrence and prevents another submission, including after a new preview.

Confirmed free bookings remain workouts in the overview but do not consume a
card or create an unattributed charge. Their receipt survives a sync of that
same booking and is cleared when a different booking replaces it. This feature
does not automatically purchase free services for recurring automations.
The booking receipt also preserves zero entry cost for attendance and externally
reported late cancellations after the schedule stops returning its booking id.

Live check: Movement and Movement basics each offered a separate service product
at an explicit zero price. Acro by Joe offered positive-price services for some
classes; these remain unavailable for this zero-price registration branch.

## Friends

Observed: `search` is a POST with `{input}` (function 34141).
`friendConnection` is a POST with `{id, action, profile}` (function 30644).
Native actions include `addFriend`, `approveFriend`, `abortFriendRequest`,
and `removeFriend`; status 0 distinguishes incoming/outgoing pending requests
using `our_relation.my_request`, and status 1 means accepted.
The live profile's `friend_connection` rows instead carry `users_id` and
`friend_users_id`; pending direction is derived using the current account id.

Implemented: incoming, outgoing and accepted sections, name search, and explicit
per-person actions from both the friend manager and attendee roster. The native
`POST friendConnection/schedule` read with `{users_ids}` resolves relationship
status for search/roster identities. Live evidence on 2026-12-15 found an incoming
request in `messagesCenter` that was absent from `profile.friend_connection`.
Inbox events supply candidate ids only: historical requests are checked against
current native relations before any approval is offered. Newly submitted targets
are retained by id before a potentially uncertain write so they remain manageable.

Accepted friends' visible class attendance is polled every three minutes over
the next 30 days. Classes show friend counts/names and whether the owner is booked.
New shared attendance emits one deduplicated `studio` notification per account,
studio, exact class occurrence and friend. Initial snapshots, newly accepted
friends, unavailable/hidden rosters and stale snapshots never generate historical
join notices. Pending contacts and lead/booking ids do not count as friends.
The feature neither registers the owner nor invites members automatically.

Names render as text. Other members' profiles remain transient; persisted
presence contains only person ids, occurrence fingerprints, visibility and check
timestamps. HA viewing rights do not authorize friendship changes. Public schedule
reads do not receive personal friend annotations. Per-studio shared-class alerts
can be disabled in the manager without changing notification channel settings.

## Sending a class invitation to a selected friend

The archived Moveom 7.2.0 bytecode has a separate invitation action:
function **30628**, offsets `0xda–0x170`, calls
`POST userToUser/schedule/invite` with exactly `schedule_id` and
`friend_users_id`. It chooses the other member's person id from the friend
connection, never the connection or booking id. The native invitation list marks
visible booked friends unavailable for another invitation. The invitation is
separate from registration and does not reserve a place or consume a card.

Recovered excerpts were parsed as inert JavaScript by REA on 15 December 2026:
`ev_055a503d7e22cd850c3c79a27c8cfccccbdcfea0fdc219888d20afa5947f27bd`.
The source is a decompilation, not original source; semantic graph coverage is
partial and no runtime send or recipient delivery is established by this
analysis. The endpoint and two request fields were checked against the
disassembly. The native consumer accepts `OK` or HTTP-success null; an error,
transport uncertainty or unknown response must not be presented as delivery.

Companion offers an unselected, single-friend picker showing personal nicknames.
The server rechecks the future class identity, current studio and accepted
friendship before sending. Visible booked friends are disabled, while hidden
rosters do not disclose attendance. A persisted claim prevents another send to
the same friend and exact occurrence after a duplicate click, timeout or restart.
HA read access does not authorize sending. Invitations require the user's own
explicit recipient selection and send action; implementation tests mock the
upstream write and do not message real friends. Provider acceptance is distinct
from delivery to the recipient's device or their eventual registration.

## Notifications

Observed: `messagesCenter` and `messagesCenter/count` are separate GET endpoints
(functions 35245 and 31476). The app's feed renderer accepts keyed objects and
arrays, retaining an explicit `action` or using its section name (35025–35026).
The existing Companion route reads only `user/feed.boxMessage`.
Live responses use `{data: [...]}` with explicit row actions and integer 0/1
read/removal flags. The inbox normalizes these flags and skips deleted rows.

Observed native push setup (31016) obtains Expo and native device tokens and
registers `{token, device_native_token, type, project_id, slug}` with
`user/deviceToken`; a separate `user/deviceTokenNull` path clears registration.

Implemented: authenticated notification inbox, plus an **opt-in** five-minute
bridge to the existing notification channels' `studio` kind. Initial history
seeds silently, IDs are retained to avoid duplicate delivery across studio
passes and restarts, and studio messages keep their existing archive path.
Unconfirmed delivery is logged and the original remains in the inbox.
This is polling, not receipt of the phone's Expo push stream; device tokens are
never copied, replaced or registered by Companion.

## Shop and Acro by Joe

Observed: `shop/{boxes_id}/{locations_box_id}` returns plan, session, trial, regular and item
groups (35298); `shop/item/{id}/{location}` supplies item detail. Paid membership
checkout uses `shop/membershipPurchase` and a payment object (40644), while
single-class service checkout returns its payment object to registration.

Implemented: a studio-bound catalog in web and HA, without treating a service
product as a purchased card. The official studio portal can be opened when
`boxes/locations` supplies an exact studio, location and `external_url_id`.
The host follows `generateSiteV2Link` (14356) and its production configuration:
`https://<external_url_id>.web.arboxapp.com/`. The verified membership page is
`/membership` and the product shop is `/shop`. Returned mixed-case DNS labels
are normalized to lowercase. The handoff includes language,
whitelabel and location, with no account tokens or Companion key. The official
portal handles paid selection/payment; the studio app remains the fallback.
In particular,
`payLater` is not used for a positive-price product: it could create a debt.

Live catalog checks confirmed separate solo/couple Acro plans and trial
variants, recurring-payment flags, and class/frequency limitations. Variants
remain distinct. Trial/regular options are grouped as class-linked selections;
missing limitations do not imply unlimited eligibility. Details are read from
`shop/item` only after validating the item against the selected studio's catalog.
The returned conditions are displayed directly rather than inferred from a
product name, which can disagree with the frequency restriction.

**Unresolved:** final account eligibility, taxes/payment-provider behavior and
end-to-end positive-price checkout. Public portals can list different choices
from the authenticated catalog; they do not prove the member can buy every item.

The paid handoff opens the studio portal; it does not preselect a product or
complete a transaction inside Companion. Final eligibility and the transaction
remain with Arbox. No deployed server or installed HA integration was changed.

## Validation boundary

Tests use synthetic studio, class, product and account data. They cover price
changes, stale tokens, wrong studio, duplicate and uncertain submissions,
native payload shape, receipt persistence, quota accounting, notification dedupe,
friend projection, and HA permissions. No real registration, purchase,
cancellation, friendship request or notification was sent during development.

Verified locally:

* **566** server pytest tests and **120** Node tests passed.
* **28** integration tests passed in the official Home Assistant **2026.8.3**
  container, including the new fixed, studio-bound reads and permission-checked
  single-class action.
* Browser checks passed for the standalone app and HA component at 1440, 390 and
  320 px, including the zero-price chooser, no-entry receipt label, catalog terms
  and inbox read state in both surfaces. Screenshots were
  inspected. Shared frontend assets are byte-identical and `git diff --check`
  passes.

The browser fixture was updated to the current filter buttons, radio-based
membership repair, required Discord settings shape and current-day navigation;
its requests remain synthetic and off-origin traffic is blocked.


### Explicit free automation, preview and diagnostics (1.70.0 / HA 3.10.0)

`booking_strategy` defaults to `membership` for all existing rules and pins. `free_service` opts into the recovered zero-price service branch, never a paid `payLater` purchase or a membership fallback. Each attempt re-reads the exact occurrence and validates service/location, explicit zero price, window and own registration. Full classes remain pending rather than joining with a product ID. A per-occurrence pin takes priority over recurring rules; conflicting recurring strategies block. Free intents reserve no membership entries but are labelled `free_pending` until verified. Uncertain writes share the durable guard with manual single-class purchases.

Occurrence policy responses now include a hypothetical preview using the server's UTC instant and studio timezone. It predicts acceptance only if the studio allocates a valid offer; it never infers an allocation from free seats. Unsaved draft calculations are local and issue no booking request.

`GET /api/diagnostics` requires the account credential and active studio context. It reads poll heartbeats, scoped decisions and bounded source receipts without native requests or writes. New native source receipts carry their opaque source identity into Discord's durable delivery queue; only a matching provider message receipt counts as confirmed delivery. Submitted/queued/unknown remain separate states. Historical unlinked receipts are not retroactively claimed as delivered. Deduplication records attempts suppressed across native feed/inbox paths and restarts. No complete rosters, credentials, webhook URLs or private message bodies are exposed.

### Card purchase journey (1.71.0 / HA 3.11.0)

The shop now separates owned card inventory from purchasable products and opens directly from My Workouts. Native `sessions_left`, start/end dates and active status are labelled as upstream inventory; missing fields are not inferred from a product name. Search includes returned class-eligibility labels, so a card with a different name can still be found by its class.

An explicit purchase preparation revalidates the exact account-visible product and the studio's official portal, refreshes membership inventory, and retains its IDs before payment. The user selects the same named product in the public portal and completes its normal identification/payment flow. On-demand checking refreshes inventory and reports only newly observed membership IDs with the exact numeric product type. It does not claim a payment receipt, choose a future class or submit a paid purchase. A balance change or same-name product is insufficient. Renewals that mutate an existing ID remain visibly unconfirmed; the user can compare the updated balance/expiry without paying again.

The single pending flow per account/studio is retained for 48 hours; reopening or retrying the same pending product preserves the original baseline while updating current product terms. A new product replaces the pending comparison. No native credentials, card details or Companion API key are sent to the public portal. HA refresh, preparation and checking use fixed action-permission routes. Existing waitlist and notification settings are untouched.

Public-browser validation reached the native start-date chooser and web identification screen after selecting a Jam Pass. That demonstrates a browser purchase entry, not completed payment. No verified product-preselection URL was exposed by that interaction; the handoff therefore names the selected product explicitly rather than inventing a deep link. Paid completion still requires a real user transaction.
