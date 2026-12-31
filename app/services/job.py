from sqlalchemy.orm import Session

from app.models.base import JobOperation, OutboxJob


def create_task(
    session: Session,
    *,
    operation: JobOperation,
    storage_key: str,
    thumbnail_storage_key: str | None = None,
) -> None:
    job = OutboxJob(
        operation=operation,
        storage_key=storage_key,
        thumbnail_storage_key=thumbnail_storage_key,
    )

    session.add(job)
    session.flush()


def update_task() -> None:
    pass
