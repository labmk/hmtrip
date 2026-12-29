"""Reproduce the README timeline with a fictional trip and invented bookings."""
import os
import sys
from contextlib import contextmanager
from pathlib import Path

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tests import hmc

TITLE = "Kite Bay"


@contextmanager
def scenario(scratch):
    hmc.install_env()
    os.environ.update(HMTRIP_DB=str(scratch / "trip.sqlite"), HMTRIP_STORAGE=str(scratch / "files"),
                      HMTRIP_SECRET="fixture-only", HMTRIP_LLM="", HMTRIP_TILES="0", HMTRIP_WEATHER="0",
                      HMTRIP_DEALS="0", HMTRIP_INSECURE_COOKIE="1")
    from app import db, records, settings_store

    settings_store.use({})
    from app import web
    with TestClient(web.app, base_url="http://readme.test", cookies={"hm_access": hmc.token()}) as client:
        created = client.post("/trips/new", data={"name": TITLE}, headers={"Origin": str(client.base_url).rstrip("/")},
                              follow_redirects=False)
        assert created.is_redirect
        with db.connect(str(scratch / "trip.sqlite")) as conn:
            trip = conn.execute("SELECT id FROM trips WHERE name=?", (TITLE,)).fetchone()["id"]
            records.create(conn, trip, "transport", {
                "mode": "train", "number": "C7", "provider": "Silver Dune Rail",
                "from_name": "Alder Junction", "to_name": "Kite Bay",
                "from_lat": 49.20, "from_lng": -5.02, "to_lat": 49.32, "to_lng": -5.38,
                "start_local": "2027-05-14T09:10:00", "end_local": "2027-05-14T10:35:00",
            })
            records.create(conn, trip, "lodging", {
                "place_name": "Kite Bay Inn", "lat": 49.321, "lng": -5.382, "start_local": "2027-05-14T11:00:00",
                "end_local": "2027-05-16T10:00:00",
            })
            records.create(conn, trip, "activity", {
                "place_name": "Walk to Lantern Point", "lat": 49.38, "lng": -5.41, "start_local": "2027-05-15T10:00:00",
                "end_local": "2027-05-15T12:15:00",
            })
            records.create(conn, trip, "transport", {
                "mode": "train", "number": "C8", "provider": "Silver Dune Rail",
                "from_name": "Kite Bay", "to_name": "Alder Junction",
                "from_lat": 49.32, "from_lng": -5.38, "to_lat": 49.20, "to_lng": -5.02,
                "start_local": "2027-05-16T10:30:00", "end_local": "2027-05-16T11:55:00",
            })

        def check(page):
            heading = page.locator("#context").filter(has_text=TITLE)
            heading.wait_for(state="visible")
            assert heading.evaluate("(line) => line.scrollWidth <= line.clientWidth")
            page.get_by_text("Alder Junction → Kite Bay", exact=True).first.wait_for(state="visible")
            page.get_by_text("Kite Bay Inn", exact=True).first.wait_for(state="visible")
            page.get_by_text("Walk to Lantern Point", exact=True).first.wait_for(state="visible")
            page.get_by_text("Alder Junction → Kite Bay", exact=True).first.click()
            page.get_by_text("Silver Dune Rail C7", exact=True).wait_for(state="visible")
            page.get_by_text("Alder Junction → Kite Bay", exact=True).first.click()

        yield client, f"/?trip={trip}", (1060, 560), check
