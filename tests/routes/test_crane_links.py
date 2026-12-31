import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.core.config import get_settings
from app.main import app
from app.models.base import AdminUser, Crane, CraneLink, LinkReport
from app.services.auth import hash_password
from app.services.crane import hash_ip

settings = get_settings()

ARTICLE = "https://news.example/article"


@pytest.fixture
def crane(client):
    return client.post("/cranes", json={"lat": 37.77, "lng": -122.42}).json()


@pytest.fixture
def links(client, crane):
    return [add_link(client, crane, f"{ARTICLE}/{n}").json() for n in range(3)]


@pytest.fixture
def auth(client, session):
    password = "long admin link testing password"
    session.add(AdminUser(username="reviewer", password_hash=hash_password(password)))
    session.commit()
    token = client.post(
        "/admin/login", json={"username": "reviewer", "password": password}
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def add_link(client, crane, url, **extra):
    return client.post(f"/cranes/{crane['id']}/links", json={"url": url, **extra})


def link_path(link):
    return f"/cranes/{link['craneId']}/links/{link['id']}"


def test_added_links_appear_in_crane_detail(client, crane):
    first = add_link(client, crane, ARTICLE, title="  Tower approved ")
    second = add_link(client, crane, "http://project.example", title="  ")

    assert first.status_code == second.status_code == 201
    assert first.json()["title"] == "Tower approved"
    assert second.json()["title"] is None
    detail = client.get(f"/cranes/{crane['id']}").json()
    assert detail["links"] == [first.json(), second.json()]
    assert "reportCount" not in detail["links"][0]


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "data:text/html,hi",
        "ftp://news.example/file",
        "not a url",
        "https://good.example@evil.example/",
        "https://user:password@news.example/",
        "https://:password@news.example/",
        "https://news.example/" + "a" * 2048,
        # short enough as sent, but too long once percent-encoded
        "https://news.example/" + "é" * 500,
    ],
)
def test_invalid_urls_are_rejected(client, session, crane, url):
    assert add_link(client, crane, url).status_code == 422
    assert session.scalar(select(CraneLink)) is None


def test_at_sign_in_url_path_is_allowed(client, crane):
    assert add_link(client, crane, "https://blog.example/@author").status_code == 201


@pytest.mark.parametrize("title", ["a" * 256, "a\x00b"])
def test_invalid_titles_are_rejected(client, crane, title):
    assert add_link(client, crane, ARTICLE, title=title).status_code == 422


def test_duplicate_url_is_rejected_per_crane(client, crane):
    assert add_link(client, crane, "https://news.example").status_code == 201
    # HttpUrl normalizes host case and the empty path
    assert add_link(client, crane, "https://NEWS.example/").status_code == 409
    other = client.post("/cranes", json={"lat": 40.7, "lng": -74.0}).json()
    assert add_link(client, other, "https://news.example").status_code == 201


def test_link_limit(client, session, crane, links):
    response = add_link(client, crane, ARTICLE)
    assert response.status_code == 409
    assert response.json()["detail"] == "A crane can have at most 3 links"
    assert session.scalar(select(func.count(CraneLink.id))) == 3


def test_add_link_to_missing_crane(client):
    assert add_link(client, {"id": uuid.uuid4()}, ARTICLE).status_code == 404


def test_add_link_rate_limit_is_shared_across_cranes(client, monkeypatch):
    monkeypatch.setattr(settings, "link_create_rate_limit", "2/hour")
    # requests for missing cranes still count, and each one is a different URL
    for _ in range(2):
        assert add_link(client, {"id": uuid.uuid4()}, ARTICLE).status_code == 404
    assert add_link(client, {"id": uuid.uuid4()}, ARTICLE).status_code == 429


def test_reports_deduplicate_by_ip_and_do_not_hide_link(client, session, crane, links):
    path = f"{link_path(links[0])}/report"
    with TestClient(app, client=("192.0.2.1", 1234)) as reporter:
        assert reporter.post(path).status_code == 201
        assert (
            reporter.post(path, headers={"X-Forwarded-For": "192.0.2.2"}).status_code
            == 409
        )
    with TestClient(app, client=("192.0.2.2", 1234)) as reporter:
        assert reporter.post(path).status_code == 201

    hashes = set(session.scalars(select(LinkReport.reporter_ip_hash)))
    assert hashes == {hash_ip("192.0.2.1"), hash_ip("192.0.2.2")}
    assert client.get(f"/cranes/{crane['id']}").json()["links"] == links


def test_report_missing_or_mismatched_link(client, session, links):
    mismatched = {**links[0], "craneId": uuid.uuid4()}
    missing = {**links[0], "id": uuid.uuid4()}
    assert client.post(f"{link_path(mismatched)}/report").status_code == 404
    assert client.post(f"{link_path(missing)}/report").status_code == 404
    assert session.scalar(select(LinkReport)) is None


def test_report_without_client_address(client, links):
    with TestClient(app, client=None) as reporter:
        assert reporter.post(f"{link_path(links[0])}/report").status_code == 400


def test_report_rate_limit_is_shared_across_links(client, links):
    for _ in range(10):
        missing = {**links[0], "id": uuid.uuid4()}
        assert client.post(f"{link_path(missing)}/report").status_code == 404
    assert client.post(f"{link_path(links[0])}/report").status_code == 429


def test_admin_review_filter_and_cursor(client, links, auth):
    for link in links[:2]:
        assert client.post(f"{link_path(link)}/report").status_code == 201

    all_links = client.get("/cranes/links", headers=auth).json()
    assert [link["reportCount"] for link in all_links["links"]] == [0, 1, 1]
    assert all_links["end"] is True

    url = "/cranes/links?reported_only=true&limit=1"
    page = client.get(url, headers=auth).json()
    assert [link["id"] for link in page["links"]] == [links[1]["id"]]
    assert page["end"] is False
    page = client.get(f"{url}&cursor={links[1]['id']}", headers=auth).json()
    assert [link["id"] for link in page["links"]] == [links[0]["id"]]
    assert page["end"] is True


def test_admin_delete_removes_reports_and_frees_slot(
    client, session, crane, links, auth
):
    client.post(f"{link_path(links[0])}/report")

    assert client.delete(link_path(links[0]), headers=auth).status_code == 204
    assert client.delete(link_path(links[0]), headers=auth).status_code == 404
    assert session.scalar(select(LinkReport)) is None
    assert add_link(client, crane, ARTICLE).status_code == 201


def test_admin_endpoints_require_sign_in(client, session, links):
    assert client.get("/cranes/links").status_code == 401
    assert client.delete(link_path(links[0])).status_code == 401
    assert session.scalar(select(func.count(CraneLink.id))) == 3


def test_deleting_crane_removes_links(client, session, crane, links):
    client.post(f"{link_path(links[0])}/report")
    session.expire_all()
    session.delete(session.get(Crane, uuid.UUID(crane["id"])))
    session.commit()
    assert session.scalar(select(CraneLink)) is None
    assert session.scalar(select(LinkReport)) is None
