"""Phase 3 Step 5 — Surgical Low-Q Diagnostics for GHZ5 v4 & Discovery Report (~2.3 Q total).

Tasks (all strictly read-only on calibrated parameters, pure stdlib + NumPy):
  1. `cz23_check`   (2 queries, ~0.55 Q): Definitive CZ(3, 2) test with Q0=|0> (locks coupled_pairs).
  2. `q0_echo_800`  (3 queries, ~0.66 Q): Q0 Ramsey (X, Y) vs Hahn Echo at T=800 ns (exact GHZ5 timescale).
  3. `q01_dfs_bell` (4 queries, ~1.20 Q): Phase-independent Bell coherence C = sqrt(<XX>^2 + <XY>^2)
     comparing parallel (|00>+|11>) vs anti-parallel DFS (|01>+|10>) after 500 ns wait.

NEVER runs live server calls on `--dry-run`. Always checks `--max-q` and asks `[y/N]`.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import math
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from phase1.storage import sanitize_for_json, save_json_atomic
from phase2.common import (
    PULSE_NS,
    clamp_amp,
    confirm_or_abort,
    get_resume_split,
    init_device,
    load_calibrated_params,
    load_json,
    print_quote_banner,
    quote_specs,
    resolve_path,
    run_sweep_specs,
    setup_env,
    validate_shots,
)
from phase3_ghz.high_fidelity_cal import (
    DEFAULT_CAL_SUMMARY_NAME,
    DEFAULT_OUTPUT_DIR as DEFAULT_HFC_DIR,
    collect_query_numbers,
    pt_classify,
    resolve_q0_prereq,
)
from phase3_ghz.simulator import wrap_pi
from qhack_client import ConnectionLost, Device, QHackError, cz, idle, pulse

DEFAULT_PHASE1_SUMMARY = Path("results/phase1/run_01/phase1_summary.json")
DEFAULT_ZZ_SUMMARY = Path("results/phase1/run_01/q0_q3_zz/q0_q3_zz_summary.json")
DEFAULT_Q3_RECAL = Path("results/phase2/run_01/step2_q3_recal/q3_recal_summary.json")
DEFAULT_CAL_SUMMARY = DEFAULT_HFC_DIR / DEFAULT_CAL_SUMMARY_NAME
DEFAULT_OUTPUT_DIR = Path("results/phase3_ghz/step5_diagnostics")

ALL_DIAG_TASKS: tuple[str, ...] = ("cz23_check", "q0_echo_800", "q01_dfs_bell")
DEFAULT_MAX_Q = 3.5


def build_cz23_check_groups(qparams: Mapping[int, Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """2-query definitive test of CZ(3, 2) with Q0=|0>: Q2 Ramsey X with Q3=|0> vs Q3=|1>."""
    f2 = float(qparams[2]["freq_ghz"])
    pi2_2 = clamp_amp(float(qparams[2]["pi2_amp"]))
    f3 = float(qparams[3]["freq_ghz"])
    pi3 = clamp_amp(float(qparams[3]["pi_amp"]))

    specs: list[dict[str, Any]] = []
    for ctrl in (0, 1):
        ops: list[dict[str, Any]] = []
        if ctrl == 1:
            ops.append(pulse(3, pi3, f3, PULSE_NS, phase_rad=0.0, drag=0.0))
        ops.append(pulse(2, pi2_2, f2, PULSE_NS, phase_rad=0.0, drag=0.0))
        ops.append(cz(3, 2))
        ops.append(pulse(2, pi2_2, f2, PULSE_NS, phase_rad=0.0, drag=0.0))
        specs.append(
            {
                "x": float(ctrl),
                "ops": ops,
                "measure": [2, 3],
                "point_meta": {"task": "cz23_check", "ctrl_q3": ctrl},
            }
        )
    return {
        "cz23_check": {
            "filename": "cz23_check.json",
            "axis_name": "x",
            "axis_values": [0.0, 1.0],
            "specs": specs,
            "metadata": {"task": "cz23_check", "edge": [2, 3], "q0_state": 0},
        }
    }


def build_q0_echo_800_groups(
    *,
    q0_freq_ghz: float,
    q0_pi_amp: float,
    total_idle_ns: float = 800.0,
    q0_pi2_ns: float = 20.0,
) -> dict[str, dict[str, Any]]:
    """3-query Q0 Ramsey (X, Y) vs Hahn Echo at T=800 ns (exact GHZ5 v3 duration)."""
    T = float(total_idle_ns)
    if T <= 0.0:
        raise ValueError("total_idle_ns must be > 0")
    f0 = float(q0_freq_ghz)
    pi0 = clamp_amp(float(q0_pi_amp))
    pi2_0 = clamp_amp(0.5 * pi0 * (PULSE_NS / float(q0_pi2_ns)))

    ramsey_specs = [
        {
            "x": 0.0,
            "ops": [
                pulse(0, pi2_0, f0, float(q0_pi2_ns), phase_rad=0.0, drag=0.0),
                idle(round(T, 3)),
                pulse(0, pi2_0, f0, float(q0_pi2_ns), phase_rad=0.0, drag=0.0),
            ],
            "measure": [0],
            "point_meta": {"task": "q0_echo_800", "kind": "ramsey_x", "idle_ns": T},
        },
        {
            "x": 1.0,
            "ops": [
                pulse(0, pi2_0, f0, float(q0_pi2_ns), phase_rad=0.0, drag=0.0),
                idle(round(T, 3)),
                pulse(0, pi2_0, f0, float(q0_pi2_ns), phase_rad=0.5 * math.pi, drag=0.0),
            ],
            "measure": [0],
            "point_meta": {"task": "q0_echo_800", "kind": "ramsey_y", "idle_ns": T},
        },
        {
            "x": 2.0,
            "ops": [
                pulse(0, pi2_0, f0, float(q0_pi2_ns), phase_rad=0.0, drag=0.0),
                idle(round(0.5 * T, 3)),
                pulse(0, pi0, f0, PULSE_NS, phase_rad=0.0, drag=0.0),
                idle(round(0.5 * T, 3)),
                pulse(0, pi2_0, f0, float(q0_pi2_ns), phase_rad=0.0, drag=0.0),
            ],
            "measure": [0],
            "point_meta": {"task": "q0_echo_800", "kind": "echo", "idle_ns": T},
        },
    ]
    return {
        "q0_echo_800": {
            "filename": "q0_echo_800.json",
            "axis_name": "x",
            "axis_values": [0.0, 1.0, 2.0],
            "specs": ramsey_specs,
            "metadata": {"task": "q0_echo_800", "total_idle_ns": T, "q0_pi2_ns": float(q0_pi2_ns)},
        }
    }


def build_q01_dfs_bell_groups(
    qparams: Mapping[int, Mapping[str, Any]],
    *,
    q0_freq_ghz: float,
    q0_pi_amp: float,
    cz01_duration_ns: float,
    revival_pad_ns: float,
    q1_phase2_parallel_rad: float,
    wait_idle_ns: float = 500.0,
    q0_pi2_ns: float = 20.0,
) -> dict[str, dict[str, Any]]:
    """4-query phase-independent Bell coherence test: parallel (|00>+|11>) vs anti-parallel DFS (|01>+|10>)."""
    f0 = float(q0_freq_ghz)
    pi2_0 = clamp_amp(0.5 * float(q0_pi_amp) * (PULSE_NS / float(q0_pi2_ns)))
    f1 = float(qparams[1]["freq_ghz"])
    pi2_1 = clamp_amp(float(qparams[1]["pi2_amp"]))
    dur_cz = float(cz01_duration_ns)
    pad = float(revival_pad_ns)
    wait = float(wait_idle_ns)
    if wait <= 0.0:
        raise ValueError("wait_idle_ns must be > 0")
    cz_op = cz(0, 1) if math.isclose(dur_cz, 200.0, abs_tol=1e-6) else cz(0, 1, duration_ns=round(dur_cz, 3))

    groups: dict[str, dict[str, Any]] = {}
    for branch, ph2_close in (
        ("parallel", float(q1_phase2_parallel_rad)),
        ("antiparallel", wrap_pi(float(q1_phase2_parallel_rad) + math.pi)),
    ):
        specs: list[dict[str, Any]] = []
        for idx, (basis_lbl, ph_q1_ro) in enumerate((("XX", 0.0), ("XY", 0.5 * math.pi))):
            ops: list[dict[str, Any]] = [
                pulse(0, pi2_0, f0, float(q0_pi2_ns), phase_rad=0.0, drag=0.0),
                pulse(1, pi2_1, f1, PULSE_NS, phase_rad=0.0, drag=0.0),
                dict(cz_op),
            ]
            if pad > 0.0:
                ops.append(idle(round(pad, 3)))
            ops.extend(
                [
                    pulse(1, pi2_1, f1, PULSE_NS, phase_rad=ph2_close, drag=0.0),
                    idle(round(wait, 3)),
                    # Measure X on Q0 and X/Y on Q1
                    pulse(0, pi2_0, f0, float(q0_pi2_ns), phase_rad=0.0, drag=0.0),
                    pulse(1, pi2_1, f1, PULSE_NS, phase_rad=ph_q1_ro, drag=0.0),
                ]
            )
            specs.append(
                {
                    "x": float(idx),
                    "ops": ops,
                    "measure": [0, 1],
                    "point_meta": {
                        "task": "q01_dfs_bell",
                        "branch": branch,
                        "basis": basis_lbl,
                        "wait_idle_ns": wait,
                    },
                }
            )
        groups[f"q01_dfs_{branch}"] = {
            "filename": f"q01_dfs_{branch}.json",
            "axis_name": "x",
            "axis_values": [0.0, 1.0],
            "specs": specs,
            "metadata": {
                "task": "q01_dfs_bell",
                "branch": branch,
                "cz01_duration_ns": round(dur_cz, 3),
                "revival_pad_ns": round(pad, 3),
                "q1_phase2_rad": round(ph2_close, 5),
                "wait_idle_ns": wait,
            },
        }
    return groups


def _two_qubit_parity(pt: Mapping[str, Any], qparams: Mapping[int, Mapping[str, Any]]) -> tuple[float, float]:
    """Compute <Z0 Z1> parity (in [-1, +1]) and SE from a measured [0, 1] result point."""
    res = pt["result"]
    qs = list(res["qubits"])
    bits = []
    for q in (0, 1):
        idx = qs.index(q)
        I = np.asarray(res["i"][idx], dtype=np.float64)
        Q = np.asarray(res["q"][idx], dtype=np.float64)
        clf = qparams[q]["clf"]
        d0 = np.hypot(I - clf["c0_i"], Q - clf["c0_q"])
        d1 = np.hypot(I - clf["c1_i"], Q - clf["c1_q"])
        bits.append(np.where(d1 < d0, -1.0, 1.0))  # |0> -> +1, |1> -> -1
    prod = bits[0] * bits[1]
    mean_p = float(np.mean(prod))
    se_p = float(np.std(prod, ddof=1) / math.sqrt(len(prod))) if len(prod) > 1 else 0.0
    return mean_p, se_p


def analyze_cz23_check(
    pts: Sequence[dict[str, Any]],
    qparams: Mapping[int, Mapping[str, Any]],
) -> dict[str, Any]:
    """Decide whether (2, 3) is truly coupled under CZ(3, 2) with Q0=|0>."""
    p2_ctrl0 = pt_classify(pts[0], 2, qparams[2]["clf"])
    p2_ctrl1 = pt_classify(pts[1], 2, qparams[2]["clf"])
    p3_ctrl0 = pt_classify(pts[0], 3, qparams[3]["clf"])
    p3_ctrl1 = pt_classify(pts[1], 3, qparams[3]["clf"])
    delta = float(p2_ctrl0["p1"]) - float(p2_ctrl1["p1"])
    delta_se = float(math.hypot(p2_ctrl0["p1_se"], p2_ctrl1["p1_se"]))
    z_score = delta / max(delta_se, 1e-6)
    coupled = bool(delta > 0.35 and z_score >= 4.0)
    verdict = (
        f"PAIR_2_3_COUPLED: CZ(3,2) flipped Q2 by delta={delta:+.3f} (Z={z_score:.1f} sigma)! Add [2,3] to coupled_pairs."
        if coupled
        else f"PAIR_2_3_NOT_COUPLED: CZ(3,2) gave delta={delta:+.3f} +/- {delta_se:.3f} (Z={z_score:.1f} sigma) with Q3 P1={p3_ctrl1['p1']:.3f}. Confirms coupled_pairs = [[0,1],[0,2],[0,3],[0,4],[3,4]]!"
    )
    return {
        "edge": [2, 3],
        "q2_p1_ctrl0": round(float(p2_ctrl0["p1"]), 4),
        "q2_p1_ctrl1": round(float(p2_ctrl1["p1"]), 4),
        "q3_p1_ctrl0": round(float(p3_ctrl0["p1"]), 4),
        "q3_p1_ctrl1": round(float(p3_ctrl1["p1"]), 4),
        "delta_p1": round(delta, 4),
        "delta_se": round(delta_se, 4),
        "z_score": round(z_score, 2),
        "coupled": coupled,
        "verdict": verdict,
        "query_numbers": collect_query_numbers(pts),
    }


def analyze_q0_echo_800(
    pts: Sequence[dict[str, Any]],
    clf0: Mapping[str, Any],
    *,
    total_idle_ns: float = 800.0,
) -> dict[str, Any]:
    """Compare Q0 Ramsey visibility vs Hahn Echo at T=800 ns."""
    cx = pt_classify(pts[0], 0, clf0)
    cy = pt_classify(pts[1], 0, clf0)
    ce = pt_classify(pts[2], 0, clf0)
    sx = 2.0 * float(cx["p1"]) - 1.0
    sy = 2.0 * float(cy["p1"]) - 1.0
    vis = float(math.hypot(sx, sy))
    vis_se = float(math.hypot(2.0 * float(cx["p1_se"]), 2.0 * float(cy["p1_se"])) / math.sqrt(2.0))
    c_echo = 1.0 - 2.0 * float(ce["p1"])
    c_echo_se = 2.0 * float(ce["p1_se"])
    gain = c_echo - vis
    echo_helps = bool(gain > 0.08)
    verdict = (
        f"Q0_ECHO_HELPS: Echo ({c_echo:.3f}) beats Ramsey ({vis:.3f}) by {gain:+.3f} at {total_idle_ns:.0f} ns -> add midpoint X(Q0) echo to GHZ5 v4!"
        if echo_helps
        else f"Q0_ECHO_NO_GAIN: Echo ({c_echo:.3f}) vs Ramsey ({vis:.3f}, diff={gain:+.3f}) at {total_idle_ns:.0f} ns -> midpoint X(Q0) echo not needed."
    )
    return {
        "total_idle_ns": float(total_idle_ns),
        "ramsey_s_x": round(sx, 4),
        "ramsey_s_y": round(sy, 4),
        "ramsey_vis": round(vis, 4),
        "ramsey_vis_se": round(vis_se, 4),
        "echo_p1": round(float(ce["p1"]), 4),
        "c_echo": round(c_echo, 4),
        "c_echo_se": round(c_echo_se, 4),
        "echo_gain": round(gain, 4),
        "echo_helps": echo_helps,
        "verdict": verdict,
        "query_numbers": collect_query_numbers(pts),
    }


def analyze_q01_dfs_bell(
    pts_par: Sequence[dict[str, Any]],
    pts_anti: Sequence[dict[str, Any]],
    qparams: Mapping[int, Mapping[str, Any]],
    *,
    q0_ro_scale: float = 0.8034,  # 1 - p(0|1) - p(1|0) = 1 - 0.174 - 0.0226
) -> dict[str, Any]:
    """Compare phase-independent Bell parity coherence C = sqrt(<XX>^2 + <XY>^2) for |00>+|11> vs |01>+|10>."""
    xx_p, xx_p_se = _two_qubit_parity(pts_par[0], qparams)
    xy_p, xy_p_se = _two_qubit_parity(pts_par[1], qparams)
    c_par = float(math.hypot(xx_p, xy_p))
    c_par_se = float(math.hypot(xx_p * xx_p_se, xy_p * xy_p_se) / max(c_par, 1e-6))

    xx_a, xx_a_se = _two_qubit_parity(pts_anti[0], qparams)
    xy_a, xy_a_se = _two_qubit_parity(pts_anti[1], qparams)
    c_anti = float(math.hypot(xx_a, xy_a))
    c_anti_se = float(math.hypot(xx_a * xx_a_se, xy_a * xy_a_se) / max(c_anti, 1e-6))

    diff = c_anti - c_par
    diff_se = float(math.hypot(c_anti_se, c_par_se))
    z_diff = diff / max(diff_se, 1e-6)
    dfs_wins = bool(diff > 0.08 and z_diff >= 1.5)
    verdict = (
        f"DFS_ANTIPARALLEL_WINS: C(|01>+|10>)={c_anti:.3f} beats C(|00>+|11>)={c_par:.3f} by {diff:+.3f} (Z={z_diff:+.2f}) -> positively correlated (Q0,Q1) Z-noise confirmed! Use DFS |01>+|10> + final X(Q1) in GHZ5 v4!"
        if dfs_wins
        else f"DFS_COMPARISON: C(|01>+|10>)={c_anti:.3f} vs C(|00>+|11>)={c_par:.3f} (diff={diff:+.3f} +/- {diff_se:.3f}, Z={z_diff:+.2f})."
    )
    return {
        "parallel": {
            "xx": round(xx_p, 4),
            "xy": round(xy_p, 4),
            "coherence_raw": round(c_par, 4),
            "coherence_se": round(c_par_se, 4),
            "coherence_q0_mitigated": round(min(1.0, c_par / q0_ro_scale), 4),
        },
        "antiparallel": {
            "xx": round(xx_a, 4),
            "xy": round(xy_a, 4),
            "coherence_raw": round(c_anti, 4),
            "coherence_se": round(c_anti_se, 4),
            "coherence_q0_mitigated": round(min(1.0, c_anti / q0_ro_scale), 4),
        },
        "diff_anti_minus_par": round(diff, 4),
        "diff_se": round(diff_se, 4),
        "z_score": round(z_diff, 2),
        "dfs_wins": dfs_wins,
        "verdict": verdict,
        "query_numbers": collect_query_numbers(pts_par, pts_anti),
    }


def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Surgical low-Q diagnostics for GHZ5 v4 and discovery report.")
    ap.add_argument(
        "--tasks",
        type=str,
        default=",".join(ALL_DIAG_TASKS),
        help=f"Comma-separated tasks from {','.join(ALL_DIAG_TASKS)} (default: all).",
    )
    ap.add_argument("--summary", type=Path, default=DEFAULT_PHASE1_SUMMARY)
    ap.add_argument("--zz-summary", type=Path, default=DEFAULT_ZZ_SUMMARY)
    ap.add_argument("--q3-recal", type=Path, default=DEFAULT_Q3_RECAL)
    ap.add_argument("--cal-summary", type=Path, default=DEFAULT_CAL_SUMMARY)
    ap.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    ap.add_argument("--shots", type=int, default=100, help="Shots per query (default: 100, min 100).")
    ap.add_argument("--wait-ns", type=float, default=500.0, help="Wait idle in ns for q01_dfs_bell (default: 500.0).")
    ap.add_argument("--echo-ns", type=float, default=800.0, help="Total idle in ns for q0_echo_800 (default: 800.0).")
    ap.add_argument("--dry-run", "--dry", dest="dry_run", action="store_true")
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--max-q", type=float, default=DEFAULT_MAX_Q)
    ap.add_argument("--yes", action="store_true")
    return ap


def main(argv: Sequence[str] | None = None, *, dev: Device | None = None) -> int:
    setup_env()
    ap = build_arg_parser()
    args = ap.parse_args(argv)

    tasks = [t.strip().lower() for t in str(args.tasks).split(",") if t.strip()]
    if not tasks or any(t not in ALL_DIAG_TASKS for t in tasks):
        print(f"Error: --tasks must be subset of {ALL_DIAG_TASKS}, got {tasks}", file=sys.stderr)
        return 1
    if not validate_shots(args.shots):
        return 1
    if not math.isfinite(float(args.max_q)) or float(args.max_q) <= 0.0:
        print(f"Error: --max-q must be > 0, got {args.max_q}", file=sys.stderr)
        return 1

    qparams, sources = load_calibrated_params(
        args.summary, zz_summary_path=args.zz_summary, q3_recal_path=args.q3_recal
    )
    cal_path = resolve_path(args.cal_summary)
    cal_summary = load_json(cal_path) if cal_path.exists() else {}
    tasks_d = cal_summary.get("tasks", {}) if isinstance(cal_summary.get("tasks"), dict) else {}

    all_groups: dict[str, dict[str, Any]] = {}
    extra_banner: list[str] = []

    if "cz23_check" in tasks:
        all_groups.update(build_cz23_check_groups(qparams))
        extra_banner.append("cz23_check     : 2 queries, CZ(3,2) with Q0=|0> (Q3=|0> vs |1>, measure [2,3])")

    if "q0_echo_800" in tasks or "q01_dfs_bell" in tasks:
        try:
            q0_f, q0_pi, _, _ = resolve_q0_prereq(
                cal_summary,
                cli_freq=None,
                cli_pi_amp=None,
                require_freq=True,
                require_amp=True,
                task_name="step5_diagnostics",
            )
        except RuntimeError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1

    if "q0_echo_800" in tasks:
        all_groups.update(
            build_q0_echo_800_groups(
                q0_freq_ghz=float(q0_f),
                q0_pi_amp=float(q0_pi),
                total_idle_ns=float(args.echo_ns),
            )
        )
        extra_banner.append(f"q0_echo_800    : 3 queries, Q0 Ramsey (X,Y) vs Hahn Echo at T={args.echo_ns:.0f} ns")

    if "q01_dfs_bell" in tasks:
        rev = tasks_d.get("cz01_revival_cal", {})
        il = tasks_d.get("cz01_interleaved_cal", {})
        cz01_dur = float(il.get("recommended_cz01_duration_ns", rev.get("recommended_cz01_duration_ns", 169.94)))
        rev_pad = round(max(0.0, 450.0 - cz01_dur), 2)
        ph2_par = float(rev.get("phase2_comp_rad", -3.04658))
        all_groups.update(
            build_q01_dfs_bell_groups(
                qparams,
                q0_freq_ghz=float(q0_f),
                q0_pi_amp=float(q0_pi),
                cz01_duration_ns=cz01_dur,
                revival_pad_ns=rev_pad,
                q1_phase2_parallel_rad=ph2_par,
                wait_idle_ns=float(args.wait_ns),
            )
        )
        extra_banner.append(
            f"q01_dfs_bell   : 4 queries, |00>+|11> vs |01>+|10> (CZ={cz01_dur:.2f}ns+pad={rev_pad:.1f}ns) + wait={args.wait_ns:.0f}ns"
        )

    device = init_device(dev)
    if device is None:
        return 1

    out_dir = resolve_path(args.output_dir)
    remaining_specs: list[dict[str, Any]] = []
    total_planned = 0
    skipped_resume = 0
    for g in all_groups.values():
        total_planned += len(g["specs"])
        ex_pts, rem = get_resume_split(g["specs"], out_dir / g["filename"], args.resume, shots=args.shots)
        skipped_resume += len(ex_pts)
        remaining_specs.extend(rem)

    status_before = device.status()
    pricing = device.pricing()
    quote = quote_specs(device, remaining_specs, args.shots)
    print_quote_banner(
        f"Artifact X-5 Step 5 Diagnostics — {', '.join(tasks)}",
        quote,
        status_before,
        pricing,
        shots=args.shots,
        output_dir=out_dir,
        total_planned_queries=total_planned,
        skipped_resume_queries=skipped_resume,
        extra_lines=extra_banner,
    )
    proceed, exit_code = confirm_or_abort(device, args, quote, status_before, f"Step 5 Diagnostics ({', '.join(tasks)})")
    if not proceed:
        return exit_code

    out_dir.mkdir(parents=True, exist_ok=True)
    res_map: dict[str, list[dict[str, Any]]] = {}
    spent = 0.0
    try:
        for gkey, g in all_groups.items():
            pts, spent = run_sweep_specs(
                device,
                g["specs"],
                sweep_path=out_dir / g["filename"],
                axis_name=g["axis_name"],
                axis_values=g["axis_values"],
                shots=args.shots,
                max_q=args.max_q,
                spent_so_far=spent,
                resume=args.resume,
                metadata=g["metadata"],
            )
            res_map[gkey] = pts
    except ConnectionLost as exc:
        print(f"\n[CONNECTION LOST] {exc}\nRe-run with --resume after checking dev.last_queries().", file=sys.stderr)
        return 3
    except RuntimeError as exc:
        print(f"\n[BUDGET GUARD] {exc}", file=sys.stderr)
        return 2
    except QHackError as exc:
        print(f"\n[SERVER ERROR HTTP {exc.status}] {exc.detail}", file=sys.stderr)
        return 1

    summary_path = out_dir / "step5_diagnostics_summary.json"
    existing = load_json(summary_path) if summary_path.exists() else {}
    merged_tasks: dict[str, Any] = dict(existing.get("tasks", {}))
    all_qnums: set[int] = set(int(q) for q in existing.get("query_numbers", []))

    if "cz23_check" in tasks:
        r23 = analyze_cz23_check(res_map["cz23_check"], qparams)
        merged_tasks["cz23_check"] = r23
        all_qnums.update(r23["query_numbers"])
        print("\n=== Diagnostic 1: `cz23_check` (Definitive (2,3) Coupling with Q0=|0>) ===")
        print(f"  Q3 ctrl P1 : ctrl0={r23['q3_p1_ctrl0']:.3f}, ctrl1={r23['q3_p1_ctrl1']:.3f}")
        print(f"  Q2 Ramsey  : ctrl0={r23['q2_p1_ctrl0']:.3f}, ctrl1={r23['q2_p1_ctrl1']:.3f} (delta={r23['delta_p1']:+.3f} +/- {r23['delta_se']:.3f})")
        print(f"  Verdict    : {r23['verdict']}")

    if "q0_echo_800" in tasks:
        rq0 = analyze_q0_echo_800(res_map["q0_echo_800"], qparams[0]["clf"], total_idle_ns=float(args.echo_ns))
        merged_tasks["q0_echo_800"] = rq0
        all_qnums.update(rq0["query_numbers"])
        print(f"\n=== Diagnostic 2: `q0_echo_800` (Q0 Ramsey vs Echo at {args.echo_ns:.0f} ns) ===")
        print(f"  Ramsey vis : {rq0['ramsey_vis']:.3f} +/- {rq0['ramsey_vis_se']:.3f} (sX={rq0['ramsey_s_x']:+.3f}, sY={rq0['ramsey_s_y']:+.3f})")
        print(f"  Hahn Echo  : c_echo = {rq0['c_echo']:+.3f} +/- {rq0['c_echo_se']:.3f} (P1={rq0['echo_p1']:.3f})")
        print(f"  Verdict    : {rq0['verdict']}")

    if "q01_dfs_bell" in tasks:
        rdfs = analyze_q01_dfs_bell(res_map["q01_dfs_parallel"], res_map["q01_dfs_antiparallel"], qparams)
        merged_tasks["q01_dfs_bell"] = rdfs
        all_qnums.update(rdfs["query_numbers"])
        p_b, a_b = rdfs["parallel"], rdfs["antiparallel"]
        print(f"\n=== Diagnostic 3: `q01_dfs_bell` (|00>+|11> vs |01>+|10> after {args.wait_ns:.0f} ns) ===")
        print(f"  Parallel (|00>+|11>)     : XX={p_b['xx']:+.3f}, XY={p_b['xy']:+.3f} -> C_raw={p_b['coherence_raw']:.3f} (mit={p_b['coherence_q0_mitigated']:.3f})")
        print(f"  Anti-parallel (|01>+|10>): XX={a_b['xx']:+.3f}, XY={a_b['xy']:+.3f} -> C_raw={a_b['coherence_raw']:.3f} (mit={a_b['coherence_q0_mitigated']:.3f})")
        print(f"  Verdict                  : {rdfs['verdict']}")

    payload = {
        "suite": "step5_diagnostics",
        "timestamp_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        "completed_tasks": sorted(merged_tasks.keys()),
        "last_run_spent_q": round(float(spent), 4),
        "shots": int(args.shots),
        "query_numbers": sorted(all_qnums),
        "sources": sources,
        "tasks": merged_tasks,
    }
    save_json_atomic(summary_path, sanitize_for_json(payload))
    status_after = device.status()
    print(
        f"\nSaved summary  : {summary_path}\n"
        f"Spent this run : {spent:.4f} Q | Total Q = {float(status_after['query_cost_total']):.4f} "
        f"| Efficiency = {float(status_after['efficiency']) * 100:.2f}%"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
