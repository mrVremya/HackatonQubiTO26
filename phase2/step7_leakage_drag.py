"""Phase 2 Step 7 — 1->2 Anharmonicity Spectroscopy & DRAG Leakage Optimization (~8.01 Q total).

Supports `--substeps ef,drag` (default: both), keeping Q0 and Q3 strictly separated in
BOTH substeps (Group A = [0,1,2,4], Group B = [3]) to prevent Q0-Q3 +20.1 MHz ZZ cross-talk:
  - `ef`   (14 queries, ~4.75 Q): Prepares |1>, then applies a 40 ns 1->2 probe pulse
            at amp = pi_amp / sqrt(2) across detunings [-150, -185, -220, -255, -290,
            -325, -360] MHz below f_01 in Group A (`ef_spectroscopy_q0124.json`, 7 queries)
            and Group B (`ef_spectroscopy_q3.json`, 7 queries). Detects the |2> IQ cluster
            c2[q] and estimates anharmonicity alpha_q (MHz).
  - `drag` (8 queries, ~3.26 Q): Error-amplified 3*pi DRAG sweep in Group A
            ([-2.0, -1.0, 0.0, +1.0, +2.0] ns, 5 queries) and Group B ([-1.5, 0.0, +1.5] ns,
            3 queries). Selects optimal DRAG using 2D Gaussian-ball |1> fidelity
            `p1_2d = mean(|z - c1| < 2.5 * sigma)` (with `min(|mean_z - c1|)` tie-breaker)
            so collinear |2> leakage beyond |1> is penalized rather than rewarded.

Outputs (under `--output-dir`, default `results/phase2/run_01/step7_leakage_drag/`):
  - `ef_spectroscopy_q0124.json`, `ef_spectroscopy_q3.json`
  - `drag_sweep_q0124.json`, `drag_sweep_q3.json`
  - `leakage_drag_summary.json`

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

from phase1.storage import save_json_atomic, sanitize_for_json
from phase2.common import (
    ALL_QUBITS,
    PULSE_NS,
    add_common_args,
    clamp_amp,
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
from qhack_client import ConnectionLost, Device, QHackError, pulse

DEFAULT_OUTPUT_DIR = Path("results/phase2/run_01/step7_leakage_drag")
VALID_SUBSTEPS = ("ef", "drag")

GROUP_A: list[int] = [0, 1, 2, 4]
GROUP_B: list[int] = [3]

EF_DETUNINGS_MHZ: list[float] = [-150.0, -185.0, -220.0, -255.0, -290.0, -325.0, -360.0]
EF_DETUNINGS_GHZ: list[float] = [d / 1000.0 for d in EF_DETUNINGS_MHZ]

DRAG_GRID_Q0124: list[float] = [-2.0, -1.0, 0.0, 1.0, 2.0]
DRAG_GRID_Q3: list[float] = [-1.5, 0.0, 1.5]


def parse_substeps(raw: str) -> list[str]:
    parts = [p.strip().lower() for p in raw.split(",") if p.strip()]
    if not parts:
        raise ValueError("At least one substep must be specified (choices: ef, drag).")
    bad = [p for p in parts if p not in VALID_SUBSTEPS]
    if bad:
        raise ValueError(f"Unknown substep(s): {bad}. Valid choices: {list(VALID_SUBSTEPS)}.")
    return [s for s in VALID_SUBSTEPS if s in parts]


def build_leakage_drag_plan(
    qparams: dict[int, dict[str, Any]],
    *,
    substeps: Sequence[str],
    shots: int,
) -> dict[str, Any]:
    """Build all sweep jobs for `ef` (1->2 spectroscopy) and `drag` (3*pi DRAG optimization)."""
    jobs: list[dict[str, Any]] = []

    if "ef" in substeps:
        for grp_name, grp in (("q0124", GROUP_A), ("q3", GROUP_B)):
            ef_specs: list[dict[str, Any]] = []
            for df_mhz, df_ghz in zip(EF_DETUNINGS_MHZ, EF_DETUNINGS_GHZ):
                ops: list[dict[str, Any]] = [
                    pulse(q, qparams[q]["pi_amp"], qparams[q]["freq_ghz"], PULSE_NS, phase_rad=0.0)
                    for q in grp
                ]
                for q in grp:
                    amp_ef = clamp_amp(qparams[q]["pi_amp"] / math.sqrt(2.0))
                    f_ef = float(qparams[q]["freq_ghz"]) + float(df_ghz)
                    ops.append(pulse(q, amp_ef, f_ef, PULSE_NS, phase_rad=0.0))
                ef_specs.append(
                    {
                        "x": float(df_ghz),
                        "detuning_mhz": float(df_mhz),
                        "ops": ops,
                        "measure": list(grp),
                        "point_meta": {
                            "substep": "ef",
                            "group": list(grp),
                            "detuning_mhz": float(df_mhz),
                            "detuning_ghz": float(df_ghz),
                        },
                    }
                )
            jobs.append(
                {
                    "key": f"ef_{grp_name}",
                    "substep": "ef",
                    "filename": f"ef_spectroscopy_{grp_name}.json",
                    "axis_name": "frequencies_ghz",
                    "axis_values": list(EF_DETUNINGS_GHZ),
                    "specs": ef_specs,
                    "metadata": {
                        "step": "step7_leakage_drag",
                        "substep": f"ef_{grp_name}",
                        "group": list(grp),
                        "x_meaning": "ef_detuning_below_f01_ghz",
                        "detunings_mhz": list(EF_DETUNINGS_MHZ),
                    },
                }
            )

    if "drag" in substeps:
        for grp_name, grp, grid in (
            ("q0124", GROUP_A, DRAG_GRID_Q0124),
            ("q3", GROUP_B, DRAG_GRID_Q3),
        ):
            drag_specs: list[dict[str, Any]] = []
            for drag_ns in grid:
                ops = []
                for q in grp:
                    qp = qparams[q]
                    for _ in range(3):
                        ops.append(
                            pulse(
                                q,
                                qp["pi_amp"],
                                qp["freq_ghz"],
                                PULSE_NS,
                                phase_rad=0.0,
                                drag=float(drag_ns),
                            )
                        )
                drag_specs.append(
                    {
                        "x": float(drag_ns),
                        "drag_ns": float(drag_ns),
                        "ops": ops,
                        "measure": list(grp),
                        "point_meta": {
                            "substep": "drag",
                            "group": list(grp),
                            "pulse_count": 3,
                            "drag_ns": float(drag_ns),
                        },
                    }
                )
            jobs.append(
                {
                    "key": f"drag_{grp_name}",
                    "substep": "drag",
                    "filename": f"drag_sweep_{grp_name}.json",
                    "axis_name": "x",
                    "axis_values": list(grid),
                    "specs": drag_specs,
                    "metadata": {
                        "step": "step7_leakage_drag",
                        "substep": f"drag_{grp_name}",
                        "group": list(grp),
                        "x_meaning": "drag_coefficient_ns",
                        "pulse_count": 3,
                    },
                }
            )

    return {
        "shots": int(shots),
        "substeps": list(substeps),
        "jobs": jobs,
    }


def _quadratic_peak_interp(x_vals: Sequence[float], y_vals: Sequence[float], idx_max: int) -> float:
    """3-point parabolic vertex refinement around an interior maximum."""
    x_arr = np.asarray(x_vals, dtype=float)
    y_arr = np.asarray(y_vals, dtype=float)
    best_x = float(x_arr[idx_max])
    if 0 < idx_max < len(x_arr) - 1:
        xs = x_arr[idx_max - 1 : idx_max + 2]
        ys = y_arr[idx_max - 1 : idx_max + 2]
        if len(np.unique(xs)) == 3:
            dx = xs - xs[1]
            coeffs = np.polyfit(dx, ys, 2)
            a_q, b_q = float(coeffs[0]), float(coeffs[1])
            if a_q < -1e-12:
                xv = float(xs[1] - b_q / (2.0 * a_q))
                if min(float(xs[0]), float(xs[2])) <= xv <= max(float(xs[0]), float(xs[2])):
                    best_x = xv
    return best_x


def analyze_leakage_drag(
    results_by_key: dict[str, list[dict[str, Any]]],
    qparams: dict[int, dict[str, Any]],
) -> dict[str, Any]:
    """Analyze 1->2 anharmonicity spectroscopy and 3*pi DRAG optimization sweeps."""
    per_qubit: dict[str, dict[str, Any]] = {str(q): {"anomalies": []} for q in ALL_QUBITS}

    # --- 1. 1->2 Anharmonicity Spectroscopy (Q0/Q3-isolated groups) ---
    for grp_name, grp in (("q0124", GROUP_A), ("q3", GROUP_B)):
        ke = f"ef_{grp_name}"
        if ke not in results_by_key:
            continue
        pts_ef = results_by_key[ke]
        for q in grp:
            clf = qparams[q]["clf"]
            c0 = complex(float(clf["c0_i"]), float(clf["c0_q"]))
            c1 = complex(float(clf["c1_i"]), float(clf["c1_q"]))
            sigma = float(clf.get("sigma", clf.get("sigma0", 0.35)))

            mean_iqs = []
            d_c1 = []
            d_c0 = []
            n_shots = 100
            for pt in pts_ef:
                z = pt_iq(pt, q)
                n_shots = max(len(z), 1)
                mz = complex(np.mean(z))
                mean_iqs.append(mz)
                d_c1.append(float(abs(mz - c1)))
                d_c0.append(float(abs(mz - c0)))

            # Off-resonance baseline is the median IQ cloud across the 7 detunings
            base_iq = complex(
                float(np.median([z.real for z in mean_iqs])),
                float(np.median([z.imag for z in mean_iqs])),
            )
            d_base = [float(abs(mz - base_iq)) for mz in mean_iqs]
            idx_max = int(np.argmax(d_base))
            peak_dist = float(d_base[idx_max])
            se_iq = max(sigma / math.sqrt(n_shots), 1e-9)
            peak_snr = float(peak_dist / se_iq)
            detected = bool(peak_snr > 4.0)

            alpha_mhz = _quadratic_peak_interp(EF_DETUNINGS_MHZ, d_base, idx_max)
            c2_peak = mean_iqs[idx_max]
            dist_c2_to_c0 = float(abs(c2_peak - c0))
            dist_c2_to_c1 = float(abs(c2_peak - c1))
            distinct_third_cluster = bool(
                detected and dist_c2_to_c0 > 1.5 * sigma and dist_c2_to_c1 > 1.5 * sigma
            )

            qe = per_qubit[str(q)]
            qe["ef_spectroscopy"] = {
                "detunings_mhz": list(EF_DETUNINGS_MHZ),
                "dist_from_c1": [round(v, 5) for v in d_c1],
                "dist_from_baseline": [round(v, 5) for v in d_base],
                "peak_index": idx_max,
                "peak_detuning_mhz": float(EF_DETUNINGS_MHZ[idx_max]),
                "anharmonicity_mhz": round(alpha_mhz, 2) if detected else None,
                "peak_snr": round(peak_snr, 2),
                "ef_transition_detected": detected,
                "c2_iq": [round(float(c2_peak.real), 5), round(float(c2_peak.imag), 5)],
                "dist_c2_to_c0": round(dist_c2_to_c0, 5),
                "dist_c2_to_c1": round(dist_c2_to_c1, 5),
                "distinct_c2_cluster": distinct_third_cluster,
            }
            if detected and abs(alpha_mhz) < 190.0:
                qe["anomalies"].append(f"small_anharmonicity (alpha={alpha_mhz:.1f} MHz -> higher leakage risk)")

    # --- 2. DRAG Sweep (3*pi, 2D leakage-aware selection) ---
    for grp_name, grp, grid in (
        ("q0124", GROUP_A, DRAG_GRID_Q0124),
        ("q3", GROUP_B, DRAG_GRID_Q3),
    ):
        kd = f"drag_{grp_name}"
        if kd not in results_by_key:
            continue
        pts_d = results_by_key[kd]
        for q in grp:
            clf = qparams[q]["clf"]
            c0 = complex(float(clf["c0_i"]), float(clf["c0_q"]))
            c1 = complex(float(clf["c1_i"]), float(clf["c1_q"]))
            sigma = float(clf.get("sigma", clf.get("sigma0", 0.35)))
            ball_r = 2.5 * max(sigma, 1e-9)
            thresh = 3.5 * max(sigma, 1e-9)

            p1_2d_list = []
            p1_2d_se_list = []
            p1_proj_list = []
            p1_proj_se_list = []
            dist_c1_list = []
            outlier_list = []
            for pt in pts_d:
                z = pt_iq(pt, q)
                n_s = max(len(z), 1)
                cl = pt_classify(pt, q, clf)
                p1_2d = float(np.mean(np.abs(z - c1) < ball_r))
                p1_2d_se = math.sqrt(max(p1_2d * (1.0 - p1_2d), 1.0 / (4.0 * n_s)) / n_s)
                p1_2d_list.append(p1_2d)
                p1_2d_se_list.append(p1_2d_se)
                p1_proj_list.append(float(cl["p1"]))
                p1_proj_se_list.append(float(cl["p1_se"]))
                dist_c1_list.append(float(abs(complex(np.mean(z)) - c1)))
                outliers = (np.abs(z - c0) > thresh) & (np.abs(z - c1) > thresh)
                outlier_list.append(float(np.mean(outliers)))

            # Maximize 2D |1>-ball fidelity, breaking ties with smallest 2D distance to c1
            idx_best = max(
                range(len(grid)),
                key=lambda k: (round(p1_2d_list[k], 6), -dist_c1_list[k]),
            )
            best_drag_grid = float(grid[idx_best])
            best_drag_interp = _quadratic_peak_interp(grid, p1_2d_list, idx_best)

            zero_idx = grid.index(0.0) if 0.0 in grid else len(grid) // 2
            p1_2d_zero = float(p1_2d_list[zero_idx])
            se_2d_zero = float(p1_2d_se_list[zero_idx])
            p1_2d_best = float(p1_2d_list[idx_best])
            se_2d_best = float(p1_2d_se_list[idx_best])
            improvement = p1_2d_best - p1_2d_zero
            imp_se = math.hypot(se_2d_best, se_2d_zero)
            improves = bool(improvement > max(0.05, 2.0 * imp_se))

            qe = per_qubit[str(q)]
            qe["drag"] = {
                "drag_grid_ns": list(grid),
                "selection_metric": "p1_2d_ball (|z - c1| < 2.5*sigma, tie-breaker min dist_from_c1)",
                "p1_2d": [round(v, 4) for v in p1_2d_list],
                "p1_2d_se": [round(v, 4) for v in p1_2d_se_list],
                "p1_proj": [round(v, 4) for v in p1_proj_list],
                "p1_proj_se": [round(v, 4) for v in p1_proj_se_list],
                "dist_from_c1": [round(v, 5) for v in dist_c1_list],
                "outlier_fraction_3p5sigma": [round(v, 4) for v in outlier_list],
                "p1_2d_at_zero_drag": round(p1_2d_zero, 4),
                "best_drag_grid_ns": best_drag_grid,
                "best_drag_ns": round(best_drag_interp, 3),
                "best_p1_2d": round(p1_2d_best, 4),
                "best_p1_proj": round(float(p1_proj_list[idx_best]), 4),
                "improvement_vs_zero": round(improvement, 4),
                "drag_improves_fidelity": improves,
            }
            if improves:
                qe["anomalies"].append(
                    f"drag_improves_3pi_fidelity (drag={best_drag_interp:+.2f} ns, delta_P1_2D={improvement:+.3f})"
                )

    return per_qubit


def main(argv: Sequence[str] | None = None, *, dev: Device | None = None) -> int:
    setup_env()
    ap = argparse.ArgumentParser(
        description="Phase 2 Step 7 — 1->2 anharmonicity spectroscopy and Q0/Q3-separated 3*pi DRAG sweep."
    )
    add_common_args(ap, default_output_dir=DEFAULT_OUTPUT_DIR, default_max_q=12.0, default_shots=100)
    ap.add_argument(
        "--substeps",
        type=str,
        default="ef,drag",
        help="Comma-separated substeps: any subset of ef,drag (default: ef,drag).",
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
    plan = build_leakage_drag_plan(qparams, substeps=substeps, shots=args.shots)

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
        f"Phase 2 Step 7 — Anharmonicity (1->2) & DRAG Leakage Suite (substeps={','.join(substeps)})",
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
            f"Substeps       : {', '.join(substeps)} (Q0 & Q3 strictly separated in BOTH ef & DRAG)",
        ],
    )

    proceed, exit_code = confirm_or_abort(
        device, args, quote, status_before, f"Step 7 leakage/DRAG ({','.join(substeps)})"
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

    per_qubit = analyze_leakage_drag(results_by_key, qparams)

    print("\n=== 1->2 Anharmonicity & DRAG Optimization Summary ===")
    for q in ALL_QUBITS:
        qe = per_qubit[str(q)]
        parts = [f"Q{q}:"]
        if "ef_spectroscopy" in qe:
            ef = qe["ef_spectroscopy"]
            a_str = f"{ef['anharmonicity_mhz']:.1f} MHz" if ef["anharmonicity_mhz"] is not None else "not detected"
            parts.append(f"alpha={a_str} (SNR={ef['peak_snr']:.1f}, c2_distinct={ef['distinct_c2_cluster']})")
        if "drag" in qe:
            dg = qe["drag"]
            parts.append(
                f"DRAG best={dg['best_drag_ns']:+.2f} ns "
                f"(P1_2D={dg['best_p1_2d']:.3f} vs P1_2D(0)={dg['p1_2d_at_zero_drag']:.3f}, delta={dg['improvement_vs_zero']:+.3f})"
            )
        print("  " + " | ".join(parts))
        if qe["anomalies"]:
            print(f"     Anomalies: {qe['anomalies']}")

    summary_payload = {
        "step": "step7_leakage_drag",
        "timestamp_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        "substeps": substeps,
        "spent_q": round(spent, 4),
        "shots": int(args.shots),
        "query_numbers": collect_query_numbers(*results_by_key.values()),
        "sources": sources,
        "qubits": per_qubit,
    }
    sum_path = out_dir / "leakage_drag_summary.json"
    save_json_atomic(sum_path, sanitize_for_json(summary_payload))
    print(f"Saved leakage/DRAG summary to {sum_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
