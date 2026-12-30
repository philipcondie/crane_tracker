import pytest
from sqlalchemy import select

from app.core.exceptions import (
    DuplicateCraneError,
    DuplicateGoneReportError,
    InvalidCoordinateError,
    ResourceNotFoundError,
)
from app.models.base import (
    Crane,
    CranePhoto,
    CranePhotoStatus,
    GoneReport,
    generate_uuid7,
)
from app.schemas.base import CraneInput, CraneStatus
from app.services.crane import (
    create_crane,
    delete_crane,
    get_crane,
    get_crane_feed,
    get_cranes,
    report_crane_as_gone,
)
from tests.utils.constants import SF_TEST_LAT, SF_TEST_LNG, TEST_IP_ADDR
from tests.utils.images import TEST_JPEG_BYTES
from tests.utils.photos import create_test_crane_photo


def create_test_crane(session, offset=0) -> Crane:
    """Create a crane; offsets are whole degrees, so cranes are never duplicates."""
    return create_crane(
        session=session,
        input=CraneInput(
            lat=SF_TEST_LAT + offset,
            lng=SF_TEST_LNG + offset,
            project_name="test_project",
        ),
        override_duplicate_warning=False,
    )


def create_test_cranes(session, count) -> list[Crane]:
    """Create cranes in order, oldest first."""
    return [create_test_crane(session, offset) for offset in range(count)]


def newest_first_ids(cranes) -> list:
    return [crane.id for crane in reversed(cranes)]


def feed_ids(feed) -> list:
    return [crane.id for crane in feed.cranes]


def test_create_crane_valid(session):
    crane_input = CraneInput(
        lat=SF_TEST_LAT,
        lng=SF_TEST_LNG,
        project_name="test_project",
    )
    crane = create_crane(
        session=session, input=crane_input, override_duplicate_warning=False
    )

    assert crane.id is not None
    assert crane.lat == SF_TEST_LAT
    assert crane.lng == SF_TEST_LNG
    assert crane.project_name == "test_project"
    assert crane.status == CraneStatus.ACTIVE
    assert crane.city == "San Francisco"
    assert crane.neighborhood == "Mission Bay"


def test_create_duplicate_crane_raises_duplicate_error(session):
    crane_input = CraneInput(
        lat=SF_TEST_LAT,
        lng=SF_TEST_LNG,
        project_name="test_project",
    )
    create_crane(session=session, input=crane_input, override_duplicate_warning=False)

    with pytest.raises(DuplicateCraneError):
        create_crane(
            session=session, input=crane_input, override_duplicate_warning=False
        )


def test_create_crane_within_duplicate_distance_raises_duplicate_error(session):
    existing_crane_input = CraneInput(
        lat=SF_TEST_LAT,
        lng=SF_TEST_LNG,
        project_name="existing_crane",
    )
    nearby_crane_input = CraneInput(
        lat=SF_TEST_LAT + 0.00045,
        lng=SF_TEST_LNG,
        project_name="nearby_crane",
    )
    create_crane(
        session=session,
        input=existing_crane_input,
        override_duplicate_warning=False,
    )

    with pytest.raises(DuplicateCraneError):
        create_crane(
            session=session,
            input=nearby_crane_input,
            override_duplicate_warning=False,
        )


def test_create_crane_outside_duplicate_distance_succeeds(session):
    existing_crane_input = CraneInput(
        lat=SF_TEST_LAT,
        lng=SF_TEST_LNG,
        project_name="existing_crane",
    )
    distant_crane_input = CraneInput(
        lat=SF_TEST_LAT + 0.00135,
        lng=SF_TEST_LNG,
        project_name="distant_crane",
    )
    existing_crane = create_crane(
        session=session,
        input=existing_crane_input,
        override_duplicate_warning=False,
    )

    distant_crane = create_crane(
        session=session,
        input=distant_crane_input,
        override_duplicate_warning=False,
    )

    assert existing_crane.id != distant_crane.id


def test_create_duplicate_crane_succeeds_with_override(session):
    crane_input = CraneInput(
        lat=SF_TEST_LAT,
        lng=SF_TEST_LNG,
        project_name="test_project",
    )
    crane_1 = create_crane(
        session=session, input=crane_input, override_duplicate_warning=False
    )
    crane_2 = create_crane(
        session=session, input=crane_input, override_duplicate_warning=True
    )

    assert crane_1.id != crane_2.id
    assert crane_1.lat == crane_2.lat
    assert crane_1.lng == crane_2.lng


def test_get_crane_valid(session):
    crane_input = CraneInput(
        lat=SF_TEST_LAT,
        lng=SF_TEST_LNG,
        project_name="test_project",
    )
    crane_create = create_crane(
        session=session, input=crane_input, override_duplicate_warning=False
    )

    crane_get = get_crane(session, crane_create.id)

    assert crane_create.id == crane_get.id
    assert crane_create.lat == crane_get.lat
    assert crane_create.lng == crane_get.lng
    assert crane_create.project_name == crane_get.project_name
    assert crane_create.city == crane_get.city
    assert crane_create.neighborhood == crane_get.neighborhood


def test_get_crane_invalid(session):
    with pytest.raises(ResourceNotFoundError):
        get_crane(session=session, id=generate_uuid7())


def test_delete_crane_valid(session):
    crane_input = CraneInput(
        lat=SF_TEST_LAT,
        lng=SF_TEST_LNG,
        project_name="test_project",
    )
    crane_create = create_crane(
        session=session, input=crane_input, override_duplicate_warning=False
    )

    delete_crane(session=session, id=crane_create.id)

    with pytest.raises(ResourceNotFoundError):
        get_crane(session=session, id=crane_create.id)


def test_delete_crane_invalid(session):
    with pytest.raises(ResourceNotFoundError):
        delete_crane(session=session, id=generate_uuid7())


def test_delete_crane_removes_associated_r2_photos(session, monkeypatch):
    crane = create_crane(
        session=session,
        input=CraneInput(lat=SF_TEST_LAT, lng=SF_TEST_LNG),
        override_duplicate_warning=False,
    )
    deleted_keys = []
    monkeypatch.setattr(
        "app.services.storage.upload_photo",
        lambda file, *, object_key, content_type: (
            f"https://photos.example/{object_key}"
        ),
    )
    monkeypatch.setattr(
        "app.services.storage.delete_photo",
        lambda *, object_key: deleted_keys.append(object_key),
    )
    photo = create_test_crane_photo(
        session=session,
        crane_id=crane.id,
        contents=TEST_JPEG_BYTES,
        filename="site.jpg",
        content_type="image/jpeg",
    )

    delete_crane(session=session, id=crane.id)

    assert deleted_keys == [photo.storage_key]
    with pytest.raises(ResourceNotFoundError):
        get_crane(session=session, id=crane.id)


def test_get_cranes_valid(session, monkeypatch):
    crane_1_input = CraneInput(lat=10, lng=10, project_name="crane_1")

    crane_2_input = CraneInput(lat=2, lng=7, project_name="crane_2")

    crane_3_input = CraneInput(lat=10.1, lng=10.1, project_name="crane_3")

    crane_1 = create_crane(session, crane_1_input, override_duplicate_warning=False)
    crane_2 = create_crane(session, crane_2_input, override_duplicate_warning=False)
    crane_3 = create_crane(session, crane_3_input, override_duplicate_warning=False)
    monkeypatch.setattr(
        "app.services.storage.upload_photo",
        lambda file, *, object_key, content_type: None,
    )
    create_test_crane_photo(
        session=session,
        crane_id=crane_1.id,
        contents=TEST_JPEG_BYTES,
        filename="site.jpg",
        content_type="image/jpeg",
    )

    crane_result = get_cranes(session=session, north=10, south=0, east=10, west=0)
    assert len(crane_result.cranes) == 2
    id_list = [crane.id for crane in crane_result.cranes]
    assert crane_1.id in id_list
    assert crane_2.id in id_list
    assert crane_3.id not in id_list
    photos_by_id = {crane.id: crane.photos for crane in crane_result.cranes}
    assert photos_by_id[crane_1.id] == 1
    assert photos_by_id[crane_2.id] == 0
    assert crane_result.truncated is False


def test_get_cranes_at_limit(session):
    crane_1_input = CraneInput(lat=10, lng=10, project_name="crane_1")

    crane_2_input = CraneInput(lat=2, lng=7, project_name="crane_2")

    crane_1 = create_crane(session, crane_1_input, override_duplicate_warning=False)
    crane_2 = create_crane(session, crane_2_input, override_duplicate_warning=False)
    crane_result = get_cranes(
        session=session, north=10, south=0, east=10, west=0, limit=2
    )

    assert len(crane_result.cranes) == 2
    id_list = [crane.id for crane in crane_result.cranes]
    assert crane_1.id in id_list
    assert crane_2.id in id_list
    assert crane_result.truncated is False


def test_get_cranes_above_limit(session):
    crane_1_input = CraneInput(lat=10, lng=10, project_name="crane_1")

    crane_2_input = CraneInput(lat=2, lng=7, project_name="crane_2")

    crane_3_input = CraneInput(lat=4, lng=4, project_name="crane_3")

    crane_1 = create_crane(session, crane_1_input, override_duplicate_warning=False)
    crane_2 = create_crane(session, crane_2_input, override_duplicate_warning=False)
    crane_3 = create_crane(session, crane_3_input, override_duplicate_warning=False)

    crane_result = get_cranes(
        session=session, north=10, south=0, east=10, west=0, limit=2
    )
    assert len(crane_result.cranes) == 2
    id_list = [crane.id for crane in crane_result.cranes]
    assert crane_1.id in id_list
    assert crane_2.id in id_list
    assert crane_3.id not in id_list
    assert crane_result.truncated is True


def test_get_cranes_empty_list(session):
    crane_1_input = CraneInput(lat=10, lng=10, project_name="crane_1")

    create_crane(session, crane_1_input, override_duplicate_warning=False)

    crane_result = get_cranes(session=session, north=0, south=-10, east=0, west=-10)
    assert len(crane_result.cranes) == 0


@pytest.mark.parametrize(
    "payload",
    [
        {"north": 91, "south": 0, "east": 1, "west": 0},
        {"north": 0, "south": 91, "east": 1, "west": 0},
        {"north": 1, "south": 0, "east": 181, "west": 0},
        {"north": 1, "south": 0, "east": 0, "west": -181},
        {"north": 0, "south": 1, "east": 1, "west": 0},
        {"north": 1, "south": 0, "east": 0, "west": 1},
    ],
)
def test_get_cranes_bad_input(session, payload):
    with pytest.raises(InvalidCoordinateError):
        get_cranes(session=session, **payload)


def test_report_crane_as_gone_invalid(session):
    with pytest.raises(ResourceNotFoundError):
        report_crane_as_gone(
            session=session, crane_id=generate_uuid7(), client_ip=TEST_IP_ADDR
        )


def test_report_crane_as_gone_succeeds(session):
    crane_input = CraneInput(
        lat=SF_TEST_LAT,
        lng=SF_TEST_LNG,
        project_name="test_project",
    )

    crane_create = create_crane(
        session=session, input=crane_input, override_duplicate_warning=False
    )

    report_crane_as_gone(
        session=session, crane_id=crane_create.id, client_ip=TEST_IP_ADDR
    )


def test_report_crane_as_gone_status_updates(session):
    crane_input = CraneInput(
        lat=SF_TEST_LAT,
        lng=SF_TEST_LNG,
        project_name="test_project",
    )

    crane_create = create_crane(
        session=session, input=crane_input, override_duplicate_warning=False
    )

    report_crane_as_gone(
        session=session, crane_id=crane_create.id, client_ip=TEST_IP_ADDR, threshold=2
    )

    crane_get = get_crane(session=session, id=crane_create.id)
    assert crane_get.status == "active"

    report_crane_as_gone(
        session=session,
        crane_id=crane_create.id,
        client_ip=TEST_IP_ADDR + "_test",
        threshold=2,
    )

    crane_get = get_crane(session=session, id=crane_create.id)
    assert crane_get.status == "gone"


# repeated ip address
def test_report_crane_as_gone_repeated_ip_address(session):
    crane_input = CraneInput(
        lat=SF_TEST_LAT,
        lng=SF_TEST_LNG,
        project_name="test_project",
    )

    crane_create = create_crane(
        session=session, input=crane_input, override_duplicate_warning=False
    )

    report_crane_as_gone(
        session=session, crane_id=crane_create.id, client_ip=TEST_IP_ADDR, threshold=1
    )

    with pytest.raises(DuplicateGoneReportError):
        report_crane_as_gone(
            session=session,
            crane_id=crane_create.id,
            client_ip=TEST_IP_ADDR,
            threshold=2,
        )

    crane_get = get_crane(session=session, id=crane_create.id)
    reports = session.scalars(
        select(GoneReport).where(GoneReport.crane_id == crane_create.id)
    ).all()

    assert crane_get.id == crane_create.id
    assert len(reports) == 1


def test_get_crane_feed_returns_newest_first(session):
    cranes = create_test_cranes(session, 5)

    feed = get_crane_feed(session)

    assert feed_ids(feed) == newest_first_ids(cranes)
    assert feed.next_cursor is None


def test_get_crane_feed_at_limit(session):
    cranes = create_test_cranes(session, 3)

    feed = get_crane_feed(session, limit=3)

    assert feed_ids(feed) == newest_first_ids(cranes)
    assert feed.next_cursor is None


def test_get_crane_feed_above_limit(session):
    cranes = create_test_cranes(session, 4)

    feed = get_crane_feed(session, limit=3)

    assert feed_ids(feed) == newest_first_ids(cranes)[:3]
    assert feed.next_cursor == feed.cranes[-1].id


def test_get_crane_feed_pages_return_each_crane_once(session):
    cranes = create_test_cranes(session, 5)

    page_1 = get_crane_feed(session, limit=2)
    page_2 = get_crane_feed(session, limit=2, cursor=page_1.next_cursor)
    page_3 = get_crane_feed(session, limit=2, cursor=page_2.next_cursor)

    all_ids = feed_ids(page_1) + feed_ids(page_2) + feed_ids(page_3)
    assert all_ids == newest_first_ids(cranes)
    assert page_3.next_cursor is None


def test_get_crane_feed_crane_added_between_pages(session):
    cranes = create_test_cranes(session, 4)

    page_1 = get_crane_feed(session, limit=2)
    new_crane = create_test_crane(session, offset=4)
    page_2 = get_crane_feed(session, limit=2, cursor=page_1.next_cursor)

    # the new crane neither shifts page 2 nor appears in it
    assert feed_ids(page_1) + feed_ids(page_2) == newest_first_ids(cranes)
    # it shows up once the feed is reloaded from the top
    assert feed_ids(get_crane_feed(session, limit=1)) == [new_crane.id]


def test_get_crane_feed_counts_only_active_photos(session):
    crane_with_photos, crane_only_pending = create_test_cranes(session, 2)
    photo_statuses = [
        (crane_with_photos, CranePhotoStatus.ACTIVE),
        (crane_with_photos, CranePhotoStatus.ACTIVE),
        (crane_with_photos, CranePhotoStatus.PENDING_UPLOAD),
        (crane_with_photos, CranePhotoStatus.PENDING_DELETE),
        (crane_only_pending, CranePhotoStatus.PENDING_UPLOAD),
    ]
    session.add_all(
        CranePhoto(
            crane_id=crane.id,
            storage_key=f"test/{i}.jpg",
            original_filename="site.jpg",
            content_type="image/jpeg",
            status=status,
        )
        for i, (crane, status) in enumerate(photo_statuses)
    )
    session.flush()

    feed = get_crane_feed(session)

    photos_by_id = {crane.id: crane.photos for crane in feed.cranes}
    assert photos_by_id == {crane_with_photos.id: 2, crane_only_pending.id: 0}


def test_get_crane_feed_with_filter(session):
    cranes = create_test_cranes(session, 5)
    # oldest to newest: active, gone, active, gone, active
    for crane in (cranes[1], cranes[3]):
        crane.status = CraneStatus.GONE
    session.flush()

    page_active = get_crane_feed(session, status=CraneStatus.ACTIVE)
    active_ids = feed_ids(page_active)

    page_gone = get_crane_feed(session, status=CraneStatus.GONE)
    gone_ids = feed_ids(page_gone)

    page_all = get_crane_feed(session)
    all_ids = feed_ids(page_all)

    assert active_ids == newest_first_ids(cranes[::2])
    assert gone_ids == newest_first_ids(cranes[1::2])
    assert all_ids == newest_first_ids(cranes)


def test_get_crane_feed_with_filter_across_pages(session):
    cranes = create_test_cranes(session, 5)
    # oldest to newest: active, gone, active, gone, active
    for crane in (cranes[1], cranes[3]):
        crane.status = CraneStatus.GONE
    session.flush()

    page_active_first = get_crane_feed(session, status=CraneStatus.ACTIVE, limit=2)

    page_active_second = get_crane_feed(
        session, status=CraneStatus.ACTIVE, cursor=page_active_first.next_cursor
    )

    assert (
        feed_ids(page_active_first) + feed_ids(page_active_second)
    ) == newest_first_ids(cranes[::2])
    assert page_active_second.next_cursor is None
