import os
import time
from uuid import uuid4

import boto3
from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    JSON,
    Column,
    Float,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    UniqueConstraint,
    create_engine,
    event,
    text,
)
from sqlalchemy.orm import declarative_base, sessionmaker

url = os.getenv("DATABASE_URL", "sqlite:///recall.db")
postgres = url.startswith("postgresql")
engine = create_engine(url, pool_pre_ping=True)
Session = sessionmaker(engine, expire_on_commit=False)
Base = declarative_base()

if not postgres:

    @event.listens_for(engine, "connect")
    def constraints(conn, _):
        conn.execute("PRAGMA foreign_keys=ON")


def uid():
    return uuid4().hex


class User(Base):
    __tablename__ = "users"
    id = Column(String, primary_key=True, default=uid)
    name = Column(String, unique=True)
    password = Column(String)


class Deck(Base):
    __tablename__ = "decks"
    __table_args__ = (UniqueConstraint("owner", "digest"),)
    id = Column(String, primary_key=True, default=uid)
    owner = Column(ForeignKey("users.id"), index=True)
    digest = Column(String)
    title = Column(String)
    created = Column(Float, default=time.time)
    state = Column(String, default="queued", index=True)
    due = Column(Float, default=0)
    attempts = Column(Integer, default=0)
    source = Column(LargeBinary)
    pdf = Column(Integer)
    pack = Column(JSON)
    error = Column(String)
    share = Column(String, unique=True)


class Chunk(Base):
    __tablename__ = "chunks"
    id = Column(Integer, primary_key=True)
    deck = Column(ForeignKey("decks.id", ondelete="CASCADE"), index=True)
    page = Column(Integer)
    body = Column(String)
    vector = Column(Vector(1536) if postgres else JSON)


class Attempt(Base):
    __tablename__ = "attempts"
    id = Column(Integer, primary_key=True)
    deck = Column(ForeignKey("decks.id", ondelete="CASCADE"), index=True)
    score = Column(Integer)


class Trace(Base):
    __tablename__ = "traces"
    id = Column(String, primary_key=True, default=uid)
    deck = Column(ForeignKey("decks.id", ondelete="CASCADE"), index=True)
    operation = Column(String)
    details = Column(JSON)
    feedback = Column(Integer)


def init():
    with engine.begin() as conn:
        if postgres:
            conn.execute(text("SELECT pg_advisory_xact_lock(42801)"))
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        Base.metadata.create_all(conn)


bucket = os.getenv("S3_BUCKET")


def objects():
    return boto3.client("s3", endpoint_url=os.getenv("S3_ENDPOINT") or None)


def upload(deck, data):
    if bucket:
        objects().put_object(Bucket=bucket, Key=deck.id, Body=data)
    else:
        deck.source = data


def download(deck):
    if deck.source is not None:
        return deck.source
    return objects().get_object(Bucket=bucket, Key=deck.id)["Body"].read()


def discard(deck):
    if bucket and deck.source is None:
        objects().delete_object(Bucket=bucket, Key=deck.id)
