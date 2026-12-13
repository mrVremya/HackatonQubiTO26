"""Phase 3 Step 7 — GHZ5 v5 Builder, Population Gate & Task Submission (Strictly Hardware-Grounded).

Builds GHZ5 v5 circuits STRICTLY from real measured Artifact X-5 hardware calibrations
(`results/phase3_ghz/ghz5_v5_cal/ghz5_v5_cal_summary.json` + `high_fidelity_cal_summary.json`).
Makes ZERO use of the software digital twin.

Supported modes (run `--build-only`, then `--dry-run`, then `--verify-pop`, then `--submit --resume`):
  1. `sqrt_iswap04_echo`    (PRIMARY — Plan A, ~635 ns, 12 ops, ZERO CZ(0,4)):
       X(Q0, 30ns) -> sqrt-iSWAP(0,4) [65-68 ns, phi=0.210832] -> Open Q1 -> Q2 (anti-parallel)
       -> Single Symmetric Midpoint X(Q0) Hahn Echo -> CNOT(0->3, 70 ns) -> CZ(0,1) -> Close Q1.
       Cuts ~155 ns vs v3, gives ~98% symmetric Q0 Hahn echo with 1 gentle DRAG pulse,
       and locks Q1 onto its ~515-525 ns revival peak.
  2. `sqrt_iswap04_no_echo` (SAFE FALLBACK — Solution 3, ~655 ns, 12 ops, ZERO CZ(0,4)):
       Same sqrt-iSWAP(0,4) speedup, but aligns Q4 via 12 ns X(Q4) (amp=0.455) with NO Q0 echo pulse.
  3. `sqrt_iswap01_echo`    (WILDCARD — Solution 2, ~638 ns, 12 ops, ZERO CZ(0,1)):
       X(Q0) -> sqrt-iSWAP(0,1) [67.9 ns, phi=0.155020] -> Q4 (anti-parallel) -> Midpoint X(Q0)
       -> Q2 (parallel, LAST!) -> CNOT(0->3). Eliminates CZ(0,1) completely (check q1_ramsey_550_probe first).
  4. `v3_polished`          (NO-FLUX FALLBACK — Solution 4, ~795 ns, 11 ops):
       Interleaved v3 topology upgraded with verified CZ(0,2) (16-20 ns), calibrated CZ(0,1) (~175 ns),
       and clean 30 ns Q0 opening pulse.

Pure Python stdlib + NumPy. Never runs live calls on `--build-only` or `--dry-run`.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import math
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from phase1.analysis import classify_iq
from phase1.storage import (
    load_experiment,
    sanitize_for_json,
    save_json_atomic,
    save_single_experiment,
)
from phase2.common import (
    ALL_QUBITS,
    DEFAULT_Q3_RECAL,
    DEFAULT_SUMMARY,
    DEFAULT_ZZ_SUMMARY,
    PULSE_NS,
    clamp_amp,
    init_device,
    load_calibrated_params,
    load_json,
    resolve_path,
    setup_env,
    validate_shots,
)
from phase3_ghz.high_fidelity_cal import (
    DEFAULT_CAL_SUMMARY_NAME,
    DEFAULT_OUTPUT_DIR as DEFAULT_HFC_DIR,
    DEFAULT_ZZ_03_MHZ,
    resolve_q0_prereq,
)
from phase3_ghz.simulator import DIM, N_QUBITS, bitstring_of, wrap_pi
from phase3_ghz.step6_ghz5_v5_cal import (
    DEFAULT_CNOT_DUR_NS,
    DEFAULT_CZ01_DUR_NS,
    DEFAULT_CZ02_DUR_NS,
    DEFAULT_OUTPUT_DIR as DEFAULT_V5_CAL_DIR,
    DEFAULT_PHI_04,
    DEFAULT_Q0_PULSE_NS,
    DEFAULT_Q1_DRAG_NS,
    DEFAULT_Q1_PULSE_NS,
    DEFAULT_Q2_DRAG_NS,
    DEFAULT_Q2_PULSE_NS,
    DEFAULT_V5_SUMMARY_NAME,
)
from qhack_client import ConnectionLost, Device, QHackError, Result, cz, idle, pulse, set_flux

DEFAULT_HFC_SUMMARY = DEFAULT_HFC_DIR / DEFAULT_CAL_SUMMARY_NAME
DEFAULT_V5_CAL_SUMMARY = DEFAULT_V5_CAL_DIR / DEFAULT_V5_SUMMARY_NAME
DEFAULT_OUTPUT_DIR = Path("results/phase3_ghz/ghz5_v5")
DEFAULT_MAX_Q = 7.5
TASK_SUBMIT_COST_Q = 5.0

DEFAULT_PHI_01 = 0.155020  # Hardware-verified in W5 (#245-#257, g_01 = 1.840 MHz)
DEFAULT_T50_01_NS = 67.935  # 125.0 / 1.840 MHz (exact 50/50 split from W5 #273)
DEFAULT_T50_04_NS = 65.445  # 125.0 / 1.910 MHz (refined by step6 sqrt_iswap04_cal)
DEFAULT_Q4_PULSE_NS = 12.0
DEFAULT_Q4_DRAG_NS = 0.4287  # 0.5 / (2*pi*0.1856 GHz)

ALL_V5_MODES: tuple[str, ...] = (
    "sqrt_iswap04_echo",
    "sqrt_iswap04_no_echo",
    "sqrt_iswap01_echo",
    "v3_polished",
)


# ---------------------------------------------------------------------------
# Circuit Builders (Pure Functions, Strictly Hardware Calibrated)
# ---------------------------------------------------------------------------


def _cz_op(a: int, b: int, dur_ns: float) -> dict[str, Any]:
    d = float(dur_ns)
    if d <= 0.0:
        raise ValueError(f"CZ({a},{b}) duration must be > 0, got {dur_ns}")
    return cz(a, b) if math.isclose(d, 200.0, abs_tol=1e-6) else cz(a, b, duration_ns=round(d, 3))


def build_ghz5_v5_ops(
    params: Mapping[int, Mapping[str, Any]],
    *,
    mode: str,
    q0_pulse_ns: float,
    q0_drag_ns: float,
    phi_04: float,
    t50_04_ns: float,
    phi_01: float,
    t50_01_ns: float,
    cz04_duration_ns: float,
    q4_phase2_par_rad: float,
    q4_pulse_ns: float,
    q4_drag_ns: float,
    cz02_duration_ns: float,
    q2_phase2_par_rad: float,
    q2_pulse_ns: float,
    q2_drag_ns: float,
    cz01_duration_ns: float,
    q1_phase2_rad: float,
    q1_pulse_ns: float,
    q1_drag_ns: float,
    cnot_duration_ns: float,
    f3_q0_1_ghz: float,
    extra_pad_idle_ns: float = 0.0,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Build hardware-safe GHZ5 v5 op list and exact timing/symmetry metadata."""
    if mode not in ALL_V5_MODES:
        raise ValueError(f"Unknown mode {mode!r}; expected one of {ALL_V5_MODES}")
    if extra_pad_idle_ns < 0.0:
        raise ValueError(f"extra_pad_idle_ns must be >= 0, got {extra_pad_idle_ns}")

    f0 = float(params[0]["freq_ghz"])
    pi0_amp = clamp_amp(float(params[0]["pi_amp"]) * (PULSE_NS / float(q0_pulse_ns)))
    pi2_0_amp = clamp_amp(float(params[0]["pi2_amp"]) * (PULSE_NS / float(q0_pulse_ns)))

    f1 = float(params[1]["freq_ghz"])
    pi2_1_amp = clamp_amp(float(params[1]["pi2_amp"]) * (PULSE_NS / float(q1_pulse_ns)))
    drag1 = 0.0 if float(q1_pulse_ns) >= 35.0 else float(q1_drag_ns)

    f2 = float(params[2]["freq_ghz"])
    pi2_2_amp = clamp_amp(float(params[2]["pi2_amp"]) * (PULSE_NS / float(q2_pulse_ns)))
    drag2 = 0.0 if float(q2_pulse_ns) >= 35.0 else float(q2_drag_ns)

    sel3_amp = clamp_amp(float(params[3]["pi_amp"]) * (PULSE_NS / float(cnot_duration_ns)))

    f4 = float(params[4]["freq_ghz"])
    pi4_amp = clamp_amp(float(params[4]["pi_amp"]) * (PULSE_NS / float(q4_pulse_ns)))
    pi2_4_amp = clamp_amp(float(params[4]["pi2_amp"]) * (PULSE_NS / float(q4_pulse_ns)))
    drag4 = 0.0 if float(q4_pulse_ns) >= 35.0 else float(q4_drag_ns)

    ops: list[dict[str, Any]] = []
    timing: dict[str, Any] = {"mode": mode}

    if mode == "sqrt_iswap04_echo":
        if float(t50_04_ns) <= 0.0:
            raise ValueError("t50_04_ns must be > 0 (never emit idle(0)).")
        ph2_q2_anti = wrap_pi(float(q2_phase2_par_rad) + math.pi)
        ops = [
            # 1. X(Q0) -> |10000>
            pulse(0, pi0_amp, f0, float(q0_pulse_ns), phase_rad=0.0, drag=float(q0_drag_ns)),
            # 2. sqrt-iSWAP(0, 4) -> (|10000> - i|00001>)/sqrt(2)
            set_flux(0, round(float(phi_04), 6)),
            idle(round(float(t50_04_ns), 3)),
            set_flux(0, 0.0),
            # 3. Open Q1
            pulse(1, pi2_1_amp, f1, float(q1_pulse_ns), phase_rad=0.0, drag=drag1),
            # 4. Entangle Q2 anti-parallel to Q0 (aligns Q2 with Q4!)
            pulse(2, pi2_2_amp, f2, float(q2_pulse_ns), phase_rad=0.0, drag=drag2),
            _cz_op(0, 2, cz02_duration_ns),
            pulse(2, pi2_2_amp, f2, float(q2_pulse_ns), phase_rad=round(ph2_q2_anti, 5), drag=drag2),
            # 5. Single symmetric midpoint X(Q0) Hahn echo (aligns Q0, Q2, Q4 while Q3=|0>!)
            pulse(0, pi0_amp, f0, float(q0_pulse_ns), phase_rad=0.0, drag=float(q0_drag_ns)),
            # 6. Selective CNOT(0 -> 3)
            pulse(3, sel3_amp, float(f3_q0_1_ghz), float(cnot_duration_ns), phase_rad=0.0, drag=0.0),
            # 7. CZ(0, 1) + optional pad + Close Q1
            _cz_op(0, 1, cz01_duration_ns),
        ]
        if extra_pad_idle_ns > 0.0:
            ops.append(idle(round(float(extra_pad_idle_ns), 3)))
        ops.append(pulse(1, pi2_1_amp, f1, float(q1_pulse_ns), phase_rad=round(float(q1_phase2_rad), 5), drag=drag1))

        t_q0_open = float(q0_pulse_ns) + 0.5 * float(t50_04_ns)
        t_q1_open = float(q0_pulse_ns) + float(t50_04_ns) + 0.5 * float(q1_pulse_ns)
        q2_blk = 2.0 * float(q2_pulse_ns) + float(cz02_duration_ns)
        t_echo_mid = float(q0_pulse_ns) + float(t50_04_ns) + float(q1_pulse_ns) + q2_blk + 0.5 * float(q0_pulse_ns)
        tot = (
            float(q0_pulse_ns)
            + float(t50_04_ns)
            + 2.0 * float(q1_pulse_ns)
            + q2_blk
            + float(q0_pulse_ns)
            + float(cnot_duration_ns)
            + float(cz01_duration_ns)
            + float(extra_pad_idle_ns)
        )
        t_q1_close = tot - 0.5 * float(q1_pulse_ns)
        echo_before = t_echo_mid - t_q0_open
        echo_after = tot - t_echo_mid
        timing.update(
            {
                "total_duration_ns": round(tot, 3),
                "q0_echo_before_ns": round(echo_before, 2),
                "q0_echo_after_ns": round(echo_after, 2),
                "q0_unechoed_delta_ns": round(abs(echo_before - echo_after), 2),
                "q1_t_cc_ns": round(t_q1_close - t_q1_open, 2),
                "q2_active_ns": round(tot - (float(q0_pulse_ns) + float(t50_04_ns) + float(q1_pulse_ns) + 0.5 * float(q2_pulse_ns)), 2),
            }
        )

    elif mode == "sqrt_iswap04_no_echo":
        if float(t50_04_ns) <= 0.0:
            raise ValueError("t50_04_ns must be > 0 (never emit idle(0)).")
        ops = [
            pulse(0, pi0_amp, f0, float(q0_pulse_ns), phase_rad=0.0, drag=float(q0_drag_ns)),
            set_flux(0, round(float(phi_04), 6)),
            idle(round(float(t50_04_ns), 3)),
            set_flux(0, 0.0),
            # Flip Q4 directly (pi_amp_12 = 0.455 -> ultra-clean, zero Q0 echo pulse!)
            pulse(4, pi4_amp, f4, float(q4_pulse_ns), phase_rad=0.0, drag=drag4),
            # Open Q1
            pulse(1, pi2_1_amp, f1, float(q1_pulse_ns), phase_rad=0.0, drag=drag1),
            # Entangle Q2 parallel to Q0
            pulse(2, pi2_2_amp, f2, float(q2_pulse_ns), phase_rad=0.0, drag=drag2),
            _cz_op(0, 2, cz02_duration_ns),
            pulse(2, pi2_2_amp, f2, float(q2_pulse_ns), phase_rad=round(float(q2_phase2_par_rad), 5), drag=drag2),
            # Selective CNOT(0 -> 3)
            pulse(3, sel3_amp, float(f3_q0_1_ghz), float(cnot_duration_ns), phase_rad=0.0, drag=0.0),
            # CZ(0, 1) + optional pad + Close Q1
            _cz_op(0, 1, cz01_duration_ns),
        ]
        if extra_pad_idle_ns > 0.0:
            ops.append(idle(round(float(extra_pad_idle_ns), 3)))
        ops.append(pulse(1, pi2_1_amp, f1, float(q1_pulse_ns), phase_rad=round(float(q1_phase2_rad), 5), drag=drag1))

        q2_blk = 2.0 * float(q2_pulse_ns) + float(cz02_duration_ns)
        t_cc = float(q1_pulse_ns) + q2_blk + float(cnot_duration_ns) + float(cz01_duration_ns) + float(extra_pad_idle_ns)
        tot = float(q0_pulse_ns) + float(t50_04_ns) + float(q4_pulse_ns) + t_cc + float(q1_pulse_ns)
        timing.update(
            {
                "total_duration_ns": round(tot, 3),
                "q0_echo_before_ns": None,
                "q0_echo_after_ns": None,
                "q0_unechoed_delta_ns": round(tot - (float(q0_pulse_ns) + 0.5 * float(t50_04_ns)), 2),
                "q1_t_cc_ns": round(t_cc, 2),
                "q2_active_ns": round(t_cc - 0.5 * float(q2_pulse_ns), 2),
            }
        )

    elif mode == "sqrt_iswap01_echo":
        if float(t50_01_ns) <= 0.0:
            raise ValueError("t50_01_ns must be > 0 (never emit idle(0)).")
        ph2_q4_anti = wrap_pi(float(q4_phase2_par_rad) + math.pi)
        ops = [
            # 1. X(Q0) -> |10000>
            pulse(0, pi0_amp, f0, float(q0_pulse_ns), phase_rad=0.0, drag=float(q0_drag_ns)),
            # 2. sqrt-iSWAP(0, 1) -> (|10000> - i|01000>)/sqrt(2) (ZERO CZ(0,1)!)
            set_flux(0, round(float(phi_01), 6)),
            idle(round(float(t50_01_ns), 3)),
            set_flux(0, 0.0),
            # 3. Entangle Q4 anti-parallel to Q0 (aligns with Q1)
            pulse(4, pi2_4_amp, f4, float(q4_pulse_ns), phase_rad=0.0, drag=drag4),
            _cz_op(0, 4, cz04_duration_ns),
            pulse(4, pi2_4_amp, f4, float(q4_pulse_ns), phase_rad=round(ph2_q4_anti, 5), drag=drag4),
            # 4. Single midpoint X(Q0) Hahn echo (aligns Q0, Q1, Q4 while Q3=|0>!)
            pulse(0, pi0_amp, f0, float(q0_pulse_ns), phase_rad=0.0, drag=float(q0_drag_ns)),
            # 5. Entangle Q2 parallel to Q0 (Q2 is LAST -> cuts Q2 exposure in half!)
            pulse(2, pi2_2_amp, f2, float(q2_pulse_ns), phase_rad=0.0, drag=drag2),
            _cz_op(0, 2, cz02_duration_ns),
            pulse(2, pi2_2_amp, f2, float(q2_pulse_ns), phase_rad=round(float(q2_phase2_par_rad), 5), drag=drag2),
            # 6. Selective CNOT(0 -> 3)
            pulse(3, sel3_amp, float(f3_q0_1_ghz), float(cnot_duration_ns), phase_rad=0.0, drag=0.0),
        ]
        q4_blk = 2.0 * float(q4_pulse_ns) + float(cz04_duration_ns)
        q2_blk = 2.0 * float(q2_pulse_ns) + float(cz02_duration_ns)
        t_q0_open = float(q0_pulse_ns) + 0.5 * float(t50_01_ns)
        t_echo_mid = float(q0_pulse_ns) + float(t50_01_ns) + q4_blk + 0.5 * float(q0_pulse_ns)
        tot = float(q0_pulse_ns) + float(t50_01_ns) + q4_blk + float(q0_pulse_ns) + q2_blk + float(cnot_duration_ns)
        echo_before = t_echo_mid - t_q0_open
        echo_after = tot - t_echo_mid
        timing.update(
            {
                "total_duration_ns": round(tot, 3),
                "q0_echo_before_ns": round(echo_before, 2),
                "q0_echo_after_ns": round(echo_after, 2),
                "q0_unechoed_delta_ns": round(abs(echo_before - echo_after), 2),
                "q1_t_cc_ns": round(tot - t_q0_open, 2),
                "q2_active_ns": round(q2_blk + float(cnot_duration_ns) - 0.5 * float(q2_pulse_ns), 2),
            }
        )

    else:  # v3_polished
        ops = [
            pulse(0, pi2_0_amp, f0, float(q0_pulse_ns), phase_rad=0.0, drag=float(q0_drag_ns)),
            pulse(4, pi2_4_amp, f4, float(q4_pulse_ns), phase_rad=0.0, drag=drag4),
            _cz_op(0, 4, cz04_duration_ns),
            pulse(4, pi2_4_amp, f4, float(q4_pulse_ns), phase_rad=round(float(q4_phase2_par_rad), 5), drag=drag4),
            pulse(1, pi2_1_amp, f1, float(q1_pulse_ns), phase_rad=0.0, drag=drag1),
            pulse(2, pi2_2_amp, f2, float(q2_pulse_ns), phase_rad=0.0, drag=drag2),
            _cz_op(0, 2, cz02_duration_ns),
            pulse(2, pi2_2_amp, f2, float(q2_pulse_ns), phase_rad=round(float(q2_phase2_par_rad), 5), drag=drag2),
            pulse(3, sel3_amp, float(f3_q0_1_ghz), float(cnot_duration_ns), phase_rad=0.0, drag=0.0),
            _cz_op(0, 1, cz01_duration_ns),
        ]
        if extra_pad_idle_ns > 0.0:
            ops.append(idle(round(float(extra_pad_idle_ns), 3)))
        ops.append(pulse(1, pi2_1_amp, f1, float(q1_pulse_ns), phase_rad=round(float(q1_phase2_rad), 5), drag=drag1))

        q4_blk = 2.0 * float(q4_pulse_ns) + float(cz04_duration_ns)
        q2_blk = 2.0 * float(q2_pulse_ns) + float(cz02_duration_ns)
        t_cc = float(q1_pulse_ns) + q2_blk + float(cnot_duration_ns) + float(cz01_duration_ns) + float(extra_pad_idle_ns)
        tot = float(q0_pulse_ns) + q4_blk + t_cc + float(q1_pulse_ns)
        timing.update(
            {
                "total_duration_ns": round(tot, 3),
                "q0_echo_before_ns": None,
                "q0_echo_after_ns": None,
                "q0_unechoed_delta_ns": round(tot - 0.5 * float(q0_pulse_ns), 2),
                "q1_t_cc_ns": round(t_cc, 2),
                "q2_active_ns": round(t_cc - 0.5 * float(q2_pulse_ns), 2),
            }
        )

    # Strict hardware safety validation (AGENTS.md §1)
    if len(ops) > 25:
        raise ValueError(f"Circuit exceeds 25-op hardware limit ({len(ops)} ops).")
    max_amp = 0.0
    for op in ops:
        k = op["op"]
        if k == "idle" and float(op["duration_ns"]) <= 0.0:
            raise ValueError("Forbidden idle(0) detected in circuit.")
        if k == "pulse":
            a = float(op["amplitude"])
            if not (0.005 <= a <= 1.0):
                raise ValueError(f"Pulse amplitude out of [0.005, 1.0]: {a}")
            max_amp = max(max_amp, a)
    if float(timing["total_duration_ns"]) >= 70200.0:
        raise ValueError(f"Circuit exceeds 70.2 us limit ({timing['total_duration_ns']} ns).")

    timing["n_operations"] = len(ops)
    timing["max_pulse_amp"] = round(max_amp, 5)
    return ops, timing


# ---------------------------------------------------------------------------
# Population Gate Analysis (Per-Qubit Flip Breakdown)
# ---------------------------------------------------------------------------


def analyze_ghz5_v5_populations(
    res: Result,
    params: Mapping[int, Mapping[str, Any]],
    *,
    top_k: int = 8,
) -> dict[str, Any]:
    """Classify all 5 qubits shot-by-shot with per-qubit single-flip diagnostics and GO/NO-GO gate."""
    n_shots = int(res.shots)
    bits = np.zeros((N_QUBITS, n_shots), dtype=np.int64)
    for q in ALL_QUBITS:
        clf_out = classify_iq(res[q], params[q]["clf"])
        bits[q, :] = np.asarray(clf_out["states"], dtype=np.int64)

    indices = (bits[0] << 4) | (bits[1] << 3) | (bits[2] << 2) | (bits[3] << 1) | bits[4]
    counts = np.bincount(indices, minlength=DIM)
    probs = counts.astype(np.float64) / max(n_shots, 1)

    p00000 = float(probs[0])
    p11111 = float(probs[DIM - 1])
    p_ghz = p00000 + p11111
    p_ghz_se = math.sqrt(max(p_ghz * (1.0 - p_ghz), 1e-9) / max(n_shots, 1))

    # Single-qubit bit-flip error probabilities (flip on qubit q from |00000> or |11111>)
    per_qubit_flips: dict[str, float] = {}
    for q in ALL_QUBITS:
        mask = 1 << (N_QUBITS - 1 - q)
        p_flip_q = float(probs[0 ^ mask] + probs[(DIM - 1) ^ mask])
        per_qubit_flips[f"q{q}"] = round(p_flip_q, 5)

    balance_err = abs(p00000 - p11111)
    # GO threshold for spending 5 Q on submit_task (v3 got P(GHZ)=82.0% -> F'=0.746)
    submit_go = bool(p_ghz >= 0.85 and balance_err <= 0.14)
    if p_ghz >= 0.88 and balance_err <= 0.12:
        gate_verdict = (
            f"STRONG_GO: P(GHZ)={p_ghz*100:.2f}% +/- {p_ghz_se*100:.2f}% (00000={p00000*100:.1f}%, "
            f"11111={p11111*100:.1f}%) — beats v3 (82.0%) by +{(p_ghz-0.82)*100:.1f}%! Ready for `--submit --resume`."
        )
    elif submit_go:
        gate_verdict = (
            f"MODERATE_GO: P(GHZ)={p_ghz*100:.2f}% +/- {p_ghz_se*100:.2f}% (beats v3 82.0%). "
            f"Check per-qubit flips {per_qubit_flips} before `--submit --resume`."
        )
    else:
        gate_verdict = (
            f"HOLD_SUBMIT: P(GHZ)={p_ghz*100:.2f}% (00000={p00000*100:.1f}%, 11111={p11111*100:.1f}%) "
            f"did not clearly beat v3 (82.0%). Inspect per-qubit flips {per_qubit_flips} before spending 5 Q!"
        )

    top_idx = np.argsort(probs)[::-1][:top_k]
    top_states = [
        {
            "bitstring": bitstring_of(int(i)),
            "prob": round(float(probs[int(i)]), 5),
            "count": int(counts[int(i)]),
            "is_ghz_basis": int(i) in (0, DIM - 1),
        }
        for i in top_idx
        if int(counts[int(i)]) > 0
    ]
    return {
        "shots": n_shots,
        "query_number": getattr(res, "query_number", None),
        "p00000": round(p00000, 5),
        "p11111": round(p11111, 5),
        "ghz_population": round(p_ghz, 5),
        "ghz_population_se": round(p_ghz_se, 5),
        "balance_diff": round(balance_err, 5),
        "per_qubit_flip_errors": per_qubit_flips,
        "submit_go": submit_go,
        "verdict": gate_verdict,
        "top_states": top_states,
    }


# ---------------------------------------------------------------------------
# CLI & Execution
# ---------------------------------------------------------------------------


def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="Phase 3 Step 7 — Build, verify, and submit GHZ5 v5 (strictly hardware-calibrated)."
    )
    ap.add_argument("--summary", type=Path, default=DEFAULT_SUMMARY, help="Phase 1 summary JSON.")
    ap.add_argument("--zz-summary", type=Path, default=DEFAULT_ZZ_SUMMARY, help="Phase 1 Q0-Q3 ZZ summary JSON.")
    ap.add_argument("--q3-recal", type=Path, default=DEFAULT_Q3_RECAL, help="Phase 2 Q3 recal JSON.")
    ap.add_argument("--cal-summary", type=Path, default=DEFAULT_HFC_SUMMARY, help="Existing high_fidelity_cal summary JSON.")
    ap.add_argument("--v5-cal-summary", type=Path, default=DEFAULT_V5_CAL_SUMMARY, help="Step 6 GHZ5 v5 calibration summary JSON.")
    ap.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR, help=f"Output dir (default: {DEFAULT_OUTPUT_DIR}).")
    ap.add_argument("--mode", choices=ALL_V5_MODES, default="sqrt_iswap04_echo", help="GHZ5 v5 circuit architecture.")
    # Explicit CLI overrides (otherwise loaded read-only from step6 / high_fidelity_cal)
    ap.add_argument("--q0-pulse-ns", type=float, default=None)
    ap.add_argument("--q0-drag-ns", type=float, default=None)
    ap.add_argument("--phi-04", type=float, default=None)
    ap.add_argument("--t50-04-ns", type=float, default=None)
    ap.add_argument("--phi-01", type=float, default=None)
    ap.add_argument("--t50-01-ns", type=float, default=None)
    ap.add_argument("--cz02-duration-ns", type=float, default=None)
    ap.add_argument("--q2-pulse-ns", type=float, default=None)
    ap.add_argument("--q2-drag-ns", type=float, default=None)
    ap.add_argument("--q2-phase2", type=float, default=None, help="Parallel closing phase for Q2 (auto-flipped +pi in echo mode).")
    ap.add_argument("--cz01-duration-ns", type=float, default=None)
    ap.add_argument("--q1-pulse-ns", type=float, default=None)
    ap.add_argument("--q1-drag-ns", type=float, default=None)
    ap.add_argument("--q1-phase2", type=float, default=None)
    ap.add_argument("--cnot-duration-ns", type=float, default=None)
    ap.add_argument("--extra-pad-ns", type=float, default=0.0)
    ap.add_argument("--build-only", action="store_true", help="Build & audit circuit locally (0 Q, no network calls).")
    ap.add_argument("--verify-pop", action="store_true", help="Run 1 live Z-population gate (~0.7 Q, 150 shots).")
    ap.add_argument("--pop-shots", type=int, default=150, help="Shots for --verify-pop (default: 150, min 100).")
    ap.add_argument("--submit", action="store_true", help="Submit `ghz5` via dev.submit_task (5.0 Q).")
    ap.add_argument("--dry-run", "--dry", dest="dry_run", action="store_true", help="Quote & validate at 0 Q.")
    ap.add_argument("--resume", action="store_true", help="Reuse saved ghz5_v5_populations.json if present.")
    ap.add_argument("--max-q", type=float, default=DEFAULT_MAX_Q, help=f"Max Q guard (default: {DEFAULT_MAX_Q}).")
    ap.add_argument("--yes", action="store_true", help="Skip interactive [y/N] confirmation prompt.")
    return ap


def main(argv: Sequence[str] | None = None, *, dev: Device | None = None) -> int:
    setup_env()
    ap = build_arg_parser()
    args = ap.parse_args(argv)

    if args.verify_pop and not validate_shots(args.pop_shots):
        return 1
    if not math.isfinite(float(args.max_q)) or float(args.max_q) <= 0.0:
        print(f"Error: --max-q must be > 0, got {args.max_q}", file=sys.stderr)
        return 1

    try:
        qparams, sources = load_calibrated_params(
            args.summary, zz_summary_path=args.zz_summary, q3_recal_path=args.q3_recal
        )
    except FileNotFoundError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    hfc_path = resolve_path(args.cal_summary)
    hfc_summary = load_json(hfc_path) if hfc_path.exists() else {}
    hfc_tasks = hfc_summary.get("tasks", {}) if isinstance(hfc_summary.get("tasks"), dict) else {}

    v5_path = resolve_path(args.v5_cal_summary)
    v5_summary = load_json(v5_path) if v5_path.exists() else {}
    v5_tasks = v5_summary.get("tasks", {}) if isinstance(v5_summary.get("tasks"), dict) else {}

    # 1. Resolve Q0 freq & pi_amp (strictly read-only)
    try:
        q0_f, q0_pi, f_src, a_src = resolve_q0_prereq(
            hfc_summary,
            cli_freq=None,
            cli_pi_amp=None,
            require_freq=True,
            require_amp=True,
            task_name="step7_ghz5_v5",
        )
    except RuntimeError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    params = {q: dict(qparams[q]) for q in ALL_QUBITS}
    params[0]["freq_ghz"] = float(q0_f)
    params[0]["pi_amp"] = float(q0_pi)
    params[0]["pi2_amp"] = 0.5 * float(q0_pi)

    param_sources: dict[str, str] = {"q0_freq": f_src, "q0_amp": a_src}

    # 2. Resolve Q0 pulse duration & DRAG from step6 q0_drag30_check
    q0_chk = v5_tasks.get("q0_drag30_check")
    if isinstance(q0_chk, Mapping):
        q0_pulse_ns = float(args.q0_pulse_ns) if args.q0_pulse_ns is not None else float(q0_chk.get("recommended_q0_pulse_ns", DEFAULT_Q0_PULSE_NS))
        q0_drag_ns = float(args.q0_drag_ns) if args.q0_drag_ns is not None else float(q0_chk.get("recommended_q0_drag_ns", 0.0))
        param_sources["q0_pulse"] = "v5_cal:q0_drag30_check"
    else:
        q0_pulse_ns = float(args.q0_pulse_ns) if args.q0_pulse_ns is not None else DEFAULT_Q0_PULSE_NS
        q0_drag_ns = float(args.q0_drag_ns) if args.q0_drag_ns is not None else 0.0
        param_sources["q0_pulse"] = "default (uncalibrated)"

    # 3. Resolve sqrt-iSWAP(0,4) from step6 sqrt_iswap04_cal (fallback: W5 #264-#266)
    sw04 = v5_tasks.get("sqrt_iswap04_cal")
    if isinstance(sw04, Mapping):
        phi_04 = float(args.phi_04) if args.phi_04 is not None else float(sw04.get("phi_04", DEFAULT_PHI_04))
        t50_04_ns = float(args.t50_04_ns) if args.t50_04_ns is not None else float(sw04.get("recommended_t_50_ns", DEFAULT_T50_04_NS))
        param_sources["sqrt_iswap04"] = "v5_cal:sqrt_iswap04_cal"
    else:
        phi_04 = float(args.phi_04) if args.phi_04 is not None else DEFAULT_PHI_04
        t50_04_ns = float(args.t50_04_ns) if args.t50_04_ns is not None else DEFAULT_T50_04_NS
        param_sources["sqrt_iswap04"] = "W5_measured (#264-#266)"

    phi_01 = float(args.phi_01) if args.phi_01 is not None else DEFAULT_PHI_01
    t50_01_ns = float(args.t50_01_ns) if args.t50_01_ns is not None else DEFAULT_T50_01_NS
    param_sources["sqrt_iswap01"] = "W5_measured (#245-#257)"

    # 4. Resolve CZ(0,4) from cz_jit_cal
    cz_jit = hfc_tasks.get("cz_jit_cal", {})
    cz04_dur = float(cz_jit.get("recommended_cz_durations_ns", {}).get("4", 200.0))
    q4_ph2_par = float(cz_jit.get("recommended_spoke_phase2_rad", {}).get("4", -3.01785))
    q4_pulse_ns = DEFAULT_Q4_PULSE_NS
    q4_drag_ns = float(cz_jit.get("spoke_drags_ns", {}).get("4", DEFAULT_Q4_DRAG_NS))

    # 5. Resolve CZ(0,2) from step6 cz02_20ns_cal (fallback: cz_jit_cal)
    c2_v5 = v5_tasks.get("cz02_20ns_cal")
    if isinstance(c2_v5, Mapping):
        cz02_dur = float(args.cz02_duration_ns) if args.cz02_duration_ns is not None else float(c2_v5["recommended_cz02_duration_ns"])
        q2_pulse_ns = float(args.q2_pulse_ns) if args.q2_pulse_ns is not None else float(c2_v5["q2_pulse_ns"])
        q2_drag_ns = float(args.q2_drag_ns) if args.q2_drag_ns is not None else float(c2_v5["q2_drag_ns"])
        q2_ph2_par = float(args.q2_phase2) if args.q2_phase2 is not None else float(c2_v5["phase2_comp_parallel_rad"])
        param_sources["cz02"] = "v5_cal:cz02_20ns_cal"
    else:
        cz02_dur = float(args.cz02_duration_ns) if args.cz02_duration_ns is not None else float(cz_jit.get("recommended_cz_durations_ns", {}).get("2", DEFAULT_CZ02_DUR_NS))
        q2_pulse_ns = float(args.q2_pulse_ns) if args.q2_pulse_ns is not None else DEFAULT_Q2_PULSE_NS
        q2_drag_ns = float(args.q2_drag_ns) if args.q2_drag_ns is not None else float(cz_jit.get("spoke_drags_ns", {}).get("2", DEFAULT_Q2_DRAG_NS))
        q2_ph2_par = float(args.q2_phase2) if args.q2_phase2 is not None else float(cz_jit.get("recommended_spoke_phase2_rad", {}).get("2", 2.96353))
        param_sources["cz02"] = "hfc:cz_jit_cal (run step6 cz02_20ns_cal first!)"

    # 6. Resolve CZ(0,1) & Q1 closing phase
    c1_v5 = v5_tasks.get("cz01_v5_peak_cal")
    c1_il = hfc_tasks.get("cz01_interleaved_cal", {})
    if args.mode == "sqrt_iswap04_echo" and isinstance(c1_v5, Mapping):
        cz01_dur = float(args.cz01_duration_ns) if args.cz01_duration_ns is not None else float(c1_v5["recommended_cz01_duration_ns"])
        q1_pulse_ns = float(args.q1_pulse_ns) if args.q1_pulse_ns is not None else float(c1_v5["q1_pulse_ns"])
        q1_drag_ns = float(args.q1_drag_ns) if args.q1_drag_ns is not None else float(c1_v5["q1_drag_ns"])
        q1_ph2 = float(args.q1_phase2) if args.q1_phase2 is not None else float(c1_v5["phase2_comp_rad"])
        param_sources["cz01"] = "v5_cal:cz01_v5_peak_cal"
    else:
        default_q1p = 40.0 if args.mode in ("sqrt_iswap04_no_echo", "v3_polished") else DEFAULT_Q1_PULSE_NS
        cz01_dur = float(args.cz01_duration_ns) if args.cz01_duration_ns is not None else float(c1_il.get("recommended_cz01_duration_ns", DEFAULT_CZ01_DUR_NS))
        q1_pulse_ns = float(args.q1_pulse_ns) if args.q1_pulse_ns is not None else default_q1p
        q1_drag_ns = float(args.q1_drag_ns) if args.q1_drag_ns is not None else (0.0 if q1_pulse_ns >= 35.0 else DEFAULT_Q1_DRAG_NS)
        q1_ph2 = float(args.q1_phase2) if args.q1_phase2 is not None else float(c1_il.get("phase2_comp_rad", 3.07378))
        param_sources["cz01"] = "hfc:cz01_interleaved_cal"

    cnot_dur = float(args.cnot_duration_ns) if args.cnot_duration_ns is not None else DEFAULT_CNOT_DUR_NS

    zz_path = resolve_path(args.zz_summary)
    f3_q0_1 = float(params[3]["freq_ghz"]) + DEFAULT_ZZ_03_MHZ * 1e-3
    if zz_path.exists():
        zdata = load_json(zz_path)
        if isinstance(zdata.get("fit_q0_1"), dict) and zdata["fit_q0_1"].get("freq_ghz") is not None:
            f3_q0_1 = float(zdata["fit_q0_1"]["freq_ghz"])

    try:
        ops, timing = build_ghz5_v5_ops(
            params,
            mode=args.mode,
            q0_pulse_ns=q0_pulse_ns,
            q0_drag_ns=q0_drag_ns,
            phi_04=phi_04,
            t50_04_ns=t50_04_ns,
            phi_01=phi_01,
            t50_01_ns=t50_01_ns,
            cz04_duration_ns=cz04_dur,
            q4_phase2_par_rad=q4_ph2_par,
            q4_pulse_ns=q4_pulse_ns,
            q4_drag_ns=q4_drag_ns,
            cz02_duration_ns=cz02_dur,
            q2_phase2_par_rad=q2_ph2_par,
            q2_pulse_ns=q2_pulse_ns,
            q2_drag_ns=q2_drag_ns,
            cz01_duration_ns=cz01_dur,
            q1_phase2_rad=q1_ph2,
            q1_pulse_ns=q1_pulse_ns,
            q1_drag_ns=q1_drag_ns,
            cnot_duration_ns=cnot_dur,
            f3_q0_1_ghz=f3_q0_1,
            extra_pad_idle_ns=float(args.extra_pad_ns),
        )
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    out_dir = resolve_path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    circuit_payload = {
        "task_id": "ghz5",
        "timestamp_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        "mode": args.mode,
        "timing": timing,
        "param_sources": param_sources,
        "parameters": {
            "q0_freq_ghz": float(q0_f),
            "q0_pi_amp": float(q0_pi),
            "q0_pulse_ns": q0_pulse_ns,
            "q0_drag_ns": q0_drag_ns,
            "phi_04": phi_04,
            "t50_04_ns": t50_04_ns,
            "phi_01": phi_01,
            "t50_01_ns": t50_01_ns,
            "cz02_duration_ns": cz02_dur,
            "q2_pulse_ns": q2_pulse_ns,
            "q2_drag_ns": q2_drag_ns,
            "q2_phase2_par_rad": q2_ph2_par,
            "cz01_duration_ns": cz01_dur,
            "q1_pulse_ns": q1_pulse_ns,
            "q1_drag_ns": q1_drag_ns,
            "q1_phase2_rad": q1_ph2,
            "cnot_duration_ns": cnot_dur,
            "f3_q0_1_ghz": f3_q0_1,
            "extra_pad_idle_ns": float(args.extra_pad_ns),
        },
        "operations": ops,
    }
    save_json_atomic(out_dir / "ghz5_v5_circuit.json", sanitize_for_json(circuit_payload))

    print("=" * 82)
    print(f"Artifact X-5 GHZ5 v5 Hardware Circuit ({args.mode})")
    print("=" * 82)
    print(f"  Operations     : {timing['n_operations']} ops (<= 25), duration = {timing['total_duration_ns']:.2f} ns, max_amp = {timing['max_pulse_amp']:.4f}")
    print(f"  Q0 calibration : f0={q0_f:.6f} GHz, pi_amp={q0_pi:.5f}, pulse={q0_pulse_ns:.0f}ns, drag={q0_drag_ns:+.4f}ns [{param_sources['q0_pulse']}]")
    if timing.get("q0_echo_before_ns") is not None:
        print(
            f"  Q0 Hahn Echo   : before={timing['q0_echo_before_ns']:.1f} ns, after={timing['q0_echo_after_ns']:.1f} ns "
            f"-> net un-echoed = {timing['q0_unechoed_delta_ns']:.1f} ns!"
        )
    else:
        print(f"  Q0 Exposure    : un-echoed = {timing['q0_unechoed_delta_ns']:.1f} ns (no Q0 echo)")
    if args.mode in ("sqrt_iswap04_echo", "sqrt_iswap04_no_echo"):
        print(f"  sqrt-iSWAP(0,4): phi={phi_04:.6f}, t_50={t50_04_ns:.3f} ns [{param_sources['sqrt_iswap04']}] (ZERO CZ(0,4)!)")
    elif args.mode == "sqrt_iswap01_echo":
        print(f"  sqrt-iSWAP(0,1): phi={phi_01:.6f}, t_50={t50_01_ns:.3f} ns [{param_sources['sqrt_iswap01']}] (ZERO CZ(0,1)!)")
    print(f"  Q2 / CZ(0,2)   : dur={cz02_dur:.2f} ns, pulse={q2_pulse_ns:.0f}ns, ph2_par={q2_ph2_par:+.4f}, active={timing['q2_active_ns']:.1f} ns [{param_sources['cz02']}]")
    print(f"  Q1 Window      : t_cc = {timing['q1_t_cc_ns']:.1f} ns, CZ(0,1)={cz01_dur:.2f} ns, pulse={q1_pulse_ns:.0f}ns, ph2={q1_ph2:+.4f} [{param_sources['cz01']}]")
    print(f"  Q3 Selective   : CNOT(0->3) = {cnot_dur:.0f} ns @ {f3_q0_1:.6f} GHz")
    print(f"  Saved locally  : {out_dir / 'ghz5_v5_circuit.json'}")
    print("=" * 82)

    if args.build_only or (not args.verify_pop and not args.submit):
        return 0

    device = init_device(dev)
    if device is None:
        return 1

    status_before = device.status()
    pricing = device.pricing()
    q0_const = float(pricing.get("Q0", 600.0))
    q_now = float(status_before["query_cost_total"])
    q_cap = float(status_before.get("query_cost_cap", 5000.0))

    pop_path = out_dir / "ghz5_v5_populations.json"
    need_live_pop = False
    res_pop: Result | None = None
    if args.verify_pop:
        if args.resume and pop_path.exists():
            res_pop, saved_ops, _ = load_experiment(pop_path)
            if int(res_pop.shots) != int(args.pop_shots) or len(saved_ops) != len(ops):
                res_pop = None
                need_live_pop = True
            else:
                print(f"[Resume] Loaded existing ghz5_v5_populations.json (query #{res_pop.query_number}, 0 Q).")
        else:
            need_live_pop = True

    est_pop_cost = 0.0
    est_pop_sec: float | None = 0.0
    if need_live_pop:
        est_pop_cost = float(device.quote(ops, measure=list(ALL_QUBITS), shots=int(args.pop_shots)))
        est_pop_sec = device.quote_time(ops, measure=list(ALL_QUBITS), shots=int(args.pop_shots))
        if est_pop_sec is not None and float(est_pop_sec) >= 120.0:
            print(f"[ABORT] Population query sim time {est_pop_sec:.1f}s >= 120s limit.", file=sys.stderr)
            return 1

    est_submit_cost = TASK_SUBMIT_COST_Q if args.submit else 0.0
    est_submit_sec: float | None = 0.0
    if args.submit:
        est_submit_sec = device.quote_time(ops, measure=list(ALL_QUBITS), shots=100)
        if est_submit_sec is not None and float(est_submit_sec) >= 120.0:
            print(f"[ABORT] Submit sim time {est_submit_sec:.1f}s >= 120s limit.", file=sys.stderr)
            return 1

    total_est_q = est_pop_cost + est_submit_cost
    q_after = q_now + total_est_q
    eff_now = 1.0 / (1.0 + q_now / q0_const)
    eff_after = 1.0 / (1.0 + q_after / q0_const)

    print("\n" + "=" * 82)
    print(f"GHZ5 v5 Live Execution Quote & Safety Plan ({args.mode})")
    print("=" * 82)
    if need_live_pop:
        t_s = f"{est_pop_sec:.2f} s" if est_pop_sec is not None else "n/a"
        print(f"  --verify-pop   : 1 query, {args.pop_shots} shots, est {est_pop_cost:.4f} Q (sim time: {t_s})")
    if args.submit:
        t_s = f"{est_submit_sec:.2f} s" if est_submit_sec is not None else "n/a"
        print(f"  --submit ghz5  : 1 task attempt, {TASK_SUBMIT_COST_Q:.4f} Q (preflight sim time: {t_s})")
    print(f"  Total est cost : {total_est_q:.4f} Q (budget cap --max-q: {args.max_q:.4f} Q)")
    print(f"  Q total        : {q_now:.4f} -> {q_after:.4f} (efficiency {eff_now*100:.2f}% -> {eff_after*100:.2f}%)")
    print("=" * 82)

    if args.dry_run:
        print("[DRY-RUN] 0 Q spent. No live calls executed.")
        return 0
    if total_est_q > float(args.max_q) + 1e-9:
        print(f"[BUDGET GUARD] Estimated cost {total_est_q:.4f} Q exceeds --max-q={args.max_q:.4f} Q.", file=sys.stderr)
        return 2
    if q_after >= q_cap:
        print(f"[CAP GUARD] Projected Q={q_after:.2f} would exceed server cap {q_cap:.2f}.", file=sys.stderr)
        return 2

    if total_est_q > 0.0 and not args.yes:
        ans = input(f"Proceed with live GHZ5 v5 execution (~{total_est_q:.4f} Q)? [y/N]: ").strip().lower()
        if ans not in ("y", "yes"):
            print("Aborted by user (0 Q spent).")
            return 0

    spent = 0.0
    pop_summary: dict[str, Any] | None = None
    submit_summary: dict[str, Any] | None = None

    try:
        if need_live_pop:
            res_pop = device.run(ops, measure=list(ALL_QUBITS), shots=int(args.pop_shots))
            spent += float(res_pop.cost or 0.0)
            save_single_experiment(
                pop_path,
                res_pop,
                ops,
                metadata={"task": "ghz5", "mode": args.mode, "kind": "ghz5_v5_populations"},
            )
        if res_pop is not None:
            pop_summary = analyze_ghz5_v5_populations(res_pop, params)
            print("\n=== Live GHZ5 v5 Z-Basis Population Gate ===")
            print(
                f"  P(00000) = {pop_summary['p00000']*100:.2f}%, P(11111) = {pop_summary['p11111']*100:.2f}% "
                f"-> P(GHZ) = {pop_summary['ghz_population']*100:.2f}% +/- {pop_summary['ghz_population_se']*100:.2f}% (v3 was 82.00%)"
            )
            fl = pop_summary["per_qubit_flip_errors"]
            print(
                f"  Single-qubit flips : Q0={fl['q0']*100:.2f}%, Q1={fl['q1']*100:.2f}%, "
                f"Q2={fl['q2']*100:.2f}%, Q3={fl['q3']*100:.2f}%, Q4={fl['q4']*100:.2f}%"
            )
            print(f"  Top states         : {pop_summary['top_states'][:5]}")
            print(f"  Gate Verdict       : {pop_summary['verdict']}")

        if args.submit:
            if spent + TASK_SUBMIT_COST_Q > float(args.max_q) + 1e-9:
                raise RuntimeError(
                    f"Spent {spent:.4f} Q + submit {TASK_SUBMIT_COST_Q:.4f} Q exceeds --max-q={args.max_q:.4f} Q."
                )
            attempt = device.submit_task("ghz5", ops)
            spent += float(attempt.get("cost", TASK_SUBMIT_COST_Q))
            qn = attempt.get("query_number")
            task_fname = f"task_ghz5_q{qn}.json" if qn is not None else "task_ghz5_latest.json"
            task_payload = {
                "task_id": "ghz5",
                "score": attempt.get("score"),
                "best_score": attempt.get("best_score"),
                "query_number": qn,
                "cost": attempt.get("cost", TASK_SUBMIT_COST_Q),
                "query_cost_total": attempt.get("query_cost_total"),
                "mode": args.mode,
                "timing": timing,
                "operations": ops,
                "timestamp_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
            }
            save_json_atomic(out_dir / task_fname, sanitize_for_json(task_payload))
            submit_summary = {
                "task_id": "ghz5",
                "score": attempt.get("score"),
                "best_score": attempt.get("best_score"),
                "query_number": qn,
                "file": str(out_dir / task_fname),
            }
            print("\n=== Live GHZ5 v5 Task Submission ===")
            print(
                f"  Query #{qn}: ghz5 F' = {attempt.get('score')} (best = {attempt.get('best_score')}) "
                f"-> saved to {out_dir / task_fname}"
            )
    except ConnectionLost as exc:
        print(f"\n[CONNECTION LOST] {exc}\nDo NOT blindly retry! Check dev.last_queries() and use --resume.", file=sys.stderr)
        return 3
    except RuntimeError as exc:
        print(f"\n[BUDGET GUARD] {exc}", file=sys.stderr)
        return 2
    except QHackError as exc:
        print(f"\n[SERVER ERROR HTTP {exc.status}] {exc.detail}", file=sys.stderr)
        return 1

    summary_path = out_dir / "ghz5_v5_summary.json"
    existing_out: dict[str, Any] = load_json(summary_path) if summary_path.exists() else {}
    qnums: set[int] = set(int(q) for q in existing_out.get("query_numbers", []))
    if pop_summary and pop_summary.get("query_number") is not None:
        qnums.add(int(pop_summary["query_number"]))
    if submit_summary and submit_summary.get("query_number") is not None:
        qnums.add(int(submit_summary["query_number"]))

    merged_summary = {
        "task_id": "ghz5",
        "timestamp_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        "mode": args.mode,
        "timing": timing,
        "param_sources": param_sources,
        "last_run_spent_q": round(float(spent), 4),
        "query_numbers": sorted(qnums),
        "sources": sources,
        "populations": pop_summary if pop_summary is not None else existing_out.get("populations"),
        "submission": submit_summary if submit_summary is not None else existing_out.get("submission"),
    }
    save_json_atomic(summary_path, sanitize_for_json(merged_summary))

    status_after = device.status()
    print(
        f"\nSaved summary  : {summary_path}\n"
        f"Spent this run : {spent:.4f} Q | Total Q = {float(status_after['query_cost_total']):.4f} "
        f"| Efficiency = {float(status_after['efficiency']) * 100:.2f}%"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
