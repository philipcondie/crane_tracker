from app.models.base import Crane
from app.schemas.base import CraneInput
from app.services.crane import create_crane
from tests.utils.constants import SF_TEST_LAT, SF_TEST_LNG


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
