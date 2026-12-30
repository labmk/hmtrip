# HMTrip

**Keep bookings, travel documents and a day-by-day itinerary together.**

Import tickets, hotel confirmations, wallet passes and notes. HMTrip plots your route on a map
and highlights gaps such as a night without accommodation. Download a travel PDF before leaving
or open a saved trip on your phone without a connection.

![HMTrip's timeline and map for an invented trip: rail travel, a stay and a visit](docs/images/main.png)

## Prepare for a trip

- Review flights, trains, stays and activities on the timeline. Check unassigned documents in the tray.
- Search trips and notes, open boarding passes or export the itinerary to your calendar.
- Download **Kit** for a printable itinerary, map and supported documents. For formats such as
  Office and HEIC, the PDF tells you where to find the original. Save those originals separately.
- Sync changes when you reconnect. Detailed street maps and live weather require a connection.

## Install

In the [HMC](https://github.com/labmk/HMC) **App Store**, choose **HMTrip** and press **Install**.
Choose models under **Models** for text extraction. Hosted models receive data for processing.
An administrator must enable map tiles and weather and configure a weather provider.

## Limits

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
