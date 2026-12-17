import hashlib
import os
import secrets
import time
from collections import Counter
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Event, Lock, Thread

import jwt
import redis
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import (
    Depends,
    FastAPI,
    File,
    Form,
    HTTPException,
    Request,
    Response,
    UploadFile,
)
from fastapi.staticfiles import StaticFiles
from prometheus_client import CollectorRegistry, Gauge, generate_latest
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from . import db, jobs, learning
from .db import Attempt, Chunk, Deck, Session, Trace, User

secret = os.getenv("SECRET_KEY") or secrets.token_hex(32)
if jobs.broker and len(os.getenv("SECRET_KEY", "")) < 32:
    raise RuntimeError("Set SECRET_KEY to at least 32 random characters")
cache = redis.Redis.from_url(jobs.broker, socket_timeout=2) if jobs.broker else None
hasher = PasswordHasher()
limits = Counter()
mutex = Lock()


@asynccontextmanager
async def lifespan(app):
    db.init()
    stop = Event()

    def run():
        while not stop.wait(0.4):
            jobs.dispatch()

    if not jobs.broker:
        Thread(target=run, daemon=True).start()
    yield
    stop.set()


app = FastAPI(title="Recall", lifespan=lifespan)


@app.middleware("http")
async def protect(request: Request, call_next):
    if request.method not in ("GET", "HEAD") and request.headers.get("x-recall") != "1":
        return Response(status_code=403)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cache-Control"] = "no-store"
    if request.url.path == "/":
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; frame-ancestors 'none'; base-uri 'none'"
        )
    return response


def limit(req, kind, max_count):
    window = int(time.time() / 60)
    key = f"limit:{window}:{kind}:{req.client.host}"
    if cache:
        count = cache.pipeline().incr(key).expire(key, 65).execute()[0]
    else:
        with mutex:
            for old in list(limits):
                if not old.startswith(f"limit:{window}:"):
                    del limits[old]
            limits[key] += 1
            count = limits[key]
    if count > max_count:
        raise HTTPException(429, "Slow down and try again in a minute.")


def session():
    with Session() as s:
        yield s


def owner(req: Request):
    try:
        return jwt.decode(req.cookies.get("session", ""), secret, algorithms=["HS256"])[
            "sub"
        ]
    except jwt.InvalidTokenError:
        raise HTTPException(401, "Sign in again.")


class Login(BaseModel):
    name: str = Field(pattern="^[a-zA-Z0-9_-]{3,32}$")
    password: str = Field(min_length=10, max_length=128)
    create_account: bool = Field(False, alias="register")


@app.post("/api/session")
def login(req: Request, response: Response, data: Login, s=Depends(session)):
    limit(req, "login", 12)
    name = data.name.lower()
    if data.create_account:
        user = User(name=name, password=hasher.hash(data.password))
        s.add(user)
        try:
            s.commit()
        except IntegrityError:
            raise HTTPException(409, "That username is taken.")
    else:
        user = s.scalar(select(User).where(User.name == name))
        try:
            if not user or not hasher.verify(user.password, data.password):
                raise HTTPException(401, "Incorrect username or password.")
        except VerificationError:
            raise HTTPException(401, "Incorrect username or password.")
    token = jwt.encode(
        {"sub": user.id, "exp": int(time.time()) + 604800}, secret, algorithm="HS256"
    )
    response.set_cookie(
        "session",
        token,
        max_age=604800,
        httponly=True,
        samesite="strict",
        secure=os.getenv("SECURE_COOKIE") == "1",
    )
    return {"name": name}


@app.delete("/api/session")
def logout(response: Response):
    response.delete_cookie("session")
    return {"ok": True}


def owned(key: str, uid=Depends(owner), s=Depends(session)):
    deck = s.scalar(select(Deck).where(Deck.id == key, Deck.owner == uid))
    if not deck:
        raise HTTPException(404, "Study set not found.")
    return deck


def ready(d=Depends(owned)):
    if d.state != "ready":
        raise HTTPException(409, "Set is still processing.")
    return d


@app.get("/api/decks")
def library(uid=Depends(owner), s=Depends(session)):
    user = s.get(User, uid)
    if not user:
        raise HTTPException(401, "Sign in again.")
    rows = (
        s.execute(
            select(
                Deck.id,
                Deck.title,
                Deck.state,
                Deck.error,
                func.max(Attempt.score).label("best"),
                func.count(Attempt.id).label("runs"),
            )
            .outerjoin(Attempt)
            .where(Deck.owner == uid)
            .group_by(Deck.id)
            .order_by(Deck.created.desc())
        )
        .mappings()
        .all()
    )
    return dict(
        name=user.name,
        decks=[dict(r) for r in rows],
        online=bool(os.getenv("OPENAI_API_KEY")),
    )


@app.post("/api/decks", status_code=202)
def create(
    req: Request,
    title: str = Form(min_length=1, max_length=100),
    notes: str = Form(default="", max_length=150000),
    file: UploadFile | None = File(None),
    uid=Depends(owner),
    s=Depends(session),
):
    limit(req, "upload", 10)
    data = file.file.read(5000001) if file else notes.strip().encode()
    if not data or not title.strip():
        raise HTTPException(422, "Enter a title and some notes.")
    if len(data) > 5000000:
        raise HTTPException(413, "Maximum file size is 5 MB.")
    pdf = data.startswith(b"%PDF-")
    if file and not pdf and not file.filename.lower().endswith(".txt"):
        raise HTTPException(422, "Choose a PDF or TXT file.")
    digest = hashlib.sha256(data).hexdigest()
    deck = Deck(
        id=db.uid(), owner=uid, digest=digest, title=title.strip(), pdf=int(pdf)
    )
    s.add(deck)
    try:
        s.flush()
        db.upload(deck, data)
        s.commit()
    except IntegrityError:
        s.rollback()
        deck = s.scalar(select(Deck).where(Deck.owner == uid, Deck.digest == digest))
        if not deck:
            raise HTTPException(401, "Sign in again.")
    return dict(id=deck.id)


@app.get("/api/decks/{key}")
def study(d=Depends(ready), s=Depends(session)):
    trace = s.scalar(
        select(Trace).where(Trace.deck == d.id, Trace.operation == "study")
    )
    return dict(
        **d.pack,
        title=d.title,
        share=d.share,
        trace=trace.id,
        details=trace.details,
        feedback=trace.feedback,
    )


@app.delete("/api/decks/{key}")
def remove(d=Depends(owned), s=Depends(session)):
    db.discard(d)
    s.delete(d)
    s.commit()
    return dict(ok=True)


class Submission(BaseModel):
    answers: list[str] = Field(max_length=50)


@app.post("/api/decks/{key}/attempt")
def attempt(data: Submission, d=Depends(ready), s=Depends(session)):
    cards = d.pack["cards"]
    if len(cards) != len(data.answers):
        raise HTTPException(422, "Answer every question.")
    score = round(
        100 * sum(c["answer"] == a for c, a in zip(cards, data.answers)) / len(cards)
    )
    s.add(Attempt(deck=d.id, score=score))
    s.commit()
    return dict(score=score)


class Question(BaseModel):
    question: str = Field(min_length=3, max_length=400)


@app.post("/api/decks/{key}/ask")
def ask(req: Request, data: Question, d=Depends(ready), s=Depends(session)):
    limit(req, "ask", 20)
    q = data.question.strip()
    key = f"answer:{d.id}:{learning.VERSION}:" + hashlib.sha256(q.encode()).hexdigest()
    if cache and (hit := cache.get(key)):
        trace = s.get(Trace, hit.decode())
        if trace:
            return dict(
                **trace.details["result"],
                trace=trace.id,
                provider=trace.details["provider"],
            )
    query = select(Chunk).where(Chunk.deck == d.id)
    vector = learning.embed([q])
    if vector:
        distance = Chunk.vector.cosine_distance(vector[0])
        chunks = s.scalars(
            query.where(distance < 0.8).order_by(distance).limit(4)
        ).all()
    else:
        chunks = []
    if not chunks:
        chunks = learning.rank(s.scalars(query.order_by(Chunk.id)).all(), q)
    deck_id = d.id
    s.close()
    result, details = learning.generate(chunks, q)
    trace = Trace(deck=deck_id, operation="ask", details={**details, "result": result})
    s.add(trace)
    s.commit()
    jobs.export(Trace(id=trace.id, operation="ask", details=details))
    if cache:
        cache.setex(key, 600, trace.id)
    return dict(**result, trace=trace.id, provider=details["provider"])


@app.post("/api/decks/{key}/feedback/{trace_id}")
def feedback(trace_id: str, helpful: bool, d=Depends(ready), s=Depends(session)):
    trace = s.get(Trace, trace_id)
    if not trace or trace.deck != d.id:
        raise HTTPException(404)
    trace.feedback = int(helpful)
    s.commit()
    return dict(ok=True)


@app.post("/api/decks/{key}/share")
def share(enabled: bool, d=Depends(ready), s=Depends(session)):
    d.share = (d.share or secrets.token_urlsafe(24)) if enabled else None
    s.commit()
    return dict(share=d.share)


@app.get("/api/public/{token}")
def public(token: str, s=Depends(session)):
    deck = s.scalar(select(Deck).where(Deck.share == token))
    if not deck:
        raise HTTPException(404, "Link expired.")
    return dict(
        title=deck.title,
        cards=[
            {k: c[k] for k in ("question", "answer", "distractors")}
            for c in deck.pack["cards"]
        ],
    )


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/ready")
def readiness(s=Depends(session)):
    s.execute(text("SELECT 1"))
    if cache:
        cache.ping()
    return {"ok": True}


@app.get("/metrics")
def metrics(s=Depends(session)):
    registry = CollectorRegistry()
    gauge = Gauge("recall_decks", "Current deck count", ["state"], registry=registry)
    for state, count in s.execute(
        select(Deck.state, func.count()).group_by(Deck.state)
    ):
        gauge.labels(state).set(count)
    provider = Trace.details["provider"].as_string()
    cost = Trace.details["estimated_usd"].as_float()
    calls = Gauge(
        "recall_generations",
        "Stored generation traces",
        ["operation", "provider"],
        registry=registry,
    )
    spend = Gauge(
        "recall_estimated_usd",
        "Estimated chat cost for retained traces",
        ["operation", "provider"],
        registry=registry,
    )
    for op, name, count, total in s.execute(
        select(Trace.operation, provider, func.count(), func.sum(cost)).group_by(
            Trace.operation, provider
        )
    ):
        calls.labels(op, name).set(count)
        spend.labels(op, name).set(total or 0)
    return Response(generate_latest(registry), media_type="text/plain; version=0.0.4")


app.mount("/", StaticFiles(directory=Path(__file__).parent / "static", html=True))
