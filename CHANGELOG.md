# Changelog

One section per release, newest first; majors 2 and earlier are in the `the archive` repo.

## Web test isolation (3.19.4)

- Wait for queued uploads before the next web test switches databases.

## Native journey form labels (3.19.3)

- Show German input labels when adding or editing a journey in a compatible native app.

## Documentation (3.19.2)

- Check which documents and maps are available in the travel PDF and offline.

## A fictional trip in the README (3.19.1)

- The README shows an invented rail journey and stay, with the full trip title visible.

## Linux ARM images (3.19.0)

- Release tags include native amd64 and arm64 images for the HMC App Store.

## Choose a weather provider (3.18.0)

- Weather requires configuration in HMC. Choose the free non-commercial service, a commercial key or an own server.
- HMC records who accepted the free-service terms and when. A forecast-only key still shows the forecast.
- Breaking: Weather turns off on upgrade. Configure the provider and enable weather in HMTrip's HMC settings.

## Current offers in Deals (3.17.9)

- Deals hides expired offers at the household’s day boundary and shows dates in its language.

## What others can do (3.17.8)

- `CONTRIBUTING.md` says what anyone can do with the project and how a change gets in.

## Neutral documentation (3.17.7)

- The documentation says in neutral words what the app is and does.

## The AI declaration (3.17.6)

- `AI-DECLARATION.md` says what a human does and what AI does: requirements, development, testing.
- The third-party notices name the DejaVu fonts.

## Sources and licences are named (3.17.5)

- About names where stations, airports, weather, holidays and maps come from, with their licences.
- The station database is under the Open Database License, not CC BY-SA as a comment said.
- `THIRD-PARTY.md` lists every package, program, font, model and data set of others, with its licence; the image carries it.

## A journey is named by its route (3.17.4)

- A journey without a way of travelling is called by its two places, no longer "transport" and the places.

## Warnings name the journey (3.17.2)

- A warning names the journey, such as "train Berlin → Hamburg", not an internal name like "trip1".

## Documents for a first-time reader (3.17.3)

- The README shows a picture, has a Limits section, and tells how to install from HMC's App Store.
- The user guide explains HMC and Tools at the start; long list items are split. Security and contributing notes are added.
- Real first and last names are out of the tests and code comments; invented names stand in.
- House server names and addresses are out of the docs, comments and tests.

## Start and end have one name (3.17.1)

- The phone's booking form says Starts and Ends, as the booking itself does.

## Bookings are found, and an end is shown (3.17.0)

- An activity shows when it ends, on its card and in the phone app.
- The search over all apps finds bookings by title, place and booking number.
- The phone app shows the labels in German for a German household.

## Hours of the right place (3.16.3)

- An activity with a name and no address shows opening hours only when the place found has that name.
- Hours name the place they belong to when that is not the name on the card.
- Places found before are looked up again at the next nightly run.

## The map moves, and has its ground on a wide screen (3.16.2)

- The map can be dragged at once, not only after zooming in, and past the edge of the first view.
- A wide screen's map has its background again; it was left out when it needed more than twenty tiles.
- Zooming in brings finer map detail instead of enlarging the first picture.
- The map in the offline copy is unchanged: one picture with everything inside.

## One size for the name (3.16.1)

- The app's name at the top has one size on every page and in every app.

## Everything in the same place on every screen (3.16.0)

- A trip has three sections, Timeline, Map and Documents, in thumb's reach on a phone; no more side menu.
- Trips are tabs under the header, the one under way or coming next first.
- A trip under way opens at today, with the next departure open and its boarding pass one tap away.
- Warnings stand in the day they are about, with their answer on them; a line at the top counts them.
- The map fills its section and draws for the screen it is on; on a wide screen it stands beside the days.
- Search finds bookings, files (also by name) and notes, as you type.
- View options show one kind of booking, one day on the map, or another order of files.
- Offline mode is a switch in the account menu instead of a question at the first visit.
- Buttons with a fill are easier to read in light mode.

## A sync with no change answers at once (3.15.2)

- A walk renders only the trips that changed since the person's last one; with no change it renders nothing.
- The database counts every write per trip itself, so no way of writing is missed.
- A new day, a new forecast, a map tile that arrives and new settings in HMC count as a change.
- Drawing a boarding pass's code and the kit's map is faster: both keep what was decoded before.

## Waiting its turn for a local model (3.15.1)

- When the local AI works for another app, this app waits its turn instead of trying a stronger model.

## The trip widget knows the city (3.15.0)

- The next trip card carries the trip's own places around the stay of that day: stays, sights, food, stations.
- It counts down to the first departure, and during the trip names the next leg.
- Both cards name their role, so the phone's Trip widget can find them.
- A place typed in by hand is looked up at once, and one without an address near that day's stay.
- A failed Google lookup is tried again at the next run and keeps what was found before.
- The household's home may carry its region. Declares contract 2.29.

## The latest change wins (3.14.3)

- A change made offline over an older copy is sent without asking; the last to arrive wins.
- Only the fields you changed are replaced; somebody else's other fields stay.
- Signing out from HMTrip asks again while changes wait, and deletes the copy on the device.

## Questions on any provider (3.14.2)

- Question answering takes a Claude or Gemini model as well; HMTrip refused both.

## The old plugin settings are gone (3.14.1)

- HMC's settings no longer show the two "moved to Plugins" entries, Google Places key and deal feeds.
- The message to somebody without access names the install, so a second HMTrip says its own name.
- **Operator:** an install older than 3.10.0 updates to 3.14.0 first, or enters both again under Plugins.

## Photos open without a connection (3.14.0)

- The phone carries every trip's gallery, within the limits a person sets on it.
- A photo removed from its album, or a trip no longer shared, leaves the phone with the next sync.
- Photos from the household's library load from a kept copy, also while the library is down.

## A second install's itinerary names itself (3.13.1)

- A second install's trip and pass views carry its own name, as the contract asks.

## Widgets (3.13.0)

- The next trip shows on a home screen: days until it starts, or which day of it this is.
- The next departures and check-ins on live trips show as a list, at most five.
- Both cards are the person's own; neither shows on a TV or another device.

## A second install under its own name (3.12.0)

- HMTrip names itself by its address, so HMC can install it twice.
- The home-screen name follows the install's display name from HMC.

## Shared text is a document (3.11.0)

- HMC routing accepts text/plain: selected text shared from the phone reaches HMTrip.
- The text is filed into the trip as a .txt document and read like one.
- Binary bytes declared as text are refused; a text part is always stored as .txt.
- Attaching staged files in the app still takes PDFs, pictures and passes only.

## Plugins in the app's menu (3.10.0)

- The Google Places key and the deal feeds are set up in HMC's page of the app, under Plugins, by the admin, and
  kept by the app: the key sealed with the deploy secret and write-only, the feeds a list to add, change and
  remove. refs labmk/hmkit#613
- Google Places has a Check that asks Google for a test place and answers what it said, and the state says
  whether a key is set.
- What HMC's settings held of the two is read once at the first copy and never again, so removing a key or the
  last feed is not undone. The old settings stay declared this release, labelled "moved to Plugins", and go next.
- With no feed listed Deals is off; the Deals page points an admin to Plugins.

## AI through HMC's gateway (3.09.0)

- Every model call (`text.extract`, `text.ask`, the labels on a deal) goes to HMC's gateway; HMC
  picks the model, climbs its ladder, holds the key and meters it. refs HMC#658
- The app holds no provider key and no provider request; the OpenAI key setting is gone.
- A reading the app's own check rejects is asked again one rung up; a purpose that is off leaves the
  deterministic readers in charge.
- Contract 2.20 with `ai.gateway`; vendored hmkit gate tools re-pinned, `hmai.py` added.

## The bot wears the app's icon (3.08.0)

- The Telegram bot's profile photo is HMTrip's icon.
- Set when the bot starts on a token: at enroll, and for a bot connected before.
- Once per token and photo; a refusal is tried at the next start.

## Reading progress under the toolbar (3.07.0)

- A bar under the toolbar shows how many documents of the batch are read while reading runs, and
  goes away when the queue is empty.
- `GET api/hm/work` answers it for the signed-in person; the kit's `<hm-bar>` is updated for it.

## Copies from HMC no longer refused while a document is read (3.06.1)

- A reading commits before OCR and before the model, so other writers are not locked out for
  minutes; HMC's Copy existing got 500 "database is locked" on every copy during one.

## Household birth dates (3.06.0)

- Contract 2.11: the contract document declares `profile: ["birth_date"]`, so HMC's App state
  carries each household member's birth date (or none) to hmtrip.
- Vendored hmkit gate tools re-pinned to the 2.11 release.

## Travellers proposed to HMC as people (3.05.0)

- Contract 2.8 `people`: a traveller is one household-level person across trips, listed with the
  number of trips that name them; HMC binds, renames and merges through `PUT`.
- Household people are travellers too; a found name that matches one binds to it.
- Persons fold on the Account page, beside My trips, for administrators: name, Same as, Not a person, Undo; Add to
  household goes to HMC's Persons page.
- Vendored hmkit gate tools and `hmstate.py` re-pinned to the 2.8 release.

## Documentation in the shared structure (3.04.2)

- README, user, architecture, operations, development and agent files written from the code.
- Decision log, design, API note, kit audit, menu and test scope notes moved to `the archive`.
- The changelog of majors 2 and earlier moved there too.

## Finished plans retired (3.04.1)

- Finished plans moved to the `the archive` repo; routing lines no longer cite them.

## A journey's distance and mode for reports (3.04.0)

- Record entity gains `km`, `km_source` and `travel_mode` (flight, train, car, bus, ferry, other).
- `km`: great-circle between the two ends; on the ground times 1.2.
- `mode` stays as typed ("taxi"); `travel_mode` is what a reader counts by.

## App settings in the account menu (3.03.0)

- Account menu gains App settings for hmtrip's admins, to `/_hmc/registry/hmtrip`.
- A member does not see it; HMC refuses that page to anyone but an admin.

## The account menu, the trip's wrench, About, contract 2.2 (3.02.0)

Operator, 2026-12-07 (hmkit 7.03.0, blocks/ui.md "Behind the account button" and "Tools go
behind the wrench"): every app drew its own menu, and hmtrip's drawer ended in Settings, an
"Account (HMC)" link and a "Signed in as" footer. Reason: two entries for one idea read as one,
and a tool is looked for in one place.

- Account menu at the far right of the header: Account, About, Reload, Sign out, nothing else.
  A `<details>`, so it works with JavaScript off; Reload appears only when a script can run it.
- Settings is Account (same `/settings`), its first line linking to HMC's account; the Security
  fold, which only said that, is gone.
- Archive and un-archive moved to a wrench on a trip's own pages (a POST form without
  JavaScript, the confirm dialog with it) and left the trip's button row and the Account page.
- The drawer keeps trips, Start a trip and Deals; its Manage part and footer are gone. From 900px
  the header bar stays on every page so the menu has a place.
- About (`/about`, public): app, version (asked of `/version`, never cached), installed or
  browser, a line of help.
- Contract 2.2: `place` on the Status node (`status`) and the Deal feeds setting (`plugins`).
  hmkit 7.03.0 vendored; the document declares `"contract": "2.2"`.
- New strings in en, de and ru; the unused Manage, Security and "signed in as" strings left.

## Light and dark only (3.01.0)

Operator, 2026-12-06 (hmkit 7.01.0): Tron is dropped to concentrate on a proper light and dark,
and small-caps labels went after a UI-slop audit.

- `app/static/tron.css`, its tint line and the `theme` instance setting are gone; the device decides.
- Drawer section titles, day headers and photo-day headings are sentence case, no letter-spacing.
- The unused `theme*` strings left the three dictionaries.

## Contract 2.0 (3.00.0)

HMC#527, hmkit docs/contract-2.0-plan.md step 2: HMC speaks one contract major, and 2.0 drops
the 1.x admin surface and the unmanaged app. hmkit 7.00.0 is vendored.

- The document declares `"contract": "2.0"`; `admin` carries backup only.
- An unset `HMTRIP_MANAGED_BY` now stops the start, as a missing HMC key already did.
- The governor routes no longer test for an unmanaged instance, and its tests are gone.
