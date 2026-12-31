"""The labels a phone shows, in German (hmtrip#233): by their English word, so a new one is one line."""

import re

CELL = re.compile(r"Field (\d+) (label|value)")

DE = {
    "Add a document": "Dokument hinzufügen",
    "Add a journey": "Fahrt hinzufügen",
    "Add a note": "Notiz hinzufügen",
    "Add a stay": "Unterkunft hinzufügen",
    "Add a wish": "Wunsch hinzufügen",
    "Add an activity": "Aktivität hinzufügen",
    "Add documents": "Dokumente hinzufügen",
    "Added": "Hinzugefügt",
    "Address": "Adresse",
    "Air conditioning": "Klimaanlage",
    "Archived": "Archiviert",
    "Barcode": "Barcode",
    "Barcode format": "Barcode-Format",
    "Barcode note": "Barcode-Hinweis",
    "Between": "Zwischen",
    "Boarding passes": "Bordkarten",
    "Booking": "Buchung",
    "Bookings": "Buchungen",
    "By": "Verkehrsmittel",
    "Calendar": "Kalender",
    "Cancelled": "Storniert",
    "Coach": "Wagen",
    "Confirmation": "Buchungsnummer",
    "Connect": "Verbinden",
    "Dates": "Daten",
    "Day": "Tag",
    "Day route": "Tagesroute",
    "Delete": "Löschen",
    "Distance from": "Entfernung nach",
    "Distance, km": "Entfernung, km",
    "Document": "Dokument",
    "Document number": "Dokumentnummer",
    "Documents": "Dokumente",
    "Door code": "Türcode",
    "Duration": "Dauer",
    "Edit": "Bearbeiten",
    "Edited": "Bearbeitet",
    "Ends": "Ende",
    "File": "Datei",
    "Files": "Dateien",
    "First page": "Erste Seite",
    "For offline": "Für offline",
    "From": "Von",
    "Guests": "Gäste",
    "Holder": "Inhaber",
    "Icon": "Symbol",
    "Ignore": "Ignorieren",
    "Ignored": "Ignoriert",
    "Itinerary": "Reiseplan",
    "Journey": "Fahrt",
    "Kind": "Art",
    "Kitchen": "Küche",
    "Late, minutes": "Verspätung, Minuten",
    "Live from": "Live seit",
    "Location": "Ort",
    "Luggage": "Gepäck",
    "Map": "Karte",
    "Mode": "Verkehrsart",
    "Name": "Name",
    "Needs attention": "Braucht Aufmerksamkeit",
    "Nights": "Nächte",
    "Note": "Notiz",
    "Notes": "Notizen",
    "Number": "Nummer",
    "Opening hours": "Öffnungszeiten",
    "Operator": "Anbieter",
    "Original": "Original",
    "PDF kit": "PDF-Mappe",
    "Pages": "Seiten",
    "Passenger": "Fahrgast",
    "Phone": "Telefon",
    "Photo": "Foto",
    "Photos": "Fotos",
    "Picture": "Bild",
    "Place": "Ort",
    "Platform": "Gleis",
    "Price": "Preis",
    "Records": "Buchungen",
    "Ref": "Kürzel",
    "Reference": "Buchungsnummer",
    "Remark": "Bemerkung",
    "Severity": "Schwere",
    "Size, bytes": "Größe, Bytes",
    "Start a trip": "Reise beginnen",
    "Starts": "Beginn",
    "Taken": "Aufgenommen",
    "Tell the AI": "Der KI sagen",
    "Text": "Text",
    "Time": "Zeit",
    "To": "Nach",
    "Travellers": "Reisende",
    "Trip": "Reise",
    "Trips": "Reisen",
    "Type": "Typ",
    "Valid from": "Gültig ab",
    "Valid until": "Gültig bis",
    "Video": "Video",
    "Wallet passes": "Wallet-Pässe",
    "Warning": "Warnung",
    "Washing machine": "Waschmaschine",
    "Weather": "Wetter",
    "What to do": "Was zu tun ist",
    "Where": "Wo",
    "Wi-Fi": "WLAN",
}


def german(node):
    """Every label also in German (hmtrip#233). A label the table does not know stays as it is, and
    tests/test_german.py names it."""
    if isinstance(node, dict):
        # A card's numbered cells are written "Field 1 label": the number is the only thing that varies.
        cell = CELL.fullmatch(node["en"]) if isinstance(node.get("en"), str) else None
        if cell and "de" not in node:
            return {**node, "de": f"Feld {cell[1]} {'Bezeichnung' if cell[2] == 'label' else 'Wert'}"}
        out = {k: german(v) for k, v in node.items()}
        if isinstance(node.get("en"), str) and "de" not in node and node["en"] in DE:
            out["de"] = DE[node["en"]]
        return out
    if isinstance(node, (list, tuple)):
        return [german(v) for v in node]
    return node
