"""Phase 1 Step 3: |1> excited-state baseline & 2D Gaussian IQ classifiers (`step3_excited/excited_baseline.json`)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from phase1.analysis import fit_iq_classifier
from phase1.context import (
    BASELINE_SHOTS,
    DEFAULT_PULSE_NS,
    Phase1Context,
    build_parallel_pulses,
    exists_artifact,
    extract_qubits_and_approx_freqs,
)
from phase1.storage import load_experiment, save_single_experiment

STEP_ID = 3
STEP_NAME = "step3_excited"
STEP_LABEL = "|1> baseline"
EXCITED_REL = f"{STEP_NAME}/excited_baseline.json"
REL_PATHS = (EXCITED_REL,)


def build_dry_run_specs(
    info: dict[str, Any],
    *,
    pulse_ns: float = DEFAULT_PULSE_NS,
    resume_dir: Path | None = None,
) -> dict[str, Any]:
    """Build free dry-run quote specification for Step 3."""
    qubits, freqs = extract_qubits_and_approx_freqs(info)
    done = 1 if exists_artifact(resume_dir, EXCITED_REL) else 0
    nom_pi = {q: 0.4 for q in qubits}
    ops_list = [] if done else [build_parallel_pulses(qubits, nom_pi, freqs, duration_ns=pulse_ns)]
    return {
        "step": str(STEP_ID),
        "name": STEP_NAME,
        "label": STEP_LABEL,
        "shots": BASELINE_SHOTS,
        "measure": qubits,
        "ops_list": ops_list,
        "skipped_queries": done,
        "files": list(REL_PATHS),
    }


def has_saved_artifacts(ctx: Phase1Context) -> bool:
    return ctx.find_resume_file(EXCITED_REL) is not None


def run_step(ctx: Phase1Context, *, allow_live: bool = True) -> dict[str, Any]:
    """Run (or resume) |1> baseline with coarse pi-pulses and fit per-qubit IQ classifiers."""
    if ctx.res_ground is None:
        raise RuntimeError("Step 3 requires Step 1 (|0> baseline) results.")

    existing = ctx.find_resume_file(EXCITED_REL)
    if existing is not None:
        loaded = load_experiment(existing)
        res = loaded["result"]
        ctx.record_query_number(res.query_number)
        print(f"[Step 3] Resumed |1> baseline from {existing} (query #{res.query_number})")
    else:
        if not allow_live:
            raise RuntimeError(
                f"Prerequisite Step 3 ({EXCITED_REL}) is missing; cannot execute in read-only mode."
            )
        ops = build_parallel_pulses(
            ctx.qubits, ctx.pi_amp, ctx.working_freqs, duration_ns=ctx.pulse_ns
        )
        res = ctx.guarded_run(ops, ctx.qubits, BASELINE_SHOTS)
        out_path = save_single_experiment(
            ctx.step_output_path(EXCITED_REL),
            res,
            ops,
            metadata={
                "step": STEP_ID,
                "label": "excited_baseline",
                "shots": BASELINE_SHOTS,
                "pi_amps": {str(q): ctx.pi_amp[q] for q in ctx.qubits},
                "frequencies_ghz": {str(q): ctx.working_freqs[q] for q in ctx.qubits},
            },
        )
        print(f"[Step 3] Saved |1> baseline to {out_path}")

    ctx.res_excited = res
    for q in ctx.qubits:
        clf = fit_iq_classifier(ctx.res_ground[q], ctx.res_excited[q])
        ctx.iq_classifiers[q] = clf
        print(
            f"  q{q} IQ classifier: SNR={clf['snr']:.2f}, sep={clf['sep']:.4f}, "
            f"sigma={clf['sigma']:.4f}, elong=({clf['elongation_0']:.2f}, {clf['elongation_1']:.2f})"
        )

    ctx.mark_step_completed("3")
    return {"result": res, "iq_classifiers": dict(ctx.iq_classifiers)}
