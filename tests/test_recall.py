from io import BytesIO
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from reportlab.pdfgen.canvas import Canvas
from sqlalchemy import create_engine, select

from recall import db, jobs, learning, main

NOTES = "Photosynthesis converts sunlight into chemical energy. Chlorophyll absorbs light in chloroplasts."


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(db, "bucket", None)
    monkeypatch.setattr(jobs, "broker", "test")
    monkeypatch.setattr(main, "cache", None)
    main.limits.clear()
    engine = create_engine("sqlite:///" + str(tmp_path / "test.db"))
    db.event.listen(engine, "connect", db.constraints)
    monkeypatch.setattr(db, "engine", engine)
    db.Session.configure(bind=engine)
    with TestClient(main.app, headers={"X-Recall": "1"}) as client:
        login(client, "owner")
        yield client
    engine.dispose()


def login(client, name):
    assert client.post(
        "/api/session",
        json={"name": name, "password": "a-long-test-password", "register": True},
    ).is_success


def upload(client, notes=NOTES):
    return client.post("/api/decks", data={"title": "Biology", "notes": notes}).json()[
        "id"
    ]


def test_study(api):
    key = upload(api)
    path = "/api/decks/" + key
    assert key == upload(api)
    assert api.get(path).status_code == 409
    jobs.process(key)
    jobs.process(key)
    cards = api.get(path).json()["cards"]
    assert len(cards) == 2
    assert (
        api.post(
            path + "/attempt", json={"answers": [c["answer"] for c in cards]}
        ).json()["score"]
        == 100
    )
    assert api.get("/api/decks").json()["decks"][0]["best"] == 100
    response = api.post(path + "/ask", json={"question": "What absorbs light?"}).json()
    assert response["page"] == 1 and "Chlorophyll" in response["quote"]
    assert api.post(
        path + "/feedback/" + response["trace"] + "?helpful=true"
    ).is_success
    token = api.post(path + "/share?enabled=true").json()["share"]
    public = "/api/public/" + token
    assert "quote" not in api.get(public).json()["cards"][0]
    api.post(path + "/share?enabled=false")
    assert api.get(public).status_code == 404
    with db.Session() as s:
        assert len(s.scalars(select(db.Chunk)).all()) == 1
    api.delete(path)
    with db.Session() as s:
        for model in [db.Trace, db.Attempt, db.Chunk]:
            assert not s.scalar(select(model))


def test_access(api):
    key = upload(api)
    login(api, "someone_else")
    path = "/api/decks/" + key
    assert api.get(path).status_code == 404
    assert api.delete(path).status_code == 404
    assert api.post(path + "/share?enabled=true").status_code == 404
    assert api.delete("/api/session", headers={"x-recall": "0"}).status_code == 403
    api.delete("/api/session")
    assert api.get("/api/decks").status_code == 401


def test_pdf(api):
    out = BytesIO()
    pdf = Canvas(out)
    pdf.drawString(10, 500, "Introduction")
    pdf.showPage()
    pdf.drawString(10, 500, NOTES)
    pdf.save()
    key = api.post(
        "/api/decks",
        data={"title": "PDF"},
        files={"file": ("study.pdf", out.getvalue())},
    ).json()["id"]
    jobs.process(key)
    assert (
        api.post(
            f"/api/decks/{key}/ask", json={"question": "What is chlorophyll?"}
        ).json()["page"]
        == 2
    )


def test_retry_and_expired_lease(api, monkeypatch):
    key = upload(api)
    with db.Session.begin() as s:
        d = s.get(db.Deck, key)
        d.state = "running"
        d.attempts = 1
        d.due = 0
    with monkeypatch.context() as m:
        m.setattr(db, "download", lambda _: 1 / 0)
        jobs.process(key)
    jobs.process(key)
    with db.Session.begin() as s:
        d = s.get(db.Deck, key)
        assert d.state == "queued" and d.attempts == 2
        d.due = 0
    jobs.process(key)
    assert api.get("/api/decks/" + key).is_success


def test_reject(api):
    key = upload(api, "too short")
    jobs.process(key)
    assert api.get("/api/decks").json()["decks"][0]["state"] == "failed"


@pytest.mark.parametrize(
    "question,expected",
    [
        ("What absorbs light?", "Chlorophyll"),
        ("What converts sunlight?", "Photosynthesis"),
        ("Describe Saturn's moons", None),
    ],
)
def test_retrieval(question, expected, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    chunks = learning.extract(NOTES.encode(), False)
    result, _ = learning.generate(learning.rank(chunks, question), question)
    if expected:
        assert expected in result["answer"] and result["quote"] in NOTES
    else:
        assert result["page"] is None


def test_model_guardrails(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    answer = learning.Answer(
        answer="Chlorophyll", excerpt=1, quote="Chlorophyll absorbs light"
    )

    def parse(**kwargs):
        return SimpleNamespace(
            model="mock",
            usage=SimpleNamespace(prompt_tokens=100, completion_tokens=10),
            choices=[SimpleNamespace(message=SimpleNamespace(parsed=answer))],
        )

    monkeypatch.setattr(
        learning,
        "client",
        lambda: SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(parse=parse))
        ),
    )
    chunks = learning.extract(NOTES.encode(), False)
    result, stats = learning.generate(chunks, "What absorbs light?")
    assert (
        stats["provider"] == "openai"
        and stats["estimated_usd"] > 0
        and result["page"] == 1
    )
    answer.quote = "Made up!"
    result, stats = learning.generate(chunks, "What absorbs light?")
    assert stats["fallback"] == "ValueError" and result["quote"] in NOTES
