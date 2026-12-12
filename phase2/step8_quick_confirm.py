"""Phase 2 Step 8 — Targeted quick-confirmation batch before GHZ optimization (~3.9 Q).

Tests the 4 remaining open clues from Phase 1 + Phase 2 in 15 low-cost queries:
  1. `q0_drag`    (4 queries, ~0.90 Q): Isolated Q0 3*pi sweep at drag=[-5.0, -3.5, -2.5, -1.5] ns
  2. `q3_q0_flux` (4 queries, ~0.87 Q): Q3->Q0 flux crosstalk Flux-Ramsey (phi=+0.25, t=[0, 50] ns, X&Y)
  3. `q0_q1_echo` (3 queries, ~1.04 Q): Q0 & Q1 Hahn Echo at total_idle=[2, 5, 10] us
  4. `q0_zz_sym`  (4 queries, ~1.07 Q): Direct hypothesis test of zeta(3->0) = +20.10 MHz vs +13.29 MHz
                                        by driving Q0 at f0 + 20.10 MHz with Q3 in |1> (t=[10, 40] ns, X&Y)

Saves dashboard-compatible sweep JSONs and `quick_confirm_summary.json` into
`results/phase2/run_01/step8_quick_confirm/`. Always supports `--dry-run` (0 Q).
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

from phase2.common import (
    add_common_args,
    confirm_or_abort,
    load_calibrated_params,
    print_quote_banner,
    pt_classify,
    quote_specs,
    run_sweep_specs,
    setup_env,
    validate_shots,
)
from phase1.storage import save_json_atomic, sanitize_for_json
from qhack_client import ConnectionLost, Device, QHackError, idle, pulse, set_flux

PULSE_NS = 40.0
Q0_DRAG_GRID = [-5.0, -3.5, -2.5, -1.5]
FLUX_IDLE_NS = [0.0, 50.0]
FLUX_VAL = 0.25
ECHO_IDLE_NS = [2000.0, 5000.0, 10000.0]
ZZ_TEST_IDLE_NS = [10.0, 40.0]
ZZ_HYP_MHZ = 20.09775  # measured zeta(0->3) from q0_q3_zz_summary.json

ALL_SUBSTEPS = ("q0_drag", "q3_q0_flux", "q0_q1_echo", "q0_zz_sym")


def _wrap_pi(angle: float) -> float:
    return float((angle + math.pi) % (2.0 * math.pi) - math.pi)


def _complex_z(p1x: float, se_x: float, p1y: float, se_y: float) -> tuple[complex, float, float]:
    sx = 2.0 * float(p1x) - 1.0
    sy = 2.0 * float(p1y) - 1.0
    z = complex(sx, -sy)  # Handout §3.2: Z = s_X - i*s_Y => arg(Z) = +2*pi*df*t + theta0
    mag = float(abs(z))
    se_s = math.hypot(2.0 * se_x, 2.0 * se_y)
    var_th = (se_s / max(mag, 0.05)) ** 2 / 2.0
    return z, mag, math.sqrt(max(var_th, 1e-6))


def build_plan(
    qparams: dict[int, dict[str, Any]],
    *,
    substeps: Sequence[str],
    shots: int,
    zz_hyp_mhz: float = ZZ_HYP_MHZ,
) -> dict[str, Any]:
    groups: dict[str, dict[str, Any]] = {}
    q0 = qparams[0]
    q1 = qparams[1]
    q3 = qparams[3]

    if "q0_drag" in substeps:
        specs = []
        for drag in Q0_DRAG_GRID:
            ops = [
                pulse(0, q0["pi_amp"], q0["freq_ghz"], PULSE_NS, phase_rad=0.0, drag=float(drag))
                for _ in range(3)
            ]
            specs.append({"x": float(drag), "ops": ops, "measure": [0]})
        groups["q0_drag"] = {
            "filename": "q0_drag_ext.json",
            "axis_name": "x",
            "axis_values": [float(d) for d in Q0_DRAG_GRID],
            "specs": specs,
            "metadata": {"qubit": 0, "pulse_count": 3},
        }

    if "q3_q0_flux" in substeps:
        for phase_name, ph2 in (("x", 0.0), ("y", math.pi / 2.0)):
            specs = []
            for t_ns in FLUX_IDLE_NS:
                ops = [pulse(0, q0["pi2_amp"], q0["freq_ghz"], PULSE_NS, phase_rad=0.0)]
                if t_ns > 0.0:
                    ops.append(set_flux(3, FLUX_VAL))
                    ops.append(idle(float(t_ns)))
                    ops.append(set_flux(3, 0.0))
                ops.append(pulse(0, q0["pi2_amp"], q0["freq_ghz"], PULSE_NS, phase_rad=ph2))
                specs.append({"x": float(t_ns), "ops": ops, "measure": [0]})
            groups[f"q3_q0_flux_{phase_name}"] = {
                "filename": f"q3_q0_flux_{phase_name}.json",
                "axis_name": "durations_ns",
                "axis_values": [float(t) for t in FLUX_IDLE_NS],
                "specs": specs,
                "metadata": {"flux_qubit": 3, "flux": FLUX_VAL, "spectator": 0, "phase2": ph2},
            }

    if "q0_q1_echo" in substeps:
        specs = []
        for t_ns in ECHO_IDLE_NS:
            half = float(t_ns) / 2.0
            ops = [
                pulse(0, q0["pi2_amp"], q0["freq_ghz"], PULSE_NS, phase_rad=0.0),
                pulse(1, q1["pi2_amp"], q1["freq_ghz"], PULSE_NS, phase_rad=0.0),
                idle(half),
                pulse(0, q0["pi_amp"], q0["freq_ghz"], PULSE_NS, phase_rad=0.0),
                pulse(1, q1["pi_amp"], q1["freq_ghz"], PULSE_NS, phase_rad=0.0),
                idle(half),
                pulse(0, q0["pi2_amp"], q0["freq_ghz"], PULSE_NS, phase_rad=0.0),
                pulse(1, q1["pi2_amp"], q1["freq_ghz"], PULSE_NS, phase_rad=0.0),
            ]
            specs.append({"x": float(t_ns), "ops": ops, "measure": [0, 1]})
        groups["q0_q1_echo"] = {
            "filename": "q0_q1_echo_short.json",
            "axis_name": "durations_ns",
            "axis_values": [float(t) for t in ECHO_IDLE_NS],
            "specs": specs,
            "metadata": {"qubits": [0, 1]},
        }

    if "q0_zz_sym" in substeps:
        f0_hyp = float(q0["freq_ghz"]) + zz_hyp_mhz * 1e-3
        for phase_name, ph2 in (("x", 0.0), ("y", math.pi / 2.0)):
            specs = []
            for t_ns in ZZ_TEST_IDLE_NS:
                ops = [
                    pulse(3, q3["pi_amp"], q3["freq_ghz"], PULSE_NS, phase_rad=0.0),
                    pulse(0, q0["pi2_amp"], f0_hyp, PULSE_NS, phase_rad=0.0),
                    idle(float(t_ns)),
                    pulse(0, q0["pi2_amp"], f0_hyp, PULSE_NS, phase_rad=ph2),
                ]
                specs.append({"x": float(t_ns), "ops": ops, "measure": [0, 3]})
            groups[f"q0_zz_sym_{phase_name}"] = {
                "filename": f"q0_zz_sym_{phase_name}.json",
                "axis_name": "durations_ns",
                "axis_values": [float(t) for t in ZZ_TEST_IDLE_NS],
                "specs": specs,
                "metadata": {"drive_freq_ghz": f0_hyp, "zz_hyp_mhz": zz_hyp_mhz},
            }

    return {"shots": int(shots), "zz_hyp_mhz": zz_hyp_mhz, "groups": groups}


def analyze_results(
    qparams: dict[int, dict[str, Any]],
    res_map: dict[str, list[dict[str, Any]]],
    *,
    zz_hyp_mhz: float,
) -> dict[str, Any]:
    out: dict[str, Any] = {}

    if "q0_drag" in res_map:
        clf0 = qparams[0]["clf"]
        c1 = complex(clf0["c1_i"], clf0["c1_q"])
        sigma = float(clf0["sigma"])
        rows = []
        for pt in res_map["q0_drag"]:
            idx = pt["result"]["qubits"].index(0)
            z = np.asarray(pt["result"]["i"][idx], dtype=float) + 1j * np.asarray(
                pt["result"]["q"][idx], dtype=float
            )
            cl = pt_classify(pt, 0, clf0)
            dist = np.abs(z - c1)
            p1_2d = float(np.mean(dist < 2.5 * sigma))
            dist_mean = float(abs(complex(np.mean(z)) - c1))
            rows.append(
                {
                    "drag_ns": float(pt["x"]),
                    "query_number": pt["query_number"],
                    "p1_2d": round(p1_2d, 4),
                    "p1_proj": round(float(cl["p1"]), 4),
                    "p1_proj_se": round(float(cl["p1_se"]), 4),
                    "dist_from_c1": round(dist_mean, 5),
                }
            )
        best = max(rows, key=lambda r: (r["p1_2d"], -r["dist_from_c1"]))
        out["q0_drag"] = {"rows": rows, "best": best}

    if "q3_q0_flux_x" in res_map and "q3_q0_flux_y" in res_map:
        clf0 = qparams[0]["clf"]
        zs = []
        rows = []
        for ptx, pty in zip(res_map["q3_q0_flux_x"], res_map["q3_q0_flux_y"]):
            clx = pt_classify(ptx, 0, clf0)
            cly = pt_classify(pty, 0, clf0)
            z, mag, se_th = _complex_z(clx["p1"], clx["p1_se"], cly["p1"], cly["p1_se"])
            zs.append((float(ptx["x"]), z, mag, se_th))
            rows.append(
                {
                    "t_flux_ns": float(ptx["x"]),
                    "s_x": round(float(z.real), 4),
                    "s_y": round(float(-z.imag), 4),
                    "vis": round(mag, 4),
                    "phase_rad": round(float(np.angle(z)), 4),
                    "queries": [ptx["query_number"], pty["query_number"]],
                }
            )
        t0, z0, _, se0 = zs[0]
        t1, z1, _, se1 = zs[1]
        dth = _wrap_pi(float(np.angle(z1 / z0)))
        dt_ns = t1 - t0
        df_mhz = dth / (2.0 * math.pi * dt_ns) * 1000.0
        df_err_mhz = math.hypot(se0, se1) / (2.0 * math.pi * dt_ns) * 1000.0
        out["q3_q0_flux"] = {
            "flux_on_q3": FLUX_VAL,
            "rows": rows,
            "dtheta_rad": round(dth, 4),
            "df_mhz": round(df_mhz, 3),
            "df_err_mhz": round(df_err_mhz, 3),
            "nyquist_mhz": round(500.0 / dt_ns, 2),
        }

    if "q0_q1_echo" in res_map:
        echo_out: dict[str, Any] = {}
        for q in (0, 1):
            clf = qparams[q]["clf"]
            rows = []
            for pt in res_map["q0_q1_echo"]:
                cl = pt_classify(pt, q, clf)
                c_echo = 1.0 - 2.0 * float(cl["p1"])
                rows.append(
                    {
                        "total_idle_ns": float(pt["x"]),
                        "query_number": pt["query_number"],
                        "p1": round(float(cl["p1"]), 4),
                        "c_echo": round(c_echo, 4),
                        "c_echo_se": round(2.0 * float(cl["p1_se"]), 4),
                    }
                )
            echo_out[str(q)] = rows
        out["q0_q1_echo"] = echo_out

    if "q0_zz_sym_x" in res_map and "q0_zz_sym_y" in res_map:
        clf0 = qparams[0]["clf"]
        clf3 = qparams[3]["clf"]
        zs = []
        rows = []
        q3_p1s = []
        for ptx, pty in zip(res_map["q0_zz_sym_x"], res_map["q0_zz_sym_y"]):
            clx = pt_classify(ptx, 0, clf0)
            cly = pt_classify(pty, 0, clf0)
            c3x = pt_classify(ptx, 3, clf3)
            c3y = pt_classify(pty, 3, clf3)
            q3_p1s.extend([float(c3x["p1"]), float(c3y["p1"])])
            z, mag, se_th = _complex_z(clx["p1"], clx["p1_se"], cly["p1"], cly["p1_se"])
            zs.append((float(ptx["x"]), z, mag, se_th))
            rows.append(
                {
                    "idle_ns": float(ptx["x"]),
                    "s_x": round(float(z.real), 4),
                    "s_y": round(float(-z.imag), 4),
                    "vis": round(mag, 4),
                    "phase_rad": round(float(np.angle(z)), 4),
                    "q3_p1_mean": round(0.5 * (float(c3x["p1"]) + float(c3y["p1"])), 4),
                    "queries": [ptx["query_number"], pty["query_number"]],
                }
            )
        t0, z0, _, se0 = zs[0]
        t1, z1, _, se1 = zs[1]
        dth = _wrap_pi(float(np.angle(z1 / z0)))
        dt_ns = t1 - t0
        resid_mhz = dth / (2.0 * math.pi * dt_ns) * 1000.0
        resid_err_mhz = math.hypot(se0, se1) / (2.0 * math.pi * dt_ns) * 1000.0
        implied_zz_mhz = zz_hyp_mhz + resid_mhz
        out["q0_zz_sym"] = {
            "zz_hypothesis_mhz": zz_hyp_mhz,
            "rows": rows,
            "q3_p1_mean": round(float(np.mean(q3_p1s)), 4),
            "dtheta_rad": round(dth, 4),
            "residual_df_mhz": round(resid_mhz, 3),
            "residual_df_err_mhz": round(resid_err_mhz, 3),
            "implied_zz_3_to_0_mhz": round(implied_zz_mhz, 3),
            "matches_20p1_mhz": bool(abs(resid_mhz) < max(1.5, 3.0 * resid_err_mhz)),
        }

    return out


def main(argv: Sequence[str] | None = None) -> int:
    setup_env()
    ap = argparse.ArgumentParser(description="Phase 2 Step 8 — Targeted quick confirmation before GHZ.")
    add_common_args(
        ap,
        default_output_dir=Path("results/phase2/run_01/step8_quick_confirm"),
        default_max_q=6.0,
    )
    ap.add_argument(
        "--substeps",
        default=",".join(ALL_SUBSTEPS),
        help=f"Comma-separated substeps from {','.join(ALL_SUBSTEPS)}.",
    )
    args = ap.parse_args(argv)
    if not validate_shots(args.shots):
        return 1

    substeps = [s.strip() for s in args.substeps.split(",") if s.strip()]
    for s in substeps:
        if s not in ALL_SUBSTEPS:
            ap.error(f"Unknown substep {s!r}; expected subset of {ALL_SUBSTEPS}")

    summary_path = args.summary if args.summary.is_absolute() else (REPO_ROOT / args.summary)
    zz_path = args.zz_summary if args.zz_summary.is_absolute() else (REPO_ROOT / args.zz_summary)
    q3_recal_path = args.q3_recal if args.q3_recal.is_absolute() else (REPO_ROOT / args.q3_recal)
    out_dir = args.output_dir if args.output_dir.is_absolute() else (REPO_ROOT / args.output_dir)

    qparams, sources = load_calibrated_params(
        summary_path,
        zz_summary_path=zz_path,
        q3_recal_path=q3_recal_path,
    )
    plan = build_plan(qparams, substeps=substeps, shots=args.shots)
    all_specs = [sp for grp in plan["groups"].values() for sp in grp["specs"]]

    dev = Device()
    status_before = dev.status()
    pricing = dev.pricing()
    q_before = float(status_before["query_cost_total"])
    q0_const = float(pricing.get("q0", 600.0))
    cap = float(status_before.get("query_cost_cap", 5000.0))
    quote = quote_specs(dev, all_specs, args.shots)

    print_quote_banner(
        title="Phase 2 Step 8 — Targeted Quick Confirmation (Pre-GHZ)",
        quote=quote,
        status_before=status_before,
        pricing=pricing,
        output_dir=out_dir,
        shots=args.shots,
        extra_lines=[
            f"Substeps       : {', '.join(substeps)}",
            f"Q3 freq/pi_amp : {qparams[3]['freq_ghz']:.6f} GHz / {qparams[3]['pi_amp']:.4f}",
        ],
    )
    proceed, rc = confirm_or_abort(
        dev,
        args,
        quote,
        status_before,
        prompt_label="Step 8 quick confirmation",
    )
    if not proceed:
        return rc

    out_dir.mkdir(parents=True, exist_ok=True)
    spent = 0.0
    res_map: dict[str, list[dict[str, Any]]] = {}
    qnums: list[int] = []

    try:
        for key, grp in plan["groups"].items():
            pts, spent = run_sweep_specs(
                dev,
                grp["specs"],
                sweep_path=out_dir / grp["filename"],
                axis_name=grp["axis_name"],
                axis_values=grp["axis_values"],
                shots=args.shots,
                max_q=args.max_q,
                spent_so_far=spent,
                resume=args.resume,
                metadata=grp["metadata"],
            )
            res_map[key] = pts
            qnums.extend(int(pt["query_number"]) for pt in pts if pt.get("query_number") is not None)
    except ConnectionLost as exc:
        print(f"\n[CONNECTION LOST] {exc}\nPartial data saved in {out_dir}. Do NOT blindly retry.")
        return 3
    except QHackError as exc:
        print(f"\n[SERVER ERROR HTTP {exc.status}] {exc.detail}")
        return 1

    analysis = analyze_results(qparams, res_map, zz_hyp_mhz=plan["zz_hyp_mhz"])
    out_summary = {
        "step": "step8_quick_confirm",
        "timestamp_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        "substeps": substeps,
        "spent_q": round(spent, 4),
        "shots": args.shots,
        "query_numbers": sorted(qnums),
        "sources": sources,
        "analysis": analysis,
    }
    sum_path = out_dir / "quick_confirm_summary.json"
    save_json_atomic(sum_path, sanitize_for_json(out_summary))

    print("\n=== Quick Confirmation Results ===")
    if "q0_drag" in analysis:
        b = analysis["q0_drag"]["best"]
        print(f"Q0 DRAG opt    : drag={b['drag_ns']:+.1f} ns | p1_2d={b['p1_2d']:.3f} | p1_proj={b['p1_proj']:.3f} | dist_c1={b['dist_from_c1']:.4f}")
    if "q3_q0_flux" in analysis:
        f = analysis["q3_q0_flux"]
        print(f"Q3->Q0 flux XT : df={f['df_mhz']:+.3f} +/- {f['df_err_mhz']:.3f} MHz at phi=+{f['flux_on_q3']} (dtheta={f['dtheta_rad']:+.3f} rad)")
    if "q0_q1_echo" in analysis:
        for q, rows in analysis["q0_q1_echo"].items():
            vals = ", ".join(f"{r['total_idle_ns']/1000:.0f}us:{r['c_echo']:+.2f}" for r in rows)
            print(f"Q{q} echo        : {vals}")
    if "q0_zz_sym" in analysis:
        s = analysis["q0_zz_sym"]
        print(
            f"Q3->Q0 ZZ sym  : implied={s['implied_zz_3_to_0_mhz']:+.3f} MHz "
            f"(residual vs +20.10 = {s['residual_df_mhz']:+.3f} +/- {s['residual_df_err_mhz']:.3f} MHz; "
            f"matches_20p1={s['matches_20p1_mhz']})"
        )
    print(f"Saved summary  : {sum_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
