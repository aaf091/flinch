from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from server.app import create_app
from server.config import Settings


@pytest.fixture
def cfg(tmp_path) -> Settings:
    return Settings(db_path=tmp_path / "flinch.db", model_path=tmp_path / "model.joblib",
                    ip_salt="test-salt", rate_per_min=1000, background_scorer=False)


@pytest.fixture
def app(cfg):
    return create_app(cfg)


@pytest.fixture
def client(app) -> TestClient:
    return TestClient(app)


@pytest.fixture
def accounts(app) -> dict:
    """Two customers and our lab account, each with pk/sk keys and one allowed origin; plus an admin key."""
    from tests.helpers import ORIGINS
    store = app.state.store
    out = {}
    for cid in ("acme", "beta", "flinch-lab"):
        pk, sk = store.create_customer(cid, cid.title(), [ORIGINS[cid]], lab=cid == "flinch-lab")
        out[cid] = {"pk": pk, "sk": sk, "origin": ORIGINS[cid]}
    out["admin"] = store.create_key("test-admin")
    return out
