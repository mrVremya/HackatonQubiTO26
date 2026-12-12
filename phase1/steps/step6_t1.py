"""Phase 1 Step 6: Parallel T1 energy relaxation decay (`step6_t1/t1_decay.json`)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Sequence

from qhack_client import Result, idle

from phase1.analysis import classify_iq, fit_t1_decay
from phase1.context import (
    DEFAULT_PULSE_NS,
    SWEEP_SHOTS,
    Phase1Context,
    build_parallel_pulses,
    completed_sweep_count,
    extract_qubits_and_approx_freqs,
)
from phase1.storage import load_sweep, make_sweep_point, save_sweep

STEP_ID = 6
STEP_NAME = "step6_t1"
STEP_LABEL = "Parallel T1 decay"
T1_REL = f"{STEP_NAME}/t1_decay.json"
REL_PATHS = (T1_REL,)

T1_IDLE_NS = [0.0, 5000.0, 15000.0, 35000.0, 70000.0]


def build_t1_ops(
    qubits: Sequence[int],
    pi_amps: dict[int, float],
    freqs_ghz: dict[int, float],
    t_idle_ns: float,
    duration_ns: float = DEFAULT_PULSE_NS,
) -> list[dict[str, Any]]:
    """Build Step 6 T1 decay ops: parallel pi-pulses followed by idle(t_idle_ns) if > 0."""
    ops = build_parallel_pulses(qubits, pi_amps, freqs_ghz, duration_ns=duration_ns, phase_rad=0.0)
    if t_idle_ns > 0.0:
        ops.append(idle(float(t_idle_ns)))
    return ops


def build_dry_run_specs(
    info: dict[str, Any],
    *,
    pulse_ns: float = DEFAULT_PULSE_NS,
    resume_dir: Path | None = None,
) -> dict[str, Any]:
    """Build free dry-run quote specification for Step 6."""
    qubits, freqs = extract_qubits_and_approx_freqs(info)
    nom_pi = {q: 0.4 for q in qubits}
    done = min(completed_sweep_count(resume_dir, T1_REL), len(T1_IDLE_NS))
    ops_list = [
        build_t1_ops(qubits, nom_pi, freqs, t_idle, duration_ns=pulse_ns)
        for t_idle in T1_IDLE_NS[done:]
    ]
    return {
        "step": str(STEP_ID),
        "name": STEP_NAME,
        "label": STEP_LABEL,
        "shots": SWEEP_SHOTS,
        "measure": qubits,
        "ops_list": ops_list,
        "skipped_queries": done,
        "files": list(REL_PATHS),
    }


def has_saved_artifacts(ctx: Phase1Context) -> bool:
    return ctx.find_resume_file(T1_REL) is not None


def run_step(ctx: Phase1Context, *, allow_live: bool = True) -> dict[str, Any]:
    """Run (or resume) parallel T1 decay and fit exponential relaxation curves."""
    if not ctx.iq_classifiers:
        raise RuntimeError("Step 6 requires Step 3 (IQ classifiers).")

    out_path = ctx.step_output_path(T1_REL)
    points: list[dict[str, Any]] = []
    results_list: list[Result] = []

    existing = ctx.find_resume_file(T1_REL)
    if existing is not None:
        sw = load_sweep(existing)
        points = list(sw["raw_points"])
        results_list = [pt["result"] for pt in sw["points"]]
        for r in results_list:
            ctx.record_query_number(r.query_number)
        print(f"[Step 6] Resumed {len(points)}/{len(T1_IDLE_NS)} T1 points from {existing}")

    if not allow_live and len(points) < len(T1_IDLE_NS):
        raise RuntimeError(
            f"Prerequisite Step 6 ({T1_REL}) is incomplete "
            f"({len(points)}/{len(T1_IDLE_NS)} points); cannot execute in read-only mode."
        )

    meta = {
        "step": STEP_ID,
        "label": "t1_decay",
        "pulse_duration_ns": ctx.pulse_ns,
        "calibrated_frequencies_ghz": {str(q): ctx.calibrated_freqs[q] for q in ctx.qubits},
        "calibrated_pi_amps": {str(q): ctx.pi_amp[q] for q in ctx.qubits},
        "planned_durations_ns": T1_IDLE_NS,
    }

    for idx in range(len(points), len(T1_IDLE_NS)):
        t_idle = T1_IDLE_NS[idx]
        ops = build_t1_ops(
            ctx.qubits,
            ctx.pi_amp,
            ctx.calibrated_freqs,
            t_idle,
            duration_ns=ctx.pulse_ns,
        )
        res = ctx.guarded_run(ops, ctx.qubits, SWEEP_SHOTS)
        points.append(make_sweep_point(t_idle, res, ops))
        results_list.append(res)
        save_sweep(out_path, "durations_ns", T1_IDLE_NS, points, metadata=meta)

    for q in ctx.qubits:
        clf = ctx.iq_classifiers[q]
        cls_pts = [classify_iq(r[q], clf) for r in results_list]
        fit = fit_t1_decay(
            T1_IDLE_NS,
            [c["p1"] for c in cls_pts],
            p1_se=[c["p1_se"] for c in cls_pts],
        )
        ctx.t1_fits[q] = fit
        print(
            f"  q{q} T1 decay: T1={fit['t1_us']:.2f} +- {fit['t1_err_us']:.2f} us, "
            f"A={fit['amplitude']:.3f}, B={fit['offset']:.3f}, rmse={fit['rmse']:.3f}"
        )

    ctx.mark_step_completed("6")
    return {"fits": dict(ctx.t1_fits)}
