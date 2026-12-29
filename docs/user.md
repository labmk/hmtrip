# Using HMTrip

HMTrip keeps a family's travel documents. **HMC** is the control panel of the home server that
runs it. HMC signs you in and holds the household settings, so you open HMTrip from HMC.
**Tools** is the wrench button in the header: most actions on a trip start there.

## Bring documents in

- **Add a booking** in Tools, or the plus in Documents: upload PDFs, pictures, wallet passes (`.pkpass`), emails
  (`.eml`) and calendar files. The same file twice is filed once.
- **Tell the AI** in Tools: type what you know ("dinner at Casa Lucio Friday 21:00") and add a file
  if you have one; the words become a note and are read for bookings.
- **HMC**: its upload point and the phone's share sheet, including selected text (a schedule,
  booking notes), which is filed as a text document and read like one. From inside a trip, the
  phone files into that trip; otherwise into your newest live trip, or a new one.

Barcodes, wallet passes and structured confirmations are read without a model. Free text and
print-to-PDF documents need one; a model can take a minute per document. The page notices
when reading is done, and a bar under the header shows how far the documents have got while it runs.

## Trips

- A trip is named by month and country ("August 2026 · Spain"). Documents join the trip whose dates
  they fall in; one that fits none, or two at once, waits on **Pending**.
- **Start a trip**, and **Rename, archive, delete**, are in Tools. An archived trip stays but takes no
  new documents; **Archived trips** in the view options lists them.
- One trip per tab under the header: the one under way or coming next first, past ones last. With a
  single trip there are no tabs, and its name stands under HMTrip.
- The timeline shows the forecast for the places in the trip when weather is enabled. Beyond the
  forecast it shows typical temperatures if the provider offers historical data. An administrator
  sets up weather in HMC under **Apps → HMTrip**.

## Finding your way

A trip has three sections, bottom left on a phone and beside the name on a wide screen:

- **Timeline**: the days. A trip under way opens at today, with the next departure open and its
  **Boarding pass** button; **Today** at the bottom leads back there.
- **Map**: the trip's places. Drag it to look around, zoom for more detail.
  The corner button shows the whole trip again. On a wide screen the map also stands beside the days.
- **Documents**: boarding passes, the PDF kit, the calendar file, every file by the day of its booking,
  files nothing was read from (read again or delete), and the trip's notes.

**Search** is bottom right and finds bookings, files and notes. The button above it is Tools in the
Timeline, the whole trip on the Map, and a plus in Documents. The view options in the header show one
kind of booking, one day on the map, another order of files, and the warnings put aside; a dot says
that something is left out. **Ask AI** in Tools answers a question from the trip's records.

## The timeline

- Cards by day: journeys read `11:45 – 14:50 (3h 05m)`, `+1` when they land the next day; the
  duration counts the time zones. A stay sorts at the end of its first day.
- Tap a card to fold it open. **Edit** any record: your values win and nothing is overwritten.
  **Delete** removes it. **Add by hand** in Tools makes one.
- **Warnings** stand in the day they are about: a night with no stay, an arrival at one station and a
  departure from another. Each has its answer: **Connect** two legs, **Add stay** for the nights, or
  **Ignore**. A line at the top says how many are left and leads to the first.
- Wishes with no day and the photos come after the last day.

## Take it with you

- **Kit**: one PDF with the timeline, the map and every document behind it. Originals go in page
  for page; wallet passes with Aztec codes are redrawn. Files that cannot be drawn (Office, HEIC)
  get a page saying where the original is.
- **Passes**: every wallet pass on the trip, one screen each, with its barcode; open one in Wallet.
- **Calendar**: the trip as a `.ics` file.
- **Widgets**: on a phone's home screen, days until the next trip, or which day of it this is and
  what comes next; the trip's own places in the city you are in, with stays, sights, food and
  stations told apart; and the next departures and check-ins. Only on your own screens, never on a TV.

## Offline

Turn on **Offline mode** in the account menu and the device keeps your trips: records, documents, the kit, the calendar, the map
and the passes. Changes made offline (a note, a booking, an edit, new documents) wait in **Not sent
yet** and are sent when a connection returns. If somebody
changed the same thing meanwhile, the change that arrives last wins. Signing out, or turning Offline mode off,
deletes the copy and asks first while changes wait.

## Photos

Photos taken during the trip sit with it, on the server by default, or in the household's photo
library when one is connected.

In the iPhone app the gallery opens without a connection too. Thumbnails are kept, and a photo you
have opened stays, both within the size and age you set for HMTrip. Originals from the household's
photo library need a connection.

## People

Each traveller on a ticket is a person. A name links to someone in the household when it matches
their name or the travel name they set in **Settings → Profile** (exactly as a boarding pass prints
it). A trip can be shared with any household member.

The same name on two trips is one traveller. Administrators find them in the **Persons** fold on the
Account page, beside **My trips**: each shows its name, who in the household it is, and how many trips name it.

- A name found on a ticket is **new** until it is decided. Then choose one:
  - **Add to household** goes to HMC's Persons page, which creates the person.
  - **Same as** picks someone already in the household.
  - **Not a person** puts the name aside: a seat stays, the name goes, and it is not proposed
    again. **Undo** brings it back.
- The name is edited in the fold and follows on every trip. Binding to the household never renames.

## Deals

Travel offers from the feeds an administrator chose, in Tools. Dismiss one, or add it to a
trip. Offers with a last date before today in the household’s time zone are hidden. Offers
without dates stay visible. Dates use the household’s language. Off until an administrator lists a feed: in HMC, on HMTrip's page, under Plugins, Deal feeds
(add, change or remove an address; each must be an https feed).

## Plugins

An administrator sets these up once for the household, in HMC on HMTrip's page, under Plugins.

- **Google Places**: the API key that gives places their opening hours and their point on the trip
  widget. Without it only places whose documents carry coordinates are on the widget.
  - A place with a name and no address gets hours only when the place found has that name.
    Hours of a place with another name say whose they are.
  - The key is typed once and never shown again. Leave the field empty to keep it, or tick Remove.
  - **Check the key** asks Google for a test place and says what it answered.
- **Deal feeds**: the addresses the Deals page reads.

## The account menu

At the top right: Account, Offline mode, About (version and how to use the app), App settings for
administrators, Reload and Sign out.
**Settings** holds your language and travel name. Household settings (models, map tiles, weather,
home) are HMC's, under Apps, HMTrip; the Google Places key and the deal feeds are under its Plugins.
