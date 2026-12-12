"""Phase 2 Step 6 — Asymmetric SQUID Flux Curve, Flux-Noise Dephasing & 5x5 Flux Crosstalk (~9.84 Q).

Supports `--substeps curve,dephasing,crosstalk` (default: all three):
  - `curve`     (16 queries, ~5.42 Q): Flux-Ramsey (both pi/2 pulses at flux=0 for 100%
                 resonant contrast; set_flux(q, phi) only during short idle) at
                 (phi, t_flux) = [(0, 0), (+0.05, 6 ns), (-0.05, 6 ns), (+0.12, 2 ns)]
                 in X & Y, keeping Q0 and Q3 strictly separated (Group A=[0,1,2,4], Group B=[3]).
                 Tests +phi vs -phi symmetry (hidden flux offset phi_0 != 0), unwraps
                 (+0.12, 2 ns) past -pi if needed, and fits SQUID asymmetry d_q via Handout §3.1.
  - `dephasing` (4 queries, ~1.40 Q): Flux-Ramsey at phi=+0.10, t_flux=2000 ns (X & Y)
                 in Group A & Group B to detect flux-dependent dephasing / TLS noise.
  - `crosstalk` (8 queries, ~3.01 Q): Full 5x5 flux-crosstalk matrix applying
                 set_flux(i, +0.25) during idle(100 ns) while spectators sit in Y-phase
                 Ramsey (maximum slope sensitivity, unambiguous for |df| < 2.5 MHz),
                 strictly separating Q0 and Q3 across all 20 off-diagonal pairs
                 (5 main queries + 3 Q3-spectator queries).

Outputs (under `--output-dir`, default `results/phase2/run_01/step6_flux_probe/`):
  - `flux_curve_q0124_x.json`, `flux_curve_q0124_y.json`,
    `flux_curve_q3_x.json`,    `flux_curve_q3_y.json`
  - `flux_dephasing_q0124.json`, `flux_dephasing_q3.json`
  - `flux_crosstalk_main.json`,  `flux_crosstalk_q3.json`
  - `flux_probe_summary.json`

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

from phase1.analysis import _lm_fit, _param_errors_from_jac, _wrap_pi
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
    quote_specs,
    resolve_path,
    run_sweep_specs,
    setup_env,
    validate_shots,
)
from qhack_client import ConnectionLost, Device, QHackError, idle, pulse, set_flux

DEFAULT_OUTPUT_DIR = Path("results/phase2/run_01/step6_flux_probe")
VALID_SUBSTEPS = ("curve", "dephasing", "crosstalk")

GROUP_A: list[int] = [0, 1, 2, 4]
GROUP_B: list[int] = [3]

# (flux_phi, t_flux_ns)
FLUX_CURVE_POINTS: list[tuple[float, float]] = [
    (0.0, 0.0),
    (0.05, 6.0),
    (-0.05, 6.0),
    (0.12, 2.0),
]
DEPHASING_FLUX: float = 0.10
DEPHASING_IDLE_NS: float = 2000.0
CROSSTALK_FLUX: float = 0.25
CROSSTALK_IDLE_NS: float = 100.0
CROSSTALK_Q3_DRIVERS: list[int] = [1, 2, 4]


def parse_substeps(raw: str) -> list[str]:
    parts = [p.strip().lower() for p in raw.split(",") if p.strip()]
    if not parts:
        raise ValueError("At least one substep must be specified (choices: curve, dephasing, crosstalk).")
    bad = [p for p in parts if p not in VALID_SUBSTEPS]
    if bad:
        raise ValueError(f"Unknown substep(s): {bad}. Valid choices: {list(VALID_SUBSTEPS)}.")
    return [s for s in VALID_SUBSTEPS if s in parts]


def squid_freq_ghz(
    phi: float | np.ndarray,
    f_max_ghz: float,
    d_asym: float,
    alpha_ghz: float = -0.25,
    phi0: float = 0.0,
) -> float | np.ndarray:
    """Handout §3.1 asymmetric SQUID frequency model with optional flux offset `phi0`."""
    ph = np.asarray(phi, dtype=float) - float(phi0)
    c2 = np.cos(math.pi * ph) ** 2
    s2 = np.sin(math.pi * ph) ** 2
    factor = np.power(np.maximum(c2 + (float(d_asym) ** 2) * s2, 1e-18), 0.25)
    out = (float(f_max_ghz) - float(alpha_ghz)) * factor + float(alpha_ghz)
    return float(out) if np.ndim(phi) == 0 else out


def squid_df_mhz(
    phi: float | np.ndarray,
    f_zero_ghz: float,
    d_asym: float,
    alpha_ghz: float = -0.25,
    phi0: float = 0.0,
) -> float | np.ndarray:
    """Frequency shift `f(phi) - f(0)` in MHz under Handout §3.1 with optional flux offset `phi0`."""
    # Solve for f_max_ghz so that squid_freq_ghz(0.0, f_max_ghz, d_asym, alpha_ghz, phi0) == f_zero_ghz
    base0 = float(
        (math.cos(math.pi * phi0) ** 2 + (float(d_asym) ** 2) * (math.sin(math.pi * phi0) ** 2)) ** 0.25
    )
    f_max_minus_alpha = (float(f_zero_ghz) - float(alpha_ghz)) / max(base0, 1e-6)
    f_max = f_max_minus_alpha + float(alpha_ghz)
    diff_ghz = squid_freq_ghz(phi, f_max, d_asym, alpha_ghz, phi0) - float(f_zero_ghz)
    return float(diff_ghz) * 1000.0 if np.ndim(phi) == 0 else diff_ghz * 1000.0


def fit_squid_asymmetry(
    phis: Sequence[float],
    df_mhz_obs: Sequence[float],
    df_err_mhz: Sequence[float],
    f_zero_ghz: float,
    *,
    alpha_ghz: float = -0.25,
) -> dict[str, Any]:
    """Fit Handout §3.1 SQUID asymmetry `d_q` (symmetric) and optional `(d_q, phi0)` model."""
    phi_arr = np.asarray(phis, dtype=float).ravel()
    y = np.asarray(df_mhz_obs, dtype=float).ravel()
    se = np.maximum(np.asarray(df_err_mhz, dtype=float).ravel(), 0.2)
    inv_se = 1.0 / se

    # 1. Symmetric model (phi0 = 0): grid search + LM for d in [0, 1]
    d_grid = np.linspace(0.0, 0.999, 400)
    best_sse = float("inf")
    best_d0 = 0.3
    for d_c in d_grid:
        pred = squid_df_mhz(phi_arr, f_zero_ghz, float(d_c), alpha_ghz, 0.0)
        r = (pred - y) * inv_se
        sse = float(np.dot(r, r))
        if sse < best_sse:
            best_sse = sse
            best_d0 = float(d_c)

    def _sym_res_jac(p: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        d_v = float(p[0])
        pred = squid_df_mhz(phi_arr, f_zero_ghz, d_v, alpha_ghz, 0.0)
        r = (pred - y) * inv_se
        eps = 1e-5
        pred_p = squid_df_mhz(phi_arr, f_zero_ghz, min(d_v + eps, 1.0), alpha_ghz, 0.0)
        pred_m = squid_df_mhz(phi_arr, f_zero_ghz, max(d_v - eps, 0.0), alpha_ghz, 0.0)
        step = min(d_v + eps, 1.0) - max(d_v - eps, 0.0)
        deriv = (pred_p - pred_m) / max(step, 1e-9)
        J = (deriv * inv_se)[:, None]
        return r, J

    p_opt, r_opt, J_opt, _ = _lm_fit(
        _sym_res_jac,
        np.array([best_d0], dtype=float),
        np.array([0.0], dtype=float),
        np.array([1.0], dtype=float),
    )
    errs = _param_errors_from_jac(J_opt, r_opt, is_weighted=True)
    d_opt = float(p_opt[0])
    d_err = float(errs[0])
    pred_sym = squid_df_mhz(phi_arr, f_zero_ghz, d_opt, alpha_ghz, 0.0)
    sym_rmse = float(math.sqrt(np.mean((pred_sym - y) ** 2)))

    # 2. Offset model (d, phi0) to estimate any hidden flux bias phi0
    best_off_sse = float("inf")
    best_off_p0 = np.array([d_opt, 0.0], dtype=float)
    for phi0_c in np.linspace(-0.08, 0.08, 65):
        for d_c in np.linspace(0.0, 0.95, 25):
            pred = squid_df_mhz(phi_arr, f_zero_ghz, float(d_c), alpha_ghz, float(phi0_c))
            r = (pred - y) * inv_se
            sse = float(np.dot(r, r))
            if sse < best_off_sse:
                best_off_sse = sse
                best_off_p0 = np.array([float(d_c), float(phi0_c)], dtype=float)

    def _off_res_jac(p: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        d_v, ph0_v = float(p[0]), float(p[1])
        pred = squid_df_mhz(phi_arr, f_zero_ghz, d_v, alpha_ghz, ph0_v)
        r = (pred - y) * inv_se
        eps_d = 1e-5
        eps_p = 1e-5
        dd = (
            squid_df_mhz(phi_arr, f_zero_ghz, min(d_v + eps_d, 1.0), alpha_ghz, ph0_v)
            - squid_df_mhz(phi_arr, f_zero_ghz, max(d_v - eps_d, 0.0), alpha_ghz, ph0_v)
        ) / max(min(d_v + eps_d, 1.0) - max(d_v - eps_d, 0.0), 1e-9)
        dp = (
            squid_df_mhz(phi_arr, f_zero_ghz, d_v, alpha_ghz, ph0_v + eps_p)
            - squid_df_mhz(phi_arr, f_zero_ghz, d_v, alpha_ghz, ph0_v - eps_p)
        ) / (2.0 * eps_p)
        J = np.column_stack([dd, dp]) * inv_se[:, None]
        return r, J

    po_opt, ro_opt, Jo_opt, _ = _lm_fit(
        _off_res_jac,
        best_off_p0,
        np.array([0.0, -0.20], dtype=float),
        np.array([1.0, 0.20], dtype=float),
    )
    errs_o = _param_errors_from_jac(Jo_opt, ro_opt, is_weighted=True)
    pred_off = squid_df_mhz(phi_arr, f_zero_ghz, float(po_opt[0]), alpha_ghz, float(po_opt[1]))
    off_rmse = float(math.sqrt(np.mean((pred_off - y) ** 2)))

    return {
        "d_sym": d_opt,
        "d_sym_err": d_err,
        "sym_rmse_mhz": sym_rmse,
        "d_with_offset": float(po_opt[0]),
        "d_with_offset_err": float(errs_o[0]),
        "phi0_est": float(po_opt[1]),
        "phi0_err": float(errs_o[1]),
        "offset_rmse_mhz": off_rmse,
        "assumed_alpha_ghz": float(alpha_ghz),
    }


def _flux_ramsey_ops(
    qparams: dict[int, dict[str, Any]],
    group: Sequence[int],
    phi: float,
    t_flux_ns: float,
    phase2_rad: float,
) -> list[dict[str, Any]]:
    ops: list[dict[str, Any]] = [
        pulse(q, qparams[q]["pi2_amp"], qparams[q]["freq_ghz"], PULSE_NS, phase_rad=0.0)
        for q in group
    ]
    if t_flux_ns > 0.0:
        if abs(phi) > 0.0:
            ops.extend(set_flux(q, float(phi)) for q in group)
        ops.append(idle(float(t_flux_ns)))
        if abs(phi) > 0.0:
            ops.extend(set_flux(q, 0.0) for q in group)
    ops.extend(
        pulse(q, qparams[q]["pi2_amp"], qparams[q]["freq_ghz"], PULSE_NS, phase_rad=phase2_rad)
        for q in group
    )
    return ops


def build_flux_probe_plan(
    qparams: dict[int, dict[str, Any]],
    *,
    substeps: Sequence[str],
    shots: int,
) -> dict[str, Any]:
    """Build all sweep jobs for the selected flux-probe substeps."""
    jobs: list[dict[str, Any]] = []

    if "curve" in substeps:
        flux_axis = [pt[0] for pt in FLUX_CURVE_POINTS]
        for grp_name, grp in (("q0124", GROUP_A), ("q3", GROUP_B)):
            for quad, ph2 in (("x", 0.0), ("y", 0.5 * math.pi)):
                specs = []
                for phi, t_ns in FLUX_CURVE_POINTS:
                    specs.append(
                        {
                            "x": float(phi),
                            "ops": _flux_ramsey_ops(qparams, grp, phi, t_ns, ph2),
                            "measure": list(grp),
                            "point_meta": {
                                "substep": "curve",
                                "group": list(grp),
                                "quadrature": quad,
                                "flux": float(phi),
                                "t_flux_ns": float(t_ns),
                            },
                        }
                    )
                jobs.append(
                    {
                        "key": f"curve_{grp_name}_{quad}",
                        "substep": "curve",
                        "filename": f"flux_curve_{grp_name}_{quad}.json",
                        "axis_name": "fluxes",
                        "axis_values": flux_axis,
                        "specs": specs,
                        "metadata": {
                            "step": "step6_flux_probe",
                            "substep": "curve",
                            "group": list(grp),
                            "quadrature": quad,
                            "flux_time_pairs": [[p, t] for p, t in FLUX_CURVE_POINTS],
                        },
                    }
                )

    if "dephasing" in substeps:
        phase_axis = [0.0, 0.5 * math.pi]
        for grp_name, grp in (("q0124", GROUP_A), ("q3", GROUP_B)):
            specs = [
                {
                    "x": float(ph2),
                    "ops": _flux_ramsey_ops(qparams, grp, DEPHASING_FLUX, DEPHASING_IDLE_NS, ph2),
                    "measure": list(grp),
                    "point_meta": {
                        "substep": "dephasing",
                        "group": list(grp),
                        "quadrature": quad,
                        "flux": DEPHASING_FLUX,
                        "t_flux_ns": DEPHASING_IDLE_NS,
                    },
                }
                for quad, ph2 in (("x", 0.0), ("y", 0.5 * math.pi))
            ]
            jobs.append(
                {
                    "key": f"dephasing_{grp_name}",
                    "substep": "dephasing",
                    "filename": f"flux_dephasing_{grp_name}.json",
                    "axis_name": "phases_rad",
                    "axis_values": phase_axis,
                    "specs": specs,
                    "metadata": {
                        "step": "step6_flux_probe",
                        "substep": "dephasing",
                        "group": list(grp),
                        "flux": DEPHASING_FLUX,
                        "t_flux_ns": DEPHASING_IDLE_NS,
                    },
                }
            )

    if "crosstalk" in substeps:
        # Main 5 queries: flux qubit i in [0..4] with Q0/Q3 never in simultaneous superposition
        main_specs = []
        for flux_q in ALL_QUBITS:
            if flux_q == 0:
                spectators = [1, 2, 3, 4]
                measure = [0, 1, 2, 3, 4]
            elif flux_q == 3:
                spectators = [0, 1, 2, 4]
                measure = [0, 1, 2, 3, 4]
            else:
                spectators = [q for q in GROUP_A if q != flux_q]
                measure = list(GROUP_A)
            ops = [
                pulse(q, qparams[q]["pi2_amp"], qparams[q]["freq_ghz"], PULSE_NS, phase_rad=0.0)
                for q in spectators
            ]
            ops.append(set_flux(flux_q, CROSSTALK_FLUX))
            ops.append(idle(CROSSTALK_IDLE_NS))
            ops.append(set_flux(flux_q, 0.0))
            ops.extend(
                pulse(q, qparams[q]["pi2_amp"], qparams[q]["freq_ghz"], PULSE_NS, phase_rad=0.5 * math.pi)
                for q in spectators
            )
            main_specs.append(
                {
                    "x": float(flux_q),
                    "flux_qubit": flux_q,
                    "spectators": spectators,
                    "ops": ops,
                    "measure": measure,
                    "point_meta": {
                        "substep": "crosstalk",
                        "flux_qubit": flux_q,
                        "flux": CROSSTALK_FLUX,
                        "t_flux_ns": CROSSTALK_IDLE_NS,
                        "spectators": spectators,
                    },
                }
            )
        jobs.append(
            {
                "key": "crosstalk_main",
                "substep": "crosstalk",
                "filename": "flux_crosstalk_main.json",
                "axis_name": "x",
                "axis_values": [float(q) for q in ALL_QUBITS],
                "specs": main_specs,
                "metadata": {
                    "step": "step6_flux_probe",
                    "substep": "crosstalk_main",
                    "x_meaning": "flux_biased_qubit",
                    "flux": CROSSTALK_FLUX,
                    "t_flux_ns": CROSSTALK_IDLE_NS,
                },
            }
        )

        # Dedicated 3 queries for flux_q in [1, 2, 4] onto spectator Q3 (Q0 untouched in |0>)
        q3_specs = []
        for flux_q in CROSSTALK_Q3_DRIVERS:
            ops = [
                pulse(3, qparams[3]["pi2_amp"], qparams[3]["freq_ghz"], PULSE_NS, phase_rad=0.0),
                set_flux(flux_q, CROSSTALK_FLUX),
                idle(CROSSTALK_IDLE_NS),
                set_flux(flux_q, 0.0),
                pulse(3, qparams[3]["pi2_amp"], qparams[3]["freq_ghz"], PULSE_NS, phase_rad=0.5 * math.pi),
            ]
            q3_specs.append(
                {
                    "x": float(flux_q),
                    "flux_qubit": flux_q,
                    "spectators": [3],
                    "ops": ops,
                    "measure": [3],
                    "point_meta": {
                        "substep": "crosstalk_q3",
                        "flux_qubit": flux_q,
                        "flux": CROSSTALK_FLUX,
                        "t_flux_ns": CROSSTALK_IDLE_NS,
                        "spectators": [3],
                    },
                }
            )
        jobs.append(
            {
                "key": "crosstalk_q3",
                "substep": "crosstalk",
                "filename": "flux_crosstalk_q3.json",
                "axis_name": "x",
                "axis_values": [float(q) for q in CROSSTALK_Q3_DRIVERS],
                "specs": q3_specs,
                "metadata": {
                    "step": "step6_flux_probe",
                    "substep": "crosstalk_q3",
                    "x_meaning": "flux_biased_qubit",
                    "flux": CROSSTALK_FLUX,
                    "t_flux_ns": CROSSTALK_IDLE_NS,
                },
            }
        )

    return {
        "shots": int(shots),
        "substeps": list(substeps),
        "jobs": jobs,
    }


def _complex_z_and_var(p1_x: float, se_x: float, p1_y: float, se_y: float) -> tuple[complex, float, float]:
    sx = 2.0 * float(p1_x) - 1.0
    sy = 2.0 * float(p1_y) - 1.0
    ex = max(2.0 * float(se_x), 1e-3)
    ey = max(2.0 * float(se_y), 1e-3)
    Z = complex(sx, -sy)
    mag = abs(Z)
    mag_safe = max(mag, 0.08)
    var_phi = (sx * sx * ey * ey + sy * sy * ex * ex) / (mag_safe ** 4)
    return Z, mag, float(max(var_phi, 1e-6))


def analyze_flux_probe(
    results_by_key: dict[str, list[dict[str, Any]]],
    qparams: dict[int, dict[str, Any]],
    *,
    alpha_ghz: float = -0.25,
) -> dict[str, Any]:
    """Analyze SQUID flux curves, flux-dependent dephasing, and 5x5 flux crosstalk."""
    per_qubit: dict[str, dict[str, Any]] = {str(q): {"anomalies": []} for q in ALL_QUBITS}
    z_ref_by_q: dict[int, complex] = {}
    sy_ref_by_q: dict[int, float] = {}
    sy_ref_se_by_q: dict[int, float] = {}

    # --- 1. Flux Curve Analysis ---
    for grp_name, grp in (("q0124", GROUP_A), ("q3", GROUP_B)):
        kx, ky = f"curve_{grp_name}_x", f"curve_{grp_name}_y"
        if kx not in results_by_key or ky not in results_by_key:
            continue
        pts_x = results_by_key[kx]
        pts_y = results_by_key[ky]

        for q in grp:
            clf = qparams[q]["clf"]
            z_pts = []
            mag_pts = []
            var_pts = []
            sy_pts = []
            sey_pts = []
            for ptx, pty in zip(pts_x, pts_y):
                clx = pt_classify(ptx, q, clf)
                cly = pt_classify(pty, q, clf)
                Z, mag, vphi = _complex_z_and_var(clx["p1"], clx["p1_se"], cly["p1"], cly["p1_se"])
                z_pts.append(Z)
                mag_pts.append(mag)
                var_pts.append(vphi)
                sy_pts.append(2.0 * float(cly["p1"]) - 1.0)
                sey_pts.append(max(2.0 * float(cly["p1_se"]), 1e-3))

            z_ref = z_pts[0]
            var_ref = var_pts[0]
            z_ref_by_q[q] = z_ref
            sy_ref_by_q[q] = sy_pts[0]
            sy_ref_se_by_q[q] = sey_pts[0]

            phis_meas = []
            df_meas = []
            df_errs = []
            curve_rows = []
            unwrapped_012 = False
            for idx in range(1, len(FLUX_CURVE_POINTS)):
                phi, t_ns = FLUX_CURVE_POINTS[idx]
                dtheta = float(_wrap_pi(np.angle(z_pts[idx] / z_ref))) if abs(z_ref) > 1e-12 else 0.0
                point_unwrapped = False
                # At (+0.12, 2 ns), a strong negative shift (< -250 MHz) wraps past -pi into (+0.5, pi]
                if (
                    idx == 3
                    and len(df_meas) >= 2
                    and df_meas[0] < -5.0
                    and df_meas[1] < -5.0
                    and dtheta > 0.5
                ):
                    dtheta -= 2.0 * math.pi
                    point_unwrapped = True
                    unwrapped_012 = True

                dtheta_se = math.sqrt(var_pts[idx] + var_ref)
                df_mhz = (dtheta / (2.0 * math.pi * t_ns)) * 1000.0
                df_err_mhz = (dtheta_se / (2.0 * math.pi * t_ns)) * 1000.0
                phis_meas.append(phi)
                df_meas.append(df_mhz)
                df_errs.append(df_err_mhz)
                curve_rows.append(
                    {
                        "flux": phi,
                        "t_flux_ns": t_ns,
                        "dtheta_rad": round(dtheta, 4),
                        "df_mhz": round(df_mhz, 3),
                        "df_err_mhz": round(df_err_mhz, 3),
                        "visibility": round(mag_pts[idx], 4),
                        "unwrapped_past_pi": point_unwrapped,
                    }
                )

            # Check +0.05 vs -0.05 flux-offset symmetry (indices 0 and 1 in df_meas)
            asym_mhz = float(df_meas[0] - df_meas[1])
            asym_err_mhz = float(math.hypot(df_errs[0], df_errs[1]))
            asym_flag = bool(abs(asym_mhz) > max(2.0, 3.0 * asym_err_mhz))

            squid_fit = fit_squid_asymmetry(
                phis_meas,
                df_meas,
                df_errs,
                f_zero_ghz=float(qparams[q]["freq_ghz"]),
                alpha_ghz=alpha_ghz,
            )

            qe = per_qubit[str(q)]
            qe["curve"] = {
                "ref_visibility": round(mag_pts[0], 4),
                "points": curve_rows,
                "unwrapped_past_pi": unwrapped_012,
                "asymmetry_plus_minus_0p05_mhz": round(asym_mhz, 3),
                "asymmetry_err_mhz": round(asym_err_mhz, 3),
                "flux_offset_asymmetry_detected": asym_flag,
                "squid_fit": squid_fit,
            }
            if unwrapped_012:
                qe["anomalies"].append(
                    f"flux_curve_unwrapped_past_pi (phi=+0.12 unwrapped to df={df_meas[2]:.1f} MHz)"
                )
            if asym_flag:
                qe["anomalies"].append(
                    f"flux_offset_asymmetry (df(+0.05)-df(-0.05)={asym_mhz:+.2f}+-{asym_err_mhz:.2f} MHz; est phi0={squid_fit['phi0_est']:+.4f})"
                )

    # --- 2. Flux-Dependent Dephasing Analysis ---
    for grp_name, grp in (("q0124", GROUP_A), ("q3", GROUP_B)):
        kd = f"dephasing_{grp_name}"
        if kd not in results_by_key:
            continue
        pts_d = results_by_key[kd]
        if len(pts_d) < 2:
            continue
        ptx, pty = pts_d[0], pts_d[1]
        for q in grp:
            clf = qparams[q]["clf"]
            clx = pt_classify(ptx, q, clf)
            cly = pt_classify(pty, q, clf)
            _, vis_2us, _ = _complex_z_and_var(clx["p1"], clx["p1_se"], cly["p1"], cly["p1_se"])
            vis_ref = abs(z_ref_by_q[q]) if q in z_ref_by_q else 0.85
            vis_ratio = float(vis_2us / max(vis_ref, 0.2))
            t2_est_us = (
                float(-(DEPHASING_IDLE_NS / 1000.0) / math.log(min(max(vis_ratio, 1e-4), 0.9999)))
                if vis_ratio < 0.95
                else None
            )
            deph_flag = bool(vis_ratio < 0.65)
            qe = per_qubit[str(q)]
            qe["dephasing"] = {
                "flux": DEPHASING_FLUX,
                "t_flux_ns": DEPHASING_IDLE_NS,
                "vis_2us": round(vis_2us, 4),
                "vis_ref": round(vis_ref, 4),
                "vis_ratio": round(vis_ratio, 4),
                "est_t2_at_flux_us": round(t2_est_us, 3) if t2_est_us is not None else None,
                "flux_dependent_dephasing": deph_flag,
            }
            if deph_flag:
                qe["anomalies"].append(
                    f"flux_dependent_dephasing (vis_ratio={vis_ratio:.2f} in 2 us at phi={DEPHASING_FLUX:+.2f})"
                )

    # --- 3. 5x5 Flux Crosstalk Matrix Analysis ---
    crosstalk_summary: dict[str, Any] | None = None
    if "crosstalk_main" in results_by_key:
        n_q = len(ALL_QUBITS)
        delta_sy_mat: list[list[float | None]] = [[None for _ in range(n_q)] for _ in range(n_q)]
        z_mat: list[list[float | None]] = [[None for _ in range(n_q)] for _ in range(n_q)]
        est_df_mat: list[list[float | None]] = [[None for _ in range(n_q)] for _ in range(n_q)]
        flags: list[dict[str, Any]] = []

        def _record_pair(flux_q: int, spec_q: int, pt: dict[str, Any]) -> None:
            clf = qparams[spec_q]["clf"]
            cl = pt_classify(pt, spec_q, clf)
            sy = 2.0 * float(cl["p1"]) - 1.0
            se_sy = max(2.0 * float(cl["p1_se"]), 1e-3)
            sy0 = sy_ref_by_q.get(spec_q, 0.0)
            se0 = sy_ref_se_by_q.get(spec_q, 0.0)
            dsy = sy - sy0
            se_tot = math.hypot(se_sy, se0)
            z_sc = abs(dsy) / max(se_tot, 1e-3)
            amp_ref = max(abs(z_ref_by_q.get(spec_q, 0.85)), 0.35)
            # Handout §3.2: s_Y = -A * sin(2*pi*df*t) => df = -arcsin(dsy/A) / (2*pi*t)
            ratio_sin = float(np.clip(-dsy / amp_ref, -1.0, 1.0))
            est_df_mhz = (math.asin(ratio_sin) / (2.0 * math.pi * CROSSTALK_IDLE_NS)) * 1000.0

            delta_sy_mat[flux_q][spec_q] = round(dsy, 4)
            z_mat[flux_q][spec_q] = round(z_sc, 2)
            est_df_mat[flux_q][spec_q] = round(est_df_mhz, 3)

            if abs(dsy) > max(0.18, 3.0 * se_tot):
                flags.append(
                    {
                        "flux_qubit": flux_q,
                        "spectator_qubit": spec_q,
                        "query_number": pt.get("query_number"),
                        "delta_sy": round(dsy, 4),
                        "se": round(se_tot, 4),
                        "z_score": round(z_sc, 2),
                        "est_df_mhz": round(est_df_mhz, 3),
                    }
                )
                per_qubit[str(spec_q)]["anomalies"].append(
                    f"flux_crosstalk_from_Q{flux_q} (delta_sY={dsy:+.3f}, Z={z_sc:.1f}, est_df={est_df_mhz:+.2f} MHz)"
                )

        for idx, pt in enumerate(results_by_key["crosstalk_main"]):
            flux_q = int(round(float(pt.get("x", idx))))
            specs_in_pt = pt.get("point_meta", {}).get("spectators")
            if specs_in_pt is None:
                specs_in_pt = [q for q in pt["result"]["qubits"] if q != flux_q]
            for spec_q in specs_in_pt:
                _record_pair(flux_q, int(spec_q), pt)

        if "crosstalk_q3" in results_by_key:
            for idx, pt in enumerate(results_by_key["crosstalk_q3"]):
                flux_q = int(round(float(pt.get("x", CROSSTALK_Q3_DRIVERS[idx]))))
                _record_pair(flux_q, 3, pt)

        crosstalk_summary = {
            "flux_applied": CROSSTALK_FLUX,
            "t_flux_ns": CROSSTALK_IDLE_NS,
            "est_df_mhz_note": (
                f"Small-angle estimate from delta_sY; unambiguous for |df| < {250.0 / CROSSTALK_IDLE_NS:.2f} MHz "
                f"(t_flux={CROSSTALK_IDLE_NS:.0f} ns)."
            ),
            "delta_sy_matrix": delta_sy_mat,
            "z_score_matrix": z_mat,
            "est_df_mhz_matrix": est_df_mat,
            "detected_pairs": flags,
        }

    return {
        "qubits": per_qubit,
        "flux_crosstalk": crosstalk_summary,
    }


def main(argv: Sequence[str] | None = None, *, dev: Device | None = None) -> int:
    setup_env()
    ap = argparse.ArgumentParser(
        description="Phase 2 Step 6 — Flux-Ramsey SQUID curves, flux dephasing, and 5x5 flux crosstalk."
    )
    add_common_args(ap, default_output_dir=DEFAULT_OUTPUT_DIR, default_max_q=14.0, default_shots=100)
    ap.add_argument(
        "--substeps",
        type=str,
        default="curve,dephasing,crosstalk",
        help="Comma-separated substeps: any subset of curve,dephasing,crosstalk (default: all).",
    )
    ap.add_argument(
        "--alpha-ghz",
        type=float,
        default=-0.25,
        help="Assumed transmon anharmonicity in GHz for SQUID d_q fit (default: -0.25).",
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
        qparams, sources = load_calibrated_params(
            args.summary,
            zz_summary_path=args.zz_summary,
            q3_recal_path=args.q3_recal,
        )
    except FileNotFoundError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    out_dir = resolve_path(args.output_dir)
    plan = build_flux_probe_plan(qparams, substeps=substeps, shots=args.shots)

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
        f"Phase 2 Step 6 — Flux-Ramsey Probe Suite (substeps={','.join(substeps)})",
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
            f"Substeps       : {', '.join(substeps)} (Q0 & Q3 strictly separated throughout)",
        ],
    )

    proceed, exit_code = confirm_or_abort(
        device, args, quote, status_before, f"Step 6 flux probe ({','.join(substeps)})"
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

    analysis = analyze_flux_probe(results_by_key, qparams, alpha_ghz=args.alpha_ghz)

    print("\n=== Flux-Ramsey Probe Summary ===")
    for q in ALL_QUBITS:
        qe = analysis["qubits"][str(q)]
        parts = [f"Q{q}:"]
        if "curve" in qe:
            cv = qe["curve"]
            sf = cv["squid_fit"]
            pts_str = ", ".join(f"df({p['flux']:+.2f})={p['df_mhz']:+.1f}MHz" for p in cv["points"])
            parts.append(f"{pts_str} | d={sf['d_sym']:.3f}+-{sf['d_sym_err']:.3f} | asym={cv['asymmetry_plus_minus_0p05_mhz']:+.2f}MHz")
        if "dephasing" in qe:
            dp = qe["dephasing"]
            parts.append(f"vis(2us,@+0.10)={dp['vis_2us']:.2f} (ratio={dp['vis_ratio']:.2f})")
        print("  " + " | ".join(parts))
        if qe["anomalies"]:
            print(f"     Anomalies: {qe['anomalies']}")

    if analysis["flux_crosstalk"] is not None:
        fc = analysis["flux_crosstalk"]
        print(
            f"\n=== 5x5 Flux-Crosstalk Matrix delta_sY[flux_row -> spec_col] "
            f"(phi={CROSSTALK_FLUX:+.2f}, {CROSSTALK_IDLE_NS:.0f} ns, |df| < {250.0 / CROSSTALK_IDLE_NS:.2f} MHz) ==="
        )
        header = "Flux\\Spec | " + " | ".join(f"   Q{j}  " for j in ALL_QUBITS)
        print(header)
        print("-" * len(header))
        for i in ALL_QUBITS:
            cells = []
            for j in ALL_QUBITS:
                val = fc["delta_sy_matrix"][i][j]
                cells.append("   --- " if val is None else f"{val:+7.3f}")
            print(f"    Q{i}    | " + " | ".join(cells))
        if fc["detected_pairs"]:
            print(f"Detected flux crosstalk pairs: {fc['detected_pairs']}")

    summary_payload = {
        "step": "step6_flux_probe",
        "timestamp_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        "substeps": substeps,
        "spent_q": round(spent, 4),
        "shots": int(args.shots),
        "query_numbers": collect_query_numbers(*results_by_key.values()),
        "sources": sources,
        **analysis,
    }
    sum_path = out_dir / "flux_probe_summary.json"
    save_json_atomic(sum_path, sanitize_for_json(summary_payload))
    print(f"Saved flux probe summary to {sum_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
