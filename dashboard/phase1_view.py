"""Phase 1 per-step analysis integration using phase1/analysis.py."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from phase1 import analysis as p1_analysis

REPO_ROOT = Path(__file__).resolve().parent.parent
PHASE1_RESULTS_DIR = REPO_ROOT / "results" / "phase1"


def list_phase1_runs() -> list[dict[str, Any]]:
    if not PHASE1_RESULTS_DIR.exists():
        return []
    runs = []
    for d in sorted(PHASE1_RESULTS_DIR.iterdir(), reverse=True):
        if not d.is_dir():
            continue
        steps = sorted(p.name for p in d.iterdir() if p.is_dir() and p.name.startswith("step"))
        has_summary = (d / "phase1_summary.json").exists()
        runs.append(
            {
                "name": d.name,
                "steps": steps,
                "has_summary": has_summary,
            }
        )
    return runs


def _safe_load_json(path: Path) -> Any:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _recompute_iq_classifier_from_steps(run_dir: Path) -> dict[str, Any]:
    """Run phase1.analysis.fit_iq_classifier on step1_ground + step3_excited if available."""
    s1_dir = run_dir / "step1_ground"
    s3_dir = run_dir / "step3_excited"
    if not (s1_dir.exists() and s3_dir.exists()):
        return {}

    out: dict[str, Any] = {}
    for q in range(5):
        f0 = s1_dir / f"q{q}_ground.json"
        f1 = s3_dir / f"q{q}_excited.json"
        if not (f0.exists() and f1.exists()):
            continue
        d0 = _safe_load_json(f0)
        d1 = _safe_load_json(f1)
        if not (isinstance(d0, dict) and isinstance(d1, dict)):
            continue
        try:
            iq0 = np.asarray(d0.get("i", [[]])[0], dtype=float) + 1j * np.asarray(d0.get("q", [[]])[0], dtype=float)
            iq1 = np.asarray(d1.get("i", [[]])[0], dtype=float) + 1j * np.asarray(d1.get("q", [[]])[0], dtype=float)
            if len(iq0) > 0 and len(iq1) > 0:
                out[f"Q{q}"] = p1_analysis.fit_iq_classifier(iq0, iq1)
        except Exception as exc:
            out[f"Q{q}"] = {"error": str(exc)}
    return out


def get_phase1_run_analysis(run_name: str) -> dict[str, Any]:
    run_dir = PHASE1_RESULTS_DIR / run_name
    if not run_dir.exists() or not run_dir.is_dir():
        raise FileNotFoundError(f"Phase 1 run '{run_name}' not found")

    summary = _safe_load_json(run_dir / "phase1_summary.json") or {}
    steps_dirs = sorted(p.name for p in run_dir.iterdir() if p.is_dir() and p.name.startswith("step"))

    # Build structured per-step view
    steps: list[dict[str, Any]] = []

    # Step 0: Recon
    recon_data = summary.get("step0_recon") or _safe_load_json(run_dir / "step0_recon" / "device_info.json")
    if recon_data or "step0_recon" in steps_dirs:
        steps.append(
            {
                "step": "step0_recon",
                "title": "Step 0 · Device Recon",
                "function": "dev.info() / dev.status()",
                "data": recon_data or {},
            }
        )

    # Step 1 & 3: IQ Classifier (using phase1.analysis.fit_iq_classifier)
    iq_clf = _recompute_iq_classifier_from_steps(run_dir)
    if not iq_clf and summary.get("qubits"):
        iq_clf = {
            f"Q{q}": info.get("iq_classifier", {})
            for q, info in summary.get("qubits", {}).items()
            if isinstance(info, dict) and info.get("iq_classifier")
        }
    if iq_clf or "step1_ground" in steps_dirs or "step3_excited" in steps_dirs:
        steps.append(
            {
                "step": "step1_3_iq_classifier",
                "title": "Step 1 & 3 · 2D Gaussian IQ Classifier",
                "function": "phase1.analysis.fit_iq_classifier(iq0, iq1)",
                "data": iq_clf,
            }
        )

    # Step 2: Coarse Rabi
    rabi_coarse = summary.get("step2_rabi_coarse") or {}
    if not rabi_coarse and summary.get("qubits"):
        rabi_coarse = {
            f"Q{q}": info.get("coarse_rabi_fit", {})
            for q, info in summary.get("qubits", {}).items()
            if isinstance(info, dict) and info.get("coarse_rabi_fit")
        }
    if rabi_coarse or "step2_rabi_coarse" in steps_dirs:
        steps.append(
            {
                "step": "step2_rabi_coarse",
                "title": "Step 2 · Coarse Rabi Sweep",
                "function": "phase1.analysis.fit_rabi_cosine(...)",
                "data": rabi_coarse,
            }
        )

    # Step 4: Quadrature Ramsey
    ramsey = summary.get("step4_ramsey") or {}
    if not ramsey and summary.get("qubits"):
        ramsey = {
            f"Q{q}": info.get("ramsey_fit", {})
            for q, info in summary.get("qubits", {}).items()
            if isinstance(info, dict) and info.get("ramsey_fit")
        }
    if ramsey or "step4_ramsey" in steps_dirs:
        steps.append(
            {
                "step": "step4_ramsey",
                "title": "Step 4 · Quadrature Ramsey",
                "function": "phase1.analysis.fit_quadrature_ramsey(...)",
                "data": ramsey,
            }
        )

    # Step 5: Refined Rabi
    rabi_ref = summary.get("step5_rabi_refined") or {}
    if not rabi_ref and summary.get("qubits"):
        rabi_ref = {
            f"Q{q}": info.get("refined_rabi_fit", {})
            for q, info in summary.get("qubits", {}).items()
            if isinstance(info, dict) and info.get("refined_rabi_fit")
        }
    if rabi_ref or "step5_rabi_refined" in steps_dirs:
        steps.append(
            {
                "step": "step5_rabi_refined",
                "title": "Step 5 · Refined Rabi",
                "function": "phase1.analysis.fit_refined_rabi(...)",
                "data": rabi_ref,
            }
        )

    # Step 6: T1 Decay
    t1_data = summary.get("step6_t1") or {}
    if not t1_data and summary.get("qubits"):
        t1_data = {
            f"Q{q}": info.get("t1_fit", {})
            for q, info in summary.get("qubits", {}).items()
            if isinstance(info, dict) and info.get("t1_fit")
        }
    if t1_data or "step6_t1" in steps_dirs:
        steps.append(
            {
                "step": "step6_t1",
                "title": "Step 6 · T1 Relaxation Decay",
                "function": "phase1.analysis.fit_t1_decay(...)",
                "data": t1_data,
            }
        )

    return {
        "run_name": run_name,
        "steps_dirs": steps_dirs,
        "has_summary": bool(summary),
        "steps": steps,
    }
