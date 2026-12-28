# Third-party notices

This project's own code is under the [MIT licence](LICENSE). What it carries or uses from others keeps
the licence named here.

## Data and assets

| What | Licence | Source |
|---|---|---|
| Railway stations, in `data/reference.sqlite` | ODbL 1.0 | trainline-eu/stations, <https://github.com/trainline-eu/stations> |
| Airports, in `data/reference.sqlite` | public domain | OurAirports, <https://ourairports.com/data/> |
| OpenStreetMap map pictures, fetched when a map is shown | ODbL 1.0, © OpenStreetMap contributors | <https://www.openstreetmap.org/copyright> |
| Open-Meteo weather, fetched when used | CC BY 4.0; the free service is for non-commercial use | <https://open-meteo.com> |
| OpenHolidays, school holidays, fetched when used | ODbL 1.0 | <https://www.openholidaysapi.org> |
| Transitous live departures, fetched when used | of each transport operator | <https://transitous.org/sources/> |
| Shapes of some icons, after Material Symbols | Apache-2.0 | <https://github.com/google/material-design-icons> |

## The station database

`data/reference.sqlite` is built by `tools/build_reference.py` from the two sources above and holds
nothing else. Its `stations` table is a derived database under the
[Open Database License 1.0](https://opendatacommons.org/licenses/odbl/1-0/), not under this project's MIT
licence: whoever passes on a changed version keeps it under the ODbL and names trainline-eu/stations.

## Programs in the image

Unmodified, each running as its own program.

| What | Licence | Source |
|---|---|---|
| DejaVu fonts | Bitstream Vera licence, public domain additions | <https://dejavu-fonts.github.io> |
| Python | PSF-2.0 | <https://www.python.org>, base image |
| KItinerary extractor | LGPL-2.0-or-later | <https://invent.kde.org/pim/kitinerary> |
| Poppler tools | GPL-2.0-or-later | <https://poppler.freedesktop.org> |
| Tesseract and its language files | Apache-2.0 | <https://github.com/tesseract-ocr> |
| libjpeg-turbo tools | IJG, BSD-3-Clause, zlib | <https://libjpeg-turbo.org> |
| curl | curl licence (MIT style) | <https://curl.se> |
| Debian packages of the base image | each its own, in `/usr/share/doc` in the image | <https://www.debian.org> |

## Python packages in the image

Unmodified, from <https://pypi.org>, where each package links its source. The ones
this project chose, with their versions, are in `requirements.lock`; the others
come with them. Each package's licence text is in the image beside it.

| Package | Licence |
|---|---|
| annotated-doc | MIT |
| annotated-types | MIT |
| anyio | MIT |
| aztec_code_generator | MIT |
| cffi | MIT-0 |
| click | BSD-3-Clause |
| cryptography | Apache-2.0 OR BSD-3-Clause |
| fastapi | MIT |
| h11 | MIT |
| httptools | MIT |
| idna | BSD-3-Clause |
| opentelemetry-api | Apache-2.0 |
| pycparser | BSD-3-Clause |
| pydantic | MIT |
| pydantic_core | MIT |
| pypdf | BSD-3-Clause |
| python-dotenv | BSD-3-Clause |
| python-multipart | Apache-2.0 |
| PyYAML | MIT |
| starlette | BSD-3-Clause |
| typing-inspection | MIT |
| typing_extensions | PSF-2.0 |
| uvicorn | BSD-3-Clause |
| uvloop | MIT OR Apache-2.0 |
| watchfiles | MIT |
| websockets | BSD-3-Clause |
