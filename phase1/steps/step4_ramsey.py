"""Phase 1 Step 4: Anti-aliased quadrature Ramsey (`step4_ramsey/ramsey_x.json`, `ramsey_y.json`)."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Sequence

from qhack_client import Result, idle

from phase1.analysis import classify_iq, fit_quadrature_ramsey
from phase1.context import (
    DEFAULT_PULSE_NS,
    SWEEP_SHOTS,
    Phase1Context,
    build_parallel_pulses,
    completed_sweep_count,
    extract_qubits_and_approx_freqs,
)
from phase1.storage import load_sweep, make_sweep_point, save_sweep

STEP_ID = 4
STEP_NAME = "step4_ramsey"
STEP_LABEL = "Quadrature Ramsey (X+Y)"
RAMSEY_X_REL = f"{STEP_NAME}/ramsey_x.json"
RAMSEY_Y_REL = f"{STEP_NAME}/ramsey_y.json"
REL_PATHS = (RAMSEY_X_REL, RAMSEY_Y_REL)

RAMSEY_IDLE_NS = [0.0, 10.0, 40.0, 180.0, 900.0, 4500.0]


def build_ramsey_ops(
    qubits: Sequence[int],
    pi2_amps: dict[int, float],
    freqs_ghz: dict[int, float],
    t_idle_ns: float,
    phase2_rad: float,
    duration_ns: float = DEFAULT_PULSE_NS,
) -> list[dict[str, Any]]:
    """Build parallel 5-qubit quadrature Ramsey sequence (Handout §3.2).

    Every qubit is pulsed in the same order in both layers so all qubits experience
    the identical start-to-start spacing `len(qubits)*duration_ns + t_idle_ns`.
    Never emits idle(0).
    """
    ops = build_parallel_pulses(qubits, pi2_amps, freqs_ghz, duration_ns=duration_ns, phase_rad=0.0)
    if t_idle_ns > 0.0:
        ops.append(idle(float(t_idle_ns)))
    ops.extend(
        build_parallel_pulses(
            qubits, pi2_amps, freqs_ghz, duration_ns=duration_ns, phase_rad=float(phase2_rad)
        )
    )
    return ops


def build_dry_run_specs(
    info: dict[str, Any],
    *,
    pulse_ns: float = DEFAULT_PULSE_NS,
    resume_dir: Path | None = None,
) -> dict[str, Any]:
    """Build free dry-run quote specification for Step 4 (X and Y quadratures)."""
    qubits, freqs = extract_qubits_and_approx_freqs(info)
    nom_pi2 = {q: 0.2 for q in qubits}
    done_x = min(completed_sweep_count(resume_dir, RAMSEY_X_REL), len(RAMSEY_IDLE_NS))
    done_y = min(completed_sweep_count(resume_dir, RAMSEY_Y_REL), len(RAMSEY_IDLE_NS))
    ops_x = [
        build_ramsey_ops(qubits, nom_pi2, freqs, t_idle, 0.0, duration_ns=pulse_ns)
        for t_idle in RAMSEY_IDLE_NS[done_x:]
    ]
    ops_y = [
        build_ramsey_ops(qubits, nom_pi2, freqs, t_idle, math.pi / 2.0, duration_ns=pulse_ns)
        for t_idle in RAMSEY_IDLE_NS[done_y:]
    ]
    return {
        "step": str(STEP_ID),
        "name": STEP_NAME,
        "label": STEP_LABEL,
        "shots": SWEEP_SHOTS,
        "measure": qubits,
        "ops_list": ops_x + ops_y,
        "skipped_queries": done_x + done_y,
        "files": list(REL_PATHS),
    }


def has_saved_artifacts(ctx: Phase1Context) -> bool:
    return (
        ctx.find_resume_file(RAMSEY_X_REL) is not None
        or ctx.find_resume_file(RAMSEY_Y_REL) is not None
    )


def run_step(ctx: Phase1Context, *, allow_live: bool = True) -> dict[str, Any]:
    """Run (or resume) anti-aliased quadrature Ramsey and fit exact frequencies + T2*."""
    if not ctx.iq_classifiers:
        raise RuntimeError("Step 4 requires Step 3 (IQ classifiers).")

    quad_results: dict[str, list[Result]] = {}
    for quad_label, phase2, rel in (
        ("X", 0.0, RAMSEY_X_REL),
        ("Y", math.pi / 2.0, RAMSEY_Y_REL),
    ):
        out_path = ctx.step_output_path(rel)
        points: list[dict[str, Any]] = []
        results_list: list[Result] = []

        existing = ctx.find_resume_file(rel)
        if existing is not None:
            sw = load_sweep(existing)
            points = list(sw["raw_points"])
            results_list = [pt["result"] for pt in sw["points"]]
            for r in results_list:
                ctx.record_query_number(r.query_number)
            print(
                f"[Step 4-{quad_label}] Resumed {len(points)}/{len(RAMSEY_IDLE_NS)} points from {existing}"
            )

        if not allow_live and len(points) < len(RAMSEY_IDLE_NS):
            raise RuntimeError(
                f"Prerequisite Step 4-{quad_label} ({rel}) is incomplete "
                f"({len(points)}/{len(RAMSEY_IDLE_NS)} points); cannot execute in read-only mode."
            )

        meta = {
            "step": STEP_ID,
            "label": f"ramsey_{quad_label.lower()}",
            "quadrature": quad_label,
            "phase2_rad": phase2,
            "pulse_duration_ns": ctx.pulse_ns,
            "drive_frequencies_ghz": {str(q): ctx.working_freqs[q] for q in ctx.qubits},
            "pi2_amps": {str(q): ctx.pi2_amp[q] for q in ctx.qubits},
            "planned_durations_ns": RAMSEY_IDLE_NS,
        }

        for idx in range(len(points), len(RAMSEY_IDLE_NS)):
            t_idle = RAMSEY_IDLE_NS[idx]
            ops = build_ramsey_ops(
                ctx.qubits,
                ctx.pi2_amp,
                ctx.working_freqs,
                t_idle,
                phase2,
                duration_ns=ctx.pulse_ns,
            )
            res = ctx.guarded_run(ops, ctx.qubits, SWEEP_SHOTS)
            points.append(make_sweep_point(t_idle, res, ops))
            results_list.append(res)
            save_sweep(out_path, "durations_ns", RAMSEY_IDLE_NS, points, metadata=meta)

        quad_results[quad_label] = results_list

    for q in ctx.qubits:
        clf = ctx.iq_classifiers[q]
        cls_x = [classify_iq(r[q], clf) for r in quad_results["X"]]
        cls_y = [classify_iq(r[q], clf) for r in quad_results["Y"]]
        fit = fit_quadrature_ramsey(
            RAMSEY_IDLE_NS,
            [c["p1"] for c in cls_x],
            [c["p1"] for c in cls_y],
            ctx.working_freqs[q],
            p1_x_se=[c["p1_se"] for c in cls_x],
            p1_y_se=[c["p1_se"] for c in cls_y],
            shots=SWEEP_SHOTS,
        )
        ctx.ramsey_fits[q] = fit
        ctx.calibrated_freqs[q] = float(fit["freq_ghz"])
        ctx.freq_err_ghz[q] = float(fit["freq_err_ghz"])
        print(
            f"  q{q} Ramsey: df={fit['df_mhz']:+.3f} +- {fit['df_err_mhz']:.3f} MHz, "
            f"f_q={fit['freq_ghz']:.6f} GHz, T2*={fit['t2_us']:.2f} +- {fit['t2_err_us']:.2f} us"
        )

    ctx.mark_step_completed("4")
    return {"fits": dict(ctx.ramsey_fits)}
