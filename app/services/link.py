import uuid
from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.exceptions import (
    DuplicateLinkError,
    LinkLimitExceededError,
    ResourceNotFoundError,
)
from app.models.base import Crane, CraneLink, LinkReport
from app.services.crane import hash_ip

MAX_LINKS_PER_CRANE = 3


def create_crane_link(
    session: Session, *, crane_id: uuid.UUID, url: str, title: str | None
) -> CraneLink:
    # Locking the crane serializes additions, so concurrent requests cannot both
    # pass the duplicate and limit checks.
    crane = session.scalar(
        select(Crane.id).where(Crane.id == crane_id).with_for_update()
    )
    if crane is None:
        raise ResourceNotFoundError(resource="crane", identifier=str(crane_id))

    existing_urls = session.scalars(
        select(CraneLink.url).where(CraneLink.crane_id == crane_id)
    ).all()
    if url in existing_urls:
        raise DuplicateLinkError(crane_id=crane_id)
    if len(existing_urls) >= MAX_LINKS_PER_CRANE:
        raise LinkLimitExceededError(crane_id=crane_id, limit=MAX_LINKS_PER_CRANE)

    link = CraneLink(crane_id=crane_id, url=url, title=title)
    session.add(link)
    session.flush()
    session.refresh(link)
    return link


def _get_link_for_update(
    session: Session, *, crane_id: uuid.UUID, link_id: uuid.UUID
) -> CraneLink:
    link = session.scalar(
        select(CraneLink)
        .where(CraneLink.id == link_id, CraneLink.crane_id == crane_id)
        .with_for_update()
    )
    if link is None:
        raise ResourceNotFoundError(resource="link", identifier=str(link_id))
    return link


def delete_crane_link(
    session: Session, *, crane_id: uuid.UUID, link_id: uuid.UUID
) -> None:
    link = _get_link_for_update(session, crane_id=crane_id, link_id=link_id)
    session.delete(link)  # reports are removed by the database cascade
    session.flush()


def report_crane_link(
    session: Session, *, crane_id: uuid.UUID, link_id: uuid.UUID, client_ip: str
) -> bool:
    """Record a report. Returns False if this IP already reported the link."""
    _get_link_for_update(session, crane_id=crane_id, link_id=link_id)
    report_id = session.scalar(
        insert(LinkReport)
        .values(link_id=link_id, reporter_ip_hash=hash_ip(client_ip))
        .on_conflict_do_nothing(constraint="link_reporter")
        .returning(LinkReport.id)
    )
    return report_id is not None


def get_crane_links(
    session: Session,
    *,
    cursor: uuid.UUID | None = None,
    limit: int = 50,
    reported_only: bool = False,
) -> Sequence[tuple[CraneLink, int]]:
    """Return links newest first with report counts, plus one extra row if more exist"""
    report_count = (
        select(func.count(LinkReport.id))
        .where(LinkReport.link_id == CraneLink.id)
        .correlate(CraneLink)
        .scalar_subquery()
    )
    query = (
        select(CraneLink, report_count).order_by(CraneLink.id.desc()).limit(limit + 1)
    )
    if reported_only:
        query = query.where(
            select(LinkReport.id).where(LinkReport.link_id == CraneLink.id).exists()
        )
    if cursor:
        query = query.where(CraneLink.id < cursor)

    return [(link, count) for link, count in session.execute(query)]
