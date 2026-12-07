# How to run ApplyGuard (beginner guide)

Everything runs in Docker. You never need to start Python yourself for the demo.

## 0. One-time check

Open the **Terminal** app and go to the project:

```bash
cd "/Users/dhyanagni/Agnetic AI/Agnetic Final"
```

Docker Desktop must be running (whale icon in the menu bar). Your OpenAI key is already in `.env`.

## 1. Start it

```bash
docker compose up --build -d
```

Wait about 30 seconds, then check:

```bash
docker compose ps
```

Both lines (`agent` and `mock-ats`) should say **healthy**.

## 2. Open it

| Address | What it is |
|---|---|
| http://localhost:8000 | ApplyGuard (log in with `admin` / `applyguard`) |
| http://localhost:9000 | The fake job portals the agent applies to |

## 3. Apply to a job

1. On the ApplyGuard dashboard, paste a job URL into the box, for example `http://mock-ats:9000/posting/T04`.
   Use `mock-ats`, **not** `localhost`: the agent lives inside Docker and reaches the portal by that name.
2. Click **Start guarded application**. You land on the application page. Refresh it every few seconds.
3. The status changes to one of:
   - **needs_input**: the agent has a question. Type the answer and submit.
   - **awaiting_approval**: review every value (source, citation, screenshot), then click **Approve** or **Reject**.
   - **submitted**: done. See what the portal received at `http://localhost:9000/api/submissions/by_task/T04`.
4. Pages worth opening: `/memory` (saved answers) and the audit trace on each application page.

Limit: 10 applications per hour.

## 4. Useful commands

| Command | What it does |
|---|---|
| `docker compose ps` | Is it running and healthy? |
| `docker compose logs -f agent` | Watch the agent live (Ctrl+C to stop watching) |
| `docker compose restart agent` | Restart the agent (shows that pending approvals survive) |
| `docker compose down` | Stop everything, keep the data |
| `docker compose down -v` | Stop everything and **delete** all data and memory (fresh start) |
| `AGENT_PORT=8100 ATS_PORT=9100 docker compose up -d` | Use other ports if 8000/9000 are taken (job URLs inside the app stay `mock-ats:9000`) |

The dashboard also has a **Pause agent** button: while paused, no new application starts and nothing is submitted. Click **Resume** to continue.

## 5. Optional: try a real job posting (dry run)

`make real-dry-run`, then open http://localhost:8100 and paste a `job-boards.greenhouse.io` posting. It fills the real
form and stops at your approval; it never submits. Details: [REAL_SITES.md](REAL_SITES.md).

## 5b. Optional: use your own resume

Open **Import profile** in the top bar, upload your resume (and/or type your GitHub username), tick the facts that are
right, and download `profile.yaml`. Save it as `profile/profile.yaml` (gitignored) and start with
`PROFILE_PATH=profile/profile.yaml make real-dry-run`. Details: [PROFILE_IMPORT.md](PROFILE_IMPORT.md).

## 6. Optional: tests and evals (not needed for the demo)

```bash
make install       # once: Python deps + browser
make test          # 581 automated tests, about 30 seconds
make adversarial   # the 5 attacks, guardrails off vs on (needs `make mock` running in another terminal)
```

## If something goes wrong

| Problem | Fix |
|---|---|
| Page at localhost:8000 won't load | `docker compose ps`; if not healthy, `docker compose logs agent` |
| "rate limit" message | Wait, or `docker compose down -v && docker compose up -d` to reset |
| Agent says host not allowed | You typed `localhost:9000` in the job URL; use `mock-ats:9000` |
| `disk I/O error` in logs | Docker disk is full: `docker image prune -f`, then restart |
