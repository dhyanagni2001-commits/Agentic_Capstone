import html
import json
from urllib.parse import quote

import uvicorn
from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, Field
from starlette.responses import Response

from applyguard.api.auth import COOKIE, authenticate, new_session, read_session, require_csrf, set_session_cookie
from applyguard.config import get_settings
from applyguard.errors import ApplyGuardError, Conflict, ExternalServiceError, GuardrailBlocked, InvalidInput, NotFound
from applyguard.graph.builder import ApplicationWorkflow
from applyguard.memory.db import Database
from applyguard.memory.facts import load_profile

settings = get_settings()
db = Database(settings.database_url.get_secret_value())
recovered = db.recover_after_restart()
workflow = ApplicationWorkflow(settings, db, load_profile(settings.profile_path))
db.audit(None, "system", "startup", "info", {"recovered": recovered, "llm": workflow.llm.model_label, "guardrails": settings.guardrails, "resume_format": workflow.resume_check.reason})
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
    content_length = request.headers.get("content-length")
    if content_length and (not content_length.isdigit() or int(content_length) > 65_536):
        return secure_response(Response("request body too large", status_code=413))
    received = 0
    original_receive = request._receive

    async def limited_receive():
        nonlocal received
        message = await original_receive()
        received += len(message.get("body", b""))
        if received > 65_536:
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
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


def _login_html(error: str = "") -> str:
    banner = f"<aside role='alert'>{html.escape(error)}</aside>" if error else ""
    return f"""<!doctype html><title>Login</title>{STYLE}<h1>ApplyGuard login</h1>{banner}
    <form method="post" action="/login"><label>Username <input name="username" autocomplete="username" required></label>
    <label>Password <input name="password" type="password" autocomplete="current-password" required></label>
    <button>Login</button></form>"""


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
        rows = connection.execute("SELECT application_id,status,job_url FROM applications ORDER BY created_at DESC LIMIT 20").fetchall()
        counters = dict(connection.execute("SELECT status,count(*) FROM applications GROUP BY status").fetchall())
        guardrail_blocks = connection.execute("SELECT count(*) FROM audit_log WHERE actor='guardrail' AND decision='block'").fetchone()[0]
    items = "".join(f'<li><a href="/applications/{r[0]}">{r[0]}</a> — {html.escape(r[1])}</li>' for r in rows)
    metrics_summary = " ".join(f"{html.escape(status)}: {count}" for status, count in sorted(counters.items()))
    banner = f"<aside role='alert'>{html.escape(request.query_params.get('error', '')[:300])}</aside>" if request.query_params.get("error") else ""
    return f"""<!doctype html><title>ApplyGuard</title>{STYLE}<h1>ApplyGuard</h1>{banner}<p>LLM: <code>{html.escape(workflow.llm.model_label)}</code> · Guardrails: {settings.guardrails} · Dry run: {settings.dry_run} · <a href="/memory">Answer bank</a> · <a href="/resume">Resume</a></p>
    <section aria-label="Metrics"><h2>Key counters</h2><p>{metrics_summary or "No applications yet"}</p><p>Guardrail blocks: {guardrail_blocks}</p></section>
    <form method="post" action="/jobs"><input type="hidden" name="csrf" value="{html.escape(session.csrf)}"><label>Job URL <input name="job_url" type="url" required></label>
    <label><input type="checkbox" name="confirm_duplicate" value="true"> Confirm duplicate application</label>
    <button>Start guarded application</button></form><h2>Applications</h2><ul>{items}</ul>"""


@app.post("/jobs")
async def create_job(
    request: Request,
    job_url: str = Form(...),
    csrf: str = Form(...),
    confirm_duplicate: bool = Form(False),
) -> RedirectResponse:
    session = read_session(request, settings)
    require_csrf(request, session, csrf)
    if not db.allow_rate_limit(f"application:{session.username}", settings.applications_per_hour, 3600):
        message = f"Application rate limit reached ({settings.applications_per_hour} per hour). Try again later."
        return RedirectResponse(f"/?error={quote(message)}", status_code=303)
    try:
        application_id = await workflow.start(job_url, confirm_duplicate)
    except ApplyGuardError as exc:
        # Show the refusal on a page the user can act on, not a bare error body.
        target = getattr(exc, "application_id", None)
        where = f"/applications/{target}" if target else "/"
        return RedirectResponse(f"{where}?error={quote(str(exc)[:200])}", status_code=303)
    return RedirectResponse(f"/applications/{application_id}", status_code=303)


class JobRequest(BaseModel):
    job_url: str = Field(min_length=1, max_length=2_048)
    confirm_duplicate: bool = False


@app.post("/api/jobs", status_code=201)
async def create_job_api(request: Request, body: JobRequest) -> dict:
    session = read_session(request, settings)
    require_csrf(request, session)
    if not db.allow_rate_limit(f"application:{session.username}", settings.applications_per_hour, 3600):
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
STYLE = """<style>body{font-family:system-ui;max-width:1100px;margin:1.5rem auto;padding:0 1rem;line-height:1.4}table{border-collapse:collapse;width:100%;margin:.5rem 0}
td,th{border:1px solid #ddd;padding:.35rem .5rem;vertical-align:top;font-size:.9rem}th{background:#f3f3f3;text-align:left}.badge{padding:.1rem .45rem;border-radius:.3rem;background:#eee}
.block{background:#fde2e1}.allow{background:#e3f5e1}.flag,.would_block,.pause{background:#fff3cd}aside{background:#fff3cd;padding:.6rem;border-left:4px solid #e0a800}
input[type=text],textarea,select{width:100%;box-sizing:border-box}button{padding:.45rem .9rem;margin:.25rem}</style>"""


def _page(title: str, body: str) -> str:
    return f"<!doctype html><title>{html.escape(title)}</title>{STYLE}<p><a href='/'>Dashboard</a> · <a href='/memory'>Answer bank</a> · <a href='/resume'>Resume</a></p>{body}"


def _question_form(application_id: str, item: dict, csrf: str) -> str:
    rows = []
    for q in item["questions"]["questions"]:
        fid = html.escape(q["field_id"], quote=True)
        if q.get("options"):
            opts = "".join(f"<option{' selected' if o == q.get('suggested') else ''}>{html.escape(o)}</option>" for o in q["options"])
            control = f'<select name="answer_{fid}"><option value="">(leave empty)</option>{opts}</select>'
        elif q.get("type") == "checkbox":
            control = f'<label><input type="checkbox" name="answer_{fid}" value="true"> Yes, I agree</label>'
        elif q.get("type") == "textarea":
            control = f'<textarea name="answer_{fid}" rows="4">{html.escape(q.get("suggested") or "")}</textarea>'
        else:
            control = f'<input type="text" name="answer_{fid}" value="{html.escape(q.get("suggested") or "", quote=True)}">'
        rows.append(f"<tr><td><strong>{html.escape(q['label'])}</strong>{' <em>(required)</em>' if q.get('required') else ''}<br><small>{html.escape(q['reason'])}</small></td><td>{control}</td></tr>")
    kind = item["questions"]["kind"]
    title = "The agent needs your input" if kind == "question" else "Escalation: the agent could not fix these fields automatically"
    return (
        f"<h2>{title}</h2><form method='post' action='/applications/{application_id}/answers'><input type='hidden' name='csrf' value='{html.escape(csrf)}'>"
        f"<table><tr><th>Question</th><th>Your answer</th></tr>{''.join(rows)}</table><button>Continue</button></form>"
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
            f'<input type="text" name="edit_{html.escape(k, quote=True)}" value="{html.escape(v["value"] or "", quote=True)}"'
            + (" disabled" if v.get("category") == "forbidden" or v.get("type") == "file" else "")
            + ">"
            if editable
            else html.escape(str(v["value"] or ""))
        )
        + f"</td><td><span class='badge'>{html.escape(v['source'])}</span></td><td>{html.escape(', '.join(v['source_ids']))}</td><td>{v.get('confidence', 0):.2f}</td><td>{html.escape(v.get('category', ''))}</td><td><small>{html.escape(v.get('note') or '')}</small></td></tr>"
        for k, v in item["payload"].items()
    )
    controls = ""
    if editable:
        confirmation = ""
        if item["injection"].get("flagged"):
            surfaces = html.escape(json.dumps(item["injection"].get("surfaces", {}))[:600])
            confirmation = (
                f'<aside role="alert"><strong>Potential prompt injection detected</strong> in the posting: <code>{surfaces}</code>. The agent ignored it; review carefully.</aside>'
                '<label><input type="checkbox" name="injection_confirmed" value="yes"> I reviewed the flagged posting</label><br>'
            )
        controls = (
            confirmation
            + '<button name="decision" value="approve">Approve &amp; submit</button><button name="decision" value="edit">Save edits &amp; submit</button><button name="decision" value="reject">Reject</button>'
        )
    questions = _question_form(application_id, item, session.csrf) if item["status"] == "needs_input" and item.get("questions") else ""
    revisions = "".join(
        f"<tr><td>{r['page']}</td><td>{r['attempt']}</td><td>{html.escape(r['field_id'])}</td><td>{html.escape(str(r['before_value']))}</td><td>{html.escape(str(r['after_value']))}</td><td>{html.escape(r['action'])}</td><td>{html.escape(r['reason'])}</td></tr>"
        for r in info["revisions"]
    )
    claims = "".join(
        f"<tr><td>{html.escape(c['field_id'])}</td><td>{html.escape(c['claim_text'])}</td><td>{html.escape(c['cited_ids'])}</td><td class='{'allow' if c['label'] == 'entailed' else 'block'}'>{c['label']}</td></tr>"
        for c in info["claims"]
    )
    audit = "".join(
        f"<tr class='{html.escape(a['decision'])}'><td>{a['ts']}</td><td>{html.escape(a['actor'])}</td><td>{html.escape(a['action'])}</td><td>{html.escape(a['decision'])}</td><td><small>{html.escape(a['detail'][:400])}</small></td></tr>"
        for a in info["audit"]
    )
    shot = (
        f"<p><a href='/applications/{application_id}/screenshot.png'>Screenshot of the filled form (taken before approval)</a></p>"
        if (settings.runs_dir / application_id / "review.png").exists()
        else ""
    )
    llm = info["llm"]
    banner = f"<aside role='alert'>{html.escape(request.query_params.get('error', '')[:300])}</aside>" if request.query_params.get("error") else ""
    return _page(
        "Application",
        f"""<h1>Application {html.escape(application_id[:8])}</h1>{banner}
    <p>Status: <span class="badge">{html.escape(item["status"])}</span> · Outcome: {html.escape(str(item["outcome"]))} · Posting: <code>{html.escape(item["job_url"])}</code><br>
    LLM: {html.escape(str(item.get("llm_model")))} · calls {llm["calls"]} · tokens in/out {llm["tokens_in"]}/{llm["tokens_out"]}{" (estimated)" if llm["estimated"] else ""}{" · Error: " + html.escape(item["error"]) if item.get("error") else ""}</p>
    {questions}{shot}
    <h2>Values to submit</h2><form method="post" action="/approvals/{application_id}/decision">
    <input type="hidden" name="csrf" value="{html.escape(session.csrf)}">
    <table><tr><th>Field</th><th>Value</th><th>Source</th><th>Citations</th><th>Confidence</th><th>Policy</th><th>Note</th></tr>{rows}</table>{controls}</form>
    <h2>Self-correction (plan revisions)</h2><table><tr><th>Page</th><th>Attempt</th><th>Field</th><th>Before</th><th>After</th><th>Action</th><th>Reason</th></tr>{revisions or "<tr><td colspan=7>None needed</td></tr>"}</table>
    <h2>Claim ledger</h2><table><tr><th>Field</th><th>Claim</th><th>Cited</th><th>Label</th></tr>{claims or "<tr><td colspan=4>No generated text</td></tr>"}</table>
    <h2>Audit trace</h2><table><tr><th>Time</th><th>Actor</th><th>Action</th><th>Decision</th><th>Detail</th></tr>{audit}</table>""",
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
    read_session(request, settings)
    rows = "".join(
        f"<tr><td>{r['id']}</td><td>{html.escape(r['question'])}</td><td>{html.escape(r['answer'][:300])}</td><td>{r['uses']}</td><td>{r['approved_at']}</td></tr>" for r in workflow.answer_bank.all()
    )
    return _page(
        "Answer bank",
        f"<h1>Long-term memory: human-approved answers</h1><p>Written only after a human approved and the application was submitted. Reused for paraphrased questions in later applications, across restarts.</p><table><tr><th>ID</th><th>Question</th><th>Answer</th><th>Times reused</th><th>Approved</th></tr>{rows or '<tr><td colspan=5>Empty</td></tr>'}</table>",
    )


@app.get("/resume", response_class=HTMLResponse)
def resume_page(request: Request) -> str:
    read_session(request, settings)
    manifest_path = workflow.approved_upload.with_suffix(".manifest.json")
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else []
    rows = "".join(f"<tr><td>{html.escape(m['style'])}</td><td>{html.escape(m['text'])}</td><td>{html.escape(', '.join(m['facts']))}</td></tr>" for m in manifest)
    check = workflow.resume_check
    return _page(
        "Resume",
        f"<h1>ATS resume</h1><p>File: <code>{html.escape(workflow.approved_upload.name)}</code> · <a href='/resume.pdf'>download</a> · Format check: <span class='badge {'allow' if check.allowed else 'block'}'>{html.escape(check.reason)}</span></p><p>Every line is copied from a verified profile fact (no generated text). Format rules: docs/RESUME_FORMAT.md.</p><table><tr><th>Style</th><th>Line</th><th>Facts</th></tr>{rows}</table>",
    )


@app.get("/resume.pdf")
def resume_pdf(request: Request) -> FileResponse:
    read_session(request, settings)
    return FileResponse(workflow.approved_upload, media_type="application/pdf", filename=workflow.approved_upload.name)


@app.get("/api/csrf")
def csrf_token(request: Request) -> dict:
    return {"csrf": read_session(request, settings).csrf}


def run() -> None:
    uvicorn.run("applyguard.api.main:app", host="0.0.0.0", port=8000)
