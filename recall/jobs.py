import logging
import os
import time
from datetime import UTC, datetime

import httpx
from celery import Celery
from sqlalchemy import select, update

from . import db
from .db import Deck, Session, Trace
from .learning import BadInput, embed, extract, generate

log = logging.getLogger(__name__)
broker = os.getenv("REDIS_URL")
queue = Celery("recall", broker=broker or "memory://")
queue.conf.update(
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    task_ignore_result=True,
    task_time_limit=210,
    task_default_queue="recall",
    broker_connection_retry_on_startup=True,
)


def export(trace):
    if not os.getenv("LANGFUSE_SECRET_KEY"):
        return
    try:
        now = datetime.now(UTC).isoformat()
        event = {
            "id": trace.id,
            "type": "trace-create",
            "timestamp": now,
            "body": {
                "id": trace.id,
                "name": trace.operation,
                "timestamp": now,
                "metadata": trace.details,
            },
        }
        httpx.post(
            os.environ["LANGFUSE_HOST"].rstrip("/") + "/api/public/ingestion",
            auth=(os.environ["LANGFUSE_PUBLIC_KEY"], os.environ["LANGFUSE_SECRET_KEY"]),
            json={"batch": [event]},
            timeout=3,
        ).raise_for_status()
    except Exception as exc:
        log.warning("Trace export failed: %s", type(exc).__name__)


def eligible(now):
    return (Deck.state.in_(["queued", "running", "published"])) & (Deck.due <= now)


@queue.task
def process(key):
    now = time.time()
    with Session.begin() as session:
        row = session.execute(
            update(Deck)
            .where(Deck.id == key, eligible(now) | (Deck.state == "published"))
            .values(state="running", attempts=Deck.attempts + 1, due=now + 240)
            .returning(Deck)
        ).scalar_one_or_none()
    if row is None:
        return
    # The attempt number fences off workers that outlive their lease.
    owned = (
        (Deck.id == key) & (Deck.attempts == row.attempts) & (Deck.state == "running")
    )
    try:
        if row.attempts > 3:
            raise BadInput("Processing timed out. Try a smaller chapter.")
        chunks = extract(db.download(row), row.pdf)
        for c in chunks:
            c.deck = key
        for c, v in zip(chunks, embed([c.body for c in chunks])):
            c.vector = v
        pack, details = generate(chunks)
        trace = Trace(deck=key, operation="study", details=details)
        with Session.begin() as session:
            if not session.execute(
                update(Deck).where(owned).values(pack=pack, state="ready")
            ).rowcount:
                return
            session.add_all([*chunks, trace])
        export(trace)
    except Exception as exc:
        log.warning("Job %s attempt %s: %s", key, row.attempts, type(exc).__name__)
        invalid = isinstance(exc, BadInput)
        failed = invalid or row.attempts >= 3
        error = str(exc) if invalid else "Processing failed. Please try again."
        with Session.begin() as session:
            session.execute(
                update(Deck)
                .where(owned)
                .values(
                    state="failed" if failed else "queued",
                    due=time.time() + 2**row.attempts,
                    error=error if failed else None,
                )
            )


def dispatch():
    with Session() as session:
        ids = session.scalars(
            select(Deck.id).where(eligible(time.time())).order_by(Deck.due).limit(100)
        ).all()
    for key in ids:
        if broker:
            process.apply_async(args=[key], retry=False)
            with Session.begin() as session:
                session.execute(
                    update(Deck)
                    .where(Deck.id == key, eligible(time.time()))
                    .values(due=time.time() + 30, state="published")
                )
        else:
            process(key)
