"""Smart parser for Artifact X-5 Alien Quantum Chip result files (JSON, CSV, NPZ, TXT)."""

from __future__ import annotations

import csv
import io
import json
import math
from typing import Any

import numpy as np

MAX_SCATTER_PTS = 400


def _clean_float(val: Any) -> float | None:
    try:
        f = float(val)
        return f if math.isfinite(f) else None
    except Exception:
        return None


def _compute_iq_stats(i_arr: np.ndarray, q_arr: np.ndarray) -> dict[str, Any]:
    """Compute compact physical statistics for a 1D array of IQ shots."""
    i_vals = np.asarray(i_arr, dtype=float).ravel()
    q_vals = np.asarray(q_arr, dtype=float).ravel()
    n = int(min(len(i_vals), len(q_vals)))
    if n == 0:
        return {"shots": 0}
    i_vals = i_vals[:n]
    q_vals = q_vals[:n]

    mean_i = float(np.mean(i_vals))
    mean_q = float(np.mean(q_vals))
    std_i = float(np.std(i_vals))
    std_q = float(np.std(q_vals))
    mag = np.hypot(i_vals, q_vals)
    mean_mag = float(np.mean(mag))
    phase_rad = float(np.arctan2(mean_q, mean_i))

    # 2D covariance eigenvalue ratio (detects elongation / bimodal |0>-|1> separation)
    elongation = 1.0
    if n >= 5:
        pts = np.vstack([i_vals - mean_i, q_vals - mean_q])
        cov = np.cov(pts)
        eigvals = np.linalg.eigvalsh(cov)
        if eigvals[0] > 1e-12:
            elongation = float(math.sqrt(max(eigvals[1], 0.0) / eigvals[0]))

    # Downsample scatter points for fast UI rendering
    step = max(1, n // MAX_SCATTER_PTS)
    scatter_i = [round(float(x), 5) for x in i_vals[::step][:MAX_SCATTER_PTS]]
    scatter_q = [round(float(x), 5) for x in q_vals[::step][:MAX_SCATTER_PTS]]

    return {
        "shots": n,
        "mean_i": round(mean_i, 5),
        "mean_q": round(mean_q, 5),
        "std_i": round(std_i, 5),
        "std_q": round(std_q, 5),
        "mean_mag": round(mean_mag, 5),
        "phase_rad": round(phase_rad, 4),
        "elongation_ratio": round(elongation, 3),
        "scatter_i": scatter_i,
        "scatter_q": scatter_q,
    }


def _extract_iq_block(block: dict[str, Any]) -> dict[str, Any] | None:
    """Recognize {'qubits': [...], 'i': [[...]], 'q': [[...]]}."""
    if not isinstance(block, dict):
        return None
    if "qubits" in block and "i" in block and "q" in block:
        qubits = [int(q) for q in block["qubits"]]
        i_raw = block["i"]
        q_raw = block["q"]
        # Handle 1D (single qubit) or 2D (multi-qubit) arrays
        if qubits and i_raw and not isinstance(i_raw[0], (list, tuple)):
            i_raw = [i_raw]
            q_raw = [q_raw]
        per_qubit = {}
        total_shots = 0
        for idx, q in enumerate(qubits):
            if idx < len(i_raw) and idx < len(q_raw):
                st = _compute_iq_stats(i_raw[idx], q_raw[idx])
                per_qubit[str(q)] = st
                total_shots = max(total_shots, st.get("shots", 0))
        return {"qubits": qubits, "shots": total_shots, "per_qubit": per_qubit}
    return None


def _parse_json_payload(data: Any) -> dict[str, Any]:
    """Classify and summarize any JSON file from the Alien Quantum Chip."""
    out: dict[str, Any] = {
        "detected_kind": "generic_json",
        "qubits": [],
        "query_numbers": [],
        "cost": None,
        "shots": None,
        "summary": {},
        "auto_knowledge": {},
    }

    # Case 1: Single experiment response {"query_number", "cost", "result": {"qubits", "i", "q"}}
    if isinstance(data, dict) and isinstance(data.get("result"), dict):
        iq_info = _extract_iq_block(data["result"])
        if iq_info:
            out["detected_kind"] = "experiment"
            out["qubits"] = iq_info["qubits"]
            out["shots"] = iq_info["shots"]
            if data.get("query_number") is not None:
                out["query_numbers"] = [int(data["query_number"])]
            out["cost"] = _clean_float(data.get("cost"))
            out["summary"] = {
                "kind": "experiment",
                "query_number": data.get("query_number"),
                "cost": out["cost"],
                "query_cost_total": _clean_float(data.get("query_cost_total")),
                "operations": data.get("operations") or data.get("request", {}).get("operations"),
                "per_qubit": iq_info["per_qubit"],
            }
            return out

    # Case 2: Raw IQ result {"qubits": [...], "i": [...], "q": [...]}
    if isinstance(data, dict):
        iq_info = _extract_iq_block(data)
        if iq_info:
            out["detected_kind"] = "experiment"
            out["qubits"] = iq_info["qubits"]
            out["shots"] = iq_info["shots"]
            if data.get("query_number") is not None:
                out["query_numbers"] = [int(data["query_number"])]
            out["cost"] = _clean_float(data.get("cost"))
            out["summary"] = {
                "kind": "experiment",
                "query_number": data.get("query_number"),
                "cost": out["cost"],
                "operations": data.get("operations"),
                "per_qubit": iq_info["per_qubit"],
            }
            return out

    # Case 3: Calibration report {"report": {"parameter", "value", "uncertainty"}}
    if isinstance(data, dict) and isinstance(data.get("report"), dict) and "parameter" in data["report"]:
        rep = data["report"]
        param = str(rep.get("parameter", ""))
        out["detected_kind"] = "calibration"
        if param.startswith("q") and len(param) >= 2 and param[1].isdigit():
            out["qubits"] = [int(param[1])]
        if data.get("query_number") is not None:
            out["query_numbers"] = [int(data["query_number"])]
        out["cost"] = _clean_float(data.get("cost"))
        out["summary"] = {
            "kind": "calibration",
            "report": rep,
            "query_number": data.get("query_number"),
            "cost": out["cost"],
        }
        out["auto_knowledge"] = {"calibration_report": rep}
        return out

    # Case 4: Device info {"approx_frequencies_ghz": [...], "n_qubits": ...}
    if isinstance(data, dict) and "approx_frequencies_ghz" in data:
        freqs = data.get("approx_frequencies_ghz", [])
        out["detected_kind"] = "device_info"
        out["qubits"] = list(range(len(freqs)))
        out["summary"] = {
            "kind": "device_info",
            "name": data.get("name"),
            "n_qubits": data.get("n_qubits", len(freqs)),
            "approx_frequencies_ghz": freqs,
            "nominal_cz_duration_ns": data.get("nominal_cz_duration_ns"),
            "calibration_parameters": data.get("calibration_parameters", []),
            "tasks": data.get("tasks", []),
            "notes": data.get("notes", ""),
        }
        out["auto_knowledge"] = {"approx_frequencies_ghz": freqs}
        return out

    # Case 5: Task submission {"task_id": "ghz5"|"w5", "score": ...}
    if isinstance(data, dict) and "task_id" in data and "score" in data:
        out["detected_kind"] = "task_submission"
        out["qubits"] = [0, 1, 2, 3, 4]
        if data.get("query_number") is not None:
            out["query_numbers"] = [int(data["query_number"])]
        out["cost"] = _clean_float(data.get("cost"))
        out["summary"] = {
            "kind": "task_submission",
            "task_id": data.get("task_id"),
            "score": _clean_float(data.get("score")),
            "best_score": _clean_float(data.get("best_score")),
            "cost": out["cost"],
            "operations": data.get("operations"),
        }
        return out

    # Case 6: Discovery report {"estimates": ..., "claims": ...}
    if isinstance(data, dict) and ("estimates" in data or "claims" in data):
        out["detected_kind"] = "discovery_report"
        out["summary"] = {
            "kind": "discovery_report",
            "estimates": data.get("estimates", {}),
            "claims": data.get("claims", {}),
        }
        return out

    # Case 7: Sweep or list of experiments / history items
    items = None
    sweep_x = None
    sweep_x_label = "point_index"
    if isinstance(data, list) and data and isinstance(data[0], dict):
        items = data
    elif isinstance(data, dict):
        for key in ("results", "experiments", "sweep", "points", "data"):
            if isinstance(data.get(key), list) and data[key] and isinstance(data[key][0], dict):
                items = data[key]
                break
        for xk in ("amplitudes", "frequencies_ghz", "frequencies", "durations_ns", "durations", "fluxes", "phases_rad", "x"):
            if isinstance(data.get(xk), list):
                sweep_x = data[xk]
                sweep_x_label = xk
                break

    if items:
        # Check if items contain IQ blocks (sweep!)
        sweep_points = []
        all_qubits: set[int] = set()
        qnums: list[int] = []
        total_cost = 0.0
        has_cost = False
        max_shots = 0

        for idx, item in enumerate(items):
            iq_block = _extract_iq_block(item.get("result") if isinstance(item.get("result"), dict) else item)
            if item.get("query_number") is not None:
                qnums.append(int(item["query_number"]))
            c = _clean_float(item.get("cost"))
            if c is not None:
                total_cost += c
                has_cost = True
            if iq_block:
                all_qubits.update(iq_block["qubits"])
                max_shots = max(max_shots, iq_block["shots"])
                x_val = sweep_x[idx] if (sweep_x and idx < len(sweep_x)) else item.get("x", item.get("amplitude", item.get("frequency_ghz", item.get("duration_ns", item.get("flux", idx)))))
                pt_means = {
                    q: {
                        "mean_i": st["mean_i"],
                        "mean_q": st["mean_q"],
                        "std_i": st["std_i"],
                        "std_q": st["std_q"],
                        "mean_mag": st["mean_mag"],
                    }
                    for q, st in iq_block["per_qubit"].items()
                }
                sweep_points.append({"x": x_val, "query_number": item.get("query_number"), "means": pt_means})

        if sweep_points:
            out["detected_kind"] = "sweep"
            out["qubits"] = sorted(all_qubits)
            out["query_numbers"] = qnums
            out["cost"] = round(total_cost, 4) if has_cost else None
            out["shots"] = max_shots
            out["summary"] = {
                "kind": "sweep",
                "x_label": sweep_x_label,
                "n_points": len(sweep_points),
                "qubits": sorted(all_qubits),
                "total_cost": out["cost"],
                "sweep_points": sweep_points[:300],
            }
            return out

        # Otherwise might be a query history list from dev.history()
        if any("query_number" in it and "kind" in it for it in items):
            out["detected_kind"] = "history"
            out["query_numbers"] = [int(it["query_number"]) for it in items if it.get("query_number") is not None]
            out["cost"] = round(total_cost, 4) if has_cost else None
            out["summary"] = {
                "kind": "history",
                "count": len(items),
                "total_cost": out["cost"],
                "entries": items[:100],
            }
            return out

    # Fallback: generic JSON
    out["summary"] = {
        "kind": "generic_json",
        "top_keys": list(data.keys())[:30] if isinstance(data, dict) else f"list[{len(data)}]",
        "preview": json.dumps(data, indent=2)[:4000],
    }
    return out


def parse_uploaded_bytes(filename: str, raw: bytes) -> dict[str, Any]:
    """Parse JSON, CSV, NPZ, or TXT bytes into a normalized structure for DB & UI."""
    lower = filename.lower()

    if lower.endswith(".json"):
        data = json.loads(raw.decode("utf-8"))
        parsed = _parse_json_payload(data)
        parsed["file_type"] = "json"
        return parsed

    if lower.endswith(".npz"):
        buf = io.BytesIO(raw)
        npz = np.load(buf, allow_pickle=False)
        keys = list(npz.files)
        arrays_info = {}
        for k in keys:
            arr = npz[k]
            arrays_info[k] = {
                "shape": list(arr.shape),
                "dtype": str(arr.dtype),
                "min": _clean_float(np.min(arr.real)) if arr.size else None,
                "max": _clean_float(np.max(arr.real)) if arr.size else None,
                "mean": _clean_float(np.mean(arr.real)) if arr.size else None,
            }
        return {
            "file_type": "npz",
            "detected_kind": "numpy_archive",
            "qubits": [],
            "query_numbers": [],
            "cost": None,
            "shots": None,
            "summary": {"kind": "numpy_archive", "keys": keys, "arrays": arrays_info},
            "auto_knowledge": {},
        }

    if lower.endswith(".csv") or lower.endswith(".tsv"):
        text = raw.decode("utf-8", errors="replace")
        delim = "\t" if lower.endswith(".tsv") else ","
        reader = csv.DictReader(io.StringIO(text), delimiter=delim)
        rows = list(reader)
        return {
            "file_type": "csv",
            "detected_kind": "table",
            "qubits": [],
            "query_numbers": [],
            "cost": None,
            "shots": None,
            "summary": {
                "kind": "table",
                "columns": reader.fieldnames or [],
                "row_count": len(rows),
                "sample_rows": rows[:50],
            },
            "auto_knowledge": {},
        }

    # Try JSON even if extension is .txt or unknown
    text = raw.decode("utf-8", errors="replace").strip()
    try:
        data = json.loads(text)
        parsed = _parse_json_payload(data)
        parsed["file_type"] = "json"
        return parsed
    except Exception:
        pass

    return {
        "file_type": "text",
        "detected_kind": "text_log",
        "qubits": [],
        "query_numbers": [],
        "cost": None,
        "shots": None,
        "summary": {
            "kind": "text_log",
            "char_count": len(text),
            "preview": text[:6000],
        },
        "auto_knowledge": {},
    }


def build_compact_digest_for_ai(parsed: dict[str, Any], filename: str) -> str:
    """Create a token-efficient summary of parsed data (stripping huge raw scatter arrays)."""
    summary = json.loads(json.dumps(parsed.get("summary", {})))
    # Strip scatter_i / scatter_q from per_qubit so Gemini gets clean stats without 800-float bloat
    if isinstance(summary, dict) and isinstance(summary.get("per_qubit"), dict):
        for q, st in summary["per_qubit"].items():
            if isinstance(st, dict):
                st.pop("scatter_i", None)
                st.pop("scatter_q", None)
    if isinstance(summary, dict) and isinstance(summary.get("sweep_points"), list):
        pts = summary["sweep_points"]
        if len(pts) > 60:
            step = max(1, len(pts) // 60)
            summary["sweep_points"] = pts[::step]
            summary["note"] = f"Downsampled from {len(pts)} points for prompt efficiency"

    payload = {
        "filename": filename,
        "detected_kind": parsed.get("detected_kind"),
        "qubits": parsed.get("qubits"),
        "query_numbers": parsed.get("query_numbers"),
        "cost_q": parsed.get("cost"),
        "shots": parsed.get("shots"),
        "summary": summary,
    }
    return json.dumps(payload, indent=2)[:18000]


def extract_best_iq_updates(parsed: dict[str, Any]) -> dict[int, str]:
    """Extract compact best-IQ summary strings per qubit from parsed experiment/sweep data."""
    summary = parsed.get("summary") or {}
    kind = summary.get("kind")
    updates: dict[int, str] = {}

    if kind == "experiment" and isinstance(summary.get("per_qubit"), dict):
        for q_str, st in summary["per_qubit"].items():
            try:
                qid = int(q_str)
            except Exception:
                continue
            if not isinstance(st, dict) or st.get("shots", 0) == 0:
                continue
            updates[qid] = (
                f"mean=({st.get('mean_i')}, {st.get('mean_q')}) "
                f"elong={st.get('elongation_ratio')} ({st.get('shots')} shots)"
            )
    elif kind == "sweep" and isinstance(summary.get("sweep_points"), list):
        pts = summary["sweep_points"]
        for qid in summary.get("qubits") or []:
            q_str = str(qid)
            vals = []
            for p in pts:
                m = (p.get("means") or {}).get(q_str)
                if m and m.get("mean_i") is not None and m.get("mean_q") is not None:
                    vals.append((p.get("x"), float(m["mean_i"]), float(m["mean_q"]), float(m.get("mean_mag") or 0.0)))
            if vals:
                best_pt = max(vals, key=lambda v: v[3])
                min_pt = min(vals, key=lambda v: v[3])
                span = math.hypot(best_pt[1] - min_pt[1], best_pt[2] - min_pt[2])
                updates[int(qid)] = (
                    f"ΔIQ={span:.3f} | max=({best_pt[1]:.3f}, {best_pt[2]:.3f}) @ x={best_pt[0]}"
                )
    return updates
