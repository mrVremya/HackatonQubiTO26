"""Phase 3 Step 6 — Sequential Hardware Calibration Suite for GHZ5 v5 (Target: F' > 0.90).

Designed to be run ONE task at a time manually in sequence (with `--dry-run`, `--max-q`,
`--resume`, and `[y/N]` confirmation on every live run):

  1. `q0_drag30_check`    (3 queries, ~0.65 Q):
       5x X(Q0, 30 ns, amp=0.534) comparing drag = {0.0, +0.3738, -0.3738} ns.
       Verifies clean Q0 echo pulse (fixing v4's -5.6% drop from 20 ns amp=0.80 drag=0)
       and locks the hardware-verified DRAG sign empirically.

  2. `sqrt_iswap04_cal`   (3 queries, ~0.75 Q):
       3-point swap timing scan around t_50 ~ 65.5 ns at hardware-proven phi_0 = 0.210832
       (W5 F'=0.917, 97.6% swap). Locks exact 50/50 Bell split time for sqrt-iSWAP(0,4),
       eliminating CZ(0,4) completely (-160 ns vs v3!).

  3. `cz02_20ns_cal`      (4 queries, ~1.05 Q):
       Direct 4-query conditional Ramsey calibration of CZ(0,2) at 191.85 ns with gentler
       16-20 ns half-DRAG pulses (fixing Q2's 4.0% Z-flip error in v3 #293).

  4. `cz01_v5_peak_cal`   (4 queries, ~1.25 Q):
       In-context 4-query Q1 conditional Ramsey replicating the EXACT GHZ5 v5 Q1 window
       (Open Q1 -> Q2 anti-parallel -> Single Midpoint X(Q0) Echo -> CNOT(0->3, 70 ns) ->
       CZ(0,1, ~175 ns) -> Close Q1, t_cc ~ 519 ns right on the #305-308 peak!).
       Measures [0, 1, 2, 3] for free in-context Q0/Q2/Q3 flip diagnostics.

  5. `q1_ramsey_550_probe` (4 queries, ~0.85 Q, OPTIONAL wildcard for Plan B zero-CZ(0,1)):
       Isolated Q1 quadrature Ramsey at idle = {515, 555} ns to test whether Q1 coherence
       remains >= 0.90 at ~560 ns for the zero-CZ(0,1) sqrt-iSWAP(0,1) architecture.

NEVER alters parameters from simulator outputs. Pure Python stdlib + NumPy.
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

from phase1.storage import sanitize_for_json, save_json_atomic
from phase2.common import (
    DEFAULT_Q3_RECAL,
    DEFAULT_SUMMARY,
    DEFAULT_ZZ_SUMMARY,
    PULSE_NS,
    clamp_amp,
    confirm_or_abort,
    get_resume_split,
    init_device,
    load_calibrated_params,
    load_json,
    print_quote_banner,
    quote_specs,
    resolve_path,
    run_sweep_specs,
    setup_env,
    validate_shots,
)
from phase3_ghz.high_fidelity_cal import (
    DEFAULT_CAL_SUMMARY_NAME,
    DEFAULT_OUTPUT_DIR as DEFAULT_HFC_DIR,
    DEFAULT_ZZ_03_MHZ,
    _complex_z,
    _postselected_p1,
    collect_query_numbers,
    parse_float_csv,
    pt_classify,
    resolve_q0_prereq,
)
from phase3_ghz.simulator import wrap_pi
from qhack_client import ConnectionLost, Device, QHackError, cz, idle, pulse, set_flux

DEFAULT_CAL_SUMMARY = DEFAULT_HFC_DIR / DEFAULT_CAL_SUMMARY_NAME
DEFAULT_OUTPUT_DIR = Path("results/phase3_ghz/ghz5_v5_cal")
DEFAULT_V5_SUMMARY_NAME = "ghz5_v5_cal_summary.json"

ALL_V5_CAL_TASKS: tuple[str, ...] = (
    "q0_drag30_check",
    "sqrt_iswap04_cal",
    "cz02_20ns_cal",
    "cz01_v5_peak_cal",
    "q1_ramsey_550_probe",
)

# Hardware-grounded defaults from Artifact X-5 measurements (#1-#310)
DEFAULT_Q0_PULSE_NS = 30.0
DEFAULT_Q0_HALF_DRAG_NS = 0.3738  # 0.5 / (2*pi*0.2129 GHz)
DEFAULT_PHI_04 = 0.210832  # Hardware-verified in W5 (#264-#266, 97.6% swap, F'=0.917)
DEFAULT_SQRT_ISWAP04_TIMES_NS: tuple[float, ...] = (62.0, 66.0, 70.0)
DEFAULT_Q2_PULSE_NS = 16.0  # amp = 0.535 (vs 0.713 at 12 ns), keeps Q1 t_cc ~ 519 ns
DEFAULT_Q2_DRAG_NS = 0.3621  # 0.5 / (2*pi*0.2198 GHz)
DEFAULT_CZ02_DUR_NS = 191.85
DEFAULT_Q1_PULSE_NS = 20.0  # amp = 0.410 (clean, centers Q1 at 518.9 ns with 0 idle)
DEFAULT_Q1_DRAG_NS = 0.3115  # 0.5 / (2*pi*0.2555 GHz); auto-zeroed if q1_pulse_ns >= 35
DEFAULT_CZ01_DUR_NS = 175.0  # 5-calibration hardware mean (174.9 +/- 5.0 ns)
DEFAULT_CNOT_DUR_NS = 70.0  # 98% selective CNOT(0->3)
DEFAULT_Q1_PROBE_IDLES_NS: tuple[float, ...] = (515.0, 555.0)
DEFAULT_CZ_RECAL_THRESHOLD_RAD = 0.08

DEFAULT_MAX_Q_BY_TASK: dict[str, float] = {
    "q0_drag30_check": 1.2,
    "sqrt_iswap04_cal": 1.5,
    "cz02_20ns_cal": 2.0,
    "cz01_v5_peak_cal": 2.5,
    "q1_ramsey_550_probe": 1.5,
}


# ---------------------------------------------------------------------------
# Group Builders (Pure Functions, Hardware-Safe Ops)
# ---------------------------------------------------------------------------


def build_q0_drag30_check_groups(
    *,
    q0_freq_ghz: float,
    q0_pi_amp: float,
    q0_pulse_ns: float = DEFAULT_Q0_PULSE_NS,
    half_drag_ns: float = DEFAULT_Q0_HALF_DRAG_NS,
    pulse_count: int = 5,
) -> dict[str, dict[str, Any]]:
    """3-query amplified 5x X(Q0, 30 ns) DRAG sign & fidelity test: drag in {0, +half, -half}."""
    dur = float(q0_pulse_ns)
    if not math.isfinite(dur) or dur <= 0.0:
        raise ValueError(f"q0_pulse_ns must be > 0, got {q0_pulse_ns}")
    k_p = int(pulse_count)
    if k_p <= 0 or k_p % 2 == 0 or k_p > 25:
        raise ValueError(f"pulse_count must be odd in [1, 25], got {pulse_count}")

    f0 = float(q0_freq_ghz)
    amp = clamp_amp(float(q0_pi_amp) * (PULSE_NS / dur))
    drags = [0.0, round(abs(float(half_drag_ns)), 4), round(-abs(float(half_drag_ns)), 4)]
    labels = ["drag_0", "drag_pos", "drag_neg"]

    specs: list[dict[str, Any]] = []
    for d_val, lbl in zip(drags, labels):
        ops = [pulse(0, amp, f0, dur, phase_rad=0.0, drag=d_val) for _ in range(k_p)]
        specs.append(
            {
                "x": float(d_val),
                "ops": ops,
                "measure": [0],
                "point_meta": {
                    "task": "q0_drag30_check",
                    "label": lbl,
                    "q0_pulse_ns": dur,
                    "amplitude": round(amp, 6),
                    "drag_ns": d_val,
                    "pulse_count": k_p,
                },
            }
        )
    return {
        "q0_drag30_check": {
            "filename": "q0_drag30_check.json",
            "axis_name": "x",
            "axis_values": drags,
            "specs": specs,
            "metadata": {
                "task": "q0_drag30_check",
                "q0_freq_ghz": f0,
                "q0_pulse_ns": dur,
                "amplitude": round(amp, 6),
                "pulse_count": k_p,
                "drags_ns": drags,
            },
        }
    }


def build_sqrt_iswap04_cal_groups(
    *,
    q0_freq_ghz: float,
    q0_pi_amp: float,
    q0_pulse_ns: float = DEFAULT_Q0_PULSE_NS,
    q0_drag_ns: float = 0.0,
    phi_04: float = DEFAULT_PHI_04,
    times_ns: Sequence[float] = DEFAULT_SQRT_ISWAP04_TIMES_NS,
) -> dict[str, dict[str, Any]]:
    """3-query swap timing scan on (Q0, Q4) around 50/50 split at phi_04."""
    dur0 = float(q0_pulse_ns)
    if not math.isfinite(dur0) or dur0 <= 0.0:
        raise ValueError(f"q0_pulse_ns must be > 0, got {q0_pulse_ns}")
    phi = float(phi_04)
    if not math.isfinite(phi) or abs(phi) > 0.5:
        raise ValueError(f"phi_04 must be in [-0.5, 0.5], got {phi_04}")
    t_list = [float(t) for t in times_ns]
    if not t_list or any((not math.isfinite(t)) or t <= 0.0 for t in t_list):
        raise ValueError(f"times_ns must contain strictly positive finite values (no idle(0)), got {times_ns}")

    f0 = float(q0_freq_ghz)
    amp0 = clamp_amp(float(q0_pi_amp) * (PULSE_NS / dur0))

    specs: list[dict[str, Any]] = []
    for t_ns in t_list:
        ops = [
            pulse(0, amp0, f0, dur0, phase_rad=0.0, drag=float(q0_drag_ns)),
            set_flux(0, round(phi, 6)),
            idle(round(t_ns, 3)),
            set_flux(0, 0.0),
        ]
        specs.append(
            {
                "x": round(t_ns, 3),
                "ops": ops,
                "measure": [0, 4],
                "point_meta": {
                    "task": "sqrt_iswap04_cal",
                    "phi_04": round(phi, 6),
                    "idle_ns": round(t_ns, 3),
                    "q0_pulse_ns": dur0,
                    "q0_drag_ns": round(float(q0_drag_ns), 4),
                },
            }
        )
    return {
        "sqrt_iswap04_cal": {
            "filename": "sqrt_iswap04_cal.json",
            "axis_name": "durations_ns",
            "axis_values": [round(t, 3) for t in t_list],
            "specs": specs,
            "metadata": {
                "task": "sqrt_iswap04_cal",
                "edge": [0, 4],
                "phi_04": round(phi, 6),
                "q0_pulse_ns": dur0,
                "q0_drag_ns": round(float(q0_drag_ns), 4),
            },
        }
    }


def build_cz02_20ns_cal_groups(
    qparams: Mapping[int, Mapping[str, Any]],
    *,
    q0_freq_ghz: float,
    q0_pi_amp: float,
    q0_pulse_ns: float = DEFAULT_Q0_PULSE_NS,
    q0_drag_ns: float = 0.0,
    cz02_duration_ns: float = DEFAULT_CZ02_DUR_NS,
    q2_pulse_ns: float = DEFAULT_Q2_PULSE_NS,
    q2_drag_ns: float = DEFAULT_Q2_DRAG_NS,
) -> dict[str, dict[str, Any]]:
    """4-query conditional Ramsey verifying CZ(0,2) angle and closing phase with gentler Q2 pulses."""
    dur_cz = float(cz02_duration_ns)
    dur0 = float(q0_pulse_ns)
    dur2 = float(q2_pulse_ns)
    if dur_cz <= 0.0 or dur0 <= 0.0 or dur2 <= 0.0:
        raise ValueError("All pulse and CZ durations must be > 0.")

    f0 = float(q0_freq_ghz)
    pi0 = clamp_amp(float(q0_pi_amp) * (PULSE_NS / dur0))
    f2 = float(qparams[2]["freq_ghz"])
    pi2_2 = clamp_amp(float(qparams[2]["pi2_amp"]) * (PULSE_NS / dur2))
    drag2 = 0.0 if dur2 >= 35.0 else float(q2_drag_ns)
    cz_op = cz(0, 2) if math.isclose(dur_cz, 200.0, abs_tol=1e-6) else cz(0, 2, duration_ns=round(dur_cz, 3))

    groups: dict[str, dict[str, Any]] = {}
    for axis_lbl, ph2 in (("x", 0.0), ("y", 0.5 * math.pi)):
        specs_ax: list[dict[str, Any]] = []
        for ctrl_state in (0, 1):
            ops: list[dict[str, Any]] = []
            if ctrl_state == 1:
                ops.append(pulse(0, pi0, f0, dur0, phase_rad=0.0, drag=float(q0_drag_ns)))
            ops.append(pulse(2, pi2_2, f2, dur2, phase_rad=0.0, drag=drag2))
            ops.append(dict(cz_op))
            ops.append(pulse(2, pi2_2, f2, dur2, phase_rad=ph2, drag=drag2))
            specs_ax.append(
                {
                    "x": float(ctrl_state),
                    "ops": ops,
                    "measure": [0, 2],
                    "point_meta": {
                        "task": "cz02_20ns_cal",
                        "axis": axis_lbl.upper(),
                        "ctrl_state": ctrl_state,
                        "cz02_duration_ns": round(dur_cz, 3),
                        "q2_pulse_ns": dur2,
                    },
                }
            )
        groups[f"cz02_20ns_{axis_lbl}"] = {
            "filename": f"cz02_20ns_{axis_lbl}.json",
            "axis_name": "x",
            "axis_values": [0.0, 1.0],
            "specs": specs_ax,
            "metadata": {
                "task": "cz02_20ns_cal",
                "axis": axis_lbl.upper(),
                "cz02_duration_ns": round(dur_cz, 3),
                "q2_pulse_ns": dur2,
                "q2_drag_ns": round(drag2, 4),
                "q0_pulse_ns": dur0,
                "q0_drag_ns": round(float(q0_drag_ns), 4),
            },
        }
    return groups


def build_cz01_v5_peak_cal_groups(
    qparams: Mapping[int, Mapping[str, Any]],
    *,
    q0_freq_ghz: float,
    q0_pi_amp: float,
    q0_pulse_ns: float = DEFAULT_Q0_PULSE_NS,
    q0_drag_ns: float = 0.0,
    cz02_duration_ns: float = DEFAULT_CZ02_DUR_NS,
    q2_pulse_ns: float = DEFAULT_Q2_PULSE_NS,
    q2_drag_ns: float = DEFAULT_Q2_DRAG_NS,
    q2_phase2_antiparallel_rad: float = wrap_pi(2.96353 + math.pi),
    cnot_duration_ns: float = DEFAULT_CNOT_DUR_NS,
    f3_q0_1_ghz: float | None = None,
    cz01_duration_ns: float = DEFAULT_CZ01_DUR_NS,
    q1_pulse_ns: float = DEFAULT_Q1_PULSE_NS,
    q1_drag_ns: float = DEFAULT_Q1_DRAG_NS,
    extra_pad_idle_ns: float = 0.0,
) -> dict[str, dict[str, Any]]:
    """4-query in-context Q1 conditional Ramsey for GHZ5 v5 (Plan A: sqrt_iswap04_echo).

    Replicates the EXACT Q1 timing window of GHZ5 v5:
      Open Q1 -> Q2 (anti-parallel to Q0) -> Midpoint X(Q0) Echo -> CNOT(0->3) -> CZ(0,1) -> Close Q1.

    Control indexing (`x = final_ctrl` in {0, 1} = Q0 state DURING CZ(0,1) and measurement):
      - `final_ctrl = 0` (Branch A -> |00000>): starts with Q0=|1> (initial X(Q0)) so midpoint X(Q0)
        flips Q0 -> |0> before CNOT(0->3) and CZ(0,1). Q2 and Q3 stay in |0>.
      - `final_ctrl = 1` (Branch B -> |11111>): starts with Q0=|0> so Q2 flips to |1> (anti-parallel),
        then midpoint X(Q0) flips Q0 -> |1>, CNOT(0->3) flips Q3 -> |1>, and Q0=|1> during CZ(0,1).
    """
    dur0 = float(q0_pulse_ns)
    dur1 = float(q1_pulse_ns)
    dur2 = float(q2_pulse_ns)
    dur_cz02 = float(cz02_duration_ns)
    dur_cz01 = float(cz01_duration_ns)
    dur_cnot = float(cnot_duration_ns)
    pad = float(extra_pad_idle_ns)
    if any(v <= 0.0 for v in (dur0, dur1, dur2, dur_cz02, dur_cz01, dur_cnot)) or pad < 0.0:
        raise ValueError("Invalid pulse/CZ/pad duration in build_cz01_v5_peak_cal_groups.")

    f0 = float(q0_freq_ghz)
    pi0 = clamp_amp(float(q0_pi_amp) * (PULSE_NS / dur0))
    f1 = float(qparams[1]["freq_ghz"])
    pi2_1 = clamp_amp(float(qparams[1]["pi2_amp"]) * (PULSE_NS / dur1))
    drag1 = 0.0 if dur1 >= 35.0 else float(q1_drag_ns)
    f2 = float(qparams[2]["freq_ghz"])
    pi2_2 = clamp_amp(float(qparams[2]["pi2_amp"]) * (PULSE_NS / dur2))
    drag2 = 0.0 if dur2 >= 35.0 else float(q2_drag_ns)
    f3_1 = (
        float(f3_q0_1_ghz)
        if f3_q0_1_ghz is not None
        else float(qparams[3]["freq_ghz"]) + DEFAULT_ZZ_03_MHZ * 1e-3
    )
    sel3_amp = clamp_amp(float(qparams[3]["pi_amp"]) * (PULSE_NS / dur_cnot))

    cz2_op = cz(0, 2) if math.isclose(dur_cz02, 200.0, abs_tol=1e-6) else cz(0, 2, duration_ns=round(dur_cz02, 3))
    cz1_op = cz(0, 1) if math.isclose(dur_cz01, 200.0, abs_tol=1e-6) else cz(0, 1, duration_ns=round(dur_cz01, 3))

    in_window_overhead = 2.0 * dur2 + dur_cz02 + dur0 + dur_cnot
    tot_idle = in_window_overhead + dur_cz01 + pad
    t_cc = tot_idle + dur1

    groups: dict[str, dict[str, Any]] = {}
    for axis_lbl, ph2 in (("x", 0.0), ("y", 0.5 * math.pi)):
        specs_ax: list[dict[str, Any]] = []
        for final_ctrl in (0, 1):
            ops: list[dict[str, Any]] = []
            # Because midpoint X(Q0) flips Q0 before CNOT(0->3) and CZ(0,1),
            # start in Q0=|1> to obtain final_ctrl=0 (Branch A), or Q0=|0> for final_ctrl=1 (Branch B).
            if final_ctrl == 0:
                ops.append(pulse(0, pi0, f0, dur0, phase_rad=0.0, drag=float(q0_drag_ns)))
            # Open Q1
            ops.append(pulse(1, pi2_1, f1, dur1, phase_rad=0.0, drag=drag1))
            # Q2 anti-parallel to initial Q0 (aligned with final Q0 after midpoint X(Q0))
            ops.append(pulse(2, pi2_2, f2, dur2, phase_rad=0.0, drag=drag2))
            ops.append(dict(cz2_op))
            ops.append(pulse(2, pi2_2, f2, dur2, phase_rad=float(q2_phase2_antiparallel_rad), drag=drag2))
            # Single midpoint X(Q0) Hahn echo (while Q3=|0> -> zero ZZ!)
            ops.append(pulse(0, pi0, f0, dur0, phase_rad=0.0, drag=float(q0_drag_ns)))
            # Selective CNOT(0 -> 3)
            ops.append(pulse(3, sel3_amp, f3_1, dur_cnot, phase_rad=0.0, drag=0.0))
            # CZ(0, 1) + optional pad + Close Q1
            ops.append(dict(cz1_op))
            if pad > 0.0:
                ops.append(idle(round(pad, 3)))
            ops.append(pulse(1, pi2_1, f1, dur1, phase_rad=ph2, drag=drag1))

            specs_ax.append(
                {
                    "x": float(final_ctrl),
                    "ops": ops,
                    "measure": [0, 1, 2, 3],
                    "point_meta": {
                        "task": "cz01_v5_peak_cal",
                        "axis": axis_lbl.upper(),
                        "final_ctrl_q0": final_ctrl,
                        "init_q0": 1 - final_ctrl,
                        "cz01_duration_ns": round(dur_cz01, 3),
                        "t_cc_ns": round(t_cc, 3),
                    },
                }
            )
        groups[f"cz01_v5_peak_{axis_lbl}"] = {
            "filename": f"cz01_v5_peak_{axis_lbl}.json",
            "axis_name": "x",
            "axis_values": [0.0, 1.0],
            "specs": specs_ax,
            "metadata": {
                "task": "cz01_v5_peak_cal",
                "axis": axis_lbl.upper(),
                "cz01_duration_ns": round(dur_cz01, 3),
                "cz02_duration_ns": round(dur_cz02, 3),
                "q0_pulse_ns": dur0,
                "q0_drag_ns": round(float(q0_drag_ns), 4),
                "q1_pulse_ns": dur1,
                "q1_drag_ns": round(drag1, 4),
                "q2_pulse_ns": dur2,
                "q2_drag_ns": round(drag2, 4),
                "cnot_duration_ns": dur_cnot,
                "extra_pad_idle_ns": round(pad, 3),
                "total_q1_idle_ns": round(tot_idle, 3),
                "t_center_to_center_ns": round(t_cc, 3),
            },
        }
    return groups


def build_q1_ramsey_550_probe_groups(
    qparams: Mapping[int, Mapping[str, Any]],
    *,
    idles_ns: Sequence[float] = DEFAULT_Q1_PROBE_IDLES_NS,
    q1_pulse_ns: float = DEFAULT_Q1_PULSE_NS,
    q1_drag_ns: float = DEFAULT_Q1_DRAG_NS,
) -> dict[str, dict[str, Any]]:
    """4-query isolated Q1 quadrature Ramsey at idle in {515, 555} ns (Plan B feasibility probe)."""
    dur1 = float(q1_pulse_ns)
    t_list = [float(t) for t in idles_ns]
    if dur1 <= 0.0 or not t_list or any((not math.isfinite(t)) or t <= 0.0 for t in t_list):
        raise ValueError("Invalid idle or pulse duration for q1_ramsey_550_probe.")

    f1 = float(qparams[1]["freq_ghz"])
    pi2_1 = clamp_amp(float(qparams[1]["pi2_amp"]) * (PULSE_NS / dur1))
    drag1 = 0.0 if dur1 >= 35.0 else float(q1_drag_ns)

    groups: dict[str, dict[str, Any]] = {}
    for axis_lbl, ph2 in (("x", 0.0), ("y", 0.5 * math.pi)):
        specs_ax: list[dict[str, Any]] = []
        for t_ns in t_list:
            ops = [
                pulse(1, pi2_1, f1, dur1, phase_rad=0.0, drag=drag1),
                idle(round(t_ns, 3)),
                pulse(1, pi2_1, f1, dur1, phase_rad=ph2, drag=drag1),
            ]
            specs_ax.append(
                {
                    "x": round(t_ns, 3),
                    "ops": ops,
                    "measure": [1],
                    "point_meta": {
                        "task": "q1_ramsey_550_probe",
                        "axis": axis_lbl.upper(),
                        "idle_ns": round(t_ns, 3),
                        "t_cc_ns": round(t_ns + dur1, 3),
                    },
                }
            )
        groups[f"q1_ramsey_550_{axis_lbl}"] = {
            "filename": f"q1_ramsey_550_{axis_lbl}.json",
            "axis_name": "durations_ns",
            "axis_values": [round(t, 3) for t in t_list],
            "specs": specs_ax,
            "metadata": {
                "task": "q1_ramsey_550_probe",
                "axis": axis_lbl.upper(),
                "q1_pulse_ns": dur1,
                "q1_drag_ns": round(drag1, 4),
            },
        }
    return groups


# ---------------------------------------------------------------------------
# Analysis Functions (Strictly from Measured Hardware Data)
# ---------------------------------------------------------------------------


def analyze_q0_drag30_check(
    pts: Sequence[dict[str, Any]],
    clf0: Mapping[str, Any],
    *,
    q0_pulse_ns: float,
    pulse_count: int = 5,
) -> dict[str, Any]:
    """Select best DRAG sign/value for 30 ns X(Q0) from amplified 5x X(Q0) measurement."""
    rows: list[dict[str, Any]] = []
    for pt in pts:
        cl = pt_classify(pt, 0, clf0)
        d_ns = float(pt["x"])
        rows.append(
            {
                "drag_ns": round(d_ns, 4),
                "query_number": pt.get("query_number"),
                "p1": round(float(cl["p1"]), 4),
                "p1_se": round(float(cl["p1_se"]), 4),
                "p1_hard": round(float(cl["p1_hard"]), 4),
            }
        )
    best = max(rows, key=lambda r: r["p1"])
    zero_row = min(rows, key=lambda r: abs(r["drag_ns"]))
    # Require best non-zero DRAG to beat drag=0 by at least 1% (else keep simple drag=0.0)
    if abs(best["drag_ns"]) > 1e-6 and (best["p1"] - zero_row["p1"]) >= 0.01:
        rec_drag = float(best["drag_ns"])
        best_p1 = float(best["p1"])
    else:
        rec_drag = 0.0
        best_p1 = float(zero_row["p1"])

    pulse_clean = bool(best_p1 >= 0.88)
    rec_pulse_ns = float(q0_pulse_ns) if pulse_clean else PULSE_NS
    if not pulse_clean:
        rec_drag = 0.0
        verdict = (
            f"Q0_30NS_DEGRADED: Best {pulse_count}x X(Q0, {q0_pulse_ns:.0f}ns) p1={best_p1:.3f} < 0.88 "
            f"(vs #226 40ns benchmark 0.940). Fall back to 40 ns Q0 pulse (drag=0.0) or zero-echo mode!"
        )
    else:
        verdict = (
            f"Q0_30NS_CLEAN: {pulse_count}x X(Q0, {q0_pulse_ns:.0f}ns, drag={rec_drag:+.4f}ns) reached "
            f"p1={best_p1:.3f} (drag=0 gave {zero_row['p1']:.3f}). Proceed to `--tasks sqrt_iswap04_cal`!"
        )
    return {
        "q0_pulse_ns": float(q0_pulse_ns),
        "pulse_count": int(pulse_count),
        "rows": rows,
        "best_p1": round(best_p1, 4),
        "recommended_q0_pulse_ns": rec_pulse_ns,
        "recommended_q0_drag_ns": round(rec_drag, 4),
        "pulse_clean": pulse_clean,
        "verdict": verdict,
        "query_numbers": collect_query_numbers(pts),
    }


def analyze_sqrt_iswap04_cal(
    pts: Sequence[dict[str, Any]],
    qparams: Mapping[int, Mapping[str, Any]],
    *,
    phi_04: float,
    q0_pulse_ns: float,
    q0_drag_ns: float,
) -> dict[str, Any]:
    """Fit exact 50/50 Bell-split time t_50_ns on (Q0, Q4) from measured swap points."""
    ts: list[float] = []
    p0s: list[float] = []
    p4s: list[float] = []
    p_avg_swap: list[float] = []
    rows: list[dict[str, Any]] = []
    for pt in pts:
        t_ns = float(pt["x"])
        c0 = pt_classify(pt, 0, qparams[0]["clf"])
        c4 = pt_classify(pt, 4, qparams[4]["clf"])
        p0 = float(c0["p1"])
        p4 = float(c4["p1"])
        p_sum = p0 + p4
        # Symmetric swap fraction estimator reduces readout bias on Q0 vs Q4
        sw = 0.5 * (p4 + (1.0 - p0))
        ts.append(t_ns)
        p0s.append(p0)
        p4s.append(p4)
        p_avg_swap.append(sw)
        rows.append(
            {
                "idle_ns": round(t_ns, 3),
                "query_number": pt.get("query_number"),
                "p1_q0": round(p0, 4),
                "p1_q4": round(p4, 4),
                "p_sum": round(p_sum, 4),
                "diff_q4_minus_q0": round(p4 - p0, 4),
            }
        )

    mean_sum = float(np.mean([r["p_sum"] for r in rows]))

    # Primary estimator: exact linear zero-crossing of (P1(Q4) - P1(Q0)) == 0.
    # Near the 50/50 inflection point, P4(t) - P0(t) = -A*cos(4*pi*g*t) is nearly linear
    # and its zero-crossing is invariant to overall contrast A (unlike free-A sin^2 fits on a narrow bracket).
    t_arr = np.asarray(ts, dtype=np.float64)
    diff_arr = np.asarray(p4s, dtype=np.float64) - np.asarray(p0s, dtype=np.float64)
    t_50_lin: float | None = None
    if len(t_arr) >= 2:
        slope, intercept = np.polyfit(t_arr, diff_arr, 1)
        if slope > 1e-4:
            cand = float(-intercept / slope)
            if 40.0 <= cand <= 100.0:
                t_50_lin = cand

    # Secondary check: constrained-amplitude sinusoidal fit using normalized swap fraction sw / mean_sum
    scale = mean_sum if 0.5 <= mean_sum <= 1.15 else 1.0
    sw_norm = [float(min(max(s / scale, 0.0), 1.0)) for s in p_avg_swap]
    g_grid = np.linspace(1.4, 2.4, 1001)
    pred = np.sin(2.0 * math.pi * g_grid[:, None] * (t_arr[None, :] * 1e-3)) ** 2
    errs = np.sum((pred - np.asarray(sw_norm, dtype=np.float64)[None, :]) ** 2, axis=1)
    best_gi = int(np.argmin(errs))
    g_fit = float(g_grid[best_gi])
    t_50_sin = 125.0 / g_fit
    fit = {
        "g_mhz": round(g_fit, 4),
        "t_iswap_ns": round(250.0 / g_fit, 2),
        "rmse": round(float(math.sqrt(errs[best_gi] / max(len(ts), 1))), 5),
        "amplitude_fixed": round(scale, 4),
    }

    t_50_rec = t_50_lin if t_50_lin is not None else t_50_sin
    g_rec = 125.0 / t_50_rec
    healthy = bool(mean_sum >= 0.88 and 50.0 <= t_50_rec <= 85.0)
    verdict = (
        f"SQRT_ISWAP04_LOCKED: Exact 50/50 split at t_50 = {t_50_rec:.2f} ns (g_04 = {g_rec:.3f} MHz, "
        f"mean P_sum = {mean_sum:.3f}). Proceed to `--tasks cz02_20ns_cal`!"
        if healthy
        else f"SQRT_ISWAP04_WARN: t_50 = {t_50_rec:.2f} ns, mean P_sum = {mean_sum:.3f} (check phi_04={phi_04:.6f})."
    )
    return {
        "edge": [0, 4],
        "phi_04": round(float(phi_04), 6),
        "q0_pulse_ns": float(q0_pulse_ns),
        "q0_drag_ns": round(float(q0_drag_ns), 4),
        "rows": rows,
        "g_04_mhz": round(g_rec, 4),
        "t_50_sin_ns": round(t_50_sin, 3),
        "t_50_lin_ns": round(t_50_lin, 3) if t_50_lin is not None else None,
        "recommended_t_50_ns": round(t_50_rec, 3),
        "mean_pop_sum": round(mean_sum, 4),
        "healthy": healthy,
        "fit": fit,
        "verdict": verdict,
        "query_numbers": collect_query_numbers(pts),
    }


def analyze_cz02_20ns_cal(
    pts_x: Sequence[dict[str, Any]],
    pts_y: Sequence[dict[str, Any]],
    qparams: Mapping[int, Mapping[str, Any]],
    *,
    used_cz02_duration_ns: float,
    q2_pulse_ns: float,
    q2_drag_ns: float,
    recal_threshold_rad: float = DEFAULT_CZ_RECAL_THRESHOLD_RAD,
) -> dict[str, Any]:
    """Extract CZ(0,2) conditional phase, visibility, duration, and parallel/anti-parallel closing phases."""
    pt_x0, pt_x1 = pts_x[0], pts_x[1]
    pt_y0, pt_y1 = pts_y[0], pts_y[1]

    q0_diag = {
        "p1_when_ctrl0_x": round(float(pt_classify(pt_x0, 0, qparams[0]["clf"])["p1"]), 4),
        "p1_when_ctrl0_y": round(float(pt_classify(pt_y0, 0, qparams[0]["clf"])["p1"]), 4),
        "p1_when_ctrl1_x": round(float(pt_classify(pt_x1, 0, qparams[0]["clf"])["p1"]), 4),
        "p1_when_ctrl1_y": round(float(pt_classify(pt_y1, 0, qparams[0]["clf"])["p1"]), 4),
    }

    clf2 = qparams[2]["clf"]
    cx0 = pt_classify(pt_x0, 2, clf2)
    cy0 = pt_classify(pt_y0, 2, clf2)
    cx1 = pt_classify(pt_x1, 2, clf2)
    cy1 = pt_classify(pt_y1, 2, clf2)

    z0, r0, _ = _complex_z(cx0["p1"], cx0["p1_se"], cy0["p1"], cy0["p1_se"])
    z1, r1, _ = _complex_z(cx1["p1"], cx1["p1_se"], cy1["p1"], cy1["p1_se"])
    phi0 = float(math.atan2(z0.imag, z0.real))
    phi1 = float(math.atan2(z1.imag, z1.real))
    theta_err = wrap_pi((phi0 - phi1) - math.pi)
    theta_02 = float(math.pi + theta_err)

    px1_ps, _, nx_ps = _postselected_p1(pt_x1, 2, 0, qparams)
    py1_ps, _, ny_ps = _postselected_p1(pt_y1, 2, 0, qparams)
    if px1_ps is not None and py1_ps is not None:
        z1_ps, r1_ps, _ = _complex_z(px1_ps, 0.05, py1_ps, 0.05)
        phi1_ps = float(math.atan2(z1_ps.imag, z1_ps.real))
        theta_err_ps = wrap_pi((phi0 - phi1_ps) - math.pi)
        theta_02_ps = float(math.pi + theta_err_ps)
    else:
        r1_ps, theta_err_ps, theta_02_ps = None, None, None

    theta_use = theta_02_ps if (theta_02_ps is not None and r1_ps is not None and r1_ps > 0.25) else theta_02
    err_use = wrap_pi(theta_use - math.pi)
    used_dur = float(used_cz02_duration_ns)
    recal = abs(err_use) > float(recal_threshold_rad) and 0.5 < theta_use < (2.0 * math.pi - 0.5) and r0 > 0.25
    rec_dur = float(min(max(used_dur * math.pi / theta_use, 100.0), 300.0)) if recal else used_dur

    ph2_par = wrap_pi(math.pi - phi0)
    ph2_anti = wrap_pi(ph2_par + math.pi)
    healthy = bool(r0 >= 0.85 and (r1_ps if r1_ps is not None else r1) >= 0.85)
    verdict = (
        f"CZ02_CALIBRATED: r0={r0:.3f}, r1_ps={(r1_ps if r1_ps is not None else r1):.3f}, "
        f"theta_02={theta_use:.3f} rad -> dur={rec_dur:.2f} ns, ph2_par={ph2_par:+.4f}, "
        f"ph2_anti={ph2_anti:+.4f}. Proceed to `--tasks cz01_v5_peak_cal`!"
        if healthy
        else f"CZ02_WARN: r0={r0:.3f}, r1={r1:.3f}, theta_02={theta_use:.3f} rad (rec_dur={rec_dur:.2f} ns)."
    )
    return {
        "edge": [0, 2],
        "used_cz02_duration_ns": used_dur,
        "q2_pulse_ns": float(q2_pulse_ns),
        "q2_drag_ns": round(0.0 if float(q2_pulse_ns) >= 35.0 else float(q2_drag_ns), 4),
        "q0_control_diagnostics": q0_diag,
        "r_ctrl0": round(r0, 4),
        "phi0_rad": round(phi0, 5),
        "r_ctrl1": round(r1, 4),
        "phi1_rad": round(phi1, 5),
        "theta_02_rad": round(theta_02, 5),
        "theta_err_rad": round(theta_err, 5),
        "postselected_q0_1": {
            "n_shots_x": int(nx_ps),
            "n_shots_y": int(ny_ps),
            "r": round(r1_ps, 4) if r1_ps is not None else None,
            "theta_02_rad": round(theta_02_ps, 5) if theta_02_ps is not None else None,
            "theta_err_rad": round(theta_err_ps, 5) if theta_err_ps is not None else None,
        },
        "recalibrate_duration": bool(recal),
        "recommended_cz02_duration_ns": round(rec_dur, 2),
        "phase2_comp_parallel_rad": round(ph2_par, 5),
        "phase2_comp_antiparallel_rad": round(ph2_anti, 5),
        "healthy": healthy,
        "verdict": verdict,
        "query_numbers": collect_query_numbers(pts_x, pts_y),
    }


def analyze_cz01_v5_peak_cal(
    pts_x: Sequence[dict[str, Any]],
    pts_y: Sequence[dict[str, Any]],
    qparams: Mapping[int, Mapping[str, Any]],
    *,
    used_cz01_duration_ns: float,
    q1_pulse_ns: float,
    q1_drag_ns: float,
    t_cc_ns: float,
    extra_pad_idle_ns: float = 0.0,
    recal_threshold_rad: float = DEFAULT_CZ_RECAL_THRESHOLD_RAD,
) -> dict[str, Any]:
    """Analyze in-context GHZ5 v5 Q1 conditional Ramsey + free Q0/Q2/Q3 branch diagnostics."""
    pt_x0, pt_x1 = pts_x[0], pts_x[1]  # final_ctrl = 0 (Branch A), final_ctrl = 1 (Branch B)
    pt_y0, pt_y1 = pts_y[0], pts_y[1]

    in_ctx_diag: dict[str, Any] = {}
    for q, lbl in ((0, "q0"), (2, "q2"), (3, "q3")):
        clf = qparams[q]["clf"]
        in_ctx_diag[lbl] = {
            "p1_branch0_x": round(float(pt_classify(pt_x0, q, clf)["p1"]), 4),
            "p1_branch0_y": round(float(pt_classify(pt_y0, q, clf)["p1"]), 4),
            "p1_branch1_x": round(float(pt_classify(pt_x1, q, clf)["p1"]), 4),
            "p1_branch1_y": round(float(pt_classify(pt_y1, q, clf)["p1"]), 4),
        }

    clf1 = qparams[1]["clf"]
    cx0 = pt_classify(pt_x0, 1, clf1)
    cy0 = pt_classify(pt_y0, 1, clf1)
    cx1 = pt_classify(pt_x1, 1, clf1)
    cy1 = pt_classify(pt_y1, 1, clf1)

    z0, r0, _ = _complex_z(cx0["p1"], cx0["p1_se"], cy0["p1"], cy0["p1_se"])
    z1, r1, _ = _complex_z(cx1["p1"], cx1["p1_se"], cy1["p1"], cy1["p1_se"])
    phi0 = float(math.atan2(z0.imag, z0.real))
    phi1 = float(math.atan2(z1.imag, z1.real))
    theta_err = wrap_pi((phi0 - phi1) - math.pi)
    theta_01 = float(math.pi + theta_err)

    px1_ps, _, nx_ps = _postselected_p1(pt_x1, 1, 0, qparams)
    py1_ps, _, ny_ps = _postselected_p1(pt_y1, 1, 0, qparams)
    if px1_ps is not None and py1_ps is not None:
        z1_ps, r1_ps, _ = _complex_z(px1_ps, 0.05, py1_ps, 0.05)
        phi1_ps = float(math.atan2(z1_ps.imag, z1_ps.real))
        theta_err_ps = wrap_pi((phi0 - phi1_ps) - math.pi)
        theta_01_ps = float(math.pi + theta_err_ps)
    else:
        r1_ps, theta_err_ps, theta_01_ps = None, None, None

    theta_use = theta_01_ps if (theta_01_ps is not None and r1_ps is not None and r1_ps > 0.25) else theta_01
    err_use = wrap_pi(theta_use - math.pi)
    used_dur = float(used_cz01_duration_ns)
    recal = abs(err_use) > float(recal_threshold_rad) and 0.5 < theta_use < (2.0 * math.pi - 0.5) and r0 > 0.25
    rec_dur = float(min(max(used_dur * math.pi / theta_use, 100.0), 260.0)) if recal else used_dur

    ph2_comp = wrap_pi(math.pi - phi0)
    r1_eff = r1_ps if r1_ps is not None else r1
    q0_b1 = 0.5 * (in_ctx_diag["q0"]["p1_branch1_x"] + in_ctx_diag["q0"]["p1_branch1_y"])
    q2_b1 = 0.5 * (in_ctx_diag["q2"]["p1_branch1_x"] + in_ctx_diag["q2"]["p1_branch1_y"])
    q3_b1 = 0.5 * (in_ctx_diag["q3"]["p1_branch1_x"] + in_ctx_diag["q3"]["p1_branch1_y"])

    healthy = bool(r0 >= 0.85 and r1_eff >= 0.85 and q0_b1 >= 0.88)
    verdict = (
        f"GHZ5_V5_Q1_LOCKED: t_cc={t_cc_ns:.1f} ns -> r0={r0:.3f}, r1_ps={r1_eff:.3f}, "
        f"theta_01={theta_use:.3f} rad (rec CZ01={rec_dur:.2f} ns, ph2={ph2_comp:+.4f}). "
        f"In-ctx Branch-1 P1: Q0={q0_b1:.3f}, Q2={q2_b1:.3f}, Q3={q3_b1:.3f}. "
        f"Ready for `step7_ghz5_v5_verify_and_submit.py --mode sqrt_iswap04_echo --verify-pop`!"
        if healthy
        else f"GHZ5_V5_Q1_CHECK: r0={r0:.3f}, r1_ps={r1_eff:.3f}, Q0_b1={q0_b1:.3f}, Q2_b1={q2_b1:.3f}, Q3_b1={q3_b1:.3f}. "
        f"Inspect before running verify-pop!"
    )
    return {
        "edge": [0, 1],
        "used_cz01_duration_ns": used_dur,
        "q1_pulse_ns": float(q1_pulse_ns),
        "q1_drag_ns": round(0.0 if float(q1_pulse_ns) >= 35.0 else float(q1_drag_ns), 4),
        "extra_pad_idle_ns": round(float(extra_pad_idle_ns), 3),
        "t_center_to_center_ns": round(float(t_cc_ns), 3),
        "in_context_branch_diagnostics": in_ctx_diag,
        "r_ctrl0": round(r0, 4),
        "phi0_rad": round(phi0, 5),
        "r_ctrl1": round(r1, 4),
        "phi1_rad": round(phi1, 5),
        "theta_01_rad": round(theta_01, 5),
        "theta_err_rad": round(theta_err, 5),
        "postselected_q0_1": {
            "n_shots_x": int(nx_ps),
            "n_shots_y": int(ny_ps),
            "r": round(r1_ps, 4) if r1_ps is not None else None,
            "theta_01_rad": round(theta_01_ps, 5) if theta_01_ps is not None else None,
            "theta_err_rad": round(theta_err_ps, 5) if theta_err_ps is not None else None,
        },
        "recalibrate_duration": bool(recal),
        "recommended_cz01_duration_ns": round(rec_dur, 2),
        "phase2_comp_rad": round(ph2_comp, 5),
        "healthy": healthy,
        "verdict": verdict,
        "query_numbers": collect_query_numbers(pts_x, pts_y),
    }


def analyze_q1_ramsey_550_probe(
    pts_x: Sequence[dict[str, Any]],
    pts_y: Sequence[dict[str, Any]],
    clf1: Mapping[str, Any],
    *,
    q1_pulse_ns: float,
) -> dict[str, Any]:
    """Analyze isolated Q1 Ramsey visibility at ~515 ns vs ~555 ns (Plan B feasibility)."""
    rows: list[dict[str, Any]] = []
    for ptx, pty in zip(pts_x, pts_y):
        t_ns = float(ptx["x"])
        cx = pt_classify(ptx, 1, clf1)
        cy = pt_classify(pty, 1, clf1)
        z, mag, _ = _complex_z(cx["p1"], cx["p1_se"], cy["p1"], cy["p1_se"])
        se_v = math.hypot(2.0 * float(cx["p1_se"]), 2.0 * float(cy["p1_se"])) / math.sqrt(2.0)
        rows.append(
            {
                "idle_ns": round(t_ns, 3),
                "t_cc_ns": round(t_ns + float(q1_pulse_ns), 3),
                "s_x": round(float(z.real), 4),
                "s_y": round(float(-z.imag), 4),
                "visibility": round(mag, 4),
                "visibility_se": round(se_v, 4),
                "phase_rad": round(float(math.atan2(z.imag, z.real)), 4),
                "queries": [ptx.get("query_number"), pty.get("query_number")],
            }
        )
    best_row = max(rows, key=lambda r: r["visibility"])
    long_row = max(rows, key=lambda r: r["idle_ns"])
    plan_b_viable = bool(long_row["visibility"] >= 0.88)
    verdict = (
        f"PLAN_B_VIABLE: Isolated Q1 vis={long_row['visibility']:.3f} at t_cc={long_row['t_cc_ns']:.0f} ns "
        f"(best={best_row['visibility']:.3f} at {best_row['t_cc_ns']:.0f} ns). Zero-CZ(0,1) sqrt_iswap01_echo is viable!"
        if plan_b_viable
        else f"PLAN_B_NOT_RECOMMENDED: Q1 vis dropped to {long_row['visibility']:.3f} at t_cc={long_row['t_cc_ns']:.0f} ns "
        f"(peak={best_row['visibility']:.3f} at {best_row['t_cc_ns']:.0f} ns). Stick to Plan A (sqrt_iswap04_echo)!"
    )
    return {
        "q1_pulse_ns": float(q1_pulse_ns),
        "rows": rows,
        "best_t_cc_ns": best_row["t_cc_ns"],
        "best_visibility": best_row["visibility"],
        "plan_b_viable": plan_b_viable,
        "verdict": verdict,
        "query_numbers": collect_query_numbers(pts_x, pts_y),
    }


# ---------------------------------------------------------------------------
# CLI & Sequential Driver
# ---------------------------------------------------------------------------


def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="Phase 3 Step 6 — Sequential hardware calibrations for GHZ5 v5 (run one --tasks item at a time)."
    )
    ap.add_argument(
        "--tasks",
        type=str,
        required=True,
        help=f"Single task or comma-separated subset of: {', '.join(ALL_V5_CAL_TASKS)}.",
    )
    ap.add_argument("--summary", type=Path, default=DEFAULT_SUMMARY, help="Phase 1 summary JSON.")
    ap.add_argument("--zz-summary", type=Path, default=DEFAULT_ZZ_SUMMARY, help="Phase 1 Q0-Q3 ZZ summary JSON.")
    ap.add_argument("--q3-recal", type=Path, default=DEFAULT_Q3_RECAL, help="Phase 2 Q3 recal JSON.")
    ap.add_argument("--cal-summary", type=Path, default=DEFAULT_CAL_SUMMARY, help="Existing high_fidelity_cal summary JSON.")
    ap.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR, help=f"Output dir (default: {DEFAULT_OUTPUT_DIR}).")
    ap.add_argument("--shots", type=int, default=100, help="Shots per query (default: 100, min 100).")
    # Optional explicit hardware parameter overrides
    ap.add_argument("--q0-pulse-ns", type=float, default=None, help=f"Override Q0 X pulse duration (default: {DEFAULT_Q0_PULSE_NS}).")
    ap.add_argument("--q0-drag-ns", type=float, default=None, help="Override Q0 DRAG ns (otherwise loaded from q0_drag30_check).")
    ap.add_argument("--half-drag-ns", type=float, default=DEFAULT_Q0_HALF_DRAG_NS, help="Half-DRAG magnitude for q0_drag30_check.")
    ap.add_argument("--phi-04", type=float, default=DEFAULT_PHI_04, help=f"Q0->Q4 resonance flux (default: {DEFAULT_PHI_04}).")
    ap.add_argument("--swap-times-ns", type=str, default="62,66,70", help="CSV idle times for sqrt_iswap04_cal (default: 62,66,70).")
    ap.add_argument("--cz02-duration-ns", type=float, default=None, help=f"Override CZ(0,2) duration (default: {DEFAULT_CZ02_DUR_NS}).")
    ap.add_argument("--q2-pulse-ns", type=float, default=None, help=f"Override Q2 pi/2 duration (default: {DEFAULT_Q2_PULSE_NS}).")
    ap.add_argument("--q2-drag-ns", type=float, default=DEFAULT_Q2_DRAG_NS, help=f"Q2 half-DRAG ns (default: {DEFAULT_Q2_DRAG_NS}).")
    ap.add_argument("--cz01-duration-ns", type=float, default=None, help=f"Override CZ(0,1) duration (default: {DEFAULT_CZ01_DUR_NS}).")
    ap.add_argument("--q1-pulse-ns", type=float, default=DEFAULT_Q1_PULSE_NS, help=f"Q1 pi/2 duration (default: {DEFAULT_Q1_PULSE_NS}).")
    ap.add_argument("--q1-drag-ns", type=float, default=DEFAULT_Q1_DRAG_NS, help=f"Q1 half-DRAG ns (default: {DEFAULT_Q1_DRAG_NS}).")
    ap.add_argument("--cnot-duration-ns", type=float, default=DEFAULT_CNOT_DUR_NS, help=f"Selective CNOT(0->3) ns (default: {DEFAULT_CNOT_DUR_NS}).")
    ap.add_argument("--extra-pad-ns", type=float, default=0.0, help="Optional extra idle pad inside Q1 window (default: 0.0).")
    ap.add_argument("--q1-probe-idles-ns", type=str, default="515,555", help="CSV idles for q1_ramsey_550_probe.")
    ap.add_argument("--dry-run", "--dry", dest="dry_run", action="store_true", help="Quote & validate at 0 Q.")
    ap.add_argument("--resume", action="store_true", help="Reuse saved sweep JSONs in --output-dir.")
    ap.add_argument("--max-q", type=float, default=None, help="Max Q guard (defaults to per-task sum).")
    ap.add_argument("--yes", action="store_true", help="Skip interactive [y/N] confirmation prompt.")
    return ap


def _resolve_q0_v5_pulse(
    v5_tasks: Mapping[str, Any],
    *,
    cli_pulse_ns: float | None,
    cli_drag_ns: float | None,
) -> tuple[float, float, str]:
    """Read-only resolver for Q0 pulse duration & DRAG from prior `q0_drag30_check`."""
    d_task = v5_tasks.get("q0_drag30_check")
    if cli_pulse_ns is not None and cli_drag_ns is not None:
        return float(cli_pulse_ns), float(cli_drag_ns), "cli"
    if isinstance(d_task, Mapping):
        p_ns = float(cli_pulse_ns) if cli_pulse_ns is not None else float(d_task.get("recommended_q0_pulse_ns", DEFAULT_Q0_PULSE_NS))
        d_ns = float(cli_drag_ns) if cli_drag_ns is not None else float(d_task.get("recommended_q0_drag_ns", 0.0))
        return p_ns, d_ns, "ghz5_v5_cal_summary:q0_drag30_check"
    return (
        float(cli_pulse_ns) if cli_pulse_ns is not None else DEFAULT_Q0_PULSE_NS,
        float(cli_drag_ns) if cli_drag_ns is not None else 0.0,
        "default (run q0_drag30_check first for verified DRAG)",
    )


def main(argv: Sequence[str] | None = None, *, dev: Device | None = None) -> int:
    setup_env()
    ap = build_arg_parser()
    args = ap.parse_args(argv)

    tasks = [t.strip().lower() for t in str(args.tasks).split(",") if t.strip()]
    if not tasks or any(t not in ALL_V5_CAL_TASKS for t in tasks):
        print(f"Error: --tasks must be subset of {ALL_V5_CAL_TASKS}, got {tasks}", file=sys.stderr)
        return 1
    if not validate_shots(args.shots):
        return 1

    max_q = float(args.max_q) if args.max_q is not None else sum(DEFAULT_MAX_Q_BY_TASK[t] for t in tasks)
    if not math.isfinite(max_q) or max_q <= 0.0:
        print(f"Error: --max-q must be > 0, got {max_q}", file=sys.stderr)
        return 1
    args.max_q = max_q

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

    out_dir = resolve_path(args.output_dir)
    v5_summary_path = out_dir / DEFAULT_V5_SUMMARY_NAME
    existing_v5 = load_json(v5_summary_path) if v5_summary_path.exists() else {}
    v5_tasks = existing_v5.get("tasks", {}) if isinstance(existing_v5.get("tasks"), dict) else {}

    # Read-only Q0 resonant freq & pi_amp prerequisite
    try:
        q0_f, q0_pi, _, _ = resolve_q0_prereq(
            hfc_summary,
            cli_freq=None,
            cli_pi_amp=None,
            require_freq=True,
            require_amp=True,
            task_name="step6_ghz5_v5_cal",
        )
    except RuntimeError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    zz_path = resolve_path(args.zz_summary)
    f3_q0_1: float | None = None
    if zz_path.exists():
        zdata = load_json(zz_path)
        if isinstance(zdata.get("fit_q0_1"), dict) and zdata["fit_q0_1"].get("freq_ghz") is not None:
            f3_q0_1 = float(zdata["fit_q0_1"]["freq_ghz"])

    q0_pulse_use, q0_drag_use, q0_pulse_src = _resolve_q0_v5_pulse(
        v5_tasks, cli_pulse_ns=args.q0_pulse_ns, cli_drag_ns=args.q0_drag_ns
    )

    all_groups: dict[str, dict[str, Any]] = {}
    extra_banner: list[str] = []

    if "q0_drag30_check" in tasks:
        p0_chk = float(args.q0_pulse_ns) if args.q0_pulse_ns is not None else DEFAULT_Q0_PULSE_NS
        all_groups.update(
            build_q0_drag30_check_groups(
                q0_freq_ghz=float(q0_f),
                q0_pi_amp=float(q0_pi),
                q0_pulse_ns=p0_chk,
                half_drag_ns=float(args.half_drag_ns),
            )
        )
        extra_banner.append(
            f"q0_drag30_check : 3 queries, 5x X(Q0, {p0_chk:.0f}ns), drag in {{0, +{abs(args.half_drag_ns):.4f}, -{abs(args.half_drag_ns):.4f}}} ns"
        )

    if "sqrt_iswap04_cal" in tasks:
        swap_times = parse_float_csv(args.swap_times_ns, allow_zero=False)
        all_groups.update(
            build_sqrt_iswap04_cal_groups(
                q0_freq_ghz=float(q0_f),
                q0_pi_amp=float(q0_pi),
                q0_pulse_ns=q0_pulse_use,
                q0_drag_ns=q0_drag_use,
                phi_04=float(args.phi_04),
                times_ns=swap_times,
            )
        )
        extra_banner.append(
            f"sqrt_iswap04_cal: {len(swap_times)} queries, phi_04={args.phi_04:.6f}, times={swap_times} ns "
            f"(Q0={q0_pulse_use:.0f}ns, drag={q0_drag_use:+.4f}ns [{q0_pulse_src}])"
        )

    cz02_dur_use = float(args.cz02_duration_ns) if args.cz02_duration_ns is not None else DEFAULT_CZ02_DUR_NS
    q2_pulse_use = float(args.q2_pulse_ns) if args.q2_pulse_ns is not None else DEFAULT_Q2_PULSE_NS
    q2_drag_use = float(args.q2_drag_ns)
    if "cz02_20ns_cal" in tasks:
        all_groups.update(
            build_cz02_20ns_cal_groups(
                qparams,
                q0_freq_ghz=float(q0_f),
                q0_pi_amp=float(q0_pi),
                q0_pulse_ns=q0_pulse_use,
                q0_drag_ns=q0_drag_use,
                cz02_duration_ns=cz02_dur_use,
                q2_pulse_ns=q2_pulse_use,
                q2_drag_ns=q2_drag_use,
            )
        )
        extra_banner.append(
            f"cz02_20ns_cal   : 4 queries, CZ(0,2)={cz02_dur_use:.2f}ns, Q2_pulse={q2_pulse_use:.0f}ns "
            f"(Q0={q0_pulse_use:.0f}ns, drag={q0_drag_use:+.4f}ns)"
        )

    cz01_dur_use = float(args.cz01_duration_ns) if args.cz01_duration_ns is not None else DEFAULT_CZ01_DUR_NS
    t_cc_v5 = 0.0
    if "cz01_v5_peak_cal" in tasks:
        # Read-only load of measured CZ(0,2) from Step 3 (or fallback to cz_jit_cal)
        c2_v5 = v5_tasks.get("cz02_20ns_cal")
        if isinstance(c2_v5, Mapping):
            cz02_for_v5 = float(args.cz02_duration_ns) if args.cz02_duration_ns is not None else float(c2_v5["recommended_cz02_duration_ns"])
            q2p_for_v5 = float(args.q2_pulse_ns) if args.q2_pulse_ns is not None else float(c2_v5["q2_pulse_ns"])
            q2d_for_v5 = float(c2_v5["q2_drag_ns"])
            q2_ph_anti = float(c2_v5["phase2_comp_antiparallel_rad"])
            cz02_src = "ghz5_v5_cal:cz02_20ns_cal"
        else:
            cz_jit = hfc_tasks.get("cz_jit_cal", {})
            cz02_for_v5 = float(args.cz02_duration_ns) if args.cz02_duration_ns is not None else float(cz_jit.get("recommended_cz_durations_ns", {}).get("2", DEFAULT_CZ02_DUR_NS))
            q2p_for_v5 = float(args.q2_pulse_ns) if args.q2_pulse_ns is not None else DEFAULT_Q2_PULSE_NS
            q2d_for_v5 = float(args.q2_drag_ns)
            q2_ph_par = float(cz_jit.get("recommended_spoke_phase2_rad", {}).get("2", 2.96353))
            q2_ph_anti = wrap_pi(q2_ph_par + math.pi)
            cz02_src = "high_fidelity_cal:cz_jit_cal (run cz02_20ns_cal first for verified Q2!)"

        g_v5 = build_cz01_v5_peak_cal_groups(
            qparams,
            q0_freq_ghz=float(q0_f),
            q0_pi_amp=float(q0_pi),
            q0_pulse_ns=q0_pulse_use,
            q0_drag_ns=q0_drag_use,
            cz02_duration_ns=cz02_for_v5,
            q2_pulse_ns=q2p_for_v5,
            q2_drag_ns=q2d_for_v5,
            q2_phase2_antiparallel_rad=q2_ph_anti,
            cnot_duration_ns=float(args.cnot_duration_ns),
            f3_q0_1_ghz=f3_q0_1,
            cz01_duration_ns=cz01_dur_use,
            q1_pulse_ns=float(args.q1_pulse_ns),
            q1_drag_ns=float(args.q1_drag_ns),
            extra_pad_idle_ns=float(args.extra_pad_ns),
        )
        t_cc_v5 = float(g_v5["cz01_v5_peak_x"]["metadata"]["t_center_to_center_ns"])
        all_groups.update(g_v5)
        extra_banner.append(
            f"cz01_v5_peak_cal: 4 queries, t_cc={t_cc_v5:.1f}ns, CZ01={cz01_dur_use:.2f}ns, "
            f"CZ02={cz02_for_v5:.2f}ns [{cz02_src}], Q0_echo={q0_pulse_use:.0f}ns (drag={q0_drag_use:+.4f}ns)"
        )

    if "q1_ramsey_550_probe" in tasks:
        probe_idles = parse_float_csv(args.q1_probe_idles_ns, allow_zero=False)
        all_groups.update(
            build_q1_ramsey_550_probe_groups(
                qparams,
                idles_ns=probe_idles,
                q1_pulse_ns=float(args.q1_pulse_ns),
                q1_drag_ns=float(args.q1_drag_ns),
            )
        )
        extra_banner.append(
            f"q1_ramsey_550   : {2 * len(probe_idles)} queries, isolated Q1 Ramsey at idles={probe_idles} ns (Q1_pulse={args.q1_pulse_ns:.0f}ns)"
        )

    # Zero-cost offline validation & dry-run without needing server if dry-run has no dev
    device = init_device(dev)
    if device is None:
        return 1

    remaining_specs: list[dict[str, Any]] = []
    total_planned = 0
    skipped_resume = 0
    for g in all_groups.values():
        total_planned += len(g["specs"])
        ex_pts, rem = get_resume_split(g["specs"], out_dir / g["filename"], args.resume, shots=args.shots)
        skipped_resume += len(ex_pts)
        remaining_specs.extend(rem)

    status_before = device.status()
    pricing = device.pricing()
    quote = quote_specs(device, remaining_specs, args.shots)
    print_quote_banner(
        f"Artifact X-5 Step 6 GHZ5 v5 Calibration — {', '.join(tasks)}",
        quote,
        status_before,
        pricing,
        shots=args.shots,
        output_dir=out_dir,
        total_planned_queries=total_planned,
        skipped_resume_queries=skipped_resume,
        extra_lines=extra_banner,
    )
    proceed, exit_code = confirm_or_abort(device, args, quote, status_before, f"GHZ5 v5 Cal ({', '.join(tasks)})")
    if not proceed:
        return exit_code

    out_dir.mkdir(parents=True, exist_ok=True)
    res_map: dict[str, list[dict[str, Any]]] = {}
    spent = 0.0
    try:
        for gkey, g in all_groups.items():
            pts, spent = run_sweep_specs(
                device,
                g["specs"],
                sweep_path=out_dir / g["filename"],
                axis_name=g["axis_name"],
                axis_values=g["axis_values"],
                shots=args.shots,
                max_q=args.max_q,
                spent_so_far=spent,
                resume=args.resume,
                metadata=g["metadata"],
            )
            res_map[gkey] = pts
    except ConnectionLost as exc:
        print(f"\n[CONNECTION LOST] {exc}\nDo NOT blindly retry! Check dev.last_queries() and re-run with --resume.", file=sys.stderr)
        return 3
    except RuntimeError as exc:
        print(f"\n[BUDGET GUARD] {exc}", file=sys.stderr)
        return 2
    except QHackError as exc:
        print(f"\n[SERVER ERROR HTTP {exc.status}] {exc.detail}", file=sys.stderr)
        return 1

    merged_tasks: dict[str, Any] = dict(v5_tasks)
    all_qnums: set[int] = set(int(q) for q in existing_v5.get("query_numbers", []))

    if "q0_drag30_check" in tasks:
        p0_chk = float(args.q0_pulse_ns) if args.q0_pulse_ns is not None else DEFAULT_Q0_PULSE_NS
        r0 = analyze_q0_drag30_check(res_map["q0_drag30_check"], qparams[0]["clf"], q0_pulse_ns=p0_chk)
        merged_tasks["q0_drag30_check"] = r0
        all_qnums.update(r0["query_numbers"])
        print("\n=== Step 6.1: `q0_drag30_check` (5x X(Q0) DRAG Sign & Fidelity) ===")
        for row in r0["rows"]:
            print(f"  drag={row['drag_ns']:+7.4f} ns -> p1 = {row['p1']:.4f} +/- {row['p1_se']:.4f} (hard={row['p1_hard']:.3f})")
        print(f"  Verdict: {r0['verdict']}")

    if "sqrt_iswap04_cal" in tasks:
        r04 = analyze_sqrt_iswap04_cal(
            res_map["sqrt_iswap04_cal"],
            qparams,
            phi_04=float(args.phi_04),
            q0_pulse_ns=q0_pulse_use,
            q0_drag_ns=q0_drag_use,
        )
        merged_tasks["sqrt_iswap04_cal"] = r04
        all_qnums.update(r04["query_numbers"])
        print("\n=== Step 6.2: `sqrt_iswap04_cal` (Exact 50/50 Bell Split on Q0<->Q4) ===")
        for row in r04["rows"]:
            print(
                f"  t={row['idle_ns']:5.1f} ns -> P1(Q0)={row['p1_q0']:.4f}, P1(Q4)={row['p1_q4']:.4f}, "
                f"sum={row['p_sum']:.4f}, diff={row['diff_q4_minus_q0']:+.4f}"
            )
        print(f"  Fit g_04 = {r04['g_04_mhz']:.4f} MHz | t_50(sin)={r04['t_50_sin_ns']:.2f} ns | t_50(lin)={r04['t_50_lin_ns']} ns")
        print(f"  Verdict  : {r04['verdict']}")

    if "cz02_20ns_cal" in tasks:
        r02 = analyze_cz02_20ns_cal(
            res_map["cz02_20ns_x"],
            res_map["cz02_20ns_y"],
            qparams,
            used_cz02_duration_ns=cz02_dur_use,
            q2_pulse_ns=q2_pulse_use,
            q2_drag_ns=q2_drag_use,
        )
        merged_tasks["cz02_20ns_cal"] = r02
        all_qnums.update(r02["query_numbers"])
        print("\n=== Step 6.3: `cz02_20ns_cal` (Direct CZ(0,2) Verification) ===")
        print(
            f"  r0={r02['r_ctrl0']:.3f}, r1={r02['r_ctrl1']:.3f} (ps={r02['postselected_q0_1']['r']}), "
            f"theta_02={r02['theta_02_rad']:.3f} rad -> rec_dur={r02['recommended_cz02_duration_ns']:.2f} ns"
        )
        print(
            f"  Closing phase: parallel={r02['phase2_comp_parallel_rad']:+.4f} rad, "
            f"anti-parallel={r02['phase2_comp_antiparallel_rad']:+.4f} rad"
        )
        print(f"  Verdict      : {r02['verdict']}")

    if "cz01_v5_peak_cal" in tasks:
        r01 = analyze_cz01_v5_peak_cal(
            res_map["cz01_v5_peak_x"],
            res_map["cz01_v5_peak_y"],
            qparams,
            used_cz01_duration_ns=cz01_dur_use,
            q1_pulse_ns=float(args.q1_pulse_ns),
            q1_drag_ns=float(args.q1_drag_ns),
            t_cc_ns=t_cc_v5,
            extra_pad_idle_ns=float(args.extra_pad_ns),
        )
        merged_tasks["cz01_v5_peak_cal"] = r01
        all_qnums.update(r01["query_numbers"])
        print("\n=== Step 6.4: `cz01_v5_peak_cal` (In-Context GHZ5 v5 Q1 Peak & Phase Lock) ===")
        print(
            f"  t_cc={r01['t_center_to_center_ns']:.1f} ns -> r0={r01['r_ctrl0']:.3f}, r1={r01['r_ctrl1']:.3f} "
            f"(ps={r01['postselected_q0_1']['r']}), theta_01={r01['theta_01_rad']:.3f} rad"
        )
        print(
            f"  Recommended  : CZ(0,1)={r01['recommended_cz01_duration_ns']:.2f} ns, "
            f"Q1 phase2={r01['phase2_comp_rad']:+.4f} rad"
        )
        print(f"  Verdict      : {r01['verdict']}")

    if "q1_ramsey_550_probe" in tasks:
        rp = analyze_q1_ramsey_550_probe(
            res_map["q1_ramsey_550_x"],
            res_map["q1_ramsey_550_y"],
            qparams[1]["clf"],
            q1_pulse_ns=float(args.q1_pulse_ns),
        )
        merged_tasks["q1_ramsey_550_probe"] = rp
        all_qnums.update(rp["query_numbers"])
        print("\n=== Step 6.5 (Optional): `q1_ramsey_550_probe` (Plan B Zero-CZ(0,1) Check) ===")
        for row in rp["rows"]:
            print(f"  idle={row['idle_ns']:.0f} ns (t_cc={row['t_cc_ns']:.0f} ns) -> vis={row['visibility']:.3f} +/- {row['visibility_se']:.3f}")
        print(f"  Verdict: {rp['verdict']}")

    payload = {
        "suite": "ghz5_v5_cal",
        "timestamp_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        "completed_tasks": sorted(merged_tasks.keys()),
        "last_run_tasks": tasks,
        "last_run_spent_q": round(float(spent), 4),
        "shots": int(args.shots),
        "query_numbers": sorted(all_qnums),
        "sources": sources,
        "tasks": merged_tasks,
    }
    save_json_atomic(v5_summary_path, sanitize_for_json(payload))

    status_after = device.status()
    print(
        f"\nSaved summary  : {v5_summary_path}\n"
        f"Spent this run : {spent:.4f} Q | Total Q = {float(status_after['query_cost_total']):.4f} "
        f"| Efficiency = {float(status_after['efficiency']) * 100:.2f}%"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
