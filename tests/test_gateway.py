"""The model calls go to HMC's gateway (contract 2.19, 2.20), through the vendored app/hmai.py.

The gateway is a stand-in here, as in hmkit tests/test_hmai.py: what a call sent, and what HMC
answers. Nothing in the app speaks to a provider, so there is no provider to stub.
"""
from __future__ import annotations

import json

import pytest

from app import ask, db, hmai, ingest
from app.extract import llm

ONE = {"items": [{"kind": "lodging", "place_name": "Hotel Lumen"}]}


class Gate:
    def __init__(self, *outputs, error=None):
        self.outputs, self.error, self.calls = list(outputs), error, []

    def run(self, purpose, input, job, rung="basic"):
        self.calls.append({"purpose": purpose, "job": job, "rung": rung, "input": input})
        if self.error:
            raise self.error
        more = len(self.outputs) > 1
        out = self.outputs.pop(0) if more else self.outputs[0]
        return {"output": out if isinstance(out, str) else json.dumps(out), "model": "test/model",
                "rung": rung, "usage": {"in": 1, "out": 1},
                "next": "advanced" if more else None}

    climb = hmai.Gateway.climb


@pytest.fixture
def gate(monkeypatch):
    def use(*outputs, error=None):
        g = Gate(*outputs, error=error)
        monkeypatch.setattr(llm, "gateway", lambda: g)
        return g
    return use


def test_a_reading_sends_purpose_job_and_input_to_the_gateway(gate):
    g = gate(ONE)
    res = llm.extract("Hotel Lumen, check-in 21 Aug", hint="b0.pdf", job="doc:abc", two_pass=False)
    assert res.error is None and res.engine == "test/model"
    assert [i.kind for i in res.items] == ["lodging"]
    (call,) = g.calls
    assert call["purpose"] == "text.extract" and call["job"] == "doc:abc" and call["rung"] == "basic"
    inp = call["input"]
    assert inp["format"] == "json" and inp["system"] == llm.SYSTEM
    assert "Hotel Lumen, check-in 21 Aug" in inp["prompt"] and "b0.pdf" in inp["prompt"]
    assert '"items"' in inp["prompt"], "the schema goes in the prompt: the gateway carries no schema option"


def test_the_two_passes_share_one_job(gate):
    g = gate({"kinds": ["lodging"]}, ONE)
    res = llm.extract("Hotel Lumen", job="doc:abc")
    assert [c["job"] for c in g.calls] == ["doc:abc", "doc:abc"] and len(res.items) == 1


def test_an_answer_that_fails_the_apps_check_climbs_the_ladder(gate):
    g = gate({"items": [{"kind": "spaceship"}]}, ONE)
    res = llm.extract("Hotel Lumen", job="doc:abc", two_pass=False)
    assert [(c["rung"], c["job"]) for c in g.calls] == [("basic", "doc:abc"), ("next", "doc:abc")]
    assert res.error is None and [i.kind for i in res.items] == ["lodging"]


def test_a_ladder_with_nothing_usable_is_an_error(gate):
    gate({"items": [{"kind": "spaceship"}]})
    res = llm.extract("Hotel Lumen", job="doc:abc", two_pass=False)
    assert res.error and "no item has a known kind" in res.error and not res.items


@pytest.mark.parametrize("error,off", [
    (hmai.NoModel("no_model"), True),
    (hmai.Unavailable("HMC unreachable"), False),
    (hmai.Refused("forbidden"), False),
    (hmai.LadderEnd("no rung left"), False),
])
def test_a_failure_is_the_apps_existing_failure_path(gate, error, off):
    gate(ONE, error=error)
    res = llm.extract("Hotel Lumen", job="doc:abc", two_pass=False)
    assert res.off is off and not res.items
    assert bool(res.error) is (not off)


def test_a_purpose_that_is_off_records_nothing(gate, tmp_path):
    gate(ONE, error=hmai.NoModel("no_model"))
    con = db.connect(str(tmp_path / "g.sqlite"))
    try:
        con.execute("INSERT INTO trips(name) VALUES('t')")
        rep = ingest.ingest_note(con, 1, "Hotel Lumen", llm_provider="openai")
        assert rep.errors == [] and rep.llm_items == 0
        assert con.execute("SELECT count(*) FROM extractions").fetchone()[0] == 0
    finally:
        con.close()


def test_a_note_reading_names_the_note_as_its_job(gate, tmp_path):
    g = gate(ONE)
    con = db.connect(str(tmp_path / "g.sqlite"))
    try:
        con.execute("INSERT INTO trips(name) VALUES('t')")
        rep = ingest.ingest_note(con, 1, "Hotel Lumen, 21 Aug", llm_provider="openai", note_id=None)
        assert rep.llm_items == 1
        assert {c["job"] for c in g.calls} == {"note:1"}
    finally:
        con.close()


def test_a_question_goes_to_text_ask_and_a_failure_still_answers(gate, tmp_path):
    g = gate("The second apartment has one.")
    con = db.connect(str(tmp_path / "g.sqlite"))
    try:
        con.execute("INSERT INTO trips(name) VALUES('t')")
        got = ask.answer(con, 1, "is there a barbecue?", provider="openai")
        assert (got.source, got.text) == ("model", "The second apartment has one.")
        (call,) = g.calls
        assert call["purpose"] == "text.ask" and call["input"]["format"] == "text"
        assert call["job"].startswith("ask:1:")
        gate(error=hmai.Unavailable("HMC unreachable"))
        down = ask.answer(con, 1, "is there a barbecue?", provider="openai")
        assert down.source == "none" and "could not be reached" in down.text
        gate(error=hmai.NoModel("no_model"))
        assert ask.answer(con, 1, "is there a barbecue?", provider="openai").source == "none"
    finally:
        con.close()


def test_without_hmc_configured_the_call_is_unavailable_not_a_crash(monkeypatch):
    monkeypatch.delenv("HMTRIP_HMC_URL", raising=False)
    monkeypatch.delenv("HMTRIP_HMC_APP_KEY", raising=False)
    with pytest.raises(hmai.Unavailable):
        llm.gateway()
    res = llm.extract("Hotel Lumen", job="doc:abc", two_pass=False)
    assert res.error and "Unavailable" in res.error
