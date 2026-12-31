# hm-app contract v2 — the text spec

The contract between a product and its governor, HMC. Language-neutral: hmobile's Swift
SDK is built from this file, not from the Python, so this file is the record and the tools follow
it. Design and reasons: `blocks/governance.md` and `HMC/docs/solution.md` §4-§7.

Machine-readable parts, all in this directory:

| File | What |
|---|---|
| `hm-app.schema.json` | the contract document, JSON Schema (a strict subset, see its `description`) |
| `hm-settings.schema.json` | the `settings` items, `hm-settings/1` (§6) |
| `vectors.json` | hm-access/1 tokens and the verdict every verifier must reach (§3) |
| `make_vectors.py` | regenerates `vectors.json`; deterministic |
| `sdk-cases.json`, `sdk-cases.schema.json` | the client SDK conformance cases, `hm-sdk-cases/1` (§14) |

Tools: `tools/contract-check`, `tools/mount-check`, `tools/mock-hmc` (reference behaviour of §4),
`tools/sdk-cases` (checks the cases and runs them through a reference client, §14).

## 0. Versioning, and pinning (2.0)

**2.36** adds **`labels`**, **`helps`** and **`choices_texts`** to an action form's input (§13),
in the views document only. The client shows the household language, then English, then the
plain string or enum value when the map entry is absent. For: a German household reads the
form fields in German as well as its title. Additive: an older client ignores the keys and
continues to show the plain labels.

**2.35** adds **push** (§4 *Push*): a signed-in phone registers its push token, and HMC sends it each
new Attention item. For: an item raised while the app was closed was seen only in the household's chat
or at the next opening. Additive: a client that never registers is unchanged; an HMC on 2.34 answers
the routes 404.

**2.34** adds the person's **`style`** to Account (§4): `sketchy` or `brushy`, the way app icons are
drawn, set with `PATCH account`. `GET apps` answers each app's `icon` in that style, so the path may be
absolute on HMC's origin for any app, no longer only a catalogue one. For: one choice per person that
every client follows, with the drawings kept in one place. Additive: a client that resolves `icon` as
1.58 says shows the right drawing without reading `style`.

**2.33** adds **handing a document in** (§11 `readings`, `hand`): an agent gives the app a new file and
gets it back taken, in one write. For: a person gives an agent the files, and a file uploaded first
and taken after is one the app's own model may read in between. Additive: an app on 2.32 answers the
route 404; HMC ships 2.33 before an app declares it.

**2.32** adds **readings by an outside agent** (§11 `readings`): an app that reads documents with a
model may hand them to an agent instead, which returns the reading. HMC offers them as MCP tools and
on the ops API, under the token scope `readings`. For: a large import read by an agent on a
subscription costs no metered call. Additive: an app without the key is unchanged; an HMC on 2.31
ignores it, so HMC ships 2.32 before an app declares it.

**2.31** adds **a busy answer** (§10 *The gateway*): **503** `busy` with `Retry-After`, when a local model
waits for another one to finish. For: one machine holds few models, and calls that alternate between
them spend it on loading. `tools/hmai.py` waits and repeats, so an app vendors it and changes nothing
else. An app with an older client reads a 503 as a failure, so the apps ship `hmai.py` before HMC sends
one.

**2.30** adds **the unfiltered choice's name and unread counts** (§13 `list.filters`): a choice filter
may carry `default_label`, the name of the choice that sends no parameter, and `seen`, a route that
marks a choice as looked at; its choices, and the answer as a whole, may carry `unread`. For: a
phone drew "All" where the web says "Now", and could not say which tab holds something new.
Additive: a client ignores the keys, and one that never calls `seen` changes no count. HMC reads
nothing new.

**2.29** adds **what a widget card is for** (§11 `widgets`, §4 *Widgets*): a card may name its
`role` (`agenda`, `trip`, `photo`, `news`), a `stat` the moment it counts to (`starts`), and a trip
card its `places`. For: a phone offers four named widgets, and it can neither pick their cards by an
app's name nor draw a countdown or a map from a text. Additive for a client: it ignores the keys.
**Not additive for HMC**: an HMC on 2.28 takes a card with an unknown key as a failed read, so
HMC ships 2.29 before any app sends the fields.

**2.28** removes **a settings item's `place: plugins`** (deprecated since 2.12): `app` is the only
value, and a plugin's values live in the app's own menu (§4 Menu, *Plugins*). For: two places for
one value. A minor and not a major, because no app of the household declares it any more, and a
major would make every app and client refuse the other side over a key nobody sends. A
Location (§6) may carry **`region`**, the ISO 3166-2 code of the city's state or province: school
holidays and public holidays are a region's, and a point does not name one. HMC sends it only to an
app that declares 2.28 or later, since an older app refuses an unknown field.

**2.27** makes **`choices` optional on a text or picture purpose** (§6, §10): HMC's gateway answers
`ai/text.*` and `ai/vision.*` on every provider it calls, so an app calling it (`ai.gateway`, 2.19)
names none and accepts whatever backend HMC holds. HMC ignores a list such an app still declares.
For: an app's own list of providers refuses a model the household chose. An app's `status` node is
drawn inside HMC's Status and update, with no page of its own. Additive: an app that lists
`choices` is unchanged; an HMC on 2.26 expects them, so HMC ships 2.27 before an app drops them.

**2.26** adds **a date range** (§13 *Range*): a list of dated items that also end declares
`list.range`, and answers every item touching the days a client draws, one that began long before
them included. The §4 node tables name the actions without inputs as `commands` (2.7) on the node
they act on, as HMC serves them; their routes are unchanged. Additive: a client that ignores
`range` pages the list as before.

**2.25** adds **offline by default** (§16 *Storage classes*, *Windows*; §13 *Window*): an app
names the classes its carried files fall into, each with a default age and size limit the person
may change on the device, and marks each Resource with its class and the date the age limit reads.
A carried kind may be kept only for its last days, by its `date` role, and a list with no natural
end declares the days a client reads on its own before it draws **More**. For: a heavy library
carried whole fills a phone, and a list read to its end is slow in any mode. Additive: a Resource
with a class is `optional`, so a 2.24 client leaves it under pressure as before, and a client that
ignores `window` reads more than it needs.

**2.24** adds **Send to** (§4 *Send to*, App state `siblings`): a person sends items of one
instance to another instance of the same product, and a person of that instance takes them in.
HMC checks each item through the source's `resolve` as the sender, keeps uris and labels, and on
accept copies each through the source's `file` into the target's `ingest` as the recipient. App
state gains `siblings`, the instances an app's items can go to, so the app offers Send to only
where it leads somewhere. For: per-person libraries of one product need a way to give an item
across, and HMC is the one place that knows both instances. Additive: an app that ignores
`siblings` is 2.23 unchanged.

**2.23** adds **instances** (§2 rule 8, §4 `GET apps`, §9): one image installed several times on
one host, each install under its own name, each its own app with its own data, access and backup.
An app is **instance-clean** when everything it names itself by comes from its base path, never
from a literal of its product's name. `GET apps` rows gain `product`, and HMC sets a fifth house
variable, `<PREFIX>_DISPLAY_NAME`. For: one origin, so a storage key or a contract `app` written as
the product's name is shared silently by two installs, or refused at enroll. Additive: an app that
already names itself by its base path is unchanged; `contract-check --base` now also requires the
contract's `app` to be the base path's name, which HMC already required at enroll.

**2.22** adds **widgets and wallpapers** (§11 `widgets`, `wallpaper`; §4 *Widgets*,
*Wallpaper*, *Devices*): an app declares small cards drawn from five templates and a list of
images; HMC answers one feed per person, filtered by each card's sensitivity for the surface that
shows it, and one image at a time for a wallpaper. A screen nobody signs in on (a TV, e-paper)
pairs as a **device** of a person and reads the `room` surface only. For: a phone asking every app
for its own cards would learn every app's API, and a TV holding a person's token would show their
private cards to the room. Additive: an app without them is unchanged, a client that never reads
them is unchanged.

**2.21** adds **embeddings through the gateway** (§10, *Embeddings*): `POST /_hmc/ai/embed` turns
texts into vectors on the purpose's model, with the key HMC holds, one metered row per call. It
also **withdraws the provider keys from apps** (§6): HMC hands no `llm` ref to any app, whatever
contract the app declares; a setting that still names one stays unset. For: an app holding a
provider key could call around the gateway, unmetered and past the household's monthly limit.
Additive for an app on the gateway; an app that still calls a provider directly loses its key.

**2.20** adds **the ladder** (§10, *The ladder*): each purpose has up to three rungs, `basic`,
`advanced` and `best`, each one model, local or cloud. HMC climbs by itself when an answer is
unusable; the app climbs with `"rung": "next"` when a usable answer fails its own checks; past the
top HMC answers 409 `ladder_end`. A household's monthly limit per provider skips that provider's
rungs. For: a cheap model read most documents and a person read the rest by hand, though a better
model would have read them. Additive: the 2.19 request is unchanged and starts at `basic`.

**2.19** adds **the AI gateway** (§10, *The gateway*): an app declaring `ai.gateway: true` sends
its AI calls to `POST /_hmc/ai/run` with its app key, naming a purpose and a job; HMC picks the
model, attaches the provider's key, calls it and answers with the output, the model, the tokens and
the cost, and keeps one row per call. For: HMC saw no call, so a household could not see what
each provider cost per month, and every app carried four providers' code. Additive: an app keeps
calling its provider itself until it declares `ai.gateway`, and an HMC on 2.18 answers the route
404, so an app falls back to its direct path.

**2.18** makes **`q` on `GET receipts` a list of words** (§4, *Finding a receipt*): words
separated by spaces, every one matching; a word matches anywhere in the field, its `*` any run of
characters and `?` exactly one. For: `kontoauszug 2025` and `kontoauszug*2025` both meant the
statements of one year, and a pattern over the whole field found neither. A 2.17 client's single
word without `*`/`?` matches as before; a pattern that relied on anchoring now also matches inside
a longer name.

**2.17** makes **a tick in a tree its node alone** (§4 Menu): ticking a node means that node,
not what is under it. A client may tick the descendants with it as a convenience, each left
editable, and sends every ticked node. For: a person wanted a parent folder alone, its sub folders
unticked, and 2.16 disabled them. An app on 2.16 that reads a tick as a whole subtree gets the
same nodes plus their descendants, as before.

**2.16** adds **a tree of choices** (§4 Menu): a `set` input may carry `tree: true`, its choices
`/`-separated paths, each one's parent the longest other choice it starts with plus `/`. A client
draws it as a tree that unfolds, every node a checkbox; ticking a node covers everything under it,
so a client may tick and disable its descendants and sends only what is ticked and enabled. A
client that does not know `tree` draws the flat set, still correct. For: a folder picker over a
deep tree listed its first two levels only, and a flat list of every folder is a page of
look-alike names. Additive.

**2.15** adds **a key per cloud provider** (§6, §10): a setting's `ref` may be `llm/openai`,
`llm/anthropic` or `llm/gemini`, the household's key for that provider, and HMC holds it like
`llm`. `llm` stays the OpenAI key. An app that implements the `anthropic` or `gemini` backend
declares one `secret` with that provider's ref and calls the provider with it. For: one `llm` key
let a household reach one provider, so a purpose set to Claude or Gemini had no key to call with.
Additive: an HMC on 2.14 refuses the new refs at enroll, so HMC ships 2.15 before an app declares one.

**2.14** adds **`attention`** (§11): an app declares the rel path where it lists what waits on the
household's admin inside its own menu (a chat to approve, a mailbox to sign in again), each with the
menu node where it is acted on. HMC reads it with the governor's token and shows each entry in
Attention, linked to that node, until the app stops listing it. For: an approval kept in an app's
menu was found only by opening that menu. Additive: an HMC on 2.13 never reads it.

**2.13** adds **`open`** to a facts node's command with a `form` (§4 Menu): HMC draws its inputs
under the values with the command's label on the button, not behind it. For: a page that is one
settings form (a plugin's) is filled in place, not unfolded first. Additive: an HMC on 2.12 draws
the button, which opens the same form.

**2.12** makes **a plugin the app's**. An app instance serves one household, and what feeds it or
what it exposes (a mailbox, a mail server, a Telegram bot and its chats, a source, a feed, the
third-party key a plugin needs) is set up once by its admin in the app's own menu: the app draws
it with `form` and `resource` nodes, stores the values (a secret sealed by the app, §6) and decides
what is shown (§4 Menu, *Plugins*). HMC draws a top-level node with **`place: plugins`** in the
app's own card under the caption Plugins, and its own section of the app's page is Secrets
(deploy secrets and keys only). A settings item's `place: plugins` is deprecated: HMC 2.12 draws
the items still declared with it inside the Plugins card, and 2.28 refuses it. No connector is set
up per person in Account; a connector names whom its input concerns, set by the admin.
Separation is a second instance with its own name. For: a connection bound to the person who made
it splits a household's intake into per-person pieces nobody else can see or fix, and a plugin
value kept in HMC is validated and drawn by code that does not use it. Additive for an app that
keeps its settings; an HMC on 2.11 draws an app's plugins node in Secrets and plugins, so HMC
ships 2.12 before an app moves its values.

**2.11** adds **`birth_date` to `household`** (§4 App state): an app whose `profile` declares
`birth_date` reads every household person's birth date there, `null` while unset; an app that does
not gets the entries as before. An admin sets any person's profile on HMC's People page, so a
person who never signs in (a child) has one too. For: whether a person is an adult or a child, and
how old, decides where their documents, trips and money belong, and `sign_in` only says who logs
in. Additive: an app that ignores the key is 2.10 unchanged. An HMC on 2.10 never sends it, so HMC
ships 2.11 before an app relies on it.

**2.10** changes how a client draws a `resource` and adds three keys (§4 Menu). **Each item is
one row**: its title, its facts, its `note` (new, optional: one short line under the row) and its
actions at the row's end; **an action whose form is one `string` input and no `confirm` is drawn
inline**, the input prefilled with the item's fact of the same key and the button beside it, so
the value the person may change is the field itself. An item's **`actions`** (new, optional) names
which of the node's actions it offers; absent, all. A resource's **`filters`** (new, optional,
two at least) are `{id, label}`: the client offers them as a choice above the list and reads the
list with `?filter=<id>`, the first one when none is picked. An app's own menu may carry a
**`link`** whose `href` is relative, a page of the app itself, which HMC resolves against the
app's address. A **`facts`** node may carry **`children`**, `resource` or `log` nodes drawn inside
its card after its values and commands, each under a rule and its title. For: a list of decisions read as a stack of forms, a Change action asked for a
value the row already showed, and an app's menu page had no way back to the app's screen it
serves, and a list that decides what a state shows sat in a separate row from that state.
Additive: a 2.9 client ignores `note`, `filters`, an item's `actions` and a facts node's
`children`, draws every action on every item, and leaves an app's link out.

**2.9** adds **`section`** (§4 Menu), optional on a node of HMC's menu: a caption, a text per
language as §13. Siblings in a row with the same `section` are drawn as one card under it, a node
without one as before. For: an app's page shows HMC's sections and the app's own nodes as two
captioned cards one level up, instead of the app's behind one more row. Additive: a client on 2.8
ignores it and draws the same rows uncaptioned. An app's own menu takes no `section`; HMC captions
the app's nodes.

**2.8** adds **`people`** (§11): an app that names people in its items declares **`people`**, a rel
path answering the people it found, each `proposed`, `bound` to an HMC household handle or `ignored`,
and taking a rename, a bind and an ignore back. HMC shows them on one page per app and creates and
binds a household person on the operator's word. For: a name an app read off a document is the
household's person once, not a string every app spells its own way, and the decision is made in HMC
instead of in each app. Additive: an app without `people` is 2.7 unchanged. An HMC on 2.7 never
reads `people`, so HMC ships 2.8 before an app declares it.

**2.7** adds two menu additions (§4 Menu). **`commands`**, optional on a `facts` and a `resource`
node: a list of actions, each as an item action (`id`, `label`, `method`, `path`, optional `form`,
`confirm`, `once`, `poll`), but its `path` names no `{id}`: it acts on the node, not on an item.
A client draws them as buttons, under a facts node's values and above a resource's list. For: a
state machine (start, pause, stop) and a list-wide action (read all, stop all) are buttons on the
page they act on, not a drilled page each holding one button. **`link`**, a node kind: a row that
opens a page of HMC's own origin (`href` starts with `/_hmc/`), with an optional `sub` read path
answering `{values: {sub: text}}`, a short count shown on the row; HMC's own menu only. For: a
page HMC serves itself is reachable from the menu without a node kind per page. Additive: a
client that does not know `commands` draws the node without them, and one that does not know
`link` leaves the row out; HMC forwards a command's method and path as any path the app's menu
names.

**2.6** adds **the news carrier, `hm-news/1`** (§11): one routed news topic as a file of media
type `application/vnd.hm.news+json`, headline, summary, facts and source links, never the article
text. For: a topic sent to the app it concerns travels as any routed document, so HMC copies it
with no news code and a receiver reads one fixed shape. Additive: only a file format, no key in the
document and no route; HMC needs no change, and an app accepts it by naming the type in `ingest`.

**2.5** lets the app show **a kind rule's state** (§11 `kinds`): HMC sends `POST <kinds>` with
each of the app's kind rules and its state, Trying, Live or Stopped, after every read of `kinds`
and whenever a person changes one. For: a link the person drew looked set in the app while HMC
still only recorded what it would copy. Additive: an app on 2.4 answers 405 and HMC sends nothing
more; HMC ships 2.5 before an app uses it.

**2.4** adds **kind rules** (§11 `kinds`): an app that sorts its items into kinds declares
**`kinds`**, a rel path answering its kinds, the apps it suggests for each and the apps the person
linked each kind to; an `added` event carries the item's **`kind`**. HMC makes a kind rule of each
link and copies an item of that kind without scoring it. For: an archive that has already read a
document as a statement gains nothing from a vector guess at the same answer, and the link is set
once, beside the kinds. Additive: an app without `kinds` is 2.3 unchanged. An HMC on 2.3 never
reads `kinds`, so HMC ships 2.4 before an app declares it.

**2.3** adds **the person's profile**: five optional facts about a person HMC holds, `full_name`,
`birth_date`, `retirement_age`, `pension_estimate` and `tax_class` (§4 Profile). The person reads
and sets them in `account`; an app that declares **`profile`**, the fields it needs, reads and
sets those of the task's person through its task token (`task/profile`). For: a fact one app asks
is kept once in HMC, so the next report or app finds it and never asks twice. A field is added
only on the operator's confirmation, one by one. Additive: Account gains a key, and an app that
does not declare `profile` is 2.2 unchanged. An HMC on 2.2 has no `task/profile`, so HMC ships 2.3
before an app declares it.

**2.2** adds two values of **`place`** on a top-level menu node: **`status`** (HMC draws it inside
the app's Status and deployment section, beside HMC's own status facts) and **`observability`**
(inside Observability, beside Monitoring and Logs). Settings items keep `plugins | app`. For: with
only `plugins` and `app`, a Status or Diagnostics node could land only in App specifics. Additive
for an app that does not use them. An HMC on 2.1 draws a node with either value nowhere (it reads
`plugins` and `app` only), so HMC ships 2.2 before an app declares them.

**2.1** adds **`place`** and **`household`**. A top-level node of an app's menu (§4 Menu, *An
app's own nodes*) and a settings item (§6) may carry `place: "plugins" | "app"`, default `app`: HMC
draws a `plugins` one under the app's Secrets and plugins section and an `app` one under App
specifics, and a `secret` item is in Secrets and plugins whatever it says. App state (§4) gains
`household`, every person HMC holds with `handle`, `display` and `sign_in` (`false` for a person
who never signs in, a child), so an app can record whom a person's connection concerns. For: HMC
places an app's nodes without code per app, and data read through a connection is tagged with the
people it concerns. Additive: an item or node without `place` is App specifics, and an app that
ignores `household` is 2.0 unchanged.

**2.0** is the first break: **the push and standalone paths go**. Removed: the `admin` keys
`schema`, `config` and `users`, their declarations and their payloads (with `governed`, `hmadmin`,
the first-admin window and the username fallback), HMC's `registry/<app>/govern` and
`registry/<app>/admin/schema|config` routes (the `configuration` node now names
`registry/<app>/settings/schema|config`, HMC's own stored values), the `pushed` map on `PUT
settings/config`, `release`, `POST app/import` (the one-time 1.65 migration), and every standalone
wording. `settings` becomes required, `managed_by` is always `hmc`, an app started without
`managed_by` refuses to start, and `admin` keeps `backup`, `reset` and `benchmark`. What stays: the
`hm-settings/1` item shape (§6), the access levels the token's `apps` claim carries (§7), and the
governor's token for `admin.backup`, `events`, `classify` and `menu`. For: every app pulls its
state, so the push routes, the accounts and the first-admin window serve no app. **Breaking: a 1.x
document is refused**, at enrol and at recheck, and a 2.0 client refuses a 1.x HMC; HMC speaks one
major. An app moves by declaring `contract: "2.0"` and dropping every 1.x fallback.

**1.71** adds **the app's menu** (§4 Menu, *An app's own nodes*): the document's `menu` names a
route answering `{children: [Node]}` in `hm-menu/1`, and HMC draws those nodes in the app's group
under Settings › Apps, proxying each read and write to the app with the governor's token once it
has checked that the person is HMC's admin. A menu form gains the input `file`, one upload sent as
multipart. For: an app keeps Account and its working screens; every household control is
administered in one place, as menu nodes and never as links into the app. Additive: an app without
`menu` is 1.70 unchanged.

**1.70** adds **corrections** to the photo library (§17 Corrections): a photo app that proposes
fixes for dust, spots, scratches and glare lets a device review them (findings, before and after,
accept, reject, accept above a confidence) and feeds every change of an item's corrected version,
with the file, so the device that delivered the item writes it back as a recoverable edit and
never uploads it again. `photo_sync` gains `corrections: true`. For: the corrected picture belongs
in the phone's own library, without losing the original and without a second upload. Additive: an
app that does not declare it is 1.69 unchanged.

**1.69** adds **status and pattern filters** to `GET receipts` (§4): `result`, a list of results,
and `q`, a case-insensitive substring or a `*`/`?` wildcard pattern over the file name and the
destination label. Both apply before paging. For: a client finds one failed receipt without paging
the whole ledger. Additive: a client that sends neither is 1.68 unchanged.

**1.68** adds **recovery by a compatible copy** (§4): `POST receipts/<id>/recovery` links a failed
or refused receipt to a later receipt of different bytes sent to the same destination with the
same operation, and a delivered copy then resolves the failure in Attention without taking its
identity. Receipt gains `recovers`. For: a copy has neither the original's bytes nor its `source`,
so only an explicit link clears the failure. Additive: a client that never links is 1.67
unchanged.

**1.67** adds **album sync** to the photo library (§17): `POST albums` writes a device's changes to
the person's own albums in one gated batch (create by the device's album id, add, remove, rename,
delete the album only), and album Items in §16 say whether they are the caller's. For: a phone
syncs only the albums its person owns; shared albums stay with the phone platform. Additive: an
app that declares no album row is 1.66 unchanged.

**1.66** adds **the sync board** (§4) and **the photo library** (§17): one photo-library policy
per person, kept by HMC and shared by that account's devices, rows with a direction each and three
presets, a free-up-space rule, and the photo app's `photo_sync` routes (delivery proof, a 30-day
bin for device deletes, a delete feed for devices). For: a phone may free or delete only what the
app proves it holds, and a policy change never replays earlier deletes. Additive: without
`photo_sync` the board reads all `off`, and `sync: false` is today's upload.

**1.65** lets an app **pull its state from HMC** instead of HMC pushing it (§4 App state): the
`settings` list moves into the document (§1), HMC keeps every value, secrets sealed, and the app
reads them with `GET app/state` and its own **app key**, holding one request open (`wait`) that
HMC answers the moment anything changes. The token gains an `apps` claim, each app the person may
open with their level (§3), so the app keeps no account table. For: every app runs under HMC, so a
second settings store, an owner flag, local accounts and pushes into an app have no use. Additive:
an app that declares no `settings` in its document is still pushed to through §6 and §7, which 2.0
removed.

**1.45** adds the menu kind **`series`** (§4 Menu): a time series a client draws as a line, read
when its node opens, a missing sample a gap and never 0. It records the nodes and routes of
Settings › Models (catalogue, per-app choices, measuring), Settings › Routing (a rule's journey:
create, Measure, Start copying, Stop) and each app's Status controls (Start, Stop, Restart, Last 2
hours, Limits), all in the existing vocabulary. A person's Stop and Restart now repeat their word
(`confirm`), as Reboot does; a scoped token keeps its own confirmation. For: two hours of CPU
cannot be read from a list of facts. A client that does not know `series` shows that one node as
needing an update; the rest of the menu is unaffected.

**1.44** lets a **field filter name a `many` ref** (§13): `?<key>=<id>` answers the items whose
list holds that id. For: a photograph shows several people, and a phone opens one person's
photographs the way it opens a place's. A `many` bool or enum still may not be a filter: there is
no single value to match.

**1.43** adds **`list.preview`** (§13): the key of an `image` field each list item carries, a
scaled copy of the thumb's picture, long edge about 1280 px. For: scoring a photo from a 200 px
thumbnail misses faces. A key on `list`, not a new role: roles are a closed set a native client
decodes, and an unknown one would fail its whole views document, as `list.near` (1.41) showed a
new `list` key does not. Optional: an app without it serves no larger copy, and a client falls
back to the thumb.

**1.42** adds the setting type **`costs`** with the ref **`ai/costs`** (§10): what one job of a
purpose costs on each model HMC can reach, from its model catalogue, in money and for a local
model in kWh. For: the prices live in HMC, and an app keeping its own copy would drift. A separate
ref, not a field on the purpose value: every vendored `purpose_errors` refuses an unknown field.
Optional: an app that declares no `costs` setting gets nothing new.

**1.41** adds **`list.near`** (§13): which of the asked items the app counts as the same shot, by
its own picture model, with no vector leaving it. For: the asker takes near duplicates from the
source instead of carrying its own copy of the model. Optional: a list without it answers no
`near`, and the asker deduplicates nothing.

**1.40** adds the **`hm.changes`** image label (§9b): the app's newest changelog entries,
`{version, title, breaking?}`, which HMC shows as what an update brings. For: the reader wants the
running release, the new one, what is new and what breaks, each once. Optional: an image without
it is shown as "not listed", never as "nothing changed".

**1.39** adds two input types to §13 action forms: `items`, an ordered pick of several items of
one kind, and `lines`, a list of short texts (as 1.36's menu input). For: the relay (1.37) relays
a write only when a declared action matches, so an ordered set with names must be declarable.
Additive: a client that does not know a type leaves the action unoffered (1.30).

**1.38** lets an **app without accounts** be configured (§6): one that declares no `admin.users`
takes the governor's token on the two settings routes, and HMC sends it after checking its own
admin. For: an app with no sign-in and no accounts cannot read a person's token, and accepts only
`sub: "hmc"`. Additive: an app with `admin.users` is unchanged.

**1.37** lets an app **act as the person after they have gone**: a **task token** HMC issues for
one confirmed task, and the **relay**, HMC's pass-through of a source app's reads (its `sync` walk
and Resources), its declared actions and `ingest`, as that person (§4 Task tokens and the relay).
For: apps never call each other, an `hm-access/1` token lives 900 s and a refresh token rotates
per use, so a long task could hold no session. Additive: an app without `task_tokens` is
unchanged, and a source sees an ordinary person token.

**1.36** adds two input types to the administration menu's forms (§4 Menu): `set` (several of
`choices`) and `lines` (a list of short texts, one per line). For: a catalogue app's setup script
has several-of and line-list fields that no input type could express. Additive: an older client
leaves a form holding either unoffered, so it stays a web destination.

**1.35** adds the household's **home location**: the ref `hm/location` and the setting type
`location` (§6), and `GET location` in HMC's client API (§4). Its value is a point with a radius,
never the postcode or address text. For: apps draw home on their maps from the one place HMC keeps
it, at the precision the household chose. Additive: an app that declares no `location` setting is
unchanged.

**1.34** lets a settings form **cascade** and carry an **action** (§6): `choices_labels` names an
enum's values, `depends_on` keeps a field off until another is set, `choices_url` loads a string's
choices from the server (a picked choice may `fills` other fields), and `action` is a button that
sends named fields and gets one value back for the field, unsaved. For: a native client draws
Location and the electricity price the way the page does, and hm-settings/1 refuses any key it
does not list. Additive: an older client ignores nothing it was sent before, and a schema without
these keys is unchanged.

**1.33** adds **staged files** (§16): an app that declares `sync.stage` takes a file under a client
UUID before any action names it, answers a repeat of the same UUID and bytes with the same stage,
and refuses the same UUID with other bytes. An action form takes it through the input type
**`file`** (§13), whose value is the stage id; the action attaches every named stage or writes
nothing. It also adds **`of`** to a choice filter (§13): the choices are items of that carried
kind, so a choice create in a `sync` app takes `Idempotency-Key` and answers `Location` and `ETag`
like an item create (§16). For: an offline attachment must survive a lost reply and a restart
without landing twice, and an item created offline must be nameable by a queued operation before
its real id exists. Additive: an app without `sync.stage` or `of` is unchanged; an older client
does not offer an action holding a `file` input (1.30).

**1.32** adds paged `classify all` and a source-issued scoring basis (§11). HMC can measure a rule
inside its own service without exporting item vectors or running a separate benchmark.
Single-item calls without a basis remain valid. Aggregate example and background centroids plus
scales make few-shot scores comparable across deployments and with live routing.

**1.31** lets an app take uploads **only into an item**: **`ingest.into_only: true`**, valid only
beside a non-empty `into` (§11). HMC never preselects, defaults to or auto-routes to such an app,
so `targets: "auto"` and the staged `automatic` pass it over, and a target naming it without an
`into` is **400** bad targets. A staged `targets[]` entry carries `into_only: true`, so a client
offers it only from inside an item of one of its `into` kinds (§4). For: a photo with no default
target must not fall to the first app that accepts the type when that app cannot file it without
an owner. Additive: an app without the key is unchanged; an older HMC that ignores it routes as
before, and the app's own 400 for a missing `into` comes back as a refused receipt, never a silent
filing.

**1.30** lets an action form **pick an item**: the input type **`item`** with **`of`**, one of the
document's `entities` (§13), whose value is the picked item's `id`. The client offers the items of
that kind from its list path, searching when the list declares `search`, and from its carried copy
of that kind (§16 `sync.kinds`) with no connection. It is not the `ref` word withdrawn in 1.24,
which named a household value; this names an item. A queued operation whose `item` value is a
`local:<uuid>` id gets it replaced by the `Location` id like its target (§16 Writes). For: an id
typed into a `string` input is not a form anybody can fill. Additive: an older client does not
offer an action whose form holds an input type it does not know.

**1.29** is **the carried copy** (§16): an app declares **`sync`**, a walk of its revision log that
answers a snapshot or the changes since a revision, with tombstones, a `scope` and the files each
item needs; its actions take **`Idempotency-Key`** and **`If-Match`** and answer **`ETag`** and,
for a create, **`Location`**. For: an offline client that retries a lost answer must not write
twice nor overwrite an edit it never saw. Additive: an app without `sync` is unchanged, and a
client that sends neither header gets the answers it got before.

**1.28** lets an item action say which items it is for: **`when`**, `{<enum field>: [choices]}`
(§13). The client offers the action only on an item whose field holds one of them. For: one form
for every kind would show a field that does not apply. Additive: an older client offers the action
everywhere and the app answers **400** for an item it does not fit, which it must do anyway, since
`when` is presentation, not permission.

**1.27** gives every Attention item a **structured header** (§4): `subject`, `status`, `reason`
and `facts`, and an update's `running` tag beside the `tag` it offers. For: a client shows an item
without parsing `text`. Additive: `text` stays, and a client that ignores the new fields is
unchanged.

**1.26** lets an upload name the item it belongs in: an app declares **`ingest.into`**, the kinds
it files an upload into (§11), and takes an `into` field, the `hm://` uri of one of its own items;
HMC's targets carry `into` per app (§4) and its staged `targets[]` list the kinds. For: an upload
from inside an item lands there, not wherever the app guesses. Additive: an app without `into` is
sent no `into`; a client that sends none is unchanged.

**1.25** adds the view field type **`file`** (§13): a downloadable original with its media type
and the name to save it as. For: `image` is a picture and `uri` an absolute link the client opens,
so a PDF kit, a `.pkpass` or an original scan could not be declared. A client that does not know
the type drops the field (1.14). Additive.

**1.24** lets a native client show what is set before it edits: the `public-name`, `backup` and
`monitoring` forms gain a `read`, Backup gains `backup-schedule` and `backup-run`, a catalogue app
HMC deployed gets `backup` and, when its entry holds a key, `keys` (§4 Menu). An app's settings
read through HMC carries `refs` and `held`, and takes `{"ref"}` to put a setting on a household
value, as HMC's web page does. The `ref` word on a form input is withdrawn: §13 forms never took
one and no HMC node declared it. Additive for a reader.

**1.23** adds the Apps catalogue: `GET ops/catalogue/<product>` (its facts and each image's
versions from its own registry, newest first), `"<app>": "<tag>"` in an install body to choose a
version, Product `installed`, and the menu's `apps/store` group (§4 Menu). Additive: an install
without a tag runs the entry's pinned one, as before.

**1.22** completes the menu: the Settings models nodes and the System nodes (§4 Menu) and the JSON
routes they name, twins of HMC's web forms for the AI tier and purposes, host policy, recovery
code, Cloudflare, off-site copies, monitoring and House checks. Additive.

**1.21** adds the administration menu as data (§4 Menu, `hm-menu/1`) and the app routes its nodes
name: secrets, deployment settings, logs, router and trust facts, an app's §6 through HMC;
`unenroll` takes `confirm`. Additive for a reader; a 1.20 client that calls `unenroll` without
`confirm` is refused (400).

**1.20** defines `admin.reset` (§15): an app declares which parts of its data an admin may drop,
and drops one only against a snapshot HMC took a moment before. Additive: an app without it is
unchanged, and HMC shows no reset for it.

**1.19** adds optional `automatic` destinations to staged ingest responses (§4),
so native clients can attach declared per-target hints without guessing HMC's
fallback or changing the workflow-only meaning of `preselected`.

**1.18** adds administrator web-access policies under System (§4), one IPv4/IPv6
CIDR list per adopted Traefik resource, including hand-managed infrastructure.
Older servers may return 404 for these optional routes.

`contract` is `MAJOR.MINOR`. A minor adds optional keys or routes and never changes the meaning of
an existing one; a client that ignores unknown keys keeps working. A major is a break and HMC
supports one major at a time. **A client pins the minor it was built against** (hmobile: in its
Package manifest) and treats a higher minor of the same major as compatible.

**1.0** is the first cut: the document, the token and HMC's sign-in and app-list API. Ingest,
search, resolve and events keep their contract keys; their request and response shapes arrive as
a minor.

**1.1** defines the two settings payloads, the schema and the values (§6). Additive: a 1.0 app is
still valid and a 1.0 client ignores the new routes.

**1.2** defines `admin.users` (§7): HMC edits each person's access to the app and governs it
strictly. Additive: `admin.users` was declared in 1.0 with no payload; `admin.access` stays valid
for apps pinned to 1.0/1.1.

**1.3** defines `storage` and the `admin.backup` payload (§8): where the app keeps its durable
state, and a snapshot taken on HMC's request. Additive: `admin.backup` was declared in 1.0 with no
payload, and an app without `storage` is still valid; HMC deploys only apps that declare it.
**In-app backup schedules are retired with it**: a managed app runs none, HMC triggers the
snapshot and then zerobyte (§8).

**1.4** defines the `hm.deploy` image label (§9): the app's half of a deploy manifest, so HMC can
deploy an app on a host that has no hm repo. Additive: it is a property of the image, not
of the served document; an image without it is still a valid app, HMC only cannot offer it on its
first-setup apps page.

**1.5** lets the governor's own token (`sub: "hmc"`, §8) call `admin.users` while a managed app has
**no admin yet** (§7, "The first admin"). For: an app HMC deploys from its catalogue starts with no
accounts, so nobody in HMC could govern it. Additive: an app pinned to 1.4 refuses the call (403)
and HMC reports "govern it first", as before.

**1.6** defines AI **purposes** (§10): the app declares the jobs it uses a model for
(`ai.purposes`) and takes each as a `purpose` setting with ref `ai/<purpose>`, so HMC maps a
purpose to a backend and a model once for the household. Every purpose accepts backend `none`.
Additive: an app without `ai` is still valid and keeps choosing its own models.

**1.7** adds the purpose `vision.extract` (§10): structured data out of a picture, the picture
counterpart of `text.extract`. Additive: a new name in a closed list; an app pinned to 1.6 never
declares it and keeps working.

**1.8** defines routing (§11): the payloads of `ingest`, `resolve`, `search` and `events`, which
1.0 declared with no shape, and adds `classify`. HMC sends a file to the apps it belongs in as the
person, keeps a receipt with undo, searches every app live and resolves a cross-app `hm://` uri.
Additive: a 1.7 app declares none of these routes and HMC offers it no routing; `classify` is a
new optional key.

**1.9** puts HMC's **routing client API** into §4: `ingest`, `ingest/<spool>/send`, `DELETE
ingest/<spool>`, `receipts`, `receipts/<id>/undo` and `search`. It fixes the **Receipt** fields a
client may rely on and adds **`targets: "auto"`**: HMC routes the file itself, so a phone's silent
upload is one request per file and the client holds no routing rule. It also says how a native
client's **web view** holds the session (`hm_access` only). Additive: no app changes, a 1.8 client
never sends `auto` and ignores receipt fields it does not read.

**1.10** defines **`observability`** (§12): where the app's Prometheus metrics are, what each
declared series means, and optionally the app's own Grafana dashboard, so HMC can scrape, probe,
chart and alert on an app it enrolls into its Monitoring fold. Health stays the top-level
`health`. Additive: an app without `observability` is still valid and HMC monitors it by its
health probe alone.

**1.11** puts **the upload index on HMC**: what a client has uploaded belongs to HMC, not to the
app on the phone, so a reinstall or a new phone of either platform uploads nothing HMC already
holds. `POST ingest` takes an opaque `source`, Receipts carry `source` and `bytes`, `GET
ingest/sources` lists the caller's live uploads in pages, `POST ingest/claim` attaches a `source`
to an upload made without one, `GET receipts` pages, and `GET apps` says which minor HMC speaks
(`contract`). Additive: a 1.10 client sends no `source`, never calls the new routes and ignores
the new fields; a 404 on `ingest/sources` means a 1.10 HMC.

**1.12** is **HMC's person API**: a JSON twin of every HMC screen a person uses, so a native
client draws HMC without a web view (§4, "The person API"). HMC answers `contract: "1.12"` in `GET
apps` once all of its routes are served; an HMC that says `"1.11"` may lack any of them.
Additive: a 1.11 client never calls the routes.

**1.13** defines **views** (§13): an app describes its content, entities with typed fields, the
layouts they draw in and the actions on them, so a native client draws any app and falls back to
the web view only for a custom layout it lacks. It is the app's document: HMC reads nothing new
and keeps `contract: "1.12"` in `GET apps`. Additive: an app without `views` is drawn as a web
view, as before.

**1.14** adds two optional list capabilities to views (§13), `list.random` and `list.histogram`
with the `until` window, so a native client offers a random view and a timeline scrubber over the
whole archive rather than over the pages it has loaded; and the field type **`video`**, a stream
fetched with the token like an `image`, which `uri` (an absolute URL nobody authenticates) cannot
be. A client drops a field whose type it does not know and draws the rest. It also types
`Product.cannot` (§4), which HMC always sent as a list. HMC reads nothing new. Additive: an entity
without the new keys is drawn as in 1.13.

**1.15** says what `layouts` mean (the web's own views, in its order) and adds two optional keys
to an entity (§13): **`gallery`**, how its gallery tiles (`square` contact sheet or `whole`
stream, and the column counts a phone offers), and **`list.filters`**, choices that narrow the
list, drawn as the web's tabs with "All" first. HMC reads nothing new. Additive: a 1.14 client
ignores both keys and draws as before.

**1.16** closes the web/native comparison in views (§13): the first entity is the app's home;
**`list.filters`** may name a `bool`, `enum` or `ref` field instead of a choice list;
**`list.picture`** offers the opt-in search by picture; an action whose path names no `{id}` acts
on the entity (a create), and **`many: true`** on several items; the views document carries
**`help`**, **`theme`** and **`ask`**. HMC reads nothing new. Additive: a 1.15 client ignores the
new keys; a filter without `path` was invalid in 1.15, so a client written for 1.15 skips a filter
that has none.

**1.17** adds optional prepared item-action forms (§13). A model can propose text
before a person edits/submits a form; preparing a form never changes content.

**1.46** adds **`list.order`** to an entity (§13): a list with a `date` role is ordered by that
date, newest first, and takes `order=oldest` to reverse it; the client draws a direction button.
For: a list otherwise shows upload order with no way to turn it around. HMC reads nothing new.
Additive: a list without the key answers as in 1.45.

**1.47** adds an optional **`thumb`** to `resolve`'s 200 (§11): a picture of the item, relative to
the base path like `url`. HMC's routing Label page shows it beside each sample item a person
answers. For: nobody labels a photo from its filename. Additive: a body without the key resolves
as in 1.46.

**1.48** adds **`ingest.labels`** (§11): the hints that label an item rather than describe an
upload. A label hint labels a duplicate too (200 with `labelled: true`), and that receipt's undo,
`DELETE <resolve>?uri=&hint=<label>`, removes the label and nothing else. HMC's routing rule may
then name a `hint` and target its own source app, so "this is food" files a photo under Food
inside the source app instead of copying it to another app. For: a copy into a second app is a
second place to look. Additive: an app without `labels` answers as in 1.47, and a rule without a
`hint` copies as before.

**1.49** lets a classify `all` item carry **`labels`** (§11): the words of `ingest.labels` the
item carries now. HMC's measurement of a label rule takes the source items already carrying its
hint as its positives. For: a rule labelling inside its own app has no second pool to find copies
in. Additive: an item without the key carries no label, as in 1.48.

**1.50** adds **`admin.benchmark`** and **`ai.benchmark`** (§10): an app times one job of a
purpose on the model it runs now, and HMC reads the watts around the call. For: a model that runs
inside an app has its runtime and files only in that app, so only the app can time it. Additive:
an app without the keys is not called, and its rows stay as in 1.49.

**1.51** adds **badges**: an app declares **`badge`** (§11), the items waiting in it for the
person that the app's own normal action clears, and HMC answers **`GET badges`** (§4), one
snapshot per person of every tile's count and the launcher's total, in which an Attention item and
an app's item about the same thing count once. Attention items gain **`app`** and **`badge`**, and
`GET apps` rows gain **`badge`** (§4). For: a client adding two routes together would count one
condition twice and read a failed app as 0. Additive: an app without `badge` contributes only its
Attention, and a client that never reads `badges` is unchanged.

**1.52** adds **Home** (§4): the person's launcher order and their **default** app, kept by HMC.
`GET apps` lists the apps in that order and gains `default` on each row and `home`; `PUT home`
changes it. For: one order and one default on every device alike. Additive: a client that ignores
both keys is unchanged.

**1.53** adds **Dismiss** to Attention (§4): `POST attention/ack` takes `"dismiss": true`, and a
dismissed item leaves `items` and every `summary` count until it rises in severity, or clears and
returns. For: an item that is known and will stay would otherwise crowd the list on every device.
Additive: a client that never sends `dismiss` acknowledges as before.

**1.54** adds a choice filter's **membership field** (§13): a field with the filter's `key`, a
`many` ref of its `of`, listing the choices an item is in, so a client filters its carried copy
(§16) the way `?<key>=<id>` filters the list. For: a client cannot narrow its offline copy to one
choice without guessing at the app's private graph. Additive: a filter without the field stays a
network read.

**1.55** adds an optional **`taken`** to `ingest` (§4, §11): the date the sender holds for a file,
which the app keeps only where the file has no date of its own, and which fills a missing date on
a duplicate. For: a picture without EXIF is otherwise dated by its upload. Additive: an app that
does not read it dates such a file as in 1.54.

**1.56** adds three optional fields to `ingest` (§4, §11): **`place`**, where the file was made as
the sender knows it, **`overwrite`**, which lets the sender's `taken` and `place` replace what the
item holds, and **`overwrite_manual`**, which lets them replace a date or place a person set by
hand as well. A duplicate they changed answers **`updated: true`**, and its undo (`restore=1`)
puts the old values back and keeps the item. For: a phone knows the place of a picture whose file
carries no GPS, and an item dated or placed wrongly could otherwise be corrected only one at a
time in the app. Additive: an app that does not read the fields files such a file as in 1.55.

**1.57** adds **`hmc`** to `GET apps` (§4), HMC's own `VERSION`, and fills a catalogue app's empty
**`version`** with the image tag HMC installed. For: a catalogue app declares no version of its
own, and the account Info lists every version. Additive: a client that ignores `hmc` is as in
1.56.

**1.58** gives a catalogue app its **`icon`** in `GET apps` (§4): HMC serves the picture its
catalogue entry names, so the path is absolute on HMC's origin (`/_hmc/static/<name>.<hash>.svg`),
not under the app's `base_path`. A client resolving `icon` against the base path as a URL
reference (RFC 3986) already lands on HMC's origin for a leading `/`; one that concatenates
strings must not.

**1.59** adds **uploads in parts** to `ingest` (§4): `POST ingest/uploads`, a `PUT` per part,
`GET` of what HMC holds, `complete` and `DELETE`, and writes down `GET apps` `upload`
(`max_bytes`, `hmc_max_bytes`, `via_edge`, and new `parts`). For: a request body through
Cloudflare is capped at 100 MB. HMC assembles the parts and runs the existing ingest, so apps are
unchanged. Additive: a client that ignores `parts` is as in 1.58.

**1.64** adds **`ingest.scan`** (§11) and passes it through `GET apps` (§4): `{"label", "hint"?}`,
the words a phone shows on its Scan quick action and the hint it sends with the scanned PDF. Valid
only where `accepts` takes `application/pdf` and never beside `into_only`. For: the phone offers
the apps that **declare** a scan, never a list built into the client. Additive: a client that
ignores `scan` offers no quick action.

**1.63** adds the optional route **`file`** (§11), declarable only beside `classify`: `GET
<file>?uri=<uri>` with the governor's token answers an item's original bytes, so HMC can copy an
item its rulesets chose. For: HMC never stores the bytes it routes, and an app's own intake
reaches HMC only as an `events` entry; the bytes are fetched once at copy time and dropped with
the spool. Additive: an app without `file` is as in 1.62 (scored, not copied).

**1.62** adds the purpose **`embed.text`** (§10), lets **`classify`** (§11) be declared by an app
that declares `embed.text` instead of `embed.image`, adds **`mail`** to the `via` of an `events`
entry (§11), and has HMC route an `added` event receipt of a `classify` source like its own
delivery. For: a document archive must be a `classify` source, and it receives most documents by
bot and mail, not through HMC. Additive: an app that declares neither is as in 1.61, and HMC
treats a `mail` event as a `bot` one (a receipt, then routing).

**1.61** adds the views key **`map`** (§13): an entity with the `map` layout may name a path
answering every item it can place, `{id, geo, date, thumb}` each, in one answer with an `ETag`,
and `304` to a matching `If-None-Match`. For: a map otherwise pages every item on every visit.
Additive: a client without it pages the list as in 1.60.

**1.60** adds **`parts_above`** to `GET apps` `upload` (§4): the household's size above which a
file goes in parts on every path, and the `part_bytes` HMC answers to `POST ingest/uploads`. For:
1.59 split only past `max_bytes`, which drops under the edge cap only when HMC recognises
Cloudflare from its headers; a size the household sets travels with HMC. Additive: a client that
ignores `parts_above` is as in 1.59.

## 1. The document

Served at `<base>/.well-known/hm-app.json`, `Content-Type: application/json`, **unauthenticated**.

- **Required:** `contract` (`2.x`; a 1.x document is refused), `app` (lowercase, 2-24 chars, the
  mount name), `version` (`x.yy.z`, the repo's `VERSION`), `health` (answers 200 unauthenticated),
  `settings`.
- **Every URL in it is relative to the base path**: no scheme, no leading `/`, no `../`. The same
  app answers at `/` in a local run and at `/hmtrip/` mounted, so an absolute path is wrong in one of
  the two by construction.
- `base_path` is where the app believes it is mounted: `/` or `/<app>`. It must equal the path the
  document was fetched under; a mismatch means the app builds links for somewhere else.
- `anonymous` must be present and `false` to enroll, and stays false while managed.
- `managed_by` is always `hmc`, from the app's `<PREFIX>_MANAGED_BY` (§9). An app started without it
  refuses to start: an app runs only under HMC.
- `sso.accepts: "hm-access/1"` declares the app verifies §3 tokens.
- `name` is what people read, at most nine characters for a product (`../design/maui.md`, "A name has
  at most nine characters"); an install's own display name (§9) may be longer and is never the title
  of a phone's bar. `app` is the id: it stays when the name changes.
- `icon` is optional in the schema, but **HMC's app list has nothing else to draw**: omit it and the
  app shows with no icon. A content-hashed file is no reason to omit it; the document is served
  live, so name the current hash.
  **The path must change when the drawing does**: a hashed name or `?v=<content hash>`. For: HMC's
  tile and the phone cache the picture by URL, so a stable `static/icon.svg` keeps a redrawn icon
  invisible.
- `admin.backup`, `admin.reset`, `admin.benchmark`, `ingest`, `search`, `resolve`, `entities`,
  `events`, `bots`: declared capabilities.
  HMC offers only what is declared. Anything not in the schema is refused, not ignored: an app
  that ships a key HMC does not know has a contract nobody reviewed.
  **The refusal is the governor's, at the minor it was built for.** A reader (HMC, `contract-check`,
  hmobile) refuses an unknown key in a document of its own minor or lower, and **ignores** unknown
  keys in a document of a higher minor of the same major, validating everything else against its
  own schema. For: §0 promises that a minor only adds; refusing a newer app outright would make
  every minor a break for every older client.
- `settings` (required from 2.0): the app's settings, the items of `hm-settings/1` (§6) as an
  array, empty when it has none. HMC stores every value and the app reads them from §4 App state.
  the `admin` keys `schema`, `config` and `users` are not part of the contract: a document that
  declares one is refused, and so is any other `admin` key than `backup`, `reset` and `benchmark`.
- `settings_check` (1.65): optional route, `POST {"values": {<key>: value}}` with the governor's
  token, answering **200** or **400** `{"errors": {<key>: text}}`. HMC calls it before it saves, for
  rules a type cannot say. Without it HMC checks types and `choices` only.
- `menu` (1.71): the app's administration as menu nodes HMC draws, §4 Menu *An app's own nodes*.
  An app that declares it has no Administration page of its own.
- `ingest`, `resolve`, `search`, `events`, `classify` (1.8): the routing routes, §11.
- `file` (1.63): the original bytes of an item, only beside `classify`, §11 `file`.
- `people` (2.8): the people the app found, proposed to HMC, §11 `people`.
- `badge` (1.51): the items waiting in the app for the person, §11 `badge`.
- `widgets` (2.22): small cards about the person's content, §11 `widgets`.
- `wallpaper` (2.22): images the person may use as a wallpaper, §11 `wallpaper`.
- `readings` (2.32): documents an outside agent may read in place of a model call, §11 `readings`.
- `ai.purposes` (1.6) lists the AI purposes the app uses, from the closed list in §10.
- `observability` (1.10): metrics path, declared series, optional dashboard, §12.
- `views` (1.13): the content a generic client draws, `hm-views/1`, §13.
- `sync` (1.29): the carried copy, `{url, kinds}`, §16.
- `task_tokens` (1.37): `true` when the app runs confirmed tasks as the person through HMC's
  relay, §4 Task tokens and the relay.
- `profile` (2.3): the profile fields (§4 Profile) the app reads and sets for the task's person
  through its task tokens, a list of their names; it needs `task_tokens`.
- `storage` (1.3) names **container paths**, not URLs, so it is the one place an absolute path
  is right (§8).
- Nouns are generic (`entity`, `kind`, `id`, `label`) and never app words.
- Cross-app rows (search results, ingest receipts) carry `from: {app, uri, label}`; `uri` is
  `hm://<app>/<kind>/<id>`.

## 2. The mount rules (what `mount-check` enforces)

A mounted app shares one origin with every other app, so one app's script acts as the person in
all of them. At `<base>/`:

1. CSP on every HTML response: `script-src` (or `default-src`) without `'unsafe-inline'`,
   `'unsafe-eval'`, `*`, `http:`, `https:`, `data:`, `blob:`; `object-src 'none'`. No inline
   `<script>`, no `on*=` attributes.
2. No root-relative URL except `/_hmc/` (HMC's own prefix, used by `<hm-bar>`). A client router's own route
   table (`{path: "/login"}`, `redirect:`) is not a URL: it resolves under the history base the
   app gives the router (`createWebHistory(BASE + "/")`), and stays bare.
3. Browser storage names prefixed `<app>:` (localStorage, sessionStorage, Cache Storage,
   IndexedDB); cookies named `<app>…` with `Path=<base>/`; never a cookie named `hm_*`.
4. Never clear the origin: no `localStorage.clear()`, no deleting every cache.
5. Service worker at `<base>/sw.js` with scope `<base>/`.
6. Every declared route except health, the contract and the icon refuses an unauthenticated
   request (401/403, or a redirect to a login).
7. Two things no scanner proves, printed as WARN every run: unsanitised user HTML, and the
   `blocks/security.md` publication pass.
8. **Instance-clean (2.23).** `<app>` in rules 3 and 5, the contract's `app`, and every
   `hm://<app>/` URI the app writes are the name it is mounted under, read from
   `<PREFIX>_BASE_PATH` at run time, never the product's name written into the code. HMC may run
   one image as `/hmtrip` and `/hmtripanna` at once. Container, sidecar and metric names may stay
   the product's: HMC names the containers per app and the scrape's `job` is the app. Proven by
   running contract-check and mount-check with the app mounted under a second name
   (`--base /<product>2`), contract-check with a person's token for that name (`--token`): without
   one the views are not read, and a `custom:<product>.…` layout (§13) passes unseen.

**Client chrome.** A native client's web view adds `HMobile/<version>` to its User-Agent. When it
is there, HMC's own header and `<hm-bar>` draw nothing and reserve no space: the native bar is
the only chrome (For: with both a person sees two headers). `<hm-bar>` still
renews the token while hidden. An app draws no HMC chrome of its own, so it changes nothing.

## 3. The access token, `hm-access/1`

A JWT, compact serialisation, signed **Ed25519** (`alg: EdDSA`). HMC issues it; the app verifies it
**locally**, with no call to HMC per request.

```
header  {"alg":"EdDSA","typ":"JWT","kid":"<key id>"}
claims  {"iss":"hmc","aud":"https://hmc.<domain>","sub":"<household user handle>",
         "iat":<unix s>,"exp":<unix s>,"jti":"<random>"}
```

- **Identity, and from 1.65 the per-app level** (`apps`, below). No groups. Authorisation is the app's own (§7 of the
  solution): a valid token for a person the app granted nothing gets a refusal, not an account.
- **`apps` (1.65)**: `{"<app>": "user" | "admin"}`, every app the person may open and their level
  in it. An app that declares `settings` (§1) takes its level from here and refuses a token
  without an entry for itself (**403**); it keeps no account table and no copy of the level.
  Verifiers ignore claims they do not know, so the claim is additive. A level changed in HMC
  reaches the token at the next refresh, at most 900 s later; HMC's proxy enforces the new level
  at once, and a managed app has no door but the proxy. **Every** token HMC signs for a person
  carries it, not only the sign-in one: a routed upload, a settings call or an admin call made on
  someone's behalf is refused without it. HMC's own token (`sub: "hmc"`)
  carries none.
- `aud` is **HMC's origin**, not the app: the cookie is `Path=/`, one token for every mounted app.
- Lifetime `exp - iat` at most **900 s**.
- **Where it arrives:** cookie `hm_access` (browser, web view) or `Authorization: Bearer <token>`
  (hmobile native calls). Accept both; the header wins if both are present.
  **Test the cookie path, not only the header.** For: a test that sends only the header misses an
  app that never reads `hm_access`, and every browser from HMC's sign-in gets 401. An app's own
  `<app>_session` cookie beside a valid `hm_access` must not win and 401 the person.
- **A form post that arrives signed out answers a page, not JSON.** The token lives 15 minutes,
  and a phone suspends `<hm-bar>`'s refresh timer, so a form filled for longer posts with no
  `hm_access` or an expired one. `<hm-bar>` renews an old token before a same-origin submit; with
  JavaScript off, or when that refresh failed, the app's 401 is what the person sees. Answer it as
  HTML: the session ran out, a link back to the page the form was on, and `/_hmc/login?next=<that
  page>`.
- **App configuration:** HMC's public key(s) as JWKS (`kty: OKP`, `crv: Ed25519`, `x` base64url)
  and the expected `aud`. **Unset means the app refuses to start**, never "accept any token".

**Verification, in this order; the first failure is the verdict** (the names are the `expect`
values in `vectors.json`):

| # | Rule | Verdict |
|---|---|---|
| 1 | three base64url parts, header and claims are JSON **objects** | `malformed` |
| 2 | `alg` is exactly `EdDSA` | `alg` |
| 3 | `kid` is a configured key | `kid` |
| 4 | signature over `<header>.<claims>` (the received bytes, not re-encoded JSON) | `signature` |
| 5 | `iss` equals `hmc` | `iss` |
| 6 | `aud` equals the configured audience | `aud` |
| 7 | `sub` a non-empty string | `sub` |
| 8 | `iat` and `exp` integers (a JSON boolean is not one) | `exp` |
| 9 | `exp - iat` ≤ 900 | `ttl` |
| 10 | `now` ≤ `exp` + 30 s leeway | `expired` |
| 11 | `iat` ≤ `now` + 30 s leeway | `iat` |

The order matters for one reason: nothing in the claims is read as true before the signature
holds (rule 4 precedes 5-11).

## 4. HMC's client API (`/_hmc/api/`)

JSON in and out. The reference is `tools/mock-hmc`; real HMC must answer the same.

| Call | Request | Response |
|---|---|---|
| `POST login` | `{"user","passphrase"}` | 200 `{access_token, token_type:"Bearer", expires_in, refresh_token, user}` + cookies; 401 |
| `POST refresh` | cookie `hm_refresh`, or `{"refresh_token"}` | 200 as login; 401. **Rotates**: the old refresh token is dead after one use |
| `POST logout` | cookie or `{"refresh_token"}` | 204, both cookies cleared |
| `GET me` | token | 200 `{sub, exp}`; 401 |
| `GET apps` | token | 200 `{apps:[{app,name,version,base_path,icon,health,badge,default}], contract, home, hmc, upload}`, only apps the person may see; `contract` (1.11) the minor this HMC speaks, `"MAJOR.MINOR"`; `hmc` (1.57) HMC's own `VERSION`, `x.yy.z`; `version` (1.57) for a catalogue app that declares none is the image tag HMC installed, else empty; `icon` a path under `base_path`, or an absolute path on HMC's origin, `/_hmc/static/<name>.<hash>.svg`, served without a cookie and `immutable`, for a catalogue app whose entry names a picture (1.58) and for every app HMC has a drawing of in the person's `style` (2.34), else null; `badge` (1.51) true when the app declares §11 `badge`; in the person's Home order, `default` and `home` (1.52, below); `upload` (1.59) `{max_bytes, hmc_max_bytes, via_edge, parts, parts_above}` (`parts_above` 1.60), see **Uploads in parts** below; `scan` (1.64) `{label, hint?}` the app's §11 `ingest.scan`, only on an app the person may upload to, else absent; `product` (2.23) the product the app is an install of, equal to `app` for the product's own install, and `name` that install's display name: a client groups a product's installs and shows each by its `name`; 401 |
| `PUT home` (1.52) | `{order?, default?}` | **200** Home; **400** a bad `order`, or a `default` that is not one of the person's `apps`; 401 |
| `GET keys` | none | 200 JWKS |
| `GET resolve?uri=hm://…` (1.8) | token | 200 `{uri, label, url, kind, app}`, `url` absolute from the origin; 404 unknown, gone, or not the person's to see; 401 |
| `POST ingest` (1.9) | multipart: `file` (one file), optional `targets`: JSON `[{app, hint?, into?}]` or the string `"auto"`, optional `source` (1.11, see below), optional `taken` (1.55, §11), optional `place`, `overwrite`, `overwrite_manual` (1.56, §11) | without `targets`: **201** `{spool, sha256, preselected: [{app, hint}], targets: [{app, label, hints, into?}], automatic?: [{app, hint}]}`; with `targets`: **200** `{receipts: [Receipt]}`; **400** no file, bad targets, a malformed `taken` or `place`, an `overwrite` or `overwrite_manual` other than `0` or `1`, `overwrite_manual=1` without `overwrite=1`, or `auto` and no app takes the type; **413** over HMC's upload limit |
| `POST ingest/<spool>/send` (1.9) | `{"targets": [{app, hint?, into?}] \| "auto"}` | **200** `{receipts: [Receipt]}`; **404** no such spool (another person's is the same 404); **400** bad targets |
| `DELETE ingest/<spool>` (1.9) | none | **204**; **404** |
| `POST ingest/uploads` (1.59) | `{bytes, sha256, name, type}`: the whole file's length and lowercase hex sha256, its file name and media type | **201** `{upload, part_bytes, expires}`; **400** a bad field; **413** `bytes` over HMC's upload limit |
| `PUT ingest/uploads/<upload>/parts/<n>` (1.59) | the raw bytes of part `n` (0-based), `application/octet-stream`; every part `part_bytes` long but the last | **204** stored, a part sent again replaces it; **400** `n` outside the upload or a length other than that part's; **404** no such upload, an expired one, or another person's |
| `GET ingest/uploads/<upload>` (1.59) | none | **200** `{bytes, part_bytes, received: [n], expires}`, `received` ascending; **404** as above |
| `POST ingest/uploads/<upload>/complete` (1.59) | JSON: `POST ingest`'s fields but `file`: `targets` (the array or `"auto"`, not a JSON string), `source`, `taken`, `place`, `overwrite`, `overwrite_manual` (strings, as in the form) | as `POST ingest`: **201** spooled without `targets`, **200** `{receipts}` with them; **409** `{error, missing: [n]}`; **400** the assembled sha256 differs (the upload is gone), or one of ingest's own 400s (the upload is kept); **404** as above |
| `DELETE ingest/uploads/<upload>` (1.59) | none | **204** the upload and its parts are gone; **404** as above |
| `GET receipts` (1.9) | optional `app`, `via`; `before=<id>`, `limit` (1.11, default 200, at most 1000); `result`, `q` (1.69, see **Finding a receipt**) | **200** `{receipts: [Receipt], next}`, newest first, the caller's own, ids below `before`; `next` (1.11) the `before` of the next page, null at the end; **400** bad `before` or `limit`, an unknown `result`, or a `q` over 200 characters |
| `GET ingest/sources` (1.11) | optional `prefix`, `since`, `after`, `limit` (default 1000, at most 5000) | **200** `{sources: [Source], next}`; **400** bad `since`, `after` or `limit` |
| `POST ingest/claim` (1.11) | `{"items": [{sha256, source}]}`, at most 500 | **200** `{claimed: [sha256], unknown: [sha256]}`; **400** more than 500, a `sha256` not 64 lowercase hex, or a bad `source` |
| `POST receipts/<id>/undo` (1.9) | none | **200** `{result: "undone"}`; **403** the app does not let this person remove it; **404** no such receipt, or another person's; **409** nothing to undo (not `delivered`); **502** the app failed |
| `POST receipts/<id>/recovery` (1.68) | `{"by": <receipt id>}` | **200** `{original, by, state}`, `state` `resolved`, `waiting` or `lapsed`; **400** `by` not an integer; **404** either receipt unknown or another person's; **409** `{error}`, see **Recovery** below |
| `GET search?q=` (1.9) | `q` non-empty | **200** `{q, apps: [{app, label, status, rows, partial}]}`; `status` is `ok`, `late` or `HTTP <code>`; `rows` are §11 search rows; **400** empty `q` |
| `GET location` (1.35) | token | **200** Location (§6), the household's home; `{"precision": "none"}` when no country is set; 401 |
| `GET /_hmc/healthz` | none | 200 |

All routing calls are made as the person, with a token or `hm_access`; 401 without (§5). A spool
nobody sends is dropped after a day.

**Uploads in parts** (1.59). `GET apps` `upload` says what one `POST ingest` from this client may
carry as it is connected now: `max_bytes`, the smaller of HMC's own limit (`hmc_max_bytes`) and,
when the request came through Cloudflare (`via_edge` true), the edge's 100 MB body cap less the
form's overhead; `parts` true when HMC takes uploads in parts. A file over `max_bytes` goes in
parts when `parts` is true and the file is within `hmc_max_bytes`; otherwise the client holds it
for a path that allows it. An HMC before 1.59 may answer `upload` without `parts`, which is false.

`parts_above` (1.60) is the household's setting, in bytes, the same on every path: a file over it
goes in parts whenever `parts` is true, at home, away, or on a rented host, so the client never
depends on `via_edge` being detected. It is never above the edge cap, so `max_bytes` only binds a
client that does not know the field. A client that finds it absent (an HMC before 1.60) splits past
`max_bytes` as above.

- `POST ingest/uploads` announces the file. HMC picks `part_bytes` under the edge cap (from 1.60
  equal to `parts_above` when the upload starts; 64 MiB in mock-hmc) and the client splits the
  file by it, by the answer and not by `GET apps`, since the setting may change meanwhile; the last part is the remainder, so a file has
  `ceil(bytes / part_bytes)` parts. `expires` is an ISO 8601 UTC instant, 24 hours on.
- Parts go in any order and in parallel. Each is a plain request with a fixed body, so a
  background transfer carries it from a file slice while the client is suspended, and a dropped
  part costs that part only. A client resumes from `GET`'s `received`.
- `complete` joins the parts in order, checks `bytes` and `sha256`, and then is the same ingest
  as a single `POST ingest` of that file with those fields: spool, routing, receipts, `source`
  and the sources index behave exactly the same, and an app never sees a part. A successful
  `complete` consumes the upload; parts count toward nothing until then.
- An upload not completed by `expires` is deleted with its parts, and is 404 from then on.
  Another person's upload is the same 404, never 403.

For: tus appends with `PATCH` at an offset the client must first read with `HEAD`, which a
background transfer cannot do between tasks; a part is idempotent, so a retry needs no state.

**Paging, as a client** (§14). A client passes the previous
page's `next` back (`before` for receipts, `after` for sources) and stops at `null`. A `next` it
has already been given is a broken server: the client stops with an error rather than loop. A
client with more than 500 items to `claim` sends them in batches of at most 500, in order.

**Receipt** (1.9). A client may rely on exactly these fields and ignores any other:
`{id, parent, at, sha256, filename, app, hint, uri, label, via, result, detail}`. `id` is an
integer, never reused; `parent` the receipt an automatic copy came from, else null; `at` unix
seconds; `uri` and `label` set once delivered (a `duplicate` carries the existing item's);
`via` one of `upload`, `auto`, `ui`, `bot`, `mail` (1.62), `ingest`; `result` one of `pending`, `delivered`,
`duplicate`, `refused`, `failed`, `undone`; `detail` the app's refusal or failure, else empty.
1.11 adds `source`, the client's string sent with the file (or attached by `claim`), else null,
and `bytes`, the file's size, else null (receipts made before 1.11, and an app's own events).
A response to `ingest` or `send` carries the receipts it made **and their automatic copies** made
so far; a `pending` one is retried by HMC and read back through `receipts`.

1.68 adds `recovers`: the id of the receipt this one was linked to as a compatible copy (below),
else null.

**Finding a receipt** (1.69). `GET receipts` takes two more filters, combined with `app` and
`via` and with each other by AND, and applied before paging: `next` walks only the matches, so a
match older than the first page is reached without skipping or repeating one.

- **`result`**: one result or several, comma-separated (`failed,refused`); a receipt matches
  when its `result` is one of them. A value outside Receipt's `result` list is 400.
- **`q`** (2.18): words separated by spaces, matched against the receipt's `filename` and its
  `label`, case-insensitively (Unicode case folding). A receipt matches when one of the two fields
  holds every word. A word matches anywhere in the field (`IMG_94` finds `img_9412.heic`); in it
  `*` is any run of characters and `?` exactly one, every other character itself
  (`kontoauszug*2025` and `kontoauszug 2025` both find `Kontoauszug_20250101.pdf`, `IMG_94??.`
  finds `img_9412.heic`). Empty is absent; over 200 characters is 400.
- A filter changes which receipts come back, never their fields.
- **As a client.** Keep the filters on every page of one walk; a new filter starts at the first
  page. Device-only state (whether this device freed its own original) is the device's, not
  HMC's: filter it on the device, by its own ledger.

**Recovery by a compatible copy** (1.68). A file an app refuses (a HEIC it cannot read) is often
sent again as a different file (a JPEG export). The copy has new bytes and no `source` of its own
original, so nothing ties it to the failure, and the failure stays in Attention. The client, which
made both, says so: `POST receipts/<original>/recovery` with `{"by": <copy>}`.

- **What HMC checks.** Both receipts are the caller's (else 404, the same as unknown). The
  original is `failed` or `refused` (`409 not_failed`). The copy is a later receipt (`409
  order`), not the original itself (`409 same`), and goes to the same app, the same `into`, the
  same `hint` and the same file operation as the original (`409 mismatch`): `overwrite`, and
  with `overwrite=1` also `overwrite_manual`, `taken` and `place`. The copy is `pending`, `delivered` or `duplicate` (`409 not_live`). A copy already
  linked to another original is refused (`409 linked`): one copy recovers one file.
- **Idempotent.** Linking the same pair again answers 200 with the current `state` and changes
  nothing. A client retries a link it could not confirm and never needs an Idempotency-Key.
- **`state`.** `resolved` while the copy is `delivered` or `duplicate`; `waiting` while it is
  `pending`; `lapsed` once it failed or was undone. A link to a pending copy is kept, and resolves
  when HMC delivers it; a lapsed link stays in history and resolves nothing. A replay answers the
  link's current `state`.
- **What it resolves.** The original, and every earlier `failed` or `refused` receipt of the same
  file sent the same way: same `sha256` or same `source`, same app, `into`, `hint` and operation,
  at or before the original. A failure after the original is a new attempt and shows on its own.
  Other failures of the person are untouched, so a grouped Attention item stays open until each
  of them is resolved.
- **Undo.** Undoing the copy (`receipts/<id>/undo`) brings the failure back, unless another live
  copy is linked to it or to a later failure of the same file.
- **Identity stays separate.** The link is HMC's own record. The copy never takes the original's
  `sha256`, `source` or place in `ingest/sources`, and the original stays `failed` or `refused` in
  history. A device deletes the original from its library only by its own rules (§17), never
  because a copy recovered it.
- **As a client.** Link once the copy has a receipt id; a refusal without a receipt (a 4xx from
  `ingest`) links nothing. Link to the latest failed receipt of the original you hold; earlier
  ones follow. Read `recovers` on `GET receipts` to rebuild the links after a reinstall. Offer
  it where `GET apps` answers `contract` 1.68 or later.


**The upload index** (1.11). What a client has uploaded is kept by HMC, not by the client: a
reinstall reads it back, and a new device matches its files against it by content.

- **`source`** is the client's own name for the file: opaque to HMC, at most 256 bytes of UTF-8,
  no control characters, namespaced `<platform>-<kind>:<id>` (hmobile sends
  `ios-cloud:<PHCloudIdentifier>`, else `ios-local:<localIdentifier>`; an Android client
  `android-media:<MediaStore id>`). HMC compares it, never interprets it. Every receipt one
  `ingest` makes carries it, automatic copies included. It is the caller's own: another person
  never sees it, and the same file sent by two people is two rows.
- **Source** (a row of `ingest/sources`): `{sha256, bytes, source, result, changed}`, one row per
  file content (`sha256`) among the caller's receipts. `result` is `live` while any receipt of
  that content is `pending`, `delivered` or `duplicate`, else `undone`. `source` is the newest
  non-null one among them, else null; `bytes` integer or null; `changed` ISO 8601 UTC, the last
  time any of those receipts changed.
- **`GET ingest/sources`** without `since` lists the `live` rows only; with `since=<ISO 8601
  UTC>` (`YYYY-MM-DDTHH:MM:SSZ`, the form `changed` has) it lists rows changed at or after it,
  `undone` ones included, so a second device
  refreshes without a full download. `prefix` keeps rows whose `source` starts with it (a row
  without a source never matches). Rows are in a fixed order; `after` is the opaque `next` of
  the previous page, and `next` is null on the last. No row cap other than paging.
- **Matching by content** is the main path wherever a device has no stable id (Android, an
  iPhone without iCloud Photos): hash only the local files whose size equals some row's
  `bytes`, match `sha256` locally, and send nothing that matches. A row with `bytes` null is
  matched by hashing.
- **`POST ingest/claim`** attaches `source` to the caller's newest live receipt of each
  `sha256` and lists it in `claimed`; a `sha256` with no live receipt of the caller is listed in
  `unknown`, which is what the client still has to upload. It changes `changed`.
- **Undo** drops a content from the live list once none of its receipts is live, so *Take back*
  followed by a sync sends it again.
- Times ISO 8601 UTC, sizes integer bytes, `sha256` lowercase hex: no platform type in any field.
  HMC keeps a live receipt that carries a `source` through its receipt retention: deleting it
  would make every device upload the file again.

**`into`** (1.26): a target may name the item the file belongs in, an `hm://<app>/<kind>/<id>`
uri of that target's own app whose kind is in its `ingest.into`; HMC passes it to the app's
`ingest` unchanged and answers **400** bad targets for any other `into`. A staged `targets[]`
entry lists the app's `into` kinds (absent: the app takes none), so a client offers "into this
trip" only where it is declared. Whether the item exists and is the person's is the app's to say:
its refusal comes back as that target's refused receipt, never as a silent filing elsewhere.
`"auto"` names no `into`.

**`into_only`** (1.31): a staged `targets[]` entry of an app that declares `ingest.into_only`
carries `into_only: true`. HMC never puts that app in `preselected` or `automatic`, never sends
`"auto"` to it, does not let it be the default target, and answers **400** bad targets for a target
naming it without an `into`. A client offers it only from inside an item of one of its `into`
kinds.

**`targets: "auto"`** (1.9): HMC sends the file where it would have preselected it, else to its
default target, else to the first app the person may reach that accepts the type and is not
`into_only` (1.31). It never answers "no target" while such an app exists. Where the default target is configured is HMC's
(a setting); a client never names a fallback itself.

**Effective automatic destinations** (1.19): the staged **201** response also carries
`automatic: [{app, hint}]`, the destinations HMC would choose for `targets: "auto"`
at staging time, in the same order and with their existing hints. It uses matching
workflows, otherwise the configured eligible default, otherwise the first reachable
app accepting the MIME type that is not `into_only` (1.31). It is empty only when no eligible
app exists.
`preselected` remains workflow-only and may still be empty when `automatic` is not.

A client may copy `automatic`, attach a hint only where that target advertises it
in `targets[].hints`, and send the complete explicit list through the normal staged
send route. Preserve other destinations and their hints; a client must never pick
a fallback itself. An existing non-empty hint is not implicitly cleared by attaching
another target's hint. Explicit sends revalidate current permissions, MIME support
and declared hints. `automatic` is a staging-time selection, not a reservation:
a later send with `"auto"` recomputes current choices. A client on an older server
without this field cannot infer the automatic fallback from `targets` or an empty
`preselected`; it must retain a supported flow rather than guess a destination.

**Home** (1.52): the person's own arrangement of the launcher, kept by HMC so every device shows
the same one. `{order: [key], default: app|null}`.

- **`order`** lists tile keys, first tile first, at most 500, each a non-empty string of at most
  128 bytes, no duplicates. An app's key is its `app`; HMC's other tiles (its links) have keys of
  HMC's own, which a client that does not draw them passes back unchanged and in place.
  `home.order` names only tiles the person sees now, never an app they cannot (the list must not
  show which apps exist); HMC keeps, after the rest, a key it was given for a tile that has gone,
  so a grant that returns finds it placed. A tile `order` does not name comes after the named
  ones, by `app`. `GET apps` lists `apps` in this order. A key in `PUT home` naming nothing is
  stored, not refused: the client's view may be older than the grant.
- **`default`** is the app a client opens instead of the launcher when the person opens HMC
  itself: launching the installed app, or its address (on the web, HMC's bare address and the
  web app's `start_url`, `/_hmc/?start`). `null`, none. Exactly one `apps` row
  carries `default: true` while that app is still the person's; otherwise every row carries
  `false` and `home.default` is `null`, though HMC keeps the choice for a returning grant.
- **The launcher stays one control away.** HMC's Home control, and every route back to HMC from
  inside an app, shows the launcher and never the default app; a client never hides Home because
  a default is set.
- **`PUT home`** replaces what it names and keeps what it leaves out: `{"default": null}` clears
  the default and keeps the order. It answers Home as `GET apps` would then carry it.

For: a person who opens one app nearly every time should not pass the launcher each time. Kept by
HMC, not by each client, so the phone and the browser agree. Additive: a client that never reads
`home` shows the apps in the order HMC now lists them.

### Task tokens and the relay (1.37)

An app may run a task the
person confirmed, as that person, after they have gone. It reads and writes other apps only
through HMC, which calls them as the person (§11 "Who calls"); the source app sees an ordinary
`hm-access/1` token and applies its own rules, exactly as for its own UI.

**The declaration.** `"task_tokens": true` in the document (§1). HMC issues a task token only to
an app that declares it.

**The task token** is opaque to everyone but HMC: `hmt_` and 43 base64url characters, sent as
`Authorization: Bearer`, never as a cookie. HMC keeps only its hash. It names the person, the
calling `app`, the `sources` it may reach and when it `expires`. It is not an `hm-access/1`
token: an app that is sent one refuses it (§3 rule 1, `malformed`), and HMC accepts it on the
`relay/` routes only. HMC mints the person's `hm-access/1` token for each relayed call; that
token never leaves HMC.

| Call | Request | Response |
|---|---|---|
| `POST task-tokens` | person token; `{"app", "sources": [app], "window": <s>, "label"}` | **201** Task with `token`, shown this once; **400** `{error}`: `app` unknown or not declaring `task_tokens`, `sources` empty, naming `app` or naming an app the person may not reach or that declares neither `sync` nor `views`, `window` not an integer from 60 to 604800, `label` empty or over 200 characters; 401 |
| `GET task-tokens` | person token | **200** `{tasks: [Task]}`, the caller's unexpired tasks, newest first, never a `token`; 401 |
| `DELETE task-tokens/<id>` | person token | **204**, the token refused from then on; **404** unknown or another person's; 401 |
| `GET relay/<app>/<path>` | task token | the source's answer to `GET <base>/<path>`, its query passed through: status, body, `Content-Type` and `ETag` |
| `POST`, `PUT`, `PATCH`, `DELETE relay/<app>/<path>` | task token; the action's body; `Idempotency-Key` and `If-Match` passed through | the source's answer, `ETag` and `Location` passed through; **403** `{error}` no action of the source's views (§13) has this method and path |
| `POST relay/ingest` | task token; `ingest`'s multipart (§4) with `targets` required, each a source of the task | as `POST ingest` with `targets`: **200** `{receipts}`; **400** no `targets`, `"auto"`, or a target not among `sources` |

**Task**: `{id, app, sources, label, created, expires}`, times ISO 8601 UTC, `created + window =
expires`.

**Every `relay/` call:**

- **401** `{error}`: no token, an unknown or revoked one, or `now` past `expires` (no leeway).
  A task past its window does not renew: the app asks the person for a new token, the
  **Continue** step, with the person present.
- **403** `{error}`: `<app>` not among the task's sources, or the person may no longer reach it.
  Access is checked on every call, not only when the token was issued.
- **403** also for a `<path>` that is one of the source document's `admin.*`, `events` or
  `classify` or `file` routes, or under them: those are the governor's and the admin's, never a task's.
  A `<path>` holding `..`, a `//` or a scheme is **400**.
- **404** `{error}`: no such app. **502** `{error}`: the source did not answer.
- A **write** is relayed only when it matches an action of the source's views, a choice create
  (`POST` to the filter's `path`) or a prepared form (`POST` to its `prepare`, 1.17) included:
  the same `method`, and its `path` with each `{id}` matching one non-empty segment. The app's own 4xx
  comes back as it is, so a retried relay call with the same `Idempotency-Key` is one write
  (§16 Writes).

**The bulk read is a read the source already has.** Where it declares `sync`, `GET
relay/<app>/<sync.url>` is §16's walk, snapshot or `since`, as the person, and a Resource's
`path` is fetched through `GET relay/<app>/<path>`. Otherwise it is the views' list paths (§13),
paged by their `next`, narrowed by what the list declares (`until=` on a dated list, 1.14), and
their `image` fields fetched the same way. A range by date, place or person is the calling app's
to cut from what it read. For: no source needs a new route for one caller; a query route
declared by each app would read less and cost each of them new work. A source that declares
`views` and no `sync` is read by the views path.

**Filing back.** A file goes into an item through `relay/ingest` with `into` (1.26), unchanged.
An item made of other items (an album) is not a file: it is made by the source's own create
action through the relay.

**Who asks.** The calling app's server sends `POST task-tokens` with the person's own token,
while they are there, when they confirm the task. HMC cannot tell which server sent it; a task
token gives nothing the person's own token did not give, except time, and only toward its
`sources`. The person lists and ends their tasks with `GET` and `DELETE task-tokens`.

**Checking it.** `tools/mock-hmc` is the reference: its demo is the only source, and
`--test-control` `expire_task_tokens` puts every issued task past its window. `contract-check`
validates the declaration; the relay is HMC's, so an app's own test drives it against the mock.

### The person API (1.12)

Every HMC screen a person uses has a JSON twin under `/_hmc/api/`. HMC serves both from the same
logic, so what one allows the other allows. Conventions, for every route below:

- **Who**: the `hm-access/1` token as `Authorization: Bearer`, or the `hm_access` cookie. 401
  without. A route marked *admin* answers **404** to anyone else, as HMC's pages do: a non-admin
  is not told the route exists.
- **CSRF**: a Bearer call carrying no cookie needs nothing more; a cookie call must be
  same-origin (`Origin` or `Referer` of HMC's host), as HMC's forms are.
- **Writes** take JSON and answer with the fresh read of what they changed, so a client does not
  read it again. **400** `{error}` for a value HMC refuses, nothing written.
- Times are ISO 8601 UTC (`YYYY-MM-DDTHH:MM:SSZ`).
- **As a client** (§14): an *admin* route's 404 is not a
  sign-out and not a reason to renew. `audit/events` pages as §4's paging (`before`, a repeated
  `next` an error). A passphrase change answers a new pair, which the client takes at once. A
  passphrase or token text shown once is the caller's to keep; an SDK never logs it.

**Account**, any signed-in person, about themselves:

| Call | Request | Response |
|---|---|---|
| `GET account` | | **200** Account |
| `PATCH account` | `{"email"}` (`""` clears it), `{"profile": {field: value}}` (2.3; `null` clears a field, a field left out is unchanged), `{"style"}` (2.34) | **200** Account; **400** an unknown field or a value the table below refuses, nothing written |
| `POST account/passphrase` | `{"current", "new"}` | **200** the `login` body: changing it ends every session, so the caller gets a new pair and keeps signing in; **400** wrong current or a weak new one |

Account: `{handle, display, email, is_admin, language, profile, style}`, `email` `""` when unset. The display name
is an admin's to change (People); there is no per-person language, the household's is a setting.
**`language`** is that household language, a two-letter code, `""` while unset,
read-only here: the language a client picks §13 labels in. For: `settings/config` is *admin*,
so a person who is not an admin could not read it.

**`style`** (2.34) is how app icons are drawn for this person: `sketchy` (ink lines, one colour) or
`brushy` (brushstrokes, several colours); `sketchy` until they choose. Another value is a **400**. After
a change a client reads `GET apps` again: the `icon` paths are the new drawings. A client that meets a
style it does not know shows the word and changes nothing else.

**Profile** (2.3): `{full_name, birth_date, retirement_age, pension_estimate, tax_class}`, each
`null` while unset. Facts about the person, kept by HMC so they are asked once (§0 2.3):

| Field | Value |
|---|---|
| `full_name` | text, 1 to 200 characters: the name on documents, not the display name |
| `birth_date` | `YYYY-MM-DD`, from 1900-01-01 to today: the full date, not the year |
| `retirement_age` | whole years, 50 to 80 |
| `pension_estimate` | euros per month, **net**, a number from 0 to 100000, kept to the cent |
| `tax_class` | the German Steuerklasse, `"I"` to `"VI"` |

The list is closed: a field is added by a contract minor, after the operator confirmed it, never by
an app. An app keeps no copy beyond the task that read it.

**Task profile** (2.3), task token (§4 Task tokens and the relay), the task's person:

| Call | Request | Response |
|---|---|---|
| `GET task/profile` | | **200** the Profile, only the fields the calling app declares in `profile` |
| `PATCH task/profile` | `{field: value}` as `PATCH account`'s `profile` | **200** as GET; **400** a field the app does not declare, an unknown one or a refused value, nothing written |

401 as every `relay/` call: no live task token. An app that declares no `profile` gets **403**.
A write is audited in HMC under the person and the app. For: the answer to an ask-back
(a missing birth date) is given on the app's page, so the app writes it while its task is live,
and HMC never lets one app read a field it did not declare.

**Attention**, *admin*:

| Call | Request | Response |
|---|---|---|
| `GET attention` | | **200** `{summary, items}` |
| `POST attention/ack` | `{"key", "reason", "dismiss"}` | **200** `{summary, items}`; **400** no longer open, or a red item without a `reason` |

`summary`: `{level, red, yellow, acked}`, `level` one of `red`, `yellow`, `green` (the worst
unacknowledged item). Item: `{key, severity, text, href, ack, update, subject, status, reason,
facts}`: `severity` `red` or `yellow`; `href` the HMC page that deals with it (open it in a web
view); `ack` null or `{by, at, reason}`; `update` null or `{app, tag, running, busy, action}` for
a newer image: `tag` the release offered, `running` (1.27) the one running now, `action` is
`update` or `refresh`, started as `POST ops/apps/<app>/<action> {"tag"}`, or `hmc` for HMC itself
(System). Unacknowledged items first, then by severity.

**`dismiss`** (1.53), optional, `true` also takes the item off the list: it is in no `items` and no
`summary` count, and returns when it rises in severity or clears and comes back. A red item needs
a `reason` for it as for an acknowledgement. A client offers Dismiss beside Acknowledge.

**`app`** (1.51) is the app an item is about, an `app` of `GET apps`, or null for HMC's own (the
host agent, backup, HMC's update, a Ruleset). **`badge`** (1.51) is null, or the id of that app's
`badge` item (§11) the item is about, so `badges` counts the two once. HMC sets `badge` only from
an id the app itself published; none of the items HMC derives today is about an app's item, so it
is null on all of them.

The header (1.27) is what a client shows; `text` is the same story as one sentence, for a
notification or an older client, and is never parsed. **`subject`** is what the item is about
(an app's name, `HMC`, `Ruleset <label>`, a file or secret name); **`status`** a short state
(`Update available`, `Health check failing`, `Stopped copying`); **`reason`** one sentence of
why, `""` for an update, whose header is the two tags. **`facts`** is `[{label, value}]`, the
item's own context for a Details view, `[]` when it has none; both are display strings.

An item offers, in this order and alike in look: its **action** (`Update` when `update` is set
and the item is open, else `Open`, which opens `href`), **Details** (shows the header, `text`,
`facts` and `ack`, and changes nothing) and **Acknowledge** (open items only; a red one asks
for the reason first). An update's header reads subject, `tag` available, `running`, for HMC
and an app alike. Severity is the light's colour and its accessible label, not a caption.

**Badges** (1.51), any signed-in person: what is waiting for them, per Home tile and in all.

| Call | Request | Response |
|---|---|---|
| `GET badges` | | **200** Badges |

Badges: `{as_of, complete, total, hmc, apps: [AppBadge]}`; AppBadge: `{app, state, count,
attention, incoming, as_of}`.

- **Who is counted.** Only what this person may reach. `apps` has a row for each app of the
  person's `GET apps` that declares `badge` or has an open Attention item, and no other: an app
  the person cannot see, one removed, or one whose access was taken away has no row and adds
  nothing to `total`. Reading `badges` again gives the same counts: nothing is added per read.
- **`attention`** counts the open, unacknowledged Attention items (§4 Attention) with this
  `app`, once per `key`. Acknowledgement, an item clearing, an item coming back and a rise in
  severity behave exactly as in Attention, which stays the only place an item is acknowledged.
  Attention is *admin*, so for anyone else it is 0, and that 0 is true, not unknown.
- **`incoming`** counts the app's `badge` items (§11), once per id, leaving out every id an open,
  unacknowledged Attention item of the same app names in its `badge`: that one is counted under
  `attention`. Null when `state` is `failed`.
- **`count`** is `attention + incoming`, what the tile shows; with `incoming` null it is
  `attention` alone.
- **`state`**: `ok`, the app answered this read; `stale`, it did not (late, an error, a body §11
  refuses) and HMC still holds this person's last good read of it, at most 24 h old, which
  `incoming` then is; `failed`, it did not and there is no such read. A row of an app without
  `badge` is always `ok`. `as_of` is when `incoming` was read: the snapshot's time for an app
  without `badge`, null when failed.
- **`hmc`**: `{attention}`, the open, unacknowledged Attention items whose `app` is null or is
  not one of this person's rows. They count toward `total` and have no tile.
- **`total`** is `hmc.attention` plus every row's `count`. **`complete`** is true when every
  row is `ok`. `as_of` is HMC's time of the snapshot.
- **A read changes nothing**: no acknowledgement, and no app marks anything read because HMC
  asked for its badge. HMC asks every app at once, as the person, with search's deadline (3 s).

**As a client** (1.51): offer badges where `GET apps` answers `contract` 1.51 or later; a row's
`badge` says which apps can have incoming items. Put each row's `count` on that app's tile and
`total` on the application badge, from the same snapshot, at the same time. Read it again on
coming to the foreground, on reconnecting, and after a successful acknowledgement or a successful
write to an app. Nothing here needs push or promises a count while the client is suspended. A
`failed` or `stale` row is shown as not current, never as 0, and so is a total with `complete`
false. When `GET badges` itself cannot be read (no network, 5xx), the client may keep its last
snapshot, marked not current; it drops it on sign-out, on a 401 that renewal cannot fix, and when
another person signs in. Each new snapshot replaces the last one whole: an app missing from it has
no badge any more, which is how a removed app and revoked access reach the tile. Refusing the OS
badge permission leaves the tiles counting. A client never adds Attention and an app's items
itself.

**Push** (2.35), any signed-in person, about their own installations: a phone is told about a new
Attention item while the app is closed.

| Call | Request | Response |
|---|---|---|
| `GET push` | | **200** `{platforms, installations: [Installation]}`, the person's |
| `PUT push/<id>` | `{platform, token, environment, name}` | **200** Installation; **400** `{error}`, nothing kept; **409** HMC holds no credential for that platform |
| `DELETE push/<id>` | | **204**, also when the person has no such installation |

Installation: `{id, platform, environment, name, kinds, updated}`. The token is never answered,
logged or audited.

- `<id>` is a lower-case UUID the client makes once per installation. `platform` is `apns`; another
  is a **400** until a later minor adds it. `token` is the platform's, for `apns` 64 to 200 hex
  digits. `environment` is `production` or `development`, the one the build is signed for. `name` is
  1 to 40 characters.
- **`platforms`** lists what this HMC can send to now: empty until an administrator has stored the
  credential.
- **`kinds`** is what this person is sent: `["attention"]` for an administrator, `[]` for anyone
  else, decided again at every send. A client ignores a kind it does not know.
- **One token, one person.** Registering an id or a token moves it here from whoever held it.
  Disabling or removing the person, or a change of their passphrase, removes their installations, and
  so do 60 days without a `PUT`.
- **When.** HMC sends an Attention item within 30 seconds of deriving it, once per occurrence, and
  again when it rises to `red`. An acknowledged item is not sent, nor one that opened before the
  installation was first registered. The household's quiet hours and hourly limit for notifications
  apply; an item still open when the quiet hours end is sent then. What was sent is recorded apart
  from any other channel's. For: one channel failing must not silence the other.
- **The message** has the item's `subject` as title, and its `status` and `reason` as body. Beside
  the platform's own fields it carries `hm`: `{"kind": "attention", "key": "<item key>"}`.
- **A refused token** (APNs 410, or 400 `BadDeviceToken`) removes the installation. Any other
  failure is tried again at the next pass.

**As a client** (2.35): offer push where `GET apps` answers `contract` 2.35 or later and `platforms`
names yours. Ask for the OS permission when the person turns push on, not at launch. `PUT` on every
start, when the platform gives a new token, and after a passphrase change. On sign-out `DELETE`
first, then unregister with the platform even when that call failed. For: a sign-out without a network
must end delivery too. Open a tapped message by its `key` after reading `GET attention`, never by an
address from the message; when the item is gone, show Attention.

**Widgets** (2.22), any signed-in person or a device (below): every card the person's apps offer,
and HMC's own, for one surface.

| Call | Request | Response |
|---|---|---|
| `GET widgets` | `?surface=home\|lock\|room` (default `home`) | **200** Widgets |

Widgets: `{as_of, surface, cards: [Card], apps: [{app, state, as_of}]}`; Card: the app's §11 card
plus `app` (null for HMC's own) and `masked`.

- **Which apps**: each app of the person's `GET apps` that declares `widgets`, asked at once, as
  the person, with search's deadline and the person's `Accept-Language`. `state` and `as_of` are
  as in Badges: `ok`, `stale` (the last good read, at most 24 h old, whose cards are shown), or
  `failed` (no cards). A late app never holds back the others.
- **Surfaces**: `home` shows every card; `lock` shows `room` and `personal` cards, and a `private`
  card with `masked: true`, its `data` replaced by `{}`, so the client draws the title and no
  value, and without `starts` and `places` (2.29; `role` stays); `room` shows `room` cards only. A device always reads `room`, whatever it asks.
- **HMC's own cards** (`app` null): `hmc.badges`, a `stat` of the badges `total` (`personal`);
  `hmc.attention`, a `stat` of open Attention items (admins, `personal`); `hmc.ops`, a `status` of
  health, failed operations, backup age and firing alerts (admins, `private`).
- **Order**: HMC's own first, then the person's Home order of apps, each app's cards in its order.
- **A read changes nothing.** HMC may answer from a read younger than the card's `refresh`.

**As a client** (2.22): offer widgets where `GET apps` answers `contract` 2.22 or later. Draw a
card from its `template` and `data` alone (§11), with no code for any app, choosing it by `role`
(2.29) where a widget is for one purpose; open its `uri` (or a
row's) through `resolve`; read again no sooner than the shortest `refresh` of the cards shown. A
`stale` app's cards are drawn as not current. A lock screen asks `lock`, never `home`.

**Wallpaper** (2.22), any signed-in person or a device: one image to fill a screen.

| Call | Request | Response |
|---|---|---|
| `GET wallpaper/sources` | | **200** `{sources: [{app, id, title}], chosen}` |
| `PUT wallpaper/source` | `{app, id}` or `{}` | **200** the same; 404 for a source not listed |
| `GET wallpaper` | `?w=&h=` (pixels, 64 to 8192) `&source=<app>/<id>` | **200** the image; 404 no source; 502 the app failed |

- `sources` lists every source of the person's apps that declare `wallpaper` (§11). `chosen` is
  the person's, or for a device the device's, or null; `PUT` sets it (a device's is set in
  *Devices*).
- `GET wallpaper` picks from `source`, else `chosen`, else the first source listed, an image not
  answered to this person or device in the last 24 h while the source holds one, and streams it
  from the app at `w`×`h`. Headers: `Content-Type` the app's, `X-HM-Uri` the image's `uri` when
  it has one, `Cache-Control: no-store`. HMC never decodes or scales an image.

**Devices** (2.22): a screen that nobody signs in on, paired to a person.

| Call | Request | Response |
|---|---|---|
| `POST devices/pair` | no token; `{name, kind}` | **201** `{pair, code, expires, poll}` |
| `GET devices/pair/<pair>` | no token | **202** waiting; **200** `{token, origin}` once; **410** refused or expired |
| `POST devices/approve` | token; `{code, source?}` | **200** Device; 404 no such code |
| `GET devices` | token | **200** `{devices: [Device]}`, the person's (an admin's: all) |
| `DELETE devices/<id>` | token | **204**; the device's next read is 401 |

Device: `{id, name, kind, handle, source, created, last_seen}`. `kind` is `tv`, `epaper`, `frame`
or `other`; `name` 1 to 40 characters.

- `code` is eight characters of `ABCDEFGHJKMNPQRSTUVWXYZ23456789`, shown on the screen; it expires
  after 10 minutes and pairs once. `poll` is seconds between reads of the pair.
- The device token (`hmd_` and 32 random bytes, base64url) is answered once, kept by HMC as a
  hash only, and accepted as `Authorization: Bearer` on `GET widgets`, `GET wallpaper` and
  `GET wallpaper/sources` and nowhere else. It reads as its person on the `room` surface.
- Approving needs the person's own token; `source` is the device's wallpaper source. A person who
  loses access to an app loses it on their devices; disabling the person refuses their devices.

**Send to** (2.24), any signed-in person: items of one instance offered to another instance of
the same product (§2 rule 8), copied in when a person of the target accepts.

| Call | Request | Response |
|---|---|---|
| `GET sends/targets?uri=<hm uri>` | | **200** `[{app, label}]`, where the uri's instance can send; `[]` for an app the person cannot open or one without `file` |
| `POST sends` | `{uris, to, note?}` | **201** Send; **400** `{error}` and nothing kept |
| `GET sends` | | **200** `{items: [Send]}`, the person's, both ways, newest first |
| `GET sends/<id>` | | **200** Send; **404** not the person's |
| `POST sends/<id>` | `{action}`: `accept`, `refuse` or `cancel` | **200** Send; **404** not the person's; **409** not theirs to do now |

Send: `{id, sender, from, from_label, to, to_label, items: [{uri, label}], note, state, by,
result, can}`. `state` is `open`, `accepted`, `refused` or `cancelled`; `can` lists the actions
this person may take now; `result` is `{copied}` once accepted.

- `uris` are 1 to 20 `hm://` items of one app that declares `file`; `to` is one of its targets,
  an enrolled instance of the same product that declares `ingest`. `note` is up to 300
  characters. A person has at most 10 open sends.
- Each uri is resolved through the source's `resolve` as the sender before anything is kept: an
  item the sender cannot see is refused. HMC keeps uris and labels, never the bytes.
- **The recipients** are the target's admins, else everyone granted on it; each gets an
  Attention item. The first to accept takes the copies: each item is fetched again as the sender
  and delivered to `ingest` as the recipient, under a receipt that hangs from the source item's.
  A sender who is a recipient takes them in at once. One way, a copy, no live link.
- **As an app**: offer Send to on an item only while App state `siblings` is not empty, as a link
  to `/_hmc/send/new?uri=<hm uri>` (repeat `uri` for several). HMC draws the target, the note and
  the result. For: the app holds neither the other instance's address nor its people.

**People**, *admin*:

| Call | Request | Response |
|---|---|---|
| `GET people` | | **200** `{people: [Person], apps: [{app, name, levels}], links: [{id, label}]}` |
| `GET people/<handle>` | | **200** Person; **404** |
| `POST people` | `{"handle", "display", "passphrase", "is_admin"}` | **201** Person; **400** |
| `PATCH people/<handle>` | any of `{"display", "email", "is_admin", "disabled"}` | **200** Person; **400** |
| `PUT people/<handle>/access` | `{"levels": {app: level}, "links": {id: bool}}`, either part optional | **200** Person; **400** an app or link not listed, or a level not in its `levels` |
| `POST people/<handle>/passphrase` | `{"passphrase"}` sets it; `{"reset": true}` makes one | **200** Person; with `reset`, **200** `{passphrase}`, shown once and never again; **400** |

Person: `{handle, display, email, is_admin, disabled, created, access, failed, links}`: `access`
maps every listed app to its level (`off` when none); `failed` maps an app to its refusal while a
stored level has not reached it (its tile stays hidden), else `{}`; `links` the ids of the link
tiles the person sees. `apps[].levels` is what that app accepts, in order (`off`, then `on`, or `user` and
`admin`); for an `on`/`off` app a stored `user` reads `on`. Disabling a person reaches the apps at
once, not when their token runs out. The last enabled admin can be neither demoted nor disabled
(400).

**Settings**, *admin*: HMC's own settings in the §6 shape, so one native form
renders HMC's settings and every app's declared `settings`.

| Call | Request | Response |
|---|---|---|
| `GET settings/schema` | | **200** `hm-settings/1` (§6), every key `layer: "instance"` |
| `GET settings/config` | | **200** `{values: {"<key>": {"value": v, ...}}}` (a `secret` carries `set` and `fp`, never a value), plus `source` per key: `page`, `env` or `default` |
| `PUT settings/config` | `{"<key>": {"value": v}}` | **200** the GET body; **400** all or nothing, as §6 |

The household values are `timezone`, `language`, `theme` (enums), `openai_key` (secret,
`ref: "llm"`), `anthropic_key` and `gemini_key` (secret, 2.15, `ref: "llm/anthropic"`, `"llm/gemini"`); HMC's gateway calls with the keys and, from 2.21, hands none to an app. `alarm_token` (secret) is
kept only after Telegram accepts it. Every other key is HMC's own and takes effect for the next
reader.

**Registry**, *admin*: the apps HMC knows, its link tiles and the catalogue.

| Call | Request | Response |
|---|---|---|
| `GET registry` | | **200** `{apps: [App], managed: [app], links: [Link], catalogue: [Product]}` |
| `GET registry/<app>` | | **200** AppDetail; **404** |
| `PATCH registry/<app>` | `{"label"}` (`""` returns to the app's own name) | **200** AppDetail |
| `POST registry/<app>/recheck` | | **200** AppDetail: the contract read again, the gate rerun |
| `GET registry/enroll` | | **200** `{range, found: [{app, name, version, upstream, managed_by}]}`: apps on this server that publish a contract and are not enrolled |
| `POST registry/enroll` | `{"app", "upstream"}` | **201** AppDetail; **400** `{error, report}`, `report` the gate's findings when it ran |
| `POST registry/<app>/unenroll` | `{"force": bool}` | **200** `{note}`, what was left for a person to do, `""` when nothing; **409** the app could not be told and `force` was not set |
| `PUT registry/<app>/backup` | `{"enrolled": bool}` | **200** AppDetail; **400** `{error}` |
| `POST registry/<app>/backup/run` | | **200** AppDetail: the app's backup schedule started now |
| `PUT registry/<app>/backup/schedule` | `{"yaml"}` | **200** AppDetail; **400** |
| `PUT registry/<app>/monitoring` | `{"enrolled": bool}`, or `{"on": [check]}` for which checks alert | **200** AppDetail; **400** |
| `POST links` | `{"id", "label", "url", "icon": "site" or null}` | **201** Link; **400** |
| `PATCH links/<id>` | `{"label", "url"}` | **200** Link; **400** |
| `DELETE links/<id>` | | **204** |
| `PUT links/<id>/icon` | the image as the body (`image/png`, `image/svg+xml`, …) | **200** Link; **400** too large or not an image |
| `POST links/<id>/icon/site` | | **200** Link, the site's own icon fetched; `icon` null when it has none |
| `DELETE links/<id>/icon` | | **200** Link |

- **App**: `{app, name, label, version, state, base_path, upstream, icon, health,
  enrolled}`. `state` is `enrolled`, or `pending` until the app announces `managed_by: hmc` and passes the gate; `label` the admin's
  name for it or `""`; `icon` and `health` paths under `base_path`, or null; `enrolled` ISO time.
- **AppDetail**: App plus `ops` (the `ops/apps` row of this app, or null when HMC does not run
  it), `backup` and `monitoring`. `backup`: `{mode, why, service, enrolled, deployed_by_hmc,
  host_dir, schedule}`, `mode` `enroll` (HMC can enroll it here) or `describe` (it can
  only say how; `why` in words). `monitoring`: `{mode, why, service, enrolled, health, probe, metrics, series,
  dashboard_url, off}`, `mode` as for backup, `off` the checks that do not alert. A field HMC adds is ignored.
- **Link**: `{id, label, url, icon}`, `icon` the path of its icon (`/_hmc/links/<id>/icon`) or null.
- **Product**: `{product, title, summary, cannot, apps, why, tile, installed}`; `cannot` is a non-empty
  list of strings, what the adapter cannot promise; a non-empty `why` says
  why it cannot be installed now; `installed` (1.23) true once HMC runs any of its apps.
  Install it with `ops/catalogue/<product>/install`.

**System**, *admin*: HMC itself.

| Call | Request | Response |
|---|---|---|
| `GET system` | | **200** `{version, backup, monitoring, offsite, house, attention, api_tokens, scopes, recovery, pages}` |
| `GET system/web-access` | | **200** `{resources: [WebPolicy]}`; **503** host agent unavailable |
| `PUT system/web-access/<resource>` | `{source_ranges: [CIDR], revision}` | **200** WebPolicy plus `state: "written"`; **400** invalid or unknown resource; **409** stale revision; **503** agent unavailable |
| `POST system/update` | `{"tag"}`, one of `version.newer` | **202** `{tag, from}`: HMC restarts within a minute and puts `from` back if the new one is not healthy in 90 s; **400** not newer; **502** the host agent refused |
| `POST system/backup` | `{"action", "ref"}`, `action` one of `run`, `own`, `putback`, `release`, `delete`, `delete-volume` | **200** `{line, backup}`, `line` what was done in words; **400** |
| `POST api-tokens` | `{"name", "scopes": [scope]}` | **201** Token plus `token`, the text, shown once and never again; **400** |
| `PUT api-tokens/<id>/scopes` | `{"scopes": [scope]}` | **200** Token: the text the holder has keeps working; **400**; **404** unknown or revoked |
| `DELETE api-tokens/<id>` | | **200** Token, revoked |

- `version`: `{running, newer: [tag], error}`, `running` HMC's `VERSION`, `newer` the image tags
  it can move to, `error` why they could not be read, else null.
- WebPolicy (1.18): `{resource, source_ranges: [CIDR], revision}`. The identifier is opaque;
  only existing resources may be edited. `revision` is an opaque string returned by the read;
  the write must match it. CIDRs are canonical IPv4/IPv6 networks with no host bits;
  the list has between one and 64 entries, duplicates collapsed. One setting controls all
  Traefik routers for that resource. Authentication and other resources stay independent.
  `written` confirms the host's atomic file write, not live proxy acceptance; Traefik watches
  that file asynchronously. Policies match the connection address seen by Traefik, so allowing
  a proxy also allows clients behind it. Direct ports and tunnels bypassing Traefik are outside
  this setting. Non-admins receive 404 and signed-out callers 401, as for other System routes.
- `backup`, `monitoring`, `offsite`, `house`: HMC's own reports, as the System page shows them.
  `backup` and `monitoring` carry `mode` and `why` (§4 Registry); `offsite` carries `connected`
  and `state`, `house` carries `enabled`. Any other field a client may show and must otherwise ignore.
- `attention`: the `summary` of Attention, or null when it could not be read.
- Token: `{id, name, scopes, created_by, created, last_used, revoked}`, times ISO or null. The
  top-level `scopes` lists every scope HMC knows.
- `recovery`: `{set, at}`, whether a recovery code exists and when it was made (ISO or null).
- `pages`: `{policy, recovery, cloudflare, offsite, house}`, the HMC page for each setup that
  stays a web page: host policy, the recovery code, Cloudflare, off-site backup and house
  monitoring are rare, long, and carry secrets typed once, so a client opens them in a web view.

**Files**, *admin*: the host directories HMC's agent may show.

| Call | Request | Response |
|---|---|---|
| `GET files` | | **200** `{roots: [{name, path}]}` |
| `GET files/<root>` | `path` (query, `""` the root) | **200** Listing; **400** `{error}` refused by the agent |
| `GET files/<root>/download` | `path` | **200** the bytes, `application/octet-stream`, as an attachment |
| `POST files/<root>/upload` | multipart: `path`, one or more `file`, optional `overwrite=1` | **200** Listing; **400**; **413** over the upload limit |
| `POST files/<root>/act` | `{"action", "path", …}`: `mkdir {name}`, `rename {target, to}`, `delete {target}`, `chmod {target, mode}`, `chown {target, uid, gid}` | **200** Listing; **400** |

Listing: `{root, path, entries, truncated, readonly}`; an entry is `{name, type, size, mode, uid,
gid, owner, mtime, target}`, `type` `dir`, `file`, `link` or `other`, `mode` octal text, `mtime`
unix seconds, `target` only on a link. `readonly` is true where nothing may be written.

**Audit**, *admin*:

| Call | Request | Response |
|---|---|---|
| `GET audit/events` | filters `since`, `until`, `actor`, `action`, `target`, `result`; `before=<id>`, `limit` (default 100, at most 500) | **200** `{events: [Event], next}`, newest first; `next` the `before` of the next page, null at the end; **400** a filter HMC cannot read |
| `GET audit` | the same filters | **200** JSON Lines, oldest first, at most HMC's export cap (header `X-HMC-Truncated` when cut): the export a dashboard reads with an `audit.read` token |

Event: `{v, id, ts, actor, actor_kind, action, target, result, op, args_hash, src, …}`, HMC's
audit schema (`HMC/docs/audit.md`); a client shows what it knows and ignores the rest. `actor`
and `result` match exactly, `action` and `target` by prefix.

**Menu** (1.21): the administration menu as data. HMC's own settings search and other tools read it.

**Web only in phone apps**: People, Apps, Settings, System, the App Store
and every app's settings show HMC's web pages in a native client, signed in. A native client draws
none of it from this menu. For: a native copy drifts from the page it copies, and every change is
made twice. Native stays: the bar's search, upload, account, Attention and an app's own add, edit
and share forms. A native client's settings search reads `GET /_hmc/search/index` and opens the
entry's page at its field.

**`GET /_hmc/search/index`** (administrators; beside `/_hmc/api/`, with the same session or token):
**200** `{entries: [{label, path, href, hint?}]}`, never cached: every settings page and field by
name, never a value. `label`, `path` (the pages above it, as words) and `hint` are in the caller's
language; `href` is an address on this HMC, with `#hmc-find=<label>` where the entry is a field on the page. **401**
without a session, **404** for anyone else.

| Call | Request | Response |
|---|---|---|
| `GET menu` | | **200** `hm-menu/1` (`contract/hm-menu.schema.json`): what the caller may use; a person who is not an admin gets the Account section only |
| `GET menu/apps/<app>` | | **200** `{children: [Node]}`, one app's nodes, then (1.71) the app's own under `apps/hm/<app>/menu/`; *admin*, **404** an app HMC neither knows nor runs |
| any `registry/<app>/app/<path>` | as the node | (1.71) the app's answer, proxied; *admin*, **404** a method and path the app's menu does not name (a node's `commands` (2.7) are named), **502** the app does not answer |

A Node is `{id, title, kind, …}`. `id` is its semantic path (`apps/hm/<app>/secrets`,
`system/recovery`), stable across releases, unique in the menu: what a search result links to.
`title` and every `label` are texts per language as §13. Every path is relative to
`/_hmc/api/`, may name `{app}` (filled from the enclosing app) and, in a resource's item action,
`{id}`; a client calls it with the same token and conventions as the route it names. The kinds:

- **`group`**: `children`, or `load`, a path answering `{children}` that the client fetches when
  the group opens. An app's group always loads: `GET menu` never waits on an app.
- **`section`** (2.9), on any node of HMC's menu: a caption. Siblings in a row with the same
  `section` are drawn as one card under that caption (the web: `pages.group`'s heading over its
  rows; a native client: a list section). A node without `section` gets no caption. On an app's
  page HMC captions its own sections and, apart, the app's own top-level nodes with the app's name.
- **`settings`**: `schema` (answers `hm-settings/1`) and `config` (answers §6 `{values}`, saved
  with `PUT config`), one renderer for HMC's, an app's and a deployment's settings.
- **`facts`**: `read`, answering `{values: {key: text}}`, and `fields [{key, label}]` in order;
  read-only. A fact is never a secret. Optional `commands` (2.7), drawn as buttons under the
  values: each an action as a resource's, with a `path` that names no `{id}`; ids unique in the node.
  A command with a `form` may say `open: true` (2.13): its inputs are drawn under the values,
  its label on the submit button; at most one per node, and never with `confirm`.
  Optional `children` (2.10), `resource` or `log` nodes with ids under the node's: drawn in the
  same card after the values and commands, each under a rule and its title, read when the node is.
  A write from a child answers with the whole node again. For: a list that decides what the
  state shows (a proposal under a migration) is one page with that state, not a sibling row.
- **`form`**: `submit {method, path}` and `form`, a §13 action form; optional `read` answering
  `{values}`, the initial values (a `secret` input never has one).
- **`resource`**: `list`, answering `{items: [{id, title, facts}]}` (`facts` a `{key: text}`
  map), optional `create` (a `form` node's `submit` and `form`), and `actions`, each `{id,
  label, method, path, form}` as §13 with `{id}` the item's. Optional `commands` (2.7), drawn as
  buttons above the list: each an action of the same shape whose `path` names no `{id}`, acting on
  the list as a whole; ids unique in the node. An item may carry (2.10) `note`, a short text drawn
  as the row's second line, and `actions`, the ids of the node's actions it offers (absent: all).
  **A client draws each item as one row** (2.10): title, facts, then the actions at the row's end,
  wrapping under the facts only where the width runs out. An action whose `form` is one `string`
  input and which has no `confirm` is drawn inline: the input, prefilled with the item's fact of
  the same key (that fact is not drawn again), then its button. Optional `filters` (2.10), two at
  least, each `{id, label}`: a choice above the list; the client reads `list?filter=<id>`, the
  first filter when none is chosen, and the app answers the items that filter shows. For: a list
  of decisions is gone through row by row, and a value the person may change is the field itself,
  not a Change action asking again for what the row showed.
- **`log`**: `read`, answering `{lines: [text]}`, taking `?lines=<n>`.
- **`link`** (2.7): `href`, a page of HMC's own origin (it starts with `/_hmc/`, no scheme),
  which a native client opens in its web view; optional `sub`, a path as `read`, answering
  `{values: {sub: text}}`, a short count shown on the row. In an app's menu (2.10) `href` is
  relative (no leading `/`, no scheme), a page of the app itself, which HMC resolves against the
  app's address and opens in the same window. For: an app's menu page links back to the app's
  screen it serves, and that screen links to it.
- **`series`** (1.45): `read`, answering `{state, detail, start, end, step, series: [Series]}`;
  read when the node opens, never with the menu. Times are unix seconds, `step` the seconds
  between points. `state` is `ok`, or `off` (nothing measures) or `error` (the source did not
  answer), each with `detail` the reason in words and no series. A Series is `{id, title, unit,
  state, points}`: `id` a word unique in the answer, `title` a text per language, `unit` `%`,
  `bytes`, `bytes/s`, `s`, `up` (1 up, 0 down) or another word printed after the number; `state`
  `current`, `stale` (the newest point is older than the source's freshness) or `no data`;
  `points` `[[t, v]]` numbers, ascending by `t`, inside `start`..`end`, at most `(end − start) /
  step + 1`. **Where no sample exists there is no point**: a client breaks the line where two
  points lie more than two steps apart, draws nothing for `no data` and says so, and never draws a
  missing value as 0. Checked by `hmcontract.series_errors`. For: a person reads a trend from a
  line, not from a newest value and a range.

**`set`** and **`lines`** (1.36) are menu-form inputs only (not §13 views forms, not §6 settings).
`set` picks several of `choices` (optional `choices_labels` as §6); its value and `default` are a
JSON list of distinct entries of `choices`, in their order. `tree: true` (2.16, `set` only) makes
the choices `/`-separated paths drawn as a tree that unfolds, a label naming its node alone (the
last segment, with what the app counts under it); a tick is its node alone (2.17): a client may
tick the descendants with it, each left editable, and sends every ticked node. `lines` is a list of short texts,
edited one per line; its value and `default` are a JSON list of strings, each non-empty and
without a line break, and `max` (optional positive integer) bounds how many. The client trims
each line and drops empty ones before sending. HMC refuses (400) a value of the wrong shape, a
`set` entry not in `choices`, or more than `max` lines, and writes nothing. A client that does
not know either type leaves the form unoffered, so the web destination stays. For: a catalogue
app's setup form has several-of and line-list fields no other input type expresses.

A `form`, a `create` and an action may carry:

- **`confirm`** `{word, label}`: the change is destructive. The client asks the person to type
  `word` and sends it as the body's `confirm`; **HMC refuses (400) a body without it**, so a
  client that skips the question writes nothing.
- **`once`**: the key of the answer that is a secret shown once (a recovery code, a revealed
  value, a new passphrase). The client shows it, offers copy, never stores, logs or caches it,
  and forgets it when the sheet closes; HMC answers it with `Cache-Control: no-store`.
- **`poll`** `true`: the answer is **202** `{op}`, an app operation; the client polls
  `ops/apps/<app>/operations/<op>` until `finished`, then reads the node again.
- A household value (1.24) is chosen in a **`settings`** node, never a form: a §6 field
  declaring `ref` (`llm`) may take one of the `config` read's `refs` instead of a typed value
  (§6). A form input takes no `ref`, as a §13 form does not (1.24 withdrew
  the word from this list; nothing declared it).

Conventions. **Cancel sends nothing**: no read or write has a side effect, so a form closed
unsent leaves HMC as it was. A refused submit is **400** `{error}` with nothing written; the
client keeps the person's draft and shows `error`. **403** is never a menu answer: a node the
caller may not use is not in the menu, and its paths answer 404 as §4's *admin* routes do. A
**search** over the menu reads `id`, `title` and a form's `label` and `help` only, never a
`read`, so no value, secret or not, reaches an index. A route that changes how an app runs is an
`ops/*` route and takes the admin's Bearer only (App operations for an admin); the node says so
by naming the `ops/` path, and a client sends that route its Bearer as for every other.

The app nodes (1.21), in each app's group. `{app}` is the app; *HM* nodes need an enrolled app,
*run* nodes an app HMC runs (`owner: "hmc"`); a node that does not apply is absent.
Web access is not a node: it is §4 System `web-access` (1.18), whose resource is the app's name,
and a client draws it with its CIDR-list editor beside the app's nodes.

| id (under `apps/hm/<app>` or `apps/catalogue/<app>`) | kind | Routes |
|---|---|---|
| `status` | group | `status/facts` (facts, `ops/apps/{app}`) with the commands `rollback` (`POST ops/apps/{app}/rollback`) and, for an app other than `hmc` (*run*, 1.45), `start` (`POST ops/apps/{app}/start`; present while the unit is down), `stop` (`…/stop`, `confirm` word `stop`; present while it is up) and `restart` (`…/restart`, `confirm` word `restart`), each with `poll`; `status/update` (form, as App operations); and, for an app other than `hmc`, `status/metrics` (series, `ops/apps/{app}/metrics`), `status/limits` (form, `read` and `PUT ops/apps/{app}/limits`, `poll`) |
| `public-name` | form | `PATCH registry/{app}` `{label}`; read `registry/{app}/public-name` (*HM*) |
| `configuration` | settings | HMC's own stored values for the app, the rows of its `settings` (§6), read and written with `settings/config`'s rules (*HM*, `settings` declared) |
| `secrets` | resource | below (*run*) |
| `deployment` | settings | `ops/apps/{app}/deployment/schema`, `…/deployment/config` (*run*) |
| `router`, `trust` | facts | `registry/{app}/router`, `registry/{app}/trust` (*HM*) |
| `backup` | form | `PUT registry/{app}/backup` `{enrolled}`; read `registry/{app}/backup` (*HM*, or a catalogue app HMC deployed, 1.24) |
| `backup-schedule` | form | `PUT registry/{app}/backup/schedule` `{yaml}`; read `…/backup/schedule` (as `backup`, 1.24) |
| `backup-state` | facts | `registry/{app}/backup/state` (2.26); command `run` (`POST registry/{app}/backup/run`: zerobyte runs the schedule now) (as `backup`, 1.24) |
| `monitoring` | form | `PUT registry/{app}/monitoring` `{enrolled}`; read `registry/{app}/monitoring` (*HM*) |
| `keys` | group | a catalogue app whose entry holds an admin secret or a key (1.24): `keys/state` facts (`ops/apps/{app}/keys`) and, with a key step, `keys/create` (form, `POST ops/apps/{app}/key`, `poll`) |
| `logs` | log | `ops/apps/{app}/logs` (*run*) |
| `redeploy` | form | `POST ops/apps/{app}/reinstall` with `confirm` (*run*) |
| `unenroll` | form | `POST registry/{app}/unenroll` with `confirm` (*HM*) |

Start and Stop are offered by the state HMC last read; the route refuses the other (**400**,
nothing written), so a sheet opened before the state changed writes nothing. HMC itself has no
control nodes: Restart HMC is `system/host`. Stop and restart interrupt the app, so they ask
their word as Reboot does (1.45).

**An app's own nodes** (1.71). An app that declares `menu` (§1) answers `GET <menu>`
with the governor's token (`sub: "hmc"`, §8) as `{children: [Node]}`, the same Nodes as above
with four differences, all checked by `hmcontract.app_menu_errors`:

- **Ids are the app's own**: `reset`, `telegram`, `telegram/chats`, a child under its parent's as
  everywhere in the menu. HMC prefixes each with the app's group and `menu/`, so `reset` becomes
  `apps/hm/<app>/menu/reset`; search reaches it and nothing the app names can shadow an HMC node.
- **Paths are the app's own routes**, relative to its base as every path in §1, naming no
  `{app}`; `{id}` only in a resource's item action, as above. HMC rewrites each one (`load`,
  `read`, `list`, a `submit`'s and an action's `path`) to `registry/{app}/app/<path>`, so a client
  calls HMC exactly as for an HMC node and needs no code per app.
- **`place`** (2.1) on a top-level node: `plugins` puts it in the app's own card under the
  caption Plugins (2.12; before, in the Secrets and plugins section): a source it reads from or an
  exposure it serves (a calendar feed, an intake folder, a bot, a mailbox, a mail server), `status` (2.2) inside Status and update, under HMC's own facts (the app's facts and their commands, no page of its own; no `version`, HMC shows it), `observability`
  (2.2) in Observability (diagnostics), `app` or absent among the app's own nodes, the card HMC
  captions with the app's name (2.9). A child goes where its parent goes; `place` on a child
  is refused.
- **No `section`** (2.9): HMC captions the app's nodes itself.
- **Not every kind**: no `settings` node (an app's settings are HMC's since 1.65, the
  `configuration` node; a plugin's values are the app's, drawn as below) and no `poll` (that polls HMC's own operations). A long job answers at once
  and shows its progress in a node the app lists, a `resource` of jobs or a `log`.

**Plugins** (2.12). A plugin is set up by the app's admin in these nodes, for the household:
a `form` with `read` for its values (a `secret` input is write-only: `read` never returns it, and
an empty one keeps the stored value), a `resource` with `create` and item actions for a plugin
that has several (mailboxes, chats), and a command answering under `once` for a secret the person
must copy into a device (a generated password). The app checks every value it is sent and
answers 400 with the field's message. `blocks/plugins.md` has the shapes to reuse.

HMC fetches the menu when the app's group opens (§4 `GET menu/apps/<app>`) and appends the nodes
after its own. An app that does not answer within 5 s, or answers a body that fails the check,
adds nothing and the group still opens with HMC's nodes; HMC logs why. The menu search covers the
last valid answer, reading only ids, titles, labels and help as above.

**The proxy.** `registry/<app>/app/<path>` takes the method and path a node of the app's last
valid menu names (a `{id}` matches one path segment, a group's `load` and every read take GET),
for HMC's admin only; anything else is **404**, as for every *admin* route. HMC forwards the
request to `<app base>/<path>` with its query string and body unchanged, `Authorization: Bearer
<governor's token>`, and `X-HM-Actor: <the person's handle>`, which the app writes into its own
record of who did it and never treats as authority. The answer comes back unchanged; an app that
does not answer is **502** `{error}`. A node's `confirm` is checked by both: HMC refuses (400) a
body without the word before forwarding, and the app refuses it again, so neither door depends on
the other. An answer naming `once` goes out with `Cache-Control: no-store` whatever the app sent.

**The app's side.** The menu route and every route it names take the governor's token and refuse
a person's token (**403**), as `events` does: whether the person may act is HMC's decision,
already made. For: under HMC an app has no admin of its own to ask, and an admin page inside the
app is a second door into the household's controls. An app
that declares `menu` keeps no Administration page and no admin-only route outside it; its
working screens and Account (the person's own settings) stay.

**A `file` input** (1.71) is a menu-form input only: one file, with `accepts` (optional, as §13's
`file` input) and `max_bytes` (optional, positive integer). A form holding one is sent as
`multipart/form-data`: each `file` input a part named by its key with the file's name and type,
and every other value, `confirm` included, in one part named `body`, `application/json`, the
object the form would otherwise send. No input of such a form is keyed `body`. HMC refuses a file
over `max_bytes` or a type outside `accepts` with **400** before forwarding, and streams the rest
to the app without holding the whole file; without `max_bytes` HMC's own upload limit (`GET apps`
`upload`) applies. The app checks both again. A `file` input takes no `default`.

The Apps catalogue (1.23): `apps/store`, a group in Apps that loads `menu/catalogue`, a group per
product (`apps/store/<product>`, loading `menu/catalogue/<product>`). A product's nodes are
`about` (facts, `read` `ops/catalogue/<product>`) and, while it can be installed (not installed,
no `why`), `install` (form, `POST ops/catalogue/<product>/install`): an `enum` per app keyed by
the app's name, `choices` its Version `tags`, `default` the newest, and `restore` (`bool`) when
an opened copy holds its data. A product's nodes load one at a time because listing versions
asks its registry. There is no uninstall node here: uninstall is an app's
Redeploy.

| Call | Request | Response |
|---|---|---|
| `GET menu/catalogue` | | **200** `{children: [Node]}`, a group per product; *admin* |
| `GET menu/catalogue/<product>` | | **200** `{children: [Node]}`; *admin*; **404** a product not in the catalogue |

| Call | Request | Response |
|---|---|---|
| `GET ops/apps/<app>` | | **200** OpsApp, this app only, from HMC's cached read: never every app's; plus `values` `{tag, state, image, last_op}` as text, the `status` node's facts (1.21), and (1.45) `version` (the contract's) and `limits` (`memory 1Gi, cpu 500m`, or `none`) |
| `POST ops/apps/<app>/start` | `{}` | **202** `{op}`, an operation of kind `start`; **400** the app is running (1.45) |
| `POST ops/apps/<app>/stop`, `…/restart` | `{confirm}`, the word | **202** `{op}`; **400** without the word from a person's Bearer, nothing done; a scoped token (`apps.restart`) keeps its own confirmation and sends none (1.45) |
| `GET ops/apps/<app>/metrics` | | **200** a `series` read: `cpu` %, `memory` bytes, `net_rx` and `net_tx` bytes/s, `probe` s, `up`, and up to two of the app's declared gauges `app1`, `app2`, over 2 hours at most one point a minute. HMC also answers `items`, the same series as facts, for a client before 1.45. Bounded: each read 4 s, all 6 s (1.45) |
| `GET ops/apps/<app>/limits` | | **200** `{values: {memory, cpu}}`, `""` no limit (1.45) |
| `PUT ops/apps/<app>/limits` | `{memory, cpu}`, `<n>Mi`/`<n>Gi` and `<n>m`, `""` no limit | **202** `{op}`: saved and the running tag redeployed with them (kind `limits`, snapshot, health check and rollback as an update); **400** a value outside the patterns, zero, an unknown key, or the agent's plan refuses (a tmpfs needs a memory limit): nothing stored; **409** another operation runs (1.45) |
| `GET ops/apps/<app>/secrets` | | **200** `{items: [{id, title, facts: {updated}}], reveal}`: names and when each was written, never a value; `reveal` whether break-glass reveal is on |
| `POST ops/apps/<app>/secrets` | `{name, value}`, `name` a new `[A-Z_][A-Z0-9_]*` | **202** `{op}`; **400** |
| `PUT ops/apps/<app>/secrets/<name>` | `{value}` | **202** `{op}`: rolled back when the app does not start with it; **400** |
| `POST ops/apps/<app>/secrets/<name>/delete` | `{confirm: "delete"}`, the word the node declares | **202** `{op}`; **400** |
| `POST ops/apps/<app>/secrets/<name>/reveal` | `{passphrase, reason}` | **200** `{value}` (`once`), audited and sent to the Alarm chat; **400** passphrase or reason refused; **404** reveal is off |
| `GET ops/apps/<app>/deployment/schema` | | **200** `hm-settings/1`: `repository`, `memory`, `cpu`, `env` (NAME=value lines), `health_path`, `deadline_s` |
| `GET`/`PUT ops/apps/<app>/deployment/config` | `{"<key>": {"value"}}` | **200** `{values}`: saved, applied by the next update (`POST ops/apps/<app>/update` with the same tag); **400** all or nothing |
| `GET ops/apps/<app>/logs` | `lines` (default 200, at most 1000) | **200** `{lines}`; URL userinfo, bearer and basic credentials and `password=`/`token:`-shaped values masked as `<masked>` (1.45) |
| `POST ops/apps/<app>/reinstall` | `{tag, confirm: <app>, keep_data: true}` (unchanged; it always required `confirm`) | **202** `{op}`; **400** |
| `GET registry/<app>/router`, `…/trust` | | **200** `{values}`: the Traefik router and the sign-in trust settings HMC wrote for the app, as text |
| `POST registry/<app>/unenroll` | `{force, confirm: <app>}` | as Registry; **400** without `confirm` (1.21) |
| `GET registry/<app>/public-name` | | **200** `{values: {label}}`, `""` the app's own name (1.24) |
| `GET registry/<app>/backup`, `…/monitoring` | | **200** `{values: {enrolled}}`, a bool (1.24) |
| `GET registry/<app>/backup/state` | | **200** `{values: {cron, last, next}}`, the schedule and how the last copy ended, as text (2.26) |
| `GET registry/<app>/backup/schedule` | | **200** `{values: {yaml}}`, `""` while not enrolled (1.24) |
| `PUT registry/<app>/backup`, `…/backup/schedule`; `POST …/backup/run` | as Registry | **200**; for a catalogue app HMC deployed (no Registry detail) **200** `{values}` as the read (1.24); **400** `{error}` |
| `GET ops/apps/<app>/keys` | | **200** `{values: {admin, key}}`: `held`, `not held` or `none yet`, with when and the product's last word; never a value (1.24) |
| `POST ops/apps/<app>/key` | `{}` | **202** `{op}`: the entry's key step again, with the admin secret HMC holds; **400** no key step (1.24) |

For: one declaration rather than a list of pages. A declaration names the route and the form, so
a new fold reaches the phone without a client release; the `confirm`, `once` and `poll`
descriptors cover rare, destructive and typed-once folds.

The Settings and System nodes (1.22). `settings/household` is `settings/schema`, as before.
All of them are *admin*, and the System ones take the admin's own Bearer only (an API token
gets 404, as App operations): they change the host, not an app's data.

| id | kind | Routes |
|---|---|---|
| `settings/models/tier` | form | `GET models/tier` read, `PUT models/tier` |
| `settings/models/engine` | facts | `GET models/engine`; command `pull` (`POST models/pull`) |
| `settings/models/purposes` | settings | `models/schema`, `models/config` |
| `settings/models/catalogue` | resource | `models/catalogue`; action `price` (1.45), action `remove` (`DELETE models/catalogue/<id>`, refused while in use) and `create` (`POST models/catalogue`: `backend`, `model`, `functions` a `set`, optional prices) |
| `settings/models/apps` | group | `load` `menu/models/apps`: per function an app declares, `settings/models/apps/<word>` (resource, `models/choices/<word>`; action `set`) (1.45) |
| `settings/models/measurement` | facts | `GET models/measurement` (1.45); command `measure` (`POST tasks/benchmark`) |
| `settings/routing` | group | `load` `menu/routing` (1.45) |
| `settings/routing/overview` | resource | `routing/rulesets`; `create` `POST routing/rulesets` (absent while no app declares `classify` or none `ingest`) |
| `settings/routing/rules` | group | a group per rule, `settings/routing/rules/<id>`, loading `menu/routing/rules/<id>` |
| `settings/routing/rules/<id>/readiness` | facts | `GET routing/rulesets/<id>`; commands `measure` (`POST …/measure/<revision>`, titled Measure, Measure again or Retry; absent while a measurement is queued or running), `start` (`POST …/start/<revision>/<measurement>`; present only while the rule is Trying with a current measurement that qualifies), `stop` (`POST …/stop/<revision>`; absent while Stopped). A kind rule's node carries its own actions (*Kind rules*) as commands the same way |
| `settings/routing/rules/<id>/preview` | resource | `routing/rulesets/<id>/preview`, no actions |
| `system/host/state` | facts | `GET system/host`; commands `reboot`, `shutdown` (each with `confirm` its own word), `restart-hmc`, `cancel` |
| `system/policy` | form | `GET system/policy` read, `PUT system/policy` |
| `system/policy-passphrase` | form | `POST system/policy/passphrase` |
| `system/recovery` | form | `GET system/recovery` read, `POST system/recovery` with `confirm` `new`, `once` `code` |
| `system/cloudflare` | form | `GET system/cloudflare` read, `PUT system/cloudflare` |
| `system/offsite/state` | facts | `GET system/offsite` |
| `system/offsite/targets` | resource | `system/offsite/targets`; actions `disconnect`, `recreate`, each with `confirm` its own word; commands, the first two while Drive is not connected: `gdrive` (`POST system/offsite/gdrive/connect`), `gdrive-cancel` (`…/cancel`), `gdrive-client-remove` (`POST system/offsite/gdrive/client/delete`, `confirm` `delete`) |
| `system/offsite/schedules` | resource | `system/offsite/schedules`; action `set`, one `bool` per connected target (absent with none) |
| `system/offsite/gdrive-client` | form | `PUT system/offsite/gdrive/client` |
| `system/offsite/s3`, `…/sftp`, `…/mega` | form | `POST system/offsite/connect/<kind>` (absent once connected) |
| `system/monitoring` | form | `GET system/monitoring` read, `PUT system/monitoring` |
| `system/house` | resource | `system/house`; `create` asks the model; actions `accept`, `reject`; command `accept-chosen` (`POST system/house/accept-chosen`) |
| `system/space/state` | facts | `GET system/space`; command `measure` (`POST system/space/measure`) |
| `system/space/cleanable` | resource | `system/space/cleanable`; action `clean` with `confirm` `clean` |
| `system/space/unused-images`, `…/stopped-containers` | resource | `system/space/manual/<class>`; action `clean` with `confirm` the class name (`unused_images`, `stopped_containers`) |
| `system/space/settings` | settings | `system/space/settings/schema`, `system/space/settings/config` |

| Call | Request | Response |
|---|---|---|
| `GET models/tier` | | **200** `{values: {tier, ollama}}` |
| `PUT models/tier` | `{tier, ollama}`, `tier` one of `full`, `light`, `external`, `off`; `ollama` a URL or empty (a local tier then takes the Ollama HMC deploys) | **200** `{values, warning}`: every purpose rewritten for the tier and handed to the apps that declare it, the tier's models pulled; **400** |
| `GET models/engine` | | **200** `{values: {state, model, missing}}` as text: the local engine's pull, and the tier's models Ollama lacks |
| `POST models/pull` | `{}` | **200** `{started: true}`; **400** not a local tier, or a pull is running |
| `GET models/schema` | | **200** `hm-settings/1`: per purpose (§10) `<word>` (`text-extract`) of type `purpose`, `ref` `ai/<purpose>`, and `<word>-local` (`bool`, local only) |
| `GET`/`PUT models/config` | §6 | **200** `{values}`; **400** all or nothing: a cloud backend on a local-only purpose, a model name, an Ollama row without an endpoint. Saved rows are handed to the apps that declare them |
| `GET models/catalogue` | | **200** `{items}` (1.45): per model `id` `<backend>:<model>` (a character outside `[A-Za-z0-9._:-]` as `~`; stable, matched not decoded), `title` the model, `facts` `backend`, `privacy`, `local`, `key`, `currency`, `price`, `price_as_of`, `speed`, `power` (with its source), `functions`, and per function `capability_<word>` (`<value> <metric>, <date>` or `unmeasured`) and `cost_<word>` (per 1000 jobs, its currency named). Nothing measured reads `unmeasured`, never 0 |
| `PUT models/catalogue/<id>/price` | `{price_in, price_out, as_of}`, per 1M tokens in the household currency, `as_of` empty for today | **200** `{done, changed}`; **400** a local model, a half or unreadable price, nothing stored; **404** an id not in the catalogue |
| `GET menu/models/apps` | | **200** `{children}`; the `set` form's `choice` is an `enum` of `default`, the catalogue's ids for that function (best measured first) and `off` |
| `GET models/choices/<word>` | | **200** `{items}`: per app declaring the function, `facts` `choice` (`own` or `household default`), `model`, `model_id`, `local_only`, `local_only_from`, `cloud`, `privacy`, `cost`, `handed_over` |
| `PUT models/choices/<word>/<app>` | `{choice, local_only}` | **200** `{done, changed, pushed, facts}`: the app's own model, stored for that app alone and read by it from App state, or back to the household default; **400** a cloud model while local only, a model not listed for the function, a provider without a key: nothing stored or sent; **404** an app not declaring it |
| `POST tasks/benchmark` | `{}` | **202** `{job}`; **400** while one is queued or running (one at a time). A client re-reads `settings/models/measurement` for progress; `poll` is not used, because it names an app operation and this is an HMC job |
| `GET models/measurement` | | **200** `{values: {state, progress, finished, result}}`: the newest measurement; `progress` `<phase> (<n> of <total>)`; `result` per model its figures or `unmeasured, <why>` |
| `GET menu/routing` | | **200** `{children}` (1.45) |
| `GET menu/routing/rules/<id>` | | **200** `{children}`; **404** no such rule |
| `GET routing/rulesets` | | **200** `{items}`: per rule `id`, `title` its name, `facts` `state` (`Trying`, `Live`, `Stopped`), `readiness` (`Not measured`, `Check again`, or a percentage, `100%` when it qualifies), `route` (`<source> → <destination>`, and `· <hint>` when the rule names one, 1.48) |
| `POST routing/rulesets` | `{id, label, source, target, prompts, examples}`: `id` a lowercase word not in use, `source` an app declaring `classify`, `target` one declaring `ingest`, `prompts` and `examples` `lines` (examples `hm://` addresses); prompts or examples non-empty; optional `hint` (1.48), one of the target's `hints`, sent with every copy; `target` may equal `source` only with a `hint` from the target's `ingest.labels` | **200** `{done, values}` (the rule's facts): the rule starts Trying; **400** an id in use, a bad address or line, an unknown app: nothing stored. Editing a rule stays `PUT routing/rulesets/<id>` |
| `GET routing/rulesets/<id>` | | **200** `{values}` as text: `state`, `readiness`, `route`, `threshold`, `recall`, `would_copy` (`<n> of <m>`; the three empty unless the measurement is current), `measurement` (`none yet`, the running phase with its counts, or the finished state with HMC's own reason) |
| `GET routing/rulesets/<id>/preview` | | **200** `{items}`: at most 5 items the current measurement would copy, `title` the item's label, `facts` `address`; empty while the measurement is stale or missing |
| `POST routing/rulesets/<id>/measure/<revision>`, `…/stop/<revision>`, `…/start/<revision>/<measurement>` | `{}` | **200** `{done, values}`; **400** `{error}` the revision or measurement is not current, or (start) the rule does not qualify: nothing written; **404** another action, or a measurement on measure or stop |
| `GET system/policy` | | **200** `{values}`: the agent's host policy, each list comma separated (`registries`, `rootful`, `host_network`, `middlewares`), `postgres_image`, `cloudflared_image`, `passphrase_set` |
| `PUT system/policy` | the same keys and `passphrase` | **200** `{values, changed}`; **400** the agent refused (passphrase, value), nothing written. The passphrase goes to the agent only |
| `POST system/policy/passphrase` | `{passphrase, new_passphrase}` | **200** `{}`; **400** |
| `GET system/recovery` | | **200** `{values: {made}}`: when the current recovery code was made |
| `POST system/recovery` | `{passphrase, confirm: "new"}` | **200** `{code}` (`once`): the old code stops working; **400** not the admin's passphrase |
| `GET system/cloudflare` | | **200** `{values: {zone, token, checked}}`, `token` a fingerprint |
| `PUT system/cloudflare` | `{zone, token}`; an empty `token` checks the kept one again | **200** `{values}`: kept only after it proves every permission; **400** `{error, missing}` |
| `GET system/offsite` | | **200** `{values}`: `mode`, a state per target (`gdrive`, `s3`, `sftp`, `mega`), `device` (Drive's code and address while one waits for approval), `sftp_public` (the key to authorise) |
| `GET system/offsite/targets` | | **200** `{items}`: each target with `facts {state, where}` |
| `POST system/offsite/targets/<kind>/disconnect`, `…/recreate` | `{confirm: "disconnect"}`, `{confirm: "recreate"}` | **200** `{done}`; **400** |
| `GET system/offsite/schedules` | | **200** `{items}`: each backup schedule, `facts` per connected target `on` or `off`, and `size` |
| `PUT system/offsite/schedules/<id>` | `{"<kind>": bool}` per connected target | **200** `{done}`: this schedule's copies; mirrors HMC did not add are kept |
| `PUT system/offsite/gdrive/client` | `{client_id, client_secret}` | **200** `{done}`; **400** |
| `POST system/offsite/gdrive/client/delete` | `{confirm: "delete"}` | **200** `{done}` |
| `POST system/offsite/gdrive/connect`, `…/cancel` | `{}` | **200** `{done}`: Drive's device code then shows in `system/offsite`'s `device` until approved |
| `POST system/offsite/connect/<kind>` | S3 `{endpoint, bucket, access_key_id, secret_access_key, restic_password}`; SFTP `{host, port, user, path, known_hosts, restic_password}`; MEGA `{mega_user, mega_password, mega_code, restic_password}`. `restic_password` opens an existing repository, empty makes a new one | **200** `{done}`; **400** |
| `GET system/monitoring` | | **200** `{values: {state, detail, apps}}` |
| `PUT system/monitoring` | `{enrolled}` | **200** `{values}`: HMC monitored with its dashboards, or stopped; **400** |
| `GET system/house` | | **200** `{items}`: proposed and accepted House checks, `facts {job, state, reason}` |
| `POST system/house/ask` | `{scope}`, `all` (propose checks) or `chosen` (pick among them) | **200** `{started}`: the proposal fills in the background; **400** no text model |
| `POST system/house/<id>/accept`, `…/reject` | `{}` | **200** `{done}`: written to Grafana at once; **400** |
| `POST system/house/accept-chosen` | `{}` | **200** `{done}` |
| `GET system/space` | | **200** `{values: {measured, state, filesystems, images, apps, journal, last_cleanup}}` as text, from the last measurement (no disk walk on a read; works with the agent down) |
| `POST system/space/measure` | `{}` | **200** `{started}` |
| `GET system/space/cleanable` | | **200** `{items}`: the safe classes `dangling`, `old_images`, `journal`, `facts {count, bytes}`; the weekly job runs these |
| `GET system/space/manual/<class>` | | **200** `{items}`: one row, the manual class, with its consequence; **404** another class |
| `POST system/space/cleanable/<class>/clean` | `{confirm: "clean"}` | **200** `{started}`; **400** wrong word, or a space job running |
| `POST system/space/manual/<class>/<class>/clean` | `{confirm: "<class>"}` | **200** `{started}`; the host agent refuses a manual class from anything but a person's request |
| `GET system/space/settings/schema`, `GET`/`PUT …/config` | §6 | `space.auto` (`off`, `daily`, `weekly`), `space.image_days`, `space.keep_tags`, `space.journal_max`, `space.warn_percent` |

Models (1.45): native Settings shows and changes the catalogue, per-app choices and prices, and
starts a measurement. Routing (1.45; the journey is HMC `docs/routing-journey.md`): a rule's nodes load when its group opens, so what they offer is the
rule's state at that moment, and each write names the rule's revision in its path (Start copying
also the measurement it starts from): a sheet opened before the rule changed is refused, **400**,
and writes nothing. The web card carries the revision as a hidden field and a menu form has no
hidden input; a path the server wrote at load time does the same without a new input type.
Routing's metadata is rule and app names only: a word, an example, an item or a score is never in
`GET menu` or a loaded group, only in a read, so no search index holds one.

In the System section every fold is rare; each destructive one names its word (`confirm`), each
shown-once secret its key (`once`); a passphrase travels in the body to the one check that reads
it, never into a `read`, the audit line or a search.

**App operations**: `/_hmc/api/ops/*`, which `hmctl` uses.

| Call | Request | Response |
|---|---|---|
| `GET ops/apps` | | **200** `{apps: [OpsApp]}`; **502** HMC's host agent is down |
| `POST ops/apps/<app>/update` | `{"tag"}` | **202** `{op}`; **409** busy; **404** an app HMC does not run |
| `POST ops/apps/<app>/refresh` | `{"tag", "choices": {key: "mine" or "shipped"}}` | **202** `{op}`: as update, for an image with an HMC label |
| `POST ops/apps/<app>/rollback`, `…/restart` | | **202** `{op}` |
| `GET ops/apps/<app>/operations` | | **200** `{operations: [Operation]}`, the last ten |
| `GET ops/apps/<app>/operations/<op>` | | **200** Operation; **404** |
| `GET ops/catalogue` | | **200** `{catalogue: [Product]}` |
| `GET ops/catalogue/<product>` | | **200** `{values, installed, why, versions: [Version]}` (1.23): `values` the product's facts as text (`state`, `summary`, `apps`, `cannot`); **404** |
| `POST ops/catalogue/<product>/install` | `{"carry": {}, "keys": {}, "restore": bool, "<app>": "<tag>"}`, all optional | **202** `{product, apps}`; **400** a tag that is `latest` or names no app of the product; **409** `why`, or an install is running |

Version (1.23): `{app, repo, pinned, tags, default, error}`. `tags` are the image's releases its
registry lists, shaped as the entry's `pinned` tag (digit runs compared as numbers, so rc,
nightly and variant tags are left out), newest first, `pinned` always among them; `default` the
newest; `error` why the registry could not be listed, then `tags` is `[pinned]`. The operator
chooses the version: HMC lists a third-party registry and does not police what the
product publishes, and an app's Update and Redeploy offer the same list. `latest` is refused
because an update and a rollback need a version that stays put. An app without a tag in the
install body runs `pinned`.

OpsApp: `{app, owner, image, tag, state, busy, tags_available, last_op}`: `owner` `hmc` or
`hand` (HMC cannot act on a hand app: no tags), `state` `running` or `down`, `last_op` an
Operation or null. Operation: `{op, app, kind, who, from_image, to_image, state, detail,
snapshot, started, finished}`, times unix seconds (as before 1.12), `state` `running`,
`ok`, `rolled_back`, `unhealthy`, `failed` or `stopped`. A client polls the operation until `finished` is set.
HMC has more ops routes (manifest, move, reinstall, uninstall); they are HMC's own, not contract.

**App operations for an admin**: `/_hmc/api/ops/*` also takes an admin person's
access token, **as `Authorization: Bearer` only, never the cookie**, with every scope; the audit
names the person. Every mounted app's script runs on HMC's origin and its requests carry
`hm_access`, so a cookie accepted here would let any app's page update or remove every app; a
script cannot read the HttpOnly cookie to make a header. `hmc_` API tokens work as before.
A **valid access token of a person who is not an admin** answers **404** here, as every *admin*
route of the person API does; **401** stays for a token that is missing, expired or bad. For: §5
makes a client renew on a 401 and then treat the session as signed out, so a 401 for a valid
non-admin session would sign that person out of every screen.

Cookies: `hm_access` `Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=900` and `hm_refresh`
`Path=/_hmc/; HttpOnly; Secure; SameSite=Strict`. The refresh cookie's path is the point: **no app
backend ever receives the long-lived credential.** (The mock omits `Secure` because it runs on
plain HTTP.) A native client keeps `refresh_token` in the Keychain, never the access token beyond
its life.

**A native client's web view gets hm_access only** (1.9). A native client that shows a mounted app in a
web view sets **`hm_access` only** in the web view's cookie store (same attributes as above) and
re-sets it from its own session before it expires. It never gives the web view `hm_refresh`:
refresh tokens rotate, and a second holder of the same family gets the family revoked. A browser
app must therefore treat a `refresh` 401 while its `hm_access` still works (`GET me` is 200) as
"refresh is someone else's", not as "HMC down"; `<hm-bar>` does.

Browser apps never call `refresh` themselves; `<hm-bar>` does (`ui/hm-bar.js`).

### The sync board (1.66)

One photo-library policy per person, kept by HMC and shared by every device of that account
(a board of rows, with three presets that fill it). HMC is the
one store; a device and the photo app read it, neither keeps its own copy as the authority. Any
signed-in person, about themselves; another person's board is never readable.

| Route | Body | Answer |
|---|---|---|
| `GET sync-board` | none | **200** Board |
| `PUT sync-board` | `If-Match: "<revision>"`; JSON, every key optional: `preset`, `sync`, `rows: {<row>: <value>}`, `cleanup: {after_days, keep_favourites}` | **200** Board; **400** `{error}` nothing written; **412** `{error, current: Board}`; **428** no `If-Match` |
| `PUT sync-board/devices/<device>` | `{name, last_run}` | **200** the Device row; **400** bad `device` or `last_run` |

**Board**: `{revision, updated, app, sync, preset, rows, cleanup, devices}`.

- **`revision`** an integer, `0` until the person first saves. A client that reads `0` asks during
  its first upload onboarding and saves the answer with `If-Match: "0"`; a client that reads more
  than `0` never asks again, on any device. Every saved change adds one.
- **`updated`** ISO 8601 UTC of the last save, null at `0`.
- **`app`** the photo app the board drives, an `app` of `GET apps` that declares `photo_sync`
  (§17), else null: no photo app, nothing to sync, and every row's `allowed` is `["off"]`.
- **`sync`** `false` is upload only, the behaviour before 1.66, and the default. `true` lets the
  rows act.
- **`preset`** `equal`, `hmfoto_primary`, `device_primary` when the rows and `cleanup` are exactly
  that preset's (after clamping, below), else `custom`.
- **`rows`** an object keyed by row id. 1.66 defines `new_items`, `new_albums`,
  `album_contents`, `deleted_items`, `deleted_albums`. Each is `{value, allowed, since}`:
  - `value` one of `off`, `to_hmfoto` (device to the photo app), `to_device` (photo app to the
    device), `both`;
  - `allowed` the values the photo app supports for this row now, from its `photo_sync`
    declaration (§17); `off` always. 1.66 never allows `to_device` or `both` for `new_items`:
    an item made in the photo app is not copied onto a phone;
  - `since` ISO 8601 UTC when `value` last changed, null while `off`. **The activation
    baseline**: a row acts only on changes made at or after its `since`. Turning a row off and on
    again, or a preset that changes it, moves `since`, so an earlier delete is never replayed.
- **`cleanup`** `{after_days, keep_favourites, since}`: free up space on a device for items
  delivered to the photo app at least `after_days` days ago (null: off, the default; else an
  integer 1 to 3650), skipping favourites while `keep_favourites` (default `true`). `since` as a
  row's. Each device applies it to its own library; what qualifies is §17 `proof`.
- **`devices`** `[{device, name, last_run, seen}]`, the account's devices that reported, newest
  `seen` first. `last_run` `{kind, finished, uploaded, deleted, freed, freed_bytes, failed}` or
  null: `kind` one of `sync`, `force`, `check`; `finished` ISO 8601 UTC; the rest integers.

**Writes.** A `PUT` names only what changes; a row it does not name keeps its value and `since`.
`preset` is applied first, then `sync`, `rows` and `cleanup` on top, so a client can pick a preset
and adjust one row in one save. A value not in that row's `allowed`, an unknown row id or preset,
or an `after_days` outside 1 to 3650 is **400**. A stale `If-Match` is **412** with the current
Board: the client shows it and the person saves again; nothing is merged for them.

**Presets** fill every row, then clamp each value to its `allowed` (`both` keeps the allowed
direction, else `off`; a lone direction not allowed becomes `off`):

| Row | `equal` | `hmfoto_primary` | `device_primary` |
|---|---|---|---|
| `new_items` | `to_hmfoto` | `to_hmfoto` | `to_hmfoto` |
| `new_albums` | `both` | `both` | `to_hmfoto` |
| `album_contents` | `both` | `both` | `to_hmfoto` |
| `deleted_items` | `both` | `to_device` | `to_hmfoto` |
| `deleted_albums` | `both` | `to_device` | `to_hmfoto` |
| `cleanup.after_days` | null | 30 | null |

**Device row.** `<device>` is the client's install id, opaque, 1 to 64 characters of
`[A-Za-z0-9._-]`; `name` at most 80 characters. It is the caller's own: the same id under
another person is another row. A device's last run belongs to it; no device writes another's.

**As a client.** Offer the board where `GET apps` answers `contract` 1.66 or later; before that,
or with `sync: false`, keep the upload-only behaviour. Read the board before every run and send
its `revision` with every destructive request (§17); a stale one is refused there, so an offline
device never deletes under an old policy. A row id or value the client does not know is shown as
needing an update and never written. The same board is HMC's page `/_hmc/sync`, usable at phone
width in a mounted web view.

**To the photo app.** App state (§4 App state) carries `sync_boards`:
`{<sub>: {revision, sync, rows: {<row>: {value, since}}, cleanup: {after_days, keep_favourites,
since}}}` for every person with a saved board, and HMC answers a held `wait` the moment one
changes. The photo app gates every board-driven action on it (§17).

### App state (1.65)

HMC is the one store of an app's settings
and people, and the app pulls them. Nothing is pushed into an app.

**The app key.** HMC mints one per app when it installs it: `hma_` and 43 base64url characters.
It reaches the app as `<PREFIX>_HMC_APP_KEY` in the pod's secret, with `<PREFIX>_HMC_URL`, HMC's
origin as the app reaches it. HMC keeps only its hash and mints a new one at every Update. It is
sent as `Authorization: Bearer`, accepted on `app/` routes only, and names its app: there is no
`<app>` in the path.

| Call | Request | Response |
|---|---|---|
| `GET app/state[?wait=<s>]` | app key; optional `If-None-Match: "<version>"` | **200** State with `ETag: "<version>"`; **304** the version is current (after `wait`, see below); **401** no key, an unknown or a replaced one |

**State**: `{"version", "settings": {<key>: value}, "people": [{"handle", "display", "email",
"level"}], "household": [{"handle", "display", "sign_in"[, "birth_date"]}][, "siblings": [{"app",
"label"}]]}`.

- `version` is opaque: compare it, never parse it. It changes when any value or person changes.
- `settings` has every key the document declares. A `secret` carries its **value**: this is the
  one route that hands a secret out, to the app that declared it. The app keeps it **in memory
  only**, never in its database, a log or a backup. A key with no value is `null`.
- `people` are those whose level in this app is `user` or `admin`; `email` is `null` when unset.
  The app may draw them (a share list, an owner's name); who may use it is the token's `apps`.
- `household` (2.1) is every enabled person HMC holds, whatever their level in this app, with
  `sign_in: false` for one who never signs in (a child). It names whom a connection concerns: a
  person's connection (a school login, a mail account) records the handles its data is about, and
  what the app reads through it carries them, so the app can later show one person's part. An app
  never treats a `household` entry as a user; only `people` and the token are.
  An entry carries `birth_date` (2.11, `YYYY-MM-DD` or `null` while unset, §4 Profile) only for an
  app whose `profile` declares `birth_date`; HMC never sends a profile field an app did not declare.
- `siblings` (2.24), only for an app declaring `file`: the other instances of its product its
  items can be sent to (§4 *Send to*), `app` the instance's name and `label` its display name;
  `[]` when there is none. It is in the version, so an instance added or removed wakes the poll.

**Changes reach the app by long poll.** With `If-None-Match` and `wait` (seconds, at most 55),
HMC holds the request while the version is current and answers 200 the moment it changes, or 304
when `wait` runs out; the app asks again at once. Without `wait` it answers at once. For: HMC is
not in the request path (Traefik routes `/<app>` to the app directly), so a header on proxied
requests has nothing to ride on, and a push is what this section removes. At start the app serves
at once and fetches in the background, retrying, with every value unset until the first copy;
once it holds a copy it keeps using it while HMC is away. For: HMC reads the document from the
running app at every Update and answers `app/state` only once that document declares `settings`,
so an app that waited for HMC before serving would never be read and get 401 for ever.

## 5. Errors

Non-2xx bodies are `{"error": "<text>"}`. 401 means "sign in again", 403 means "signed in, not
allowed here". A client must not retry a 401 more than once through `refresh`.

**A client's session** (§14). These change nothing on the wire; they are what every native SDK does with it:

- The refresh token lives in the platform's credential store; the access token only in memory.
- An access token with **fewer than 30 seconds** left is renewed before it is sent, not sent to die.
- On a **401** the client renews **once** through `refresh` and retries the call **once**.
- A `refresh` **401** ends the session: the client forgets the refresh token and reports
  "sign in again". Any other failure of `refresh` (5xx, a timeout) is not a sign-out: the token is
  kept and the error reported. For: a server restart must not sign every phone out.
- Callers that need a renewal at the same time **share one** `refresh`. Clients that share one
  credential store (an app and its share extension, two processes) **serialize** their refreshes
  under one lock and read the store inside it. For: refresh tokens rotate, so two refreshes of
  the same token revoke each other (§4).

## 6. Settings items, `hm-settings/1`

The app's settings are the `settings` array of its document (§1), required. HMC stores every value
and the app reads them from §4 App state; the app serves no settings route and keeps no second
store. HMC's own `settings/schema` (§4) is the same document shape.

**Secrets are held by HMC sealed and served to the app that declared them** (§4 App state: the one
route that hands a secret out). HMC keeps the value and its fingerprint; the app keeps it in memory
only. For: the app is no second place a secret lives, so nothing has to be pushed or read back.

**A plugin's values are the app's** (2.12, §4 Menu *Plugins*): the app stores them, a secret sealed
with a deploy secret HMC generates, and they are not settings items. Central values (`ref`) and
deploy secrets stay HMC's. For: the code that uses a plugin is the code that validates and draws
it.

The items follow `hm-settings.schema.json`:

```
{"schema": "hm-settings/1", "settings": [
  {"key": "openai_key", "layer": "instance", "type": "secret", "ref": "llm",
   "label": "OpenAI key", "help": "...", "group": "ai"}, ...]}
```

In the document the array stands alone as `settings`; HMC's `settings/schema` wraps it as above.

| field | |
|---|---|
| `key` | word, stable: renaming it orphans HMC's holding |
| `layer` | `deploy` (read-only, shown for context) or `instance` (writable) |
| `type` | `string` `int` `bool` `enum` `url` `secret` `purpose` (1.6, §10) `location` (1.35, below) `costs` (1.42, §10) |
| `choices` | required for `enum` and `purpose` (the backends the app supports), absent otherwise. Optional (2.27) on a purpose with ref `ai/text.*` or `ai/vision.*`: absent, the value may name any backend, and the app accepts it as it comes; HMC ignores the list of an app that declares `ai.gateway` |
| `default` | never for `secret` |
| `ref` | the reference kind the setting accepts: `llm` (the OpenAI key), `llm/openai`, `llm/anthropic`, `llm/gemini` (2.15, the key of that provider; from 2.21 HMC hands none of them to an app, §10), `hm/timezone`, `hm/language`, `hm/theme`, `ai/<purpose>` (1.6), `hm/location` (1.35), `ai/costs` (1.42) |
| `label`, `help` | the app's own words, in its own language negotiation |
| `group` | fold id, so HMC renders the app's own grouping |
| `place` | (2.1) `app` or absent, the same: the item is among the app's settings. `plugins` is refused (2.28); a plugin's values are the app's own menu nodes (§4). A `secret` is drawn in the app's Plugins card, and an item with a central `ref` is not drawn in the app at all (HMC Settings holds it) |
| `choices_labels` | (1.34) enum only: `{value: shown name}`, for values that are codes (`DE` → Germany); each key one of `choices` |
| `depends_on` | (1.34) another key of the document: this field is off while that one is empty, and emptying that one empties this one, so a form fills top down |
| `choices_url` | (1.34) string only: a path on the same origin, `{key}` replaced by that key's current value (URL-encoded); `GET` answers `{"choices": [{"value": v, "fills": {"<key>": v}}]}`. The client offers them as a searchable list; picking one writes each `fills` value into that key's field, which stays editable. The server refuses a value not in the list |
| `action` | (1.34) `{label, url, sends}` on a writable `string`, `int` or `url`: a button beside the field. `POST url` with `{"<key>": current value}` for each key in `sends` (only those) answers **200** `{"value": v, "note": "..."}`: the client puts `v` in the field **unsaved** and shows `note`; the user edits and saves as usual. 4xx/5xx `{"error"}` is shown and the field kept |

Calls to `choices_url` and `action.url` carry the person's token (§3) or, when HMC makes the call
for an admin editing the form, the governor's (§8).

**`location`** (1.35) is the household's home, always `"ref": "hm/location"`, and that ref only
fits this type. Its value is a Location:

```
{"precision": "city", "lat": 48.137, "lon": 11.575, "radius_m": 8000,
 "country": "DE", "region": "DE-BY", "city": "Munich", "timezone": "Europe/Berlin"}
```

`precision` is `none`, `country`, `city`, `postcode` or `address`, the deepest level the household
gave a position for; `radius_m` is how far the true place may be from the point. With `none` the
object has no other field. `region` (2.28) is the city's ISO 3166-2 subdivision, absent where HMC
does not know it: an app that needs it then asks its admin rather than guessing. **The postcode and address text never leave HMC**: an app learns how
close, not what was typed. An app draws the point with its circle, or a pin when the radius is
small at its scale, and treats it as read-only (`owner: "hmc"`); a client that does not know the
type shows it read-only too.

`bots[].settings` in the document names which keys are that bot's; each must be declared here.

**Values.** HMC's own settings, the models and space settings and an app's `configuration` node
(§4) read as `{"values": {"<key>": {"value": v, "ref": "<id>"|null}}}`; a `secret` has **no
`value`**: `{"set": true, "fp": "<12 hex>"}` or `{"set": false}`, `fp` the first 12 hex of SHA-256
over the UTF-8 value. They write `PUT {"<key>": {"value": v, "ref": "<id>"|null}}` and check the
whole body first: an unknown key, a `deploy` key, a wrong type, a value outside
`choices` or a `ref` of another kind refuses it with 400 and stores nothing. **The schema's `ref`
is a kind, the write's `ref` is an id of that kind**: HMC stores `llm/openai` for a setting
declared `"ref": "llm"`. An id is of kind K when it equals K or starts with `K/` (not "the part
before the first `/`": `hm/timezone` is itself a kind). Comparing the id with the kind refused
every central key with 400.

**Household values (1.24).** The read of an app's settings also carries `refs`,
`{"<kind>": [{id, title}]}` for each `ref` kind the app declares: the household values of that kind,
an empty list when there is none, ids and titles only, never a value. A write entry `{"ref":
"<id>"}` puts the key on that household value, and HMC keeps it in step when that value changes;
the app sees only the resulting value in App state. Every `ref` is checked before anything is
stored (**400** an id not in `refs` for that key's kind).

**A value is HMC's, never the app's.** The app may show a setting read-only, "managed in HMC", and
has no write route for a declared setting at all: a read-only page over a route that still writes
lets an older page, a script or a second tab overwrite HMC's value.

`contract-check` validates the `settings` items against `hm-settings.schema.json`. The reference is
`tools/mock-hmc`'s demo app.

## 7. Access levels

The token carries no role of its own; it carries `apps` (§3), `{"<app>": "user" | "admin"}`, every
app the person may open and their level in it. **HMC edits** a person's access, **the app enforces**
what the token says on every request and keeps no account table, no copy of the level and no local
login. HMC is never on the request path.

- **An external user gets 401, a person with no entry for the app 403.** No entry means no grant, so no
  app: the app never creates an account for a valid token.
- **Admin or member** is the `apps` level: `admin` may use the app's administrative routes
  (`admin.backup` also takes the governor's token, §8; `admin.reset` does not, §15), `user` the
  rest. A
  member on an administrative route gets 403.
- **Writes require `Content-Type: application/json`, 415 otherwise.** That is the CSRF guard, since
  a cross-site form cannot send it. Errors per §5.
- A level HMC changes reaches the token at the next refresh (§3).

`mount-check` asserts that a declared route refuses a request without a token (§2 rule 6).

## 8. Storage and backup, `storage` + `admin.backup` (1.3)

Design and reasons: `HMC/docs/solution.md` §14, `blocks/backup.md`.

**`storage`** names the container paths the app keeps its durable state in:

```
"storage": {"data": "/data", "config": "/config", "snapshots": "/data/backups"}
```

- `data` is required; `config` is optional (an app with no runtime config omits it);
  `snapshots` is required when `admin.backup` is declared.
- Absolute paths inside the container, no `..`, pairwise **distinct**. One may lie inside another
  (snapshots in `/data/backups`): HMC mounts the inner one over its parent, so the host
  side stays flat and nothing is backed up twice.
- **Nothing durable lives anywhere else.** Whatever is outside these paths is gone at the next
  deploy, by design: that is what makes a restore "put the directories back and start".
  **The one exception is a further `hm.deploy` volume (§9)**, such as `/storage`, `incoming` or
  `plugin-config`: the schema closes `storage` at these three keys, and
  HMC keeps every label volume at `<root>/data/<app>/<name>`, inside the directory it backs up and
  restores. So such a volume is durable without a `storage` key, and is not a reason to bend
  `config` into naming it.
- **The host side is HMC's, and the app never sees it.** HMC mounts
  `<root>/data/<app>/{data,config,snapshots}` at the declared paths, and the manifest it wrote is
  `<root>/cnfg/pods/kube/<app>.yaml`. `<root>` is `/` on this house and configurable elsewhere. A
  restore and a transfer find everything by the app's name alone, without asking the app.

**`admin.backup`** takes a **WAL-safe snapshot on request**. A managed app runs **no backup
schedule of its own**: HMC calls `POST`, then runs zerobyte's backup of `<root>/data/<app>`, in that
order, so the copy that leaves the box is never older than the snapshot inside it (the ordering bug
of `blocks/backup.md` cannot recur when one caller does both). HMC records the
last success per app.

**Who may call it:** an admin's `hm-access/1` token (§7), **or the governor's own**: a token
whose `sub` is **`hmc`** is HMC acting for itself, because the nightly run has no person behind it.
The app accepts `sub: "hmc"` on `admin.backup`, always, since `managed_by` is always set (§1); HMC
never issues the handle `hmc` to a person and refuses it as a household handle. Writes require
`Content-Type: application/json`, **415** otherwise (the CSRF guard of §7). Errors per §5.

**`GET <backup>`**, newest first:

```
{"keep": 3,
 "snapshots": [{"id": "<file-safe word>", "created": <unix s>, "bytes": <int>,
                "trigger": "hmc" | "admin" | "cli" | "migration"}]}
```

`id` matches `[A-Za-z0-9._-]{1,64}`: it is a file name in `snapshots`, and anything else in it is
a path traversal waiting for a caller.

**`POST <backup>`** `{}` returns **201** and the new entry **only once the snapshot is complete on
disk**: written under a temporary name, fsynced, renamed into `snapshots`. HMC starts zerobyte on
that response, so a 201 for a half-written file is a corrupt backup with a success recorded
against it. **409** while another snapshot is running. It must answer within **300 s**. It copies
what cannot be copied live (SQLite through the online backup API, `blocks/backup.md`), not the
media, which zerobyte reads from `data` directly.

**`GET <backup>/<id>`** returns the archive, `application/octet-stream` with
`Content-Disposition: attachment`; 404 for an unknown id.

**Retention is the app's, and short.** It keeps the newest `keep` (at least 1, default 3) and
deletes older ones **after** a successful snapshot, never before. A `migration` snapshot (taken
before a pending schema migration, `blocks/architecture.md`) is outside that count: it is the
rollback for one upgrade, and the next routine snapshot must not be what deletes it. History is zerobyte's retention,
not the app's: two retention policies over one set of files is one too many to reason about.

**There is no restore route.** HMC restores a managed app by putting `<root>/data/<app>` back from
zerobyte **before** its first start (solution §14, step 4). A managed app never talks
to zerobyte.

**The same snapshot runs from the command line, as an operator's tool.** The app ships a CLI entry
that does exactly what `POST` does (`trigger: "cli"`), for an operator who must take one by hand
(before a manual move, with HMC away). It is not a way to run the app without HMC, and the app
ships no scheduler for it.

`contract-check` validates `storage` (distinct paths; `snapshots` present when `admin.backup` is),
refuses an unauthenticated `admin.backup`, and with `--token` validates the `GET` body and that a
`POST` without the JSON content type is refused. It never takes a snapshot. The reference is
`tools/mock-hmc`'s demo app.

## 9. The deploy label, `hm.deploy` (1.4)

HMC's first setup offers the HM apps on a new host. That host has no hm repository, so the
**image** must say how it is run. Each app keeps **`hm-deploy.json`** at its repo root; the build
puts it, on one line, in the OCI label **`hm.deploy`**, and CI runs `tools/deploy-check` on the file
before building. HMC pulls the chosen tag into the apps user's store, reads the label with
`podman image inspect`, and refuses the deploy if `deploy_errors` finds anything.

**The split.** The label holds only what the app knows about itself. The house's half has no key
here and is refused if added: the image reference and digest, the host port, rootful, network,
a tunnel, shared volumes, and the five variables HMC sets,
`<PREFIX>_BASE_PATH` (`/<app>`), `<PREFIX>_MANAGED_BY` (`hmc`), `<PREFIX>_HMC_AUD` (HMC's origin),
`<PREFIX>_HMC_JWKS` and (2.23) `<PREFIX>_DISPLAY_NAME`. An image that set them would ship a trust
anchor, or name every install of it alike.

**`<PREFIX>_DISPLAY_NAME`** (2.23) is the name a person sees for this install: what the admin
typed at install, or the contract's `name` with a label from the instance's name ("HMTree · Anna").
The app uses it for its page title and its web manifest's `name` and `short_name`, so two
installs on one home screen differ; unset, the app uses its own name. HMC sets it at every deploy,
so a renamed install shows its new name after its next update or restart.

```
{"contract": "1.4", "name": "hmtree", "port": 8000, "health": "/healthz",
 "env": {"HMTREE_DB": "/data/hmtree.sqlite", "HMTREE_PASSKEY_RP": "{host}"},
 "secrets": [{"name": "HMTREE_WEBHOOK_SECRET", "optional": true, "help": "..."}],
 "volumes": [{"name": "data", "mount": "/data"}, {"name": "config", "mount": "/config"}],
 "limits": {"memory": "512Mi", "cpu": "1000m"}, "run_as": 10142,
 "probe": {"exec": ["python", "-c", "...http://127.0.0.1:8000{base}/healthz..."]}}
```

| key | meaning |
|---|---|
| `contract` | `1.N`, the minor the label was written against |
| `name` | default app name: base path `/<name>`, host data `<root>/data/<name>/<volume>` |
| `env_prefix` | prefix of the five house variables; default `name` upper-cased (`hmtree` → `HMTREE`) |
| `port` | the container's HTTP port; HMC picks the host port |
| `health` | unauthenticated liveness path **relative to the base path** |
| `env` | defaults, string values; `{base}`, `{origin}` and `{host}` are replaced at deploy |
| `secrets` | `{name, generate?, optional?, help?}`: `generate` = HMC makes 32 random bytes, nobody is asked; `optional` = may stay empty; neither = the person deploying must give it |
| `volumes` | `{name, mount}`, 1 to 6, one named `data`; host side `<root>/data/<app>/<name>` |
| `readonly_root`, `tmpfs`, `limits`, `capabilities`, `run_as` | the container's shape; a tmpfs needs `limits.memory` |
| `probe` | `{exec, initial_delay?, period?, timeout?, failures?}`, run inside the container; `{base}` replaced |
| `postgres` | a postgres major (`"17"`) in the app's own pod |
| `sidecars` | up to 2 more containers of the same image: `{name, command, probe?, readonly?}` |

**`{base}`, `{origin}`, `{host}`** are the only substitutions, in `env` values and probe arguments:
the base path (`/hmtree`), HMC's origin (`https://hmc.example`) and its host name. A path that names
the base path literally breaks the day the app is deployed under another name.

Bounds the schema subset cannot express (counts, maxima, distinct names, string env values, the
house's variables) are `deploy_errors()` in `tools/hmcontract.py`, which HMC vendors and runs too:
the same reader on both sides. The schema is `contract/hm-deploy.schema.json`.

## 9b. The changes label, `hm.changes` (1.40)

What an update brings, carried by the image like `hm.deploy`, because the image is what HMC has: a
repository may be private and a new host has none. The build puts the newest changelog entries,
on one line of JSON, in the OCI label **`hm.changes`**:

```
[{"version": "0.07.0", "title": "Albums out to hmfoto", "breaking": "The draft table is renamed"},
 {"version": "0.06.1", "title": "A refused token pauses the task"}]
```

- newest first, at most 20 entries and 8 KiB; `version` is the release's `x.yy.z`, `title` its
  changelog headline, `breaking` present only when that release needs the reader to act
- `tools/changes-label` writes it from `CHANGELOG.md`: each `## <headline> (x.yy.z)` heading is an
  entry, and a line in it starting `Breaking:` is its `breaking`. Run in CI at the build, so the
  label and the image cannot disagree:
  `podman build --label "hm.changes=$(python3 vendor/hmkit/tools/changes-label)" .`
- HMC reads the label of the **newest** image when it offers an update and shows the entries above
  the running version: the running release, the new one, what's new (the titles) and the breaking
  lines. A major step (x moved) is said as a possible break even without a `breaking` line.

## 10. AI purposes, `ai.purposes` (1.6)

An app asks for a **purpose**, never a model. HMC's household Models section maps each purpose to
a backend and a model, and the app reads it from App state as a setting like any other reference (§6). For: changing a model is
one setting in HMC, not a change in every app.

**The purposes**, a closed list; any other name fails `contract-check`:

| purpose | the job |
|---|---|
| `text.extract` | structured JSON out of text (a receipt, a booking, a schedule) |
| `text.label` | short labels out of OCR text |
| `text.ask` | questions answered over the app's own data |
| `embed.image` | picture search vectors |
| `embed.text` (1.62) | document search and routing vectors |
| `ocr` | text out of an image |
| `vision.describe` | a description of an image, prose |
| `vision.extract` (1.7) | structured JSON out of a picture: rows, dates, who is linked to whom |

**`vision.extract` is not `vision.describe`**, and neither is OCR followed by `text.extract`. OCR
keeps the words and loses the layout, so a chart's lines, a timetable's columns and a table's rows
are gone before extraction starts; a local vision model asked for prose failed the same way on a
family chart (names read, lines lost). Prose for a caption and data out of a document are two
jobs: HMC routes them to different models and sets their privacy separately (a document may go to
a strong cloud model while art captions stay local). An app whose output is parsed uses
`vision.extract`; one whose output is shown as text uses `vision.describe`.

**The document** lists the ones the app uses: `"ai": {"purposes": ["text.extract", "ocr"]}`. HMC
reads it at enroll and on recheck, so it shows who uses what without an admin token.

**The setting.** Each declared purpose has exactly one declared `settings` item:

```
{"key": "ai_extract", "layer": "instance", "type": "purpose", "ref": "ai/text.extract",
 "choices": ["ollama", "openai"], "default": {"backend": "ollama", "model": "qwen2.5:7b-instruct"},
 "label": "...", "group": "ai"}
```

Its value is `{"backend": b, "model": m, "endpoint": url|null}`, never a secret: a cloud backend's
key is the app's `secret` whose `ref` names that provider: `llm` or `llm/openai` for `openai`,
`llm/anthropic` for `anthropic`, `llm/gemini` for `gemini` (2.15; one key per provider, one rotation). From 2.21
HMC hands no key to an app: a cloud backend is reached through the gateway only. Backends: `none`, `onnx` (in
process, `model` is a model id the app resolves in its read-only models directory), `ollama`,
`openai`, `anthropic`, `gemini`. `choices` names the ones the app implements; HMC's settings write
refuses any other with 400, as it refuses any wrong type. The write's `ref` is `ai/<purpose>` itself
(an id equal to its kind, like `hm/timezone`).

**`none` is always accepted, listed in `choices` or not, and takes no model.** The feature is
off, not broken: the app hides or disables it and says why, its core flow (upload, search by
text, entering a thing by hand) works, and `health` stays 200. For: the household default for
the text purposes needs a ~20 GB local engine; a household on a small box, or one that opts out,
gets working apps, not an error on every upload. Which backend a
household runs is HMC's sizing (`HMC/docs/s8b-plan.md`, tiers `full`, `light`, `external`, `off`).

**A vector or a result carries the model id** it was made with, so changing `embed.image` or `embed.text`
makes the app re-embed and never mixes two models' vectors.

**What a job costs, `costs` (1.42).** An app that shows a cost before work starts declares one
setting `{"key": "ai_costs", "layer": "instance", "type": "costs", "ref": "ai/costs"}`, no default.
HMC holds it at install, enroll and update, as it holds `hm/location`, and the app reads it again
from App state whenever a price, the kWh price or a measurement changes (the value covers every
model, so a purpose change needs no new value). The value:

```
{"as_of": "2026-11-11", "currency": "EUR", "kwh_price": 0.32,
 "models": {"openai/gpt-4.1-mini": {"text.ask": {"cloud": true, "currency": "USD", "per_job": 0.0011}},
            "ollama/qwen3:14b": {"text.ask": {"cloud": false, "currency": "EUR", "per_job": 0.00041,
                                              "kwh_per_job": 0.00128, "s_per_job": 23.0}},
            "ollama/qwen2.5vl:7b": {"vision.describe": {"cloud": false, "per_job": null,
                                                        "why": "not measured"}}}}
```

Keys of `models` are the `<backend>/<model>` of a purpose value, so the app looks up the model it
was given. `per_job` is money for one job in the entry's `currency` (a price entered in another
currency is not converted: no exchange rate is guessed). A local model adds `kwh_per_job` and
`s_per_job`. **A figure HMC has not measured is null with `why`, never 0**: a free model is a claim,
an unmeasured one is not. A cloud figure is the catalogue's price times typical tokens per job, an
estimate, and the app says so. Read-only for the app (`owner: "hmc"`).

**Timing a purpose inside the app, `admin.benchmark` (1.50).** HMC measures the models it can
reach (Ollama) itself. A model that runs inside the app (`onnx`, or any runtime only the app
holds) can be timed only by the app. Such an app declares the route and the purposes it can time:

```
"admin": {"benchmark": "api/v1/admin/benchmark", ...},
"ai": {"purposes": ["embed.image", "ocr"], "benchmark": ["embed.image", "ocr"]}
```

`ai.benchmark` names purposes of `ai.purposes`, each once; the route and a non-empty list come
together. It is a list beside `purposes` and not a flag on each entry because `purposes` is a list
of names that every consumer already reads as such.

**`POST <benchmark>`** `{"purpose": "<purpose>"}`, with an admin's `hm-access/1` token or the
governor's own (`sub: "hmc"`, §8: HMC runs this as a scheduled job, nobody is waiting on it):

- The app runs **one warm-up**, then **one timed job** of that purpose on the model its `ai/<purpose>`
  setting names now, on a **sample it ships**: invented, drawn or rendered, never household data.
- **200** `{"purpose": "ocr", "backend": "onnx", "model": "pp-ocrv5", "s_per_job": 1.84, "jobs": 1}`.
  `s_per_job` is wall-clock seconds of the timed job, positive. The app reports **time only**: the
  watts are HMC's, read from the host's counters around the call (agent `host_power`), because
  only the host sees the whole machine's draw.
- **404** for a purpose not in `ai.benchmark` (declared for use or not). **400** without a
  `purpose` string. **409** while another benchmark runs, and **409** `{"error": "purpose is off"}`
  when the purpose is set to `none` (there is no model to time, and 0 s would read as free).
- Writes require `Content-Type: application/json`, **415** otherwise. A member's token is **403**.
- The call may take minutes (a cold model loads in the warm-up); HMC waits up to **600 s**.
- No side effects: the sample's result is discarded; nothing is stored, indexed or logged as content.

`contract-check --token` probes the refusals (stranger, 415, 404 for a purpose not timed) and
never runs a job; `--benchmark` adds one timed job per listed purpose and checks the body. The
reference is `tools/mock-hmc`'s demo app (`embed.image` timed, `text.extract` the 404).

`contract-check --token` checks that the purposes match the settings one to one, that an unknown
backend is refused, that `none` is accepted with `health` still 200, and then **restores the
value and owner it found**, so it can run against a live instance. The reference is
`tools/mock-hmc`'s demo app (`text.extract`).

### The gateway, `POST /_hmc/ai/run` (2.19)

An app declaring `ai.gateway: true` calls a model through HMC instead of its provider. HMC holds
the keys; the app holds no provider code and no model name.

    POST /_hmc/ai/run
    Authorization: Bearer <app key>
    {"purpose": "text.extract", "job": "doc:9f2c...", "rung": "basic",
     "input": {"system": "...", "prompt": "...", "images": ["<base64>"], "format": "json"}}

- `purpose` is one the app declares in `ai.purposes`, else **403**. `job` names the work item (a
  document's hash), 1 to 128 characters; calls of one job are one item on the meter. `rung` is
  `basic` (the default); the other rungs are *The ladder* (2.20).
- `input.prompt` is required; `system` is optional; `images` are base64 PNG, JPEG, GIF or WebP;
  `format` is `json` (the answer is one JSON object) or `text`. The body is at most **32 MiB**.
- HMC resolves the purpose as App state would hand it to this app (its own row, else the
  household's), retries a provider's 429 or 5xx once, and waits up to **600 s**.
- **200** `{"output", "run", "rung", "model", "usage": {"in", "out"}, "cost": {"amount",
  "currency"} | null, "next": null}`. `output` is the model's text with a Markdown fence removed;
  `model` is `<backend>/<model>`; `usage` is the provider's own count; `cost` comes from the
  catalogue's price (a local model: seconds times watts times the household's kWh price), `null`
  when there is none.
- **422** `{"error": "unusable", "why", "run", "model"}`: the answer was empty, cut at the output
  limit, or not JSON when JSON was asked. **409** `{"error": "no_model"}`: the purpose is `none`.
  **502** `{"error": "provider", "why"}`: the provider failed after the retry, or no key is held.
  **401** without a valid app key.
- **503** `{"error": "busy", "why"}` with `Retry-After` in seconds (2.31): a local model could not be
  started within about 45 s, because the machine works for another one. HMC runs local calls one at a
  time and gathers those of one model, so models are not loaded and unloaded in turn. The app sends the
  **same request again** after that time; HMC remembers how long the job has waited, so a repeat
  within two minutes keeps its place. Busy is not a failure: it is not metered, moves no job on the ladder and is never answered
  with `"rung": "next"`. The 600 s count from when the model starts on the call, not from its arrival.
- Every call is one row HMC keeps (at, app, purpose, job, rung, backend, model, tokens, cost,
  outcome, milliseconds), never the prompt or the output. The household sees the sums per
  provider and month in Settings, AI tokens.

### The ladder (2.20)

Each purpose has up to three **rungs**, `basic`, `advanced` and `best`, each one model from the
catalogue, local or cloud, or empty. `basic` is the purpose's value (§10 above); the household
sets the other two, and an app may have its own model on any rung, as it has its own value.

- `rung` in the request is `basic` (the default), `advanced`, `best` or `next`. HMC starts at that
  rung. When the answer is unusable (empty, cut, not JSON) or the provider fails after its retry,
  HMC tries the next rung **within the same request** and answers with the first usable answer.
- `next` starts one rung above the highest this **job** reached. HMC keeps, per app and job, the
  highest rung tried, the models it used and when, for 30 days; the app keeps no ladder state. A
  job HMC does not know starts at `advanced`. A request naming a rung starts its job afresh there.
- A rung is **skipped**, with a reason, when it is empty (`empty`), its provider is over the
  household's monthly limit (`over_limit`), it is a cloud model on a local-only purpose
  (`local_only`), its provider's key is not held (`no_key`), or this job already used its model
  (`same_model`).
- **200** adds `attempts`: `[{"rung", "model", "outcome", "why"}]`, every rung tried in this
  request in order, the accepted one last (`outcome` is `ok`, `unusable` or `error`); `skipped`:
  `[{"rung", "reason"}]`; and `next`: the rung a `next` call would start at, `null` at the top.
- **422** `unusable` and **502** `provider` mean every remaining rung failed; they carry
  `attempts`, `skipped` and `"next": null`.
- **409** `{"error": "ladder_end", "why", "skipped"}`: no rung is left to try for this job (past
  `best`, or every remaining rung skipped). The app puts the item in front of a person.
  **409** `no_model` stays for a purpose whose `basic` is `none` or runs in the app.
- An app climbs when a usable answer fails its own checks (the totals do not add up): it calls again
  with the same `job` and `"rung": "next"`. Reading an item afresh is a new `job`, at `basic`.
- Every attempt is one row on the meter, with its rung.

### Embeddings, `POST /_hmc/ai/embed` (2.21)

An app declaring `ai.gateway: true` turns texts into vectors through HMC when its `embed.text`
purpose names `ollama` or `openai`. A purpose set to `onnx` runs in the app's own process and never
calls this route.

    POST /_hmc/ai/embed
    Authorization: Bearer <app key>
    {"purpose": "embed.text", "job": "doc:9f2c...", "input": {"texts": ["...", "..."]}}

- `purpose` is `embed.text` and one the app declares, else **400** or **403**. `job` is as for
  `run`. `input.texts` is 1 to 64 non-empty strings; the body is at most **32 MiB**.
- HMC resolves the purpose as for `run`, retries a provider's 429 or 5xx once and waits up to
  **600 s**. There is **no ladder**: a vector from another model is not comparable with the ones
  the app already keeps, so one request is one model.
- **200** `{"vectors": [[...], ...], "run", "model", "usage": {"in", "out": 0}, "cost"}`: one
  vector per text, in order, each scaled to length 1, so a dot product is a cosine. `model`,
  `usage` and `cost` are as for `run`.
- **413** `{"error": "too_long", "why"}`: a text is longer than the model's context. **409**
  `no_model`: the purpose is `none` or runs in the app. **502** `provider`: the provider failed
  after the retry, answered something that is not one vector per text, or no key is held.
  **503** `busy` as for `run` (2.31).
  **401** and **415** as for `run`.
- Every call is one row on the meter, rung `basic`, never the texts or the vectors.

## 11. Routing: `ingest`, `resolve`, `search`, `events`, `classify` (1.8), `file` (1.63), `people` (2.8)

One upload point in HMC sends a file to the apps it belongs in, **as the person**; every
delivery is a receipt with undo; one search box queries every app live; a cross-app reference
resolves through HMC. Apps never call each other (`blocks/federation.md`): HMC is the only
caller of these routes, and HMC never stores the bytes it routes. Design: `HMC/docs/s5-plan.md`.

**Who calls.** `ingest`, `resolve`, `search` and `badge` (1.51) are called **as the person**, with an
`hm-access` token HMC mints for them (§3): the app applies its own access rules exactly as for
its own UI, and answers 403 where that person may not act. `events`, `classify`, `file` and
`people` (2.8) are called
with the **governor's token** (`sub: "hmc"`, §8) and refuse a person's token with 403: they
read across people (events) or score an item nobody asked about (classify). Every route
answers 401 without a token. Errors are §5's.

**The uri.** An item is `hm://<app>/<kind>/<id>`: `app` is the document's `app`, `kind` one of
its `entities`, `id` the app's own id, `[A-Za-z0-9._-]{1,64}`. It is stable for the item's life
and never reused for another item. Every cross-app row carries `from: {app, uri, label}`;
`label` is short, plain text, and for display only.

**In SQLite, an id that is a uri needs `AUTOINCREMENT`.** A plain `INTEGER PRIMARY KEY` gives
a deleted top row's id to the next row, and undo deletes exactly the newest item: an undo then a
new upload would make a second `hm://<app>/<kind>/1`, so the old receipt's link opens the new
file. Adding it later means rebuilding the table; start the sequence above every id the
`events` feed has named, since a removed top item is still there. `contract-check` cannot see
this (it never deletes); the app's own test is
"undo the newest, ingest again, the uri differs".

### `ingest`

Declared as `{"url", "accepts": [mime...], "hints"?: [word...], "max_bytes"?, "resumable"?,
"into"?: [kind...], "into_only"?: true}`. `into` (1.26) lists the `entities` an upload can be
filed into. `into_only` (1.31) says the app takes an upload only with an `into`: HMC never routes
a file to it any other way (§4), and the app answers **400** to an upload without one. It is valid
only beside a non-empty `into`.

**`scan`** (1.64) is `{"label", "hint"?}`: the app takes a scanned paper document. `label` (1 to 40
characters) is what a phone shows on its Scan quick action ("Scan a bill"); `hint`, one of `hints`,
is what the phone sends as the target's `hint`. The phone always sends **one PDF** of the scanned
pages, so `scan` is valid only where `accepts` takes `application/pdf` (or `application/*`), and
never beside `into_only`, because a scan has no item to file into. HMC lists it in `GET apps` (§4)
for the apps the person may upload to; the upload is the usual `POST ingest` with
`targets: [{app, hint?}]`, and its receipt keeps Undo. For: the phone offers the apps that
declare a scan, never a list built into the client.

`POST <ingest.url>`, `multipart/form-data`:

| field | |
|---|---|
| `file` | required, the bytes, with its filename and content type in the part header |
| `hint` | optional, one of `hints`: what the person said the file is (`booking`, `schedule`) |
| `sha256` | optional, lowercase hex of the bytes; the app checks it and answers 400 on a mismatch |
| `filename` | optional, overrides the part's filename (a phone's share sheet loses it) |
| `into` | optional (1.26), the `hm://<app>/<kind>/<id>` of this app's item to file the upload into; its kind is one of `into` |
| `taken` | optional (1.55), when the file was made as the sender knows it: ISO 8601 `YYYY-MM-DDTHH:MM:SS`, optionally followed by `Z` or `±HH:MM` |
| `place` | optional (1.56), where the file was made as the sender knows it: `<lat>,<lon>` in decimal degrees, WGS 84, `.` as the decimal point |
| `overwrite` | optional (1.56), `1`: the sent `taken` and `place` replace the item's date and place (below); `0` or absent: they do not |
| `overwrite_manual` | optional (1.56), `1`: with `overwrite=1`, also replaces a date or place set by hand in the app (below) |

Answers:

- **201** `{"from": {app, uri, label}, "duplicate": false}`: stored as the person.
- **200** `{"from": {...}, "duplicate": true}`: the same bytes (by sha256) already exist **for
  this person**; nothing new is stored and `from` names the existing item. For: HMC retries
  after a timeout, and a retry must never make a second copy.
- **400** no `file`, a `hint` not in `hints`, a `sha256` mismatch, an `into` that is not this
  app's uri of a kind in `into`. **404** an `into` the person cannot see (another person's is the
  same 404), and nothing is stored: a file is never filed somewhere the person did not name.
  A duplicate stays where it is (200 names it). **403** the person may not
  add here. **413** over `max_bytes`. **415** a content type outside `accepts`, or a body that
  is not `multipart/form-data`.

**`labels`** (1.48): words from `hints` that put a label on the item. The app keeps the label on
the item, so a filter can find it, and applies it to a **duplicate** as well: the answer is the
usual 200 `duplicate: true` with **`labelled: true`** when the item did not carry that label
before. A new item labelled by its hint answers 201 without the key. `labelled` is what tells
HMC a duplicate changed something its undo must reverse. **`DELETE <resolve>?uri=…&hint=<label>`**
removes that label only, never the item: **204** removed (or already absent), **400** a `hint`
not in `labels`, and 403/404 as for `DELETE` without it. HMC sends the `hint` on the undo of a
receipt that came back `labelled: true`; a 201 is a new item and its undo deletes it as before.
For: a rule labelling photos inside the app they already
live in sends nothing but duplicates, and an undo that deleted the duplicate's item would delete
the person's photograph to take back a label.

**`taken`** (1.55): the date the sender holds for the file, such as a phone library's creation
date. The app reads the local wall-clock part, the way an EXIF date reads, and keeps it only where
the file carries no date of its own: the file's evidence wins. A **duplicate** whose item has no
date takes it as well, and a date an item already has is never changed. HMC keeps `taken` with the
spooled file and sends it to every target; it answers **400** to a malformed one, and so does an
app that reads it. For: a screenshot or a messenger picture has no EXIF, and would otherwise be
dated by its upload. Additive: an app that ignores the field dates such a file as before.

**`place`** (1.56): the place the sender holds for the file, such as a phone library's location.
The app keeps it only where the file carries no GPS of its own, and a **duplicate** whose item has
no place takes it as well; without `overwrite` a place an item already has is never changed. HMC
keeps `place` with the spooled file and sends it to every target, as `taken`; it answers **400** to
a malformed one (not two numbers, latitude outside ±90, longitude outside ±180), and so does an
app that reads it.

**`overwrite`** (1.56): with `overwrite=1`, the sent `taken` and `place` win over the file's own
evidence and over what the item holds, on a new item and on a duplicate, **except a value a person
set by hand in the app**, which stays. A field not sent is left as it is; `overwrite` alone changes
nothing. A duplicate whose date or place changed answers the usual 200 `duplicate: true` with
**`updated: true`**. The app keeps, per item, the values the last such change replaced, and
**`DELETE <resolve>?uri=…&restore=1`** puts them back and never deletes the item: **204** restored
(or nothing kept to restore), 403/404 as for `DELETE` without it. HMC sends `restore=1` on the undo
of a receipt that came back `updated: true` (with `hint` too when it also came back `labelled`); a
201 is a new item and its undo deletes it as before. An app changes a duplicate only where the
person may edit it, as for `labelled`. For: a correction sent as a duplicate must be undoable
without deleting the person's photograph, as `labelled` (1.48) is.

**`overwrite_manual`** (1.56): with `overwrite_manual=1` as well, a date or place set by hand in
the app is replaced too, and restored by the same undo. Without `overwrite=1` it is a **400**, from
HMC and from the app. An app therefore records whether an item's date and place were set by hand.
For: a hand edit is the deliberate kind of metadata; replacing it is its own explicit choice of
the sender, never a side effect of a bulk fix.

`accepts` entries are `type/subtype` or `type/*`. The app decides by the bytes when the part
header says `application/octet-stream`; a declared type it does not accept is 415 either way.
`resumable` stays `false` in 1.8 (resumable upload is the client's, with background transfer). A
large file reaches HMC in parts (§4 **Uploads in parts**, 1.59) and the app still receives one
`POST <ingest.url>`; `resumable` is about the app's own endpoint and stays `false`.

### `resolve`

Declared as a rel path. The item's uri is a query parameter, URL-encoded.

- `GET <resolve>?uri=hm://…` as the person → **200** `{"uri", "label", "url", "kind"}`: `url`
  opens the item, **relative to the base path** like every URL in the document. **404** when the
  item is unknown, gone, or not this person's to see: the three are one answer, so a probe
  learns nothing about other people's items. **400** a malformed uri or another app's uri.
  Optional `thumb` (1.47): a picture of the item, an image the person fetches with the same
  sign-in, relative to the base path like `url`. HMC draws it where a person must recognise the
  item (routing's Label page); absent, HMC shows the label and Open.
- `DELETE <resolve>?uri=hm://…` as the person → **204** removed (this is a receipt's **undo**),
  **403** the person may see but not remove it (shown to them, never forced), **404** already
  gone, which HMC treats as undone.

HMC's own `GET /_hmc/api/resolve?uri=` (§4) calls the owning app's `resolve` as the caller and
returns its answer with `app` added and `url` (and `thumb`, 1.47) made absolute from the origin, so an app shows a
foreign uri's label and link without knowing where the other app lives.

### `search`

Declared as a rel path. `GET <search>?q=<text>&limit=<n>` as the person:

- **200** `{"rows": [{"from": {app, uri, label}, "snippet"?: text, "score"?: number}],
  "partial": bool}`, best first, at most `limit` rows (default 20, the app may cap it lower).
  `score` is the app's own and **never compared across apps**; HMC orders apps, not rows.
- `partial: true` when the app stopped early (its own time budget, an index still building).
  HMC gives each app a deadline (default 3 s) and shows a late app as late, never waits on it,
  so an app with a slow search answers what it has with `partial: true` rather than nothing.
- **400** an empty `q`. Only items the person may see; a row is never a 403.
- **A row is a match, never a guess.** No row is `{"rows": [], ...}`, and that is the right
  answer to a query nothing matches. A ranking that always has a nearest item (an embedding's
  likeness, a fuzzy score with no floor) is not a match: it answers a typo too. HMC asks every
  app at once, so one app that guesses turns every miss into noise on every search. For: a
  likeness score cannot tell a real query from a typo. A guess an app wants to offer stays in its
  own UI, behind the person's explicit ask.

### `badge` (1.51)

Declared as a rel path. `GET <badge>` as the person:

- **200** `{"items": ["<id>", ...]}`: every item waiting in this app for this person to act on,
  that the app's own normal action ends. An id is the app's own, stable while the item waits,
  distinct in the list, `[A-Za-z0-9._:-]{1,128}`; at most 5000. `[]` is nothing waiting.
- **What counts** is the app's to define in its own docs, in these terms: something the person is
  expected to decide or do (a proposal to accept or reject, a message to review), never content
  that merely exists, and never an "unread" that reading would change. A review queue counts:
  pending proposals and source messages waiting for review.
- **The GET changes nothing.** Reading the badge is not reading the items: nothing is marked
  seen, so the count falls only when the person acts.
- Only the person's own items, by the app's access rules, as `search`; 401 without a token.
- HMC takes a body of any other shape as a failed read (§4 Badges) and never counts part of one.

### `widgets` (2.22)

Declared as a rel path. `GET <widgets>` as the person, with their `Accept-Language`:

- **200** `{"cards": [Card]}`, at most 20; `[]` is nothing to show. A Card is
  `{id, title, template, data, uri?, sensitivity, refresh, role?, starts?, places?}`:
  - `id` the app's own, `[A-Za-z0-9._:-]{1,128}`, distinct in the list, stable for the same card.
  - `title` a text per language, `en` always (§13); at most 40 characters each.
  - `template` and its `data`, every text plain and in the person's language:
    - `stat`: `{value, unit?, delta?, trend?, note?}`, `value` a text of at most 24 characters,
      `unit` and `delta` at most 12, `trend` at most 30 numbers oldest first, `note` at most 80.
    - `list`: `{rows: [{text, sub?, at?, uri?}]}`, at most 5 rows, texts at most 80, `at` RFC 3339.
    - `image`: `{image, caption?}`, `image` a rel path GET as the person that takes `w` and `h`
      and answers an image covering that size; `caption` at most 80.
    - `progress`: `{value, max, label?}`, numbers with `max` above 0, `label` at most 40.
    - `status`: `{level, text, items?}`, `level` `ok`, `warn` or `bad`; `items` at most 6
      `{text, level}`; texts at most 80.
  - `uri` the `hm://` uri a tap opens (§11 `resolve`).
  - `sensitivity`: `room` fine for anyone in the room, `personal` the person's own screen,
    `private` (amounts, documents, health) masked on a lock screen and never on a device.
  - `refresh` seconds the card stays current, 900 to 86400.
  - `role` (2.29) what the card is for: `agenda` the person's coming events, `trip` their current or
    next trip, `photo` a picture, `news` headlines. A client that offers widgets by role offers no
    card without one; the card stays in the feed for the others.
  - `starts` (2.29, on a `stat`) RFC 3339, the moment `value` counts to, so a client counts down
    between two reads.
  - `places` (2.29, on role `trip`) at most 30 `{name, kind, lat, lon, uri?}`, `name` at most 80,
    `kind` `stay`, `see`, `eat` or `transport`: the places the trip itself holds, never a suggestion.
- **The GET changes nothing**; 401 without a token. HMC takes a body of any other shape as a
  failed read and never shows part of one.

### `wallpaper` (2.22)

Declared as a rel path. As the person:

- `GET <wallpaper>`: **200** `{"sources": [{id, title}]}`, at most 20, `id` as a card's, `title`
  per language.
- `GET <wallpaper>?source=<id>`: **200** `{"images": [{id, image, uri?}]}`, at most 200, `image`
  a rel path GET as the person that takes `w` and `h` and answers an image covering that size
  (JPEG, PNG or WebP); 404 for an unknown source.
- Only images the person may see; the GET changes nothing; 401 without a token.

### `readings` (2.32)

Declared as a rel path. Every route takes the governor's token only (§1, as `menu`); `X-HM-Actor`
names the caller, a record and never authority. A document read here is never sent to a model by the
app: that is the point of the routes, and rules 1 to 4 below are what make it true.

- `GET <readings>`: **200** `{"hold", "waiting", "items": [Item]}`. `hold` is true while the app
  leaves documents to an agent, `waiting` counts all it would offer, `items` are the oldest, at most
  200. An Item is `{id, name, mime, state, hint?, taken?}`: `state` `waiting` (never read) or
  `failed` (a model could not); `taken` true while a lease runs.
- `GET <readings>/instructions`: **200** `{"text"}`, how to read and the shape of the answer, the
  same for every document, so an agent fetches it once for a batch.
- `POST <readings>/<id>/take` `{"as"?: "text"|"pages", "part"?: n, "lease"?}`: **200** `{id, name, lease,
  until, as, part, parts, hint?, text?, images?}`, `images` `[{mime, data}]` in base64. Without `lease` it takes the
  document; with it, it answers a further part or the other form. **409** when it is taken, being read or decided.
- `POST <readings>/<id>/submit` `{"lease", "reading": {…}, "model"?}`: **200** `{id, state, checks: [{name, ok,
  detail}], again}`. The app treats it as its own model's answer: the same checks, the same acceptance.
  `again` is true when a check says the document was misread and the lease still takes another
  reading. **400** a reading that is no object, the lease kept; **409** without a running lease.
- `POST <readings>/<id>/release` `{"lease"}`: **204**, the document is back as it was.
- `POST <readings>/hand?name=<file name>&person=<sub>` (2.33), the file's bytes as the body, their type in
  `Content-Type` (`application/octet-stream` when unknown): stores the file as that person's upload.
  **201** a new document, **200** one the app already holds: `{id, name, state, duplicate, lease?, until?}`.
  `lease` is there when the document waits for a reader and nobody has it: the caller has taken it.
  Without one there is nothing to read: the app parses the file itself, or has read or decided it.
  **400** no name or person, **413** over `ingest.max_bytes`, **415** a type the app does not take.

1. Taking is one write: of a model call and any number of agents, one gets the document.
2. While a lease runs the app makes no model call for that document, restarts included.
3. A submitted reading is final for the app's own models: one that fails its checks waits for the
   agent or a person and never climbs the ladder (§10).
4. While `hold` is on, the app makes no model call for any document, and an ended lease returns it
   to the hold. A person asking for a second reading puts it there too.
5. A document handed in (2.33) is never read by the app's models, whether `hold` is on or not: storing
   and taking are one write, and an ended or released lease leaves it waiting for an agent. Only a
   person who asks the app itself to read it changes that.

A lease lasts long enough to read a document and ends on its own (two hours is the example), so an
agent that stopped blocks nothing.

### `attention` (2.14)

Declared as a rel path. `GET <attention>` with the governor's token (§1, as `menu`):

- **200** `{"items": [{"id", "text", "node"}]}`: everything in the app waiting on the household's
  admin, that the admin ends in the app's own menu (§4 Menu, *An app's own nodes*). `id` is the
  app's own, stable while the item waits, distinct, `[A-Za-z0-9._:-]{1,128}`; at most 100 items.
  `text` is one plain sentence, at most 200 characters, naming the thing and what is wanted
  ("Chat Family wrote and waits for approval"), never a secret, a token or a message body. `node`
  is the id of the app's menu node where it is done, as the app's `menu` names it.
- **What counts** is a decision only an admin can make: an approval, a sign-in that expired, a
  refused value. Never a person's own items (that is `badge`) and never a fault HMC already sees
  (health, an operation).
- **The GET changes nothing.** `[]` is nothing waiting; 401 without the governor's token.
- **HMC** reads it on its periodic tick, at most once a minute per app, and shows each entry as a
  yellow Attention item (§4) about that app: `key` `waiting:<app>/<id>`, `subject` the app's name,
  `reason` the `text`, `href` the node on the app's page. The item closes when the app stops
  listing it, as every Attention item does when its condition clears. A failed or malformed read
  keeps the last good list; a body of any other shape adds nothing.

### `events`

Declared as a rel path. `GET <events>?after=<cursor>&limit=<n>` with the governor's token:

- **200** `{"events": [{"id", "at", "type", "sha256", "from": {...}, "person", "via"}],
  "cursor"}`, oldest first. `type` is `added` or `removed`; `at` unix seconds; `sha256` of the
  item's bytes (`null` for an item that has none, a note); `person` the `sub` it was added as,
  or the app's own username for an unkeyed account; `via` is `ui`, `bot`, `mail` (1.62, a mailbox the
  app polls) or `ingest`. `id` is
  unique per app and never reused; HMC deduplicates on it.
- `cursor` is opaque to HMC, returned on every answer (unchanged when there is nothing new),
  and passed back as `after`. No `after` means from the oldest event kept.
- **410** when `after` is older than what the app keeps; HMC then reads again with no `after`.
  **400** a cursor the app never issued.
- A `removed` event's `via` is where the removal came from; HMC's undo (a `DELETE` through
  `resolve`) is `ingest`, the routing channel, so HMC can tell its own undo from a person's.
- Kept **at least 7 days**. For: events are **pulled** (on a timer and after each ingest),
  so an app needs no HMC address or credential to report its own-UI and bot uploads; 7 days
  covers an HMC that was down for a week.

`via: ingest` events are the app's view of HMC's own deliveries; HMC matches them to its
receipts by `sha256` and `uri` rather than recording them twice.

**An `added` event routes (1.62).** HMC runs auto-route, the ruleset flow of its own deliveries,
on the receipt of an `added` event with `via` `ui`, `bot` or `mail` from an app that declares
`classify`, exactly as on a delivery it made itself; a `removed` event never routes. A `via: ingest` event
never meets the scored rules again (they ran at delivery), but when it names a `kind` (2.4) the kind
rules run on the upload's receipt, once: HMC delivered the file before the app had read it. A copy
a rule made goes no further. For: an archive receives most documents by bot and mail, not from HMC, and its
own intake would otherwise never reach another app.

**An `added` event may carry `kind` (2.4)**, one of the app's `kinds`, when the app declares
`kinds`. An app holds such an event back until it knows the item's kind (bounded, as for a
vector); an event without `kind` is routed by scored rules only.

### `classify` (new in 1.8)

Declared as a rel path, only by an app that declares the purpose `embed.image` **or `embed.text`**
(§10, 1.62).
`POST <classify>` with the governor's token, `application/json`:

```
{"uri": "hm://hmfoto/photo/812",
 "rulesets": [{"id": "art", "prompts": ["a painting", "картина"], "examples": ["hm://hmfoto/photo/3"]}]}
```

→ **200** `{"scores": {"art": 1.42}, "model": "siglip2-vit-b16"}`: one score per ruleset id,
the margin of that ruleset over "other" for the item. `examples` may name items of other apps;
the app resolves their vectors only among its own deployment's items and **skips** a uri it
does not hold, so a ruleset with no usable example is scored zero-shot from its prompts.

- **409** while its embed purpose is set to backend `none`: routing then simply does not happen.
- **404** an unknown uri. **400** a ruleset with no id or with neither prompts nor examples.
  **415** a body that is not JSON. **403** a person's token.

**With `embed.text` (1.62)** the zero-shot margin of a ruleset is `max_i cos(v, p_i) − cos(v, o)`:
`v` the item's vector, `p_i` the embeddings of the ruleset's prompts and `o` the embedding of the
fixed text `"a document"`, all made with the same model. Few-shot and combined are unchanged
(centroids of document vectors), and so are the basis rules below. For: a text model has no
image "other" class, so the fixed text is the background every app computes the same way.

**A score is only comparable to a threshold measured on the same model and scoring
basis.** Without a supplied basis, scores depend on the app's local examples and
background. HMC stops copying after a model, instruction, example or basis change
until a new measurement succeeds. HMC decides; apps score; HMC stays model-free.

#### Whole-app scoring and portable basis (1.32)

The same governor-only route also accepts:

```json
{"all": true, "rulesets": [{"id": "art", "prompts": ["a painting"], "examples": ["hm://hmfoto/photo/3"]}], "limit": 200, "after": null}
```

`uri` and `all:true` are mutually exclusive. `limit` defaults to 200, an integer
from 1 through 500; `after` is null/omitted or the last returned item id (§11's id
alphabet). Items use the app's stable id order, strictly after that id, without
duplicates; numeric ids use numeric order. `next` is the last returned id if more
scorable items remain, otherwise null. An empty final page is valid. Items added
mid-run may appear; this is not a frozen snapshot and has no expiry or 410 state.

**200**, with one score per requested rule on each item:

```json
{"items": [{"from": {"app": "hmfoto", "uri": "hm://hmfoto/photo/8", "label": "Painting"}, "sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "scores": {"art": 0.42}}],
 "model": "siglip2-vit-b16", "basis": {"art": {"model": "siglip2-vit-b16", "method": "few-shot", "example_centroid": [1.0, 0.0], "other_centroid": [0.0, 1.0], "scales": {}}},
 "next": null, "total": 1, "scored": 1, "missing": 0}
```

An item may carry **`labels`** (1.49), the distinct words of the app's `ingest.labels` it
carries; omitted or `[]` means none. HMC reads them only to measure a rule whose `hint` labels
inside its own source app: the items already labelled are that rule's known positives.

`total`, `scored`, `missing` are whole-app counts under the active model on this
request, not page counts; `scored + missing = total`. Only items with usable
vectors appear. No per-item vectors, image bytes or pixel hashes are returned.
Identity is byte `sha256` plus HMC receipt links: visually identical re-encodings
and other near-duplicates cannot be identified reliably by this contract.

**Basis.** The initial source `all` call issues `basis`, a map with exactly the
requested rule ids. Each entry contains `model`, `method`, `scales` and, for
few-shot methods, `example_centroid` and `other_centroid`. HMC relays this map
unchanged on every pool's `all` call, subsequent pages and live single-item
calls. Supplied bases are echoed unchanged and used instead of locally resolved
examples, backgrounds or scales. An app never replaces a supplied basis with
its own local training data. This matters because few-shot examples may belong
to the source alone; a target app must score against those same examples.

- `method: "zero-shot"`: no centroids; `scales: {}`. No usable source examples
  means zero-shot from prompts, even when another pool holds those example URIs.
- `method: "few-shot"`: both centroids, `scales: {}`; the item vector dotted with
  the example-centroid minus its dot product with the other-centroid.
- `method: "combined"`: both centroids; `scales: {"zero_shot": <positive finite>,
  "few_shot": <positive finite>}`. Score is the sum of each margin divided by
  its source-measured spread. Zero spread falls back to a usable single method
  when the source issues the basis; receivers never select a different method.

Centroids are finite numeric arrays of equal dimension, from 1 through 4096;
example-centroid is nonzero. The source normalises centroids; an empty background
may have a zero other-centroid. The receiving app validates dimension against its
model. `model` names the exact embedding model/revision, and every entry must
match it. Prompt scoring is the same implementation in every participating app.
A zero-shot or combined basis needs nonempty prompts. A source without usable
examples or prompts returns **409** `code: "no_examples"`, never fabricated scores.
The basis is trusted governor data, not a new token or signature scheme.

Both single and all requests accept optional `basis`. A single response then
includes the same `basis` beside `scores` and `model`. Single and all must return
the same scores for an item with the same rules and supplied basis. Without a
basis, the existing single-item response shape remains unchanged.

Bounds apply to both forms: 1–16 distinct rulesets; finite scores and basis
components; a 2 MiB UTF-8 JSON request/basis limit. **413** for an oversized HTTP
body; **400** for malformed bounds, ids, centroids, scales or unknown method.
**409** `code: "basis_model_mismatch"` for a supplied basis with another model;
no silent recomputation. Existing authentication and content-type checks apply
before scoring: **401** absent token, **403** person, **415** non-JSON.
Backend `none` is **409**. With an enabled model but no usable item vectors,
`all` returns **409** `{error, code: "no_vectors", model, total, scored: 0, missing}`;
this includes an empty app. Partial vector coverage returns **200** with actual
coverage counts. A single item with no usable vector is also **409** `no_vectors`.


### `kinds` (new in 2.4)

Declared as a rel path, only by an app that declares `classify` and `file`. `GET <kinds>` with the
governor's token:

```json
{"kinds": [{"kind": "statement", "suggest": ["hmfin"], "route": ["hmfin"]},
           {"kind": "letter", "suggest": [], "route": []}]}
```

- `kind`: a lowercase word (`^[a-z][a-z0-9_-]{0,31}$`), distinct, stored and compared in English;
  pages show it through the app's catalogue.
- `suggest`: app handles the app proposes for the kind. Shown, never routed: a suggestion becomes
  a route only when the person links it in the app.
- `route`: app handles the person linked the kind to. Each `(kind, app)` pair is a **kind rule**.

`GET <kinds>?kind=<kind>&after=<id>&limit=<n>` pages the items now of that kind, in the app's
stable id order: **200** `{"items": [{"from": {...}, "sha256"}], "next"}` with `limit` 1 through
500 (default 200) and `next` as in classify `all`. **400** an unknown kind or bad bounds; **403** a
person's token.

**A kind rule is edited only in the app.** HMC reads `kinds` at least on every events poll: a new
pair makes a rule, a pair gone removes it (its copies stay). HMC shows the rule read-only beside
its state:

- **Trying**: an `added` event of the kind is recorded as would-copy; nothing is copied.
- **Live** (one explicit decision, no measurement, sample or threshold): an `added` event of the
  kind is copied to the app, with the kind as `hint` when the target's `ingest.hints` names it.
  Copy existing copies the items the paging answer lists.
- Wrong, undo and the pause after repeated wrong copies are those of a scored rule.

For: a source that decides an item's kind itself is the authority on it; scoring the same item
again only adds a measurement step that can disagree with it.

**HMC tells the app each rule's state (2.5).** `POST <kinds>` with the governor's token and
`{"rules": [{"kind": "statement", "app": "hmfin", "state": "trying"}]}`, every kind rule of
this source, `state` one of `trying`, `live`, `stopped`. HMC sends it after each read of `kinds`
and when a person starts or stops a rule. The app answers **204** and shows the state on its link:
a pair missing from the list (a target that does not take uploads yet) is not routed. **400** a
body that fails `tools/hmcontract.py` `kind_states_errors`; **403** a person's token; **405** an
app on 2.4, after which HMC sends nothing until the app's contract changes.
For: the link is drawn in the app, so the app is where the person looks for whether it copies.

### `people` (new in 2.8)

Declared as a rel path by an app that names people in its items. It does not need `classify` or
`file`. Both calls use the governor's token. `GET <people>`:

```json
{"label": "documents",
 "people": [{"id": "p12", "name": "Anna", "handle": "anna", "state": "bound", "count": 41},
            {"id": "p13", "name": "Boris K.", "handle": null, "state": "proposed", "count": 3},
            {"id": "p14", "name": "Acme", "handle": null, "state": "ignored", "count": 7}]}
```

- `label`: what `count` counts, a short plain word (`documents`, `photos`).
- `id`: the app's stable id for the person (`[A-Za-z0-9._-]{1,64}`). `name`: the app's local name,
  which the app may spell as it likes.
- `handle`: the HMC household handle the person is bound to, else `null`.
- `state`: `proposed` (found, not decided), `bound` (`handle` is set, and only then) or `ignored`
  (the name is no person). `count`: the items that name the person, an integer of 0 or more.
- **Every household person (App state `household`, §4) appears bound**, with the app's local name:
  HMC never has to propose a person it already holds.

`PUT <people>/<id>` with any of `{name, handle, state}`, JSON:

- `name`: the local name; the app renames whatever carries it (file names). **400** when empty or
  taken by another person.
- `handle`: bind to that household handle; `state` becomes `bound`. If another local person is
  already bound to that handle, the app **merges** this one into it (the items move over, this id
  is gone) and answers the **survivor**. **400** for a handle that is not in `household`.
- `state: "ignored"`: the name is no person; the items keep no person, and a later find of the same
  name stays ignored. `state: "proposed"` undoes an ignore.
- **200** the Person (the survivor after a merge); **404** an unknown id; **403** a person's token;
  **401** no token.

**A binding is never dropped by HMC.** A household person HMC renames keeps its handle; the app's
local name changes only through `PUT name`. The app owns what its items are called, HMC owns who the
household is.

HMC reads `people` when the operator opens the app's Persons page and sends `PUT` only on the
operator's word. `tools/hmcontract.py` `people_errors` and `person_errors` check the two answers.
For: the app finds names, only the household knows who is a person; one page in HMC decides each
name once, for every app that asks.

### `file` (new in 1.63)

Declared as a rel path, only by an app that declares `classify`. A document with `file` and no
`classify` is refused. `GET <file>?uri=hm://<app>/<kind>/<id>` with the governor's token:

- **200** the item's **original bytes**, `Content-Type` its media type, **`X-HM-Sha256`** the
  lowercase hex SHA-256 of the body (equal to the `sha256` its `events` entry named), and
  `Content-Disposition: attachment; filename="<name>"` with an **ASCII** filename (no quote,
  slash, backslash or control character; a name that has none falls back to `item`).
- **404** an unknown uri (another app's included), or an item since removed. **403** a person's
  token. **401** no token.
- Read-only and repeatable: the same item answers the same bytes, and nothing is marked seen.

For: HMC never stores the bytes it routes. A delivery it made itself passes through a spool it
holds, but an app's **own intake** (its bot, its mailbox, its own upload) reaches HMC only as an
`events` entry. Copying such an item by a ruleset needs the bytes once: HMC fetches them at copy
time, checks the SHA-256 against both the header and the event, sends them to the target as any
delivery, and drops them with the spool. An app without `file` keeps the 1.62 behaviour: the item
is scored and never copied. HMC bounds the read by the target's `max_bytes` and its own upload
limit, and skips the copy when the bytes exceed either.

### The news carrier, `hm-news/1` (new in 2.6)

A news topic routed to another app is one file: `Content-Type: application/vnd.hm.news+json`,
UTF-8 JSON, at most 64 KiB, served by the source's `file` and copied as any routed document.

```json
{"schema": "hm-news/1", "topic": "hm://hmnews/topic/42", "kind": "event",
 "headline": "Book fair opens in Frankfurt", "summary": "Two or three sentences.",
 "facts": ["The fair runs five days."], "where": "Frankfurt", "who": ["Frankfurter Buchmesse"],
 "published": 1796900000, "language": "en", "machine_written": true,
 "sources": [{"title": "Fair opens", "url": "https://example.org/a", "feed": "Example News"}]}
```

- `schema` is `hm-news/1`; `topic` the topic's uri (§11, the uri); `published` unix seconds of the
  digest this file carries; `language` its code; `machine_written` is `true` when a model wrote the
  text, and a receiver says so wherever it shows it.
- `headline` 1 to 200 characters, `summary` 1 to 1200, `facts` at most 6 strings of at most 400,
  `where` a string of at most 100 or `null`, `who` at most 5 strings of at most 100, `kind` one of
  the source's `kinds` or absent.
- `sources` 1 to 20, each `{title, url, feed}`: `url` an `http(s)` address, `title` and `feed` at
  most 200 characters.
- **Never the article text.** A source is a link; nothing longer than the limits above travels.
  For: the articles belong to their publishers, and the receiver needs the event, not the story.
- The same digest gives the same bytes, so a second copy is HMC's duplicate; a new digest of the
  topic is a new file. A receiver keys what it files on `topic` and keeps the newest `published`.
- A key outside this list is ignored by a receiver, and `tools/hmcontract.py` `news_errors` checks
  the rest.

### Checking it

`contract-check` probes every declared routing route: each refuses an external user with 401; with
`--token` (a person's token) `search` answers a schema-valid body and refuses an empty `q`,
`resolve` answers 404 for a uri that does not exist and 200 for each row `search` returned,
`ingest` refuses a JSON body with 415, and `events`, `classify`, `file` and `people` refuse the person with 403.
With `--gov-token` (the governor's) it also validates an `events` page and sends `classify` an
unknown uri (404, or 409 with the purpose off), asks `file` for an unknown uri (404) and for one
uri of an `events` page (200, the `X-HM-Sha256` header equal to the digest of the body and to the
event's `sha256`; skipped when the page has none). For contract 1.32 it also checks a
small `all` page, resumes with its last id and compares a single score using the
returned source basis. **It never sends a real upload or a `DELETE`**: a
check that writes on every enroll is a check with side effects. `vectors.json` carries example
bodies of every route with the verdict a reader must reach; `tools/mock-hmc`'s demo app is the
reference behaviour, uploads and undo included.

## 12. Observability, `observability` (1.10)

```json
"observability": {
  "metrics": "metrics",
  "series": [
    {"name": "hmtree_people", "meaning": "people in the tree"},
    {"name": "hmtree_login_failed_total", "meaning": "failed sign-ins since start"}
  ],
  "dashboard": "observability/dashboard.json"
}
```

- **`metrics`** (required in the block): relative path of a Prometheus text exposition. It answers
  **private callers without a token** and refuses everyone else (404, so the route does not show):
  Prometheus scrapes the app's own port on the LAN and holds no app token. How to tell a private
  caller is `blocks/observability.md` and `blocks/security.md` (*X-Forwarded-For is evidence,
  never authorisation*): an app behind a tunnel that trusts the leftmost entry serves its metrics
  to the internet.
- **`series`**: the metric families worth a panel, each `name` (a Prometheus metric name,
  `[a-zA-Z_:][a-zA-Z0-9_:]*`, exactly as exposed, `_total` included for a counter) and `meaning`
  (one line a person reads, never a unit dump). Each name once. Not every exposed family: the
  list is what the app wants charted, and the exposition may carry more.
- **`dashboard`** (optional): relative path of a Grafana dashboard JSON model (the `dashboard`
  object with `panels`, not an import envelope), served under the same gate as `metrics`. Its
  queries select the app with `job="<app>"` and name no datasource, so Grafana's default
  (Prometheus) answers them in any house. HMC sets the dashboard's `uid`, folder and title; the
  app owns the panels. Without one, HMC draws a generic dashboard: probe up, probe time, scraped,
  and one panel per declared series.
- **Labels HMC sets.** HMC scrapes with `job` and `instance` both `<app>` and probes `health`
  through its own origin, so a broken router shows while the app still answers directly. An app
  never sets `job` or `instance` itself.
- **`health` is not repeated here.** It is the liveness signal (§1) and stays where every reader
  already finds it.

For: declared by the app, the scrape job, probe, dashboard and alert path move with the app,
instead of being written by hand in HMC's Prometheus configuration.

### Checking it

`contract-check` fetches `metrics` (it runs from a private address): 200, and every declared
series name appears as a sample or `# TYPE` line. If `dashboard` is declared it fetches it too:
200, a JSON object with a `panels` list. Run from outside the private ranges, both checks fail,
which is the gate working.


## 13. Views, `views` (1.13)

What an app's content looks like to a generic client, so a native client draws a list,
a detail and an edit form of any app without code for that app. Declared as a rel path,
`"views": "api/v1/views"`; `GET` it with the person's `hm-access/1` token (401 to an external user).
The answer is **`hm-views/1`** (`contract/hm-views.schema.json`), the same for every person:

```json
{"schema": "hm-views/1", "entities": [
  {"kind": "person", "title": {"en": "People", "ru": "Люди"}, "icon": "people",
   "list":   {"path": "api/v1/people", "page": "cursor", "search": true},
   "detail": {"path": "api/v1/people/{id}"},
   "fields": [{"key": "name",    "type": "text",  "role": "title"},
              {"key": "born",    "type": "date",  "role": "subtitle", "label": {"en": "Born"}},
              {"key": "photo",   "type": "image", "role": "thumb"},
              {"key": "parents", "type": "ref",   "of": "person", "many": true}],
   "layouts": ["list", "gallery", "custom:hmtree.canvas"],
   "actions": [{"id": "edit", "label": {"en": "Edit"}, "method": "PATCH", "path": "api/v1/people/{id}",
                "form": [{"key": "name", "type": "string", "label": "Name"}]}]}
]}
```

- **`kind`** is one of the document's `entities` (§1), so every item has a uri
  `hm://<app>/<kind>/<id>` that §11 `resolve` answers. Each kind once.
- **`title`**, a field's `label`, an action's `label`: a text per language, `en` always, other
  keys two-letter codes. The client picks the household language (§4 settings) and falls back
  to `en`. A field without a label is labelled by its key.
- **`icon`** (optional) is a word the client maps to its own symbols; an unknown word draws the
  generic one. Never a file: the client draws its tab bar before it fetches anything.
- **`list.path`** answers pages; **`detail.path`** names `{id}` exactly once.
- **`list.random`**, **`list.histogram`** (optional booleans, 1.14) declare the random order and
  the month histogram (Items below). `histogram` needs a field with role `date`.
- **`list.window`** (optional integer of days, 2.25, needs a field with role `date`): the days a
  client reads before it draws **More** (Items below, *Window*).
- **`list.range`** (optional, 2.26, needs a field with role `date`): `{end, days}`, `end` the key of
  the `date` or `datetime` field an item ends at, `days` the longest range answered, at least 42
  (Items below, *Range*).
- **`fields[].type`** is closed: `text`, `number`, `bool`, `date`, `datetime`, `image`, `geo`,
  `ref`, `uri`, `enum`, since 1.14 `video` and since 1.25 `file`. A client drops a field of a type it does not know
  and draws the rest of the entity (1.14), so a type added by a minor never blanks a view. `of` names a ref's kind and only a ref's; `choices` belong to an enum and
  only to an enum; `many: true` makes the value a list. `id` is every item's own key, not a field.
- **`file`** (1.25) is a downloadable original: `{path, mime, name, bytes?}` (Items below). It may
  be `many: true`, each element independently actionable, and never carries a role (no role
  accepts a `file`). The client opens, shares or saves it by `mime`: `application/vnd.apple.pkpass`
  offers Wallet, `application/pdf` a viewer, anything else share or save. An absent or null value
  draws no control. For: `image` is a picture and `uri` an absolute link the client opens, so a
  PDF, a `.pkpass` and an original scan need their own type.
- **`role`** places a field in a generic layout, each role on at most one field: `title` (a
  `text`, **required**: every layout draws one), `subtitle` (text, number, date, datetime, enum
  or uri), `thumb` (an `image`), `date` (a `date` or `datetime`), `geo` (a `geo`). A role's field
  is never `many`.
- **`layouts`** are the views the app's own web UI has, in the order it offers them (1.15): a
  layout the data would allow but the web does not draw is left out. For: a client draws what is
  declared, and views the web lacks read as a different app. Each once,
  in the app's order of preference: `list` (title, subtitle, thumb),
  `gallery` (needs `thumb`), `timeline` (needs `date`), `map` (needs `geo`), or
  `custom:<app>.<module>` for a view the app wants drawn bespoke. A custom
  layout names this app: the install's name (§2 rule 8), so a client finds its module by the
  app's `product` (§4 `GET apps`). The client takes the first layout it can draw: a client without the
  module goes on to the next generic one, and with none left opens the app's web view.
  **A custom module reads only what the views declare**: the entity's list and detail, its
  refs, and other entities of the same app. Data it needs is a new read-only entity, not a
  private endpoint, and a string the app computes (a ticket's wall clock, a duration) is a
  field rather than arithmetic in the client. For: as entities the data stays behind one auth,
  `contract-check` exercises it, and the fallback layouts show the same items.
- **`gallery`** (optional, 1.15) is how the `gallery` layout tiles: `{"tile": "square" | "whole",
  "columns": [n, ...]}`. `square` is a contact sheet, each thumbnail cropped to a square; `whole`
  is a stream, every picture at its own shape, the columns laid out independently. `columns` are
  the counts a phone offers, each once, 1 to 6, the first the default. Absent: `whole`, `[1, 2]`.
  For: a client without it either crops pictures or shows a photo library one picture per screen.
- **`map`** (optional, 1.61) on an entity whose `layouts` include `map`: `{"path": "<rel>"}`, the
  **map index**, a path relative to the base that takes no placeholder and is not the list's.
  `GET <path>` as the person answers **200** `{"items": [{"id", "geo", "date"?, "thumb"?}]}`:
  every item of the entity the person may see whose `geo` field has a value, in one answer, no
  paging and no order. `id` is the Item's id, `geo` `{lat, lon}`, `date` the `date` role's value
  and `thumb` the `thumb` role's rel, each left out when the entity has no such role or the item
  no value. Every 200 carries **`ETag`**; a request whose **`If-None-Match`** matches it answers
  **304** with no body. The tag changes whenever an entry would: an item placed, moved, redated,
  given another picture, deleted, or shown or hidden to the person. A client keeps the index,
  draws it at once and revalidates it; an item opened from the map is read by its detail path.
  **An `image` rel's picture is stable**: an app that changes the picture behind a rel answers a
  new rel, so a client may cache a picture by base and rel. There is no `since` delta: thousands
  of entries are a few hundred kilobytes, and an unchanged index costs a 304; a carried copy
  with changes is §16 `sync`. For: a map otherwise pages every item on every visit to draw
  positions, dates and thumbs it already had.
- **`list.filters`** (optional, 1.15) narrow the list to one of a set of choices, the way the web
  puts tabs above a view: `[{"key": "tree", "label": {"en": "Trees"}, "path": "api/v1/trees"}]`.
  `key` is the query parameter, a word that is none of the list's own (`limit`, `after`, `q`,
  `order`, `histogram`, `until`), each once. `GET <path>` answers **200** `{items: [{id, title}]}`,
  the choices the person may see in the app's order, `id` as an Item's id and `title` a string.
  The client draws them above every layout of the entity with **All** first, which sends no
  parameter (its name is `default_label` where declared, 2.30); a single choice draws no switch. `GET <list.path>?<key>=<id>` answers only the items
  that belong to that choice and combines with every other parameter (`q`, `random`, `histogram`,
  `until`, `after`); an id not among the person's choices is **404**. A custom module receives
  the selected choice and passes it to the list. For: a choice list rather than a new entity,
  because an entity is a tab of its own.
  **A field filter** (1.16) has no `path`: its `key` names a `bool`, `enum` or `ref` field of the
  entity, not `many`, and `label` is optional (the field's label). The list takes
  `?<key>=<value>`: `true` for a bool, one of the `choices` for an enum, the referenced item's id
  for a ref; any other bool or enum value is **400**, a ref id the person cannot see **404**. The
  client draws a bool as a chip that is on or off and an enum as a chip with a menu, beside the
  search row; a ref draws no chip: the client uses it to open the items of one referenced item
  (a place's photographs, `?place=<id>`). A ref filter may name a `many` field (1.44): the list
  answers the items whose list holds the id (one person's photographs, `?who=<id>`, of a photo
  that shows several). Several filters combine with AND, and with every
  other parameter as above. For: a field filter needs no choice list because the field's type
  already names the choices.
  **A choice filter may be created into** (1.16): `"create": {"label": text, "form": [input]}`
  (an action form, below). `POST <filter.path>` with the form answers **201** `{id, title}`, the
  new choice, which the client selects; **400** a value refused, **403** the person may not. The
  client offers it beside the choices and, when the person has no choices, on the empty list.
  For: a choice is not an item, so an entity action, which answers an Item, cannot create one.
  **The unfiltered choice's name** (2.30): a choice filter's optional `default_label` (text) is drawn
  in place of "All". It names the choice that sends no parameter and changes nothing else.
  **Unread counts** (2.30): a choice may carry `unread`, and the answer beside `items` may carry
  `unread` for the unfiltered choice: `{items: [{id, title, unread: 3}], unread: 12}`. Each is an
  integer from 0, the items new to the person in that choice by the app's own rule, the number its
  web shows. Absent is unknown and 0 is nothing new: both draw no badge, and a client never puts 0
  where the key is absent, nor adds the counts up, since one item can be in several choices. An
  assistive technology hears the choice's name, then the count in words ("Markets, 3 new"), and the
  name alone without a badge. Counts are read with the choices and are not carried (§16): offline a
  client draws no badge.
  **`seen`** (optional, rel, 2.30) marks a choice as looked at: `POST <seen>?<key>=<id>`, without the
  parameter for the unfiltered choice, no body, as the person, answers **204**; an id not among the
  person's choices is **404**. It moves the same mark the app's web moves, so the choice's `unread`
  starts again from now. A repeat is harmless and takes no `Idempotency-Key`. A client calls it when
  the person opens the choice and its first page is drawn, then draws that choice without a badge;
  it is not queued offline and a refusal is not shown. **Reading never marks**: `GET` of the
  choices or of the list, filtered or not, moves nothing. For: a prefetch, a widget or a relay
  reading a list is not the person looking at it. HMC's relay does not pass `seen` on (§4).
  **A choice filter's `of`** (optional, 1.33) names one of `sync.kinds` (§16): each choice is
  the item `hm://<app>/<of>/<id>` of that kind, with the choice's `id`. In an app declaring
  `sync`, `POST <filter.path>` then takes `Idempotency-Key` and answers `ETag` and `Location:
  hm://<app>/<of>/<id>` as an item create does (§16 Writes), the body staying `{id, title}`; a
  repeat answers the original **201** and creates nothing. The new item comes in the next walk,
  and the choice list answers it at once. A queued operation or filter value holding the
  choice's `local:<uuid>` id gets the `Location` id. For: a choice that is also a carried item,
  created offline, must be named before its id exists.
  **A choice filter's membership field** (optional, 1.54): a field of the entity with the
  filter's `key`, type `ref`, `many`, and the filter's `of`. Its value lists `hm://<app>/<of>/<id>`
  of every choice the item is in, and only of choices the person may see; `?<key>=<id>` answers
  exactly the items whose field holds that choice, so a client with a carried copy filters it
  without a connection, by the same rule. An item joining or leaving a choice, or the choice
  becoming visible or not, is a change of the item (§16). A field of that key with another shape
  is refused. Without the field the filter is a network read. For: a filter applied on the server
  only cannot be reproduced on the carried copy.
- **`list.picture`** (optional boolean, 1.16, needs `search`): `GET <list.path>?q=<text>&match=picture&limit=<n>`
  answers **200** `{items, next: null}`, the items whose picture looks most like the words, best
  first: a handful of guesses, never ranked with the words. It takes no `after`, `order` or
  filter; any other `match` is **400**; an app whose picture model is off answers an empty page.
  The client offers it the way the web does: when a search finds nothing, a "Search by picture"
  button, and it marks what comes back as picture matches. For: it is opt-in because a likeness
  score cannot tell a real query from a typo (§11 `search`).
- **`list.preview`** (optional string, 1.43, needs a field with role `thumb`): the key of an
  `image` field of this entity, not `many`, with no role, that every list item carries: the same
  picture as the thumb, scaled to a long edge of about 1280 px (never the original, which can be
  tens of megabytes). A client that looks at one picture closely, a model judging a photo or a
  large tile, fetches it instead of the thumb; a contact sheet keeps the thumb. An item with no
  picture has neither. A generic layout draws no field for it.
- **`list.near`** (optional boolean, 1.41, needs a field with role `thumb`): `GET
  <list.path>?near=<id>,<id>,...` with 1 to 200 ids of this kind answers **200** `{"model":
  "siglip2-vit-b16", "groups": [["812", "815"]], "missing": ["90"]}`: each group is two or more of
  the asked ids the app counts as **the same shot** (a burst, a re-take, a re-encoded copy), by its
  own model and its own threshold; `missing` the asked ids it holds no picture vector for. An id
  that does not exist or that the person may not see is in neither, so the answer says nothing
  about it. Each asked id at most once in the whole answer, groups and their ids in the order
  asked. While the app's picture model is off, `model` is null, `groups` empty and every visible
  id `missing`. No id, more than 200, or an empty id between commas is **400**; other list
  parameters are not combined with it. For: a second copy of the model in the asking app is a
  second download, a second setting and a second opinion of what "the same" means. Vectors never leave the app (§11 `classify` keeps the same rule); a
  read, so HMC's relay passes it to a task token unchanged (§4).
- **`actions`** (optional) are what the person may do to an item: `id`, `label`, `method`
  (`POST`, `PUT`, `PATCH`, `DELETE`), `path` (may name `{id}`), and `form`, a list of
  **hm-settings/1 fields** (§6) without `layer`, `group` or `ref`, of types `string`, `int`,
  `bool`, `enum`, `url`, `secret` (and, only in action forms, `date`, `datetime`, `item`, `items`,
  `lines`, `file`): one
  form renderer draws settings and content. A `DELETE` takes no form. **`when`** (optional, 1.28, item actions only) is `{<key>: [value, ...]}`: each key
  names an `enum` field of the entity, each list is non-empty and drawn from its `choices`. The
  client offers the action on an item only when that item's value of every key is in its list;
  an item without the value is not offered it. Several actions may share an `id`'s purpose with
  different `when` (`edit-train`, `edit-stay`), each with its own form. The app still checks: an
  action run on an item it does not fit answers **400** and changes nothing.
  **An `item` input** (1.30) picks an item of kind `of`, which names one of the document's
  `entities`; `of` belongs to an `item` input and only to it. Its value is the picked item's `id`
  (a string). The client offers the items of that kind from that entity's list path, searching
  when its `list.search` is declared; with a carried copy of that kind (§16 `sync.kinds`) it
  picks from the copy without a connection. There is no multi-pick in 1.30. The prefill is the id
  of an item field of the same key with type `ref` and the same `of` (the id inside its
  `hm://<app>/<of>/<id>` uri). The app still checks: a value that is not the id of an item the
  person may see answers **400**. This is not the `ref` word withdrawn in 1.24, which named a
  household value; this names an item. An input type a client does not know leaves the action
  unoffered (1.30): an older client does not offer an action whose form holds an input type it
  does not know. For: attaching an existing item needs the item, and an id typed into a string
  input is not a form anybody can fill.
  **An `items` input** (1.39) picks several items of kind `of`, **in order**: its value is a
  non-empty list of distinct ids, and the order the person (or the calling app) gives is the
  order the app keeps. It is offered as an `item` input is, from the list path or the carried
  copy. The prefill is the ids of an item field of the same key with type `ref`, the same `of`
  and `many: true`, in that field's order. The app still checks: an empty list, an id twice, or
  an id the person may not see answers **400** and changes nothing.
  **A `lines` input** (1.39) is a list of short texts, as in a menu form (§4 Menu, 1.36): each
  non-empty and without a line break, at most `max` of them (optional, positive). Its value may
  be an empty list. The prefill is an item field of the same key with type `text` and
  `many: true`. Neither takes a `default`. Both are new types, so an older client leaves the
  action unoffered (1.30) instead of sending one value where a list is due. For: an ordered set
  with chapter names must be declarable, since the relay relays only a declared action (§4 Task
  tokens).
  **A `file` input** (1.33) attaches files: `accepts` (optional, `type/subtype` or `type/*`
  entries, absent means any), `max_bytes` (optional, positive integer) and `many` (optional
  boolean). Its value is a stage id (§16 Staged files), or with `many` a non-empty list of them.
  It is valid only in an app that declares `sync.stage`. The client stages each file first, then
  sends the action naming it, online or from its outbox alike. The app checks each stage at the
  action: unknown or another person's **400**; a type outside `accepts` or over `max_bytes`
  **400**; expired **410** `{error, stage}`; already attached by another operation **409**
  `{error, stage}`, `stage` the refused stage's id. Every refusal writes nothing and leaves every named stage unattached, so the
  draft and its files stay with the client. A success attaches all of them in the same write
  as the action; the item then lists them as `file` fields and §16 Resources.
  **An input may name itself in every language** (2.36). For example,
  `"labels": {"en": "Name", "de": "Name", "ru": "Имя"}`, and `helps` in the same shape.
  The plain `label` stays required and `help` stays optional. If a map is present,
  its `en` must equal the corresponding plain string. An enum may also declare
  `choices_texts`, a map from values in `choices` to localized texts, each with `en`.
  Untranslated choices display their value. The same document can be cached across
  language changes. The action still sends the original field keys and enum values.
  **An action of another method without a form** runs when the person picks it,
  with `{}` as its body (and `ids` for a `many` one): no sheet, since a form with no fields
  has nothing to save. For: an empty sheet whose Save never enables is a dead end. The client prefills a form key from the item field of the same key.
  **Prepared item forms** (optional `prepare`, 1.17): an action with a non-empty
  `form`, an item `{id}` path and a method other than DELETE may declare
  `"prepare": "api/items/{id}/proposal"`. This is a relative path naming `{id}`
  exactly once. After the person chooses the action, the client POSTs `{}` there
  with the same person token and language as the item request. It shows a
  cancellable loading state; preparing is never triggered while listing items.
  The endpoint authorizes visibility and edit rights before asking any model.
  **200** answers `{"values": {<form key>: <typed initial value>},
  "proposals": {<string form key>: <plain model text>}}`. Both maps are required;
  either may be empty. Keys must be declared form inputs; secret inputs cannot
  be prefilled or proposed. Values match their form type (date/datetime keep
  their existing wire shapes); proposals are plain strings for string inputs.
  A model outage answers **503**, a refused request **400/403/404**, with the
  normal error body. The client shows the failure and offers retry/cancel;
  it never substitutes a call to the saving action.

  Preparing **does not create, edit or delete content**, including blank fields.
  If a description exists, `values.description` keeps it and
  `proposals.description` carries the model's separate suggestion. If it is
  blank, `values.description` may start with the suggestion. The client opens
  an editable form with those initial values and shows differing model text
  beside its input, labelled as a proposal, with an explicit Use proposal choice.
  Initial proposed text must still be submittable without retyping it: compare
  against the item's original values, not against the proposal as a saved value.
  Only an explicit form submission calls the action's ordinary method/path with
  the person's chosen values. Cancel, closing the form and a failed preparation
  make no saving request. A model never writes the description directly.
  Older clients may ignore `prepare` and offer the ordinary form without a
  suggestion; its normal validation/save behavior remains valid. The read-only
  contract checker validates the declaration but never calls preparation, which
  may incur a model cost.

  An action form also takes **`date`** and **`datetime`** inputs (1.16), never a setting: the
  client draws a date or a date-and-time picker and sends `YYYY-MM-DD`, or RFC 3339 with the
  device's offset, the values an item's `date` and `datetime` fields carry, so a prefill
  round-trips. The app reads a datetime in its own zone. For: a typed string would be a date the
  phone cannot pick.
  **An action whose `path` names no `{id}`** (1.16) acts on the entity, not on an item: a `POST`
  that creates. The client offers it beside the list (a + button, a menu when there are several)
  and on the empty list, its form starts empty, and it answers **201** with the new Item, which
  the client opens. **It carries the selected choice of each choice filter** as the list does,
  `POST <path>?<key>=<id>`, and All sends none; the app files the new item there or answers **400**
  when it needs a choice and none was sent, never guessing one. For: a new item belongs to the
  choice the person is looking at, and a client that dropped it would file it elsewhere.
  **`many: true`** (1.16) is a `POST` that names no `{id}` either and acts on
  several items: the client offers it in select mode and sends its form with `ids: [<id>, ...]`
  added; it answers **200** `{items: [Item]}`, the changed items, or **204**. An item action names
  `{id}`; an entity or `many` action is a `POST` without it. Deleting several items needs no
  `many` action: the client sends the item's `DELETE` once per id.
- **`entities`** are in the order the app's web offers them (1.16): **the first is the app's
  home**, the one its web opens on, and the client opens it first.

The document also carries three optional keys of the app as a whole (1.16):

- **`help`**: a text per language, plain paragraphs separated by a blank line, shown from the
  app's menu.
- **`theme`**: `{"scheme": "light" | "dark", "accent": "#rrggbb"}`, both optional; absent, the
  client follows the system and its own accent. It describes this deployment's skin, so a skinned
  app answers its skin.
- **`ask`**: `{"path": <rel path>}`. `POST` `{"q": text, "lang": code}` answers **200**
  `{"answer": text, "refs": [hm uri]}`, the answer plain text in the person's language and `refs`
  the items it is drawn from, which the client shows as rows and opens like a `ref`; **400** an
  empty `q`, **503** the model is unavailable.

For: one closed vocabulary. A type or role the client does not know is a view it cannot draw, so
both lists are closed and grow only by a minor.

### Items

`GET <list.path>?limit=<n>&after=<next>` (and `&q=<text>` when `search` is true) answers **200**
`{items: [Item], next}`: `next` is opaque, the `after` of the next page, null on the last. With
`page: "none"` (a short list) everything comes at once and `next` is null. A `q` the app cannot
search is ignored: an app that declares no `search` drops `q`. **400** a malformed `after` or `limit`.

**As a client** (§14): a list pages as §4's paging, the
previous page's `next` sent back as `after` until it is null, and a `next` already given is an
error rather than a loop. A layout word the client does not know is a layout it cannot draw, so
it goes on to the next one, as with a custom module it lacks.

`GET <detail.path>` answers **200** one Item, **404** an id the person cannot see.

**Window** (`list.window`, 2.25, needs a field with role `date`): the days a client reads on its
own. The list answers newest first by the `date` role, as `list.order`. A client walks pages while
the last item it holds is within `days` of now, then stops and draws **More**, which reads one
page per tap. The web draws the same. For: a list with no natural end (news, a feed) read to its
end is slow in any mode, and a person reads its last month. An app whose `sync.window` names the
kind answers the same days, so More is where the device's copy ends.

**Range** (`list.range`, 2.26): `GET <list.path>?from=<YYYY-MM-DD>&to=<YYYY-MM-DD>` answers every
item that touches a day from `from` to `to`, both included, however long before `from` it began.
A day is the one the item's own value prints, in its own offset; a value that prints only a
month or a year is all of it. The item runs from its `date`
role to its `end` field: an `end` at 00:00 ends the day before, and an item with no `end`, or one
not after its start, is on its first day only. Oldest start first, ties by the app's own order,
paged by `next` with the same `from` and `to`; it combines with `q` and the field filters, and the
ids and items are those of the list. **400** one of the two without the other, a malformed day, a
`to` before `from`, more than `days` days, or either with `until`, `order` or `histogram`. For: a
calendar draws one month or one day, and a list that pages back by start cannot say when nothing
longer is still running.

**Random** (`list.random`): `GET <list.path>?order=random&limit=<n>` answers **200** `{items, next}`
with up to `n` items the person may see, drawn at random over the whole list, `next` null; asking
again draws again. It takes no `after` or `q`.

**Order** (`list.order`, 1.46, needs a field with role `date`): `GET <list.path>` lists by the
`date` role's value, newest first, ties by the app's own order, and `GET <list.path>?order=oldest`
lists oldest first; both page by `next` as usual and combine with `q`, the field filters and
`until` (which keeps its newest-first window). A choice filter (one with `path`, an album) keeps
that choice's own order and ignores `order`. Items without a date come last in either order. A
`next` from one order sent with the other is **400**, as is any other `order` value but `random`.
The client draws a direction button beside the search row, newest first by default. For: a
library is read by when the items are from, not by when they arrived.

**Histogram** (`list.histogram`): `GET <list.path>?histogram=month` (and `&q=` when `search` is
true) answers **200** `{buckets: [{key, count}]}`, `key` a `YYYY-MM` month of the `date` role's
value and `count` its items, newest month first, only months that have items, over exactly the
items the list answers for the same `q`. Items without a date are in no bucket. With it the list
takes **`until=<YYYY-MM>`**: the items dated in or before that month, ordered by the `date` role
newest first, paged by `next` as usual; this is how a scrubber restarts the list at a month.
**400** a malformed `until` or `histogram`.

An **Item** is `{id, <field key>: value, ...}`: `id` is the uri id (`[A-Za-z0-9._-]{1,64}`), the
other keys are declared fields only. A list item may carry only the fields its layouts draw; the
detail carries every field the person may see. A key absent is not drawn, `null` is empty.
Values by type:

| type | value |
|---|---|
| `text` | string |
| `number` | JSON number |
| `bool` | `true` / `false` |
| `date` | `YYYY`, `YYYY-MM` or `YYYY-MM-DD` (a family tree knows a year more often than a day) |
| `datetime` | RFC 3339 with an offset |
| `image` | a path relative to the base, fetched with the same token |
| `video` | a path relative to the base, fetched with the same token; it answers `Range` (1.14) |
| `file` | `{path, mime, name, bytes?}` (1.25): `path` relative to the base, fetched with the same token as an `image`; `mime` the media type that route answers with, non-empty `type/subtype`; `name` the filename to save as, non-empty, no `/`; `bytes` an optional non-negative integer; no other key |
| `geo` | `{lat, lon}` in degrees |
| `ref` | `hm://<app>/<of>/<id>`: a kind this app's views declare opens its detail, anything else goes through HMC's `resolve` (§4) |
| `uri` | an `http(s)` URL or an `hm://` uri |
| `enum` | one of `choices` |

An **action** sends its form as a JSON object of `{key: value}` (`Content-Type:
application/json`) and answers the fresh Item (**200**, **201** for a `POST` that creates), or
**204** for a `DELETE`; **400** `{error}` a value refused, **403** the person may not. The views
document is the same for everyone, so the 403 is how an action the person lacks shows. An app
that declares `sync` (1.29) also takes `Idempotency-Key` and `If-Match` and answers `ETag` and
`Location` (§16).

### Checking it

`contract-check --token <person>` fetches `views` and validates it (the rules above the schema
subset cannot say live in `hmcontract.views_errors`), then per entity: the list refuses a
stranger, a page of three is valid and resumes from its `next`, `q` answers when declared, an
unknown id is 404, and the first item's detail is valid; with `random`, a random draw of three is a
valid page with `next` null; with `histogram`, the buckets are valid and the list at the newest
bucket's month answers items dated in or before it; with a field filter (1.16), the list at the
filter's first value (`true`, the first choice, the first item of the referenced kind) is a valid
page whose items carry that value, and a malformed bool or enum value is 400; with `picture`,
`q=a&match=picture` is a valid page with `next` null and `match=nope` is 400; with `near` (1.41),
the first page's ids answer valid groups and an empty `near=` is 400. Read-only: it never calls an action
or `ask` (a model run). Without a token it checks only the stranger's 401. `tools/mock-hmc`'s demo
declares one entity per layout plus `custom:demo.board`, an `edit` action and a `new` entity
action on its notes; its photos declare `random` and `histogram` and a detail-only `video` field
(1.14), field filters `favorite` and `place`, `picture` and a `date` many action (1.16); its
document carries `help`, `theme` and `ask` (a canned answer).

## 14. SDK conformance cases, `hm-sdk-cases/1`

Not a minor: nothing changes on the wire. The cases are how a client SDK proves it follows this
file, so every SDK is checked by **the same data** rather than by its own tests. For: a second
SDK ported from another SDK's tests would copy that SDK, not the contract.

**Files.** `contract/sdk-cases.json` holds the cases, `contract/sdk-cases.schema.json` their format.
Each SDK vendors both with the schemas and `vectors.json`, pins them, the mock and the kit to
**one hmkit commit**, and refuses to run when a vendored file differs from that commit byte for
byte. `vectors.json` stays the source of token verdicts; the cases do not repeat it.

**A case** has a stable `id`, the `spec` section it checks, the minor it arrived in (`since`), and
ordered `steps`. A step names an **operation** from the closed list in the file (`login`, `me`,
`apps`, `refresh`, `logout`, `app_get`, `parse_contract`, ...), its `args`, an optional handle
(`as`) that later steps refer to, and an `expect`: no `expect` means the step must succeed;
`result` means it succeeds and its normalized result matches; `error` names the failure's
category, `unauthenticated` (401), `forbidden` (403), `http` (with `status`), `contract`,
`decoding` or `transport`. Matchers are closed too (`$len`, `$type`, `$min`, `$max`, `$has`); an
object matches when the keys it lists match.

**A runner** (each SDK's test target) must:

- call its SDK's **real public operations**; a raw HTTP client beside the SDK proves nothing.
- start a **fresh `mock-hmc --test-control`** on loopback per case, with startup, request and
  teardown deadlines, and always reap it.
- fail, never skip, an unknown operation, an unknown matcher, a case it does not run and a missing
  vendored file; a runner that skips reports a pass it never ran.
- substitute as the file's `substitutes` says: `$now` at each step, `$now:<name>` once per case at
  its first use and the same string after. For: an exact replay that straddles a second is
  otherwise a different request, and the mock rightly answers 409.
- report the hmkit commit, the format, and passed, failed, skipped and not-run totals, per case id.
  No credential, token or uploaded content in a report; results are normalized so none reaches it
  (`snapshot` and `compare` handle a refresh token without showing it).

**The test interface.** `mock-hmc --test-control` adds `/_mock/control` (shorter access-token
lifetimes, refusing the access tokens issued so far, revoking every refresh token, a fault on one
path), `/_mock/mint` (a device token from the published test key) and `/_mock/requests` (what
reached the mock since the last reset, so a case asserts "one refresh" by the server's count, not
by the client's transport). Without the flag every `/_mock/` path is a 404. HMC never serves them.
Faults and clocks belong here, never in sleeps or in an undocumented production route.

**What stays in a client repository**: UI, storage, OS integration and platform-only regressions.
A Swift or Kotlin behaviour that no section of this file states is a contract question to raise
here, not a case to copy.

**Coverage**: the file lists what is covered, and `tools/sdk-cases run` passes every case through
its reference client: the document reader (§0/§1), the session (§4/§5), app access (§2/§3) and
routing with the upload index (§4) and views (§13: the document, languages, unknown types and
layouts, paging, search, detail, random, histogram, both kinds of filter, picture search, item,
entity and many actions, choice creation, prefill, ask and opening a ref), the carried copy
(§16: snapshot paging, `since`, tombstones, the stale cursor, `scope`, a repeated operation,
`If-Match`), and the person API
(§4: account, the 404 of an *admin* route, people, access, passphrases,
attention, settings, system, API tokens, app operations and audit). Not yet covered: Registry,
link tiles and Files, and the views' formless actions, which the demo does not declare; an SDK's own tests for those are not conformance evidence.

## 15. Data reset, `admin.reset` (1.20)

Re-importing is often cheaper than repairing, and a source experiment leaves rows that are easier
to drop than to fix. So every app may offer to **empty a declared part of its data**, and the one
rule that makes it safe is that **it never happens without a snapshot taken just before**.

**Declared** as `admin.reset`, a path like the other admin routes. It requires `admin.backup`
(§8): the snapshot is the undo, and an app that cannot take one cannot offer a reset.

**`GET <reset>`** lists the scopes with what each would remove now:

```
{"scopes": [{"key": "all", "label": "Everything", "description": "…",
             "counts": {"notes": 12, "events": 40}},
            {"key": "notes", "label": "Notes", "description": "…", "counts": {"notes": 12}}]}
```

- `key` matches `[a-z][a-z0-9_.:-]{0,63}`. **`all` is always present**: everything the app holds
  except what follows. Others are the app's own (`source:<name>`, `faces`).
- `counts` maps a noun to a non-negative integer: what the scope deletes, counted the way the
  app's own screens count it. It is shown to the admin **before** they confirm, so it must be
  current, not cached.
- **Never in any scope:** people and their levels (§7), settings (§6), the
  snapshots themselves, and the contract state HMC pinned. A reset empties content; the app still
  signs in, keeps its configuration and still knows who may use it.

**`POST <reset>`** `{"scope": "<key>", "confirm": "<app>", "snapshot": "<snapshot id>"}`:

- `confirm` is the document's `app` id, typed by the person: a request that names another app,
  or none, is **400**. An unknown `scope` is **400**.
- `snapshot` names an entry in the app's own `GET <backup>` list **created within the last
  900 s**. Missing, unknown or older is **409** `{"error": "fresh snapshot required"}`. The app
  checks this itself: a reset must not depend on every caller remembering to back up first.
- The scope is deleted **in one transaction**; dependent rows go with it (events created
  by a source go with the source). Files the rows owned are removed after the commit, never
  before: a failed transaction must leave the files the surviving rows point at.
- **200** `{"scope": "<key>", "removed": {"notes": 12}, "snapshot": "<id>"}`. `removed` uses the
  same nouns as `counts`.
- Writes require `Content-Type: application/json`, **415** otherwise (§7). **409** while a
  snapshot or another reset is running.

**Who may call it:** an admin's `hm-access/1` token only. **Not the governor's own** (`sub:
"hmc"`, §8): HMC does not reset anything by itself, a reset is a person's decision, and the
audit line names that person. The app logs the actor, scope, snapshot and `removed`.

**HMC's half.** HMC offers a "Reset data" fold in the app's admin settings (`blocks/admin.md`):
the scope picker with the counts from `GET`, the app id typed to confirm, then **`POST <backup>`
first** and the reset with the id it returned; if the snapshot fails there is no reset. HMC
audits both and shows the snapshot the data can be restored from (by §8's restore, the whole
app directory). The phone does not offer it.

`contract-check` validates the `GET` body (`all` present, keys and counts well formed), refuses
`admin.reset` without `admin.backup`, refuses an unauthenticated `GET`, and with `--token` checks
that a `POST` without the JSON type is 415 and one with a wrong `confirm` is 400. **It never
resets.** The reference is `tools/mock-hmc`'s demo app (scopes `all`, `notes`, `events`).


## 16. The carried copy, `sync` (1.29)

An app may carry the person's whole authorized data on the device, sync it whenever a connection
exists and keep working without one, writes included. `blocks/sync.md` holds the agreed semantics
and the reasons; this section is the wire. A native client is built from this text.

**The declaration.** `"sync": {"url": "<path>", "kinds": ["<kind>", ...], "stage"?: "<path>", "offline"?: [Class], "window"?: {"<kind>": <days>}}` in the document (§1).
`url` is relative to the base; `kinds` is non-empty, each one of the document's `entities` and
of the views' entity kinds (§13). A declared kind is **carried whole**: its list and search can
run on the device. A kind not listed (photos held by another service) stays a network read. An app that
declares `sync` takes the write headers below on **every** §13 action.

**The revision log.** One counter per app, a monotonically increasing integer. Every create,
edit, delete and change of who may see an item takes the next value; the item's **`rev`** is the
value of its last change. A delete leaves a **tombstone** kept at least **90 days**. A restore
(§8) or a reset (§15) lifts the oldest kept revision past every cursor handed out before it.

### `GET <sync>`

As the person (§3), JSON. Query: **`since`** (optional, a revision the client holds), **`after`**
(optional, the previous page's `next`, opaque), **`limit`** (optional, 1 to 500, default 200).

- No `since`: a **snapshot**, every item of a declared kind the person may see. With `since`:
  the **changes after it**, one entry per item, its latest.
- **200** `{"as_of": <rev>, "scope": "<token>", "next": "<cursor>" | null, "changes": [Change]}`.
  `as_of` is the counter when the walk's first page was answered; every later page of the walk
  (`after`) answers the same `as_of` and carries no change after it. An item that changes during
  a walk leaves its later pages and comes in the next one. After the last page (`next` null) the
  client stores `as_of` and walks `since=<as_of>` at once.
- **A Change** is either an item, `{"uri", "rev", "item", "resources"}`, or a tombstone,
  `{"uri", "rev", "deleted": true}` with **`reason: "revoked"`** when the item still exists but
  the person may no longer see it. `uri` is `hm://<app>/<kind>/<id>`; `item` is what the kind's
  detail path answers (§13); a tombstone carries nothing else. A client applies a tombstone for a
  uri it never held as a no-op: an app may send one for an item the person never saw.
- **A Resource** is `{"path", "sha256", "bytes", "mime", "optional"}`: a file the item needs on
  the device (a booking's PDF and its rendered pages, a pass, a portrait), `path` relative to the
  base, fetched with the same token as an `image`, its hash checked after download. `optional:
  true` may be left behind under storage pressure (photo and media originals); documents, their
  previews, passes, notes and itinerary data are never optional. An item with no file lists none.
  From 2.25 a Resource may carry **`class`** (one of `sync.offline`'s ids) and **`at`** (ISO 8601
  UTC or null, the date its age limit reads: when a photo was taken, not when it arrived), always
  together, and a Resource with a class is `optional: true`. *Storage classes* below.
- **`scope`** is opaque and changes when what the person may see changes as a whole (a trip shared
  or unshared, a tree granted, an access level, §7). A client whose stored `scope` differs from
  the one answered walks a snapshot.
- **410** `{"error"}`: `since` (or a cursor's walk) is older than the oldest kept tombstone, or
  ahead of the counter (the app was restored or reset). The client walks a snapshot and keeps
  its old copy until the new one is complete. **400** a malformed `since`, `after` or `limit`.
  **403** the person has no access to the app. A client meeting 403 or 404 keeps its copy and
  walks a snapshot when access returns; it never wipes on a network error or a 5xx.

### Storage classes (2.25)

`"offline": [{"id": "<word>", "label": {"en": "..."}, "default": {"days": <n> | null, "bytes": <n> | null}, "mode_default": "carry" | "cache"}]`,
ids unique. A **class** is a kind of file the person budgets on its own: a photo library's
thumbnails and its originals are two. `days` null is all ages, `bytes` null no cap, `days` at
least 1 and `bytes` at least 0.

- **The person's values stay on the device.** A client offers each class of each carried app as
  one row group under the app's name: the mode, the age and the size. It starts from `default`
  and `mode_default`; a value the person set is never replaced by a later default.
- **`carry`** fetches the class's files on every walk, newest `at` first, until a limit is
  reached. **`cache`** fetches a file when it is first shown and keeps it under the same limits.
  An age of all ages with a size of 0 keeps nothing.
- **A file is kept while its class fits**: `at` within the age limit and the class's kept bytes
  within the size, whichever is reached first. Over either, the oldest `at` leave first; a null
  `at` is older than every date. A file that left is fetched again on demand when it is shown.
- **The item stays.** Only the file leaves; the item, its other Resources and its list and search
  on the device are unchanged. A walk is complete (§16, `blocks/sync.md`) without a classed file.
- A Resource with no class follows `optional` as before.

### Windows (2.25)

`"window": {"<kind>": <days>}`: each key one of `sync.kinds` with a field of role `date` (§13),
`days` at least 1. The kind is carried for its last `days` only, dated by that field.

- **The app may leave out** of a snapshot or a `since` walk an item of the kind dated before the
  window by its own clock. A delete is a tombstone as always.
- **The client drops** every item of the kind dated before its window by the device's clock at
  the end of each walk, with no tombstone and nothing shown as deleted. An item without a date
  stays.
- **On the device** the kind's list and search cover the window. Older items are a network read,
  the list's *Window* (§13) **More**.

### Staged files (1.33)

`"sync": {..., "stage": "<path>"}`, `stage` relative to the base. A file reaches an item in two
steps: the client stages it under a UUID it chose, then an action names that UUID (§13 `file`
input). Each step is repeatable on its own, so a lost reply on either never makes a second
copy. Everything is as the person (§3); a stage belongs to the person who made it.

- **`PUT <stage>/<uuid>`**, `multipart/form-data`: `file` (required, the bytes, filename and
  type in the part header), `sha256` (required, lowercase hex of the bytes), `filename`
  (optional, overrides the part's). `<uuid>` is a client UUID, in practice the outbox operation's
  `op_id` for this file.
  - **201** Stage: stored.
  - **200** Stage: this UUID already holds these bytes (same `sha256`); nothing new is stored.
    This is the resume after a lost reply or a restart.
  - **409** `{error, stage: Stage}`: this UUID holds other bytes; nothing written. A client never
    reuses a UUID for another file.
  - **400** not a UUID, no `file`, `sha256` missing or not matching the bytes. **403** the person
    may not write in the app. **413** over the app's upload limit. **415** a body that is not
    `multipart/form-data`.
- **`GET <stage>/<uuid>`**: **200** Stage; **404** unknown, or another person's; **410**
  `{error}` expired. A client that does not know whether its upload landed asks here, or simply
  sends the `PUT` again.
- **`DELETE <stage>/<uuid>`**: **204** removed, or already gone; **409** `{error, stage}` already
  attached. Cancelling a draft deletes its stages and writes no content.
- **A Stage** is `{"id", "sha256", "bytes", "mime", "name", "expires", "attached"}`: `id` the
  UUID, `mime` the type the app stored it as, `name` the filename, `expires` ISO 8601 UTC,
  `attached` null or the `hm://<app>/<kind>/<id>` of the item it went into.
- **Retention**: an unattached stage is kept at least **7 days** from its last `PUT`; `expires`
  says until when. An attached stage is the item's file from then on: deleting the stage is 409,
  and only an action on the item removes the file. A stage made by a person who then loses
  access to the app stays theirs, unattached, until it expires.
- **Attaching** is the action's (§13 `file` input): all of its stages or none, in the same write,
  under the action's `Idempotency-Key`. A repeat of that key answers the stored answer, so the
  stage is not "already attached" to its own operation; any other operation naming it is 409.

### Writes: `Idempotency-Key` and `If-Match`

A client's outbox (`blocks/sync.md`) sends each operation as the ordinary §13 action with:

- **`Idempotency-Key: <op_id>`**, a client UUID, on every action. The app keeps `(person,
  op_id) → answer` (status, body, and the headers below) for at least **30 days** and answers a
  repeat with the stored answer without running it again. The same key with another method,
  path or body is **409** and runs nothing. 5xx answers are not stored: the operation is retried.
- **`If-Match: "<rev>"`** on an item action (an edit or a delete), the `rev` the draft was made
  from. It is checked after access (an item the person may not see stays **404**):
  - the item is deleted: **410** `{"error", "tombstone": {"uri", "rev", "deleted": true}}`, nothing
    written; the draft is offered for recreation or discard;
  - the item's `rev` differs: **412** `{"error", "rev": <current>, "current": <Item>}`, nothing
    written; the client sends it again over that `rev` under a new key (the latest change wins);
  - a value that is not a quoted integer: **400**. Without `If-Match` the write is unconditional,
    as the web's.
- **The answer** of a single-item action carries **`ETag: "<rev>"`**, the `rev` the item took
  (a delete's tombstone included), and a create carries **`Location: hm://<app>/<kind>/<id>`**,
  the item it made, whatever item the body answers (a booking create may answer the trip).
  The `ETag` is then the created item's. The client replaces a `local:<uuid>` id with that uri's
  id in its queued operations, and bases a queued edit's `If-Match` on the `ETag` of the write
  before it. A `many` action's answer carries neither; its items arrive by the next walk.
  A queued operation whose `item` input (§13) holds a `local:<uuid>` id gets it replaced by the
  `Location` id like its target.
- **A choice create** (§13, a choice filter with `of`) is an item create here: `Idempotency-Key`
  stored and replayed, `ETag` the new item's `rev`, `Location` its uri.

**What a client does with failures** is `blocks/sync.md` "Writes": network errors, 429 and 5xx
retry with backoff; 401 waits for sign-in; 412 is sent again over the current `rev`; 400, 403, 404,
409 and 410 stop the operation and show it with its draft. Nothing in the outbox is dropped unseen.

### Checking it

`contract-check --token <person>` validates the declaration (`kinds` within `entities` and the
views' kinds), walks a snapshot of pages of two to its end (`as_of` unchanged, no `next` repeated,
every Change and Resource well formed, uris of declared kinds), walks `since=<as_of>` and checks a
`since` far ahead is 410 and `since=abc` is 400. It sends no action. The reference is
`tools/mock-hmc`'s demo: all four kinds carried, notes visible per person (owner, or shared), a
note `delete`, the photos' attachments and original as Resources, `scope` from the person's
access level, and `--test-control` `prune_tombstones`, which drops every tombstone so an older
`since` is 410. With `sync.stage` it stages a synthetic file under a fresh UUID, repeats it (200, same Stage),
sends other bytes under the same UUID (409), reads it back (200), deletes it (204) and reads it
again (404). It attaches nothing. The mock's demo declares `stage`, a `note` action `attach`
with a `file` input, and a `--test-control` `expire_stages`. The SDK cases `sync.*` check paging, `since`, tombstones and `revoked`, the stale
cursor, the scope, a repeated operation and the 412/410 conflicts. From 2.25 it checks `offline`
ids are unique, each `window` key is a carried kind with a `date` role, and every walked
Resource's `class` is a declared id with `at` beside it and `optional: true`; the mock's photo
original is class `originals`.

## 17. The photo library, `photo_sync` (1.66)

What a photo app serves so a device can follow the sync board (§4): proof that a device's upload
is live in the app, a 30-day bin for deletes made on a device, and a feed of deletes for the
devices. For: the board is one policy per account, and a phone may only free or delete what the
app can prove it holds.

**The declaration** in the document (§1):

```json
"photo_sync": {
  "path": "api/hm/photo-sync",
  "rows": {"new_items": ["to_hmfoto"], "deleted_items": ["to_hmfoto", "to_device"]}
}
```

`path` relative to the base, without a leading slash; `rows` the board rows (§4) the app supports
and the directions of each, which HMC turns into the board's `allowed` (`both` is allowed where
both directions are). A row the app leaves out stays `["off"]`. 1.66 defines the routes for
`new_items` and `deleted_items`; 1.67 adds `POST albums` for `new_albums`, `album_contents` and
`deleted_albums`. An app declares an album row only once it serves that route. `corrections: true` (1.70) says the
app serves the routes of **Corrections** below; it is not a board row.

**Routes**, under `<base>/<path>`, every one with the person's token through HMC's mount (§3),
about the caller's own items only. An item that is someone else's answers as `unknown`, never
as "not yours", so it tells nothing about the other person's library.

| Route | Body | Answer |
|---|---|---|
| `POST proof` | `{items: [{uri, sha256}]}`, 1 to 500 | **200** `{items: [{uri, sha256, state, part, delivered}]}`, in the order asked |
| `POST bin` | `X-HM-Board: <revision>`, `Idempotency-Key`; `{device, confirmed, items: [{uri, sha256, deleted}]}`, 1 to 500 | **200** `{items: [{uri, result, reason, expires}]}`; **409** `{error, revision}` nothing binned |
| `GET bin` | `after`, `limit` (1 to 500, default 100) | **200** `{items: [{uri, binned, expires, device}], next}` |
| `POST bin/restore` | `Idempotency-Key`; `{uris: [uri]}`, 1 to 500 | **200** `{items: [{uri, result}]}` |
| `GET deletes` | `after`, `limit` (1 to 500, default 100) | **200** `{deletes: [{id, uri, kind, origin, at}], next}` |
| `POST albums` (1.67) | `X-HM-Board: <revision>`, `Idempotency-Key`; `{device, ops: [Op]}`, 1 to 100 | **200** `{ops: [{result, reason, uri}]}`, in the order sent; **409** `{error, revision}` nothing written |

**`proof`** is a read and safe to repeat; a device asks it immediately before every batch it
frees, never from a cached answer. `state`:

- `live`: the item is the caller's, not binned, and `sha256` is the digest of its original
  (`part: "original"`) or of a part delivered with it (`part: "live_video"`, a Live Photo's
  video). `delivered` the ISO 8601 UTC time the app stored that part.
- `binned`, `gone` (deleted, or never there), `unknown` (another person's, or a uri the app
  does not know), `mismatch` (the caller's item, other bytes). `part` and `delivered` null.

Identical bytes elsewhere in the library are not proof: only the `uri` the device's own receipt
names counts. A device frees an asset only when every part it sends is `live` and its `delivered`
is at least the board's `cleanup.after_days` ago.

**`bin`** moves deletes a device saw into a bin for **30 days**, then removes them for good.
`X-HM-Board` is the board `revision` the device read; if the person's board is newer, `sync` is
off or `deleted_items` lacks `to_hmfoto`, the whole batch is **409** with the current `revision`.
`deleted` is the ISO 8601 UTC time the device saw the asset go. Per item, `result`:

- `binned` with `expires`; `already_binned` with the first `expires` (a repeat moves nothing);
- `refused` with `reason`: `unknown`, `mismatch` (the item's original is not `sha256`: the device
  holds an older mapping), `gone`, or `before_since` (`deleted` is earlier than the row's `since`:
  a change from before the person turned the row on is never acted on).

A batch of more than 100 items without `confirmed: true` is **409** `{error: "burst", count}`:
the device asks the person first. A device never sends an asset it freed itself (`cleanup`), and
the app keeps no rule that would tell one apart, so that is the device's to hold. `Idempotency-Key`
as §16: the same key answers the stored answer.

**`bin/restore`** brings binned items back as they were, same uri: `restored`, `not_binned`,
`expired`. **`GET bin`** pages by increasing order of binning; `device` the device that sent it.

**`deletes`** is what the devices delete. `kind` is `item` (1.66 defines no other); `origin`
`explicit` when the person chose "delete here and on device", whatever the board says, or `board`
when the item was deleted in the app while the person's board had `sync` and `deleted_items` with
`to_device`. A board entry is recorded at the moment of the delete and never later: turning the row
on does not replay earlier deletes. An item a device sent to the bin, and the bin's expiry, record
nothing, so a device's own delete never comes back to it. Pages as `GET bin` by increasing `id`,
`next` the `after` of the next page, null at the end. Entries are kept until the account goes;
each device keeps its own cursor, and no device acknowledges for another.

**As a device.** Match a `deletes` uri only against this device's own delivered receipts and
the local asset each one came from; an unknown uri is skipped. An already missing asset is success.
Advance the cursor only after the page is handled or saved as pending work.
### Albums (1.67)

An album here is the photo app's album the person **owns**, the one the app lets only its owner
(or an admin) change. Another person's album is never synced by a device, in either direction,
and a device's shared and smart albums are never sent: shared albums are the phone platform's own.
For: a phone syncs only the albums its person owns.

**HMFoto to the device** is the §16 carried copy. An app that declares an album row adds `mine`
to every album Item it answers there: `true` when the caller owns it. A device acts only on
`mine: true` albums and only where the row allows `to_device`: `new_albums` makes the album on the
device, `album_contents` applies the members, `deleted_albums` removes the device's album (its
photos stay). A row turned on takes the carried copy as it is then as its baseline; tombstones the
device walked before that are not acted on.

**The device to HMFoto** is `POST albums`. `X-HM-Board` and `409` are `bin`'s: a newer board or
`sync` off refuses the whole batch and writes nothing. Each Op is gated by its own row, which
must allow `to_hmfoto`, else that Op is `refused` with reason `row_off` and the rest still run:

| `op` | Fields | Row | Does |
|---|---|---|---|
| `create` | `source`, `title`, `items: [uri]` | `new_albums` | a new album owned by the caller; `source` (the device's own album id, 1 to 200 characters) already used by this person answers the existing album as `existing`, so a reinstalled device finds it again |
| `add` | `album`, `items: [uri]` | `album_contents` | appends the members not already in it, in the order sent |
| `remove` | `album`, `items: [uri]` | `album_contents` | removes those members; one not in it is skipped; the album may become empty |
| `rename` | `album`, `title` | `album_contents` | sets the title; the later write wins |
| `delete` | `album` | `deleted_albums` | removes the album; its photos stay in the library |

`album` is the album's §16 uri; `title` 1 to 200 characters. `result` per Op: `done` with the
album's `uri`, `existing` with it (`create` only), `refused` with `reason`: `row_off`, `unknown`
(another person's album, or one the app does not know: never "not yours"), `gone` (deleted since),
or `invalid`. A member uri the caller cannot see is skipped silently, as a hidden one is in §16.
Changes travel as deltas, so two devices adding at once both land and a remove never undoes
another device's add; a repeat of the same Op writes nothing. A device sends only album changes
made at or after the row's `since`.

### Corrections (1.70)

A photo app may propose corrections to a person's photos (dust, sensor spots, scratches, glare)
and keep each accepted one as a **corrected version** of the item: a file beside the original,
never a new item. The item's uri, its original and the original's `sha256` never change, so
`proof`, `bin` and a device's receipts keep naming the original. For: the corrected picture
reaches the phone's own library as an edit the person can undo, with no second upload.

**Routes**, beside the others under `<base>/<path>`, with the same token and the same rule: the
caller's own items only, an item of someone else answers as unknown.

| Route | Body | Answer |
|---|---|---|
| `GET corrections` | `state` (`proposed`, the default, or `accepted`), `uri`, `after`, `limit` (1 to 500, default 100) | **200** `{items: [Finding], next}` |
| `GET corrections/<id>/preview` | `side` `before` (default) or `after` | **200** `image/png`, the region around the finding; **404** unknown |
| `POST corrections/decide` | `Idempotency-Key`; `{decisions: [{id, decision}]}`, 1 to 100, `decision` `accept` or `reject` | **200** `{items: [{id, result, reason, state}], versions: [{uri, corrected}]}`, in the order sent |
| `POST corrections/accept-above` | `Idempotency-Key`; `{min_confidence, uris}`, `uris` optional, 1 to 500 | **200** `{accepted, photos, versions: [{uri, corrected}]}` |
| `GET versions` | `after`, `limit` (1 to 500, default 100) | **200** `{versions: [{id, uri, sha256, corrected, at}], next}` |
| `GET versions/file` | `uri`, `corrected` | **200** `image/png`, `ETag: "<corrected>"`; **404** `{error}`, `changed` when `corrected` is no longer the item's version |

**A Finding** is `{id, uri, sha256, kind, confidence, review, correctable, auto, state}`: `id` an
integer, `sha256` the original's, `kind` `dust`, `scratch` or `glare` (an app may add kinds; a
device shows an unknown one by its name), `confidence` 0 to 1, `state` `proposed` or `accepted`.
`review` true is a finding a person must look at one by one (a face or text in the region);
`correctable` false has no fix yet and is shown, never accepted; `auto` true is exactly what
`accept-above` would take, so a device shows the rule without restating it. Pages by increasing
`id`, `next` as `deletes`.

**`decide`**, per decision, `result` `done` with the finding's `state` after it, or `refused` with
`reason`: `unknown`, `not_correctable` (an accept of one with no fix), `invalid`. Accepting an
accepted one, or rejecting a rejected one, is `done` and changes nothing. Rejecting an accepted one
takes it out of the version. `versions` names each item whose corrected version changed, with its
new `corrected`. **`accept-above`** accepts every `auto` finding at or above `min_confidence`,
over `uris` when given, else over all the caller's. Never automatically: a run only proposes.

**`versions`** is every change of an item's corrected version, by increasing `id`: `corrected`
the `sha256` of the corrected file, or null when the item is back to its original (rejected or
reverted in the app). `sha256` the original's, `at` ISO 8601 UTC. An item may appear many times;
the last entry is its state. A device keeps its own cursor and walks from 0 when new. **`versions/
file`** answers the corrected file of `uri` when its version is still `corrected`: a lossless PNG
of the **shown** picture, orientation applied (the EXIF orientation is 1), the original's ICC
profile and EXIF carried, at the original's full size. Pixels outside the corrected regions are the
original's, copied.

**As a device.**

- Act only on a uri of this device's own delivered receipts, as `deletes`; skip an unknown one.
  Advance the cursor only after the page is handled or saved as pending work.
- Write the last `corrected` of each uri as a **recoverable edit**: the platform's edit that keeps
  the original (iOS: a content edit with adjustment data `formatIdentifier` `hm.photo.correction`,
  `formatVersion` `1`, data `{"uri", "corrected"}`), or, where the platform has none, a copy of the
  original the device keeps. Never an overwrite that cannot be undone. Encode the PNG as the
  platform requires, at the asset's full size; a file whose size is not the local asset's full
  shown size is not written and is reported.
- Record `(local asset, uri, corrected)` for every write. The asset stays the item: the upload
  index never sends it as a new item, and `proof` and `bin` keep sending the receipt's original
  `sha256`, never the digest of the written bytes.
- `corrected: null` undoes this device's write only where the asset still carries it (its mark,
  its recorded digest); an asset the person edited since is left alone.
- An undo made on the device (iOS Photos' Revert) stays on the device; the app's version is
  changed only by `decide` or in the app.
- No board row gates it: an accept is the person's own decision about that photo, as an explicit
  delete is (§17 `deletes`). A device may offer to review without writing back.
