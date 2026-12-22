# BookMyShow 24/7 Ticket Availability Monitor

A self-hosted Python + FastAPI + SQLite + Playwright monitoring engine with a dark-themed responsive web dashboard, push alerts to the existing **ntfy Android app**, and **SMTP email notifications**. Designed to run 24/7 in Docker on a free cloud Linux VM (such as **Oracle Cloud Always Free**) even when your laptop is switched off.

> **Important Note on Live BookMyShow Access (Stage 1 Inspection Findings):**
> During live validation, direct HTTP requests to `https://in.bookmyshow.com/explore/movies-hyderabad` returned **`HTTP 403 Forbidden`** with `Server: cloudflare`. BookMyShow uses Cloudflare WAF / anti-bot protection and heavily client-side-rendered pages.
> - This application **does NOT bypass CAPTCHAs, Turnstile, or WAF protections.**
> - When BookMyShow or Cloudflare blocks an automated check, the monitor records an explicit `ERROR` status (`WAF_BLOCKED` or `RATE_LIMITED`) instead of falsely reporting availability.
> - When pages are accessible (directly or via Playwright rendering + public JSON response interception), it parses JSON-LD, `__INITIAL_STATE__`, `seatLayout.colAreas.objArea` sparse seat matrices, and rendered DOM showtimes/seats.
> - A clearly labeled **`SIMULATED`** mode is included solely for offline testing and end-to-end verification — simulated events are always tagged `is_simulated=true` and never presented as real BookMyShow availability.

---

## Key Features

- **All 4 BookMyShow URL types** validated & parsed with SSRF protection:
  - Movie URL: `https://in.bookmyshow.com/{city}/movies/{movie-slug}/{ET_CODE}`
  - Cinema/Theatre URL: `https://in.bookmyshow.com/cinemas/{city}/{cinema-slug}/buytickets/{VENUE_CODE}/{YYYYMMDD}`
  - Showtime URL: `https://in.bookmyshow.com/buytickets/{slug}/movie-{city}-{ET_CODE}-MT/{YYYYMMDD}`
  - Seat-Layout URL: `https://in.bookmyshow.com/movies/{CITY}/seat-layout/{ET_CODE}/{VENUE_CODE}/{SESSION_ID}/{YYYYMMDD}`
- **Three Independent Availability Detectors**:
  1. **Showtime Availability** — alerts immediately when a new/unlisted showtime opens (never blocked by slow seat checks).
  2. **Seat Availability** — checks row(s), seat range (e.g., `10–25`), and consecutive seats (respecting physical aisles via `GridSeatNum` when provided).
  3. **Sold-Out Reopening** — detects `SOLD_OUT → AVAILABLE` transitions with a `reopen_cycle` counter so genuine reopenings notify again while unchanged states stay quiet.
- **Persistent Notification Deduplication** — SHA-256 `event_key` persisted in SQLite (`notification_history`), surviving app restarts and Docker container recreations.
- **ntfy Android Alerts** — high-priority notifications with IST timestamp, movie/theatre/screen/date/seats, and an **`Open in BookMyShow`** action button linking directly to the seat-layout URL when available. No extra APK required.
- **SMTP Email Alerts** — multipart plain-text + dark HTML email with test-email button.
- **Non-Overlapping Background Scheduling** — APScheduler `AsyncIOScheduler` + per-watch `asyncio.Lock` + isolated error recovery so one failing watch never stops others.
- **Dashboard Security** — HMAC-signed `HttpOnly` session cookies (plus HTTP Basic Auth option), constant-time credential checks, secret masking in API/logs, strict HTTPS BookMyShow URL allowlist & SSRF protection.

---

## Project Structure

```text
bookmyshow-monitor/
├── backend/
│   ├── main.py              # FastAPI app, lifespan, security headers, static UI
│   ├── config.py            # Environment settings (Pydantic Settings)
│   ├── database.py          # SQLite WAL engine + idempotent schema migrations
│   ├── security.py          # Session auth, SSRF URL validators, header sanitizer
│   ├── scheduler.py         # APScheduler manager & startup watch recovery
│   ├── logging_config.py    # Rotating file logger + secret redaction + UI tail buffer
│   ├── models/              # SQLAlchemy ORM models & Pydantic schemas
│   ├── monitors/            # URL parser, HTTPX/Playwright fetcher, parsers, seat matcher, simulator
│   ├── services/            # Monitor orchestration, deduplication, watch & settings CRUD
│   ├── notifications/       # ntfy push, SMTP email, unified dispatcher
│   └── api/                 # Auth, watches, settings, system/health/logs routers
├── frontend/
│   ├── index.html           # Dark-themed responsive SPA
│   ├── style.css            # Modern CSS3 dashboard styles
│   └── app.js               # Vanilla JS frontend (no React/Node required)
├── data/                    # Persistent SQLite DB & logs (volume-mounted in Docker)
├── docker/
│   ├── nginx.conf.example   # Optional HTTPS reverse proxy config
│   └── bms-monitor.service  # Optional systemd unit fallback
├── tests/                   # Automated pytest suite + 10-step E2E simulation
├── .env.example
├── .gitignore
├── requirements.txt
├── Dockerfile
├── docker-compose.yml
└── README.md
```

---

## Local Setup (Windows / Linux / macOS)

### 1. Create a Python 3.12+ virtual environment & install dependencies

```bash
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# Linux / macOS:
source .venv/bin/activate

pip install --upgrade pip
pip install -r requirements.txt
playwright install chromium   # optional if using FETCH_MODE=httpx
```

### 2. Configure `.env`

```bash
cp .env.example .env
```

Edit `.env` and set strong values for:
- `SECRET_KEY` (generate via `python -c "import secrets; print(secrets.token_urlsafe(48))"`)
- `DASHBOARD_PASSWORD`
- `NTFY_ENABLED=true`, `NTFY_SERVER_URL=https://ntfy.sh`, `NTFY_TOPIC=<long-random-private-topic>`
- `EMAIL_ENABLED=true`, `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD` (use a Gmail App Password, not your main password), `SMTP_FROM_EMAIL`, `EMAIL_TO`

> If `DASHBOARD_PASSWORD` is left blank, the app generates a random password at startup and prints it once in the logs so the dashboard is never publicly open without authentication.

### 3. Run the application

```bash
uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

Open **http://127.0.0.1:8000** in your browser.
Health endpoint: **http://127.0.0.1:8000/api/health**

---

## Setting Up ntfy on Android (₹0, No Extra APK)

1. Install the official **ntfy** app from Google Play or F-Droid.
2. Tap **+** → enter a long, private, unguessable topic name (e.g., `bms-alerts-8f42c9x7-yourname`).
   - Do **not** share this topic publicly — on the public `ntfy.sh` server, anyone who knows the topic name can subscribe or publish.
   - Optionally self-host ntfy or use an authenticated topic (`NTFY_TOKEN`).
3. In the dashboard **Settings** tab, enable **ntfy**, enter the same server URL (`https://ntfy.sh`) and topic, click **Save Settings**, then **Send Test ntfy**.
4. Tap the **Open in BookMyShow** action button on the incoming notification to jump straight to the seat-layout / showtime page.

---

## Running Automated Tests & E2E Simulation

```bash
pytest -v
```

The test suite verifies:
- BookMyShow URL parsing (all 4 formats) and SSRF rejection (`http://`, IP literals, non-BMS hosts, metadata endpoints).
- Seat filtering, range matching, and consecutive-seat detection including sparse aisle gaps (`GridSeatNum`).
- `seatLayout.colAreas.objArea` JSON parsing.
- Showtime detection, sold-out reopening, and notification deduplication across restarts.
- ntfy header/action URL generation and SMTP multipart email formatting (mocked).
- FastAPI authentication, watch CRUD, pause/resume, error handling, and SQLite persistence.
- **Full 10-step E2E simulation** (`tests/test_e2e_simulation.py`): creates watch → sold out → available → detects change → ntfy & email triggered → verifies BookMyShow action URL → prevents duplicates → restarts app → verifies watchlist & notification history persist.

---

## Free 24/7 Cloud Deployment (Oracle Cloud Always Free)

### Step 1: Provision an Always Free Ubuntu VM
1. Sign up for **Oracle Cloud Infrastructure (OCI)** (requires identity/card verification; **Always Free** tier stays ₹0/month within limits, subject to regional capacity and eligibility).
2. Create an **Ubuntu 22.04/24.04 LTS** Compute instance using an Always Free shape:
   - **Preferred:** `VM.Standard.A1.Flex` (ARM Ampere, up to 4 OCPUs / 24 GB RAM Always Free across tenancy — ideal for Playwright Chromium).
   - **Alternative:** `VM.Standard.E2.1.Micro` (AMD, 1 GB RAM — add 2 GB swap space if running Playwright, or set `INSTALL_PLAYWRIGHT=false` / `FETCH_MODE=httpx` to keep RAM usage minimal).
3. In the VCN Security List, allow inbound SSH (port `22`) from **your IP only**, and ports `80`/`443` only if setting up HTTPS with a domain. Otherwise keep port `8000` bound to `127.0.0.1` and access securely via SSH tunnel (`ssh -L 8000:127.0.0.1:8000 ubuntu@<VM_IP>`).

### Step 2: Install Docker on the VM
```bash
sudo apt update && sudo apt upgrade -y
curl -fsSL https://get.docker.com | sh
sudo usermod -aG docker $USER
# Log out and back in so docker group takes effect
```

*(If using a 1 GB RAM VM with Playwright, add 2 GB swap first:)*
```bash
sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile
sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
```

### Step 3: Deploy with Docker Compose
```bash
git clone <your-repo-url> ~/bookmyshow-monitor
cd ~/bookmyshow-monitor
cp .env.example .env
nano .env   # Fill in SECRET_KEY, DASHBOARD_PASSWORD, ntfy, and SMTP settings

# Ensure ./data is writable by the container user (UID 1000)
mkdir -p data && sudo chown -R 1000:1000 data

docker compose up -d --build
docker compose ps
docker compose logs -f
```

Because `docker-compose.yml` uses `restart: unless-stopped` and mounts `./data:/app/data`:
- Monitoring continues **24/7 even when your laptop is completely switched off**.
- All watches, screenings, notification dedup keys, check logs, and settings survive container restarts and rebuilds.
- Docker restarts the container automatically after a server reboot (ensure `sudo systemctl enable docker`).

### Step 4: Optional HTTPS Reverse Proxy
Use `docker/nginx.conf.example` with Certbot (`sudo certbot --nginx -d your.domain`) or Caddy, and set `COOKIE_SECURE=true` in `.env`.

### Free-Tier Restrictions & Honest Limitations
- **Uninterrupted uptime cannot be guaranteed** by any free-tier cloud provider. Oracle may reclaim idle Always Free VMs (low CPU/network utilization over 7 days) or restrict capacity in specific home regions.
- **Datacenter IP blocking:** Cloud VM IP addresses (including OCI) are frequently blocked more aggressively by Cloudflare/WAF than residential connections. If BookMyShow returns `HTTP 403 WAF_BLOCKED`, the dashboard shows the exact error rather than false availability.
- **Genuinely free alternatives if Oracle Cloud Always Free is unavailable:**
  - **GCP Always Free `e2-micro`** (us-west1/us-central1/us-east1, 1 GB RAM — requires card verification, very low RAM so use `FETCH_MODE=httpx` + swap).
  - **Self-hosted home device (Raspberry Pi / spare mini-PC / old Android phone via Termux)** — runs continuously at home with a residential IP (which often experiences fewer Cloudflare blocks than datacenter IPs) and minimal electricity cost.
  - Note: Free web-hosting PaaS tiers (like Render Free or Koyeb Free) **sleep after inactivity** and are therefore unsuitable for guaranteed 24/7 continuous background polling.

---

## Security Checklist
- [x] Change `SECRET_KEY` and `DASHBOARD_PASSWORD` in `.env` before deploying.
- [x] Never commit `.env` or `./data/` to Git.
- [x] Use a long, random private `NTFY_TOPIC` (or self-host ntfy with token auth).
- [x] Use an SMTP App Password (never your primary email password).
- [x] Keep port `8000` bound to `127.0.0.1` and use SSH tunnel or HTTPS reverse proxy (Nginx/Caddy).
- [x] Set `ENABLE_SIMULATOR=false` in production once testing is complete.
- [x] Never bypass CAPTCHAs or WAF blocks; keep polling intervals respectful (default 120s, minimum 30s).
