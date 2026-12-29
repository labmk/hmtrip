# HMTrip

HMTrip keeps the travel documents of a family. It reads tickets, confirmations and notes and makes a
timeline, a map, the filed originals and one printable kit from them.

The input is what the airline, the rail operator and the booking site sent, plus your own notes. The
result can be read without a connection. Documents are read on your own server unless you choose a
hosted model.

![HMTrip's timeline for an invented trip to Spain: flights, hotels and visits by day](docs/images/main.png)

## What you get

- **Reads what you were sent**: PDFs, wallet passes, emails, photographs and typed notes. Barcodes
  and structured data are read exactly; a language model reads the prose.
- **A timeline** of flights, trains, stays and visits by day, with warnings where something does
  not connect, such as nights with no stay.
- **Trips sort themselves** by date; anything that fits none waits in a tray.
- **A map** of the trip that zooms and pans.
- **One PDF kit**: the timeline, then every document, with barcodes redrawn sharp enough to scan.
- **Wallet passes** one per screen, and a **calendar file** for the trip.
- **Works offline**: the phone keeps the whole trip, and changes made without a connection are
  sent later.
- **Search** across trips, documents and notes; **ask** a question about the trip.
- **People**: a name on a ticket links to someone in the household.
- **Photos** kept with their trip; **deals** from feeds an administrator chooses.
- English, German and Russian; installs like an app.

## Install

HMTrip runs only under [HMC](https://github.com/labmk/HMC), a control panel for a small home
server that installs, updates and backs up apps like this one. HMC also signs people in.

In HMC open the **App Store**, choose HMTrip, and press **Install**.

Then choose models for its purposes in HMC's Models section. HMC holds the provider keys and
meters the calls, and the app holds none. Map tiles and weather are off until an administrator
turns them on. Weather also requires a provider configured in HMC.

## Limits

- It is not a trip planner: trips come from documents, not from typing.
- It does not run without HMC.
- Free text and print-to-PDF documents need a language model; without one only barcodes, wallet
  passes and structured confirmations are read.
- It keeps no identity-document vault: passports stay in the password manager.
- Map tiles, weather and deals call outside services and are off until an administrator turns them on.

## Documentation

- [How to use it](docs/user.md)
- [How it is built](docs/architecture.md)
- [Running it](docs/operations.md)
- [Development](docs/development.md)
- [Changes](CHANGELOG.md)
- [Contributing](CONTRIBUTING.md) and [Security](SECURITY.md)

MIT licence, see [LICENSE](LICENSE). Others' work: [third-party notices](THIRD-PARTY.md). Source: <https://github.com/labmk/hmtrip>.

Made with AI, directed by a human: [AI declaration](AI-DECLARATION.md).
