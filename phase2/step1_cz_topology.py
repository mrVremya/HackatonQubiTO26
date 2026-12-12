"""Phase 2 Step 1 — Complete 5-qubit CZ coupling graph discovery in 10 queries (~5.8 Q).

Partitions all C(5,2) = 10 unordered qubit pairs into 5 edge-disjoint matchings
of 2 pairs each (K_5 edge coloring):
  M0: (0, 1) & (2, 3)
  M1: (0, 2) & (1, 4)
  M2: (0, 3) & (2, 4)
  M3: (0, 4) & (1, 3)
  M4: (1, 2) & (3, 4)

For each matching [(a1, b1), (a2, b2)], runs 2 experiments (100 shots, measure=[0..4]):
  - ctrl=|0>: pi/2(b1), pi/2(b2) -> cz(a1,b1), cz(a2,b2) -> pi/2(b1), pi/2(b2)
  - ctrl=|1>: pi(a1), pi(a2), pi/2(b1), pi/2(b2) -> cz(a1,b1), cz(a2,b2) -> pi/2(b1), pi/2(b2)

On a coupled pair, CZ imparts a conditional pi phase that flips target b between
|0> and |1>, producing a large |P1(ctrl=1) - P1(ctrl=0)| contrast. On an uncoupled
pair, CZ is just free evolution, so contrast stays near 0.

Always supports `--dry-run` / `--dry` (0 Q).
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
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

from phase1.analysis import project_iq
from phase1.storage import make_sweep_point, save_json_atomic, save_sweep, sanitize_for_json
from qhack_client import ConnectionLost, Device, QHackError, cz, pulse

ALL_QUBITS = [0, 1, 2, 3, 4]
PULSE_NS = 40.0

# Complete edge-disjoint partition of all 10 pairs in K_5
K5_MATCHINGS: list[list[tuple[int, int]]] = [
    [(0, 1), (2, 3)],
    [(0, 2), (1, 4)],
    [(0, 3), (2, 4)],
    [(0, 4), (1, 3)],
    [(1, 2), (3, 4)],
]


def _load_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def _qubit_gate_params(
    summary: dict[str, Any],
    zz_override: dict[str, Any] | None = None,
) -> dict[int, dict[str, Any]]:
    params: dict[int, dict[str, Any]] = {}
    for q in ALL_QUBITS:
        qd = summary["qubits"][str(q)]
        freq = float(qd["freq_ghz"])
        pi_amp = min(max(float(qd["pi_amp"]), 0.005), 1.0)
        pi2_amp = min(max(float(qd["pi2_amp"]), 0.005), 1.0)
        if q == 3 and zz_override and "fit_q0_0" in zz_override:
            freq = float(zz_override["fit_q0_0"]["freq_ghz"])
        params[q] = {
            "freq_ghz": freq,
            "pi_amp": pi_amp,
            "pi2_amp": pi2_amp,
            "clf": qd["iq_classifier"],
        }
    return params


def build_cz_topology_plan(
    summary: dict[str, Any],
    *,
    shots: int,
    zz_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    qparams = _qubit_gate_params(summary, zz_override=zz_override)
    specs_ctrl0: list[dict[str, Any]] = []
    specs_ctrl1: list[dict[str, Any]] = []

    for m_idx, pairs in enumerate(K5_MATCHINGS):
        for ctrl_state, bucket in ((0, specs_ctrl0), (1, specs_ctrl1)):
            ops: list[dict[str, Any]] = []
            # 1. Prepare control qubits in |1> if ctrl_state == 1
            if ctrl_state == 1:
                for a, _ in pairs:
                    ops.append(pulse(a, qparams[a]["pi_amp"], qparams[a]["freq_ghz"], PULSE_NS, phase_rad=0.0))
            # 2. Put target qubits in |+>
            for _, b in pairs:
                ops.append(pulse(b, qparams[b]["pi2_amp"], qparams[b]["freq_ghz"], PULSE_NS, phase_rad=0.0))
            # 3. Apply CZ on both disjoint pairs
            for a, b in pairs:
                ops.append(cz(a, b))
            # 4. Second pi/2 on target qubits (maps conditional pi phase to |0> <-> |1> flip)
            for _, b in pairs:
                ops.append(pulse(b, qparams[b]["pi2_amp"], qparams[b]["freq_ghz"], PULSE_NS, phase_rad=0.0))

            bucket.append(
                {
                    "x": float(m_idx),
                    "matching_index": m_idx,
                    "pairs": pairs,
                    "ctrl_state": ctrl_state,
                    "ops": ops,
                    "measure": list(ALL_QUBITS),
                }
            )

    return {
        "shots": int(shots),
        "matchings": K5_MATCHINGS,
        "qparams": qparams,
        "specs_ctrl0": specs_ctrl0,
        "specs_ctrl1": specs_ctrl1,
    }


def _quote_plan(dev: Device, plan: dict[str, Any]) -> dict[str, Any]:
    total_q = 0.0
    total_s: float | None = 0.0
    max_s = 0.0
    all_specs = plan["specs_ctrl0"] + plan["specs_ctrl1"]
    for sp in all_specs:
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
        "n_queries": len(all_specs),
        "total_q": total_q,
        "total_seconds": total_s,
        "max_single_seconds": max_s,
    }


def _pt_p1(pt: dict[str, Any], q: int, clf: dict[str, Any]) -> float:
    idx = pt["result"]["qubits"].index(q)
    z = np.asarray(pt["result"]["i"][idx], dtype=float) + 1j * np.asarray(
        pt["result"]["q"][idx], dtype=float
    )
    return float(np.mean(project_iq(z, clf)))


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Phase 2 Step 1 — Discover all coupled CZ pairs in 10 queries.")
    ap.add_argument(
        "--summary",
        type=Path,
        default=Path("results/phase1/run_01/phase1_summary.json"),
        help="Path to Phase 1 summary JSON.",
    )
    ap.add_argument(
        "--zz-summary",
        type=Path,
        default=Path("results/phase1/run_01/q0_q3_zz/q0_q3_zz_summary.json"),
        help="Optional (Q0,Q3) ZZ summary JSON to use exact Q3 frequency if present.",
    )
    ap.add_argument(
        "--output-dir",
        type=Path,
        default=Path("results/phase2/run_01/step1_cz_topology"),
        help="Output directory for dashboard sweeps and topology summary.",
    )
    ap.add_argument("--shots", type=int, default=100, help="Shots per query (>= 100, default: 100).")
    ap.add_argument("--max-q", type=float, default=10.0, help="Hard Q guard (default: 10.0).")
    ap.add_argument("--threshold", type=float, default=0.35, help="Coupled-pair |delta P1| threshold (default: 0.35).")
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
    summary = _load_json(summary_path)

    zz_path = args.zz_summary if args.zz_summary.is_absolute() else (REPO_ROOT / args.zz_summary)
    zz_override = _load_json(zz_path) if zz_path.exists() else None

    out_dir = args.output_dir if args.output_dir.is_absolute() else (REPO_ROOT / args.output_dir)

    if not os.environ.get("QHACK_URL") or not os.environ.get("QHACK_API_KEY"):
        print("Error: set QHACK_URL and QHACK_API_KEY (or configure .env) first.", file=sys.stderr)
        return 1

    dev = Device()
    status_before = dev.status()
    pricing = dev.pricing()
    q_before = float(status_before["query_cost_total"])
    q0_const = float(pricing.get("q0", 600.0))
    cap = float(status_before.get("query_cost_cap", 5000.0))

    plan = build_cz_topology_plan(summary, shots=args.shots, zz_override=zz_override)
    quote = _quote_plan(dev, plan)
    q_proj = q_before + quote["total_q"]
    eff_now = 1.0 / (1.0 + q_before / q0_const)
    eff_proj = 1.0 / (1.0 + q_proj / q0_const)
    time_str = f"{quote['total_seconds']:.2f} s" if quote["total_seconds"] is not None else "N/A"

    print("=" * 78)
    print("Phase 2 Step 1 — Full 5-Qubit CZ Topology (K_5 Edge-Coloring) Quote")
    print("=" * 78)
    print(f"Q3 freq source : {'q0_q3_zz_summary.json' if zz_override else 'phase1_summary.json'}")
    print(f"Queries        : {quote['n_queries']} (5 matchings x 2 control states), measure = [0..4], shots = {args.shots}")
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
            ans = input(f"Proceed with 10-query CZ topology discovery ({quote['total_q']:.4f} Q)? [y/N] ").strip().lower()
        except EOFError:
            ans = ""
        if ans not in ("y", "yes"):
            print("Aborted — nothing spent.")
            return 0

    out_dir.mkdir(parents=True, exist_ok=True)
    spent = 0.0
    pts_c0: list[dict[str, Any]] = []
    pts_c1: list[dict[str, Any]] = []
    axis_vals = [float(i) for i in range(len(K5_MATCHINGS))]

    try:
        for label, specs, pts, fname in (
            ("ctrl_0", plan["specs_ctrl0"], pts_c0, "cz_ctrl0.json"),
            ("ctrl_1", plan["specs_ctrl1"], pts_c1, "cz_ctrl1.json"),
        ):
            path = out_dir / fname
            for sp in specs:
                c = float(dev.quote(sp["ops"], measure=sp["measure"], shots=args.shots))
                if spent + c > args.max_q + 1e-9:
                    raise RuntimeError(f"Budget guard reached ({spent + c:.4f} > {args.max_q:.2f} Q)")
                res = dev.run(sp["ops"], measure=sp["measure"], shots=args.shots)
                spent += float(res.cost or 0.0)
                pts.append(
                    make_sweep_point(
                        sp["x"],
                        res,
                        sp["ops"],
                        point_meta={"control_state": label, "pairs": [list(p) for p in sp["pairs"]]},
                    )
                )
                save_sweep(
                    path,
                    "x",
                    axis_vals,
                    pts,
                    metadata={"control_state": label, "matchings": [[list(p) for p in m] for m in K5_MATCHINGS]},
                )
    except ConnectionLost as exc:
        print(f"\n[CONNECTION LOST] {exc}\nPartial data saved in {out_dir}. Do NOT blindly retry.", file=sys.stderr)
        return 3
    except QHackError as exc:
        print(f"\n[SERVER ERROR HTTP {exc.status}] {exc.detail}", file=sys.stderr)
        return 1

    # Analyze all 10 pairs
    pair_rows: list[dict[str, Any]] = []
    coupled_pairs: list[list[int]] = []
    qparams = plan["qparams"]

    print("\n=== CZ Coupling Graph Discovery Results ===")
    print(f"{'Pair':>7} | {'P1_b(c=0)':>9} | {'P1_b(c=1)':>9} | {'|delta P1|':>10} | {'P1_a(c=1)':>9} | {'Status'}")
    print("-" * 70)
    for m_idx, pairs in enumerate(K5_MATCHINGS):
        pt0 = pts_c0[m_idx]
        pt1 = pts_c1[m_idx]
        for a, b in pairs:
            pb0 = _pt_p1(pt0, b, qparams[b]["clf"])
            pb1 = _pt_p1(pt1, b, qparams[b]["clf"])
            pa1 = _pt_p1(pt1, a, qparams[a]["clf"])
            delta = abs(pb1 - pb0)
            is_coupled = delta >= args.threshold
            if is_coupled:
                coupled_pairs.append([min(a, b), max(a, b)])
            status = "COUPLED" if is_coupled else "uncoupled"
            print(f"({a}, {b}) | {pb0:9.3f} | {pb1:9.3f} | {delta:10.3f} | {pa1:9.3f} | {status}")
            pair_rows.append(
                {
                    "pair": [a, b],
                    "matching_index": m_idx,
                    "query_ctrl0": pt0["query_number"],
                    "query_ctrl1": pt1["query_number"],
                    "p1_target_ctrl0": round(pb0, 4),
                    "p1_target_ctrl1": round(pb1, 4),
                    "delta_p1": round(delta, 4),
                    "p1_control_ctrl1": round(pa1, 4),
                    "coupled": is_coupled,
                }
            )

    coupled_pairs.sort()
    print(f"\nDetected coupled_pairs: {coupled_pairs}")

    out_summary = {
        "timestamp_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        "spent_q": round(spent, 4),
        "threshold": args.threshold,
        "coupled_pairs": coupled_pairs,
        "pairs": pair_rows,
    }
    sum_path = out_dir / "cz_topology_summary.json"
    save_json_atomic(sum_path, sanitize_for_json(out_summary))
    print(f"Saved topology summary to {sum_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
