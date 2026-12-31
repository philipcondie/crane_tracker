import uuid
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import get_settings
from app.core.exceptions import PhotoStorageError, PhotoUploadRaceError
from app.main import app
from app.models.base import (
    CranePhoto,
    CranePhotoStatus,
    CraneStatus,
    JobOperation,
    JobStatus,
    OutboxJob,
)
from tests.utils.constants import SF_TEST_LAT, SF_TEST_LNG, TEST_IP_ADDR
from tests.utils.cranes import create_test_cranes
from tests.utils.images import TEST_GIF_BYTES, TEST_JPEG_BYTES

settings = get_settings()


def test_create_crane_route(client):
    response = client.post(
        "/cranes",
        json={
            "lat": SF_TEST_LAT,
            "lng": SF_TEST_LNG,
            "projectName": "test_project",
        },
    )

    assert response.status_code == 201

    data = response.json()

    assert data["id"] is not None
    assert data["lat"] == SF_TEST_LAT
    assert data["lng"] == SF_TEST_LNG
    assert data["projectName"] == "test_project"
    assert data["status"] == "active"
    assert data["city"] == "San Francisco"
    assert data["neighborhood"] == "Mission Bay"


def test_create_crane_route_returns_status_409(client):
    response = client.post(
        "/cranes",
        json={
            "lat": SF_TEST_LAT,
            "lng": SF_TEST_LNG,
            "projectName": "test_project",
        },
    )

    assert response.status_code == 201

    response = client.post(
        "/cranes",
        json={
            "lat": SF_TEST_LAT,
            "lng": SF_TEST_LNG,
            "projectName": "test_project",
        },
    )

    assert response.status_code == 409


def test_create_crane_route_returns_status_201_with_duplicate_override(client):
    response = client.post(
        "/cranes",
        json={
            "lat": SF_TEST_LAT,
            "lng": SF_TEST_LNG,
            "projectName": "test_project",
        },
    )

    assert response.status_code == 201

    response = client.post(
        "/cranes",
        json={
            "lat": SF_TEST_LAT,
            "lng": SF_TEST_LNG,
            "projectName": "test_project",
            "overrideDuplicateWarning": True,
        },
    )

    assert response.status_code == 201


@pytest.mark.parametrize("project_name", ["a" * 256, "a\x00b"])
def test_create_crane_route_rejects_invalid_project_name(client, project_name):
    response = client.post(
        "/cranes",
        json={"lat": SF_TEST_LAT, "lng": SF_TEST_LNG, "projectName": project_name},
    )

    assert response.status_code == 422


def test_get_crane_route(client):
    response = client.post(
        "/cranes",
        json={
            "lat": SF_TEST_LAT,
            "lng": SF_TEST_LNG,
            "projectName": "test_project",
        },
    )

    crane_id = response.json()["id"]

    get_response = client.get(f"/cranes/{crane_id}")

    assert get_response.status_code == 200
    data = get_response.json()
    assert data["id"] == crane_id
    assert data["city"] == "San Francisco"
    assert data["neighborhood"] == "Mission Bay"
    assert data["photos"] == 0
    assert data["photoItems"] == []


def test_get_cranes_route_filters_by_bounds(client):
    client.post(
        "/cranes",
        json={
            "lat": 5,
            "lng": 5,
            "projectName": "inside",
        },
    )

    client.post(
        "/cranes",
        json={
            "lat": 50,
            "lng": 50,
            "projectName": "inside",
        },
    )

    response = client.get("/cranes?north=10&south=0&east=10&west=0")

    assert response.status_code == 200

    data = response.json()
    cranes = data["cranes"]
    assert len(cranes) == 1
    assert cranes[0]["projectName"] == "inside"
    assert data["truncated"] is False


def test_get_crane_route_returns_404_for_missing_crane(client):
    response = client.get("/cranes/019f6854-fcc3-7831-b1ee-d642e12732cc")

    assert response.status_code == 404


def test_get_cranes_route_rejects_out_of_range_query_params(client):
    response = client.get("/cranes?north=91&south=0&east=10&west=0")

    assert response.status_code == 422


def test_get_cranes_route_rejects_reversed_bounds(client):
    response = client.get("/cranes?north=0&south=10&east=10&west=0")

    assert response.status_code == 422


def feed_json_ids(cranes):
    return [crane["id"] for crane in cranes]


def newest_first_ids(cranes) -> list:
    return [str(crane.id) for crane in reversed(cranes)]


def test_get_crane_feed_route(client, session):
    cranes = create_test_cranes(session, 5)

    response = client.get("/cranes/feed")

    assert response.status_code == 200
    data = response.json()
    assert feed_json_ids(data["cranes"]) == newest_first_ids(cranes)
    assert data["nextCursor"] is None


def test_get_crane_feed_route_limit(client, session):
    limit = 3
    cranes = create_test_cranes(session, limit + 1)

    response = client.get("/cranes/feed", params={"limit": limit})

    assert response.status_code == 200
    data = response.json()
    assert feed_json_ids(data["cranes"]) == newest_first_ids(cranes)[:limit]
    assert data["nextCursor"] == data["cranes"][-1]["id"]


def test_get_crane_feed_route_cursor(client, session):
    cranes = create_test_cranes(session, 5)

    response = client.get("/cranes/feed", params={"cursor": str(cranes[3].id)})

    assert response.status_code == 200
    data = response.json()
    assert feed_json_ids(data["cranes"]) == newest_first_ids(cranes[:3])


def test_get_crane_feed_route_status(client, session):
    cranes = create_test_cranes(session, 5)

    for crane in (cranes[1], cranes[3]):
        crane.status = CraneStatus.GONE
    session.flush()

    response_active = client.get("/cranes/feed", params={"status": "active"})

    assert response_active.status_code == 200
    data_active = response_active.json()
    assert feed_json_ids(data_active["cranes"]) == newest_first_ids(cranes[::2])

    response_gone = client.get("/cranes/feed", params={"status": "gone"})

    assert response_gone.status_code == 200
    data_gone = response_gone.json()
    assert feed_json_ids(data_gone["cranes"]) == newest_first_ids(cranes[1::2])


@pytest.mark.parametrize(
    ("param", "value"),
    [
        ("limit", 0),
        ("limit", 101),
        ("status", "bad-status"),
        ("cursor", "bad-cursor"),
    ],
)
def test_get_crane_feed_route_rejects_invalid_params(client, param, value):
    response = client.get("/cranes/feed", params={param: value})

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["query", param]


def test_report_crane_as_gone_route_returns_409_for_duplicate(client):
    response = client.post(
        "/cranes",
        json={
            "lat": SF_TEST_LAT,
            "lng": SF_TEST_LNG,
            "projectName": "test_project",
        },
    )

    crane_id = response.json()["id"]

    report_response = client.post(
        f"/cranes/{crane_id}/report", headers={"X-Forwarded-For": TEST_IP_ADDR}
    )
    report_response = client.post(
        f"/cranes/{crane_id}/report", headers={"X-Forwarded-For": TEST_IP_ADDR}
    )

    assert report_response.status_code == 409


def test_report_crane_as_gone_route_returns_404_for_missing_crane(client):
    response = client.post(
        "/cranes/019f6854-fcc3-7831-b1ee-d642e12732cc/report",
        headers={"X-Forwarded-For": TEST_IP_ADDR},
    )

    assert response.status_code == 404


def test_report_crane_as_gone_succeeds(client):
    response = client.post(
        "/cranes",
        json={
            "lat": SF_TEST_LAT,
            "lng": SF_TEST_LNG,
            "projectName": "test_project",
        },
    )

    crane_id = response.json()["id"]

    ip_addresses = [
        "127.0.0.1",
        "192.168.1.10",
        "203.0.113.42",
        "2001:db8::1",
    ]

    for ip_address in ip_addresses:
        with TestClient(app, client=(ip_address, 12345)) as report_client:
            report_response = report_client.post(f"/cranes/{crane_id}/report")
            assert report_response.status_code == 200

    crane_response = client.get(f"/cranes/{crane_id}")
    data = crane_response.json()
    assert data["status"] == "gone"


def test_upload_crane_photo_route(client, session, monkeypatch):
    crane_response = client.post(
        "/cranes",
        json={"lat": SF_TEST_LAT, "lng": SF_TEST_LNG},
    )
    crane_id = crane_response.json()["id"]

    def fake_upload(file, *, object_key, content_type):
        assert session.in_transaction() is False
        with Image.open(BytesIO(file.read())) as uploaded:
            assert uploaded.format == (
                "WEBP" if object_key.endswith("_thumb.webp") else "JPEG"
            )
            assert len(uploaded.getexif()) == 0
        assert object_key.startswith(f"cranes/{crane_id}/photos/")
        assert content_type == (
            "image/webp" if object_key.endswith("_thumb.webp") else "image/jpeg"
        )

    monkeypatch.setattr("app.services.storage.upload_photo", fake_upload)

    response = client.post(
        f"/cranes/{crane_id}/photos",
        files={"photo": ("site.jpg", TEST_JPEG_BYTES, "image/jpeg")},
    )

    assert response.status_code == 201
    data = response.json()
    assert data["craneId"] == crane_id
    assert data["url"].startswith("https://photos.example/")
    assert data["thumbnailUrl"] == data["url"].removesuffix(".jpg") + "_thumb.webp"
    assert data["originalFilename"] == "site.jpg"
    assert data["contentType"] == "image/jpeg"
    assert data["addedAt"] is not None

    detail_response = client.get(f"/cranes/{crane_id}")
    detail = detail_response.json()
    assert detail["photos"] == 1
    assert detail["photoItems"] == [data]
    assert "imgs" not in detail

    list_response = client.get("/cranes?north=38&south=37&east=-122&west=-123")
    listed_crane = list_response.json()["cranes"][0]
    assert listed_crane["id"] == crane_id
    assert listed_crane["photos"] == 1

    # Existing records have no thumbnail until backfilled.
    session.scalar(select(CranePhoto)).thumbnail_storage_key = None
    session.commit()
    legacy = client.get(f"/cranes/{crane_id}").json()["photoItems"][0]
    assert legacy["thumbnailUrl"] is None
    assert legacy["url"] == data["url"]


def test_upload_crane_photo_route_rejects_fourth_photo(client, monkeypatch):
    crane_response = client.post(
        "/cranes",
        json={"lat": SF_TEST_LAT, "lng": SF_TEST_LNG},
    )
    crane_id = crane_response.json()["id"]
    upload_count = 0

    def fake_upload(file, *, object_key, content_type):
        nonlocal upload_count
        upload_count += 1

    monkeypatch.setattr("app.services.storage.upload_photo", fake_upload)

    for photo_number in range(3):
        response = client.post(
            f"/cranes/{crane_id}/photos",
            files={
                "photo": (
                    f"site-{photo_number}.jpg",
                    TEST_JPEG_BYTES,
                    "image/jpeg",
                )
            },
        )
        assert response.status_code == 201

    response = client.post(
        f"/cranes/{crane_id}/photos",
        files={"photo": ("site-4.jpg", TEST_JPEG_BYTES, "image/jpeg")},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "A crane can have at most 3 photos"
    assert upload_count == 6


def test_upload_crane_photo_route_returns_404_for_missing_crane(client):
    response = client.post(
        "/cranes/019f6854-fcc3-7831-b1ee-d642e12732cc/photos",
        files={"photo": ("site.jpg", TEST_JPEG_BYTES, "image/jpeg")},
    )

    assert response.status_code == 404


def test_upload_crane_photo_route_rate_limit_is_shared_across_cranes(
    client, monkeypatch
):
    monkeypatch.setattr(settings, "photo_upload_rate_limit", "2/hour")

    def upload_to_missing_crane():
        # requests for missing cranes still count, and each one is a different URL
        return client.post(
            f"/cranes/{uuid.uuid4()}/photos",
            files={"photo": ("site.jpg", TEST_JPEG_BYTES, "image/jpeg")},
        )

    for _ in range(2):
        assert upload_to_missing_crane().status_code == 404
    assert upload_to_missing_crane().status_code == 429


def test_upload_crane_photo_route_rejects_non_image(client, monkeypatch):
    crane_response = client.post(
        "/cranes",
        json={"lat": SF_TEST_LAT, "lng": SF_TEST_LNG},
    )
    crane_id = crane_response.json()["id"]

    response = client.post(
        f"/cranes/{crane_id}/photos",
        files={"photo": ("site.txt", b"not a photo", "text/plain")},
    )

    assert response.status_code == 415


def test_upload_crane_photo_route_rejects_gif(client):
    crane_response = client.post(
        "/cranes",
        json={"lat": SF_TEST_LAT, "lng": SF_TEST_LNG},
    )
    crane_id = crane_response.json()["id"]

    response = client.post(
        f"/cranes/{crane_id}/photos",
        files={"photo": ("site.gif", TEST_GIF_BYTES, "image/gif")},
    )

    assert response.status_code == 415
    assert response.json()["detail"] == "Unsupported photo content type: image/gif"


def test_upload_crane_photo_route_rejects_invalid_image_contents(client):
    crane_response = client.post(
        "/cranes",
        json={"lat": SF_TEST_LAT, "lng": SF_TEST_LNG},
    )
    crane_id = crane_response.json()["id"]

    response = client.post(
        f"/cranes/{crane_id}/photos",
        files={"photo": ("site.jpg", b"not really a JPEG", "image/jpeg")},
    )

    assert response.status_code == 422
    assert response.json()["detail"] == "File is not a valid image"


def test_upload_crane_photo_route_returns_503_when_storage_is_unavailable(
    client, monkeypatch
):
    crane_response = client.post(
        "/cranes",
        json={"lat": SF_TEST_LAT, "lng": SF_TEST_LNG},
    )
    crane_id = crane_response.json()["id"]

    def unavailable_storage(file, *, object_key, content_type):
        raise PhotoStorageError("Photo storage is not configured")

    monkeypatch.setattr("app.services.storage.upload_photo", unavailable_storage)

    response = client.post(
        f"/cranes/{crane_id}/photos",
        files={"photo": ("site.jpg", TEST_JPEG_BYTES, "image/jpeg")},
    )

    assert response.status_code == 503
    assert response.json()["detail"] == "Photo storage is not configured"


@pytest.mark.parametrize("failed_upload", [1, 2])
def test_upload_crane_photo_route_cleans_up_when_r2_fails(
    client, session, monkeypatch, failed_upload
):
    keys = []
    crane_response = client.post(
        "/cranes",
        json={"lat": SF_TEST_LAT, "lng": SF_TEST_LNG},
    )
    crane_id = crane_response.json()["id"]
    events = []

    def unavailable_storage(file, *, object_key, content_type):
        keys.append(object_key)
        if len(keys) < failed_upload:
            return
        raise PhotoStorageError("Photo storage is not configured")

    monkeypatch.setattr("app.services.storage.upload_photo", unavailable_storage)

    original_rollback = session.rollback

    def track_rollback():
        events.append("rollback")
        return original_rollback()

    monkeypatch.setattr(session, "rollback", track_rollback)

    response = client.post(
        f"/cranes/{crane_id}/photos",
        files={"photo": ("site.jpg", TEST_JPEG_BYTES, "image/jpeg")},
    )

    assert response.status_code == 503
    assert response.json()["detail"] == "Photo storage is not configured"
    job = session.scalar(select(OutboxJob))
    assert job.storage_key == keys[0]
    assert job.thumbnail_storage_key == keys[0].removesuffix(".jpg") + "_thumb.webp"
    assert len(keys) == failed_upload
    assert events == [
        "rollback",
    ]
    assert session.scalar(select(CranePhoto)).status == CranePhotoStatus.PENDING_DELETE
    assert session.scalar(select(OutboxJob)).operation == JobOperation.DELETE
    assert session.scalar(select(OutboxJob)).status == JobStatus.PENDING


def test_upload_crane_photo_route_cleans_up_r2_when_commit_fails(
    client, session, monkeypatch
):
    crane_response = client.post(
        "/cranes",
        json={"lat": SF_TEST_LAT, "lng": SF_TEST_LNG},
    )
    crane_id = crane_response.json()["id"]
    events = []
    monkeypatch.setattr(
        "app.services.storage.upload_photo",
        lambda file, *, object_key, content_type: (
            f"https://photos.example/{object_key}"
        ),
    )

    original_rollback = session.rollback

    def track_rollback():
        events.append("rollback")
        return original_rollback()

    monkeypatch.setattr(session, "rollback", track_rollback)

    original_commit = session.commit
    commit_count = 0

    def fail_final_commit():
        nonlocal commit_count
        commit_count += 1
        if commit_count == 2:
            raise SQLAlchemyError("commit failed")
        return original_commit()

    with monkeypatch.context() as commit_patch:
        commit_patch.setattr(session, "commit", fail_final_commit)
        response = client.post(
            f"/cranes/{crane_id}/photos",
            files={"photo": ("site.jpg", TEST_JPEG_BYTES, "image/jpeg")},
        )

    assert response.status_code == 500
    assert response.json()["detail"] == "Photo could not be saved"
    assert events == [
        "rollback",
    ]
    assert session.scalar(select(CranePhoto)).status == CranePhotoStatus.PENDING_DELETE
    assert session.scalar(select(OutboxJob)).operation == JobOperation.DELETE
    assert session.scalar(select(OutboxJob)).status == JobStatus.PENDING


def test_upload_crane_photo_route_cleans_up_r2_on_race(client, session, monkeypatch):
    crane_response = client.post(
        "/cranes",
        json={"lat": SF_TEST_LAT, "lng": SF_TEST_LNG},
    )
    crane_id = crane_response.json()["id"]
    events = []

    monkeypatch.setattr(
        "app.services.storage.upload_photo",
        lambda file, *, object_key, content_type: (
            f"https://photos.example/{object_key}"
        ),
    )

    def fail_finalize(session, *, photo_id):
        raise PhotoUploadRaceError()

    monkeypatch.setattr("app.services.photo.finalize_crane_photo", fail_finalize)

    original_rollback = session.rollback

    def track_rollback():
        events.append("rollback")
        return original_rollback()

    monkeypatch.setattr(session, "rollback", track_rollback)

    response = client.post(
        f"/cranes/{crane_id}/photos",
        files={"photo": ("site.jpg", TEST_JPEG_BYTES, "image/jpeg")},
    )

    assert response.status_code == 503
    assert response.json()["detail"] == "Race error during photo upload. Try again."
    assert events == ["rollback"]
    assert session.scalar(select(CranePhoto)).status == CranePhotoStatus.PENDING_DELETE
    assert session.scalar(select(OutboxJob)).operation == JobOperation.DELETE
    assert session.scalar(select(OutboxJob)).status == JobStatus.PENDING


# TODO: Re-enable these tests with admin authentication coverage when the delete
# route is restored.
# def test_delete_crane_photo_route(client, monkeypatch):
#     crane_response = client.post(
#         "/cranes",
#         json={"lat": SF_TEST_LAT, "lng": SF_TEST_LNG},
#     )
#     crane_id = crane_response.json()["id"]
#     deleted_keys = []
#     monkeypatch.setattr(
#         "app.services.storage.upload_photo",
#         lambda file, *, object_key, content_type: (
#             f"https://photos.example/{object_key}"
#         ),
#     )
#     monkeypatch.setattr(
#         "app.services.storage.delete_photo",
#         lambda *, object_key: deleted_keys.append(object_key),
#     )
#     upload_response = client.post(
#         f"/cranes/{crane_id}/photos",
#         files={"photo": ("site.jpg", TEST_JPEG_BYTES, "image/jpeg")},
#     )
#     photo_id = upload_response.json()["id"]
#
#     response = client.delete(f"/cranes/{crane_id}/photos/{photo_id}")
#
#     assert response.status_code == 204
#     assert len(deleted_keys) == 1
#     detail = client.get(f"/cranes/{crane_id}").json()
#     assert detail["photos"] == 0
#     assert detail["photoItems"] == []
#
#
# def test_delete_crane_photo_route_keeps_record_when_r2_delete_fails(
#     client, monkeypatch
# ):
#     crane_response = client.post(
#         "/cranes",
#         json={"lat": SF_TEST_LAT, "lng": SF_TEST_LNG},
#     )
#     crane_id = crane_response.json()["id"]
#     monkeypatch.setattr(
#         "app.services.storage.upload_photo",
#         lambda file, *, object_key, content_type: (
#             f"https://photos.example/{object_key}"
#         ),
#     )
#     upload_response = client.post(
#         f"/cranes/{crane_id}/photos",
#         files={"photo": ("site.jpg", TEST_JPEG_BYTES, "image/jpeg")},
#     )
#     photo_id = upload_response.json()["id"]
#
#     def fail_delete(*, object_key):
#         raise PhotoStorageError("Photo could not be deleted")
#
#     monkeypatch.setattr("app.services.storage.delete_photo", fail_delete)
#
#     response = client.delete(f"/cranes/{crane_id}/photos/{photo_id}")
#
#     assert response.status_code == 503
#     detail = client.get(f"/cranes/{crane_id}").json()
#     assert detail["photos"] == 1
#     assert detail["photoItems"][0]["id"] == photo_id
#
#
# def test_delete_crane_photo_route_returns_404_for_missing_photo(client):
#     response = client.delete(
#         "/cranes/019f6854-fcc3-7831-b1ee-d642e12732cc/"
#         "photos/019f6854-fcc3-7831-b1ee-d642e12732cd"
#     )
#
#     assert response.status_code == 404
