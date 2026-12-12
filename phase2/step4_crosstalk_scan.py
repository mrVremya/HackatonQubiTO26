"""Phase 2 Step 4 — 5x5 Single-Qubit Drive/Readout Crosstalk & |2> Leakage Scan (~2.08 Q, 5 queries).

Drives one qubit i in [0, 1, 2, 3, 4] at a time with its resonant 40 ns pi-pulse
and reads out ALL 5 qubits in parallel (`measure=[0,1,2,3,4]`, `shots=100`).

Analysis produces:
  1. 5x5 excited-state crosstalk matrix P1[driven=i, measured=j] (diagonal tests isolated
     pi-pulse fidelity, including Q0's ~80% ceiling; off-diagonal detects excitation crosstalk).
  2. 5x5 2D IQ shift Z-score matrix |mean_IQ(j | driven=i) - c0[j]| / (sigma[j] / sqrt(N)),
     catching readout crosstalk or orthogonal IQ shifts invisible to the |0>-|1> axis.
  3. Driven-qubit IQ cloud elongation and 3.5-sigma radial outlier fraction (shots far from
     BOTH c0 and c1) to flag possible |2> leakage.

Outputs (under `--output-dir`, default `results/phase2/run_01/step4_crosstalk/`):
  - `crosstalk_scan.json`    (dashboard-compatible sweep with `x` = driven qubit 0..4)
  - `crosstalk_summary.json`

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

from phase1.analysis import _cloud_elongation, _isotropic_sigma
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
from qhack_client import ConnectionLost, Device, QHackError, pulse

DEFAULT_OUTPUT_DIR = Path("results/phase2/run_01/step4_crosstalk")


def build_crosstalk_plan(
    qparams: dict[int, dict[str, Any]],
    *,
    shots: int,
) -> dict[str, Any]:
    """Build the 5-query single-qubit isolated pi-pulse scan measuring all 5 qubits."""
    specs: list[dict[str, Any]] = []
    axis_values: list[float] = []
    for q in ALL_QUBITS:
        qp = qparams[q]
        ops = [pulse(q, qp["pi_amp"], qp["freq_ghz"], PULSE_NS, phase_rad=0.0)]
        specs.append(
            {
                "x": float(q),
                "driven_qubit": q,
                "ops": ops,
                "measure": list(ALL_QUBITS),
                "point_meta": {
                    "driven_qubit": q,
                    "pi_amp": qp["pi_amp"],
                    "freq_ghz": qp["freq_ghz"],
                },
            }
        )
        axis_values.append(float(q))

    return {
        "shots": int(shots),
        "axis_values": axis_values,
        "specs": specs,
    }


def analyze_crosstalk(
    points: Sequence[dict[str, Any]],
    qparams: dict[int, dict[str, Any]],
) -> dict[str, Any]:
    """Build 5x5 P1 and 2D IQ Z-score crosstalk matrices plus driven-qubit leakage diagnostics."""
    n_q = len(ALL_QUBITS)
    p1_matrix = [[0.0 for _ in range(n_q)] for _ in range(n_q)]
    p1_se_matrix = [[0.0 for _ in range(n_q)] for _ in range(n_q)]
    iq_shift_z_matrix = [[0.0 for _ in range(n_q)] for _ in range(n_q)]
    iq_shift_dist_matrix = [[0.0 for _ in range(n_q)] for _ in range(n_q)]

    driven_diagnostics: dict[str, dict[str, Any]] = {}
    off_diagonal_flags: list[dict[str, Any]] = []
    anomalies: list[str] = []

    for i, pt in enumerate(points):
        for j in ALL_QUBITS:
            clf = qparams[j]["clf"]
            z = pt_iq(pt, j)
            cl = pt_classify(pt, j, clf)
            n_shots = max(len(z), 1)

            p1 = float(cl["p1"])
            p1_se = float(cl["p1_se"])
            p1_matrix[i][j] = round(p1, 4)
            p1_se_matrix[i][j] = round(p1_se, 4)

            c0 = complex(float(clf["c0_i"]), float(clf["c0_q"]))
            c1 = complex(float(clf["c1_i"]), float(clf["c1_q"]))
            sigma = float(clf.get("sigma", clf.get("sigma0", 0.35)))
            sigma0 = float(clf.get("sigma0", sigma))
            mean_z = complex(np.mean(z))
            dist_c0 = float(abs(mean_z - c0))
            se_iq = max(sigma / math.sqrt(n_shots), 1e-9)
            z_score = float(dist_c0 / se_iq)

            iq_shift_dist_matrix[i][j] = round(dist_c0, 5)
            iq_shift_z_matrix[i][j] = round(z_score, 3)

            if i == j:
                elong = float(_cloud_elongation(z))
                sig_driven, _, _ = _isotropic_sigma(z)
                dist_to_c0 = np.abs(z - c0)
                dist_to_c1 = np.abs(z - c1)
                thresh = 3.5 * max(sigma, 1e-9)
                outliers = (dist_to_c0 > thresh) & (dist_to_c1 > thresh)
                outlier_frac = float(np.mean(outliers))
                outlier_count = int(np.sum(outliers))
                sig_ratio = float(sig_driven / max(sigma0, 1e-9))

                q_flags: list[str] = []
                if p1 < 0.88:
                    q_flags.append(f"isolated_pi_fidelity_ceiling (P1={p1:.3f} < 0.88)")
                if outlier_frac > 0.03:
                    q_flags.append(
                        f"radial_iq_outliers_possible_leakage ({outlier_count}/{n_shots} = {outlier_frac:.3f} beyond 3.5*sigma)"
                    )
                if elong > 1.65:
                    q_flags.append(f"driven_cloud_elongated ({elong:.2f}): possible partial flip or |2> leakage")

                driven_diagnostics[str(i)] = {
                    "query_number": pt.get("query_number"),
                    "isolated_p1": round(p1, 4),
                    "isolated_p1_se": round(p1_se, 4),
                    "isolated_p1_hard": round(float(cl["p1_hard"]), 4),
                    "mean_iq": [round(float(mean_z.real), 5), round(float(mean_z.imag), 5)],
                    "elongation": round(elong, 3),
                    "sigma_driven": round(sig_driven, 5),
                    "sigma_ratio_vs_ground": round(sig_ratio, 3),
                    "outlier_count_3p5sigma": outlier_count,
                    "outlier_fraction_3p5sigma": round(outlier_frac, 4),
                    "flags": q_flags,
                }
                for fl in q_flags:
                    anomalies.append(f"Q{i}: {fl}")
            else:
                exc_flag = bool(abs(p1) > max(0.08, 3.0 * p1_se))
                iq_flag = bool(z_score > 4.0)
                if exc_flag or iq_flag:
                    entry = {
                        "driven_qubit": i,
                        "measured_qubit": j,
                        "query_number": pt.get("query_number"),
                        "p1": round(p1, 4),
                        "p1_se": round(p1_se, 4),
                        "iq_shift_z": round(z_score, 3),
                        "excitation_crosstalk": exc_flag,
                        "iq_readout_crosstalk": iq_flag,
                    }
                    off_diagonal_flags.append(entry)
                    anomalies.append(
                        f"Crosstalk Q{i}->Q{j}: P1={p1:.3f}+-{p1_se:.3f}, IQ_Z={z_score:.2f}"
                    )

    return {
        "p1_matrix": p1_matrix,
        "p1_se_matrix": p1_se_matrix,
        "iq_shift_z_matrix": iq_shift_z_matrix,
        "iq_shift_dist_matrix": iq_shift_dist_matrix,
        "driven_diagnostics": driven_diagnostics,
        "off_diagonal_flags": off_diagonal_flags,
        "anomalies": anomalies,
    }


def main(argv: Sequence[str] | None = None, *, dev: Device | None = None) -> int:
    setup_env()
    ap = argparse.ArgumentParser(
        description="Phase 2 Step 4 — 5x5 single-qubit drive/readout crosstalk & |2> leakage scan."
    )
    add_common_args(ap, default_output_dir=DEFAULT_OUTPUT_DIR, default_max_q=4.0, default_shots=100)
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
    sweep_path = out_dir / "crosstalk_scan.json"
    plan = build_crosstalk_plan(qparams, shots=args.shots)

    device = init_device(dev)
    if device is None:
        return 1

    status_before = device.status()
    pricing = device.pricing()

    existing_pts, remaining_specs = get_resume_split(plan["specs"], sweep_path, args.resume, shots=args.shots)
    quote = quote_specs(device, remaining_specs, args.shots)

    print_quote_banner(
        "Phase 2 Step 4 — 5x5 Drive/Readout Crosstalk & Leakage Scan",
        quote,
        status_before,
        pricing,
        shots=args.shots,
        output_dir=out_dir,
        total_planned_queries=len(plan["specs"]),
        skipped_resume_queries=len(existing_pts),
        extra_lines=[
            f"Q3 freq source : {sources['q3_freq_source']} ({qparams[3]['freq_ghz']:.6f} GHz)",
            f"Q3 amp source  : {sources['q3_amp_source']} (pi_amp={qparams[3]['pi_amp']:.5f})",
            "Protocol       : Drive Q_i alone with resonant 40 ns pi-pulse, measure [0,1,2,3,4]",
        ],
    )

    proceed, exit_code = confirm_or_abort(
        device, args, quote, status_before, "Step 4 5x5 crosstalk scan"
    )
    if not proceed:
        return exit_code

    out_dir.mkdir(parents=True, exist_ok=True)
    spent = 0.0
    try:
        pts, spent = run_sweep_specs(
            device,
            plan["specs"],
            sweep_path=sweep_path,
            axis_name="x",
            axis_values=plan["axis_values"],
            shots=args.shots,
            max_q=args.max_q,
            spent_so_far=spent,
            resume=args.resume,
            metadata={
                "step": "step4_crosstalk_scan",
                "x_meaning": "driven_qubit_index",
                "qubits": list(ALL_QUBITS),
            },
        )
    except ConnectionLost as exc:
        print(f"\n[CONNECTION LOST] {exc}\nPartial data saved in {out_dir}. Do NOT blindly retry.", file=sys.stderr)
        return 3
    except RuntimeError as exc:
        print(f"\n[BUDGET GUARD] {exc}", file=sys.stderr)
        return 2
    except QHackError as exc:
        print(f"\n[SERVER ERROR HTTP {exc.status}] {exc.detail}", file=sys.stderr)
        return 1

    analysis = analyze_crosstalk(pts, qparams)

    print("\n=== 5x5 Excited-State Crosstalk Matrix P1[driven=row, measured=col] ===")
    header = "Drv\\Meas | " + " | ".join(f"   Q{j}  " for j in ALL_QUBITS)
    print(header)
    print("-" * len(header))
    for i in ALL_QUBITS:
        row_str = " | ".join(f"{analysis['p1_matrix'][i][j]:7.3f}" for j in ALL_QUBITS)
        print(f"   Q{i}    | {row_str}")

    print("\n=== 5x5 2D IQ Shift Z-Score Matrix |mean_IQ(j|driven=i) - c0[j]| / (sigma/sqrt(N)) ===")
    print(header)
    print("-" * len(header))
    for i in ALL_QUBITS:
        row_str = " | ".join(f"{analysis['iq_shift_z_matrix'][i][j]:7.2f}" for j in ALL_QUBITS)
        print(f"   Q{i}    | {row_str}")

    print("\n=== Driven-Qubit Isolated Fidelity & |2> Leakage Diagnostics ===")
    for q in ALL_QUBITS:
        d = analysis["driven_diagnostics"][str(q)]
        print(
            f"  Q{q}: P1={d['isolated_p1']:.3f}+-{d['isolated_p1_se']:.3f} | "
            f"elong={d['elongation']:.2f} | sig/sig0={d['sigma_ratio_vs_ground']:.2f} | "
            f"outliers(>3.5sig)={d['outlier_count_3p5sigma']} ({d['outlier_fraction_3p5sigma']*100:.1f}%)"
        )
    if analysis["anomalies"]:
        print("\nDetected anomalies / flags:")
        for a in analysis["anomalies"]:
            print(f"  - {a}")

    summary_payload = {
        "step": "step4_crosstalk_scan",
        "timestamp_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        "spent_q": round(spent, 4),
        "shots": int(args.shots),
        "query_numbers": collect_query_numbers(pts),
        "sources": sources,
        **analysis,
    }
    sum_path = out_dir / "crosstalk_summary.json"
    save_json_atomic(sum_path, sanitize_for_json(summary_payload))
    print(f"Saved crosstalk summary to {sum_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
