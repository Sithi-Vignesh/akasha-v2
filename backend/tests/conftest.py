import os

os.environ["LANGSMITH_TRACING"] = "false"
# Disable the background ingest worker before importing app/get_settings().
os.environ["INGEST_WORKER_ENABLED"] = "false"

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.db import get_engine


@pytest.fixture
def db():
    conn = get_engine().connect()
    outer = conn.begin()
    session = Session(bind=conn, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        outer.rollback()
        conn.close()


@pytest.fixture
def quiet_queue(db: Session):
    # Runs inside the db savepoint, so the outer rollback undoes it after the test.
    db.execute(
        text(
            "UPDATE repos SET ingest_status = 'ready' "
            "WHERE ingest_status IN ('pending', 'running')"
        )
    )
    db.flush()
