"""Precise characterization of Q3's frequency and the (Q0, Q3) static ZZ shift.

Runs a 5-delay anti-aliased quadrature Ramsey (idle = [0, 10, 40, 180, 900] ns,
X and Y quadratures) on Q3 under two conditions:
  1. Q0 in |0>  -> exact f_3(|0>_0)  (gives true q3.freq_ghz to ~10-50 kHz)
  2. Q0 in |1>  -> exact f_3(|1>_0)  (gives exact static ZZ rate zeta_03 = f_3(|1>) - f_3(|0>))

Measures [0, 3] (100 shots/query) so Q0's state is verified on every shot and
costs only ~5.5 Q total. Saves dashboard-compatible sweep JSONs and a discovery-
ready summary into `results/phase1/run_01/q0_q3_zz/`.

Always supports `--dry-run` / `--dry` (0 Q).
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import math
import os
import sys
from pathlib import Path
from typing import Any, Sequence

import numpy as np

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

try:
    from dotenv import load_dotenv

    load_dotenv(REPO_ROOT / ".env")
except ImportError:
    pass

if not os.environ.get("SSL_CERT_FILE"):
    try:
        import certifi

        os.environ["SSL_CERT_FILE"] = certifi.where()
    except ImportError:
        pass

from phase1.analysis import fit_quadrature_ramsey, project_iq
from phase1.storage import make_sweep_point, save_json_atomic, save_sweep, sanitize_for_json
from qhack_client import ConnectionLost, Device, QHackError, idle, pulse

CTRL_Q = 0
TARGET_Q = 3
PULSE_NS = 40.0
IDLE_DELAYS_NS = [0.0, 10.0, 40.0, 180.0, 900.0]


def _load_summary(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def build_zz_ramsey_plan(summary: dict[str, Any], *, shots: int) -> dict[str, Any]:
    """Build 20-query (5 delays x X/Y x Q0 in {|0>, |1>}) quadrature Ramsey plan."""
    q0 = summary["qubits"][str(CTRL_Q)]
    q3 = summary["qubits"][str(TARGET_Q)]

    f0 = float(q0["freq_ghz"])
    pi0 = min(max(float(q0["pi_amp"]), 0.005), 1.0)
    # Drive Q3 at 5.33 GHz (its approx_freq_ghz, well within ±50 MHz Nyquist of both |0> and |1> branches)
    f3_drive = float(q3["approx_freq_ghz"])
    pi2_3 = min(max(float(q3["pi_amp_coarse"]) * 0.5, 0.005), 1.0)

    measure = [CTRL_Q, TARGET_Q]
    branches: dict[str, dict[str, list[dict[str, Any]]]] = {}

    for ctrl_state in (0, 1):
        xs: list[dict[str, Any]] = []
        ys: list[dict[str, Any]] = []
        for t_ns in IDLE_DELAYS_NS:
            for phase2, bucket in ((0.0, xs), (math.pi / 2, ys)):
                ops: list[dict[str, Any]] = []
                if ctrl_state == 1:
                    ops.append(pulse(CTRL_Q, pi0, f0, PULSE_NS, phase_rad=0.0))
                ops.append(pulse(TARGET_Q, pi2_3, f3_drive, PULSE_NS, phase_rad=0.0))
                if t_ns > 0.0:
                    ops.append(idle(float(t_ns)))
                ops.append(pulse(TARGET_Q, pi2_3, f3_drive, PULSE_NS, phase_rad=phase2))
                bucket.append({"x": float(t_ns), "ops": ops, "measure": measure})
        branches[f"q0_{ctrl_state}"] = {"x": xs, "y": ys}

    return {
        "shots": int(shots),
        "idle_ns": list(IDLE_DELAYS_NS),
        "f0_ghz": f0,
        "pi0_amp": pi0,
        "f3_drive_ghz": f3_drive,
        "pi2_3_amp": pi2_3,
        "clf_q0": q0["iq_classifier"],
        "clf_q3": q3["iq_classifier"],
        "branches": branches,
    }


def _quote_plan(dev: Device, plan: dict[str, Any]) -> dict[str, Any]:
    total_q = 0.0
    total_s: float | None = 0.0
    max_s = 0.0
    n_queries = 0
    for br in plan["branches"].values():
        for sp in br["x"] + br["y"]:
            n_queries += 1
            c = float(dev.quote(sp["ops"], measure=sp["measure"], shots=plan["shots"]))
            sec = dev.quote_time(sp["ops"], measure=sp["measure"], shots=plan["shots"])
            total_q += c
            if sec is None:
                total_s = None
            else:
                sf = float(sec)
                max_s = max(max_s, sf)
                if total_s is not None:
                    total_s += sf
    return {
        "n_queries": n_queries,
        "total_q": total_q,
        "total_seconds": total_s,
        "max_single_seconds": max_s,
    }


def _extract_branch_p1(
    pts_x: Sequence[dict[str, Any]],
    pts_y: Sequence[dict[str, Any]],
    clf_q0: dict[str, Any],
    clf_q3: dict[str, Any],
) -> tuple[np.ndarray, np.ndarray, float]:
    p1_x: list[float] = []
    p1_y: list[float] = []
    q0_pops: list[float] = []
    for px_pt, py_pt in zip(pts_x, pts_y):
        for pt, dest in ((px_pt, p1_x), (py_pt, p1_y)):
            i3 = pt["result"]["qubits"].index(TARGET_Q)
            z3 = np.asarray(pt["result"]["i"][i3], dtype=float) + 1j * np.asarray(
                pt["result"]["q"][i3], dtype=float
            )
            dest.append(float(np.mean(project_iq(z3, clf_q3))))

            i0 = pt["result"]["qubits"].index(CTRL_Q)
            z0 = np.asarray(pt["result"]["i"][i0], dtype=float) + 1j * np.asarray(
                pt["result"]["q"][i0], dtype=float
            )
            q0_pops.append(float(np.mean(project_iq(z0, clf_q0))))
    return np.asarray(p1_x, dtype=float), np.asarray(p1_y, dtype=float), float(np.mean(q0_pops))


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Quantify Q3 frequency and (Q0, Q3) static ZZ shift.")
    ap.add_argument(
        "--summary",
        type=Path,
        default=Path("results/phase1/run_01/phase1_summary.json"),
        help="Path to Phase 1 summary JSON.",
    )
    ap.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Output directory (default: <summary_dir>/q0_q3_zz).",
    )
    ap.add_argument("--shots", type=int, default=100, help="Shots per query (>= 100, default: 100).")
    ap.add_argument("--max-q", type=float, default=10.0, help="Hard Q guard (default: 10.0).")
    ap.add_argument("--dry-run", "--dry", dest="dry_run", action="store_true", help="Quote only (0 Q).")
    ap.add_argument("--yes", "-y", action="store_true", help="Skip [y/N] confirmation prompt.")
    args = ap.parse_args(argv)

    if args.shots < 100 or args.shots > 2000:
        print("Error: --shots must be in [100, 2000].", file=sys.stderr)
        return 1

    summary_path = args.summary if args.summary.is_absolute() else (REPO_ROOT / args.summary)
    if not summary_path.exists():
        print(f"Error: summary file not found: {summary_path}", file=sys.stderr)
        return 1
    summary = _load_summary(summary_path)

    out_dir = (
        (args.output_dir if args.output_dir.is_absolute() else REPO_ROOT / args.output_dir)
        if args.output_dir is not None
        else (summary_path.parent / "q0_q3_zz")
    )

    if not os.environ.get("QHACK_URL") or not os.environ.get("QHACK_API_KEY"):
        print("Error: set QHACK_URL and QHACK_API_KEY (or configure .env) first.", file=sys.stderr)
        return 1

    dev = Device()
    status_before = dev.status()
    pricing = dev.pricing()
    q_before = float(status_before["query_cost_total"])
    q0_const = float(pricing.get("q0", 600.0))
    cap = float(status_before.get("query_cost_cap", 5000.0))

    plan = build_zz_ramsey_plan(summary, shots=args.shots)
    quote = _quote_plan(dev, plan)
    q_proj = q_before + quote["total_q"]
    eff_now = 1.0 / (1.0 + q_before / q0_const)
    eff_proj = 1.0 / (1.0 + q_proj / q0_const)
    time_str = f"{quote['total_seconds']:.2f} s" if quote["total_seconds"] is not None else "N/A"

    print("=" * 78)
    print("(Q0, Q3) Static ZZ Shift & Exact Q3 Frequency — Quote & Safety Plan")
    print("=" * 78)
    print(f"Delays (ns)    : {plan['idle_ns']}  (X + Y, Q0 in |0> and Q0 in |1>)")
    print(f"Queries        : {quote['n_queries']}, measure = [0, 3], shots = {args.shots}")
    print(f"Estimated cost : {quote['total_q']:.4f} Q  (Q: {q_before:.4f} -> {q_proj:.4f})")
    print(f"Efficiency     : {eff_now * 100:.4f}% -> {eff_proj * 100:.4f}%")
    print(f"Est. sim time  : {time_str}  (max single query: {quote['max_single_seconds']:.2f} s < 120 s)")
    print(f"Output dir     : {out_dir}")
    print("=" * 78)

    if args.dry_run:
        q_after = float(dev.status()["query_cost_total"])
        print(f"Dry-run check  : Q before = {q_before:.4f} | Q after = {q_after:.4f} | delta Q = {q_after - q_before:.4f} (FREE OK)")
        return 0

    if quote["total_q"] > args.max_q or q_proj > cap or quote["max_single_seconds"] >= 120.0:
        print("Aborting: plan exceeds --max-q, server cap, or 120 s simulation limit.", file=sys.stderr)
        return 2

    if not args.yes:
        try:
            ans = input(f"Proceed with (Q0, Q3) ZZ characterization ({quote['total_q']:.4f} Q)? [y/N] ").strip().lower()
        except EOFError:
            ans = ""
        if ans not in ("y", "yes"):
            print("Aborted — nothing spent.")
            return 0

    out_dir.mkdir(parents=True, exist_ok=True)
    spent = 0.0
    saved_pts: dict[str, dict[str, list[dict[str, Any]]]] = {
        "q0_0": {"x": [], "y": []},
        "q0_1": {"x": [], "y": []},
    }
    evidence_qnums: list[int] = []

    try:
        for bkey in ("q0_0", "q0_1"):
            for qlabel in ("x", "y"):
                path = out_dir / f"q3_ramsey_{bkey}_{qlabel}.json"
                pts = saved_pts[bkey][qlabel]
                for sp in plan["branches"][bkey][qlabel]:
                    c = float(dev.quote(sp["ops"], measure=sp["measure"], shots=args.shots))
                    if spent + c > args.max_q + 1e-9:
                        raise RuntimeError(f"Budget guard reached ({spent + c:.4f} > {args.max_q:.2f} Q)")
                    res = dev.run(sp["ops"], measure=sp["measure"], shots=args.shots)
                    spent += float(res.cost or 0.0)
                    if res.query_number is not None:
                        evidence_qnums.append(int(res.query_number))
                    pts.append(
                        make_sweep_point(
                            sp["x"],
                            res,
                            sp["ops"],
                            point_meta={"branch": bkey, "quadrature": qlabel},
                        )
                    )
                    save_sweep(
                        path,
                        "durations_ns",
                        plan["idle_ns"],
                        pts,
                        metadata={
                            "branch": bkey,
                            "quadrature": qlabel,
                            "f3_drive_ghz": plan["f3_drive_ghz"],
                            "shots": args.shots,
                        },
                    )
    except ConnectionLost as exc:
        print(f"\n[CONNECTION LOST] {exc}\nPartial data saved in {out_dir}. Do NOT blindly retry.", file=sys.stderr)
        return 3
    except QHackError as exc:
        print(f"\n[SERVER ERROR HTTP {exc.status}] {exc.detail}", file=sys.stderr)
        return 1

    # Fit both branches using the verified quadrature Ramsey fitter
    idle_arr = np.asarray(plan["idle_ns"], dtype=float)
    p1x_0, p1y_0, q0_pop_0 = _extract_branch_p1(
        saved_pts["q0_0"]["x"], saved_pts["q0_0"]["y"], plan["clf_q0"], plan["clf_q3"]
    )
    p1x_1, p1y_1, q0_pop_1 = _extract_branch_p1(
        saved_pts["q0_1"]["x"], saved_pts["q0_1"]["y"], plan["clf_q0"], plan["clf_q3"]
    )

    fit_0 = fit_quadrature_ramsey(idle_arr, p1x_0, p1y_0, plan["f3_drive_ghz"], shots=args.shots)
    fit_1 = fit_quadrature_ramsey(idle_arr, p1x_1, p1y_1, plan["f3_drive_ghz"], shots=args.shots)

    zz_mhz = (fit_1["freq_ghz"] - fit_0["freq_ghz"]) * 1000.0
    zz_err_mhz = math.hypot(fit_1["freq_err_ghz"], fit_0["freq_err_ghz"]) * 1000.0

    print("\n=== (Q0, Q3) Characterization Results ===")
    print(f"Q0=|0> (mean P1_0={q0_pop_0:.3f}) -> f_3(|0>) = {fit_0['freq_ghz']:.6f} +/- {fit_0['freq_err_ghz']:.6f} GHz  (rmse={fit_0['rmse']:.3f})")
    print(f"Q0=|1> (mean P1_0={q0_pop_1:.3f}) -> f_3(|1>) = {fit_1['freq_ghz']:.6f} +/- {fit_1['freq_err_ghz']:.6f} GHz  (rmse={fit_1['rmse']:.3f})")
    print(f"Static ZZ shift zeta_03      = {zz_mhz:+.4f} +/- {zz_err_mhz:.4f} MHz")
    print(f"Evidence query numbers       : {evidence_qnums}")

    out_summary = {
        "timestamp_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        "spent_q": round(spent, 4),
        "evidence_query_numbers": evidence_qnums,
        "q0_mean_p1_when_0": round(q0_pop_0, 4),
        "q0_mean_p1_when_1": round(q0_pop_1, 4),
        "fit_q0_0": fit_0,
        "fit_q0_1": fit_1,
        "zz_shift_mhz": round(zz_mhz, 5),
        "zz_shift_err_mhz": round(zz_err_mhz, 5),
        "discovery_draft": {
            "q3.freq_ghz": {"value": fit_0["freq_ghz"], "uncertainty": fit_0["freq_err_ghz"]},
            "effect_q0_q3_zz": {
                "qubits": [0, 3],
                "type": "frequency_shift",
                "parameters": {
                    "zz_shift_mhz": {"value": round(zz_mhz, 5), "uncertainty": round(max(zz_err_mhz, 0.05), 5)}
                },
                "evidence": evidence_qnums,
            },
        },
    }
    sum_path = out_dir / "q0_q3_zz_summary.json"
    save_json_atomic(sum_path, sanitize_for_json(out_summary))
    print(f"Saved summary to {sum_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
