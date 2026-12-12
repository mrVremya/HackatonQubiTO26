"""Sync experiment history & results from the Artifact X-5 server (free endpoints only)."""

from __future__ import annotations

import json
import os
import secrets
import time
from pathlib import Path
from typing import Any

import certifi

from dashboard import db, gemini_service, parser
from qhack_client import Device


def _ensure_ssl_cert() -> None:
    if not os.environ.get("SSL_CERT_FILE"):
        os.environ["SSL_CERT_FILE"] = certifi.where()


def _existing_synced_queries() -> tuple[set[int], set[str]]:
    """Return (upload_query_numbers, trial_query_strings) already in the DB."""
    uploads = db.list_uploads(include_summary=False)
    up_qnums: set[int] = set()
    for u in uploads:
        for qn in u.get("query_numbers", []):
            try:
                up_qnums.add(int(qn))
            except Exception:
                pass

    trials = db.list_trials()
    tr_qnums: set[str] = set()
    for t in trials:
        qn_str = str(t.get("query_numbers", "")).strip()
        if qn_str:
            tr_qnums.add(qn_str)

    return up_qnums, tr_qnums


def sync_from_qhack(*, run_ai: bool = False) -> dict[str, Any]:
    """Fetch GET /experiments?after=0&limit=100 and GET /experiments/{n}/result (all free).

    Populates both `uploads` (with raw IQ / calibration / task JSON) and `trials`
    (with query metadata, cost, and parameters).
    """
    _ensure_ssl_cert()
    dev = Device(verbose=False)
    status_info = dev.status()
    history = dev.history(after=0)

    up_qnums, tr_qnums = _existing_synced_queries()
    synced_uploads = 0
    synced_trials = 0
    skipped = 0
    errors: list[str] = []

    for entry in history:
        qnum = entry.get("query_number")
        if qnum is None:
            continue
        qnum = int(qnum)
        kind = entry.get("kind", "experiment")
        status = entry.get("status", "ok")
        cost = float(entry.get("cost") or 0.0)
        req = entry.get("request") or {}

        # 1. Populate Trials Log if this query_number isn't logged yet
        if str(qnum) not in tr_qnums:
            ops = req.get("operations") or []
            qubits = sorted(
                {
                    int(q)
                    for q in (req.get("measure") or [])
                    if isinstance(q, (int, float))
                }
                | {
                    int(op["qubit"])
                    for op in ops
                    if isinstance(op, dict) and "qubit" in op
                }
            )
            if kind == "calibration":
                title = f"Calibration: {req.get('parameter', 'unknown')}"
                cat = "Calibration"
            elif kind == "task":
                tid = req.get("task_id", "task")
                title = f"Task {tid.upper()} submission"
                cat = "Task GHZ5" if tid == "ghz5" else ("Task W5" if tid == "w5" else "Other")
            else:
                title = f"Experiment #{qnum} ({len(ops)} ops, {req.get('shots', '?')} shots)"
                cat = "Other"

            outcome = ""
            if entry.get("error"):
                outcome = f"Error: {entry['error']}"
            elif entry.get("result"):
                outcome = json.dumps(entry["result"])[:300]

            db.create_trial(
                {
                    "title": title,
                    "category": cat,
                    "qubits": qubits,
                    "status": "completed" if status == "ok" else ("failed" if status == "error" else "running"),
                    "query_numbers": str(qnum),
                    "cost_q": cost,
                    "parameters_text": json.dumps(req)[:500],
                    "outcome_notes": outcome,
                    "author": "qhack-sync",
                }
            )
            tr_qnums.add(str(qnum))
            synced_trials += 1

        # 2. Populate Uploads (with full IQ result for experiments)
        if qnum in up_qnums:
            skipped += 1
            continue

        if status != "ok":
            skipped += 1
            continue

        try:
            if kind == "experiment":
                res = dev.result(qnum)
                payload = {
                    "query_number": qnum,
                    "cost": cost,
                    "operations": req.get("operations", []),
                    "result": {
                        "qubits": res.qubits,
                        "i": res.i.tolist(),
                        "q": res.q.tolist(),
                    },
                }
                orig_name = f"qhack_exp_{qnum}.json"
            elif kind == "calibration":
                payload = {
                    "query_number": qnum,
                    "cost": cost,
                    "report": entry.get("result") or {},
                }
                orig_name = f"qhack_cal_{qnum}.json"
            elif kind == "task":
                res_obj = entry.get("result") or {}
                payload = {
                    "query_number": qnum,
                    "cost": cost,
                    "task_id": req.get("task_id", res_obj.get("task_id", "task")),
                    "score": res_obj.get("score"),
                    "best_score": res_obj.get("best_score"),
                    "operations": req.get("operations", []),
                }
                orig_name = f"qhack_task_{qnum}.json"
            else:
                payload = entry
                orig_name = f"qhack_query_{qnum}.json"

            raw = json.dumps(payload, indent=2).encode("utf-8")
            stored_filename = f"{int(time.time())}_{secrets.token_hex(6)}_{orig_name}"
            db.UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
            (db.UPLOADS_DIR / stored_filename).write_bytes(raw)

            parsed = parser.parse_uploaded_bytes(orig_name, raw)
            for qid, iq_str in parser.extract_best_iq_updates(parsed).items():
                db.update_qubit_knowledge(qid, {"best_iq": iq_str})
            upload_id = db.insert_upload(
                {
                    "stored_filename": stored_filename,
                    "original_name": orig_name,
                    "file_type": "json",
                    "detected_kind": parsed.get("detected_kind", kind),
                    "uploaded_by": "qhack-sync",
                    "raw_size_bytes": len(raw),
                    "qubits": parsed.get("qubits", []),
                    "query_numbers": [qnum],
                    "cost": cost,
                    "shots": parsed.get("shots"),
                    "summary": parsed.get("summary", {}),
                    "gemini_status": "running" if run_ai else "skipped",
                    "notes": f"Synced from QHack API (query #{qnum})",
                }
            )

            if run_ai:
                digest = parser.build_compact_digest_for_ai(parsed, orig_name)
                ai_res = gemini_service.analyze_upload_with_gemini(
                    digest,
                    user_notes=f"Synced from QHack API (query #{qnum})",
                    schematic_context=db.get_schematic(),
                )
                db.update_upload_analysis(
                    upload_id,
                    gemini_model=ai_res["model"],
                    gemini_status=ai_res["status"],
                    gemini_analysis=ai_res["analysis"],
                    gemini_error=ai_res["error"],
                )

            up_qnums.add(qnum)
            synced_uploads += 1
        except Exception as exc:
            errors.append(f"Query #{qnum}: {exc}")

    return {
        "ok": True,
        "team": status_info.get("team"),
        "server_queries": status_info.get("queries"),
        "server_q_total": status_info.get("query_cost_total"),
        "synced_uploads": synced_uploads,
        "synced_trials": synced_trials,
        "skipped": skipped,
        "errors": errors,
    }


RESULTS_DIR = Path(__file__).resolve().parent.parent / "results"
SUPPORTED_EXTS = {".json", ".csv", ".tsv", ".npz", ".txt"}


def sync_results_folder(*, run_ai: bool = False) -> dict[str, Any]:
    """Scan `<repo_root>/results/` and import any new result files into the dashboard."""
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    existing_names = {u["original_name"] for u in db.list_uploads(include_summary=False)}

    imported = 0
    skipped = 0
    errors: list[str] = []

    for path in sorted(RESULTS_DIR.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in SUPPORTED_EXTS:
            continue
        rel_name = str(path.relative_to(RESULTS_DIR))
        if rel_name in existing_names or path.name in existing_names:
            skipped += 1
            continue
        try:
            raw = path.read_bytes()
            if not raw:
                skipped += 1
                continue
            parsed = parser.parse_uploaded_bytes(path.name, raw)
            stored_filename = f"{int(time.time())}_{secrets.token_hex(6)}_{path.name[:40]}"
            db.UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
            (db.UPLOADS_DIR / stored_filename).write_bytes(raw)

            upload_id = db.insert_upload(
                {
                    "stored_filename": stored_filename,
                    "original_name": rel_name,
                    "file_type": parsed.get("file_type", "json"),
                    "detected_kind": parsed.get("detected_kind", "generic"),
                    "uploaded_by": "results-folder",
                    "raw_size_bytes": len(raw),
                    "qubits": parsed.get("qubits", []),
                    "query_numbers": parsed.get("query_numbers", []),
                    "cost": parsed.get("cost"),
                    "shots": parsed.get("shots"),
                    "summary": parsed.get("summary", {}),
                    "gemini_status": "running" if run_ai else "skipped",
                    "notes": f"Loaded from results/{rel_name}",
                }
            )

            if run_ai:
                digest = parser.build_compact_digest_for_ai(parsed, rel_name)
                ai_res = gemini_service.analyze_upload_with_gemini(
                    digest,
                    user_notes=f"Loaded from results/{rel_name}",
                    schematic_context=db.get_schematic(),
                )
                db.update_upload_analysis(
                    upload_id,
                    gemini_model=ai_res["model"],
                    gemini_status=ai_res["status"],
                    gemini_analysis=ai_res["analysis"],
                    gemini_error=ai_res["error"],
                )

            existing_names.add(rel_name)
            imported += 1
        except Exception as exc:
            errors.append(f"{rel_name}: {exc}")

    return {
        "ok": True,
        "results_dir": str(RESULTS_DIR),
        "imported": imported,
        "skipped": skipped,
        "errors": errors,
    }
