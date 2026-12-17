# Operations and demo guide

## Reproduce queue recovery

Use a disposable local Compose stack with no model key. Run the following from the repository root. Use a separate terminal for logs.

```bash
docker compose up -d --build --wait
docker compose stop worker
docker compose logs -f dispatcher worker
```

Create an account and submit two different sets. The app should accept both while they remain pending. Inspect SQL and the queue.

```bash
docker compose exec db psql -U recall -c 'SELECT id,state,attempts FROM decks'
docker compose exec redis redis-cli LLEN recall
docker compose up -d --scale worker=2
```

Wait for ready sets. Repeat an upload and verify the same ID. To exercise a lost publication, stop Redis and the worker **after** acceptance in a disposable environment. Restore Redis, then workers. The dispatcher can republish after the 30-second deadline. Redis also serves API rate limits and cache lookups, so readiness and some endpoints can fail during this outage.

To simulate a worker crash after claiming a job, stop the workers, upload a fresh set, and replace SET_ID below with its pending ID. This changes only that pending test record. The process simulates a short lease so you can observe recovery quickly.

```bash
docker compose exec db psql -U recall -c "UPDATE decks SET state='running', attempts=1, due=extract(epoch FROM now())+15 WHERE id='SET_ID' AND state IN ('queued','published')"
docker compose start worker
docker compose exec db psql -U recall -c 'SELECT id,state,attempts FROM decks'
```

After about 20 seconds rerun the SELECT. Expect a ready row at attempt two. Actual leases last 240 seconds. For terminal failures inspect the displayed error, correct the input or underlying service, then delete and resubmit the affected set. Deletion removes scores and invalidates links.

## Metrics, logs and evaluation

- `/health` checks the API process. `/ready` checks SQL and configured Redis. Worker health requires checking pending age and worker logs separately.
- Run `docker compose --profile monitor up -d`. Open Grafana at [localhost:3001](http://localhost:3001), change the initial local admin password and open **Dashboards → Recall**. Prometheus at [localhost:9090](http://localhost:9090) scrapes the API every 15 seconds. Empty databases have no series until the first set. Use one API target or take max across replicas for the shared SQL gauges.
- Investigate growing `recall_decks{state="published"}` with `docker compose logs --tail 100 worker dispatcher`. Check Redis, CPU throttling and provider latency before increasing worker count. In Kubernetes use `kubectl -n recall logs deployment/recall-worker`. Logs go to stdout and stderr. Forward them with a cluster collector if needed.
- To export trace metadata set LANGFUSE_HOST, LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY on API and worker. Export is best effort. Inspect detailed chat costs, prompt versions and last votes in SQL with the query below. No student content is needed.

```sql
SELECT operation, details->>'version' AS version, details->>'provider' AS provider,
       count(*) AS generations, avg(feedback) AS helpful_fraction,
       avg((details->>'ms')::numeric) AS mean_ms,
       sum((details->>'estimated_usd')::numeric) AS estimated_usd
FROM traces GROUP BY 1,2,3;
```

Use a disposable account with at least one ready deck to run a small read load. Install Locust in a separate environment. Export LOAD_USER and LOAD_PASSWORD for that account. Start below the login rate limit. Record request count, failures, p95 latency, instance sizes and commit SHA with any benchmark.

```bash
locust -f ops/locustfile.py --headless -u 5 -r 1 -t 1m --host http://127.0.0.1:3000
```

## Optional AWS storage

The Terraform module manages a private encrypted S3 bucket, public access block and object-level IAM policy. It assumes an existing AWS account and region. Configure a protected state backend for shared use. Review resource costs before applying a plan.

```bash
terraform -chdir=infra init
terraform -chdir=infra validate
terraform -chdir=infra plan -var 'bucket_name=your-unique-private-name'
```

After provisioning, attach the output policy to the workload role and set S3_BUCKET and AWS_DEFAULT_REGION. Use workload identity where available. For an existing S3-compatible service set S3_ENDPOINT and provide credentials through the secret store. Test create, read and delete on disposable data before admitting users.

## Deploy to an existing Kubernetes cluster

1. Prepare a namespace called recall, PostgreSQL with pgvector, a private Redis instance and an ingress controller. Reserve a DNS name and provision a TLS secret called recall-tls. The chart expects external stateful services. Do not use localhost inside pods for these URLs.
2. Use a secret manager to create the recall-env Secret with the keys below. The local alternative reads a restricted, ignored .env.cluster file. Set distinct random credentials and URL-encode passwords in URLs.
3. Build and push a unique image tag. Configure the service account to pull it if private. Set serviceAccount to a workload identity account when needed.
4. Optionally install KEDA and enable keda.enabled. The example Redis trigger assumes password authentication, database 0 and a private non-TLS endpoint. Set REDIS_ADDRESS to host:port and REDIS_PASSWORD to the raw password. For TLS, configure the scaler's TLS settings and use a matching rediss URL before enabling scaling.

```dotenv
DATABASE_URL=postgresql+psycopg://user:password@postgres:5432/recall
REDIS_URL=redis://:password@redis:6379/0
SECRET_KEY=replace-with-output-of-openssl-rand-hex-32
SECURE_COOKIE=1
```

```bash
kubectl -n recall create secret generic recall-env --from-env-file=.env.cluster
helm lint deploy/chart
helm template recall deploy/chart --set keda.enabled=true --set ingress.host=study.example.org
helm upgrade --install recall deploy/chart -n recall --atomic --timeout 8m \
  --set-string image="$IMAGE" --set-string ingress.host="$DOMAIN"
kubectl -n recall get deployments,pods
curl -fsS "https://$DOMAIN/"
```

The Helm defaults request two API replicas, one dispatcher and one worker pod with two processes. KEDA targets four queued IDs per worker pod with a maximum of eight pods. Tune resource limits and database connection budgets after measuring real traffic. Kubernetes Secrets are read at process startup. Restart deployments after secret rotation.

## Release and rollback

The GitHub Actions workflow verifies pushes to main and pull requests. Deployment requires a manual run on main with **deploy** enabled. Configure the GitHub production environment with required reviewers, a namespace-scoped KUBECONFIG_B64 secret and STUDY_HOST variable. Set USE_KEDA to true only with the prerequisites above. Ensure the runner can reach the cluster. The release job publishes the tested image to GHCR under the commit SHA, upgrades Helm atomically and fetches the public home page. The cluster and namespace must already exist.

Helm rolls back unsuccessful upgrades automatically. For a failed post-release smoke check, inspect the release history and select the last healthy revision.

```bash
helm history recall -n recall
helm rollback recall "$REVISION" -n recall --wait --timeout 8m
```

Restore matching secrets separately if changed. Helm cannot reverse external database or object changes. Back up SQL and S3 and rehearse restores before schema changes.
