"""Targeted Q3 anomaly diagnostic experiments (zero-waste, dashboard-compatible).

Investigates Q3's Step 4 Ramsey collapse-and-revival anomaly using modular,
low-cost experiments on Q3 alone (or Q3 + 1 spectator for ZZ identification):

  --test isolate : Isolated Q3 Ramsey (X & Y) at idle=[0, 40, 200] ns (~1.30 Q).
                   Distinguishes inter-qubit ZZ coupling vs intrinsic Q3 anomaly.
  --test echo    : Isolated Q3 Hahn Echo (X & Y) at t=[40, 200] ns (~0.90 Q).
                   Distinguishes slow/quasi-static noise vs fast coherent mode/TLS.
  --test zz      : Q3 Ramsey (X & Y) at idle=40 ns with each spectator k in {0,1,2,4}
                   individually flipped to |1> (~2.25 Q). Identifies ZZ partner(s).
  --test dense   : Dense isolated Q3 Ramsey (X & Y) at [0,15,30,45,60,90,140,200] ns
                   (~3.46 Q). Resolves beating/splitting frequency directly.
  --test flux    : Isolated Q3 Ramsey (X & Y) at [0, 40, 200] ns with set_flux(3, phi)
                   (~1.30 Q). Tests if detuning Q3 escapes a fixed-frequency TLS/mode.

Always supports `--dry-run` / `--dry` (0 Q) to quote exact cost and sim time first.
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

from phase1.analysis import project_iq
from phase1.storage import make_sweep_point, save_json_atomic, save_sweep, sanitize_for_json
from qhack_client import ConnectionLost, Device, QHackError, idle, pulse, set_flux

TARGET_Q = 3
SPECTATORS = [0, 1, 2, 4]
PULSE_NS = 40.0

ISOLATE_IDLE_NS = [0.0, 40.0, 200.0]
ECHO_TOTAL_IDLE_NS = [40.0, 200.0]
DENSE_IDLE_NS = [0.0, 15.0, 30.0, 45.0, 60.0, 90.0, 140.0, 200.0]


def _load_summary(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def _q3_params(summary: dict[str, Any]) -> dict[str, Any]:
    q3 = summary["qubits"][str(TARGET_Q)]
    # Use the exact Step 4 drive frequency (approx_freq_ghz = 5.33) and Step 2 pi2_amp
    # for direct apples-to-apples comparison with Step 4's collapse at t=40 ns.
    f_step4 = float(q3["approx_freq_ghz"])
    pi2_step4 = float(q3["pi_amp_coarse"]) * 0.5
    pi_amp = float(q3.get("pi_amp") or q3["pi_amp_coarse"])
    clf = q3["iq_classifier"]
    return {
        "f_drive_ghz": f_step4,
        "pi2_amp": min(max(pi2_step4, 0.005), 1.0),
        "pi_amp": min(max(pi_amp, 0.005), 1.0),
        "clf": clf,
    }


def _ramsey_ops_q3(
    f_ghz: float,
    pi2_amp: float,
    idle_ns: float,
    phase2_rad: float,
    *,
    flux: float | None = None,
    prep_spectator: tuple[int, float, float] | None = None,
) -> list[dict[str, Any]]:
    ops: list[dict[str, Any]] = []
    if flux is not None and abs(flux) > 1e-12:
        ops.append(set_flux(TARGET_Q, float(flux)))
    if prep_spectator is not None:
        sq, sf, sapi = prep_spectator
        ops.append(pulse(sq, sapi, sf, PULSE_NS, phase_rad=0.0))
    ops.append(pulse(TARGET_Q, pi2_amp, f_ghz, PULSE_NS, phase_rad=0.0))
    if idle_ns > 0.0:
        ops.append(idle(float(idle_ns)))
    ops.append(pulse(TARGET_Q, pi2_amp, f_ghz, PULSE_NS, phase_rad=float(phase2_rad)))
    if flux is not None and abs(flux) > 1e-12:
        ops.append(set_flux(TARGET_Q, 0.0))
    return ops


def _echo_ops_q3(
    f_ghz: float,
    pi2_amp: float,
    pi_amp: float,
    total_idle_ns: float,
    phase2_rad: float,
) -> list[dict[str, Any]]:
    half_idle = 0.5 * float(total_idle_ns)
    ops: list[dict[str, Any]] = [
        pulse(TARGET_Q, pi2_amp, f_ghz, PULSE_NS, phase_rad=0.0),
    ]
    if half_idle > 0.0:
        ops.append(idle(half_idle))
    ops.append(pulse(TARGET_Q, pi_amp, f_ghz, PULSE_NS, phase_rad=0.0))
    if half_idle > 0.0:
        ops.append(idle(half_idle))
    ops.append(pulse(TARGET_Q, pi2_amp, f_ghz, PULSE_NS, phase_rad=float(phase2_rad)))
    return ops


def build_plan(
    test_name: str,
    summary: dict[str, Any],
    *,
    shots: int,
    flux_val: float,
    zz_idle_ns: float,
) -> dict[str, Any]:
    """Build deterministic X/Y query plan for the requested Q3 diagnostic test."""
    p3 = _q3_params(summary)
    f3 = p3["f_drive_ghz"]
    pi2 = p3["pi2_amp"]
    pi_a = p3["pi_amp"]

    specs_x: list[dict[str, Any]] = []
    specs_y: list[dict[str, Any]] = []

    if test_name == "isolate":
        axis_name = "durations_ns"
        axis_vals = list(ISOLATE_IDLE_NS)
        measure = [TARGET_Q]
        for t_ns in axis_vals:
            specs_x.append({"x": t_ns, "ops": _ramsey_ops_q3(f3, pi2, t_ns, 0.0), "measure": measure})
            specs_y.append({"x": t_ns, "ops": _ramsey_ops_q3(f3, pi2, t_ns, math.pi / 2), "measure": measure})
    elif test_name == "echo":
        axis_name = "durations_ns"
        axis_vals = list(ECHO_TOTAL_IDLE_NS)
        measure = [TARGET_Q]
        for t_ns in axis_vals:
            specs_x.append({"x": t_ns, "ops": _echo_ops_q3(f3, pi2, pi_a, t_ns, 0.0), "measure": measure})
            specs_y.append({"x": t_ns, "ops": _echo_ops_q3(f3, pi2, pi_a, t_ns, math.pi / 2), "measure": measure})
    elif test_name == "zz":
        axis_name = "x"
        axis_vals = [float(k) for k in SPECTATORS]
        for k in SPECTATORS:
            qk = summary["qubits"][str(k)]
            fk = float(qk["freq_ghz"])
            pik = min(max(float(qk["pi_amp"]), 0.005), 1.0)
            meas = [TARGET_Q, k]
            specs_x.append(
                {
                    "x": float(k),
                    "ops": _ramsey_ops_q3(f3, pi2, zz_idle_ns, 0.0, prep_spectator=(k, fk, pik)),
                    "measure": meas,
                }
            )
            specs_y.append(
                {
                    "x": float(k),
                    "ops": _ramsey_ops_q3(f3, pi2, zz_idle_ns, math.pi / 2, prep_spectator=(k, fk, pik)),
                    "measure": meas,
                }
            )
    elif test_name == "dense":
        axis_name = "durations_ns"
        axis_vals = list(DENSE_IDLE_NS)
        measure = [TARGET_Q]
        for t_ns in axis_vals:
            specs_x.append({"x": t_ns, "ops": _ramsey_ops_q3(f3, pi2, t_ns, 0.0), "measure": measure})
            specs_y.append({"x": t_ns, "ops": _ramsey_ops_q3(f3, pi2, t_ns, math.pi / 2), "measure": measure})
    elif test_name == "flux":
        axis_name = "durations_ns"
        axis_vals = list(ISOLATE_IDLE_NS)
        measure = [TARGET_Q]
        for t_ns in axis_vals:
            specs_x.append({"x": t_ns, "ops": _ramsey_ops_q3(f3, pi2, t_ns, 0.0, flux=flux_val), "measure": measure})
            specs_y.append(
                {"x": t_ns, "ops": _ramsey_ops_q3(f3, pi2, t_ns, math.pi / 2, flux=flux_val), "measure": measure}
            )
    else:
        raise ValueError(f"Unknown test: {test_name!r}")

    return {
        "test": test_name,
        "axis_name": axis_name,
        "axis_values": axis_vals,
        "shots": int(shots),
        "q3_params": p3,
        "flux": flux_val if test_name == "flux" else 0.0,
        "zz_idle_ns": zz_idle_ns if test_name == "zz" else None,
        "specs_x": specs_x,
        "specs_y": specs_y,
    }


def _quote_plan(dev: Device, plan: dict[str, Any]) -> dict[str, Any]:
    total_q = 0.0
    total_s: float | None = 0.0
    max_s = 0.0
    all_specs = plan["specs_x"] + plan["specs_y"]
    for sp in all_specs:
        c = float(dev.quote(sp["ops"], measure=sp["measure"], shots=plan["shots"]))
        sec = dev.quote_time(sp["ops"], measure=sp["measure"], shots=plan["shots"])
        total_q += c
        if sec is None:
            total_s = None
        else:
            sec_f = float(sec)
            max_s = max(max_s, sec_f)
            if total_s is not None:
                total_s += sec_f
    return {
        "n_queries": len(all_specs),
        "total_q": total_q,
        "total_seconds": total_s,
        "max_single_seconds": max_s,
    }


def _analyze_xy(
    plan: dict[str, Any],
    pts_x: Sequence[dict[str, Any]],
    pts_y: Sequence[dict[str, Any]],
    step4_dc_offset: float,
) -> dict[str, Any]:
    clf = plan["q3_params"]["clf"]
    rows: list[dict[str, Any]] = []
    for px_pt, py_pt in zip(pts_x, pts_y):
        x_val = float(px_pt["x"])
        q_idx_x = px_pt["result"]["qubits"].index(TARGET_Q)
        q_idx_y = py_pt["result"]["qubits"].index(TARGET_Q)
        zx = np.asarray(px_pt["result"]["i"][q_idx_x], dtype=float) + 1j * np.asarray(
            px_pt["result"]["q"][q_idx_x], dtype=float
        )
        zy = np.asarray(py_pt["result"]["i"][q_idx_y], dtype=float) + 1j * np.asarray(
            py_pt["result"]["q"][q_idx_y], dtype=float
        )
        p1_x = float(np.mean(project_iq(zx, clf)))
        p1_y = float(np.mean(project_iq(zy, clf)))
        sx = 2.0 * p1_x - 1.0
        sy = 2.0 * p1_y - 1.0
        # Raw complex phasor and DC-centered phasor (using Step 4 DC offset reference)
        z_raw = complex(sx, -sy)
        z_ac = complex(sx - step4_dc_offset, -(sy - step4_dc_offset))
        rows.append(
            {
                "x": x_val,
                "p1_x": round(p1_x, 4),
                "p1_y": round(p1_y, 4),
                "s_x": round(sx, 4),
                "s_y": round(sy, 4),
                "abs_z_raw": round(abs(z_raw), 4),
                "abs_z_ac": round(abs(z_ac), 4),
                "phase_ac_rad": round(math.atan2(z_ac.imag, z_ac.real), 4),
            }
        )

    # Estimate mean DC center across this sweep if >= 3 points
    if len(rows) >= 3:
        dc_est = 0.5 * (
            float(np.mean([r["s_x"] for r in rows])) + float(np.mean([r["s_y"] for r in rows]))
        )
    else:
        dc_est = step4_dc_offset

    for r in rows:
        z_loc = complex(r["s_x"] - dc_est, -(r["s_y"] - dc_est))
        r["abs_z_centered"] = round(abs(z_loc), 4)
        r["phase_centered_rad"] = round(math.atan2(z_loc.imag, z_loc.real), 4)

    return {"dc_estimate": round(dc_est, 4), "step4_dc_ref": round(step4_dc_offset, 4), "rows": rows}


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Targeted Q3 anomaly diagnostics (zero-waste).")
    ap.add_argument(
        "--test",
        choices=("isolate", "echo", "zz", "dense", "flux"),
        default="isolate",
        help="Which diagnostic test to run (default: isolate).",
    )
    ap.add_argument(
        "--summary",
        type=Path,
        default=Path("results/phase1/run_01/phase1_summary.json"),
        help="Path to Phase 1 summary JSON containing Q3 classifier and parameters.",
    )
    ap.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Directory for output JSONs (default: <summary_dir>/q3_diagnostics).",
    )
    ap.add_argument("--shots", type=int, default=100, help="Shots per query (>= 100, default: 100).")
    ap.add_argument("--flux", type=float, default=0.10, help="Flux bias for --test flux (default: 0.10).")
    ap.add_argument(
        "--zz-idle-ns",
        type=float,
        default=40.0,
        help="Idle delay in ns for --test zz (default: 40.0).",
    )
    ap.add_argument("--max-q", type=float, default=10.0, help="Hard Q guard for this run (default: 10.0).")
    ap.add_argument("--dry-run", "--dry", dest="dry_run", action="store_true", help="Quote only (0 Q).")
    ap.add_argument("--yes", "-y", action="store_true", help="Skip [y/N] confirmation prompt.")
    args = ap.parse_args(argv)

    if args.shots < 100 or args.shots > 2000:
        print("Error: --shots must be between 100 and 2000 (avoid <100 floor waste).", file=sys.stderr)
        return 1
    if not (-0.5 <= args.flux <= 0.5):
        print("Error: --flux must be in [-0.5, 0.5].", file=sys.stderr)
        return 1

    summary_path = args.summary if args.summary.is_absolute() else (REPO_ROOT / args.summary)
    if not summary_path.exists():
        print(f"Error: summary file not found: {summary_path}", file=sys.stderr)
        return 1
    summary = _load_summary(summary_path)

    out_dir = (
        (args.output_dir if args.output_dir.is_absolute() else REPO_ROOT / args.output_dir)
        if args.output_dir is not None
        else (summary_path.parent / "q3_diagnostics")
    )

    if not os.environ.get("QHACK_URL") or not os.environ.get("QHACK_API_KEY"):
        print("Error: set QHACK_URL and QHACK_API_KEY (or configure .env) first.", file=sys.stderr)
        return 1

    dev = Device()
    status_before = dev.status()
    pricing = dev.pricing()
    q_before = float(status_before["query_cost_total"])
    q0 = float(pricing.get("q0", 600.0))
    cap = float(status_before.get("query_cost_cap", 5000.0))

    plan = build_plan(
        args.test,
        summary,
        shots=args.shots,
        flux_val=args.flux,
        zz_idle_ns=args.zz_idle_ns,
    )
    quote = _quote_plan(dev, plan)
    q_proj = q_before + quote["total_q"]
    eff_now = 1.0 / (1.0 + q_before / q0)
    eff_proj = 1.0 / (1.0 + q_proj / q0)
    time_str = f"{quote['total_seconds']:.2f} s" if quote["total_seconds"] is not None else "N/A"

    print("=" * 76)
    print(f"Q3 Diagnostic — --test {args.test}")
    print("=" * 76)
    print(f"Q3 drive freq  : {plan['q3_params']['f_drive_ghz']:.6f} GHz  |  pi2_amp = {plan['q3_params']['pi2_amp']:.4f}")
    print(f"Queries        : {quote['n_queries']} ({len(plan['specs_x'])} X + {len(plan['specs_y'])} Y), shots = {args.shots}")
    print(f"Estimated cost : {quote['total_q']:.4f} Q  (Q: {q_before:.4f} -> {q_proj:.4f})")
    print(f"Efficiency     : {eff_now * 100:.4f}% -> {eff_proj * 100:.4f}%")
    print(f"Est. sim time  : {time_str}  (max single query: {quote['max_single_seconds']:.2f} s < 120 s)")
    print(f"Output dir     : {out_dir}")
    print("=" * 76)

    if args.dry_run:
        status_after = dev.status()
        q_after = float(status_after["query_cost_total"])
        print(f"Dry-run check  : Q before = {q_before:.4f} | Q after = {q_after:.4f} | delta Q = {q_after - q_before:.4f} (FREE OK)")
        return 0

    if quote["total_q"] > args.max_q:
        print(f"Aborting: estimated cost {quote['total_q']:.4f} Q exceeds --max-q {args.max_q:.2f} Q.", file=sys.stderr)
        return 2
    if q_proj > cap:
        print(f"Aborting: projected Q {q_proj:.2f} exceeds server cap {cap:.1f}.", file=sys.stderr)
        return 2
    if quote["max_single_seconds"] >= 120.0:
        print(f"Aborting: max single-query sim time {quote['max_single_seconds']:.2f} s >= 120 s.", file=sys.stderr)
        return 2

    if not args.yes:
        try:
            ans = input(f"Proceed with --test {args.test} ({quote['total_q']:.4f} Q)? [y/N] ").strip().lower()
        except EOFError:
            ans = ""
        if ans not in ("y", "yes"):
            print("Aborted — nothing spent.")
            return 0

    out_dir.mkdir(parents=True, exist_ok=True)
    x_path = out_dir / f"q3_{args.test}_x.json"
    y_path = out_dir / f"q3_{args.test}_y.json"
    pts_x: list[dict[str, Any]] = []
    pts_y: list[dict[str, Any]] = []
    spent = 0.0

    meta_base = {
        "test": args.test,
        "target_qubit": TARGET_Q,
        "f_drive_ghz": plan["q3_params"]["f_drive_ghz"],
        "pi2_amp": plan["q3_params"]["pi2_amp"],
        "flux": plan["flux"],
        "zz_idle_ns": plan["zz_idle_ns"],
        "shots": args.shots,
    }

    try:
        for quad_label, specs, pts, path in (
            ("X (phase=0)", plan["specs_x"], pts_x, x_path),
            ("Y (phase=pi/2)", plan["specs_y"], pts_y, y_path),
        ):
            for sp in specs:
                c = float(dev.quote(sp["ops"], measure=sp["measure"], shots=args.shots))
                if spent + c > args.max_q + 1e-9:
                    raise RuntimeError(f"Budget guard reached ({spent + c:.4f} > {args.max_q:.2f} Q)")
                res = dev.run(sp["ops"], measure=sp["measure"], shots=args.shots)
                spent += float(res.cost or 0.0)
                pts.append(make_sweep_point(sp["x"], res, sp["ops"], point_meta={"quadrature": quad_label}))
                save_sweep(
                    path,
                    plan["axis_name"],
                    plan["axis_values"],
                    pts,
                    metadata={**meta_base, "quadrature": quad_label},
                )
    except ConnectionLost as exc:
        print(f"\n[CONNECTION LOST] {exc}\nSaved completed points so far in {out_dir}. Do NOT blindly retry.", file=sys.stderr)
        return 3
    except QHackError as exc:
        print(f"\n[SERVER ERROR HTTP {exc.status}] {exc.detail}", file=sys.stderr)
        return 1

    step4_dc = float(summary["qubits"][str(TARGET_Q)]["ramsey_fit"]["offset_dc"])
    analysis = _analyze_xy(plan, pts_x, pts_y, step4_dc)

    print(f"\n=== Q3 Diagnostic Results (--test {args.test}) ===")
    x_hdr = "spectator_q" if args.test == "zz" else "idle_ns"
    print(f"{x_hdr:>11} | {'P1_X':>6} | {'P1_Y':>6} | {'|Z_ac|':>6} | {'|Z_ctr|':>7} | {'phase(rad)':>10}")
    print("-" * 62)
    for r in analysis["rows"]:
        print(
            f"{r['x']:11.1f} | {r['p1_x']:6.3f} | {r['p1_y']:6.3f} | "
            f"{r['abs_z_ac']:6.3f} | {r['abs_z_centered']:7.3f} | {r['phase_ac_rad']:10.3f}"
        )

    summary_out = {
        "timestamp_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        "test": args.test,
        "spent_q": round(spent, 4),
        "files": {"x": str(x_path), "y": str(y_path)},
        "analysis": analysis,
    }
    sum_path = out_dir / f"q3_{args.test}_summary.json"
    save_json_atomic(sum_path, sanitize_for_json(summary_out))
    print(f"\nSaved dashboard sweeps: {x_path.name}, {y_path.name}")
    print(f"Saved summary         : {sum_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
