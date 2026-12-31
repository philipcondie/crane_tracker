import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete
from sqlalchemy.orm import sessionmaker

import app.services.storage as storage_service
from app.core.config import get_settings
from app.core.database import get_session
from app.core.limiter import limiter
from app.main import app
from app.models.base import (
    AdminToken,
    AdminUser,
    Crane,
    CranePhoto,
    GoneReport,
    OutboxJob,
)
from app.services.auth import hash_password
from app.services.geocode import GeocodeData

settings = get_settings()
engine = create_engine(settings.test_database_url)

TestingSessionLocal = sessionmaker(engine, expire_on_commit=False)


def pytest_addoption(parser):
    parser.addoption(
        "--integration",
        action="store_true",
        default=False,
        help="run tests against the real R2 dev bucket",
    )


@pytest.fixture(autouse=True)
def reset_rate_limiter():
    yield
    limiter.reset()


@pytest.fixture(autouse=True)
def stub_photo_storage(monkeypatch):
    """Keep tests off real R2, whatever the ambient .env happens to hold."""
    monkeypatch.setattr(
        settings,
        "r2_public_base_url",
        "https://photos.example",
    )
    for name in (
        "r2_endpoint_url",
        "r2_access_key_id",
        "r2_secret_access_key",
        "r2_bucket_name",
    ):
        monkeypatch.setattr(settings, name, None)
    storage_service._get_s3_client.cache_clear()
    yield
    storage_service._get_s3_client.cache_clear()


@pytest.fixture(autouse=True)
def stub_reverse_geocode(monkeypatch):
    monkeypatch.setattr(
        "app.services.crane.reverse_geocode",
        lambda lat, lng: GeocodeData(
            city="San Francisco",
            neighborhood="Mission Bay",
        ),
    )


@pytest.fixture
def session():
    with TestingSessionLocal() as session:
        yield session
        session.execute(delete(AdminToken))
        session.execute(delete(AdminUser))
        session.execute(delete(Crane))
        session.execute(delete(GoneReport))
        session.execute(delete(CranePhoto))
        session.execute(delete(OutboxJob))
        session.commit()


@pytest.fixture
def client(session):
    def override_get_session():
        yield session

    app.dependency_overrides[get_session] = override_get_session

    with TestClient(app) as client:
        yield client

    app.dependency_overrides.clear()


@pytest.fixture
def auth(client, session):
    """Headers for a signed-in admin."""
    password = "long admin testing password"
    session.add(AdminUser(username="reviewer", password_hash=hash_password(password)))
    session.commit()
    token = client.post(
        "/admin/login", json={"username": "reviewer", "password": password}
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}
