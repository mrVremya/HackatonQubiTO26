"""Phase 2 Step 3 — Long-window T1, T2* Ramsey, and Hahn Echo coherence suite (~14.8 Q total).

Supports `--substeps t1,t2,echo` (default: all three), keeping Q0 and Q3 strictly
separated in ALL three substeps (Group A = [0,1,2,4], Group B = [3]) to prevent
the +20.1 MHz Q0-Q3 static ZZ shift from distorting Q3 excitation or Ramsey/Echo beating:
  - `t1`   (8 queries, ~5.54 Q): Q0/Q3-isolated T1 at idle = [0, 30, 90, 160] us
            (`t1_long_q0124.json` + `t1_long_q3.json`). Fits standalone long T1 AND
            merges Phase 1 T1 ([0, 5, 15, 35, 70] us, deduplicating t=0 via inverse-variance
            weighting) for Q0, Q1, Q2, Q4 to tighten error bars and test whether Q0/Q4's
            B ~ 0.15 offset is real steady-state excitation.
  - `t2`   (12 queries, ~6.05 Q): Long-window quadrature Ramsey at [10, 25, 55] us (X & Y)
            in Group A & Group B. Applies Rician noise-floor debiasing before fitting
            exponential and Gaussian visibility decay.
  - `echo` (6 queries, ~3.22 Q): Hahn Echo (pi/2_X -> idle(t/2) -> pi_X -> idle(t/2) -> pi/2_X)
            at total idle = [10, 25, 55] us in Group A & Group B. Uses exact
            C_echo(t) = 1 - 2*P1(t) = A * exp(-t / T2_echo) and flags
            `non_markovian_dephasing` when T2_echo > 1.5 * T2*.

Outputs (under `--output-dir`, default `results/phase2/run_01/step3_coherence_long/`):
  - `t1_long_q0124.json`, `t1_long_q3.json`
  - `t2_long_q0124_x.json`, `t2_long_q0124_y.json`, `t2_long_q3_x.json`, `t2_long_q3_y.json`
  - `echo_q0124.json`, `echo_q3.json`
  - `coherence_summary.json`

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

from phase1.analysis import _lm_fit, _param_errors_from_jac, fit_t1_decay
from phase1.storage import load_sweep, save_json_atomic, sanitize_for_json
from phase2.common import (
    ALL_QUBITS,
    DEFAULT_PHASE1_T1,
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
from qhack_client import ConnectionLost, Device, QHackError, idle, pulse

DEFAULT_OUTPUT_DIR = Path("results/phase2/run_01/step3_coherence_long")
VALID_SUBSTEPS = ("t1", "t2", "echo")

T1_LONG_IDLE_NS: list[float] = [0.0, 30000.0, 90000.0, 160000.0]
T2_LONG_IDLE_NS: list[float] = [10000.0, 25000.0, 55000.0]
ECHO_IDLE_NS: list[float] = [10000.0, 25000.0, 55000.0]

GROUP_A: list[int] = [0, 1, 2, 4]
GROUP_B: list[int] = [3]


def parse_substeps(raw: str) -> list[str]:
    """Parse and validate comma-separated substep names."""
    parts = [p.strip().lower() for p in raw.split(",") if p.strip()]
    if not parts:
        raise ValueError("At least one substep must be specified (choices: t1, t2, echo).")
    bad = [p for p in parts if p not in VALID_SUBSTEPS]
    if bad:
        raise ValueError(f"Unknown substep(s): {bad}. Valid choices: {list(VALID_SUBSTEPS)}.")
    # Preserve canonical order without duplicates
    return [s for s in VALID_SUBSTEPS if s in parts]


def fit_visibility_decay(
    idle_ns: Sequence[float],
    vis: Sequence[float],
    *,
    vis_se: Sequence[float] | None = None,
) -> dict[str, Any]:
    """Fit exponential `A * exp(-t / T2)` AND Gaussian `A * exp(-(t / T2_g)^2)` visibility decay.

    Uses pure-NumPy Levenberg-Marquardt in well-conditioned `gamma = 1 / T2_us` coordinates
    and Jacobian SVD error bars.
    """
    t_us = np.asarray(idle_ns, dtype=float).ravel() / 1000.0
    y = np.asarray(vis, dtype=float).ravel()
    n = len(t_us)
    if n != len(y) or n < 2:
        raise ValueError("idle_ns and vis must have the same length (>= 2)")

    if vis_se is not None:
        se = np.maximum(np.asarray(vis_se, dtype=float).ravel(), 1e-3)
        is_weighted = True
    else:
        se = np.full(n, 0.08, dtype=float)
        is_weighted = False
    inv_se = 1.0 / se

    # --- 1. Exponential decay: y(t) = A * exp(-gamma * t_us) ---
    gamma_min = 1.0 / 500.0  # T2 <= 500 us
    gamma_max = 1.0 / 0.5    # T2 >= 0.5 us
    t2_grid = np.geomspace(1.0, 400.0, 250)
    best_sse = float("inf")
    best_p0 = np.array([0.85, 1.0 / 30.0], dtype=float)

    for t2_c in t2_grid:
        g = np.exp(-t_us / t2_c)
        gw = g * inv_se
        yw = y * inv_se
        denom = float(np.dot(gw, gw))
        if denom < 1e-12:
            continue
        a_c = float(np.clip(np.dot(gw, yw) / denom, 0.05, 1.2))
        r_c = (a_c * g - y) * inv_se
        sse = float(np.dot(r_c, r_c))
        if sse < best_sse:
            best_sse = sse
            best_p0 = np.array([a_c, 1.0 / float(t2_c)], dtype=float)

    def _exp_res_jac(p: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        a_v, gam_v = float(p[0]), float(p[1])
        exp_t = np.exp(-gam_v * t_us)
        pred = a_v * exp_t
        r = (pred - y) * inv_se
        J = np.column_stack([exp_t, -a_v * t_us * exp_t]) * inv_se[:, None]
        return r, J

    lower = np.array([0.05, gamma_min], dtype=float)
    upper = np.array([1.25, gamma_max], dtype=float)
    p_opt, r_opt, J_opt, _ = _lm_fit(_exp_res_jac, best_p0, lower, upper)
    errs = _param_errors_from_jac(J_opt, r_opt, is_weighted=is_weighted)

    a_opt = float(p_opt[0])
    gam_opt = float(p_opt[1])
    t2_us = 1.0 / gam_opt
    t2_err_us = float(errs[1] / (gam_opt * gam_opt))
    pred_exp = a_opt * np.exp(-gam_opt * t_us)
    exp_rmse = float(math.sqrt(np.mean((pred_exp - y) ** 2)))

    # --- 2. Gaussian decay: y(t) = A_g * exp(-(gam_g * t_us)^2) ---
    best_g_sse = float("inf")
    best_pg0 = np.array([0.85, 1.0 / 30.0], dtype=float)
    for t2_c in t2_grid:
        g = np.exp(-((t_us / t2_c) ** 2))
        gw = g * inv_se
        yw = y * inv_se
        denom = float(np.dot(gw, gw))
        if denom < 1e-12:
            continue
        a_c = float(np.clip(np.dot(gw, yw) / denom, 0.05, 1.2))
        r_c = (a_c * g - y) * inv_se
        sse = float(np.dot(r_c, r_c))
        if sse < best_g_sse:
            best_g_sse = sse
            best_pg0 = np.array([a_c, 1.0 / float(t2_c)], dtype=float)

    def _gauss_res_jac(p: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        a_v, gam_v = float(p[0]), float(p[1])
        u = gam_v * t_us
        exp_g = np.exp(-(u * u))
        pred = a_v * exp_g
        r = (pred - y) * inv_se
        J = np.column_stack([exp_g, -2.0 * a_v * gam_v * (t_us * t_us) * exp_g]) * inv_se[:, None]
        return r, J

    pg_opt, _, _, _ = _lm_fit(_gauss_res_jac, best_pg0, lower, upper)
    a_g_opt, gam_g_opt = float(pg_opt[0]), float(pg_opt[1])
    t2_gauss_us = 1.0 / gam_g_opt
    pred_gauss = a_g_opt * np.exp(-((gam_g_opt * t_us) ** 2))
    gauss_rmse = float(math.sqrt(np.mean((pred_gauss - y) ** 2)))

    gaussian_preferred = bool(gauss_rmse < 0.75 * exp_rmse and exp_rmse > 0.03)
    anomalies: list[str] = []
    if gaussian_preferred:
        anomalies.append(
            f"gaussian_decay_preferred (exp_rmse={exp_rmse:.3f} vs gauss_rmse={gauss_rmse:.3f})"
        )
    if t2_us > 4.0 * max(float(np.max(t_us)), 1.0):
        anomalies.append(f"t2_exceeds_window (T2={t2_us:.1f} us > 4x max_idle={float(np.max(t_us)):.1f} us)")

    return {
        "t2_us": t2_us,
        "t2_err_us": t2_err_us,
        "amplitude": a_opt,
        "exp_rmse": exp_rmse,
        "t2_gauss_us": t2_gauss_us,
        "gauss_amplitude": a_g_opt,
        "gauss_rmse": gauss_rmse,
        "gaussian_preferred": gaussian_preferred,
        "anomalies": anomalies,
    }


def _build_t1_group_specs(
    qparams: dict[int, dict[str, Any]],
    group: Sequence[int],
) -> list[dict[str, Any]]:
    specs: list[dict[str, Any]] = []
    for t_ns in T1_LONG_IDLE_NS:
        ops: list[dict[str, Any]] = [
            pulse(q, qparams[q]["pi_amp"], qparams[q]["freq_ghz"], PULSE_NS, phase_rad=0.0)
            for q in group
        ]
        if t_ns > 0.0:
            ops.append(idle(float(t_ns)))
        specs.append(
            {
                "x": float(t_ns),
                "ops": ops,
                "measure": list(group),
                "point_meta": {"substep": "t1", "group": list(group), "idle_ns": float(t_ns)},
            }
        )
    return specs


def _merge_t1_points(
    t_list: Sequence[float],
    y_list: Sequence[float],
    se_list: Sequence[float],
) -> tuple[list[float], list[float], list[float]]:
    """Sort by delay and merge duplicate timestamps (e.g. t=0.0) via inverse-variance weighting."""
    order = np.argsort(np.asarray(t_list, dtype=float))
    t_out: list[float] = []
    y_out: list[float] = []
    se_out: list[float] = []

    i = 0
    n = len(order)
    while i < n:
        idx0 = int(order[i])
        t_ref = float(t_list[idx0])
        group_idxs = [idx0]
        j = i + 1
        while j < n and abs(float(t_list[int(order[j])]) - t_ref) <= 1e-6:
            group_idxs.append(int(order[j]))
            j += 1

        if len(group_idxs) == 1:
            t_out.append(t_ref)
            y_out.append(float(y_list[idx0]))
            se_out.append(max(float(se_list[idx0]), 1e-3))
        else:
            ws = [1.0 / (max(float(se_list[k]), 1e-3) ** 2) for k in group_idxs]
            w_sum = sum(ws)
            y_avg = sum(w * float(y_list[k]) for w, k in zip(ws, group_idxs)) / w_sum
            se_avg = 1.0 / math.sqrt(w_sum)
            t_out.append(t_ref)
            y_out.append(y_avg)
            se_out.append(max(se_avg, 1e-3))
        i = j

    return t_out, y_out, se_out


def _build_ramsey_group_specs(
    qparams: dict[int, dict[str, Any]],
    group: Sequence[int],
    phase2_rad: float,
    quad_label: str,
) -> list[dict[str, Any]]:
    specs: list[dict[str, Any]] = []
    for t_ns in T2_LONG_IDLE_NS:
        ops: list[dict[str, Any]] = [
            pulse(q, qparams[q]["pi2_amp"], qparams[q]["freq_ghz"], PULSE_NS, phase_rad=0.0)
            for q in group
        ]
        if t_ns > 0.0:
            ops.append(idle(float(t_ns)))
        ops.extend(
            pulse(q, qparams[q]["pi2_amp"], qparams[q]["freq_ghz"], PULSE_NS, phase_rad=phase2_rad)
            for q in group
        )
        specs.append(
            {
                "x": float(t_ns),
                "ops": ops,
                "measure": list(group),
                "point_meta": {
                    "substep": "t2",
                    "group": list(group),
                    "quadrature": quad_label,
                    "phase2_rad": float(phase2_rad),
                    "idle_ns": float(t_ns),
                },
            }
        )
    return specs


def _build_echo_group_specs(
    qparams: dict[int, dict[str, Any]],
    group: Sequence[int],
) -> list[dict[str, Any]]:
    """Build Hahn Echo sequence: pi/2_X -> idle(t/2) -> pi_X -> idle(t/2) -> pi/2_X."""
    specs: list[dict[str, Any]] = []
    for t_ns in ECHO_IDLE_NS:
        half_ns = 0.5 * float(t_ns)
        ops: list[dict[str, Any]] = [
            pulse(q, qparams[q]["pi2_amp"], qparams[q]["freq_ghz"], PULSE_NS, phase_rad=0.0)
            for q in group
        ]
        if half_ns > 0.0:
            ops.append(idle(half_ns))
        ops.extend(
            pulse(q, qparams[q]["pi_amp"], qparams[q]["freq_ghz"], PULSE_NS, phase_rad=0.0)
            for q in group
        )
        if half_ns > 0.0:
            ops.append(idle(half_ns))
        ops.extend(
            pulse(q, qparams[q]["pi2_amp"], qparams[q]["freq_ghz"], PULSE_NS, phase_rad=0.0)
            for q in group
        )
        specs.append(
            {
                "x": float(t_ns),
                "ops": ops,
                "measure": list(group),
                "point_meta": {
                    "substep": "echo",
                    "group": list(group),
                    "total_idle_ns": float(t_ns),
                    "half_idle_ns": half_ns,
                },
            }
        )
    return specs


def build_coherence_plan(
    qparams: dict[int, dict[str, Any]],
    *,
    substeps: Sequence[str],
    shots: int,
) -> dict[str, Any]:
    """Build all sweep jobs for the selected coherence substeps."""
    jobs: list[dict[str, Any]] = []
    if "t1" in substeps:
        for grp_name, grp in (("q0124", GROUP_A), ("q3", GROUP_B)):
            jobs.append(
                {
                    "key": f"t1_{grp_name}",
                    "substep": "t1",
                    "filename": f"t1_long_{grp_name}.json",
                    "axis_name": "durations_ns",
                    "axis_values": list(T1_LONG_IDLE_NS),
                    "specs": _build_t1_group_specs(qparams, grp),
                    "metadata": {
                        "step": "step3_coherence_long",
                        "substep": "t1",
                        "group": list(grp),
                    },
                }
            )
    if "t2" in substeps:
        for grp_name, grp in (("q0124", GROUP_A), ("q3", GROUP_B)):
            for quad_label, ph2 in (("x", 0.0), ("y", 0.5 * math.pi)):
                jobs.append(
                    {
                        "key": f"t2_{grp_name}_{quad_label}",
                        "substep": "t2",
                        "filename": f"t2_long_{grp_name}_{quad_label}.json",
                        "axis_name": "durations_ns",
                        "axis_values": list(T2_LONG_IDLE_NS),
                        "specs": _build_ramsey_group_specs(qparams, grp, ph2, quad_label),
                        "metadata": {
                            "step": "step3_coherence_long",
                            "substep": "t2",
                            "group": list(grp),
                            "quadrature": quad_label,
                        },
                    }
                )
    if "echo" in substeps:
        for grp_name, grp in (("q0124", GROUP_A), ("q3", GROUP_B)):
            jobs.append(
                {
                    "key": f"echo_{grp_name}",
                    "substep": "echo",
                    "filename": f"echo_{grp_name}.json",
                    "axis_name": "durations_ns",
                    "axis_values": list(ECHO_IDLE_NS),
                    "specs": _build_echo_group_specs(qparams, grp),
                    "metadata": {
                        "step": "step3_coherence_long",
                        "substep": "echo",
                        "group": list(grp),
                    },
                }
            )
    return {
        "shots": int(shots),
        "substeps": list(substeps),
        "jobs": jobs,
    }


def analyze_coherence(
    results_by_key: dict[str, list[dict[str, Any]]],
    qparams: dict[int, dict[str, Any]],
    *,
    phase1_t1_path: Path | None = None,
) -> dict[str, Any]:
    """Analyze T1 (long + combined Phase 1), T2* visibility, and Hahn Echo coherence."""
    per_qubit: dict[str, dict[str, Any]] = {str(q): {"anomalies": []} for q in ALL_QUBITS}

    # --- 1. T1 Analysis ---
    p1_t1_loaded: dict[str, Any] | None = None
    if phase1_t1_path is not None and phase1_t1_path.exists():
        try:
            p1_t1_loaded = load_sweep(phase1_t1_path)
        except Exception:
            p1_t1_loaded = None

    for grp_name, grp in (("q0124", GROUP_A), ("q3", GROUP_B)):
        kt = f"t1_{grp_name}"
        if kt not in results_by_key:
            continue
        pts_t1 = results_by_key[kt]
        for q in grp:
            clf = qparams[q]["clf"]
            p1_long = []
            se_long = []
            for pt in pts_t1:
                cl = pt_classify(pt, q, clf)
                p1_long.append(float(cl["p1"]))
                se_long.append(float(cl["p1_se"]))

            fit_long = fit_t1_decay(T1_LONG_IDLE_NS, p1_long, p1_se=se_long)
            q_entry = per_qubit[str(q)]
            q_entry["t1_long"] = {
                "idle_ns": list(T1_LONG_IDLE_NS),
                "p1": [round(v, 4) for v in p1_long],
                "p1_se": [round(v, 4) for v in se_long],
                "fit": fit_long,
            }

            # Combined fit with Phase 1 T1 for Q0, Q1, Q2, Q4 (deduplicating t=0.0 via inverse-variance avg)
            if q in GROUP_A and p1_t1_loaded is not None:
                t_p1 = list(p1_t1_loaded["axis_values"])
                p1_p1 = []
                se_p1 = []
                valid_p1 = True
                for item in p1_t1_loaded["raw_points"]:
                    if q not in item["result"]["qubits"]:
                        valid_p1 = False
                        break
                    cl = pt_classify(item, q, clf)
                    p1_p1.append(float(cl["p1"]))
                    se_p1.append(float(cl["p1_se"]))
                if valid_p1 and len(t_p1) == len(p1_p1):
                    t_comb, y_comb, se_comb = _merge_t1_points(
                        t_p1 + list(T1_LONG_IDLE_NS),
                        p1_p1 + p1_long,
                        se_p1 + se_long,
                    )
                    fit_comb = fit_t1_decay(t_comb, y_comb, p1_se=se_comb)
                    offset_confirmed = bool(fit_comb["offset"] > 0.10)
                    q_entry["t1_combined"] = {
                        "n_points": len(t_comb),
                        "idle_ns": t_comb,
                        "p1": [round(v, 4) for v in y_comb],
                        "p1_se": [round(v, 4) for v in se_comb],
                        "steady_state_offset_confirmed": offset_confirmed,
                        "fit": fit_comb,
                    }
                    if offset_confirmed:
                        q_entry["anomalies"].append(
                            f"steady_state_t1_offset_confirmed (B={fit_comb['offset']:.3f} up to 160 us)"
                        )
                    q_entry["t1_us"] = float(fit_comb["t1_us"])
                    q_entry["t1_err_us"] = float(fit_comb["t1_err_us"])
                    q_entry["t1_offset"] = float(fit_comb["offset"])
                else:
                    q_entry["t1_us"] = float(fit_long["t1_us"])
                    q_entry["t1_err_us"] = float(fit_long["t1_err_us"])
                    q_entry["t1_offset"] = float(fit_long["offset"])
            else:
                q_entry["t1_us"] = float(fit_long["t1_us"])
                q_entry["t1_err_us"] = float(fit_long["t1_err_us"])
                q_entry["t1_offset"] = float(fit_long["offset"])
                if fit_long["offset"] > 0.10:
                    q_entry["anomalies"].append(
                        f"elevated_t1_long_offset (B={fit_long['offset']:.3f})"
                    )

    # --- 2. T2* Long-Window Quadrature Visibility Analysis ---
    for grp_name, grp in (("q0124", GROUP_A), ("q3", GROUP_B)):
        kx, ky = f"t2_{grp_name}_x", f"t2_{grp_name}_y"
        if kx in results_by_key and ky in results_by_key:
            pts_x = results_by_key[kx]
            pts_y = results_by_key[ky]
            for q in grp:
                clf = qparams[q]["clf"]
                vis_raw_vals = []
                vis_deb_vals = []
                vis_ses = []
                sx_vals = []
                sy_vals = []
                for ptx, pty in zip(pts_x, pts_y):
                    clx = pt_classify(ptx, q, clf)
                    cly = pt_classify(pty, q, clf)
                    sx = 2.0 * float(clx["p1"]) - 1.0
                    sy = 2.0 * float(cly["p1"]) - 1.0
                    sex = 2.0 * float(clx["p1_se"])
                    sey = 2.0 * float(cly["p1_se"])
                    v_raw = math.hypot(sx, sy)
                    # Debias Rician positive noise floor: E[s_x^2 + s_y^2] = V^2 + se_x^2 + se_y^2
                    v_deb = math.sqrt(max(sx * sx + sy * sy - (sex * sex + sey * sey), 0.0))
                    se_v = (
                        math.hypot(sx * sex, sy * sey) / max(v_raw, 0.05)
                        if v_raw > 1e-6
                        else math.sqrt(0.5 * (sex * sex + sey * sey))
                    )
                    sx_vals.append(sx)
                    sy_vals.append(sy)
                    vis_raw_vals.append(v_raw)
                    vis_deb_vals.append(v_deb)
                    vis_ses.append(max(se_v, 1e-3))

                fit_t2 = fit_visibility_decay(T2_LONG_IDLE_NS, vis_deb_vals, vis_se=vis_ses)
                q_entry = per_qubit[str(q)]
                q_entry["t2_star"] = {
                    "idle_ns": list(T2_LONG_IDLE_NS),
                    "s_x": [round(v, 4) for v in sx_vals],
                    "s_y": [round(v, 4) for v in sy_vals],
                    "visibility": [round(v, 4) for v in vis_raw_vals],
                    "visibility_debiased": [round(v, 4) for v in vis_deb_vals],
                    "visibility_se": [round(v, 4) for v in vis_ses],
                    "fit": fit_t2,
                }
                q_entry["t2_star_us"] = float(fit_t2["t2_us"])
                q_entry["t2_star_err_us"] = float(fit_t2["t2_err_us"])
                q_entry["anomalies"].extend(fit_t2["anomalies"])

    # --- 3. Hahn Echo Analysis ---
    for grp_name, grp in (("q0124", GROUP_A), ("q3", GROUP_B)):
        ke = f"echo_{grp_name}"
        if ke in results_by_key:
            pts_e = results_by_key[ke]
            for q in grp:
                clf = qparams[q]["clf"]
                p1_vals = []
                c_vals = []
                c_ses = []
                for pte in pts_e:
                    cle = pt_classify(pte, q, clf)
                    p1 = float(cle["p1"])
                    # Exact Hahn Echo: Rx(pi/2) -> idle(t/2) -> Rx(pi) -> idle(t/2) -> Rx(pi/2)
                    # gives P1(t) = (1 - A*exp(-t/T2_echo)) / 2 => C_echo(t) = 1 - 2*P1(t)
                    c_echo = 1.0 - 2.0 * p1
                    c_se = max(2.0 * float(cle["p1_se"]), 1e-3)
                    p1_vals.append(p1)
                    c_vals.append(c_echo)
                    c_ses.append(c_se)

                fit_echo = fit_visibility_decay(ECHO_IDLE_NS, c_vals, vis_se=c_ses)
                q_entry = per_qubit[str(q)]
                q_entry["echo"] = {
                    "total_idle_ns": list(ECHO_IDLE_NS),
                    "p1": [round(v, 4) for v in p1_vals],
                    "c_echo": [round(v, 4) for v in c_vals],
                    "c_echo_se": [round(v, 4) for v in c_ses],
                    "fit": fit_echo,
                }
                q_entry["t2_echo_us"] = float(fit_echo["t2_us"])
                q_entry["t2_echo_err_us"] = float(fit_echo["t2_err_us"])

                if "t2_star_us" in q_entry and q_entry["t2_star_us"] > 1e-6:
                    ratio = float(fit_echo["t2_us"] / q_entry["t2_star_us"])
                    q_entry["t2_echo_over_t2_star"] = ratio
                    non_markov = bool(ratio > 1.5)
                    q_entry["non_markovian_dephasing"] = non_markov
                    if non_markov:
                        q_entry["anomalies"].append(
                            f"non_markovian_dephasing (T2_echo/T2*={ratio:.2f} > 1.5)"
                        )

    return per_qubit


def main(argv: Sequence[str] | None = None, *, dev: Device | None = None) -> int:
    setup_env()
    ap = argparse.ArgumentParser(
        description="Phase 2 Step 3 — Long-window T1, T2* (Q0/Q3-separated), and Hahn Echo coherence."
    )
    add_common_args(ap, default_output_dir=DEFAULT_OUTPUT_DIR, default_max_q=18.0, default_shots=100)
    ap.add_argument(
        "--substeps",
        type=str,
        default="t1,t2,echo",
        help="Comma-separated substeps to run: any subset of t1,t2,echo (default: t1,t2,echo).",
    )
    ap.add_argument(
        "--phase1-t1",
        type=Path,
        default=DEFAULT_PHASE1_T1,
        help="Optional Phase 1 step6_t1/t1_decay.json for combined T1 fitting on Q0,Q1,Q2,Q4.",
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
    plan = build_coherence_plan(qparams, substeps=substeps, shots=args.shots)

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
        f"Phase 2 Step 3 — Long-Window Coherence Suite (substeps={','.join(substeps)})",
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
            f"Substeps       : {', '.join(substeps)} (Q0 & Q3 strictly separated in ALL substeps)",
        ],
    )

    proceed, exit_code = confirm_or_abort(
        device, args, quote, status_before, f"Step 3 coherence ({','.join(substeps)})"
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

    phase1_t1_p = resolve_path(args.phase1_t1) if args.phase1_t1 else None
    per_qubit = analyze_coherence(results_by_key, qparams, phase1_t1_path=phase1_t1_p)

    print("\n=== Long-Window Coherence Summary ===")
    print(f"{'Q':>2} | {'T1 (us)':>16} | {'B_T1':>6} | {'T2* (us)':>16} | {'T2_echo (us)':>16} | {'Echo/T2*':>8}")
    print("-" * 78)
    for q in ALL_QUBITS:
        qe = per_qubit[str(q)]
        t1_s = f"{qe['t1_us']:.1f}+-{qe['t1_err_us']:.1f}" if "t1_us" in qe else "N/A"
        b_s = f"{qe['t1_offset']:.3f}" if "t1_offset" in qe else "N/A"
        t2_s = f"{qe['t2_star_us']:.1f}+-{qe['t2_star_err_us']:.1f}" if "t2_star_us" in qe else "N/A"
        ec_s = f"{qe['t2_echo_us']:.1f}+-{qe['t2_echo_err_us']:.1f}" if "t2_echo_us" in qe else "N/A"
        rt_s = f"{qe['t2_echo_over_t2_star']:.2f}" if "t2_echo_over_t2_star" in qe else "N/A"
        print(f"Q{q} | {t1_s:>16} | {b_s:>6} | {t2_s:>16} | {ec_s:>16} | {rt_s:>8}")
        if qe["anomalies"]:
            print(f"   Anomalies Q{q}: {qe['anomalies']}")

    summary_payload = {
        "step": "step3_coherence_long",
        "timestamp_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        "substeps": substeps,
        "spent_q": round(spent, 4),
        "shots": int(args.shots),
        "query_numbers": collect_query_numbers(*results_by_key.values()),
        "sources": sources,
        "qubits": per_qubit,
    }
    sum_path = out_dir / "coherence_summary.json"
    save_json_atomic(sum_path, sanitize_for_json(summary_payload))
    print(f"Saved coherence summary to {sum_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
