"""SQLite persistence layer for the Artifact X-5 Dashboard."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DATA_DIR = Path(__file__).resolve().parent / "data"
UPLOADS_DIR = DATA_DIR / "uploads"
DB_PATH = DATA_DIR / "dashboard.db"


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def get_conn() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn


def init_db() -> None:
    conn = get_conn()
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS uploads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                stored_filename TEXT NOT NULL,
                original_name TEXT NOT NULL,
                file_type TEXT NOT NULL,
                detected_kind TEXT NOT NULL,
                uploaded_by TEXT DEFAULT '',
                uploaded_at TEXT NOT NULL,
                raw_size_bytes INTEGER DEFAULT 0,
                qubits_json TEXT DEFAULT '[]',
                query_numbers_json TEXT DEFAULT '[]',
                cost REAL,
                shots INTEGER,
                summary_json TEXT DEFAULT '{}',
                gemini_model TEXT DEFAULT '',
                gemini_status TEXT DEFAULT 'pending',
                gemini_analysis TEXT DEFAULT '',
                gemini_error TEXT DEFAULT '',
                extracted_findings_json TEXT DEFAULT '{}',
                notes TEXT DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS trials (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT 'Other',
                qubits_json TEXT DEFAULT '[]',
                status TEXT NOT NULL DEFAULT 'planned',
                query_numbers TEXT DEFAULT '',
                cost_q REAL DEFAULT 0.0,
                parameters_text TEXT DEFAULT '',
                outcome_notes TEXT DEFAULT '',
                author TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS checkpoints (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                summary TEXT DEFAULT '',
                ghz5_score REAL DEFAULT 0.0,
                w5_score REAL DEFAULT 0.0,
                total_q REAL DEFAULT 0.0,
                discovered_pairs_json TEXT DEFAULT '[]',
                key_findings_text TEXT DEFAULT '',
                author TEXT DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS qubit_knowledge (
                qubit_id INTEGER PRIMARY KEY,
                freq_ghz TEXT DEFAULT '',
                alpha_mhz TEXT DEFAULT '',
                t1_us TEXT DEFAULT '',
                t2_us TEXT DEFAULT '',
                drive_k TEXT DEFAULT '',
                flux_d TEXT DEFAULT '',
                readout_notes TEXT DEFAULT '',
                best_iq TEXT DEFAULT '',
                anomalies TEXT DEFAULT '',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS coupled_pairs (
                pair_key TEXT PRIMARY KEY,
                q_a INTEGER NOT NULL,
                q_b INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'unknown',
                notes TEXT DEFAULT '',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS syntheses (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                focus_prompt TEXT DEFAULT '',
                gemini_model TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'ok',
                full_markdown TEXT DEFAULT '',
                error_text TEXT DEFAULT '',
                input_stats_json TEXT DEFAULT '{}'
            );
            """
        )

        # Safe migration: add calibrated IQ reference center columns if missing
        existing_cols = {
            r["name"] for r in conn.execute("PRAGMA table_info(qubit_knowledge)").fetchall()
        }
        for col in ("c0_i", "c0_q", "c1_i", "c1_q"):
            if col not in existing_cols:
                conn.execute(f"ALTER TABLE qubit_knowledge ADD COLUMN {col} REAL")

        # Migrate existing DBs that lack best_iq
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(qubit_knowledge)").fetchall()}
        if "best_iq" not in cols:
            conn.execute("ALTER TABLE qubit_knowledge ADD COLUMN best_iq TEXT DEFAULT ''")

        # Seed Q0..Q4 rows if missing
        now = utc_now()
        for q in range(5):
            conn.execute(
                "INSERT OR IGNORE INTO qubit_knowledge (qubit_id, updated_at) VALUES (?, ?)",
                (q, now),
            )

        # Seed all 10 unordered pairs (0..4) if missing
        for a in range(5):
            for b in range(a + 1, 5):
                conn.execute(
                    """
                    INSERT OR IGNORE INTO coupled_pairs (pair_key, q_a, q_b, status, updated_at)
                    VALUES (?, ?, ?, 'unknown', ?)
                    """,
                    (f"{a}-{b}", a, b, now),
                )

        conn.commit()
    finally:
        conn.close()


def _parse_json(text: str | None, default: Any) -> Any:
    if not text:
        return default
    try:
        return json.loads(text)
    except Exception:
        return default


# ---------- Uploads ----------


def insert_upload(record: dict[str, Any]) -> int:
    conn = get_conn()
    try:
        cur = conn.execute(
            """
            INSERT INTO uploads (
                stored_filename, original_name, file_type, detected_kind,
                uploaded_by, uploaded_at, raw_size_bytes, qubits_json,
                query_numbers_json, cost, shots, summary_json,
                gemini_model, gemini_status, gemini_analysis, gemini_error,
                extracted_findings_json, notes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                record["stored_filename"],
                record["original_name"],
                record["file_type"],
                record["detected_kind"],
                record.get("uploaded_by", ""),
                record.get("uploaded_at", utc_now()),
                record.get("raw_size_bytes", 0),
                json.dumps(record.get("qubits", [])),
                json.dumps(record.get("query_numbers", [])),
                record.get("cost"),
                record.get("shots"),
                json.dumps(record.get("summary", {})),
                record.get("gemini_model", ""),
                record.get("gemini_status", "pending"),
                record.get("gemini_analysis", ""),
                record.get("gemini_error", ""),
                json.dumps(record.get("extracted_findings", {})),
                record.get("notes", ""),
            ),
        )
        conn.commit()
        return int(cur.lastrowid)
    finally:
        conn.close()


def update_upload_analysis(
    upload_id: int,
    *,
    gemini_model: str,
    gemini_status: str,
    gemini_analysis: str,
    gemini_error: str = "",
    extracted_findings: dict[str, Any] | None = None,
) -> None:
    conn = get_conn()
    try:
        conn.execute(
            """
            UPDATE uploads
            SET gemini_model = ?, gemini_status = ?, gemini_analysis = ?,
                gemini_error = ?, extracted_findings_json = ?
            WHERE id = ?
            """,
            (
                gemini_model,
                gemini_status,
                gemini_analysis,
                gemini_error,
                json.dumps(extracted_findings or {}),
                upload_id,
            ),
        )
        conn.commit()
    finally:
        conn.close()


def _row_to_upload(row: sqlite3.Row, include_summary: bool = True) -> dict[str, Any]:
    d = dict(row)
    out = {
        "id": d["id"],
        "stored_filename": d["stored_filename"],
        "original_name": d["original_name"],
        "file_type": d["file_type"],
        "detected_kind": d["detected_kind"],
        "uploaded_by": d["uploaded_by"],
        "uploaded_at": d["uploaded_at"],
        "raw_size_bytes": d["raw_size_bytes"],
        "qubits": _parse_json(d["qubits_json"], []),
        "query_numbers": _parse_json(d["query_numbers_json"], []),
        "cost": d["cost"],
        "shots": d["shots"],
        "gemini_model": d["gemini_model"],
        "gemini_status": d["gemini_status"],
        "gemini_analysis": d["gemini_analysis"],
        "gemini_error": d["gemini_error"],
        "extracted_findings": _parse_json(d["extracted_findings_json"], {}),
        "notes": d["notes"],
    }
    if include_summary:
        out["summary"] = _parse_json(d["summary_json"], {})
    return out


def list_uploads(include_summary: bool = False) -> list[dict[str, Any]]:
    conn = get_conn()
    try:
        rows = conn.execute("SELECT * FROM uploads ORDER BY id DESC").fetchall()
        return [_row_to_upload(r, include_summary=include_summary) for r in rows]
    finally:
        conn.close()


def get_upload(upload_id: int) -> dict[str, Any] | None:
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM uploads WHERE id = ?", (upload_id,)).fetchone()
        return _row_to_upload(row, include_summary=True) if row else None
    finally:
        conn.close()


def delete_upload(upload_id: int) -> bool:
    conn = get_conn()
    try:
        row = conn.execute(
            "SELECT stored_filename FROM uploads WHERE id = ?", (upload_id,)
        ).fetchone()
        if not row:
            return False
        stored = UPLOADS_DIR / row["stored_filename"]
        if stored.exists():
            stored.unlink(missing_ok=True)
        conn.execute("DELETE FROM uploads WHERE id = ?", (upload_id,))
        conn.commit()
        return True
    finally:
        conn.close()


# ---------- Trials ----------


def _row_to_trial(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["qubits"] = _parse_json(d.pop("qubits_json", "[]"), [])
    return d


def list_trials() -> list[dict[str, Any]]:
    conn = get_conn()
    try:
        rows = conn.execute("SELECT * FROM trials ORDER BY id DESC").fetchall()
        return [_row_to_trial(r) for r in rows]
    finally:
        conn.close()


def create_trial(data: dict[str, Any]) -> dict[str, Any]:
    now = utc_now()
    conn = get_conn()
    try:
        cur = conn.execute(
            """
            INSERT INTO trials (
                title, category, qubits_json, status, query_numbers,
                cost_q, parameters_text, outcome_notes, author, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                data["title"].strip(),
                data.get("category", "Other"),
                json.dumps(data.get("qubits", [])),
                data.get("status", "planned"),
                data.get("query_numbers", ""),
                float(data.get("cost_q") or 0.0),
                data.get("parameters_text", ""),
                data.get("outcome_notes", ""),
                data.get("author", ""),
                now,
                now,
            ),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM trials WHERE id = ?", (cur.lastrowid,)).fetchone()
        return _row_to_trial(row)
    finally:
        conn.close()


def update_trial(trial_id: int, data: dict[str, Any]) -> dict[str, Any] | None:
    conn = get_conn()
    try:
        existing = conn.execute("SELECT * FROM trials WHERE id = ?", (trial_id,)).fetchone()
        if not existing:
            return None
        cur_d = _row_to_trial(existing)
        conn.execute(
            """
            UPDATE trials
            SET title = ?, category = ?, qubits_json = ?, status = ?,
                query_numbers = ?, cost_q = ?, parameters_text = ?,
                outcome_notes = ?, author = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                data.get("title", cur_d["title"]).strip(),
                data.get("category", cur_d["category"]),
                json.dumps(data.get("qubits", cur_d["qubits"])),
                data.get("status", cur_d["status"]),
                data.get("query_numbers", cur_d["query_numbers"]),
                float(data.get("cost_q", cur_d["cost_q"]) or 0.0),
                data.get("parameters_text", cur_d["parameters_text"]),
                data.get("outcome_notes", cur_d["outcome_notes"]),
                data.get("author", cur_d["author"]),
                utc_now(),
                trial_id,
            ),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM trials WHERE id = ?", (trial_id,)).fetchone()
        return _row_to_trial(row)
    finally:
        conn.close()


def delete_trial(trial_id: int) -> bool:
    conn = get_conn()
    try:
        cur = conn.execute("DELETE FROM trials WHERE id = ?", (trial_id,))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


# ---------- Checkpoints ----------


def _row_to_checkpoint(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["discovered_pairs"] = _parse_json(d.pop("discovered_pairs_json", "[]"), [])
    return d


def list_checkpoints() -> list[dict[str, Any]]:
    conn = get_conn()
    try:
        rows = conn.execute("SELECT * FROM checkpoints ORDER BY id DESC").fetchall()
        return [_row_to_checkpoint(r) for r in rows]
    finally:
        conn.close()


def create_checkpoint(data: dict[str, Any]) -> dict[str, Any]:
    now = utc_now()
    conn = get_conn()
    try:
        cur = conn.execute(
            """
            INSERT INTO checkpoints (
                title, summary, ghz5_score, w5_score, total_q,
                discovered_pairs_json, key_findings_text, author, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                data["title"].strip(),
                data.get("summary", ""),
                float(data.get("ghz5_score") or 0.0),
                float(data.get("w5_score") or 0.0),
                float(data.get("total_q") or 0.0),
                json.dumps(data.get("discovered_pairs", [])),
                data.get("key_findings_text", ""),
                data.get("author", ""),
                now,
            ),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM checkpoints WHERE id = ?", (cur.lastrowid,)).fetchone()
        return _row_to_checkpoint(row)
    finally:
        conn.close()


def delete_checkpoint(cp_id: int) -> bool:
    conn = get_conn()
    try:
        cur = conn.execute("DELETE FROM checkpoints WHERE id = ?", (cp_id,))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


# ---------- Schematic Knowledge (Qubits & Coupled Pairs) ----------


def get_schematic() -> dict[str, Any]:
    conn = get_conn()
    try:
        qubits = [
            dict(r)
            for r in conn.execute("SELECT * FROM qubit_knowledge ORDER BY qubit_id ASC").fetchall()
        ]
        pairs = [
            dict(r)
            for r in conn.execute("SELECT * FROM coupled_pairs ORDER BY q_a ASC, q_b ASC").fetchall()
        ]
        return {"qubits": qubits, "pairs": pairs}
    finally:
        conn.close()


def update_qubit_knowledge(qubit_id: int, data: dict[str, Any]) -> dict[str, Any] | None:
    if qubit_id < 0 or qubit_id > 4:
        return None
    conn = get_conn()
    try:
        existing = conn.execute(
            "SELECT * FROM qubit_knowledge WHERE qubit_id = ?", (qubit_id,)
        ).fetchone()
        if not existing:
            return None
        cur_d = dict(existing)

        def _opt_float(key: str) -> float | None:
            if key not in data:
                return cur_d.get(key)
            val = data[key]
            if val is None or val == "":
                return None
            try:
                return float(val)
            except Exception:
                return cur_d.get(key)

        conn.execute(
            """
            UPDATE qubit_knowledge
            SET freq_ghz = ?, alpha_mhz = ?, t1_us = ?, t2_us = ?,
                drive_k = ?, flux_d = ?, readout_notes = ?, best_iq = ?, anomalies = ?,
                c0_i = ?, c0_q = ?, c1_i = ?, c1_q = ?, updated_at = ?
            WHERE qubit_id = ?
            """,
            (
                str(data.get("freq_ghz", cur_d["freq_ghz"])),
                str(data.get("alpha_mhz", cur_d["alpha_mhz"])),
                str(data.get("t1_us", cur_d["t1_us"])),
                str(data.get("t2_us", cur_d["t2_us"])),
                str(data.get("drive_k", cur_d["drive_k"])),
                str(data.get("flux_d", cur_d["flux_d"])),
                str(data.get("readout_notes", cur_d["readout_notes"])),
                str(data.get("best_iq", cur_d.get("best_iq", ""))),
                str(data.get("anomalies", cur_d["anomalies"])),
                _opt_float("c0_i"),
                _opt_float("c0_q"),
                _opt_float("c1_i"),
                _opt_float("c1_q"),
                utc_now(),
                qubit_id,
            ),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM qubit_knowledge WHERE qubit_id = ?", (qubit_id,)
        ).fetchone()
        return dict(row)
    finally:
        conn.close()


def update_coupled_pair(q_a: int, q_b: int, status: str, notes: str = "") -> dict[str, Any] | None:
    a, b = sorted((int(q_a), int(q_b)))
    if a == b or a < 0 or b > 4:
        return None
    key = f"{a}-{b}"
    conn = get_conn()
    try:
        conn.execute(
            """
            UPDATE coupled_pairs
            SET status = ?, notes = ?, updated_at = ?
            WHERE pair_key = ?
            """,
            (status, notes, utc_now(), key),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM coupled_pairs WHERE pair_key = ?", (key,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


# ---------- Syntheses ----------


def insert_synthesis(
    *,
    focus_prompt: str,
    gemini_model: str,
    status: str,
    full_markdown: str,
    error_text: str = "",
    input_stats: dict[str, Any] | None = None,
) -> dict[str, Any]:
    now = utc_now()
    conn = get_conn()
    try:
        cur = conn.execute(
            """
            INSERT INTO syntheses (
                created_at, focus_prompt, gemini_model, status,
                full_markdown, error_text, input_stats_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                now,
                focus_prompt,
                gemini_model,
                status,
                full_markdown,
                error_text,
                json.dumps(input_stats or {}),
            ),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM syntheses WHERE id = ?", (cur.lastrowid,)).fetchone()
        d = dict(row)
        d["input_stats"] = _parse_json(d.pop("input_stats_json", "{}"), {})
        return d
    finally:
        conn.close()


def list_syntheses(limit: int = 20) -> list[dict[str, Any]]:
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT * FROM syntheses ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["input_stats"] = _parse_json(d.pop("input_stats_json", "{}"), {})
            out.append(d)
        return out
    finally:
        conn.close()


def get_synthesis(synth_id: int) -> dict[str, Any] | None:
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM syntheses WHERE id = ?", (synth_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["input_stats"] = _parse_json(d.pop("input_stats_json", "{}"), {})
        return d
    finally:
        conn.close()


def delete_synthesis(synth_id: int) -> bool:
    conn = get_conn()
    try:
        cur = conn.execute("DELETE FROM syntheses WHERE id = ?", (synth_id,))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()
