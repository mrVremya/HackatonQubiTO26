"""Phase 3 Step 1 — In-Context Q0-Star CZ Phase & Selective CNOT(0->3) Calibration (8 queries, ~3.7 Q).

Measures the exact calibration parameters required by the Alien-Aware Selective-CNOT `ghz5` circuit
without wasting Q on uncoupled or unnecessary pairs:

  Substep `cz` (4 queries, ~2.6 Q at 100 shots):
    Measures all 3 Q0-star edges CZ(0,1), CZ(0,2), CZ(0,4) IN THE EXACT `ghz5` SEQUENTIAL CONTEXT
    for ctrl = |0> and ctrl = |1>, with final spoke pi/2 at phase2 = 0 (X) and phase2 = pi/2 (Y):
      1. If ctrl == 1: pulse(0, pi_0, f_0, 40 ns, phase=0)
      2. pulse(k, pi2_k, f_k, 40 ns, phase=0) for k in [1, 2, 4]
      3. cz(0, 1), cz(0, 2), cz(0, 4) (nominal 200 ns)
      4. pulse(k, pi2_k, f_k, 40 ns, phase=phase2) for k in [1, 2, 4]
      5. measure = [0, 1, 2, 4]
    Extracts per-spoke stray phase phi0 = arg(sX0 - 1j*sY0), conditional phase theta_0k (both raw
    and Q0==1 post-selected), recommended CZ duration (only overrides 200 ns if |theta_err| > 0.20 rad),
    and exact final pi/2 compensation phase:
        phase2_comp_rad = wrap_pi(pi - phi0)
    so Q0=|0> maps each spoke cleanly back to |0> and Q0=|1> flips it cleanly to |1>.

  Substep `cnot` (4 queries, ~1.1 Q at 100 shots):
    Directly benchmarks the single-pulse selective CNOT(0 -> 3) on Q3 driven at f_3(|1>_0) for
    T_sel in [80.0, 120.0] ns (amplitude = pi_amp_q3 * 40 / T_sel) under Q0=|0> vs Q0=|1>,
    measuring Q0=|0> leakage (want < 0.03), Q0=|1> flip efficiency (want > 0.90), and CNOT contrast.

Always supports `--dry-run` / `--dry` (0 Q), `--resume`, `--substeps cz,cnot`, `--max-q`, and `--yes`.
NEVER calls `dev.submit_task()` or `dev.calibration()`.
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

from phase1.analysis import project_iq
from phase1.storage import save_json_atomic, sanitize_for_json
from phase2.common import (
    DEFAULT_Q3_RECAL,
    DEFAULT_SUMMARY,
    DEFAULT_ZZ_SUMMARY,
    PULSE_NS,
    clamp_amp,
    collect_query_numbers,
    confirm_or_abort,
    get_resume_split,
    init_device,
    load_calibrated_params,
    load_json,
    print_quote_banner,
    pt_classify,
    pt_iq,
    quote_specs,
    resolve_path,
    run_sweep_specs,
    validate_shots,
)
from phase3_ghz.simulator import wrap_pi
from qhack_client import ConnectionLost, Device, QHackError, cz, pulse

DEFAULT_OUTPUT_DIR = Path("results/phase3_ghz/run_01/step1_cz_cnot_cal")
DEFAULT_MAX_Q = 6.0
DEFAULT_NOMINAL_CZ_NS = 200.0
DEFAULT_ZZ_03_MHZ = 20.09775
SPOKES: tuple[int, ...] = (1, 2, 4)
CNOT_DURATIONS_NS: tuple[float, ...] = (80.0, 120.0)
CZ_THETA_RECAL_THRESHOLD_RAD = 0.20


def _load_q3_zz_info(
    params: Mapping[int, Mapping[str, Any]],
    zz_summary_path: str | Path | None,
) -> tuple[float, float]:
    """Return `(f3_when_q0_1_ghz, zz_03_mhz)` from zz_summary if available, else nominal."""
    f3_0 = float(params[3]["freq_ghz"])
    zz_mhz = DEFAULT_ZZ_03_MHZ
    f3_1 = f3_0 + zz_mhz * 1e-3
    if zz_summary_path is not None:
        zp = resolve_path(zz_summary_path)
        if zp.exists():
            zdata = load_json(zp)
            if "zz_shift_mhz" in zdata and zdata["zz_shift_mhz"] is not None:
                zz_mhz = float(zdata["zz_shift_mhz"])
                f3_1 = f3_0 + zz_mhz * 1e-3
            if isinstance(zdata.get("fit_q0_1"), dict) and "freq_ghz" in zdata["fit_q0_1"]:
                f3_1 = float(zdata["fit_q0_1"]["freq_ghz"])
    return f3_1, zz_mhz


def parse_substeps(raw: str) -> list[str]:
    """Parse `--substeps` comma list into validated ordered list from {'cz', 'cnot'}."""
    valid = ("cz", "cnot")
    parts = [s.strip().lower() for s in str(raw).split(",") if s.strip()]
    if not parts:
        raise ValueError("--substeps must contain at least one of: cz, cnot")
    out: list[str] = []
    for p in parts:
        if p not in valid:
            raise ValueError(f"Unknown substep {p!r}; valid choices: {', '.join(valid)}")
        if p not in out:
            out.append(p)
    return out


def build_cz_star_specs(
    params: Mapping[int, Mapping[str, Any]],
    *,
    phase2_rad: float,
    nominal_cz_ns: float = DEFAULT_NOMINAL_CZ_NS,
    pulse_ns: float = PULSE_NS,
) -> list[dict[str, Any]]:
    """Build the 2-point (ctrl=0, ctrl=1) Q0-star CZ phase calibration specs for one quadrature."""
    specs: list[dict[str, Any]] = []
    quad_label = "X" if abs(wrap_pi(phase2_rad)) < 0.25 else "Y"
    for ctrl in (0, 1):
        ops: list[dict[str, Any]] = []
        if ctrl == 1:
            ops.append(
                pulse(
                    0,
                    clamp_amp(float(params[0]["pi_amp"])),
                    float(params[0]["freq_ghz"]),
                    float(pulse_ns),
                    phase_rad=0.0,
                )
            )
        for k in SPOKES:
            ops.append(
                pulse(
                    k,
                    clamp_amp(float(params[k]["pi2_amp"])),
                    float(params[k]["freq_ghz"]),
                    float(pulse_ns),
                    phase_rad=0.0,
                )
            )
        for k in SPOKES:
            if math.isclose(float(nominal_cz_ns), DEFAULT_NOMINAL_CZ_NS, abs_tol=1e-6):
                ops.append(cz(0, k))
            else:
                ops.append(cz(0, k, duration_ns=float(nominal_cz_ns)))
        for k in SPOKES:
            ops.append(
                pulse(
                    k,
                    clamp_amp(float(params[k]["pi2_amp"])),
                    float(params[k]["freq_ghz"]),
                    float(pulse_ns),
                    phase_rad=float(phase2_rad),
                )
            )
        specs.append(
            {
                "x": float(ctrl),
                "ops": ops,
                "measure": [0, 1, 2, 4],
                "point_meta": {
                    "substep": "cz",
                    "ctrl_state": int(ctrl),
                    "quadrature": quad_label,
                    "phase2_rad": float(phase2_rad),
                },
            }
        )
    return specs


def build_selective_cnot_specs(
    params: Mapping[int, Mapping[str, Any]],
    *,
    ctrl_state: int,
    f3_when_q0_1_ghz: float,
    durations_ns: Sequence[float] = CNOT_DURATIONS_NS,
    pulse_ns: float = PULSE_NS,
) -> list[dict[str, Any]]:
    """Build the selective CNOT(0->3) duration test specs for Q0=|0> or Q0=|1>."""
    specs: list[dict[str, Any]] = []
    for dur in durations_ns:
        d_f = float(dur)
        amp_q3 = clamp_amp(float(params[3]["pi_amp"]) * (float(pulse_ns) / d_f))
        ops: list[dict[str, Any]] = []
        if int(ctrl_state) == 1:
            ops.append(
                pulse(
                    0,
                    clamp_amp(float(params[0]["pi_amp"])),
                    float(params[0]["freq_ghz"]),
                    float(pulse_ns),
                    phase_rad=0.0,
                )
            )
        ops.append(
            pulse(
                3,
                amp_q3,
                float(f3_when_q0_1_ghz),
                d_f,
                phase_rad=0.0,
            )
        )
        specs.append(
            {
                "x": d_f,
                "ops": ops,
                "measure": [0, 3],
                "point_meta": {
                    "substep": "cnot",
                    "ctrl_state": int(ctrl_state),
                    "cnot_duration_ns": d_f,
                    "cnot_amplitude": amp_q3,
                    "f3_when_q0_1_ghz": float(f3_when_q0_1_ghz),
                },
            }
        )
    return specs


def _postselected_p1(
    pt: Mapping[str, Any],
    target_q: int,
    ctrl_q: int,
    params: Mapping[int, Mapping[str, Any]],
) -> tuple[float | None, float | None, int]:
    """Compute target P(|1>) conditioned on control qubit hard-classified as |1>."""
    ctrl_clf = pt_classify(dict(pt), ctrl_q, params[ctrl_q]["clf"])
    mask = np.asarray(ctrl_clf["states"], dtype=int) == 1
    n_sel = int(np.sum(mask))
    if n_sel < 5:
        return None, None, n_sel
    z_t = pt_iq(dict(pt), target_q)[mask]
    proj = project_iq(z_t, params[target_q]["clf"])
    p1 = float(np.mean(proj))
    se = float(np.std(proj, ddof=1) / math.sqrt(n_sel)) if n_sel > 1 else 0.5
    return p1, max(se, 1.0 / (2.0 * n_sel)), n_sel


def analyze_cz_star(
    pts_x: Sequence[Mapping[str, Any]],
    pts_y: Sequence[Mapping[str, Any]],
    params: Mapping[int, Mapping[str, Any]],
    *,
    nominal_cz_ns: float = DEFAULT_NOMINAL_CZ_NS,
    recal_threshold_rad: float = CZ_THETA_RECAL_THRESHOLD_RAD,
) -> dict[str, Any]:
    """Extract stray phases phi0, conditional CZ phases theta_0k, and phase2_comp_rad = pi - phi0."""
    if len(pts_x) < 2 or len(pts_y) < 2:
        raise ValueError("analyze_cz_star requires 2 points (ctrl=0, ctrl=1) in both X and Y sweeps")

    pt_x0, pt_x1 = pts_x[0], pts_x[1]
    pt_y0, pt_y1 = pts_y[0], pts_y[1]

    q0_p1_x0 = pt_classify(dict(pt_x0), 0, params[0]["clf"])["p1"]
    q0_p1_y0 = pt_classify(dict(pt_y0), 0, params[0]["clf"])["p1"]
    q0_p1_x1 = pt_classify(dict(pt_x1), 0, params[0]["clf"])["p1"]
    q0_p1_y1 = pt_classify(dict(pt_y1), 0, params[0]["clf"])["p1"]

    spokes_out: dict[str, Any] = {}
    for k in SPOKES:
        clf_k = params[k]["clf"]
        c_x0 = pt_classify(dict(pt_x0), k, clf_k)
        c_y0 = pt_classify(dict(pt_y0), k, clf_k)
        c_x1 = pt_classify(dict(pt_x1), k, clf_k)
        c_y1 = pt_classify(dict(pt_y1), k, clf_k)

        sx0, sy0 = 2.0 * c_x0["p1"] - 1.0, 2.0 * c_y0["p1"] - 1.0
        sx1, sy1 = 2.0 * c_x1["p1"] - 1.0, 2.0 * c_y1["p1"] - 1.0

        z0 = complex(sx0, -sy0)
        z1 = complex(sx1, -sy1)
        phi0 = float(math.atan2(z0.imag, z0.real))
        phi1 = float(math.atan2(z1.imag, z1.real))
        r0 = float(abs(z0))
        r1 = float(abs(z1))

        # Under CZ(0,k): |11> -> exp(+i*theta) |11> shifts spoke phase phi1 = phi0 - theta.
        # Therefore (phi0 - phi1) = +theta, and theta_err_rad = wrap_pi((phi0 - phi1) - pi)
        # has positive sign for over-rotation (theta > pi) and negative for under-rotation (theta < pi).
        theta_err_rad = wrap_pi((phi0 - phi1) - math.pi)
        theta_0k_rad = float(math.pi + theta_err_rad)
        theta_diff_wrapped = wrap_pi(phi1 - phi0)

        # Post-selected on Q0 classified as |1> (separates Q0 readout error from Q0 gate error)
        p_x1_ps, _, n_x1_ps = _postselected_p1(pt_x1, k, 0, params)
        p_y1_ps, _, n_y1_ps = _postselected_p1(pt_y1, k, 0, params)
        if p_x1_ps is not None and p_y1_ps is not None:
            sx1_ps, sy1_ps = 2.0 * p_x1_ps - 1.0, 2.0 * p_y1_ps - 1.0
            z1_ps = complex(sx1_ps, -sy1_ps)
            phi1_ps: float | None = float(math.atan2(z1_ps.imag, z1_ps.real))
            r1_ps: float | None = float(abs(z1_ps))
            theta_err_ps: float | None = wrap_pi((phi0 - phi1_ps) - math.pi)
            theta_0k_ps: float | None = float(math.pi + theta_err_ps)
        else:
            sx1_ps, sy1_ps = None, None
            phi1_ps, r1_ps, theta_err_ps, theta_0k_ps = None, None, None, None

        # Exact compensation phase for final pi/2 pulse:
        # P1(ctrl=0; phase2) = (1 + cos(phase2 + phi0)) / 2 -> 0 at phase2 = wrap_pi(pi - phi0)
        phase2_comp_rad = wrap_pi(math.pi - phi0)

        valid_recal = (
            abs(theta_err_rad) > float(recal_threshold_rad)
            and 0.5 < theta_0k_rad < (2.0 * math.pi - 0.5)
            and r0 > 0.25
            and r1 > 0.25
        )
        recal_dur = bool(valid_recal)
        if recal_dur:
            rec_dur = float(min(max(float(nominal_cz_ns) * math.pi / theta_0k_rad, 50.0), 500.0))
        else:
            rec_dur = float(nominal_cz_ns)

        spokes_out[str(k)] = {
            "spoke": int(k),
            "edge": [0, int(k)],
            "s_x_ctrl0": round(sx0, 5),
            "s_y_ctrl0": round(sy0, 5),
            "r_ctrl0": round(r0, 5),
            "phi0_rad": round(phi0, 5),
            "s_x_ctrl1": round(sx1, 5),
            "s_y_ctrl1": round(sy1, 5),
            "r_ctrl1": round(r1, 5),
            "phi1_rad": round(phi1, 5),
            "theta_0k_rad": round(theta_0k_rad, 5),
            "theta_diff_wrapped_rad": round(theta_diff_wrapped, 5),
            "theta_err_rad": round(theta_err_rad, 5),
            "postselected_q0_1": {
                "n_shots_x": int(n_x1_ps),
                "n_shots_y": int(n_y1_ps),
                "s_x": round(sx1_ps, 5) if sx1_ps is not None else None,
                "s_y": round(sy1_ps, 5) if sy1_ps is not None else None,
                "r": round(r1_ps, 5) if r1_ps is not None else None,
                "phi1_rad": round(phi1_ps, 5) if phi1_ps is not None else None,
                "theta_0k_rad": round(theta_0k_ps, 5) if theta_0k_ps is not None else None,
                "theta_err_rad": round(theta_err_ps, 5) if theta_err_ps is not None else None,
            },
            "phase2_comp_rad": round(phase2_comp_rad, 5),
            "recalibrate_duration": bool(recal_dur),
            "recommended_cz_duration_ns": round(rec_dur, 2),
        }

    return {
        "nominal_cz_ns": float(nominal_cz_ns),
        "recal_threshold_rad": float(recal_threshold_rad),
        "q0_control_diagnostics": {
            "p1_when_ctrl0_x": round(float(q0_p1_x0), 4),
            "p1_when_ctrl0_y": round(float(q0_p1_y0), 4),
            "p1_when_ctrl1_x": round(float(q0_p1_x1), 4),
            "p1_when_ctrl1_y": round(float(q0_p1_y1), 4),
        },
        "spokes": spokes_out,
    }


def analyze_selective_cnot(
    pts_q0_0: Sequence[Mapping[str, Any]],
    pts_q0_1: Sequence[Mapping[str, Any]],
    params: Mapping[int, Mapping[str, Any]],
    durations_ns: Sequence[float] = CNOT_DURATIONS_NS,
) -> dict[str, Any]:
    """Evaluate selective CNOT(0->3) leakage, flip efficiency, contrast, and pick best T_sel."""
    if len(pts_q0_0) != len(durations_ns) or len(pts_q0_1) != len(durations_ns):
        raise ValueError("analyze_selective_cnot point counts must match durations_ns")

    rows: list[dict[str, Any]] = []
    for idx, dur in enumerate(durations_ns):
        d_f = float(dur)
        pt0 = pts_q0_0[idx]
        pt1 = pts_q0_1[idx]

        c3_0 = pt_classify(dict(pt0), 3, params[3]["clf"])
        c3_1 = pt_classify(dict(pt1), 3, params[3]["clf"])
        c0_0 = pt_classify(dict(pt0), 0, params[0]["clf"])
        c0_1 = pt_classify(dict(pt1), 0, params[0]["clf"])
        p3_1_ps, p3_1_ps_se, n_ps = _postselected_p1(pt1, 3, 0, params)

        p_leak = float(c3_0["p1"])
        p_flip = float(c3_1["p1"])
        contrast = p_flip - p_leak

        rows.append(
            {
                "duration_ns": d_f,
                "amplitude": round(clamp_amp(float(params[3]["pi_amp"]) * (PULSE_NS / d_f)), 6),
                "p1_q3_when_q0_0": round(p_leak, 4),
                "p1_q3_when_q0_0_se": round(float(c3_0["p1_se"]), 4),
                "p1_q3_when_q0_1": round(p_flip, 4),
                "p1_q3_when_q0_1_se": round(float(c3_1["p1_se"]), 4),
                "p1_q3_when_q0_1_ps": round(p3_1_ps, 4) if p3_1_ps is not None else None,
                "p1_q3_when_q0_1_ps_se": round(p3_1_ps_se, 4) if p3_1_ps_se is not None else None,
                "n_q0_1_postselected": int(n_ps),
                "q0_p1_when_0": round(float(c0_0["p1"]), 4),
                "q0_p1_when_1": round(float(c0_1["p1"]), 4),
                "cnot_contrast": round(contrast, 4),
                "leakage_ok": bool(p_leak < 0.03),
                "flip_ok": bool(p_flip > 0.90),
            }
        )

    # Choose highest contrast; if shorter pulse is within 0.02 contrast of best, prefer shorter
    # to minimize decoherence during the final CNOT step.
    max_contrast = max(r["cnot_contrast"] for r in rows)
    near_best = [r for r in rows if r["cnot_contrast"] >= max_contrast - 0.02]
    best = min(near_best, key=lambda r: r["duration_ns"])

    return {
        "durations_ns": [float(d) for d in durations_ns],
        "candidates": rows,
        "best_cnot_duration_ns": float(best["duration_ns"]),
        "best_cnot_contrast": float(best["cnot_contrast"]),
        "best_leakage_q0_0": float(best["p1_q3_when_q0_0"]),
        "best_flip_q0_1": float(best["p1_q3_when_q0_1"]),
    }


def main(argv: Sequence[str] | None = None, *, dev: Device | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Phase 3 Step 1 — In-Context Q0-Star CZ Phase & Selective CNOT(0->3) Calibration."
    )
    ap.add_argument(
        "--substeps",
        type=str,
        default="cz,cnot",
        help="Comma-separated substeps to run: cz, cnot (default: cz,cnot).",
    )
    ap.add_argument(
        "--summary",
        type=Path,
        default=DEFAULT_SUMMARY,
        help=f"Phase 1 summary JSON (default: {DEFAULT_SUMMARY}).",
    )
    ap.add_argument(
        "--zz-summary",
        type=Path,
        default=DEFAULT_ZZ_SUMMARY,
        help=f"(Q0,Q3) ZZ summary JSON (default: {DEFAULT_ZZ_SUMMARY}).",
    )
    ap.add_argument(
        "--q3-recal",
        type=Path,
        default=DEFAULT_Q3_RECAL,
        help=f"Phase 2 Step 2 Q3 recal summary JSON (default: {DEFAULT_Q3_RECAL}).",
    )
    ap.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help=f"Output directory (default: {DEFAULT_OUTPUT_DIR}).",
    )
    ap.add_argument(
        "--shots",
        type=int,
        default=100,
        help="Shots per query in [100, 2000] (default: 100).",
    )
    ap.add_argument(
        "--max-q",
        type=float,
        default=DEFAULT_MAX_Q,
        help=f"Hard Q budget guard (default: {DEFAULT_MAX_Q}).",
    )
    ap.add_argument(
        "--dry-run",
        "--dry",
        dest="dry_run",
        action="store_true",
        help="Quote all planned queries via free endpoints only (0 Q spent).",
    )
    ap.add_argument(
        "--yes",
        "-y",
        action="store_true",
        help="Skip interactive [y/N] confirmation prompt.",
    )
    ap.add_argument(
        "--resume",
        action="store_true",
        help="Skip already-saved sweep points in --output-dir without re-spending Q.",
    )
    args = ap.parse_args(argv)

    if not validate_shots(args.shots):
        return 1

    try:
        substeps = parse_substeps(args.substeps)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    try:
        params, sources = load_calibrated_params(args.summary, args.zz_summary, args.q3_recal)
    except FileNotFoundError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    f3_q0_1, zz_03_mhz = _load_q3_zz_info(params, args.zz_summary)
    out_dir = resolve_path(args.output_dir)

    device = init_device(dev)
    if device is None:
        return 1

    # Build planned sweeps for requested substeps
    planned_sweeps: list[dict[str, Any]] = []
    if "cz" in substeps:
        planned_sweeps.append(
            {
                "key": "cz_x",
                "path": out_dir / "cz_star_x.json",
                "axis_name": "x",
                "axis_values": [0.0, 1.0],
                "specs": build_cz_star_specs(params, phase2_rad=0.0),
                "metadata": {"substep": "cz", "quadrature": "X", "spokes": list(SPOKES)},
            }
        )
        planned_sweeps.append(
            {
                "key": "cz_y",
                "path": out_dir / "cz_star_y.json",
                "axis_name": "x",
                "axis_values": [0.0, 1.0],
                "specs": build_cz_star_specs(params, phase2_rad=0.5 * math.pi),
                "metadata": {"substep": "cz", "quadrature": "Y", "spokes": list(SPOKES)},
            }
        )
    if "cnot" in substeps:
        planned_sweeps.append(
            {
                "key": "cnot_0",
                "path": out_dir / "cnot_sel_q0_0.json",
                "axis_name": "durations_ns",
                "axis_values": list(CNOT_DURATIONS_NS),
                "specs": build_selective_cnot_specs(
                    params,
                    ctrl_state=0,
                    f3_when_q0_1_ghz=f3_q0_1,
                    durations_ns=CNOT_DURATIONS_NS,
                ),
                "metadata": {
                    "substep": "cnot",
                    "ctrl_state": 0,
                    "f3_when_q0_1_ghz": f3_q0_1,
                    "zz_03_mhz": zz_03_mhz,
                },
            }
        )
        planned_sweeps.append(
            {
                "key": "cnot_1",
                "path": out_dir / "cnot_sel_q0_1.json",
                "axis_name": "durations_ns",
                "axis_values": list(CNOT_DURATIONS_NS),
                "specs": build_selective_cnot_specs(
                    params,
                    ctrl_state=1,
                    f3_when_q0_1_ghz=f3_q0_1,
                    durations_ns=CNOT_DURATIONS_NS,
                ),
                "metadata": {
                    "substep": "cnot",
                    "ctrl_state": 1,
                    "f3_when_q0_1_ghz": f3_q0_1,
                    "zz_03_mhz": zz_03_mhz,
                },
            }
        )

    # Determine remaining specs under --resume
    remaining_specs: list[dict[str, Any]] = []
    total_planned = 0
    skipped_resume = 0
    try:
        for sw in planned_sweeps:
            total_planned += len(sw["specs"])
            existing, rem = get_resume_split(
                sw["specs"], sw["path"], args.resume, shots=args.shots
            )
            skipped_resume += len(existing)
            remaining_specs.extend(rem)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    status_before = device.status()
    pricing = device.pricing()
    quote = quote_specs(device, remaining_specs, args.shots)

    print_quote_banner(
        f"Phase 3 Step 1 — CZ Star & Selective CNOT(0->3) Calibration ({','.join(substeps)})",
        quote,
        status_before,
        pricing,
        shots=args.shots,
        output_dir=out_dir,
        total_planned_queries=total_planned,
        skipped_resume_queries=skipped_resume,
        extra_lines=[
            f"Substeps       : {', '.join(substeps)}",
            f"Q3 f(|0>_0)    : {params[3]['freq_ghz']:.6f} GHz  |  f(|1>_0) = {f3_q0_1:.6f} GHz  (ZZ = +{zz_03_mhz:.2f} MHz)",
            f"Q3 pi_amp      : {params[3]['pi_amp']:.4f}  (40 ns; 80 ns -> {clamp_amp(params[3]['pi_amp']*0.5):.4f}, 120 ns -> {clamp_amp(params[3]['pi_amp']/3.0):.4f})",
        ],
    )

    proceed, stop_code = confirm_or_abort(
        device, args, quote, status_before, f"Phase 3 Step 1 ({','.join(substeps)})"
    )
    if not proceed:
        return stop_code

    out_dir.mkdir(parents=True, exist_ok=True)
    spent = 0.0
    sweep_pts: dict[str, list[dict[str, Any]]] = {}

    try:
        for sw in planned_sweeps:
            pts, spent = run_sweep_specs(
                device,
                sw["specs"],
                sweep_path=sw["path"],
                axis_name=sw["axis_name"],
                axis_values=sw["axis_values"],
                shots=args.shots,
                max_q=args.max_q,
                spent_so_far=spent,
                resume=args.resume,
                metadata=sw["metadata"],
            )
            sweep_pts[sw["key"]] = pts
    except ConnectionLost as exc:
        print(
            f"\n[CONNECTION LOST] {exc}\nPartial data saved in {out_dir}. Do NOT blindly retry.",
            file=sys.stderr,
        )
        return 3
    except QHackError as exc:
        print(f"\n[SERVER ERROR HTTP {exc.status}] {exc.detail}", file=sys.stderr)
        return 1
    except RuntimeError as exc:
        print(f"\n[BUDGET GUARD] {exc}", file=sys.stderr)
        return 2

    cz_analysis: dict[str, Any] | None = None
    cnot_analysis: dict[str, Any] | None = None

    if "cz" in substeps:
        cz_analysis = analyze_cz_star(sweep_pts["cz_x"], sweep_pts["cz_y"], params)
        print("\n=== Q0-Star In-Context CZ Phase Calibration ===")
        print(
            f"{'Edge':>7} | {'phi0 (rad)':>10} | {'phi1 (rad)':>10} | {'theta_0k':>9} | "
            f"{'err (rad)':>9} | {'phase2_comp':>11} | {'CZ dur (ns)':>11}"
        )
        print("-" * 82)
        for k in SPOKES:
            row = cz_analysis["spokes"][str(k)]
            ps = row["postselected_q0_1"]
            ps_str = f" (PS: {ps['theta_0k_rad']:.3f})" if ps["theta_0k_rad"] is not None else ""
            print(
                f"(0, {k}) | {row['phi0_rad']:10.4f} | {row['phi1_rad']:10.4f} | "
                f"{row['theta_0k_rad']:9.4f} | {row['theta_err_rad']:+9.4f} | "
                f"{row['phase2_comp_rad']:11.4f} | {row['recommended_cz_duration_ns']:11.2f}{ps_str}"
            )

    if "cnot" in substeps:
        cnot_analysis = analyze_selective_cnot(
            sweep_pts["cnot_0"], sweep_pts["cnot_1"], params, CNOT_DURATIONS_NS
        )
        print("\n=== Selective CNOT(0 -> 3) Single-Pulse Calibration ===")
        print(
            f"{'T_sel (ns)':>10} | {'amp':>8} | {'P1(Q0=0)':>9} | {'P1(Q0=1)':>9} | "
            f"{'P1(PS)':>8} | {'Contrast':>9} | {'Status'}"
        )
        print("-" * 78)
        for r in cnot_analysis["candidates"]:
            ps_s = f"{r['p1_q3_when_q0_1_ps']:.4f}" if r["p1_q3_when_q0_1_ps"] is not None else "N/A"
            ok = "PASS" if (r["leakage_ok"] and r["flip_ok"]) else "CHECK"
            print(
                f"{r['duration_ns']:10.1f} | {r['amplitude']:8.4f} | {r['p1_q3_when_q0_0']:9.4f} | "
                f"{r['p1_q3_when_q0_1']:9.4f} | {ps_s:>8} | {r['cnot_contrast']:9.4f} | {ok}"
            )
        print(
            f"Recommended selective CNOT duration: {cnot_analysis['best_cnot_duration_ns']:.1f} ns "
            f"(contrast = {cnot_analysis['best_cnot_contrast']:.4f})"
        )

    # Merge with any previously saved cz_cnot_cal_summary.json so running `--substeps cz`
    # and `--substeps cnot` in separate invocations preserves both substeps cleanly.
    sum_path = out_dir / "cz_cnot_cal_summary.json"
    prior_summary: dict[str, Any] = {}
    if sum_path.exists():
        try:
            loaded_prior = load_json(sum_path)
            if isinstance(loaded_prior, dict):
                prior_summary = loaded_prior
        except Exception:
            prior_summary = {}

    if cz_analysis is None and isinstance(prior_summary.get("cz_star"), dict):
        cz_analysis = prior_summary["cz_star"]
    if cnot_analysis is None and isinstance(prior_summary.get("selective_cnot"), dict):
        cnot_analysis = prior_summary["selective_cnot"]

    merged_qnums = set(collect_query_numbers(*sweep_pts.values()))
    for qn in prior_summary.get("query_numbers", []) or []:
        if qn is not None:
            merged_qnums.add(int(qn))
    merged_substeps = list(substeps)
    for s in prior_summary.get("substeps", []) or []:
        if isinstance(s, str) and s not in merged_substeps:
            merged_substeps.append(s)

    recommended: dict[str, Any] = {
        "q3_freq_q0_1_ghz": float(f3_q0_1),
        "zz_03_mhz": float(zz_03_mhz),
        "cnot_duration_ns": (
            float(cnot_analysis["best_cnot_duration_ns"]) if cnot_analysis is not None else 80.0
        ),
        "spoke_phase2_rad": {
            str(k): (
                float(cz_analysis["spokes"][str(k)]["phase2_comp_rad"])
                if cz_analysis is not None
                else float(math.pi)
            )
            for k in SPOKES
        },
        "cz_durations_ns": {
            str(k): (
                float(cz_analysis["spokes"][str(k)]["recommended_cz_duration_ns"])
                if cz_analysis is not None
                else float(DEFAULT_NOMINAL_CZ_NS)
            )
            for k in SPOKES
        },
    }

    summary_payload = {
        "step": "phase3_step1_cz_and_cnot_cal",
        "timestamp_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        "substeps": merged_substeps,
        "spent_q": round(spent, 4),
        "shots": int(args.shots),
        "query_numbers": sorted(merged_qnums),
        "sources": sources,
        "cz_star": cz_analysis,
        "selective_cnot": cnot_analysis,
        "recommended_ghz5_params": recommended,
    }
    save_json_atomic(sum_path, sanitize_for_json(summary_payload))
    print(f"\nSaved Phase 3 Step 1 calibration summary to {sum_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
