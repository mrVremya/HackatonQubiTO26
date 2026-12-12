"""Phase 1 Step 1: |0> ground-state readout baseline (`step1_ground/ground_baseline.json`)."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np

from phase1.context import (
    BASELINE_SHOTS,
    DEFAULT_PULSE_NS,
    Phase1Context,
    exists_artifact,
    extract_qubits_and_approx_freqs,
)
from phase1.storage import load_experiment, save_single_experiment

STEP_ID = 1
STEP_NAME = "step1_ground"
STEP_LABEL = "|0> baseline"
GROUND_REL = f"{STEP_NAME}/ground_baseline.json"
REL_PATHS = (GROUND_REL,)


def build_dry_run_specs(
    info: dict[str, Any],
    *,
    pulse_ns: float = DEFAULT_PULSE_NS,
    resume_dir: Path | None = None,
) -> dict[str, Any]:
    """Build free dry-run quote specification for Step 1."""
    del pulse_ns
    qubits, _ = extract_qubits_and_approx_freqs(info)
    done = 1 if exists_artifact(resume_dir, GROUND_REL) else 0
    return {
        "step": str(STEP_ID),
        "name": STEP_NAME,
        "label": STEP_LABEL,
        "shots": BASELINE_SHOTS,
        "measure": qubits,
        "ops_list": [] if done else [[]],
        "skipped_queries": done,
        "files": list(REL_PATHS),
    }


def has_saved_artifacts(ctx: Phase1Context) -> bool:
    return ctx.find_resume_file(GROUND_REL) is not None


def run_step(ctx: Phase1Context, *, allow_live: bool = True) -> dict[str, Any]:
    """Measure |0> IQ clouds across all qubits (300 shots) and compute per-qubit centers/spreads."""
    existing = ctx.find_resume_file(GROUND_REL)
    if existing is not None:
        loaded = load_experiment(existing)
        res = loaded["result"]
        ctx.record_query_number(res.query_number)
        print(f"[Step 1] Resumed |0> baseline from {existing} (query #{res.query_number})")
    else:
        if not allow_live:
            raise RuntimeError(
                f"Prerequisite Step 1 ({GROUND_REL}) is missing; cannot execute in read-only mode."
            )
        ops: list[dict[str, Any]] = []
        res = ctx.guarded_run(ops, ctx.qubits, BASELINE_SHOTS)
        out_path = save_single_experiment(
            ctx.step_output_path(GROUND_REL),
            res,
            ops,
            metadata={"step": STEP_ID, "label": "ground_baseline", "shots": BASELINE_SHOTS},
        )
        print(f"[Step 1] Saved |0> baseline to {out_path}")

    ctx.res_ground = res
    for q in ctx.qubits:
        z0 = res[q]
        ctx.c0[q] = complex(np.mean(z0))
        var_i = float(np.var(z0.real, ddof=1)) if len(z0) > 1 else 0.0
        var_q = float(np.var(z0.imag, ddof=1)) if len(z0) > 1 else 0.0
        ctx.sigma0[q] = math.sqrt(max(0.5 * (var_i + var_q), 0.0))

    ctx.mark_step_completed("1")
    return {"result": res, "c0": dict(ctx.c0), "sigma0": dict(ctx.sigma0)}
