import os
import sys
import tempfile

os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "test.db")
os.environ["ROUTEWISE_MOCK"] = "1"
os.environ.pop("REDIS_URL", None)
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
from fastapi.testclient import TestClient

from app.cache import cache
from app.circuit import breaker
from app.db import Base, SessionLocal, engine
from app.catalog import seed_catalog
from app.main import app
from app.ratelimit import limiter
from app.routing import clear_routing_cache
from app.similarity import similarity_cache


@pytest.fixture()
def client():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    seed_catalog(db)
    db.close()
    cache.clear()
    limiter.clear()
    breaker.clear()
    similarity_cache.clear()
    clear_routing_cache()
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def project(client):
    response = client.post("/projects", json={"name": "demo", "budget_usd": 1.0})
    assert response.status_code == 201
    return response.json()


def auth(project):
    return {"Authorization": f"Bearer {project['api_key']}"}
