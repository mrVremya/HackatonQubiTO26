"""Phase 1 Step 2 (+ adaptive Step 2b): Coarse parallel Rabi & conditional frequency search.

Saves under `step2_rabi_coarse/`:
- `step2_rabi_coarse/rabi_coarse.json`
- `step2_rabi_coarse/freq_search_q<k>.json` (only if qubit k is flagged `is_flat`)
- `step2_rabi_coarse/rabi_reprobe.json` (only if Step 2b re-centered any flat qubit)
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from qhack_client import Result, pulse

from phase1.analysis import fit_freq_peak, fit_rabi_cosine
from phase1.context import (
    DEFAULT_PULSE_NS,
    SWEEP_SHOTS,
    Phase1Context,
    build_parallel_pulses,
    completed_sweep_count,
    extract_qubits_and_approx_freqs,
)
from phase1.storage import load_sweep, make_sweep_point, save_sweep

STEP_ID = 2
STEP_NAME = "step2_rabi_coarse"
STEP_LABEL = "Coarse parallel Rabi"
RABI_COARSE_REL = f"{STEP_NAME}/rabi_coarse.json"
RABI_REPROBE_REL = f"{STEP_NAME}/rabi_reprobe.json"
REL_PATHS = (RABI_COARSE_REL,)

COARSE_RABI_AMPS = [float(x) for x in np.linspace(0.125, 1.0, 8)]
FREQ_SEARCH_OFFSETS_GHZ = [float(x) for x in np.linspace(-0.10, 0.10, 11)]
FREQ_SEARCH_AMP = 0.5
REPROBE_RABI_AMPS = [0.20, 0.45, 0.70, 0.95]


def freq_search_rel(qubit: int) -> str:
    return f"{STEP_NAME}/freq_search_q{int(qubit)}.json"


def build_dry_run_specs(
    info: dict[str, Any],
    *,
    pulse_ns: float = DEFAULT_PULSE_NS,
    resume_dir: Path | None = None,
) -> dict[str, Any]:
    """Build free dry-run quote specification for Step 2 (plus representative Step 2b op)."""
    qubits, freqs = extract_qubits_and_approx_freqs(info)
    done = min(completed_sweep_count(resume_dir, RABI_COARSE_REL), len(COARSE_RABI_AMPS))
    ops_list = [
        build_parallel_pulses(qubits, {q: a for q in qubits}, freqs, duration_ns=pulse_ns)
        for a in COARSE_RABI_AMPS[done:]
    ]
    q0 = qubits[0]
    return {
        "step": str(STEP_ID),
        "name": STEP_NAME,
        "label": STEP_LABEL,
        "shots": SWEEP_SHOTS,
        "measure": qubits,
        "ops_list": ops_list,
        "skipped_queries": done,
        "files": list(REL_PATHS),
        "step2b_sample_ops": [pulse(q0, FREQ_SEARCH_AMP, freqs[q0], pulse_ns)],
        "step2b_reprobe_5q_sample_ops": build_parallel_pulses(
            qubits, {q: REPROBE_RABI_AMPS[0] for q in qubits}, freqs, duration_ns=pulse_ns
        ),
        "step2b_n_freq_points": len(FREQ_SEARCH_OFFSETS_GHZ),
        "step2b_n_reprobe_points": len(REPROBE_RABI_AMPS),
    }


def has_saved_artifacts(ctx: Phase1Context) -> bool:
    return ctx.find_resume_file(RABI_COARSE_REL) is not None


def _run_step_2b(ctx: Phase1Context, flat_qubits: list[int], *, allow_live: bool = True) -> None:
    recentered_qubits: list[int] = []
    for q in flat_qubits:
        rel = freq_search_rel(q)
        out_path = ctx.step_output_path(rel)
        f_grid = [float(ctx.approx_freqs[q] + df) for df in FREQ_SEARCH_OFFSETS_GHZ]
        points: list[dict[str, Any]] = []
        results_list: list[Result] = []

        existing = ctx.find_resume_file(rel)
        if existing is not None:
            sw = load_sweep(existing)
            points = list(sw["raw_points"])
            results_list = [pt["result"] for pt in sw["points"]]
            for r in results_list:
                ctx.record_query_number(r.query_number)
            print(f"[Step 2b] Resumed {len(points)}/{len(f_grid)} freq points for q{q} from {existing}")

        if not allow_live and len(points) < len(f_grid):
            raise RuntimeError(
                f"Prerequisite Step 2b ({rel}) is incomplete ({len(points)}/{len(f_grid)} points); "
                "cannot execute charged queries in read-only prerequisite mode."
            )

        meta = {
            "step": "2b",
            "label": f"freq_search_q{q}",
            "target_qubit": q,
            "amplitude": FREQ_SEARCH_AMP,
            "pulse_duration_ns": ctx.pulse_ns,
            "planned_frequencies_ghz": f_grid,
        }
        for idx in range(len(points), len(f_grid)):
            f_val = f_grid[idx]
            ops = [pulse(q, amplitude=FREQ_SEARCH_AMP, frequency_ghz=f_val, duration_ns=ctx.pulse_ns)]
            res = ctx.guarded_run(ops, ctx.qubits, SWEEP_SHOTS)
            points.append(make_sweep_point(f_val, res, ops))
            results_list.append(res)
            save_sweep(out_path, "frequencies_ghz", f_grid, points, metadata=meta)

        iq_means = [complex(np.mean(r[q])) for r in results_list]
        pk = fit_freq_peak(
            f_grid,
            iq_means,
            iq0_center=ctx.c0.get(q),
            sigma0=ctx.sigma0.get(q),
            shots=SWEEP_SHOTS,
        )
        ctx.freq_search_fits[q] = pk
        if pk["found_peak"]:
            ctx.working_freqs[q] = float(pk["best_freq_ghz"])
            ctx.calibrated_freqs[q] = float(pk["best_freq_ghz"])
            recentered_qubits.append(q)
        print(
            f"  q{q} Step 2b freq search: best={pk['best_freq_ghz']:.5f} GHz, "
            f"peak_snr={pk['peak_snr']:.1f}, found_peak={pk['found_peak']}"
        )

    if recentered_qubits:
        out_path = ctx.step_output_path(RABI_REPROBE_REL)
        points = []
        results_list = []

        existing = ctx.find_resume_file(RABI_REPROBE_REL)
        if existing is not None:
            sw = load_sweep(existing)
            points = list(sw["raw_points"])
            results_list = [pt["result"] for pt in sw["points"]]
            for r in results_list:
                ctx.record_query_number(r.query_number)
            print(f"[Step 2b] Resumed {len(points)}/{len(REPROBE_RABI_AMPS)} Rabi reprobe points")

        if not allow_live and len(points) < len(REPROBE_RABI_AMPS):
            raise RuntimeError(
                f"Prerequisite Step 2b reprobe ({RABI_REPROBE_REL}) is incomplete "
                f"({len(points)}/{len(REPROBE_RABI_AMPS)} points); cannot execute in read-only mode."
            )

        meta = {
            "step": "2b_reprobe",
            "target_qubits": recentered_qubits,
            "drive_frequencies_ghz": {str(q): ctx.working_freqs[q] for q in recentered_qubits},
            "planned_amplitudes": REPROBE_RABI_AMPS,
        }
        for idx in range(len(points), len(REPROBE_RABI_AMPS)):
            amp = REPROBE_RABI_AMPS[idx]
            ops = [
                pulse(q, amplitude=amp, frequency_ghz=ctx.working_freqs[q], duration_ns=ctx.pulse_ns)
                for q in recentered_qubits
            ]
            res = ctx.guarded_run(ops, ctx.qubits, SWEEP_SHOTS)
            points.append(make_sweep_point(amp, res, ops))
            results_list.append(res)
            save_sweep(out_path, "amplitudes", REPROBE_RABI_AMPS, points, metadata=meta)

        for q in recentered_qubits:
            iq_means = [complex(np.mean(r[q])) for r in results_list]
            fit = fit_rabi_cosine(
                REPROBE_RABI_AMPS,
                iq_means,
                iq0_center=ctx.c0.get(q),
                sigma0=ctx.sigma0.get(q),
                shots=SWEEP_SHOTS,
            )
            ctx.rabi_reprobe_fits[q] = fit
            ctx.pi_amp_coarse[q] = float(fit["pi_amp"])
            ctx.pi_amp[q] = float(fit["pi_amp"])
            ctx.pi2_amp[q] = float(fit["pi2_amp"])
            print(
                f"  q{q} Step 2b reprobe: pi_amp={fit['pi_amp']:.4f}, "
                f"pi2_amp={fit['pi2_amp']:.4f}, is_flat={fit['is_flat']}"
            )

    ctx.mark_step_completed("2b")


def run_step(ctx: Phase1Context, *, allow_live: bool = True) -> dict[str, Any]:
    """Run (or resume) coarse parallel Rabi and adaptive Step 2b for flat qubits."""
    out_path = ctx.step_output_path(RABI_COARSE_REL)
    points: list[dict[str, Any]] = []
    results_list: list[Result] = []

    existing = ctx.find_resume_file(RABI_COARSE_REL)
    if existing is not None:
        sw = load_sweep(existing)
        points = list(sw["raw_points"])
        results_list = [pt["result"] for pt in sw["points"]]
        for r in results_list:
            ctx.record_query_number(r.query_number)
        print(f"[Step 2] Resumed {len(points)}/{len(COARSE_RABI_AMPS)} coarse Rabi points from {existing}")

    if not allow_live and len(points) < len(COARSE_RABI_AMPS):
        raise RuntimeError(
            f"Prerequisite Step 2 ({RABI_COARSE_REL}) is incomplete "
            f"({len(points)}/{len(COARSE_RABI_AMPS)} points); cannot execute in read-only mode."
        )

    meta = {
        "step": STEP_ID,
        "label": "rabi_coarse",
        "pulse_duration_ns": ctx.pulse_ns,
        "drive_frequencies_ghz": {str(q): ctx.working_freqs[q] for q in ctx.qubits},
        "planned_amplitudes": COARSE_RABI_AMPS,
    }

    for idx in range(len(points), len(COARSE_RABI_AMPS)):
        amp = COARSE_RABI_AMPS[idx]
        ops = build_parallel_pulses(
            ctx.qubits,
            {q: amp for q in ctx.qubits},
            ctx.working_freqs,
            duration_ns=ctx.pulse_ns,
        )
        res = ctx.guarded_run(ops, ctx.qubits, SWEEP_SHOTS)
        points.append(make_sweep_point(amp, res, ops))
        results_list.append(res)
        save_sweep(out_path, "amplitudes", COARSE_RABI_AMPS, points, metadata=meta)

    flat_qubits: list[int] = []
    for q in ctx.qubits:
        iq_means = [complex(np.mean(r[q])) for r in results_list]
        fit = fit_rabi_cosine(
            COARSE_RABI_AMPS,
            iq_means,
            iq0_center=ctx.c0.get(q),
            sigma0=ctx.sigma0.get(q),
            shots=SWEEP_SHOTS,
        )
        ctx.rabi_coarse_fits[q] = fit
        ctx.pi_amp_coarse[q] = float(fit["pi_amp"])
        ctx.pi_amp[q] = float(fit["pi_amp"])
        ctx.pi2_amp[q] = float(fit["pi2_amp"])
        if fit["is_flat"]:
            flat_qubits.append(q)
        print(
            f"  q{q}: coarse pi_amp={fit['pi_amp']:.4f}, pi2_amp={fit['pi2_amp']:.4f}, "
            f"contrast_snr={fit['contrast_snr']:.1f}, is_flat={fit['is_flat']}"
        )

    ctx.mark_step_completed("2")

    if flat_qubits:
        print(f"[Step 2b] Flat Rabi detected on qubits {flat_qubits}; running adaptive frequency search.")
        _run_step_2b(ctx, flat_qubits, allow_live=allow_live)

    return {"fits": dict(ctx.rabi_coarse_fits), "flat_qubits": flat_qubits}
