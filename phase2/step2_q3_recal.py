"""Phase 2 Step 2 — Resonant Q3 pi/pi2-pulse recalibration at true f_3(|0>_0) (~1.09 Q, 5 queries).

In Phase 1 Step 5, Q3 was driven off-resonantly while Q0 was excited in parallel,
shifting Q3 by +20.1 MHz via Q0-Q3 ZZ coupling. This script recalibrates Q3 in
isolation (Q0 untouched in |0>) at its true resonant frequency f_3(|0>_0) from
`q0_q3_zz_summary.json` using 3 fine amplitudes (0.90, 1.00, 1.10 x init_pi_amp)
plus error-amplified 3*pi and 5*pi pulse trains (5 queries total, measure=[3]).

Outputs (under `--output-dir`, default `results/phase2/run_01/step2_q3_recal/`):
  - `q3_rabi_refined.json`   (dashboard-compatible sweep with `amplitudes` = k * amp)
  - `q3_recal_summary.json`  (fitted `pi_amp`, `pi2_amp`, `pi_amp_err`, `freq_ghz`)

Always supports `--dry-run` / `--dry` (0 Q) and `--resume`.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import sys
from pathlib import Path
from typing import Any, Sequence

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from phase1.analysis import fit_refined_rabi
from phase1.storage import save_json_atomic, sanitize_for_json
from phase2.common import (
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
    quote_specs,
    resolve_path,
    run_sweep_specs,
    setup_env,
    validate_shots,
)
from qhack_client import ConnectionLost, Device, QHackError, pulse

DEFAULT_OUTPUT_DIR = Path("results/phase2/run_01/step2_q3_recal")
TARGET_QUBIT = 3

# (pulse_count, amplitude_multiplier_relative_to_init_pi_amp)
RECAL_SCHEDULE: list[tuple[int, float]] = [
    (1, 0.90),
    (1, 1.00),
    (1, 1.10),
    (3, 1.00),
    (5, 1.00),
]


def build_q3_recal_plan(
    qparams: dict[int, dict[str, Any]],
    *,
    shots: int,
) -> dict[str, Any]:
    """Build the 5-query isolated Q3 fine + error-amplified (3pi, 5pi) Rabi sweep."""
    q3 = qparams[TARGET_QUBIT]
    freq_ghz = float(q3["freq_ghz"])
    init_pi_amp = clamp_amp(float(q3["pi_amp"]))

    specs: list[dict[str, Any]] = []
    axis_values: list[float] = []
    for k_pulses, mult in RECAL_SCHEDULE:
        amp = clamp_amp(mult * init_pi_amp)
        eff_amp = float(k_pulses * amp)
        ops = [
            pulse(TARGET_QUBIT, amp, freq_ghz, PULSE_NS, phase_rad=0.0)
            for _ in range(k_pulses)
        ]
        specs.append(
            {
                "x": eff_amp,
                "pulse_count": k_pulses,
                "amplitude": amp,
                "multiplier": mult,
                "ops": ops,
                "measure": [TARGET_QUBIT],
                "point_meta": {
                    "qubit": TARGET_QUBIT,
                    "pulse_count": k_pulses,
                    "single_pulse_amp": amp,
                    "effective_amp": eff_amp,
                    "freq_ghz": freq_ghz,
                },
            }
        )
        axis_values.append(eff_amp)

    return {
        "shots": int(shots),
        "freq_ghz": freq_ghz,
        "init_pi_amp": init_pi_amp,
        "axis_values": axis_values,
        "specs": specs,
    }


def analyze_q3_recal(
    points: Sequence[dict[str, Any]],
    plan: dict[str, Any],
    clf: dict[str, Any],
) -> dict[str, Any]:
    """Classify Q3 IQ shots and fit refined pi/pi2 amplitudes via `fit_refined_rabi`."""
    pulse_counts: list[int] = []
    amplitudes: list[float] = []
    p1_vals: list[float] = []
    p1_ses: list[float] = []
    point_rows: list[dict[str, Any]] = []

    for sp, pt in zip(plan["specs"], points):
        cl = pt_classify(pt, TARGET_QUBIT, clf)
        k_p = int(sp["pulse_count"])
        amp = float(sp["amplitude"])
        pulse_counts.append(k_p)
        amplitudes.append(amp)
        p1_vals.append(float(cl["p1"]))
        p1_ses.append(float(cl["p1_se"]))
        point_rows.append(
            {
                "query_number": pt.get("query_number"),
                "pulse_count": k_p,
                "single_pulse_amp": round(amp, 6),
                "effective_amp": round(k_p * amp, 6),
                "p1": round(float(cl["p1"]), 4),
                "p1_se": round(float(cl["p1_se"]), 4),
                "p1_hard": round(float(cl["p1_hard"]), 4),
            }
        )

    fit = fit_refined_rabi(
        pulse_counts,
        amplitudes,
        p1_vals,
        init_pi_amp=float(plan["init_pi_amp"]),
        p1_se=p1_ses,
        anchor_zero=True,
    )
    return {
        "fit": fit,
        "points": point_rows,
    }


def main(argv: Sequence[str] | None = None, *, dev: Device | None = None) -> int:
    setup_env()
    ap = argparse.ArgumentParser(
        description="Phase 2 Step 2 — Recalibrate isolated Q3 pi/pi2-pulse amplitude at true f_3(|0>_0)."
    )
    add_common_args(ap, default_output_dir=DEFAULT_OUTPUT_DIR, default_max_q=3.0, default_shots=100)
    args = ap.parse_args(argv)

    if not validate_shots(args.shots):
        return 1

    try:
        # Load Phase 1 init_pi_amp + ZZ-corrected Q3 frequency (do not self-override init_pi_amp)
        qparams, sources = load_calibrated_params(
            args.summary,
            zz_summary_path=args.zz_summary,
            q3_recal_path=None,
        )
    except FileNotFoundError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    out_dir = resolve_path(args.output_dir)
    sweep_path = out_dir / "q3_rabi_refined.json"
    plan = build_q3_recal_plan(qparams, shots=args.shots)

    device = init_device(dev)
    if device is None:
        return 1

    status_before = device.status()
    pricing = device.pricing()

    existing_pts, remaining_specs = get_resume_split(plan["specs"], sweep_path, args.resume, shots=args.shots)
    quote = quote_specs(device, remaining_specs, args.shots)

    print_quote_banner(
        "Phase 2 Step 2 — Resonant Q3 pi/pi2 Recalibration (Isolated, Q0 in |0>)",
        quote,
        status_before,
        pricing,
        shots=args.shots,
        output_dir=out_dir,
        total_planned_queries=len(plan["specs"]),
        skipped_resume_queries=len(existing_pts),
        extra_lines=[
            f"Q3 freq source : {sources['q3_freq_source']} ({plan['freq_ghz']:.6f} GHz)",
            f"Q3 init pi_amp : {plan['init_pi_amp']:.6f} (from phase1_summary.json)",
            "Schedule       : [0.90, 1.00, 1.10] x pi_amp + error-amplified 3*pi & 5*pi",
        ],
    )

    proceed, exit_code = confirm_or_abort(
        device, args, quote, status_before, "Step 2 Q3 resonant pi/pi2 recalibration"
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
            axis_name="amplitudes",
            axis_values=plan["axis_values"],
            shots=args.shots,
            max_q=args.max_q,
            spent_so_far=spent,
            resume=args.resume,
            metadata={
                "step": "step2_q3_recal",
                "qubit": TARGET_QUBIT,
                "freq_ghz": plan["freq_ghz"],
                "init_pi_amp": plan["init_pi_amp"],
                "planned_effective_amplitudes": plan["axis_values"],
                "schedule": [[k, m] for k, m in RECAL_SCHEDULE],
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

    analysis = analyze_q3_recal(pts, plan, qparams[TARGET_QUBIT]["clf"])
    fit = analysis["fit"]

    print("\n=== Q3 Resonant Recalibration Results ===")
    print(f"Frequency      : {plan['freq_ghz']:.6f} GHz (Q0 in |0>)")
    print(f"Init pi_amp    : {plan['init_pi_amp']:.6f}")
    print(f"New pi_amp     : {fit['pi_amp']:.6f} +- {fit['pi_amp_err']:.6f}")
    print(f"New pi2_amp    : {fit['pi2_amp']:.6f}")
    print(f"Contrast / RMSE: {fit['contrast']:.4f} / {fit['rmse']:.4f}")
    for row in analysis["points"]:
        print(
            f"  k={row['pulse_count']}  amp={row['single_pulse_amp']:.5f} "
            f"(eff={row['effective_amp']:.5f}) -> P1 = {row['p1']:.3f} +- {row['p1_se']:.3f}"
        )
    if fit["anomalies"]:
        print(f"Anomalies      : {fit['anomalies']}")

    summary_payload = {
        "step": "step2_q3_recal",
        "timestamp_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        "qubit": TARGET_QUBIT,
        "spent_q": round(spent, 4),
        "shots": int(args.shots),
        "query_numbers": collect_query_numbers(pts),
        "sources": sources,
        "freq_ghz": plan["freq_ghz"],
        "init_pi_amp": plan["init_pi_amp"],
        "pi_amp": clamp_amp(fit["pi_amp"]),
        "pi2_amp": clamp_amp(fit["pi2_amp"]),
        "pi_amp_err": float(fit["pi_amp_err"]),
        "points": analysis["points"],
        "fit": fit,
    }
    sum_path = out_dir / "q3_recal_summary.json"
    save_json_atomic(sum_path, sanitize_for_json(summary_payload))
    print(f"Saved Q3 recalibration summary to {sum_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
