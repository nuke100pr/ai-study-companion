# Recall · AI Study Companion

[![Verify and release](https://github.com/nuke100pr/ai-study-companion/actions/workflows/verify.yml/badge.svg)](https://github.com/nuke100pr/ai-study-companion/actions/workflows/verify.yml)

Turn a PDF or pasted notes into a summary, flashcards and a practice quiz. Ask a question and check the answer against the source page. Track your best score and share a quiz with a revocable link.

![Recall home page with a sample quiz and account sign-up](docs/recall.png)

## Try it in two minutes

With Python 3.12 on macOS or Linux, run these commands from the repository root.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m uvicorn recall.main:app --port 3000
```

Open [localhost:3000](http://localhost:3000). Try the sample quiz without signing up, or create an account and select **Use sample notes → Create study set**. Open **How memory works**, try **Ask** with “What is retrieval practice?”, then take the quiz. Your library shows your best score and number of attempts.

This mode uses SQLite and one background thread. Accounts and notes persist in `recall.db`. Set a stable random `SECRET_KEY` to keep sessions across restarts. No model key, cloud account or GPU is required.

## Run the distributed stack

With Docker Engine and Compose v2.24 or later, use this instead of the Python server on port 3000.

```bash
docker compose up --build --wait --scale worker=2
docker compose logs -f dispatcher worker
```

The app is at [localhost:3000](http://localhost:3000). Stop with `docker compose down`. The PostgreSQL volume persists. Compose credentials are for isolated local development. [Deployment and recovery guide](docs/operations.md) covers secrets, HTTPS, monitoring, Kubernetes, Terraform and rollback.

```mermaid
flowchart LR
  Browser -->|same origin| API[FastAPI + static UI]
  API -->|commit queued set| DB[(PostgreSQL + pgvector)]
  Dispatcher -->|find due rows| DB
  Dispatcher -->|publish ID| Redis[(Redis)]
  Redis --> Workers[Celery workers]
  Workers -->|claim lease and save results| DB
  API -->|limits and answer cache| Redis
  API -.-> S3[(Optional S3)]
  Workers -.-> S3
  Workers -.-> Model[OpenAI]
  API -.-> Model
  Prometheus -->|scrape| API
  Grafana --> Prometheus
```

## What changes with AI enabled?

| Feature | Default local engine | OpenAI enabled |
| --- | --- | --- |
| Overview | First three extracted sentences | Generated summary from sampled excerpts |
| Practice | Fill in missing terms | Conceptual cards and multiple choice distractors |
| Ask | Matching passage by word overlap | Answer from retrieved excerpts with a checked quotation |
| Retrieval | Lexical ranking | Optional embedding search in PostgreSQL |
| Evaluation | Deterministic fixtures | Optional paid test on the configured model |

Copy `.env.example` to `.env` for Compose, set a random `SECRET_KEY` and `OPENAI_API_KEY`, then run `docker compose up -d`. For semantic retrieval also set `EMBEDDINGS=1` **before** creating the set. For a Python-only launch, export variables in your shell. Use a new set when comparing settings. Existing sets are saved and identical uploads return their original ID.

**Privacy** • With a model key configured, selected excerpts and questions can leave the server. Embeddings send all extracted chunks. Local mode performs no model requests. Shared quizzes expose the title, questions, choices and answers to anyone holding the link. Questions may repeat your notes verbatim. Share only material you can disclose.

**Limits** • Up to 5 MB per file, 60 PDF pages, 100 text chunks, or 150,000 pasted characters. Scanned images need OCR first. Long documents are sampled for generation. Quotes are checked for exact presence. A quote alone cannot prove a conclusion, so verify important answers. English notes work best in local mode.

## Engineering guide

| Area | Evidence in this repository |
| --- | --- |
| Object-oriented design | [Provider protocol, Pydantic contracts, extractive and hosted strategies](recall/learning.py) |
| LLMOps and RAG | [Versioned prompts, cost estimates, feedback, fallback and evaluations](docs/decisions.md#4-generation-and-retrieval) |
| Distributed systems | [Durable scheduling, leases, duplicate delivery and backoff](recall/jobs.py) |
| Data and access control | [Schema, indexes and object storage](recall/db.py) · [JWT cookies, Argon2, ownership checks, Redis cache](recall/main.py) |
| Docker and Kubernetes | [Non-root image](Dockerfile) · [Compose](compose.yaml) · [Helm deployments, ingress and KEDA](deploy/chart) |
| Delivery and infrastructure | [GitHub Actions, Trivy, GHCR and Helm](.github/workflows/verify.yml) · [Terraform for private S3 and IAM](infra/main.tf) |
| Reliability and testing | [Prometheus and Grafana](ops) · [Locust](ops/locustfile.py) · [pytest and Chromium](tests) |

Read the [architecture decisions](docs/decisions.md) for tradeoffs and failure cases. Follow the [operations guide](docs/operations.md) to demonstrate recovery and measure performance.

## Verify a change

```bash
python -m pip install pytest reportlab ruff playwright
ruff check recall tests ops
ruff format --check recall tests ops
python -m pytest -q
# With a fresh, keyless app running at localhost:3000
playwright install chromium
python tests/browser.py
```

The browser test creates a disposable user. The test suite uses isolated SQLite files, a generated two-page PDF and a mocked model. CI also runs the browser against Compose, validates Helm and Terraform, and scans the image. To compare real prompts, use `PROMPT_VERSION=v1 python -m tests.evaluate` and repeat with `v2` after exporting a model key. This incurs charges. The small test set checks factual retrieval and abstention, with no claim of general accuracy.

The API reference runs at [localhost:3000/docs](http://localhost:3000/docs). Send `X-Recall: 1` on modifying requests and preserve the session cookie. The hosted ingress only exposes the UI and API.
