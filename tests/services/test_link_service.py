import pytest
from psycopg.errors import LockNotAvailable
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from app.core.exceptions import LinkLimitExceededError
from app.schemas.base import CraneInput
from app.services.crane import create_crane
from app.services.link import create_crane_link
from tests.conftest import TestingSessionLocal
from tests.utils.constants import SF_TEST_LAT, SF_TEST_LNG


def test_create_crane_link_waits_for_concurrent_addition(session):
    crane = create_crane(
        session=session,
        input=CraneInput(lat=SF_TEST_LAT, lng=SF_TEST_LNG),
        override_duplicate_warning=False,
    )
    for n in range(2):
        create_crane_link(
            session, crane_id=crane.id, url=f"https://news.example/{n}", title=None
        )
    session.commit()

    # the third link is not committed yet, so this session still holds the crane lock
    create_crane_link(
        session, crane_id=crane.id, url="https://news.example/third", title=None
    )

    with TestingSessionLocal() as other_session:
        # fail quickly instead of waiting forever for the lock
        other_session.execute(text("SET LOCAL lock_timeout = '200ms'"))
        with pytest.raises(OperationalError) as exc_info:
            create_crane_link(
                other_session,
                crane_id=crane.id,
                url="https://news.example/fourth",
                title=None,
            )
        assert isinstance(exc_info.value.orig, LockNotAvailable)
        other_session.rollback()

        # once the lock is released, the other session sees all three links
        session.commit()
        with pytest.raises(LinkLimitExceededError):
            create_crane_link(
                other_session,
                crane_id=crane.id,
                url="https://news.example/fourth",
                title=None,
            )
