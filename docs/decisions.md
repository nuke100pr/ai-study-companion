# Architecture decisions

## 1. One package with three processes

Students should be able to run Recall on a laptop. The browser uses plain HTML, CSS and JavaScript served by FastAPI. This avoids a second build pipeline, cross-origin cookies and an additional web server. The tradeoff is manual DOM state and limited client-side routing. A study view is transient. Scores and sets are durable.

The API handles short requests, including interactive Q&A. Celery handles longer document jobs. A dispatcher links durable work in SQL to the broker. These roles share one versioned image and schema. This keeps contracts small and permits independent worker scaling. A change to the schema must be compatible with both running versions during a rollout.

The default process runs a single polling thread with SQLite. This is a development option for small inputs. Use the distributed configuration for multiple replicas and resource isolation. A browser polls only while sets are pending. WebSockets would add reconnect state for little benefit here.

## 2. Document and job share a transaction

The API inserts a deck with a unique owner and SHA-256 digest. Duplicate uploads for the same account resolve to the same deck, including failed sets. Delete and re-upload to regenerate. Cross-user deduplication would reveal information about other users' uploads.

By default the original bytes live alongside the deck. This avoids a second storage dependency for a 5 MB input. Enable S3 to move originals out of database backups for new uploads. Chunks, questions, summaries and results still live in the database. S3 writes and deletes are separate from SQL commits. Reconcile orphaned keys after errors, and preserve the original bucket configuration for old S3-backed decks.

PostgreSQL initializes tables under an advisory lock. The process needs the vector extension installed and permission to create it, or a DBA can enable it first. The unique digest constraint and owner, state and child foreign-key indexes support lookup. Deck deletion cascades to chunks, attempts and traces. The initial schema uses SQLAlchemy create_all. Future schema changes require a versioned migration and backfill before a rolling upgrade.

## 3. Recovery after missed or duplicate delivery

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> published: send ID
    queued --> running: fast consumer or local mode
    published --> published: no claim after 30 seconds
    published --> running: claim
    running --> ready: atomic save
    running --> queued: transient failure
    running --> failed: invalid or exhausted
    running --> published: 240 second lease expires
```

A direct publish inside the upload request risks losing work between commit and publish. Instead, the SQL row itself acts as a durable outbox. The dispatcher polls every two seconds for up to 100 due IDs. It marks a message published after sending, conditional on the row still being due. A crash may cause duplicates. A worker uses a conditional update with RETURNING to claim a job. Only one claimant can advance a given attempt. The attempt number fences a delayed worker from overwriting a newer result. Saving all chunks, the trace and the ready state in one transaction prevents partial sets.

Operations have **at-least-once** delivery. Calls to an external model can repeat and incur charges after a crash. Redis messages contain opaque IDs. A 210-second Celery time limit leaves a margin before lease expiry. Ordinary exceptions retry after two and four seconds. Invalid inputs fail immediately. The failed state acts as a dead-letter store. There is no separate dead-letter broker. Keep clocks synchronized. Large backlogs can cause extra publications after 30 seconds. Monitor SQL backlog as well as Redis depth.

## 4. Generation and retrieval

A structural Provider protocol gives both strategies the same input and output contract. Pydantic defines the hosted response schema. Local generation uses deterministic cloze questions and distractors from the notes. It works without network calls, though its choices may be obvious. The sample quiz on the landing page is fixed.

The extractor preserves 1-based PDF page numbers and splits normalized text near 1,600 characters. Generation samples at most ten evenly spaced chunks. Ask searches all chunks for the current deck and passes up to four to the provider. Lexical ranking uses distinct shared words. Optional text-embedding-3-small vectors use 1,536 dimensions and exact cosine distance below 0.8. With at most 100 chunks per deck a vector index would add maintenance cost with little benefit. Empty semantic results or embedding errors fall back to lexical search. Empty retrieval returns an explicit abstention.

A model sees untrusted excerpts as data and has no tools. The application verifies excerpt indices, exact supporting quotes and four distinct options per question. Quotes provide provenance. They cannot rule out a misleading interpretation or prompt injection. Summaries have no sentence-level verification. Model errors or validation failures select the extractive engine. The UI shows the provider and marks a fallback in generation details.

Prompt versions are selected at startup with PROMPT_VERSION. Compare v1 and v2 on the same dataset and model, review quote accuracy and inspect failures before promotion. Change the setting back and restart both roles to roll back. Prior sets keep their original generation. Redis caches a trace ID for the same deck, prompt version and exact question for ten minutes. Allow that TTL to expire when changing models.

Trace rows store operation, prompt version, provider, fallback error class if applicable, generation time, chat token usage where available and estimated chat cost. Ask traces include the returned answer and evidence for cache hits. Feedback records the last vote per trace. Optional Langfuse export sends trace metadata without source text or returned answers. Prices are operator inputs per million tokens. Embeddings, unreported failures and duplicate calls can cost extra. Prometheus gauges describe retained traces, so deletion lowers totals. Use provider billing for actual spend.

## 5. Security and operational boundaries

Argon2 hashes passwords. A signed seven-day JWT in an HttpOnly SameSite=Strict cookie authenticates the owner. The API requires a custom header on changes and does not allow cross-origin requests. Use Secure cookies with HTTPS. Logout clears the browser cookie. Rotate the signing key to invalidate all sessions. Account recovery and individual token revocation are outside this version.

Sharing uses a random 192-bit token. Only quiz fields and the title are returned. The quiz is for self-study, and correct answers are visible to the client. Revocation prevents future fetches. Copies already downloaded remain readable. Treat URLs as sensitive and redact public quiz paths in access logs.

Rate limits use fixed one-minute IP windows for authentication, uploads and Q&A. Redis coordinates replicas. Configure trusted proxies carefully to avoid grouping all users under one proxy. Enforce request size at the edge before multipart parsing. Before opening registration on the public internet, add per-account quotas, abuse controls, provider budget caps, automated backups and a retention policy. Run untrusted PDF parsing in isolated workers with CPU and memory limits. Use a private network for the database and broker.
