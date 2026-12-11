# Hosting the chat on a server

This guide puts the TK chat online for a few reviewers: HTTPS, a login, and a private database.
It reuses the index you built on your Mac, so TK is not crawled again.

```
reviewer's browser --HTTPS + login--> Caddy (ports 80, 443) --> app (Waitress, port 8000)
                                                                 |--> PostgreSQL + pgvector (private network)
                                                                 '--> Claude API (Haiku, 50 calls a day)
```

| Part | What it does |
|---|---|
| `compose.prod.yaml` | Three containers: Caddy, the app and PostgreSQL. Only Caddy has open ports. The database is on an internal network without a published port. |
| `deploy/Caddyfile` | HTTPS with a free Let's Encrypt certificate, and one login for all reviewers (`basic_auth`). No access log. |
| `Dockerfile` | Python 3.13, CPU-only PyTorch and the E5 model, so the server never downloads the model again. Runs as a normal user on a read-only file system. |
| `deploy/configure.sh` | Writes `.env.production`: site address, API key, a random database password and a random reviewer password. |
| `deploy/dump.sh`, `deploy/restore.sh` | Copy the index from the Mac to the server and check the counts (5,893 passages, 1,366 pages). |

## Server size and cost

One small CPU server is enough. The app needs about 1.5 GB of memory (PyTorch and the search model),
PostgreSQL a few hundred MB, and the files about 5 GB.

| Item | Choice | Monthly cost |
|---|---|---|
| Server | Hetzner Cloud **CX23**: 2 shared vCPU (x86), 4 GB RAM, 40 GB disk, 20 TB traffic, in Germany | €5.99 excl. VAT with an IPv4 address, about €7.13 with 19% VAT |
| Alternative | Hetzner **CAX11** (ARM, same size), if CX23 is sold out. The image builds on ARM too. | €6.49 excl. VAT |
| Backups (optional) | Hetzner's daily server backups | +20% of the server price, about €1.20 |
| Address | A free DuckDNS name such as `insurance-bot.duckdns.org`, or a domain you own | €0 |
| Claude | Haiku, at most 50 calls a day (25 answers). Measured answers used about 4,500 to 10,300 input and 70 to 390 output tokens, about $0.0015 per answer with its rewrite. | at most about $0.04 a day, so about $1.20 a month if every call is used |

Prices are from hetzner.com/cloud/cost-optimized on 2026-12-11. Hetzner raised prices in June 2026,
and that day the page showed these servers as temporarily unavailable, so check the page before you buy.
**Expected total: about €7 to €9 a month for the server, plus up to about $1.20 for Claude.**

## What you need

- A Hetzner Cloud account (or any VPS with Ubuntu 24.04 and a public IPv4 address).
- An SSH key on your Mac. Check with `ls ~/.ssh/id_ed25519.pub`. If it's missing, run `ssh-keygen -t ed25519`.
- An Anthropic API key **only for this server**, with a monthly spending limit set in the Claude Console.
  If it leaks, you can revoke it without affecting your own key.
- Your commits pushed to GitHub, because the server downloads the code from there.

## 1. Create the server

1. In the Hetzner Cloud Console, create a project, then **Add Server**:
   location Nuremberg or Falkenstein, image **Ubuntu 24.04**, type **CX23** (shared vCPU, x86),
   public IPv4 on, your SSH key added. Backups are optional.
2. Under **Firewalls**, create one that allows incoming TCP 22, 80 and 443 (and ICMP), and apply it to the server.
3. Note the server's IPv4 address, e.g. `203.0.113.7`.

## 2. Give it an address

HTTPS needs a name, not just an IP address. With DuckDNS: sign in at duckdns.org, add a subdomain such
as `insurance-bot`, enter the server's IPv4 address in **current ip**, and click **update ip**. After a
minute, `ping insurance-bot.duckdns.org` on your Mac should show the server's address.

With your own domain, add an `A` record for, say, `bot.example.org` pointing to the IPv4 address.

## 3. Install Docker on the server

```bash
ssh root@203.0.113.7          # use your server's address
```

Then, on the server, install Docker Engine from Docker's own package source (the steps from
docs.docker.com/engine/install/ubuntu):

```bash
apt-get update && apt-get install -y ca-certificates curl git
install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo $VERSION_CODENAME) stable" > /etc/apt/sources.list.d/docker.list
apt-get update && apt-get install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin
docker compose version        # should print v2 or newer
```

Turn on automatic security updates: `apt-get install -y unattended-upgrades`.

## 4. Get the code and the settings

Still on the server:

```bash
git clone https://github.com/mehedirahman01/insurance-bot.git
cd insurance-bot
./deploy/configure.sh
```

It asks for the site address and the API key (the key is not shown while you type), then prints the
reviewer user name and password **once**. Copy them into your password manager. The file
`.env.production` holds all secrets, can only be read by you, and is ignored by Git.

## 5. Copy the index from your Mac

On your Mac, in the project folder, with Docker Desktop and the local database running:

```bash
./deploy/dump.sh
scp data/backup/insurance_bot.dump root@203.0.113.7:insurance-bot/data/backup/
```

`dump.sh` prints the counts and a checksum. The dump (about 13 MB) contains TK's public page text
and the vectors, nothing else. It is under `data/`, so Git ignores it. If `scp` says the folder is
missing, first run `ssh root@203.0.113.7 mkdir -p insurance-bot/data/backup`.

## 6. Restore and start

On the server, in `insurance-bot`:

```bash
./deploy/restore.sh                       # loads the dump once, then checks the counts
./deploy/compose.sh up -d --build         # first build takes about 5 minutes
./deploy/compose.sh ps                    # wait until app shows (healthy)
./deploy/compose.sh logs app              # shows the address, the index size and "LIVE with claude-haiku-5-5"
```

`restore.sh` stops with an error if the counts are not 5,893 passages, 1,366 pages and one vector per
passage, or if the database already has an index. Check that search works on the restored index,
without any paid call:

```bash
./deploy/compose.sh exec app python -m insurance_bot.index search "Gesundheitskarte verloren" --insurer tk --limit 3
./deploy/compose.sh exec app python -m insurance_bot.index search "I lost my health card" --insurer tk --mode vector --limit 3
```

## 7. Check it

Open `https://insurance-bot.duckdns.org` in a private browser window. The browser asks for the reviewer
login. Without it, the page and the API answer `401`. Then:

- Switch to **Source search** in the settings and ask a question: free, no Claude call.
- Open the page on a phone.
- Click a citation number: it opens the TK page.

## Running it

| Task | Command on the server |
|---|---|
| See what is running | `./deploy/compose.sh ps` |
| Read the app's log | `./deploy/compose.sh logs --tail 50 app` |
| Calls used today | `./deploy/compose.sh exec app python -c "from insurance_bot.llm import UsageLog; from pathlib import Path; print(UsageLog(Path('/data/web_usage.sqlite')).calls_today())"` |
| Turn live answers off | set `LIVE_ANSWERS=0` in `.env.production`, then `./deploy/compose.sh up -d` |
| Change the daily limit | set `DAILY_CALLS` in `.env.production`, then `./deploy/compose.sh up -d` |
| Update after a new push | `git pull && ./deploy/compose.sh up -d --build` |
| Stop (keeps the data) | `./deploy/compose.sh down` |

The usage log stores the time, model and token counts of each call, never the question. To stop paying
for the server, delete it in the Hetzner Cloud Console.

## Security notes

- Only ports 22, 80 and 443 are open. PostgreSQL and the app have no public port.
- One shared reviewer login protects everything, including the API that spends credit. Share it
  privately and change it by running `configure.sh` again (delete `.env.production` first; the
  database password changes too, so also remove the database volume and restore again, or keep the
  old `POSTGRES_PASSWORD` line).
- The app checks that requests come from the site's own address (`Host` and `Origin`), so other
  websites can't make a reviewer's browser spend credit.
- The daily limit is checked before each call and counts failed calls. It limits calls, not money, so
  the Console spending limit on the server's API key is the final guard.

## Without a server: a Cloudflare Quick Tunnel from the Mac

For a short private review, the chat can run on your Mac and be reached through a free, temporary
Cloudflare address. Visitors must sign in with a one-time code sent to an allowed email address
(`--allowed-mail`, cloudflared 2026.9.3 or newer). The address changes every time the tunnel starts,
and the chat is only reachable while your Mac is awake and both programs run.

```bash
brew install cloudflared
mkdir -p data/tunnel
cloudflared tunnel --no-autoupdate --url http://127.0.0.1:8000 --allowed-mail reviewer@example.com > data/tunnel/cloudflared.log 2>&1 &
grep -oE "https://[a-z0-9-]+\.trycloudflare\.com" data/tunnel/cloudflared.log | head -1     # the address
python -m insurance_bot.web --public-url https://THE-ADDRESS.trycloudflare.com                 # add --live for paid answers
```

`--public-url` lets the page accept requests for that address only. Both programs listen on this
computer only (127.0.0.1); the database is not part of the tunnel. Keep `data/tunnel/` out of Git
(`data/` is ignored), because the log there holds the address.
