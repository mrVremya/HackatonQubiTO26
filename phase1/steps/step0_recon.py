"""Phase 1 Step 0: Free device reconnaissance (`dev.info()` -> `step0_recon/device_info.json`)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from phase1.context import (
    DEFAULT_PULSE_NS,
    Phase1Context,
    exists_artifact,
    extract_qubits_and_approx_freqs,
)
from phase1.storage import load_device_info, save_device_info

STEP_ID = 0
STEP_NAME = "step0_recon"
STEP_LABEL = "Device info (free)"
DEVICE_INFO_REL = f"{STEP_NAME}/device_info.json"
REL_PATHS = (DEVICE_INFO_REL,)


def build_dry_run_specs(
    info: dict[str, Any],
    *,
    pulse_ns: float = DEFAULT_PULSE_NS,
    resume_dir: Path | None = None,
) -> dict[str, Any]:
    """Build free dry-run specification for Step 0 (0 charged queries)."""
    del pulse_ns
    qubits, _ = extract_qubits_and_approx_freqs(info)
    done = 1 if exists_artifact(resume_dir, DEVICE_INFO_REL) else 0
    return {
        "step": str(STEP_ID),
        "name": STEP_NAME,
        "label": STEP_LABEL,
        "shots": 0,
        "measure": qubits,
        "ops_list": [],
        "skipped_queries": done,
        "files": list(REL_PATHS),
        "is_free_step": True,
    }


def has_saved_artifacts(ctx: Phase1Context) -> bool:
    return ctx.find_resume_file(DEVICE_INFO_REL) is not None


def run_step(ctx: Phase1Context, *, allow_live: bool = True) -> dict[str, Any]:
    """Fetch (or resume) public chip info and initialize qubit frequency/amplitude maps."""
    del allow_live  # Step 0 (dev.info) is always free
    existing = ctx.find_resume_file(DEVICE_INFO_REL)
    if existing is not None:
        info = load_device_info(existing)
        print(f"[Step 0] Loaded device_info from {existing}")
    else:
        info = ctx.dev.info()
        out_path = save_device_info(ctx.step_output_path(DEVICE_INFO_REL), info)
        print(f"[Step 0] Saved device_info to {out_path}")

    qubits, approx_freqs = extract_qubits_and_approx_freqs(info)
    ctx.info = info
    ctx.qubits = qubits
    ctx.approx_freqs = dict(approx_freqs)
    ctx.working_freqs = dict(approx_freqs)
    ctx.calibrated_freqs = dict(approx_freqs)
    ctx.pi_amp_coarse = {q: 0.4 for q in qubits}
    ctx.pi_amp = {q: 0.4 for q in qubits}
    ctx.pi2_amp = {q: 0.2 for q in qubits}
    ctx.mark_step_completed("0")
    return {"info": info, "qubits": qubits}
