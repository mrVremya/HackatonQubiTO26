"""Phase 2 Step 5 — Static ZZ Coupling Shift Survey on All Remaining Coupled Pairs (~7.82 Q, 20 queries).

Measures the static ZZ frequency shift zeta_{ij} = f_j(|1>_i) - f_j(|0>_i) via 8 sweeps
(6 two-point spoke sweeps + 2 four-point symmetry sweeps = 20 queries total):
  1. All 6 hub-to-spoke coupled pairs in parallel using mutually uncoupled spokes [1, 2, 4]:
       - (0, 1), (0, 2), (0, 4)  [control Q0 in |1> vs baseline |0>]
       - (3, 1), (3, 2), (3, 4)  [control Q3 in |1> vs baseline |0>]
     at idle = [0.0, 400.0] ns (X and Y quadratures, 12 queries; T_ss = [120, 520] ns -> +-4.17 MHz unaliased).
  2. Symmetry verification (3 -> 0) on (0, 3) at idle = [0.0, 12.0, 30.0, 70.0] ns
     (X and Y quadratures with Q3=|1>, 8 queries, Nyquist +-41.7 MHz). Uses
     `fit_quadrature_ramsey` (jointly fitting DC offset b0 from off-resonant 20.1 MHz
     pi/2 pulses!) relative to Q0's calibrated f_0(|0>_3) from Phase 1.

Sign convention (Handout §3.2):
  Z(t) = s_X(t) - 1j * s_Y(t) = A * exp(-t/T2) * exp(+1j * (2*pi*df*t + theta0))
  dtheta(t) = arg(Z_ctrl1(t) / Z_ctrl0(t)) => positive dtheta/(2*pi*dt) means f(ctrl=1) > f(ctrl=0).

Outputs (under `--output-dir`, default `results/phase2/run_01/step5_zz_all_pairs/`):
  - `zz_spokes_base_x.json`, `zz_spokes_base_y.json`
  - `zz_spokes_q0_x.json`,   `zz_spokes_q0_y.json`
  - `zz_spokes_q3_x.json`,   `zz_spokes_q3_y.json`
  - `zz_sym_q0_q3_x.json`,   `zz_sym_q0_q3_y.json`
  - `zz_all_pairs_summary.json`

Always supports `--dry-run` / `--dry` (0 Q) and `--resume`.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import math
import sys
from pathlib import Path
from typing import Any, Sequence

import numpy as np

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from phase1.analysis import _wrap_pi, classify_iq, fit_quadrature_ramsey
from phase1.storage import save_json_atomic, sanitize_for_json
from phase2.common import (
    ALL_QUBITS,
    PULSE_NS,
    add_common_args,
    collect_query_numbers,
    confirm_or_abort,
    get_resume_split,
    init_device,
    load_calibrated_params,
    print_quote_banner,
    pt_classify,
    pt_iq,
    quote_specs,
    resolve_path,
    run_sweep_specs,
    setup_env,
    validate_shots,
)
from qhack_client import ConnectionLost, Device, QHackError, idle, pulse

DEFAULT_OUTPUT_DIR = Path("results/phase2/run_01/step5_zz_all_pairs")

SPOKES: list[int] = [1, 2, 4]
SPOKE_IDLE_NS: list[float] = [0.0, 400.0]
SYM_IDLE_NS: list[float] = [0.0, 12.0, 30.0, 70.0]


def _build_zz_group_specs(
    qparams: dict[int, dict[str, Any]],
    *,
    targets: Sequence[int],
    idle_list: Sequence[float],
    ctrl_qubit: int | None,
    phase2_rad: float,
    measure: Sequence[int],
    label: str,
) -> list[dict[str, Any]]:
    specs: list[dict[str, Any]] = []
    for t_ns in idle_list:
        ops: list[dict[str, Any]] = []
        if ctrl_qubit is not None:
            cp = qparams[ctrl_qubit]
            ops.append(pulse(ctrl_qubit, cp["pi_amp"], cp["freq_ghz"], PULSE_NS, phase_rad=0.0))
        for q in targets:
            qp = qparams[q]
            ops.append(pulse(q, qp["pi2_amp"], qp["freq_ghz"], PULSE_NS, phase_rad=0.0))
        if t_ns > 0.0:
            ops.append(idle(float(t_ns)))
        for q in targets:
            qp = qparams[q]
            ops.append(pulse(q, qp["pi2_amp"], qp["freq_ghz"], PULSE_NS, phase_rad=phase2_rad))
        specs.append(
            {
                "x": float(t_ns),
                "ops": ops,
                "measure": list(measure),
                "point_meta": {
                    "label": label,
                    "ctrl_qubit": ctrl_qubit,
                    "targets": list(targets),
                    "idle_ns": float(t_ns),
                    "phase2_rad": float(phase2_rad),
                },
            }
        )
    return specs


def build_zz_all_pairs_plan(
    qparams: dict[int, dict[str, Any]],
    *,
    shots: int,
) -> dict[str, Any]:
    """Build all 8 sweeps (6 two-point spoke sweeps + 2 four-point symmetry sweeps = 20 queries)."""
    jobs: list[dict[str, Any]] = []

    spoke_configs = [
        ("spokes_base", None, list(ALL_QUBITS)),
        ("spokes_q0", 0, [0, 1, 2, 4]),
        ("spokes_q3", 3, [1, 2, 3, 4]),
    ]
    for name, ctrl_q, meas in spoke_configs:
        for quad, ph2 in (("x", 0.0), ("y", 0.5 * math.pi)):
            jobs.append(
                {
                    "key": f"{name}_{quad}",
                    "filename": f"zz_{name}_{quad}.json",
                    "axis_name": "durations_ns",
                    "axis_values": list(SPOKE_IDLE_NS),
                    "specs": _build_zz_group_specs(
                        qparams,
                        targets=SPOKES,
                        idle_list=SPOKE_IDLE_NS,
                        ctrl_qubit=ctrl_q,
                        phase2_rad=ph2,
                        measure=meas,
                        label=f"{name}_{quad}",
                    ),
                    "metadata": {
                        "step": "step5_zz_all_pairs",
                        "group": name,
                        "ctrl_qubit": ctrl_q,
                        "targets": list(SPOKES),
                        "quadrature": quad,
                    },
                }
            )

    # 4-delay quadrature Ramsey on Q0 with Q3=|1> (8 queries -> fits b0 DC offset cleanly at +20 MHz!)
    for quad, ph2 in (("x", 0.0), ("y", 0.5 * math.pi)):
        jobs.append(
            {
                "key": f"sym_q0_q3_{quad}",
                "filename": f"zz_sym_q0_q3_{quad}.json",
                "axis_name": "durations_ns",
                "axis_values": list(SYM_IDLE_NS),
                "specs": _build_zz_group_specs(
                    qparams,
                    targets=[0],
                    idle_list=SYM_IDLE_NS,
                    ctrl_qubit=3,
                    phase2_rad=ph2,
                    measure=[0, 3],
                    label=f"sym_q0_q3_{quad}",
                ),
                "metadata": {
                    "step": "step5_zz_all_pairs",
                    "group": "sym_q0_q3",
                    "ctrl_qubit": 3,
                    "targets": [0],
                    "quadrature": quad,
                },
            }
        )

    return {
        "shots": int(shots),
        "jobs": jobs,
    }


def _complex_ramsey_and_phase_var(
    p1_x: float,
    se_x_p1: float,
    p1_y: float,
    se_y_p1: float,
) -> tuple[complex, float, float]:
    """Return `(Z = s_X - 1j*s_Y, |Z|, var(arg Z))` under Handout §3.2 sign convention."""
    sx = 2.0 * float(p1_x) - 1.0
    sy = 2.0 * float(p1_y) - 1.0
    sex = max(2.0 * float(se_x_p1), 1e-3)
    sey = max(2.0 * float(se_y_p1), 1e-3)
    Z = complex(sx, -sy)
    mag = abs(Z)
    mag_safe = max(mag, 0.08)
    # arg(Z) = atan2(-sy, sx) => var(arg) = (sx^2 * sey^2 + sy^2 * sex^2) / |Z|^4
    var_phi = (sx * sx * sey * sey + sy * sy * sex * sex) / (mag_safe ** 4)
    return Z, mag, float(max(var_phi, 1e-6))


def extract_zz_from_two_delays(
    idle_ns: Sequence[float],
    z_ctrl0: Sequence[complex],
    var_phi0: Sequence[float],
    z_ctrl1: Sequence[complex],
    var_phi1: Sequence[float],
    *,
    n_parallel_targets: int,
    use_difference_only: bool = False,
) -> dict[str, Any]:
    """Extract static ZZ frequency shift `zeta = f(ctrl=1) - f(ctrl=0)` in MHz from two delays.

    Uses Handout §3.2 sign convention `Z = s_X - i*s_Y`:
      dtheta(t) = arg(Z_ctrl1(t) / Z_ctrl0(t)) = +2*pi*zeta*T_ss(t)  (mod 2*pi)
    where `T_ss(t) = n_parallel_targets * PULSE_NS + t` is the start-to-start pulse separation.

    - When `use_difference_only=True` (e.g., `[0, 20]` ns where `|zeta|` may exceed `1/(2*T_ss(0))`),
      computes `ddtheta = wrap_pi(dtheta(t2) - dtheta(t1))` and `zeta = ddtheta / (2*pi*(t2 - t1))`.
    - Otherwise (e.g., spokes `[40, 400]` ns), uses `dtheta(t1)` over `T_ss(t1)` as the coarse
      unwrapped estimate to unwrap `dtheta(t2)` over `T_ss(t2)`, then performs a weighted
      origin-constrained slope fit (plus difference-estimator consistency check).
    """
    t1, t2 = float(idle_ns[0]), float(idle_ns[1])
    dt = t2 - t1
    if dt <= 0.0:
        raise ValueError("idle_ns must have t2 > t1")

    t_ss1 = float(n_parallel_targets) * PULSE_NS + t1
    t_ss2 = float(n_parallel_targets) * PULSE_NS + t2

    dth1_w = float(_wrap_pi(np.angle(z_ctrl1[0] / z_ctrl0[0]))) if abs(z_ctrl0[0]) > 1e-12 else 0.0
    dth2_w = float(_wrap_pi(np.angle(z_ctrl1[1] / z_ctrl0[1]))) if abs(z_ctrl0[1]) > 1e-12 else 0.0
    var1 = float(var_phi0[0] + var_phi1[0])
    var2 = float(var_phi0[1] + var_phi1[1])

    if use_difference_only:
        ddtheta = float(_wrap_pi(dth2_w - dth1_w))
        zz_ghz = ddtheta / (2.0 * math.pi * dt)
        zz_err_ghz = math.sqrt(var1 + var2) / (2.0 * math.pi * dt)
        dth1_u = dth1_w
        dth2_u = dth1_w + ddtheta
        zz_coarse_mhz = zz_ghz * 1000.0
        zz_diff_mhz = zz_ghz * 1000.0
    else:
        zz_coarse_ghz = dth1_w / (2.0 * math.pi * t_ss1)
        pred2 = dth1_w + 2.0 * math.pi * zz_coarse_ghz * dt
        dth2_u = pred2 + float(_wrap_pi(dth2_w - pred2))
        dth1_u = dth1_w

        # Weighted origin-constrained linear fit: dtheta(T_ss) = omega * T_ss
        w1 = 1.0 / max(var1, 1e-6)
        w2 = 1.0 / max(var2, 1e-6)
        denom = w1 * t_ss1 * t_ss1 + w2 * t_ss2 * t_ss2
        omega = (w1 * t_ss1 * dth1_u + w2 * t_ss2 * dth2_u) / max(denom, 1e-12)
        zz_ghz = omega / (2.0 * math.pi)
        zz_err_ghz = math.sqrt(1.0 / max(denom, 1e-12)) / (2.0 * math.pi)
        zz_coarse_mhz = zz_coarse_ghz * 1000.0
        zz_diff_mhz = ((dth2_u - dth1_u) / (2.0 * math.pi * dt)) * 1000.0

    zz_mhz = zz_ghz * 1000.0
    zz_err_mhz = zz_err_ghz * 1000.0
    significant = bool(abs(zz_mhz) > max(0.35, 3.0 * zz_err_mhz))
    vis0 = [abs(z_ctrl0[0]), abs(z_ctrl0[1])]
    vis1 = [abs(z_ctrl1[0]), abs(z_ctrl1[1])]

    anomalies: list[str] = []
    if not use_difference_only and abs(zz_coarse_mhz - zz_diff_mhz) > max(1.0, 3.0 * zz_err_mhz):
        anomalies.append(
            f"possible_zz_aliasing (coarse={zz_coarse_mhz:+.2f} MHz vs diff={zz_diff_mhz:+.2f} MHz)"
        )
    if vis0[1] > 0.25 and (vis1[1] / vis0[1]) < 0.55:
        anomalies.append(
            f"ctrl1_visibility_drop (vis1/vis0={vis1[1] / vis0[1]:.2f} at t={t2:.0f} ns)"
        )

    return {
        "zz_mhz": float(zz_mhz),
        "zz_err_mhz": float(zz_err_mhz),
        "zz_coarse_mhz": float(zz_coarse_mhz),
        "zz_diff_mhz": float(zz_diff_mhz),
        "dtheta_wrapped_rad": [round(dth1_w, 4), round(dth2_w, 4)],
        "dtheta_unwrapped_rad": [round(dth1_u, 4), round(dth2_u, 4)],
        "t_ss_ns": [t_ss1, t_ss2],
        "vis_ctrl0": [round(vis0[0], 4), round(vis0[1], 4)],
        "vis_ctrl1": [round(vis1[0], 4), round(vis1[1], 4)],
        "significant": significant,
        "anomalies": anomalies,
    }


def _classify_pair_points(
    pts_x: Sequence[dict[str, Any]],
    pts_y: Sequence[dict[str, Any]],
    target_q: int,
    qparams: dict[int, dict[str, Any]],
    *,
    postselect_ctrl: tuple[int, int] | None = None,
) -> tuple[list[complex], list[float]] | None:
    """Compute `(Z_list, var_phi_list)` for `target_q`, optionally post-selecting on `ctrl` state."""
    clf_t = qparams[target_q]["clf"]
    z_list: list[complex] = []
    var_list: list[float] = []

    for ptx, pty in zip(pts_x, pts_y):
        if postselect_ctrl is None:
            clx = pt_classify(ptx, target_q, clf_t)
            cly = pt_classify(pty, target_q, clf_t)
        else:
            ctrl_q, wanted_state = postselect_ctrl
            if ctrl_q not in ptx["result"]["qubits"] or ctrl_q not in pty["result"]["qubits"]:
                return None
            clf_c = qparams[ctrl_q]["clf"]
            mask_x = classify_iq(pt_iq(ptx, ctrl_q), clf_c)["states"] == wanted_state
            mask_y = classify_iq(pt_iq(pty, ctrl_q), clf_c)["states"] == wanted_state
            if int(np.sum(mask_x)) < 15 or int(np.sum(mask_y)) < 15:
                return None
            clx = classify_iq(pt_iq(ptx, target_q)[mask_x], clf_t)
            cly = classify_iq(pt_iq(pty, target_q)[mask_y], clf_t)

        Z, _, vphi = _complex_ramsey_and_phase_var(clx["p1"], clx["p1_se"], cly["p1"], cly["p1_se"])
        z_list.append(Z)
        var_list.append(vphi)

    return z_list, var_list


def analyze_zz_all_pairs(
    results_by_key: dict[str, list[dict[str, Any]]],
    qparams: dict[int, dict[str, Any]],
) -> dict[str, Any]:
    """Compute static ZZ shifts for all 6 hub-spoke pairs plus the (3 -> 0) symmetry check."""
    pair_results: list[dict[str, Any]] = []
    significant_pairs: list[dict[str, Any]] = []

    # 1. Six hub-spoke pairs
    for ctrl_q, prefix in ((0, "spokes_q0"), (3, "spokes_q3")):
        pts_b0_x = results_by_key["spokes_base_x"]
        pts_b0_y = results_by_key["spokes_base_y"]
        pts_c1_x = results_by_key[f"{prefix}_x"]
        pts_c1_y = results_by_key[f"{prefix}_y"]
        ev_qnums = collect_query_numbers(pts_b0_x, pts_b0_y, pts_c1_x, pts_c1_y)
        ctrl_p1_mean = float(
            np.mean([pt_classify(pt, ctrl_q, qparams[ctrl_q]["clf"])["p1"] for pt in (pts_c1_x + pts_c1_y)])
        )

        for target_q in SPOKES:
            res0 = _classify_pair_points(pts_b0_x, pts_b0_y, target_q, qparams)
            res1 = _classify_pair_points(pts_c1_x, pts_c1_y, target_q, qparams)
            assert res0 is not None and res1 is not None
            ext = extract_zz_from_two_delays(
                SPOKE_IDLE_NS,
                res0[0],
                res0[1],
                res1[0],
                res1[1],
                n_parallel_targets=len(SPOKES),
                use_difference_only=False,
            )

            # Optional post-selected cross-check conditioning on ctrl qubit state
            ps0 = _classify_pair_points(pts_b0_x, pts_b0_y, target_q, qparams, postselect_ctrl=(ctrl_q, 0))
            ps1 = _classify_pair_points(pts_c1_x, pts_c1_y, target_q, qparams, postselect_ctrl=(ctrl_q, 1))
            ps_zz = None
            if ps0 is not None and ps1 is not None:
                ps_ext = extract_zz_from_two_delays(
                    SPOKE_IDLE_NS,
                    ps0[0],
                    ps0[1],
                    ps1[0],
                    ps1[1],
                    n_parallel_targets=len(SPOKES),
                    use_difference_only=False,
                )
                ps_zz = {
                    "zz_mhz": round(ps_ext["zz_mhz"], 4),
                    "zz_err_mhz": round(ps_ext["zz_err_mhz"], 4),
                }

            row = {
                "pair": [ctrl_q, target_q],
                "control_qubit": ctrl_q,
                "target_qubit": target_q,
                "ctrl_p1_mean": round(ctrl_p1_mean, 4),
                "idle_ns": list(SPOKE_IDLE_NS),
                "evidence_query_numbers": ev_qnums,
                "post_selected": ps_zz,
                **ext,
            }
            pair_results.append(row)
            if ext["significant"]:
                significant_pairs.append(row)

    # 2. (3 -> 0) symmetry check via 4-delay quadrature Ramsey (handles large off-resonant b0 offset!)
    sym_c1_x = results_by_key["sym_q0_q3_x"]
    sym_c1_y = results_by_key["sym_q0_q3_y"]
    sym_qnums = collect_query_numbers(sym_c1_x, sym_c1_y)
    q3_ctrl_p1 = float(
        np.mean([pt_classify(pt, 3, qparams[3]["clf"])["p1"] for pt in (sym_c1_x + sym_c1_y)])
    )
    f0_base_ghz = float(qparams[0]["freq_ghz"])
    clf0 = qparams[0]["clf"]
    clf3 = qparams[3]["clf"]

    px_sym, sex_sym, py_sym, sey_sym = [], [], [], []
    ps_px, ps_sex, ps_py, ps_sey = [], [], [], []
    ps_ok = True
    for ptx, pty in zip(sym_c1_x, sym_c1_y):
        clx = pt_classify(ptx, 0, clf0)
        cly = pt_classify(pty, 0, clf0)
        px_sym.append(float(clx["p1"]))
        sex_sym.append(float(clx["p1_se"]))
        py_sym.append(float(cly["p1"]))
        sey_sym.append(float(cly["p1_se"]))

        if 3 in ptx["result"]["qubits"] and 3 in pty["result"]["qubits"]:
            mx = classify_iq(pt_iq(ptx, 3), clf3)["states"] == 1
            my = classify_iq(pt_iq(pty, 3), clf3)["states"] == 1
            if int(np.sum(mx)) >= 15 and int(np.sum(my)) >= 15:
                pclx = classify_iq(pt_iq(ptx, 0)[mx], clf0)
                pcly = classify_iq(pt_iq(pty, 0)[my], clf0)
                ps_px.append(float(pclx["p1"]))
                ps_sex.append(float(pclx["p1_se"]))
                ps_py.append(float(pcly["p1"]))
                ps_sey.append(float(pcly["p1_se"]))
            else:
                ps_ok = False
        else:
            ps_ok = False

    sym_ramsey = fit_quadrature_ramsey(
        SYM_IDLE_NS,
        px_sym,
        py_sym,
        f_drive_ghz=f0_base_ghz,
        p1_x_se=sex_sym,
        p1_y_se=sey_sym,
    )
    sym_ps = None
    if ps_ok and len(ps_px) == len(SYM_IDLE_NS):
        ps_fit = fit_quadrature_ramsey(
            SYM_IDLE_NS,
            ps_px,
            ps_py,
            f_drive_ghz=f0_base_ghz,
            p1_x_se=ps_sex,
            p1_y_se=ps_sey,
        )
        sym_ps = {
            "zz_mhz": round(float(ps_fit["df_mhz"]), 4),
            "zz_err_mhz": round(float(ps_fit["df_err_mhz"]), 4),
        }

    sym_zz_mhz = float(sym_ramsey["df_mhz"])
    sym_zz_err_mhz = float(sym_ramsey["df_err_mhz"])
    sym_sig = bool(abs(sym_zz_mhz) > max(0.5, 3.0 * sym_zz_err_mhz))
    sym_row = {
        "pair": [3, 0],
        "control_qubit": 3,
        "target_qubit": 0,
        "symmetry_check": True,
        "ctrl_p1_mean": round(q3_ctrl_p1, 4),
        "idle_ns": list(SYM_IDLE_NS),
        "evidence_query_numbers": sym_qnums,
        "zz_mhz": sym_zz_mhz,
        "zz_err_mhz": sym_zz_err_mhz,
        "significant": sym_sig,
        "post_selected": sym_ps,
        "ramsey_fit": sym_ramsey,
    }
    pair_results.append(sym_row)
    if sym_sig:
        significant_pairs.append(sym_row)

    return {
        "pairs": pair_results,
        "symmetry_q3_to_q0": sym_row,
        "significant_pairs": [
            {
                "pair": r["pair"],
                "zz_mhz": round(r["zz_mhz"], 4),
                "zz_err_mhz": round(r["zz_err_mhz"], 4),
            }
            for r in significant_pairs
        ],
    }


def main(argv: Sequence[str] | None = None, *, dev: Device | None = None) -> int:
    setup_env()
    ap = argparse.ArgumentParser(
        description="Phase 2 Step 5 — Measure static ZZ on all 6 hub-spoke pairs + (3->0) symmetry check."
    )
    add_common_args(ap, default_output_dir=DEFAULT_OUTPUT_DIR, default_max_q=12.0, default_shots=100)
    args = ap.parse_args(argv)

    if not validate_shots(args.shots):
        return 1

    try:
        qparams, sources = load_calibrated_params(
            args.summary,
            zz_summary_path=args.zz_summary,
            q3_recal_path=args.q3_recal,
        )
    except FileNotFoundError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    out_dir = resolve_path(args.output_dir)
    plan = build_zz_all_pairs_plan(qparams, shots=args.shots)

    device = init_device(dev)
    if device is None:
        return 1

    status_before = device.status()
    pricing = device.pricing()

    total_planned = 0
    total_skipped = 0
    all_remaining: list[dict[str, Any]] = []
    for job in plan["jobs"]:
        total_planned += len(job["specs"])
        existing, remaining = get_resume_split(
            job["specs"], out_dir / job["filename"], args.resume, shots=args.shots
        )
        total_skipped += len(existing)
        all_remaining.extend(remaining)

    quote = quote_specs(device, all_remaining, args.shots)
    print_quote_banner(
        "Phase 2 Step 5 — Static ZZ Survey (All 6 Hub-Spoke Pairs + Q3->Q0 Symmetry)",
        quote,
        status_before,
        pricing,
        shots=args.shots,
        output_dir=out_dir,
        total_planned_queries=total_planned,
        skipped_resume_queries=total_skipped,
        extra_lines=[
            f"Q3 freq source : {sources['q3_freq_source']} ({qparams[3]['freq_ghz']:.6f} GHz)",
            f"Q3 amp source  : {sources['q3_amp_source']} (pi_amp={qparams[3]['pi_amp']:.5f})",
            "Spoke pairs    : (0,1),(0,2),(0,4),(3,1),(3,2),(3,4) at idle=[0, 400] ns (X,Y, +-4.17 MHz)",
            "Symmetry check : (3->0) at idle=[0, 12, 30, 70] ns (X,Y, +-41.7 MHz Nyquist, b0-corrected)",
        ],
    )

    proceed, exit_code = confirm_or_abort(
        device, args, quote, status_before, "Step 5 all-pairs ZZ survey"
    )
    if not proceed:
        return exit_code

    out_dir.mkdir(parents=True, exist_ok=True)
    spent = 0.0
    results_by_key: dict[str, list[dict[str, Any]]] = {}

    try:
        for job in plan["jobs"]:
            pts, spent = run_sweep_specs(
                device,
                job["specs"],
                sweep_path=out_dir / job["filename"],
                axis_name=job["axis_name"],
                axis_values=job["axis_values"],
                shots=args.shots,
                max_q=args.max_q,
                spent_so_far=spent,
                resume=args.resume,
                metadata=job["metadata"],
            )
            results_by_key[job["key"]] = pts
    except ConnectionLost as exc:
        print(f"\n[CONNECTION LOST] {exc}\nPartial data saved in {out_dir}. Do NOT blindly retry.", file=sys.stderr)
        return 3
    except RuntimeError as exc:
        print(f"\n[BUDGET GUARD] {exc}", file=sys.stderr)
        return 2
    except QHackError as exc:
        print(f"\n[SERVER ERROR HTTP {exc.status}] {exc.detail}", file=sys.stderr)
        return 1

    analysis = analyze_zz_all_pairs(results_by_key, qparams)

    print("\n=== Static ZZ Shift Results (zeta = f_target(|1>_ctrl) - f_target(|0>_ctrl)) ===")
    print(f"{'Pair (c->t)':>11} | {'ZZ (MHz)':>16} | {'Post-Sel ZZ':>16} | {'Ctrl P1':>7} | {'Significant'}")
    print("-" * 74)
    for r in analysis["pairs"]:
        c, t = r["control_qubit"], r["target_qubit"]
        zz_s = f"{r['zz_mhz']:+.3f} +- {r['zz_err_mhz']:.3f}"
        ps_s = (
            f"{r['post_selected']['zz_mhz']:+.3f} +- {r['post_selected']['zz_err_mhz']:.3f}"
            if r["post_selected"]
            else "N/A"
        )
        sig_s = "YES (ZZ!)" if r["significant"] else "no"
        print(f"   ({c} -> {t})  | {zz_s:>16} | {ps_s:>16} | {r['ctrl_p1_mean']:7.3f} | {sig_s}")

    summary_payload = {
        "step": "step5_zz_all_pairs",
        "timestamp_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        "spent_q": round(spent, 4),
        "shots": int(args.shots),
        "query_numbers": collect_query_numbers(*results_by_key.values()),
        "sources": sources,
        **analysis,
    }
    sum_path = out_dir / "zz_all_pairs_summary.json"
    save_json_atomic(sum_path, sanitize_for_json(summary_payload))
    print(f"Saved ZZ all-pairs summary to {sum_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
