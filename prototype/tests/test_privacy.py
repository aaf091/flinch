"""Standing rules: salted IP hashes, automation flags only, key classes only."""
from __future__ import annotations

import json

from tests.helpers import bearer, ingest, new_sid

RAW_FP = {"webdriver": True, "ua": "Mozilla/5.0 HeadlessChrome", "tz": "America/New_York",
          "screen": [1512, 982], "plugins": 0, "outer": [0, 0]}


def test_ip_is_hashed_and_fingerprint_reduced(client, accounts, app):
    a, sid = accounts["acme"], new_sid()
    ingest(client, a["pk"], sid, [[1.0, "mm", 1, 1, 1]], a["origin"], fp=RAW_FP)
    sess = app.state.store.session("acme", sid)
    assert sess["ip_hash"] and sess["ip_hash"] != "testclient" and len(sess["ip_hash"]) == 16
    assert sess["fp"] == {"fp_webdriver": 1.0, "fp_no_plugins": 1.0, "fp_headless_ua": 1.0, "fp_outer_zero": 1.0}
    dump = json.dumps(app.state.store.q("SELECT * FROM sessions"))
    assert "America/New_York" not in dump and "Mozilla" not in dump and "testclient" not in dump


def test_key_values_are_never_accepted(client, accounts, app):
    a, sid = accounts["acme"], new_sid()
    events = [[1.0, "kd", "password123", 0, 1], [2.0, "kd", "L", 0, 1], [3.0, "ku", "q", 0, 1]]
    ingest(client, a["pk"], sid, events, a["origin"])
    assert client.get(f"/v0/sessions/{sid}", headers=bearer(a["sk"])).json()["n_events"] == 1
    assert "password123" not in json.dumps(app.state.store.q("SELECT events FROM batches"))
