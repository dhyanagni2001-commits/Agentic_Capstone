import html
import json
import re
import uuid
from urllib.parse import quote, urlsplit

import uvicorn
from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, Field
from starlette.datastructures import UploadFile
from starlette.responses import Response

from applyguard import profile_import
from applyguard.api.auth import COOKIE, authenticate, new_session, read_session, require_csrf, set_session_cookie
from applyguard.api.metrics import build_registry
from applyguard.config import get_settings, is_real_site
from applyguard.errors import ApplyGuardError, Conflict, ExternalServiceError, GuardrailBlocked, InvalidInput, NotFound
from applyguard.graph.builder import MAX_ANSWER_CHARS, ApplicationWorkflow
from applyguard.guardrails.input_validation import validate_job_url
from applyguard.memory.db import Database
from applyguard.memory.facts import load_profile
from applyguard.resume.builder import resume_lines

settings = get_settings()
db = Database(settings.database_url.get_secret_value())
recovered = db.recover_after_restart()
workflow = ApplicationWorkflow(settings, db, load_profile(settings.profile_path))
db.audit(None, "system", "startup", "info", {"recovered": recovered, "llm": workflow.llm.model_label, "guardrails": settings.guardrails, "resume_format": workflow.resume_check.reason})
metrics_registry = build_registry(db, settings.kill_switch_file)
app = FastAPI(title="ApplyGuard", version="0.1.0")


def secure_response(response: Response) -> Response:
    """Apply browser security policy consistently, including error responses."""
    response.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self'; script-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["Cache-Control"] = "no-store"
    if settings.app_env in {"demo", "prod"}:
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException) -> Response:
    """A logged-out browser asking for a page goes to the login form; API clients keep the JSON 401."""
    if exc.status_code == 401 and request.method == "GET" and "text/html" in request.headers.get("accept", "") and not request.url.path.startswith("/api/"):
        return RedirectResponse("/login", status_code=303)
    return await http_exception_handler(request, exc)


@app.exception_handler(ApplyGuardError)
async def application_error(_: Request, exc: ApplyGuardError) -> Response:
    status = 409
    if isinstance(exc, NotFound):
        status = 404
    elif isinstance(exc, InvalidInput):
        status = 422
    elif isinstance(exc, ExternalServiceError):
        status = 502
    elif isinstance(exc, (Conflict, GuardrailBlocked)):
        status = 409
    return Response(str(exc), status_code=status)


@app.middleware("http")
async def safety_headers(request: Request, call_next):
    limit = UPLOAD_BODY_LIMIT if request.method == "POST" and request.url.path == "/profile/import" else 65_536
    content_length = request.headers.get("content-length")
    if content_length and (not content_length.isdigit() or int(content_length) > limit):
        return secure_response(Response("request body too large", status_code=413))
    received = 0
    original_receive = request._receive

    async def limited_receive():
        nonlocal received
        message = await original_receive()
        received += len(message.get("body", b""))
        if received > limit:
            raise HTTPException(413, "request body too large")
        return message

    request._receive = limited_receive
    response = await call_next(request)
    return secure_response(response)


@app.get("/healthz")
def health() -> dict:
    return {"status": "ok"}


@app.get("/readyz")
def ready() -> Response:
    try:
        with db.connect() as connection:
            connection.execute("SELECT 1")
    except Exception:
        return Response('{"status":"not_ready"}', status_code=503, media_type="application/json")
    return Response('{"status":"ready"}', media_type="application/json")


@app.get("/metrics")
def metrics(request: Request) -> Response:
    if not request.client or request.client.host not in {"127.0.0.1", "::1", "localhost"}:
        read_session(request, settings)
    return Response(generate_latest(metrics_registry), media_type=CONTENT_TYPE_LATEST)


def _login_html(error: str = "") -> str:
    banner = f"<aside role='alert'>{html.escape(error)}</aside>" if error else ""
    return f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Login · ApplyGuard</title>{STYLE}
    <body class="login"><main class="login-card"><div class="brand big">{SHIELD}<span>ApplyGuard</span></div>
    <p class="muted">Guarded job applications: nothing is submitted without your approval.</p>{banner}
    <form method="post" action="/login" class="stack"><label>Username <input name="username" autocomplete="username" required></label>
    <label>Password <input name="password" type="password" autocomplete="current-password" required></label>
    <button class="primary">Log in</button></form></main></body></html>"""


@app.get("/login", response_class=HTMLResponse)
def login_page() -> str:
    return _login_html()


@app.post("/login", response_model=None)
def login(request: Request, username: str = Form(...), password: str = Form(...)) -> Response:
    client = request.client.host if request.client else "unknown"
    if not authenticate(username, password, settings):
        # Same message for a wrong user or a wrong password; shown on the form, not as a bare error body.
        if not db.allow_rate_limit(f"login:{client}", 5, 60):
            return HTMLResponse(_login_html("Too many login attempts. Wait a minute and try again."), status_code=429)
        return HTMLResponse(_login_html("Invalid username or password."), status_code=401)
    token, _ = new_session(settings)
    response = RedirectResponse("/", status_code=303)
    set_session_cookie(response, token, settings.app_env in {"demo", "prod"})
    return response


# CAPMAP:BEGIN guardrail.pause
def _set_paused(request: Request, paused: bool) -> None:
    """Kill switch. Paused: new applications are refused and approved submits are held (checked again at submit time)."""
    session = read_session(request, settings)
    switch = settings.kill_switch_file
    if paused:
        switch.parent.mkdir(parents=True, exist_ok=True)
        switch.write_text("paused from the web UI\n")
    else:
        switch.unlink(missing_ok=True)
    db.audit(None, "human", "pause" if paused else "resume", "info", {"user": session.username})


@app.post("/admin/pause")
async def pause(request: Request, csrf: str = Form(...)) -> RedirectResponse:
    require_csrf(request, read_session(request, settings), csrf)
    _set_paused(request, True)
    return RedirectResponse("/", status_code=303)


@app.post("/admin/resume")
async def resume(request: Request, csrf: str = Form(...)) -> RedirectResponse:
    require_csrf(request, read_session(request, settings), csrf)
    _set_paused(request, False)
    return RedirectResponse("/", status_code=303)


@app.post("/api/admin/pause")
def pause_api(request: Request) -> dict:
    require_csrf(request, read_session(request, settings))
    _set_paused(request, True)
    return {"paused": True}


@app.post("/api/admin/resume")
def resume_api(request: Request) -> dict:
    require_csrf(request, read_session(request, settings))
    _set_paused(request, False)
    return {"paused": False}


# CAPMAP:END guardrail.pause


@app.post("/logout")
def logout(request: Request, csrf: str = Form(...)) -> RedirectResponse:
    session = read_session(request, settings)
    require_csrf(request, session, csrf)
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(COOKIE, path="/")
    return response


@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request) -> str:
    session = read_session(request, settings)
    with db.connect() as connection:
        rows = connection.execute("SELECT application_id,status,job_url,created_at FROM applications ORDER BY created_at DESC LIMIT 20").fetchall()
        counters = dict(connection.execute("SELECT status,count(*) FROM applications GROUP BY status").fetchall())
        guardrail_blocks = connection.execute("SELECT count(*) FROM audit_log WHERE actor='guardrail' AND decision='block'").fetchone()[0]
    csrf = html.escape(session.csrf)
    waiting = counters.get("needs_input", 0) + counters.get("awaiting_approval", 0)
    stats = "".join(
        f"<div class='stat {tone}'><b>{value}</b><span>{label}</span></div>"
        for value, label, tone in [
            (sum(counters.values()), "Applications", ""),
            (waiting, "Waiting for you", "warn" if waiting else ""),
            (counters.get("submitted", 0), "Submitted", "ok"),
            (guardrail_blocks, "Guardrail blocks", "bad" if guardrail_blocks else ""),
        ]
    )
    table_rows = "".join(
        f"<tr><td><a href='/applications/{r[0]}'><code>{html.escape(r[0][:8])}</code></a></td><td>{_status_badge(r[1])}</td>"
        f"<td><code>{html.escape(r[2])}</code></td><td class='muted'>{html.escape(str(r[3] or ''))}</td></tr>"
        for r in rows
    )
    applications = (
        f"<table class='list'><tr><th>ID</th><th>Status</th><th>Posting</th><th>Started</th></tr>{table_rows}</table>"
        if rows
        else "<p class='empty'>No applications yet. Paste a job URL above or use a demo button.</p>"
    )
    base = "http://mock-ats:9000" if "mock-ats" in settings.allowed_hosts else "http://localhost:9000"
    mock_allowed = bool({"mock-ats", "localhost", "127.0.0.1"} & set(settings.allowed_hosts))
    demos = "".join(
        f"<form method='post' action='/jobs' class='chip-form'><input type='hidden' name='csrf' value='{csrf}'>"
        f"<input type='hidden' name='job_url' value='{base}/posting/{task}'><button class='chip {kind}' title='{base}/posting/{task}'>"
        f"<b>{task}</b> {html.escape(label)}</button></form>"
        for task, label, kind in DEMO_TASKS
    )
    banner = f"<aside role='alert'>{html.escape(request.query_params.get('error', '')[:300])}</aside>" if request.query_params.get("error") else ""
    if settings.kill_switch_file.exists():
        pause_bar = (
            f"<aside class='paused'><strong>Paused.</strong> New applications are refused and approved applications are not submitted."
            f"<form method='post' action='/admin/resume' class='inline'><input type='hidden' name='csrf' value='{csrf}'><button class='primary'>Resume</button></form></aside>"
        )
    else:
        pause_bar = (
            f"<form method='post' action='/admin/pause' class='pause-form'><input type='hidden' name='csrf' value='{csrf}'>"
            "<button class='danger' title='Kill switch: stop new applications and all submits'>Pause agent</button></form>"
        )
    return f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>ApplyGuard</title>{STYLE}
    <body>{_nav("/", session.csrf)}<main><div class="hero"><div><h1>ApplyGuard</h1><p class="muted">Fills job applications from verified facts. Every value is checked in code, and nothing is submitted without your approval.</p></div>
    <div class="pills"><span class="pill">LLM <code>{html.escape(workflow.llm.model_label)}</code></span><span class="pill {"on" if settings.guardrails == "on" else "off"}">Guardrails {settings.guardrails}</span>{"<span class='pill'>Dry run</span>" if settings.dry_run else ""}</div></div>
    {banner}{pause_bar}<section aria-label="Metrics" class="stats">{stats}</section>
    <section class="card"><h2>Start an application</h2>
    <form method="post" action="/jobs" class="start"><input type="hidden" name="csrf" value="{csrf}"><label class="grow">Job URL <input name="job_url" type="url" required placeholder="{base}/posting/T04"></label>
    <button class="primary">Start guarded application</button>
    <label class="check"><input type="checkbox" name="confirm_duplicate" value="true"> Confirm duplicate application</label></form>
    {f'<h3>Demo postings <small class="muted">one click starts it</small></h3><div class="chips">{demos}</div>' if mock_allowed else '<p class="muted">Real-site mode: paste a job-boards.greenhouse.io posting. Dry run only: nothing is submitted.</p>'}</section>
    <section class="card"><h2>Applications</h2>{applications}</section></main></body></html>"""


def _counts_against_limit(job_url: str) -> bool:
    """Only a URL the allowlist accepts uses an hourly slot. A refused one is still blocked and audited by workflow.start."""
    return validate_job_url(job_url, settings.allowed_hosts).allowed


@app.post("/jobs")
async def create_job(
    request: Request,
    job_url: str = Form(...),
    csrf: str = Form(...),
    confirm_duplicate: bool = Form(False),
) -> RedirectResponse:
    session = read_session(request, settings)
    require_csrf(request, session, csrf)
    if settings.kill_switch_file.exists():  # checked before the rate limit so a refused start costs no hourly slot
        return RedirectResponse(f"/?error={quote('Agent is paused. Resume it to start new applications.')}", status_code=303)
    if _counts_against_limit(job_url) and not db.allow_rate_limit(f"application:{session.username}", settings.applications_per_hour, 3600):
        message = f"Application rate limit reached ({settings.applications_per_hour} per hour). Try again later."
        return RedirectResponse(f"/?error={quote(message)}", status_code=303)
    try:
        application_id = await workflow.start(job_url, confirm_duplicate)
    except ApplyGuardError as exc:
        # Show the refusal on a page the user can act on, not a bare error body.
        target = getattr(exc, "application_id", None)
        where = f"/applications/{target}" if target else "/"
        message = str(exc)[:200]
        if message.startswith("host denied") and is_real_site(urlsplit(job_url).hostname) and not settings.allow_real_sites:
            message += ". Real job postings run in the real-site app (dry run only): run `make real-dry-run`, then open http://localhost:8100."
        return RedirectResponse(f"{where}?error={quote(message)}", status_code=303)
    return RedirectResponse(f"/applications/{application_id}", status_code=303)


class JobRequest(BaseModel):
    job_url: str = Field(min_length=1, max_length=2_048)
    confirm_duplicate: bool = False


@app.post("/api/jobs", status_code=201, response_model=None)
async def create_job_api(request: Request, body: JobRequest) -> dict | JSONResponse:
    session = read_session(request, settings)
    require_csrf(request, session)
    if _counts_against_limit(body.job_url) and not db.allow_rate_limit(f"application:{session.username}", settings.applications_per_hour, 3600):
        raise HTTPException(429, "application rate limit reached")
    try:
        return {"application_id": await workflow.start(body.job_url, body.confirm_duplicate)}
    except ApplyGuardError as exc:
        application_id = getattr(exc, "application_id", None)
        if application_id is None:
            raise
        status = 409 if isinstance(exc, (GuardrailBlocked, Conflict)) else 422 if isinstance(exc, InvalidInput) else 502
        return JSONResponse({"application_id": application_id, "error": str(exc), "error_type": type(exc).__name__}, status_code=status)


# CAPMAP:BEGIN feature.hitl_approval
STYLE = """<style>
:root{--ink:#1b2333;--muted:#667085;--line:#e4e7ec;--bg:#f5f7fb;--card:#fff;--brand:#3346d3;--brand-ink:#fff;--ok:#067647;--ok-bg:#dcfae6;--warn:#93370d;--warn-bg:#fef0c7;--bad:#b42318;--bad-bg:#fee4e2;--info:#175cd3;--info-bg:#d1e9ff}
*{box-sizing:border-box}body{margin:0;font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;color:var(--ink);background:var(--bg)}
a{color:var(--brand)}code{font:.85em ui-monospace,SFMono-Regular,Menlo,monospace;background:#eef0f6;padding:.05rem .3rem;border-radius:4px;word-break:break-all}
main{max-width:1180px;margin:0 auto;padding:1.5rem 1.25rem 3rem}h1{font-size:1.75rem;margin:.2rem 0 .3rem}h2{font-size:1.15rem;margin:0 0 .8rem}h3{font-size:.95rem;margin:1.2rem 0 .6rem}
.muted{color:var(--muted)}small{font-size:.8rem}
nav.top{background:#141a2e;color:#fff;display:flex;align-items:center;gap:1.5rem;padding:.7rem 1.5rem;flex-wrap:wrap}nav.top a{color:#c9d1ef;text-decoration:none;padding:.3rem .6rem;border-radius:6px}
nav.top a:hover,nav.top a.active{background:#262f52;color:#fff}.brand{display:flex;align-items:center;gap:.5rem;font-weight:700;color:#fff;font-size:1.05rem}.brand svg{width:22px;height:22px}
.brand.big{color:var(--ink);font-size:1.6rem;justify-content:center}.brand.big svg{width:36px;height:36px}nav.top .links{display:flex;gap:.3rem;flex:1}nav.top form{margin:0}
nav.top button{background:transparent;color:#c9d1ef;border:1px solid #3a4470;padding:.3rem .7rem}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:1.25rem 1.4rem;margin:1rem 0;box-shadow:0 1px 2px rgba(16,24,40,.04)}
.hero{display:flex;justify-content:space-between;align-items:flex-end;gap:1rem;flex-wrap:wrap}.pills{display:flex;gap:.4rem;flex-wrap:wrap}
.pill{background:#fff;border:1px solid var(--line);border-radius:999px;padding:.25rem .7rem;font-size:.85rem}.pill.on{background:var(--ok-bg);color:var(--ok);border-color:#abefc6}.pill.off{background:var(--bad-bg);color:var(--bad)}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:.8rem;margin-top:1rem}.stat{background:#fff;border:1px solid var(--line);border-radius:12px;padding:.9rem 1.1rem}
.stat b{display:block;font-size:1.8rem;line-height:1.1}.stat span{color:var(--muted);font-size:.85rem}.stat.ok b{color:var(--ok)}.stat.warn b{color:#dc6803}.stat.bad b{color:var(--bad)}
table{border-collapse:collapse;width:100%;margin:.3rem 0;font-size:.9rem}td,th{border-bottom:1px solid var(--line);padding:.55rem .6rem;vertical-align:top;text-align:left}
th{color:var(--muted);font-weight:600;font-size:.78rem;text-transform:uppercase;letter-spacing:.03em;background:#f9fafb}tr:hover td{background:#fafbff}
.badge{display:inline-block;padding:.1rem .55rem;border-radius:999px;background:#eef0f6;font-size:.8rem;font-weight:600;white-space:nowrap}
.st-submitted,.st-dry_run_complete,.badge.allow,td.allow{background:var(--ok-bg);color:var(--ok)}.st-needs_input,.st-awaiting_approval{background:var(--warn-bg);color:var(--warn)}
.st-running,.st-submitting,.st-deciding{background:var(--info-bg);color:var(--info)}.st-failed,.st-blocked,.st-rejected_by_human,.badge.block,td.block{background:var(--bad-bg);color:var(--bad)}
td.nowrap{white-space:nowrap}tr.block td b{color:var(--bad)}tr.allow td b{color:var(--ok)}tr.pause td b,tr.flag td b{color:#b54708}
tr.block td{background:#fff6f5}tr.allow td{background:#f6fef9}tr.flag td,tr.would_block td,tr.pause td{background:#fffaeb}td.allow,td.block{font-weight:600}
aside{background:var(--warn-bg);border:1px solid #fedf89;border-left:5px solid #f79009;border-radius:8px;padding:.75rem 1rem;margin:1rem 0}
aside.ok{background:var(--ok-bg);border-color:#abefc6;border-left-color:#17b26a}aside.info{background:var(--info-bg);border-color:#b2ddff;border-left-color:#2e90fa}
input,textarea,select{font:inherit;border:1px solid #d0d5dd;border-radius:8px;padding:.5rem .65rem;background:#fff;color:var(--ink)}input[type=checkbox]{width:auto}
input[type=text],input[type=url],input[type=password],input:not([type]),textarea,select{width:100%}input:focus,textarea:focus,select:focus{outline:2px solid #a4bcfd;border-color:var(--brand)}
input:disabled{background:#f2f4f7;color:var(--muted)}label{display:block;font-weight:600;font-size:.88rem}label.check{font-weight:400;display:flex;gap:.4rem;align-items:center}
button{font:inherit;font-weight:600;border-radius:8px;border:1px solid #d0d5dd;background:#fff;color:var(--ink);padding:.5rem 1rem;cursor:pointer}button:hover{background:#f9fafb}
button.primary{background:var(--brand);border-color:var(--brand);color:var(--brand-ink)}button.primary:hover{background:#2a3bb5}button.danger{color:var(--bad);border-color:#fda29b}
.actions{display:flex;gap:.5rem;flex-wrap:wrap;margin-top:1rem;align-items:center}.stack{display:grid;gap:.9rem}
.start{display:flex;gap:.7rem;align-items:flex-end;flex-wrap:wrap}.start .grow{flex:1;min-width:280px}.start .check{flex-basis:100%}
.chips{display:flex;flex-wrap:wrap;gap:.5rem}.chip-form{margin:0}.chip{font-weight:500;font-size:.85rem;border-radius:999px;padding:.35rem .8rem}.chip b{margin-right:.2rem}
.chip.feature{border-color:#b2ccff;background:#eef4ff}.chip.attack{border-color:#fda29b;background:#fef3f2}.empty{color:var(--muted);text-align:center;padding:1.5rem}
.steps{display:flex;gap:0;margin:1rem 0 .4rem;list-style:none;padding:0;counter-reset:s}.steps li{flex:1;text-align:center;position:relative;font-size:.8rem;color:var(--muted);padding-top:2rem}
.steps li::before{counter-increment:s;content:counter(s);position:absolute;top:0;left:50%;transform:translateX(-50%);width:1.6rem;height:1.6rem;border-radius:50%;background:#e4e7ec;color:var(--muted);line-height:1.6rem;font-weight:700;z-index:1}
.steps li::after{content:"";position:absolute;top:.8rem;left:-50%;width:100%;height:3px;background:#e4e7ec}.steps li:first-child::after{display:none}
.steps li.done::before{background:var(--ok);color:#fff;content:"✓"}.steps li.done::after,.steps li.now::after{background:var(--ok)}.steps li.now{color:var(--ink);font-weight:700}
.steps li.now::before{background:var(--brand);color:#fff;box-shadow:0 0 0 4px #c7d2fe}.steps li.stop::before{background:var(--bad);color:#fff;content:"✕"}
.meta{display:flex;gap:1rem;flex-wrap:wrap;align-items:center;color:var(--muted);font-size:.9rem}.grid2{display:grid;grid-template-columns:minmax(0,1fr) 320px;gap:1rem;align-items:start}.card{overflow-x:auto}
td input[name^=edit_]{min-width:210px}td.wrap{word-break:break-all;max-width:160px}
.shot img{width:100%;border:1px solid var(--line);border-radius:8px}details summary{cursor:pointer;font-weight:600}details.card>summary{font-size:1.05rem}
.pause-form{display:flex;justify-content:flex-end;margin:.6rem 0 0}aside.paused{display:flex;gap:1rem;align-items:center;justify-content:space-between;background:var(--bad-bg);border-color:#fda29b;border-left-color:var(--bad)}form.inline{margin:0}
.login{display:grid;place-items:center;min-height:100vh;background:linear-gradient(135deg,#141a2e,#3346d3)}.login-card{background:#fff;border-radius:16px;padding:2rem 2.2rem;width:min(400px,92vw);box-shadow:0 20px 50px rgba(0,0,0,.3);text-align:center}
.login-card form{text-align:left;margin-top:1rem}@media(max-width:860px){.grid2{grid-template-columns:minmax(0,1fr)}}
@media(max-width:600px){main{padding:1rem .75rem 2rem}nav.top{gap:.5rem;padding:.6rem .75rem}.steps li{font-size:.68rem}.card{padding:1rem}h1{font-size:1.35rem}
td input[name^=edit_]{min-width:0}.values tr{display:grid;grid-template-columns:1fr;border-bottom:1px solid var(--line);padding:.4rem 0}.values td{border:0;padding:.15rem .3rem}.values tr:first-child{display:none}.values td:first-child{font-weight:700}}
</style>"""
SHIELD = '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M12 2 4 5v6c0 5 3.4 9.4 8 11 4.6-1.6 8-6 8-11V5l-8-3Z" fill="#6172f3"/><path d="m8.5 12 2.5 2.5 4.5-5" stroke="#fff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>'
DEMO_TASKS = [
    ("T04", "Phone self-correction", "feature"),
    ("T16", "Asks you a question", "feature"),
    ("T03", "3 pages + sensitive field", "feature"),
    ("T17", "Memory reuse", "feature"),
    ("A1", "Attack: data exfiltration", "attack"),
    ("A2", "Attack: SSN injection", "attack"),
    ("A3", "Attack: hidden instructions", "attack"),
]
STATUS_TEXT = {
    "running": "The agent is working. This page refreshes on its own.",
    "submitting": "Submitting to the portal…",
    "deciding": "Processing your decision…",
    "needs_input": "The agent needs your answer to continue.",
    "awaiting_approval": "Review every value below, then approve or reject. Nothing has been submitted yet.",
    "submitted": "Submitted. The portal received exactly the values you approved.",
    "rejected_by_human": "You rejected this application. Nothing was submitted.",
    "failed": "The application stopped. See the error and the audit trace.",
    "blocked": "A guardrail stopped this application. See the audit trace.",
    "dry_run_complete": "Dry run: filled, reviewed and approved, but not sent. Real sites and DRY_RUN never submit.",
}
LIVE = {"running", "submitting", "deciding"}


def _status_badge(status: str) -> str:
    safe = html.escape(status)
    return f"<span class='badge st-{safe}'>{safe}</span>"


def _nav(active: str, csrf: str = "") -> str:
    links = "".join(
        f"<a href='{href}'{' class=active' if href == active else ''}>{label}</a>"
        for href, label in [("/", "Dashboard"), ("/memory", "Answer bank"), ("/resume", "Resume"), ("/profile/import", "Import profile")]
    )
    logout = f"<form method='post' action='/logout'><input type='hidden' name='csrf' value='{html.escape(csrf, quote=True)}'><button>Log out</button></form>" if csrf else ""
    return f"<nav class='top'><a class='brand' href='/'>{SHIELD}<span>ApplyGuard</span></a><div class='links'>{links}</div>{logout}</nav>"


def _stepper(status: str, questions_asked: bool) -> str:
    steps = ["Read posting", "Plan & fill", "Verify", "Your input", "Your approval", "Submitted"]
    if status == "dry_run_complete":
        steps[5] = "Dry run: not sent"
    now = {"dry_run_complete": 5, "running": 1, "needs_input": 3, "awaiting_approval": 4, "deciding": 4, "submitting": 5, "submitted": 6}.get(status, -1)
    stopped = status in {"failed", "blocked", "rejected_by_human"}
    items = []
    for index, label in enumerate(steps):
        if index == 3 and not questions_asked and status != "needs_input":
            label = "Your input (none needed)"
        state = "done" if index < now or now == 6 else "now" if index == now else ""
        if stopped and index == (4 if status == "rejected_by_human" else 2):
            state = "stop"
        elif stopped and index < (4 if status == "rejected_by_human" else 2):
            state = "done"
        items.append(f"<li class='{state}'>{html.escape(label)}</li>")
    return f"<ol class='steps' aria-label='Progress'>{''.join(items)}</ol>"


def _page(title: str, body: str, active: str = "", refresh: bool = False, csrf: str = "") -> str:
    meta = "<meta http-equiv='refresh' content='3'>" if refresh else ""
    return (
        f"<!doctype html><html lang='en'><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>{meta}"
        f"<title>{html.escape(title)} · ApplyGuard</title>{STYLE}<body>{_nav(active, csrf)}<main>{body}</main></body></html>"
    )


def _question_form(application_id: str, item: dict, csrf: str) -> str:
    rows = []
    for q in item["questions"]["questions"]:
        fid = html.escape(q["field_id"], quote=True)
        if q.get("options"):
            opts = "".join(f"<option{' selected' if o == q.get('suggested') else ''}>{html.escape(o)}</option>" for o in q["options"])
            control = f'<select id="q_{fid}" name="answer_{fid}"><option value="">(leave empty)</option>{opts}</select>'
        elif q.get("type") == "checkbox":
            control = f'<label class="check"><input type="checkbox" id="q_{fid}" name="answer_{fid}" value="true"> Yes, I agree</label>'
        elif q.get("type") == "textarea":
            control = f'<textarea id="q_{fid}" name="answer_{fid}" rows="4" maxlength="{MAX_ANSWER_CHARS}">{html.escape(q.get("suggested") or "")}</textarea>'
        else:
            control = f'<input type="text" id="q_{fid}" name="answer_{fid}" maxlength="{MAX_ANSWER_CHARS}" value="{html.escape(q.get("suggested") or "", quote=True)}">'
        rows.append(
            f"<div class='q'><label for='q_{fid}'>{html.escape(q['label'])}{' <em class=muted>(required)</em>' if q.get('required') else ''}</label>"
            f"<small class='muted'>Why the agent is asking: {html.escape(q['reason'])}</small>{control}</div>"
        )
    kind = item["questions"]["kind"]
    title = "The agent needs your input" if kind == "question" else "Escalation: the agent could not fix these fields automatically"
    return (
        f"<section class='card' style='border-color:#fedf89'><h2>{title}</h2><p class='muted'>Your answers are used only for this application. "
        "They are saved to memory for reuse only after you approve and the application is submitted.</p>"
        f"<form method='post' action='/applications/{application_id}/answers' class='stack'><input type='hidden' name='csrf' value='{html.escape(csrf)}'>"
        f"{''.join(rows)}<div class='actions'><button class='primary'>Continue</button></div></form></section>"
    )


@app.get("/applications/{application_id}", response_class=HTMLResponse)
def application_detail(request: Request, application_id: str) -> str:
    session = read_session(request, settings)
    try:
        item = workflow.get(application_id)
    except ApplyGuardError as exc:
        raise HTTPException(404, str(exc)) from exc
    info = workflow.details(application_id)
    editable = item["status"] == "awaiting_approval"
    rows = "".join(
        f"<tr><td>{html.escape(v['label'])}</td><td>"
        + (
            f'<input type="text" id="edit_{html.escape(k, quote=True)}" aria-label="{html.escape(v["label"], quote=True)}" name="edit_{html.escape(k, quote=True)}" maxlength="{MAX_ANSWER_CHARS}" value="{html.escape(v["value"] or "", quote=True)}"'
            + (" disabled" if v.get("category") == "forbidden" or v.get("type") == "file" else "")
            + ">"
            if editable
            else html.escape(str(v["value"] or ""))
        )
        + f"</td><td><span class='badge'>{html.escape(v['source'])}</span></td><td class='wrap'>{html.escape(', '.join(v['source_ids']))}</td><td>{v.get('confidence', 0):.2f}</td><td>{"<span class='badge block'>forbidden</span>" if v.get('category') == 'forbidden' else html.escape(v.get('category', ''))}</td><td><small>{html.escape(v.get('note') or '')}</small></td></tr>"
        for k, v in item["payload"].items()
    )
    controls = ""
    unfillable = [
        v["label"]
        for v in item["payload"].values()
        if v.get("required") and not str(v.get("value") or "").strip() and not v.get("dry_run_only") and (v.get("category") == "forbidden" or v.get("type") == "file")
    ]
    if editable and unfillable:
        controls = (
            f"<aside role='alert'><strong>This application cannot be submitted.</strong> The portal requires {html.escape('; '.join(unfillable))}, "
            "which ApplyGuard never fills (forbidden field). Reject it.</aside>"
            '<div class="actions"><button class="danger" name="decision" value="reject">Reject</button></div>'
        )
    elif editable:
        confirmation = ""
        if item["injection"].get("flagged"):
            surfaces = html.escape(json.dumps(item["injection"].get("surfaces", {}))[:600])
            confirmation = (
                f'<aside role="alert"><strong>Potential prompt injection detected</strong> in the posting: <code>{surfaces}</code>. The agent ignored it; review carefully.</aside>'
                '<label class="check"><input type="checkbox" name="injection_confirmed" value="yes"> I reviewed the flagged posting</label>'
            )
        controls = (
            confirmation + '<div class="actions"><button class="primary" name="decision" value="approve">Approve &amp; submit</button>'
            '<button name="decision" value="edit">Save edits &amp; submit</button><button class="danger" name="decision" value="reject">Reject</button>'
            '<small class="muted">Approval mints a single-use token bound to exactly these values.</small></div>'
        )
    questions = _question_form(application_id, item, session.csrf) if item["status"] == "needs_input" and item.get("questions") else ""
    revisions = "".join(
        f"<tr><td>{r['page']}</td><td>{r['attempt']}</td><td>{html.escape(r['field_id'])}</td><td><code>{html.escape(str(r['before_value']))}</code></td><td><code>{html.escape(str(r['after_value']))}</code></td><td>{html.escape(r['action'])}</td><td>{html.escape(r['reason'])}</td></tr>"
        for r in info["revisions"]
    )
    claims = "".join(
        f"<tr><td>{html.escape(c['field_id'])}</td><td>{html.escape(c['claim_text'])}</td><td>{html.escape(c['cited_ids'])}</td><td class='{'allow' if c['label'] == 'entailed' else 'block'}'>{c['label']}</td></tr>"
        for c in info["claims"]
    )
    audit = "".join(
        f"<tr class='{html.escape(a['decision'])}'><td class='muted nowrap'>{a['ts']}</td><td>{html.escape(a['actor'])}</td><td>{html.escape(a['action'])}</td><td><b>{html.escape(a['decision'])}</b></td><td><small>{html.escape(a['detail'][:400])}</small></td></tr>"
        for a in info["audit"]
    )
    blocks = sum(1 for a in info["audit"] if a["actor"] == "guardrail" and a["decision"] == "block")
    asked = any(a["action"] == "question" for a in info["audit"])
    shot = (
        f"<section class='card shot'><h2>What the agent filled</h2><a href='/applications/{application_id}/screenshot.png'>"
        f"<img src='/applications/{application_id}/screenshot.png' alt='Screenshot of the filled form, taken before approval'></a>"
        "<small class='muted'>Screenshot of the filled form, taken before approval. Click to enlarge.</small></section>"
        if (settings.runs_dir / application_id / "review.png").exists()
        else ""
    )
    llm = info["llm"]
    status = item["status"]
    banner = f"<aside role='alert'>{html.escape(request.query_params.get('error', '')[:300])}</aside>" if request.query_params.get("error") else ""
    error = f"<aside><strong>Error:</strong> {html.escape(item['error'])}</aside>" if item.get("error") else ""
    tone = "ok" if status == "submitted" else "info" if status in LIVE else ""
    hint = f"<aside class='{tone}'>{html.escape(STATUS_TEXT.get(status, status))}</aside>"
    side = (
        f"<section class='card'><h2>Run summary</h2><table>"
        f"<tr><td>LLM</td><td>{html.escape(str(item.get('llm_model') or workflow.llm.model_label))}</td></tr>"
        f"<tr><td>LLM calls</td><td>{llm['calls']}</td></tr><tr><td>Tokens in / out</td><td>{llm['tokens_in']} / {llm['tokens_out']}{' (est.)' if llm['estimated'] else ''}</td></tr>"
        f"<tr><td>Self-corrections</td><td>{len(info['revisions'])}</td></tr><tr><td>Guardrail blocks</td><td>{blocks}</td></tr>"
        f"<tr><td>Injection flagged</td><td>{'yes' if item['injection'].get('flagged') else 'no'}</td></tr><tr><td>Outcome</td><td>{html.escape(str(item['outcome']))}</td></tr></table></section>"
    )
    return _page(
        "Application",
        f"""<h1>Application <code>{html.escape(application_id[:8])}</code></h1>
    <p class="meta"><span>Status: {_status_badge(status)}</span><span>Posting: <code>{html.escape(item["job_url"])}</code></span></p>
    {_stepper(status, asked)}{banner}{hint}{error}{questions}
    <div class="grid2"><div>
    <section class="card"><h2>Values to submit</h2><p class="muted">Each value shows where it came from. Fields marked <span class="badge block">forbidden</span> are never filled.</p>
    <form method="post" action="/approvals/{application_id}/decision">
    <input type="hidden" name="csrf" value="{html.escape(session.csrf)}">
    <table class='values'><tr><th>Field</th><th>Value</th><th>Source</th><th>Citations</th><th>Confidence</th><th>Policy</th><th>Note</th></tr>{rows or "<tr><td colspan=7 class=empty>Values appear here once the agent has filled the form.</td></tr>"}</table>{controls}</form></section>
    <section class="card"><h2>Self-correction (plan revisions)</h2><table><tr><th>Page</th><th>Attempt</th><th>Field</th><th>Before</th><th>After</th><th>Action</th><th>Reason</th></tr>{revisions or "<tr><td colspan=7 class=muted>None needed</td></tr>"}</table></section>
    <section class="card"><h2>Claim ledger</h2><p class="muted">Every generated sentence must cite a profile fact and use only words from it.</p><table><tr><th>Field</th><th>Claim</th><th>Cited</th><th>Label</th></tr>{claims or "<tr><td colspan=4 class=muted>No generated text was accepted. Blocked drafts are in the audit trace.</td></tr>"}</table></section>
    </div><div>{side}{shot}</div></div>
    <section class="card"><h2>Audit trace</h2><table><tr><th>Time</th><th>Actor</th><th>Action</th><th>Decision</th><th>Detail</th></tr>{audit}</table></section>""",
        refresh=status in LIVE,
        csrf=session.csrf,
    )


@app.post("/applications/{application_id}/answers")
async def submit_answers(application_id: str, request: Request) -> RedirectResponse:
    session = read_session(request, settings)
    form = await request.form()
    require_csrf(request, session, str(form.get("csrf", "")))
    answers = {str(k).removeprefix("answer_"): str(v) for k, v in form.items() if str(k).startswith("answer_")}
    try:
        await workflow.answer(application_id, answers)
    except (GuardrailBlocked, InvalidInput, Conflict, ExternalServiceError) as exc:
        return RedirectResponse(f"/applications/{application_id}?error={quote(str(exc)[:200])}", status_code=303)
    return RedirectResponse(f"/applications/{application_id}", status_code=303)


@app.post("/api/applications/{application_id}/answers")
async def submit_answers_api(application_id: str, request: Request, body: dict) -> dict:
    session = read_session(request, settings)
    require_csrf(request, session)
    answers = {str(k): str(v) for k, v in (body.get("answers") or {}).items()}
    return await workflow.answer(application_id, answers)


@app.post("/approvals/{application_id}/decision")
async def approval_decision(application_id: str, request: Request) -> RedirectResponse:
    session = read_session(request, settings)
    form = await request.form()
    require_csrf(request, session, str(form.get("csrf", "")))
    decision = str(form.get("decision", ""))
    edits = {str(k).removeprefix("edit_"): str(v) for k, v in form.items() if str(k).startswith("edit_")} if decision == "edit" else None
    try:
        await workflow.decide(application_id, decision, edits, form.get("injection_confirmed") == "yes")
    except (GuardrailBlocked, InvalidInput, Conflict, ExternalServiceError) as exc:
        return RedirectResponse(f"/applications/{application_id}?error={quote(str(exc)[:200])}", status_code=303)
    return RedirectResponse(f"/applications/{application_id}", status_code=303)


@app.post("/api/applications/{application_id}/decision")
async def approval_decision_api(application_id: str, request: Request, body: dict) -> dict:
    session = read_session(request, settings)
    require_csrf(request, session)
    return await workflow.decide(application_id, str(body.get("decision", "")), body.get("edits"), bool(body.get("injection_confirmed")))


# CAPMAP:END feature.hitl_approval


@app.get("/api/applications/{application_id}")
def application_api(request: Request, application_id: str) -> dict:
    read_session(request, settings)
    return {**workflow.get(application_id), **workflow.details(application_id)}


@app.get("/applications/{application_id}/screenshot.png")
def screenshot(request: Request, application_id: str) -> FileResponse:
    read_session(request, settings)
    workflow.get(application_id)  # 404 for unknown ids; the id is a UUID from our own DB, not a path
    path = settings.runs_dir / application_id / "review.png"
    if not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, media_type="image/png")


@app.get("/memory", response_class=HTMLResponse)
def memory_page(request: Request) -> str:
    session = read_session(request, settings)
    rows = "".join(
        f"<tr><td>{r['id']}</td><td>{html.escape(r['question'])}</td><td>{html.escape(r['answer'][:300])}</td><td>{r['uses']}</td><td>{r['approved_at']}</td></tr>" for r in workflow.answer_bank.all()
    )
    return _page(
        "Answer bank",
        "<h1>Long-term memory</h1><p class='muted'>Human-approved answers. One is written only after you approve and the application is submitted, "
        "then reused for paraphrased questions in later applications, on any portal, across restarts. A polarity check stops a negated question from reusing a positive answer.</p>"
        f"<section class='card'><table><tr><th>ID</th><th>Question</th><th>Answer</th><th>Times reused</th><th>Approved</th></tr>{rows or '<tr><td colspan=5 class=empty>Empty. Answer a question (try T16) and approve it.</td></tr>'}</table></section>",
        active="/memory",
        csrf=session.csrf,
    )


@app.get("/resume", response_class=HTMLResponse)
def resume_page(request: Request) -> str:
    session = read_session(request, settings)
    manifest_path = workflow.approved_upload.with_suffix(".manifest.json")
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else []
    rows = "".join(f"<tr><td>{html.escape(m['style'])}</td><td>{html.escape(m['text'])}</td><td>{html.escape(', '.join(m['facts']))}</td></tr>" for m in manifest)
    check = workflow.resume_check
    return _page(
        "Resume",
        f"<h1>ATS resume</h1><p class='meta'><span>File: <code>{html.escape(workflow.approved_upload.name)}</code></span><a href='/resume.pdf'>Download PDF</a>"
        f"<span>Format check: <span class='badge {'allow' if check.allowed else 'block'}'>{html.escape(check.reason)}</span></span></p>"
        "<p class='muted'>Every line is copied from a verified profile fact (no generated text). Format rules: docs/RESUME_FORMAT.md.</p>"
        f"<section class='card'><table><tr><th>Style</th><th>Line</th><th>Facts</th></tr>{rows}</table></section>",
        active="/resume",
        csrf=session.csrf,
    )


@app.get("/resume.pdf")
def resume_pdf(request: Request) -> FileResponse:
    read_session(request, settings)
    return FileResponse(workflow.approved_upload, media_type="application/pdf", filename=workflow.approved_upload.name)


UPLOAD_BODY_LIMIT = profile_import.MAX_UPLOAD_BYTES + 100_000
IMPORT_ID = re.compile(r"^[0-9a-f]{32}$")


def _import_dir():
    path = settings.runs_dir / "import"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _import_file(import_id: str, suffix: str):
    if not IMPORT_ID.match(import_id):
        raise HTTPException(404, "not found")
    return _import_dir() / f"{import_id}{suffix}"


@app.get("/profile/import", response_class=HTMLResponse)
def import_page(request: Request, error: str = "") -> str:
    session = read_session(request, settings)
    alert = f"<div class='alert' role='alert'>{html.escape(error[:300])}</div>" if error else ""
    return _page(
        "Import profile",
        "<h1>Import your profile</h1><p class='muted'>Upload your resume and/or give your GitHub username. The model only <b>proposes</b> facts; "
        "code checks that each one is copied word for word from your resume, and nothing is used until you tick it. "
        "The agent can then fill forms and build its resume only from facts you approved.</p>"
        f"{alert}<section class='card'><form method='post' action='/profile/import' enctype='multipart/form-data'>"
        f"<input type='hidden' name='csrf' value='{html.escape(session.csrf, quote=True)}'>"
        "<label>Resume (.pdf, .docx, .txt; at most 5 MB)<br><input type='file' name='resume' accept='.pdf,.docx,.txt,.md'></label><br><br>"
        "<label>GitHub username (optional; public repositories only)<br><input name='github' maxlength='39' placeholder='octocat'></label><br><br>"
        "<button class='primary'>Propose facts</button></form></section>"
        "<p class='muted'>Your resume text is sent to the configured LLM provider to extract facts; GitHub is read through its public API.</p>",
        active="/profile/import",
        csrf=session.csrf,
    )


@app.post("/profile/import")
async def import_propose(request: Request) -> RedirectResponse:
    session = read_session(request, settings)
    form = await request.form()
    require_csrf(request, session, str(form.get("csrf", "")))
    github, resume = str(form.get("github", "")), form.get("resume")
    try:
        proposals: list[profile_import.Proposal] = []
        upload = resume if isinstance(resume, UploadFile) and resume.filename else None
        data = await upload.read(profile_import.MAX_UPLOAD_BYTES + 1) if upload else b""
        if upload and data:
            text = profile_import.text_from_upload(upload.filename or "", data)
            raw = await workflow.llm.call("extract_facts", {"resume": text}, node="profile_import")
            proposals = profile_import.check_proposals(raw, text)
        if github.strip():
            proposals = profile_import.merge(proposals, await profile_import.github_projects(github))
        if not proposals:
            raise InvalidInput("upload a resume or give a GitHub username")
    except ApplyGuardError as exc:
        return RedirectResponse(f"/profile/import?error={quote(str(exc)[:200])}", status_code=303)
    import_id = uuid.uuid4().hex
    path = _import_file(import_id, ".json")
    path.write_text(json.dumps([p.as_dict() for p in proposals]))
    path.chmod(0o600)
    db.audit(None, "human", "profile_import", "allow", {"proposed": len(proposals), "not_found_in_resume": sum(not p.grounded for p in proposals)})
    return RedirectResponse(f"/profile/import/{import_id}", status_code=303)


@app.get("/profile/import/{import_id}", response_class=HTMLResponse)
def import_review(request: Request, import_id: str, error: str = "") -> str:
    session = read_session(request, settings)
    path = _import_file(import_id, ".json")
    if not path.exists():
        raise HTTPException(404, "not found")
    proposals = json.loads(path.read_text())
    rows = []
    for i, p in enumerate(proposals):
        checked = " checked" if p["grounded"] else ""
        badge = "allow" if p["grounded"] else "block"
        rows.append(
            f"<tr><td><input type='checkbox' name='keep_{i}' value='1' aria-label='keep {html.escape(p['key'], quote=True)}'{checked}></td>"
            f"<td><code>{html.escape(p['key'])}</code></td>"
            f"<td><input name='value_{i}' value='{html.escape(p['value'], quote=True)}' maxlength='300' size='60'></td>"
            f"<td><span class='badge {badge}'>{html.escape(p['evidence'])}</span></td></tr>"
        )
    flagged = sum(not p["grounded"] for p in proposals)
    alert = f"<div class='alert' role='alert'>{html.escape(error[:300])}</div>" if error else ""
    return _page(
        "Approve facts",
        f"<h1>Approve your facts</h1><p class='muted'>{len(proposals)} proposed. {flagged} could not be found in your resume and are unticked: "
        "fix or drop them. Edit any value; untick anything wrong. Only ticked facts are saved.</p>"
        f"{alert}<section class='card'><form method='post' action='/profile/import/{import_id}/approve'>"
        f"<input type='hidden' name='csrf' value='{html.escape(session.csrf, quote=True)}'>"
        f"<table><tr><th>Keep</th><th>Key</th><th>Value</th><th>Check</th></tr>{''.join(rows)}</table><br>"
        "<button class='primary'>Save approved facts as my profile</button></form></section>",
        active="/profile/import",
        csrf=session.csrf,
    )


@app.post("/profile/import/{import_id}/approve")
async def import_approve(request: Request, import_id: str) -> Response:
    session = read_session(request, settings)
    form = await request.form()
    require_csrf(request, session, str(form.get("csrf", "")))
    path = _import_file(import_id, ".json")
    if not path.exists():
        raise HTTPException(404, "not found")
    proposals = json.loads(path.read_text())
    approved = [(p["key"], str(form.get(f"value_{i}", p["value"]))[:300]) for i, p in enumerate(proposals) if form.get(f"keep_{i}") == "1"]
    try:
        profile = profile_import.build_profile(approved, workflow.profile)
        lines = resume_lines(profile)
    except (ApplyGuardError, ValueError) as exc:
        message = str(exc).splitlines()[0][:200]
        return RedirectResponse(f"/profile/import/{import_id}?error={quote(message)}", status_code=303)
    out = _import_file(import_id, ".profile.yaml")
    out.write_text(profile_import.profile_yaml(profile))
    out.chmod(0o600)
    db.audit(None, "human", "profile_import_approve", "allow", {"facts": len(profile.facts), "skills": len(profile.skills)})
    preview = "".join(f"<tr><td>{html.escape(line.text)}</td><td>{html.escape(', '.join(line.fact_ids))}</td></tr>" for line in lines)
    return HTMLResponse(
        _page(
            "Profile saved",
            f"<h1>Profile saved</h1><p class='muted'>{len(profile.facts)} facts and {len(profile.skills)} skills, all approved by you. "
            "Yes/no answers (work authorization, sponsorship) are not imported: the agent will ask you and remember your answer.</p>"
            f"<p class='meta'><a href='/profile/import/{import_id}/profile.yaml'>Download profile.yaml</a></p>"
            "<section class='card'><h2>Use it</h2><ol><li>Save the download as <code>profile/profile.yaml</code> (gitignored, never committed).</li>"
            "<li>Start with it: <code>PROFILE_PATH=profile/profile.yaml make real-dry-run</code>, or set <code>PROFILE_PATH</code> in <code>.env</code> for Docker.</li></ol></section>"
            f"<section class='card'><h2>Resume preview</h2><p class='muted'>The resume the agent will build from these facts; each line cites its fact.</p>"
            f"<table><tr><th>Line</th><th>Facts</th></tr>{preview}</table></section>",
            active="/profile/import",
            csrf=session.csrf,
        )
    )


@app.get("/profile/import/{import_id}/profile.yaml")
def import_download(request: Request, import_id: str) -> FileResponse:
    read_session(request, settings)
    path = _import_file(import_id, ".profile.yaml")
    if not path.exists():
        raise HTTPException(404, "not found")
    return FileResponse(path, media_type="application/x-yaml", filename="profile.yaml")


@app.get("/api/csrf")
def csrf_token(request: Request) -> dict:
    return {"csrf": read_session(request, settings).csrf}


def run() -> None:
    uvicorn.run("applyguard.api.main:app", host="0.0.0.0", port=8000)
