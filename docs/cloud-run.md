# Hosting the chat on Cloud Run with Neon

A private demo that works while the Mac is off: Google Cloud Run runs the chat container and starts
it only when someone opens the page; Neon hosts PostgreSQL with pgvector. TK is not crawled again:
the index from the Mac is restored into Neon.

```
reviewer's browser --HTTPS--> Cloud Run (Google's certificate, scales to zero)
                                 '-> app container: reviewer login, chat, E5 model inside the image
                                       |--> Neon PostgreSQL 17 + pgvector: index and daily budget
                                       '--> Claude API (Haiku, only after live answers are switched on)
```

| Part | Choice |
|---|---|
| Region | Cloud Run `europe-west1` (Belgium, Tier 1 prices); Neon `AWS Europe Central 1` (Frankfurt) |
| Container | 1 vCPU, 2 GiB, request-based billing, 0 to 1 instances, 8 requests at a time, startup CPU boost |
| Image | the same `Dockerfile` as the server setup: ONNX Runtime and the E5 model built in, so a cold start downloads nothing |
| Login | none: the demo is public (`INSURANCE_BOT_LOGIN=none`). `LOGIN=app ./deploy/cloudrun/deploy.sh` brings back one shared reviewer login, checked by the app |
| Secrets | Secret Manager: `database-url`, `reviewer-password` (used only with a login), later `anthropic-api-key`; only the app's service account can read them |
| Budget | 50 Claude calls a day in the Neon database (`usage_days`, `usage_calls`), so new containers keep the count |

**Cold starts.** After about 15 minutes without visitors Cloud Run stops the container. The next visitor
starts it again. The page opens first; then its `/api/ready` request loads the search model and the Claude
library while the visitor reads the welcome, and a question sent in that time waits with a note.
The first version loaded everything, PyTorch included, before it showed the page: 50 to 80 seconds
of blank screen. Measured on 2026-12-12 after 22 idle minutes:
the page took 3.8 seconds and the search was ready 35 seconds later.

## Expected cost at low traffic

| Item | Free allowance | Likely cost |
|---|---|---|
| Cloud Run, request-based | 180,000 vCPU-seconds, 360,000 GiB-seconds and 2 million requests a month per billing account | €0. A cold start plus a few searches use about 30 vCPU-seconds |
| Artifact Registry | 0.5 GB a month | under $0.10 a month: two images of about 0.43 GB are kept |
| Cloud Build | 2,500 build-minutes a month on the default machine | €0; one build takes about 6 minutes |
| Secret Manager | 6 secret versions, 10,000 reads a month | €0 |
| Network | Neon includes 5 GB of transfer a month | cents at most |
| Neon Free | 1 GB storage, 100 compute hours a month, sleeps after 5 minutes | €0; the restored database is 34 MB |
| Claude | none | €0 while live answers are off; at most about $1.20 a month at 50 calls a day |

Google needs a billing account with a card even when usage stays free. Set a budget alert of a few
euros in the Cloud console (Billing, Budgets & alerts) to be told if that changes.

## One-time setup

1. **Google Cloud.** Sign in to console.cloud.google.com, create a project (e.g. `insurance-bot-demo`)
   and link a billing account. On the Mac:

   ```bash
   brew install --cask gcloud-cli
   gcloud auth login
   gcloud config set project insurance-bot-demo
   ```

2. **Neon.** Sign up at neon.tech, create a project with Postgres 17 in AWS Europe Central 1
   (Frankfurt). Under **Connect**, turn **Connection pooling off** and copy the connection string.
   Don't paste it anywhere else; the next step asks for it.

3. **Secrets, registry and service account:**

   ```bash
   ./deploy/cloudrun/setup.sh
   ```

4. **Copy the index to Neon** (Docker Desktop and the local database must run):

   ```bash
   ./deploy/dump.sh
   ./deploy/cloudrun/restore-neon.sh
   ```

   It stops unless Neon ends up with 5,893 passages, 1,366 pages and one vector per passage.

5. **Build and deploy** (live answers off):

   ```bash
   ./deploy/cloudrun/deploy.sh             # public, no login
   LOGIN=app ./deploy/cloudrun/deploy.sh   # or: with the reviewer login
   ./deploy/cloudrun/reviewer-login.sh     # address, user and password, on your screen only
   ```

## Everyday tasks

| Task | Command |
|---|---|
| Redeploy after a code change | `./deploy/cloudrun/deploy.sh` |
| Switch live Haiku answers on | `./deploy/cloudrun/set-api-key.sh`, then `LIVE_ANSWERS=1 ./deploy/cloudrun/deploy.sh` |
| Switch them off again | `./deploy/cloudrun/deploy.sh` |
| Calls used today | in Neon's SQL editor: `SELECT * FROM usage_days ORDER BY day DESC;` |
| New reviewer password | `openssl rand -base64 24 \| tr -dc 'A-Za-z0-9' \| head -c 20 \| gcloud secrets versions add reviewer-password --data-file=-`, then redeploy |
| Restore the index again | in Neon, delete and recreate the database (or the branch), then `./deploy/cloudrun/restore-neon.sh` |
| Remove everything | `./deploy/cloudrun/remove.sh`, then delete the Neon project in Neon's console |

## Security notes

- The demo is public. Anyone may use the free search, and, once live answers are on, the 50 daily
  calls; then the page falls back to free search until midnight. Search engines are asked not to
  index it (`noindex`). With `LOGIN=app`, every page and API call needs the reviewer login.
- The app accepts only its own `*.run.app` address (`Host` and `Origin`), so other websites can't
  make a reviewer's browser spend credit.
- The budget is booked in Neon before each call with one `UPDATE ... WHERE used < limit`, so parallel
  requests and new containers can't go over 50 calls a day. Failed calls count; the SDK never retries.
- The usage tables hold the time, model and token counts, never the questions.
