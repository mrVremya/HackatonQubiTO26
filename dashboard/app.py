"""FastAPI LAN Web Dashboard for Artifact X-5 (The Alien Quantum Chip)."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import socket
import time
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from dashboard import db, gemini_service, parser

REPO_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(REPO_ROOT / ".env")

STATIC_DIR = Path(__file__).resolve().parent / "static"
COOKIE_NAME = "x5_session"
SESSION_TTL_SECONDS = 60 * 60 * 24 * 3  # 3 days

app = FastAPI(title="Artifact X-5 Alien Chip Dashboard", docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


# ---------- Auth helpers ----------


def _get_password() -> str:
    pw = os.environ.get("DASHBOARD_PASSWORD", "").strip()
    if not pw:
        raise RuntimeError("DASHBOARD_PASSWORD must be set in .env")
    return pw


def _get_secret() -> bytes:
    sec = os.environ.get("DASHBOARD_SESSION_SECRET", "").strip()
    if not sec:
        sec = hashlib.sha256((_get_password() + ":x5-fallback").encode()).hexdigest()
    return sec.encode("utf-8")


def _sign_session(username: str = "team") -> str:
    exp = int(time.time()) + SESSION_TTL_SECONDS
    payload = f"{username}:{exp}"
    sig = hmac.new(_get_secret(), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}:{sig}"


def _verify_session(token: str | None) -> bool:
    if not token:
        return False
    parts = token.split(":")
    if len(parts) != 3:
        return False
    user, exp_str, sig = parts
    try:
        exp = int(exp_str)
    except ValueError:
        return False
    if exp < int(time.time()):
        return False
    expected = hmac.new(
        _get_secret(), f"{user}:{exp_str}".encode("utf-8"), hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(sig, expected)


def require_auth(request: Request) -> None:
    token = request.cookies.get(COOKIE_NAME)
    if not _verify_session(token):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")


@app.on_event("startup")
def _startup() -> None:
    db.init_db()


# ---------- Pages & Auth Endpoints ----------


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    if _verify_session(request.cookies.get(COOKIE_NAME)):
        return RedirectResponse(url="/", status_code=302)
    return FileResponse(STATIC_DIR / "login.html")


class LoginRequest(BaseModel):
    password: str


@app.post("/api/login")
def api_login(body: LoginRequest):
    if not hmac.compare_digest(body.password.strip(), _get_password()):
        raise HTTPException(status_code=401, detail="Invalid password")
    resp = JSONResponse({"ok": True})
    resp.set_cookie(
        key=COOKIE_NAME,
        value=_sign_session("team"),
        httponly=True,
        samesite="lax",
        max_age=SESSION_TTL_SECONDS,
    )
    return resp


@app.post("/api/logout")
def api_logout():
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(COOKIE_NAME)
    return resp


@app.get("/", response_class=HTMLResponse)
def index_page(request: Request):
    if not _verify_session(request.cookies.get(COOKIE_NAME)):
        return RedirectResponse(url="/login", status_code=302)
    return FileResponse(STATIC_DIR / "index.html")


# ---------- Overview ----------


@app.get("/api/overview", dependencies=[Depends(require_auth)])
def api_overview():
    uploads = db.list_uploads(include_summary=False)
    trials = db.list_trials()
    checkpoints = db.list_checkpoints()
    schematic = db.get_schematic()
    syntheses = db.list_syntheses(limit=10)

    # Estimate cumulative Q tracked across checkpoints / trials / uploads
    cp_q = max((c.get("total_q") or 0.0 for c in checkpoints), default=0.0)
    trial_q = sum((t.get("cost_q") or 0.0 for t in trials))
    upload_q = sum((u.get("cost") or 0.0 for u in uploads))
    tracked_q = round(max(cp_q, trial_q, upload_q), 3)
    efficiency = round(1.0 / (1.0 + tracked_q / 600.0), 4)

    best_ghz5 = max((c.get("ghz5_score") or 0.0 for c in checkpoints), default=0.0)
    best_w5 = max((c.get("w5_score") or 0.0 for c in checkpoints), default=0.0)
    confirmed_pairs = [p["pair_key"] for p in schematic["pairs"] if p["status"] == "coupled"]

    return {
        "kpis": {
            "uploads_count": len(uploads),
            "trials_count": len(trials),
            "checkpoints_count": len(checkpoints),
            "tracked_q": tracked_q,
            "efficiency": efficiency,
            "best_ghz5": best_ghz5,
            "best_w5": best_w5,
            "confirmed_pairs_count": len(confirmed_pairs),
            "preferred_model": gemini_service.MODEL_FALLBACK_CHAIN[0],
        },
        "schematic": schematic,
        "uploads": uploads,
        "trials": trials,
        "checkpoints": checkpoints,
        "syntheses": syntheses,
    }


# ---------- Uploads & Auto Gemini Analysis ----------


def _apply_auto_knowledge(auto_k: dict[str, Any]) -> None:
    """Auto-populate schematic fields from device_info or calibration reports when empty."""
    if not auto_k:
        return
    schematic = db.get_schematic()
    q_map = {q["qubit_id"]: q for q in schematic["qubits"]}

    if "approx_frequencies_ghz" in auto_k:
        for idx, freq in enumerate(auto_k["approx_frequencies_ghz"][:5]):
            if idx in q_map and not q_map[idx]["freq_ghz"]:
                db.update_qubit_knowledge(idx, {"freq_ghz": f"~{freq}"})

    if "calibration_report" in auto_k:
        rep = auto_k["calibration_report"]
        param = str(rep.get("parameter", ""))
        val = rep.get("value")
        unc = rep.get("uncertainty")
        if param.startswith("q") and len(param) >= 3 and param[1].isdigit() and param[2] == ".":
            qid = int(param[1])
            field_name = param[3:]
            formatted = f"{val:.4g} ± {unc:.2g}" if (val is not None and unc is not None) else str(val)
            if "t1" in field_name:
                db.update_qubit_knowledge(qid, {"t1_us": formatted})
            elif "t2" in field_name:
                db.update_qubit_knowledge(qid, {"t2_us": formatted})
            elif "freq" in field_name:
                db.update_qubit_knowledge(qid, {"freq_ghz": formatted})
            elif "alpha" in field_name or "anharm" in field_name:
                db.update_qubit_knowledge(qid, {"alpha_mhz": formatted})


@app.post("/api/uploads", dependencies=[Depends(require_auth)])
async def api_upload_file(
    file: UploadFile = File(...),
    notes: str = Form(""),
    uploaded_by: str = Form("team"),
    run_ai: bool = Form(True),
):
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="Uploaded file is empty")
    if len(raw) > 25 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="File too large (max 25 MB)")

    original_name = file.filename or "upload.json"
    safe_suffix = Path(original_name).suffix[:12] or ".json"
    stored_filename = f"{int(time.time())}_{secrets.token_hex(6)}{safe_suffix}"
    db.UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    (db.UPLOADS_DIR / stored_filename).write_bytes(raw)

    try:
        parsed = parser.parse_uploaded_bytes(original_name, raw)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Failed to parse file: {exc}") from None

    _apply_auto_knowledge(parsed.get("auto_knowledge", {}))

    upload_id = db.insert_upload(
        {
            "stored_filename": stored_filename,
            "original_name": original_name,
            "file_type": parsed.get("file_type", "json"),
            "detected_kind": parsed.get("detected_kind", "generic"),
            "uploaded_by": uploaded_by.strip() or "team",
            "raw_size_bytes": len(raw),
            "qubits": parsed.get("qubits", []),
            "query_numbers": parsed.get("query_numbers", []),
            "cost": parsed.get("cost"),
            "shots": parsed.get("shots"),
            "summary": parsed.get("summary", {}),
            "gemini_status": "running" if run_ai else "skipped",
            "notes": notes.strip(),
        }
    )

    if run_ai:
        digest = parser.build_compact_digest_for_ai(parsed, original_name)
        ai_res = gemini_service.analyze_upload_with_gemini(
            digest,
            user_notes=notes.strip(),
            schematic_context=db.get_schematic(),
        )
        db.update_upload_analysis(
            upload_id,
            gemini_model=ai_res["model"],
            gemini_status=ai_res["status"],
            gemini_analysis=ai_res["analysis"],
            gemini_error=ai_res["error"],
        )

    return db.get_upload(upload_id)


class PasteJsonRequest(BaseModel):
    name: str = Field(default="pasted_result.json")
    content: str
    notes: str = ""
    uploaded_by: str = "team"
    run_ai: bool = True


@app.post("/api/uploads/paste", dependencies=[Depends(require_auth)])
def api_upload_paste(body: PasteJsonRequest):
    raw = body.content.encode("utf-8")
    if not raw.strip():
        raise HTTPException(status_code=400, detail="Content is empty")

    original_name = body.name.strip() or "pasted_result.json"
    if not original_name.endswith(".json") and not original_name.endswith(".txt"):
        original_name += ".json"
    stored_filename = f"{int(time.time())}_{secrets.token_hex(6)}_{Path(original_name).name[:40]}"
    db.UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    (db.UPLOADS_DIR / stored_filename).write_bytes(raw)

    try:
        parsed = parser.parse_uploaded_bytes(original_name, raw)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Failed to parse content: {exc}") from None

    _apply_auto_knowledge(parsed.get("auto_knowledge", {}))

    upload_id = db.insert_upload(
        {
            "stored_filename": stored_filename,
            "original_name": original_name,
            "file_type": parsed.get("file_type", "json"),
            "detected_kind": parsed.get("detected_kind", "generic"),
            "uploaded_by": body.uploaded_by.strip() or "team",
            "raw_size_bytes": len(raw),
            "qubits": parsed.get("qubits", []),
            "query_numbers": parsed.get("query_numbers", []),
            "cost": parsed.get("cost"),
            "shots": parsed.get("shots"),
            "summary": parsed.get("summary", {}),
            "gemini_status": "running" if body.run_ai else "skipped",
            "notes": body.notes.strip(),
        }
    )

    if body.run_ai:
        digest = parser.build_compact_digest_for_ai(parsed, original_name)
        ai_res = gemini_service.analyze_upload_with_gemini(
            digest,
            user_notes=body.notes.strip(),
            schematic_context=db.get_schematic(),
        )
        db.update_upload_analysis(
            upload_id,
            gemini_model=ai_res["model"],
            gemini_status=ai_res["status"],
            gemini_analysis=ai_res["analysis"],
            gemini_error=ai_res["error"],
        )

    return db.get_upload(upload_id)


@app.get("/api/uploads/{upload_id}", dependencies=[Depends(require_auth)])
def api_get_upload(upload_id: int):
    rec = db.get_upload(upload_id)
    if not rec:
        raise HTTPException(status_code=404, detail="Upload not found")
    return rec


@app.post("/api/uploads/{upload_id}/analyze", dependencies=[Depends(require_auth)])
def api_reanalyze_upload(upload_id: int):
    rec = db.get_upload(upload_id)
    if not rec:
        raise HTTPException(status_code=404, detail="Upload not found")
    digest = parser.build_compact_digest_for_ai(rec, rec["original_name"])
    ai_res = gemini_service.analyze_upload_with_gemini(
        digest,
        user_notes=rec.get("notes", ""),
        schematic_context=db.get_schematic(),
    )
    db.update_upload_analysis(
        upload_id,
        gemini_model=ai_res["model"],
        gemini_status=ai_res["status"],
        gemini_analysis=ai_res["analysis"],
        gemini_error=ai_res["error"],
    )
    return db.get_upload(upload_id)


@app.delete("/api/uploads/{upload_id}", dependencies=[Depends(require_auth)])
def api_delete_upload(upload_id: int):
    if not db.delete_upload(upload_id):
        raise HTTPException(status_code=404, detail="Upload not found")
    return {"ok": True}


# ---------- Synthesize & Propose New Solution ----------


class SynthesizeRequest(BaseModel):
    focus_prompt: str = ""


@app.post("/api/synthesize", dependencies=[Depends(require_auth)])
def api_synthesize(body: SynthesizeRequest):
    uploads = db.list_uploads(include_summary=False)
    trials = db.list_trials()
    checkpoints = db.list_checkpoints()
    schematic = db.get_schematic()

    res = gemini_service.synthesize_and_propose_with_gemini(
        uploads=uploads,
        trials=trials,
        checkpoints=checkpoints,
        schematic=schematic,
        focus_prompt=body.focus_prompt.strip(),
    )
    saved = db.insert_synthesis(
        focus_prompt=body.focus_prompt.strip(),
        gemini_model=res["model"],
        status=res["status"],
        full_markdown=res["full_markdown"],
        error_text=res["error"],
        input_stats={
            "uploads": len(uploads),
            "trials": len(trials),
            "checkpoints": len(checkpoints),
        },
    )
    return saved


@app.get("/api/syntheses", dependencies=[Depends(require_auth)])
def api_list_syntheses():
    return db.list_syntheses(limit=25)


# ---------- Trials ----------


class TrialPayload(BaseModel):
    title: str
    category: str = "Other"
    qubits: list[int] = Field(default_factory=list)
    status: str = "planned"
    query_numbers: str = ""
    cost_q: float = 0.0
    parameters_text: str = ""
    outcome_notes: str = ""
    author: str = ""


@app.get("/api/trials", dependencies=[Depends(require_auth)])
def api_list_trials():
    return db.list_trials()


@app.post("/api/trials", dependencies=[Depends(require_auth)])
def api_create_trial(body: TrialPayload):
    if not body.title.strip():
        raise HTTPException(status_code=400, detail="Trial title is required")
    return db.create_trial(body.model_dump())


@app.put("/api/trials/{trial_id}", dependencies=[Depends(require_auth)])
def api_update_trial(trial_id: int, body: dict[str, Any]):
    updated = db.update_trial(trial_id, body)
    if not updated:
        raise HTTPException(status_code=404, detail="Trial not found")
    return updated


@app.delete("/api/trials/{trial_id}", dependencies=[Depends(require_auth)])
def api_delete_trial(trial_id: int):
    if not db.delete_trial(trial_id):
        raise HTTPException(status_code=404, detail="Trial not found")
    return {"ok": True}


# ---------- Checkpoints ----------


class CheckpointPayload(BaseModel):
    title: str
    summary: str = ""
    ghz5_score: float = 0.0
    w5_score: float = 0.0
    total_q: float = 0.0
    discovered_pairs: list[str] = Field(default_factory=list)
    key_findings_text: str = ""
    author: str = ""


@app.get("/api/checkpoints", dependencies=[Depends(require_auth)])
def api_list_checkpoints():
    return db.list_checkpoints()


@app.post("/api/checkpoints", dependencies=[Depends(require_auth)])
def api_create_checkpoint(body: CheckpointPayload):
    if not body.title.strip():
        raise HTTPException(status_code=400, detail="Checkpoint title is required")
    return db.create_checkpoint(body.model_dump())


@app.delete("/api/checkpoints/{cp_id}", dependencies=[Depends(require_auth)])
def api_delete_checkpoint(cp_id: int):
    if not db.delete_checkpoint(cp_id):
        raise HTTPException(status_code=404, detail="Checkpoint not found")
    return {"ok": True}


# ---------- Schematic Qubit Knowledge & Coupled Pairs ----------


@app.get("/api/schematic", dependencies=[Depends(require_auth)])
def api_get_schematic():
    return db.get_schematic()


@app.put("/api/schematic/qubit/{qubit_id}", dependencies=[Depends(require_auth)])
def api_update_qubit(qubit_id: int, body: dict[str, Any]):
    updated = db.update_qubit_knowledge(qubit_id, body)
    if not updated:
        raise HTTPException(status_code=404, detail="Invalid qubit id (expected 0..4)")
    return updated


class PairPayload(BaseModel):
    q_a: int
    q_b: int
    status: str
    notes: str = ""


@app.put("/api/schematic/pair", dependencies=[Depends(require_auth)])
def api_update_pair(body: PairPayload):
    if body.status not in ("unknown", "suspected", "coupled", "uncoupled"):
        raise HTTPException(status_code=400, detail="Invalid pair status")
    updated = db.update_coupled_pair(body.q_a, body.q_b, body.status, body.notes)
    if not updated:
        raise HTTPException(status_code=400, detail="Invalid qubit pair")
    return updated


def _detect_lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


if __name__ == "__main__":
    import uvicorn

    host = os.environ.get("DASHBOARD_HOST", "0.0.0.0")
    port = int(os.environ.get("DASHBOARD_PORT", "8000"))
    lan_ip = _detect_lan_ip()
    print("=" * 64)
    print("  Artifact X-5 Alien Quantum Chip Dashboard")
    print(f"  Local URL : http://127.0.0.1:{port}")
    print(f"  LAN URL   : http://{lan_ip}:{port}")
    print("  Auth      : Password protected (see DASHBOARD_PASSWORD in .env)")
    print("=" * 64)
    uvicorn.run(app, host=host, port=port, log_level="info")
