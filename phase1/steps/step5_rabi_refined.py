"""Phase 1 Step 5: Resonant Rabi refinement & error-amplified 3pi/5pi (`step5_rabi_refined/rabi_refined.json`)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Sequence

from qhack_client import Result, pulse

from phase1.analysis import classify_iq, fit_refined_rabi
from phase1.context import (
    DEFAULT_PULSE_NS,
    SWEEP_SHOTS,
    Phase1Context,
    clamp_amp,
    completed_sweep_count,
    extract_qubits_and_approx_freqs,
)
from phase1.storage import load_sweep, make_sweep_point, save_sweep

STEP_ID = 5
STEP_NAME = "step5_rabi_refined"
STEP_LABEL = "Refined Rabi (fine+3pi+5pi)"
RABI_REFINED_REL = f"{STEP_NAME}/rabi_refined.json"
REL_PATHS = (RABI_REFINED_REL,)

REFINED_RABI_AXIS = [0.92, 1.00, 1.08, 3.00, 5.00]
REFINED_RABI_COUNTS = [1, 1, 1, 3, 5]
REFINED_RABI_SCALES = [0.92, 1.00, 1.08, 1.00, 1.00]


def compute_refined_rabi_point_amps(
    qubits: Sequence[int],
    pi_amps: dict[int, float],
    point_idx: int,
) -> dict[int, float]:
    """Compute safe hardware amplitudes in (0, 1] for each qubit at Step 5 point `point_idx`."""
    scale = REFINED_RABI_SCALES[point_idx]
    out: dict[int, float] = {}
    for q in qubits:
        base = clamp_amp(pi_amps[int(q)])
        if point_idx < 3 and 1.08 * base > 1.0:
            shifted = [0.84, 0.92, 1.00][point_idx]
            out[int(q)] = clamp_amp(shifted * base)
        else:
            out[int(q)] = clamp_amp(scale * base)
    return out


def build_refined_rabi_ops(
    qubits: Sequence[int],
    point_amps: dict[int, float],
    freqs_ghz: dict[int, float],
    n_pulses: int,
    duration_ns: float = DEFAULT_PULSE_NS,
) -> list[dict[str, Any]]:
    """Build Step 5 pulses: back-to-back `n_pulses` pulses per qubit to avoid inter-pulse idle."""
    ops: list[dict[str, Any]] = []
    for q in qubits:
        amp_q = clamp_amp(point_amps[int(q)])
        f_q = float(freqs_ghz[int(q)])
        for _ in range(int(n_pulses)):
            ops.append(pulse(int(q), amplitude=amp_q, frequency_ghz=f_q, duration_ns=float(duration_ns)))
    return ops


def build_dry_run_specs(
    info: dict[str, Any],
    *,
    pulse_ns: float = DEFAULT_PULSE_NS,
    resume_dir: Path | None = None,
) -> dict[str, Any]:
    """Build free dry-run quote specification for Step 5."""
    qubits, freqs = extract_qubits_and_approx_freqs(info)
    nom_pi = {q: 0.4 for q in qubits}
    done = min(completed_sweep_count(resume_dir, RABI_REFINED_REL), len(REFINED_RABI_COUNTS))
    ops_list = [
        build_refined_rabi_ops(
            qubits,
            compute_refined_rabi_point_amps(qubits, nom_pi, idx),
            freqs,
            REFINED_RABI_COUNTS[idx],
            duration_ns=pulse_ns,
        )
        for idx in range(done, len(REFINED_RABI_COUNTS))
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
    return ctx.find_resume_file(RABI_REFINED_REL) is not None


def run_step(ctx: Phase1Context, *, allow_live: bool = True) -> dict[str, Any]:
    """Run (or resume) fine + 3pi + 5pi resonant Rabi refinement and update pi/pi2 amplitudes."""
    if not ctx.iq_classifiers:
        raise RuntimeError("Step 5 requires Step 3 (IQ classifiers).")

    out_path = ctx.step_output_path(RABI_REFINED_REL)
    points: list[dict[str, Any]] = []
    results_list: list[Result] = []
    point_amps_history: list[dict[int, float]] = []
    init_pi_amps: dict[int, float] = dict(ctx.pi_amp)

    existing = ctx.find_resume_file(RABI_REFINED_REL)
    if existing is not None:
        sw = load_sweep(existing)
        points = list(sw["raw_points"])
        results_list = [pt["result"] for pt in sw["points"]]
        saved_init = sw.get("metadata", {}).get("initial_pi_amps")
        if isinstance(saved_init, dict):
            for q in ctx.qubits:
                if str(q) in saved_init:
                    init_pi_amps[q] = float(saved_init[str(q)])
        for idx, pt in enumerate(sw["points"]):
            ctx.record_query_number(pt["result"].query_number)
            pm = pt.get("point_meta", {})
            if isinstance(pm.get("amplitudes_by_qubit"), dict):
                point_amps_history.append(
                    {int(k): float(v) for k, v in pm["amplitudes_by_qubit"].items()}
                )
            else:
                point_amps_history.append(compute_refined_rabi_point_amps(ctx.qubits, init_pi_amps, idx))
        print(f"[Step 5] Resumed {len(points)}/{len(REFINED_RABI_COUNTS)} refined Rabi points from {existing}")

    if not allow_live and len(points) < len(REFINED_RABI_COUNTS):
        raise RuntimeError(
            f"Prerequisite Step 5 ({RABI_REFINED_REL}) is incomplete "
            f"({len(points)}/{len(REFINED_RABI_COUNTS)} points); cannot execute in read-only mode."
        )

    meta = {
        "step": STEP_ID,
        "label": "rabi_refined",
        "axis_meaning": "effective_pi_multiple (0.92, 1.00, 1.08, 3.00, 5.00)",
        "pulse_counts": REFINED_RABI_COUNTS,
        "calibrated_frequencies_ghz": {str(q): ctx.calibrated_freqs[q] for q in ctx.qubits},
        "initial_pi_amps": {str(q): init_pi_amps[q] for q in ctx.qubits},
        "planned_amplitudes": REFINED_RABI_AXIS,
    }

    for idx in range(len(points), len(REFINED_RABI_COUNTS)):
        n_pulses = REFINED_RABI_COUNTS[idx]
        x_val = REFINED_RABI_AXIS[idx]
        pt_amps = compute_refined_rabi_point_amps(ctx.qubits, init_pi_amps, idx)
        ops = build_refined_rabi_ops(
            ctx.qubits,
            pt_amps,
            ctx.calibrated_freqs,
            n_pulses=n_pulses,
            duration_ns=ctx.pulse_ns,
        )
        res = ctx.guarded_run(ops, ctx.qubits, SWEEP_SHOTS)
        pm = {
            "n_pulses": n_pulses,
            "scale_factor": REFINED_RABI_SCALES[idx],
            "amplitudes_by_qubit": {str(q): pt_amps[q] for q in ctx.qubits},
        }
        points.append(make_sweep_point(x_val, res, ops, point_meta=pm))
        results_list.append(res)
        point_amps_history.append(pt_amps)
        save_sweep(out_path, "amplitudes", REFINED_RABI_AXIS, points, metadata=meta)

    for q in ctx.qubits:
        clf = ctx.iq_classifiers[q]
        cls_pts = [classify_iq(r[q], clf) for r in results_list]
        amps_q = [point_amps_history[idx][q] for idx in range(len(REFINED_RABI_COUNTS))]
        fit = fit_refined_rabi(
            REFINED_RABI_COUNTS,
            amps_q,
            [c["p1"] for c in cls_pts],
            init_pi_amp=init_pi_amps[q],
            p1_se=[c["p1_se"] for c in cls_pts],
        )
        ctx.refined_rabi_fits[q] = fit
        ctx.pi_amp[q] = float(fit["pi_amp"])
        ctx.pi2_amp[q] = float(fit["pi2_amp"])
        print(
            f"  q{q} Refined Rabi: pi_amp={fit['pi_amp']:.4f} +- {fit['pi_amp_err']:.4f}, "
            f"pi2_amp={fit['pi2_amp']:.4f}, contrast={fit['contrast']:.3f}, rmse={fit['rmse']:.3f}"
        )

    ctx.mark_step_completed("5")
    return {"fits": dict(ctx.refined_rabi_fits)}
