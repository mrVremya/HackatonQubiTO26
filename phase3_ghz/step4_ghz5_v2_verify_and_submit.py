"""Phase 3 Step 4 — GHZ5 v2 Builder, Verification & Task Submission (Flux-CZ(0,1) Bypass + Fallback).

Builds the upgraded `ghz5` circuit STRICTLY from real measured hardware calibrations in
`high_fidelity_cal_summary.json` (NEVER alters any parameter based on simulator outputs):
  - `q0_freq` (`5.458341 GHz`), `q0_amp` (`0.40042`, `drag=0.0`)
  - `cz_jit_cal` calibrated `CZ(0,4)` (`200.0 ns`), `CZ(0,2)` (`191.85 ns`), spoke closing phases,
    and 3-level DRAG on `12 ns` `Q2`/`Q4` pulses
  - `80 ns` selective `CNOT(0->3)` (confirmed `98%` flip in `#237, #239`)
  - Either:
      * `--mode flux_cz01` (primary): replaces defective `CZ(0,1)` with the measured diabatic
        `|11><->|20>` flux-`CZ(0,1)` from `flux_cz01_cal["phase"]`, placed BEFORE `CNOT(0->3)` so
        `Q3` stays strictly in `|0>` during `set_flux(0, phi_cz)` (zero +20.1 MHz ZZ detuning!).
      * `--mode cz01_fallback` (backup): uses calibrated `CZ(0,1)` (`169.02 ns`) with clean `40 ns`
        pulses on `Q1` very last after `CNOT(0->3)`.

Uses ONLY Python standard library + NumPy (+ optional python-dotenv / certifi).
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

from phase1.analysis import classify_iq
from phase1.storage import (
    load_experiment,
    save_json_atomic,
    save_single_experiment,
    sanitize_for_json,
)
from phase2.common import (
    ALL_QUBITS,
    DEFAULT_Q3_RECAL,
    DEFAULT_SUMMARY,
    DEFAULT_ZZ_SUMMARY,
    PULSE_NS,
    init_device,
    load_calibrated_params,
    load_json,
    resolve_path,
    setup_env,
    validate_shots,
)
from phase3_ghz.high_fidelity_cal import (
    DEFAULT_CAL_SUMMARY_NAME,
    DEFAULT_FLUX_SUMMARY,
    DEFAULT_LEAKAGE_SUMMARY,
    resolve_q0_prereq,
)
from phase3_ghz.simulator import (
    DIM,
    N_QUBITS,
    ChipModel,
    bitstring_of,
    build_ghz5_v2_ops,
    ghz5_fidelity,
    simulate_ops,
)
from qhack_client import ConnectionLost, Device, QHackError, Result

DEFAULT_OUTPUT_DIR = Path("results/phase3_ghz/ghz5_v2")
DEFAULT_CAL_SUMMARY = Path("results/phase3_ghz/high_fidelity_cal") / DEFAULT_CAL_SUMMARY_NAME
DEFAULT_COHERENCE_SUMMARY = Path("results/phase2/run_01/step3_coherence_long/coherence_summary.json")
DEFAULT_CZ_TOPOLOGY = Path("results/phase2/run_01/step1_cz_topology/cz_topology_summary.json")
DEFAULT_MAX_Q = 8.0
TASK_SUBMIT_COST_Q = 5.0


def analyze_ghz5_v2_populations(
    res: Result,
    params: Mapping[int, Mapping[str, Any]],
    *,
    top_k: int = 8,
) -> dict[str, Any]:
    """Classify all 5 qubits shot-by-shot and report raw GHZ5 Z-basis populations."""
    n_shots = int(res.shots)
    bits = np.zeros((N_QUBITS, n_shots), dtype=np.int64)
    for q in ALL_QUBITS:
        clf_out = classify_iq(res[q], params[q]["clf"])
        bits[q, :] = np.asarray(clf_out["states"], dtype=np.int64)

    indices = (
        (bits[0] << 4)
        | (bits[1] << 3)
        | (bits[2] << 2)
        | (bits[3] << 1)
        | bits[4]
    )
    counts = np.bincount(indices, minlength=DIM)
    probs = counts.astype(np.float64) / max(n_shots, 1)

    p00000 = float(probs[0])
    p11111 = float(probs[DIM - 1])
    p_ghz = p00000 + p11111
    p_ghz_se = math.sqrt(max(p_ghz * (1.0 - p_ghz), 1e-9) / max(n_shots, 1))
    # Single-qubit Q1 flip errors: 01000 (idx 8) and 10111 (idx 23)
    p_q1_flip = float(probs[8] + probs[23])

    top_idx = np.argsort(probs)[::-1][:top_k]
    top_states = [
        {
            "bitstring": bitstring_of(int(i)),
            "prob": round(float(probs[int(i)]), 5),
            "count": int(counts[int(i)]),
            "is_ghz_basis": int(i) in (0, DIM - 1),
        }
        for i in top_idx
        if int(counts[int(i)]) > 0
    ]
    return {
        "shots": n_shots,
        "query_number": getattr(res, "query_number", None),
        "p00000": round(p00000, 5),
        "p11111": round(p11111, 5),
        "ghz_population": round(p_ghz, 5),
        "ghz_population_se": round(p_ghz_se, 5),
        "p_q1_flip_errors": round(p_q1_flip, 5),
        "top_states": top_states,
    }


def _extract_ops_duration_ns(ops: Sequence[Mapping[str, Any]]) -> float:
    total = 0.0
    for op in ops:
        k = op["op"]
        if k in ("pulse", "idle"):
            total += float(op["duration_ns"])
        elif k == "cz":
            total += float(op.get("duration_ns", 200.0))
    return total


def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="Build, verify, and submit GHZ5 v2 (flux-CZ(0,1) bypass or CZ(0,1) fallback)."
    )
    ap.add_argument("--summary", type=Path, default=DEFAULT_SUMMARY, help="Phase 1 summary JSON.")
    ap.add_argument("--zz-summary", type=Path, default=DEFAULT_ZZ_SUMMARY, help="Phase 1 Q0-Q3 ZZ summary JSON.")
    ap.add_argument("--q3-recal", type=Path, default=DEFAULT_Q3_RECAL, help="Phase 2 Q3 recal JSON.")
    ap.add_argument("--coherence-summary", type=Path, default=DEFAULT_COHERENCE_SUMMARY, help="Phase 2 coherence JSON.")
    ap.add_argument("--cz-topology", type=Path, default=DEFAULT_CZ_TOPOLOGY, help="Phase 2 topology JSON.")
    ap.add_argument("--flux-summary", type=Path, default=DEFAULT_FLUX_SUMMARY, help="Phase 2 flux JSON.")
    ap.add_argument("--leakage-summary", type=Path, default=DEFAULT_LEAKAGE_SUMMARY, help="Phase 2 leakage JSON.")
    ap.add_argument(
        "--cal-summary",
        type=Path,
        default=DEFAULT_CAL_SUMMARY,
        help=f"Measured high_fidelity_cal summary JSON (default: {DEFAULT_CAL_SUMMARY}).",
    )
    ap.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help=f"Output directory (default: {DEFAULT_OUTPUT_DIR}).",
    )
    ap.add_argument(
        "--mode",
        choices=("cz01_cpmg_echo", "cz01_interleaved", "cz01_revival", "flux_cz01", "cz01_fallback"),
        default="cz01_interleaved",
        help="GHZ5 mode: 'cz01_cpmg_echo' (v4 ~830 ns CPMG-2 Q0 echo), 'cz01_interleaved' (v3 ~790 ns), 'cz01_revival', 'flux_cz01', or 'cz01_fallback'.",
    )
    ap.add_argument("--cnot-duration-ns", type=float, default=None, help="Selective CNOT(0->3) duration in ns (default: 70.0 for cz01_cpmg_echo, 80.0 otherwise).")
    ap.add_argument("--q0-pulse-ns", type=float, default=None, help="Q0 pi/2 pulse duration in ns (default: 20.0 for cz01_interleaved/cz01_cpmg_echo, 40.0 otherwise).")
    ap.add_argument("--q0-echo-pulse-ns", type=float, default=20.0, help="Q0 X_echo pi pulse duration in ns for cz01_cpmg_echo (default: 20.0).")
    ap.add_argument("--q1-pulse-ns", type=float, default=40.0, help="Q1 pi/2 pulse duration in ns (default: 40.0).")
    ap.add_argument("--cz01-duration-ns", type=float, default=None, help="Explicit measured CZ(0,1) duration in ns.")
    ap.add_argument("--q1-pad-idle-ns", type=float, default=None, help="Explicit Q1 revival pad idle in ns after CZ(0,1).")
    ap.add_argument("--flux-cz-phi", type=float, default=None, help="Explicit measured Q0 flux phi_CZ for flux_cz01.")
    ap.add_argument("--flux-cz-idle-ns", type=float, default=None, help="Explicit measured idle_ns for flux_cz01.")
    ap.add_argument("--q1-phase2", type=float, default=None, help="Explicit measured Q1 closing phase2_rad.")
    ap.add_argument("--sim-only", action="store_true", help="Run 0-Q offline preview only (no network calls).")
    ap.add_argument("--verify-pop", action="store_true", help="Run 1 live Z-population check (~0.9 Q).")
    ap.add_argument("--pop-shots", type=int, default=150, help="Shots for --verify-pop (default: 150, min 100).")
    ap.add_argument("--submit", action="store_true", help="Submit `ghz5` via dev.submit_task (5.0 Q).")
    ap.add_argument("--dry-run", "--dry", dest="dry_run", action="store_true", help="Quote & validate at 0 Q.")
    ap.add_argument("--resume", action="store_true", help="Reuse saved ghz5_v2_populations.json if present.")
    ap.add_argument("--max-q", type=float, default=DEFAULT_MAX_Q, help=f"Max Q guard (default: {DEFAULT_MAX_Q}).")
    ap.add_argument("--yes", action="store_true", help="Skip interactive [y/N] confirmation prompt.")
    return ap


def main(argv: Sequence[str] | None = None, *, dev: Device | None = None) -> int:
    setup_env()
    ap = build_arg_parser()
    args = ap.parse_args(argv)

    if args.verify_pop and not validate_shots(args.pop_shots):
        return 1
    if not math.isfinite(float(args.max_q)) or float(args.max_q) <= 0.0:
        print(f"Error: --max-q must be > 0, got {args.max_q}", file=sys.stderr)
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

    cal_path = resolve_path(args.cal_summary)
    cal_summary: dict[str, Any] = load_json(cal_path) if cal_path.exists() else {}
    tasks_d = cal_summary.get("tasks", {}) if isinstance(cal_summary.get("tasks"), dict) else {}

    # Load strictly measured Q0 freq + amp
    try:
        q0_f, q0_pi, f_src, a_src = resolve_q0_prereq(
            cal_summary,
            cli_freq=None,
            cli_pi_amp=None,
            require_freq=True,
            require_amp=True,
            task_name="step4_ghz5_v2",
        )
    except RuntimeError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    params = {q: dict(qparams[q]) for q in ALL_QUBITS}
    params[0]["freq_ghz"] = float(q0_f)
    params[0]["pi_amp"] = float(q0_pi)
    params[0]["pi2_amp"] = 0.5 * float(q0_pi)

    # Load strictly measured CZ(0,4), CZ(0,2), spoke DRAGs, and closing phases from cz_jit_cal
    cz_jit = tasks_d.get("cz_jit_cal")
    if not isinstance(cz_jit, dict):
        print("Error: Missing measured `cz_jit_cal` in --cal-summary.", file=sys.stderr)
        return 1

    rec_durs = cz_jit.get("recommended_cz_durations_ns", {})
    rec_ph2 = cz_jit.get("recommended_spoke_phase2_rad", {})
    sp_drags = cz_jit.get("spoke_drags_ns", {})
    sp_pulse_jit = float(cz_jit.get("spoke_pulse_ns", 12.0))

    cz_durations: dict[int, float] = {
        4: float(rec_durs.get("4", 200.0)),
        2: float(rec_durs.get("2", 191.85)),
        1: float(rec_durs.get("1", 169.02)),
    }
    spoke_phase2: dict[int, float] = {
        4: float(rec_ph2.get("4", math.pi)),
        2: float(rec_ph2.get("2", math.pi)),
        1: float(rec_ph2.get("1", math.pi)),
    }
    qubit_drag: dict[int, float] = {
        0: 0.0,
        1: 0.0 if float(args.q1_pulse_ns) >= 35.0 else float(sp_drags.get("1", 0.0)),
        2: float(sp_drags.get("2", 0.0)),
        3: 0.0,
        4: float(sp_drags.get("4", 0.0)),
    }
    spoke_pulse_map: dict[int, float] = {
        1: float(args.q1_pulse_ns),
        2: sp_pulse_jit,
        4: sp_pulse_jit,
    }

    # Resolve Q1 parameters by mode (strictly from measured calibrations)
    flux_cz_phi: float | None = args.flux_cz_phi
    flux_cz_idle: float | None = args.flux_cz_idle_ns
    q1_pad_idle_ns: float = 0.0 if args.q1_pad_idle_ns is None else float(args.q1_pad_idle_ns)
    q0_pulse_ns_use: float = (
        float(args.q0_pulse_ns)
        if args.q0_pulse_ns is not None
        else (20.0 if args.mode in ("cz01_interleaved", "cz01_cpmg_echo") else PULSE_NS)
    )
    cnot_dur_use: float = (
        float(args.cnot_duration_ns)
        if args.cnot_duration_ns is not None
        else (70.0 if args.mode == "cz01_cpmg_echo" else 80.0)
    )
    q1_phase2_already_flipped = False
    flux_cz_src = "cz_jit_cal"
    if args.mode == "cz01_cpmg_echo" and isinstance(tasks_d.get("cz01_cpmg_cal"), dict):
        cp = tasks_d["cz01_cpmg_cal"]
        flux_cz_src = "cal_summary:cz01_cpmg_cal"
        q1_phase2_already_flipped = True
        if args.cz01_duration_ns is None and cp.get("recommended_cz01_duration_ns") is not None:
            cz_durations[1] = float(cp["recommended_cz01_duration_ns"])
        if args.cnot_duration_ns is None and cp.get("cnot_duration_ns") is not None:
            cnot_dur_use = float(cp["cnot_duration_ns"])
        if args.q1_pad_idle_ns is None and cp.get("extra_pad_idle_ns") is not None:
            q1_pad_idle_ns = float(cp["extra_pad_idle_ns"])
        if args.q1_phase2 is None and cp.get("phase2_comp_rad") is not None:
            spoke_phase2[1] = float(cp["phase2_comp_rad"])
        if cp.get("q1_pulse_ns") is not None:
            spoke_pulse_map[1] = float(cp["q1_pulse_ns"])
            qubit_drag[1] = 0.0 if spoke_pulse_map[1] >= 35.0 else float(sp_drags.get("1", 0.0))
    elif args.mode in ("cz01_interleaved", "cz01_cpmg_echo"):
        il = tasks_d.get("cz01_interleaved_cal")
        rev = tasks_d.get("cz01_revival_cal")
        if isinstance(il, dict):
            flux_cz_src = "cal_summary:cz01_interleaved_cal"
            if args.cz01_duration_ns is None and il.get("recommended_cz01_duration_ns") is not None:
                cz_durations[1] = float(il["recommended_cz01_duration_ns"])
            if args.q1_pad_idle_ns is None and il.get("extra_pad_idle_ns") is not None:
                q1_pad_idle_ns = float(il["extra_pad_idle_ns"])
            if args.q1_phase2 is None and il.get("phase2_comp_rad") is not None:
                spoke_phase2[1] = float(il["phase2_comp_rad"])
            if il.get("q1_pulse_ns") is not None:
                spoke_pulse_map[1] = float(il["q1_pulse_ns"])
                qubit_drag[1] = 0.0 if spoke_pulse_map[1] >= 35.0 else float(sp_drags.get("1", 0.0))
        elif isinstance(rev, dict):
            flux_cz_src = "cal_summary:cz01_revival_cal"
            if args.cz01_duration_ns is None and rev.get("recommended_cz01_duration_ns") is not None:
                cz_durations[1] = float(rev["recommended_cz01_duration_ns"])
            if args.q1_phase2 is None and rev.get("phase2_comp_rad") is not None:
                spoke_phase2[1] = float(rev["phase2_comp_rad"])
            if rev.get("q1_pulse_ns") is not None:
                spoke_pulse_map[1] = float(rev["q1_pulse_ns"])
                qubit_drag[1] = 0.0 if spoke_pulse_map[1] >= 35.0 else float(sp_drags.get("1", 0.0))
    elif args.mode == "cz01_revival":
        rev = tasks_d.get("cz01_revival_cal")
        if isinstance(rev, dict):
            flux_cz_src = "cal_summary:cz01_revival_cal"
            if args.cz01_duration_ns is None and rev.get("recommended_cz01_duration_ns") is not None:
                cz_durations[1] = float(rev["recommended_cz01_duration_ns"])
            if args.q1_pad_idle_ns is None:
                pad_v = rev.get("recommended_pad_idle_ns", rev.get("pad_idle_ns"))
                if pad_v is not None:
                    q1_pad_idle_ns = float(pad_v)
            if args.q1_phase2 is None and rev.get("phase2_comp_rad") is not None:
                spoke_phase2[1] = float(rev["phase2_comp_rad"])
            if rev.get("q1_pulse_ns") is not None:
                spoke_pulse_map[1] = float(rev["q1_pulse_ns"])
                qubit_drag[1] = 0.0 if spoke_pulse_map[1] >= 35.0 else float(sp_drags.get("1", 0.0))
        elif args.q1_pad_idle_ns is None:
            print(
                "Error: --mode cz01_revival requires measured `cz01_revival_cal` in --cal-summary "
                "(run `high_fidelity_cal.py --task cz01_revival_cal` first, or pass --q1-pad-idle-ns).",
                file=sys.stderr,
            )
            return 1
        else:
            flux_cz_src = "cli:--q1-pad-idle-ns"
    elif args.mode == "flux_cz01":
        fcz_ph = tasks_d.get("flux_cz01_cal", {}).get("phase", {})
        if flux_cz_phi is None and isinstance(fcz_ph, dict) and fcz_ph.get("phi_cz") is not None:
            flux_cz_phi = float(fcz_ph["phi_cz"])
            flux_cz_src = "cal_summary:flux_cz01_cal.phase"
        if flux_cz_idle is None and isinstance(fcz_ph, dict) and fcz_ph.get("used_idle_ns") is not None:
            flux_cz_idle = float(fcz_ph["used_idle_ns"])
        if args.q1_phase2 is None and isinstance(fcz_ph, dict) and fcz_ph.get("phase2_comp_rad") is not None:
            spoke_phase2[1] = float(fcz_ph["phase2_comp_rad"])
        if flux_cz_phi is None or flux_cz_idle is None:
            print(
                "Error: --mode flux_cz01 requires measured `flux_cz01_cal` phase calibration in --cal-summary "
                "(run `high_fidelity_cal.py --task flux_cz01_cal --flux-cz-mode phase` first, or pass "
                "--flux-cz-phi and --flux-cz-idle-ns).",
                file=sys.stderr,
            )
            return 1
    if args.cz01_duration_ns is not None:
        cz_durations[1] = float(args.cz01_duration_ns)
    if args.q1_phase2 is not None:
        spoke_phase2[1] = float(args.q1_phase2)

    # Load measured f3(|1>_0) from zz_summary
    zz_path = resolve_path(args.zz_summary)
    f3_q0_1: float | None = None
    zz_mhz = 20.09775
    if zz_path.exists():
        zdata = load_json(zz_path)
        if zdata.get("zz_shift_mhz") is not None:
            zz_mhz = float(zdata["zz_shift_mhz"])
        if isinstance(zdata.get("fit_q0_1"), dict) and zdata["fit_q0_1"].get("freq_ghz") is not None:
            f3_q0_1 = float(zdata["fit_q0_1"]["freq_ghz"])

    try:
        ops = build_ghz5_v2_ops(
            params,
            mode=args.mode,
            zz_03_mhz=zz_mhz,
            cnot_duration_ns=cnot_dur_use,
            cz_durations_ns=cz_durations,
            spoke_phase2_rad=spoke_phase2,
            spoke_pulse_ns_map=spoke_pulse_map,
            qubit_drag_ns=qubit_drag,
            flux_cz01_phi=flux_cz_phi,
            flux_cz01_idle_ns=flux_cz_idle,
            q1_pad_idle_ns=q1_pad_idle_ns,
            q0_pulse_ns=q0_pulse_ns_use,
            q0_echo_pulse_ns=float(args.q0_echo_pulse_ns),
            q1_phase2_already_flipped=q1_phase2_already_flipped,
            q3_freq_q0_1_ghz=f3_q0_1,
            cal_pulse_ns=PULSE_NS,
        )
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if len(ops) > 25:
        print(f"Error: GHZ5 v2 circuit has {len(ops)} ops (> 25 safe limit).", file=sys.stderr)
        return 1
    total_dur_ns = _extract_ops_duration_ns(ops)

    # Read-only 2-level sanity check (note: 2-level twin cannot simulate |20> phase on flux_cz01!)
    model = ChipModel.from_measured_results(
        summary_path=resolve_path(args.summary),
        zz_summary_path=zz_path,
        q3_recal_path=resolve_path(args.q3_recal),
        coherence_summary_path=resolve_path(args.coherence_summary),
        cz_topology_path=resolve_path(args.cz_topology),
        high_fidelity_cal_path=cal_path if cal_path.exists() else None,
        flux_summary_path=resolve_path(args.flux_summary),
        leakage_summary_path=resolve_path(args.leakage_summary),
    )
    sim_preview: dict[str, Any] = {"note": "2-level twin (does not model 3-level |11><->|20> conditional phase)"}
    if args.mode in ("cz01_cpmg_echo", "cz01_interleaved", "cz01_revival", "cz01_fallback"):
        sim_noisy = simulate_ops(ops, model, dt_ns=1.0, include_decoherence=True)
        sim_preview = ghz5_fidelity(sim_noisy["rho"])

    out_dir = resolve_path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    circuit_payload = {
        "task_id": "ghz5",
        "timestamp_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        "mode": args.mode,
        "n_operations": len(ops),
        "total_duration_ns": round(total_dur_ns, 3),
        "q0_freq_ghz": float(q0_f),
        "q0_freq_source": f_src,
        "q0_pi_amp": float(q0_pi),
        "q0_amp_source": a_src,
        "cz_durations_ns": cz_durations,
        "spoke_phase2_rad": spoke_phase2,
        "spoke_pulse_ns_map": spoke_pulse_map,
        "qubit_drag_ns": qubit_drag,
        "cnot_duration_ns": cnot_dur_use,
        "q1_pad_idle_ns": round(q1_pad_idle_ns, 3),
        "flux_cz01_phi": flux_cz_phi,
        "flux_cz01_idle_ns": flux_cz_idle,
        "flux_cz01_source": flux_cz_src,
        "operations": ops,
    }
    save_json_atomic(out_dir / "ghz5_v2_circuit.json", sanitize_for_json(circuit_payload))

    print("=" * 80)
    print(f"Artifact X-5 GHZ5 v2 Circuit ({args.mode})")
    print("=" * 80)
    print(f"  Operations     : {len(ops)} ops, total duration = {total_dur_ns:.2f} ns")
    print(f"  Q0 calibration : f0 = {q0_f:.6f} GHz ({f_src}), pi_amp = {q0_pi:.5f} ({a_src}), drag = 0.0 ns")
    print(f"  Q4 / Q2 CZs    : CZ(0,4)={cz_durations[4]:.2f} ns (ph2={spoke_phase2[4]:+.4f}), CZ(0,2)={cz_durations[2]:.2f} ns (ph2={spoke_phase2[2]:+.4f})")
    if args.mode == "flux_cz01":
        print(
            f"  Q1 Flux-CZ(0,1): phi={flux_cz_phi:.5f}, idle={flux_cz_idle:.2f} ns (Q3=|0>!), "
            f"Q1_pulse={spoke_pulse_map[1]:.1f} ns, ph2={spoke_phase2[1]:+.4f} ({flux_cz_src})"
        )
    elif args.mode == "cz01_cpmg_echo":
        q2_blk = 2.0 * spoke_pulse_map[2] + cz_durations[2]
        t_idle = q2_blk + cz_durations[1] + float(args.q0_echo_pulse_ns) + cnot_dur_use + q1_pad_idle_ns
        t_cc = t_idle + spoke_pulse_map[1]
        ph1_lbl = f"{spoke_phase2[1]:+.4f} (in-context)" if q1_phase2_already_flipped else f"{spoke_phase2[1]:+.4f}+pi"
        print(
            f"  Q0 CPMG-2 Echo : X_echo1({args.q0_echo_pulse_ns:.0f}ns) BEFORE Q1, X_echo2({args.q0_echo_pulse_ns:.0f}ns) inside Q1 -> t_idle={t_idle:.1f} ns, t_cc={t_cc:.1f} ns (last!)"
        )
        print(f"  Q1/Q2 Phases   : ph2_Q2={spoke_phase2[2]:+.4f}+pi, ph2_Q1={ph1_lbl} ({flux_cz_src})")
        print(f"  Read-only twin : 2-level noisy F = {sim_preview.get('fidelity', 0.0):.4f}")
    elif args.mode == "cz01_interleaved":
        q2_blk = 2.0 * spoke_pulse_map[2] + cz_durations[2]
        t_idle = q2_blk + cnot_dur_use + cz_durations[1] + q1_pad_idle_ns
        t_cc = t_idle + spoke_pulse_map[1]
        print(
            f"  Q1 Interleaved : wraps Q2({q2_blk:.1f}ns)+Q3({cnot_dur_use:.0f}ns)+CZ(0,1)={cz_durations[1]:.2f}ns"
            f"+pad={q1_pad_idle_ns:.1f}ns (t_cc={t_cc:.1f} ns, last!), ph2={spoke_phase2[1]:+.4f} ({flux_cz_src})"
        )
        print(f"  Read-only twin : 2-level noisy F = {sim_preview.get('fidelity', 0.0):.4f}")
    elif args.mode == "cz01_revival":
        t_cc = cz_durations[1] + q1_pad_idle_ns + spoke_pulse_map[1]
        print(
            f"  Q1 Revival CZ  : CZ(0,1)={cz_durations[1]:.2f} ns + idle={q1_pad_idle_ns:.1f} ns "
            f"(t_cc={t_cc:.1f} ns, last!), Q1_pulse={spoke_pulse_map[1]:.1f} ns, ph2={spoke_phase2[1]:+.4f} ({flux_cz_src})"
        )
        print(f"  Read-only twin : 2-level noisy F = {sim_preview.get('fidelity', 0.0):.4f}")
    else:
        print(
            f"  Q1 Fallback CZ : CZ(0,1)={cz_durations[1]:.2f} ns (last), Q1_pulse={spoke_pulse_map[1]:.1f} ns, "
            f"ph2={spoke_phase2[1]:+.4f} | 2-level twin F = {sim_preview.get('fidelity', 0.0):.4f}"
        )
    print(f"  Q3 Selective   : CNOT(0->3) duration = {cnot_dur_use:.1f} ns")
    print(f"  Saved locally  : {out_dir / 'ghz5_v2_circuit.json'}")
    print("=" * 80)

    if args.sim_only or (not args.verify_pop and not args.submit):
        return 0

    device = init_device(dev)
    if device is None:
        return 1

    status_before = device.status()
    pricing = device.pricing()
    q0_const = float(pricing.get("Q0", 600.0))
    q_now = float(status_before["query_cost_total"])
    q_cap = float(status_before.get("query_cost_cap", 5000.0))

    pop_path = out_dir / "ghz5_v2_populations.json"
    need_live_pop = False
    res_pop: Result | None = None
    if args.verify_pop:
        if args.resume and pop_path.exists():
            res_pop, saved_ops, _ = load_experiment(pop_path)
            if int(res_pop.shots) != int(args.pop_shots) or len(saved_ops) != len(ops):
                res_pop = None
                need_live_pop = True
            else:
                print(f"[Resume] Loaded existing ghz5_v2_populations.json (query #{res_pop.query_number}, 0 Q).")
        else:
            need_live_pop = True

    est_pop_cost = 0.0
    est_pop_sec: float | None = 0.0
    if need_live_pop:
        est_pop_cost = float(device.quote(ops, measure=list(ALL_QUBITS), shots=int(args.pop_shots)))
        est_pop_sec = device.quote_time(ops, measure=list(ALL_QUBITS), shots=int(args.pop_shots))
        if est_pop_sec is not None and float(est_pop_sec) >= 120.0:
            print(f"[ABORT] Population query sim time {est_pop_sec:.1f}s >= 120s limit.", file=sys.stderr)
            return 1

    est_submit_cost = TASK_SUBMIT_COST_Q if args.submit else 0.0
    est_submit_sec: float | None = 0.0
    if args.submit:
        est_submit_sec = device.quote_time(ops, measure=list(ALL_QUBITS), shots=100)
        if est_submit_sec is not None and float(est_submit_sec) >= 120.0:
            print(f"[ABORT] Submit sim time {est_submit_sec:.1f}s >= 120s limit.", file=sys.stderr)
            return 1

    total_est_q = est_pop_cost + est_submit_cost
    q_after = q_now + total_est_q
    eff_now = 1.0 / (1.0 + q_now / q0_const)
    eff_after = 1.0 / (1.0 + q_after / q0_const)

    print("\n" + "=" * 80)
    print("GHZ5 v2 Live Execution Quote & Safety Plan")
    print("=" * 80)
    if need_live_pop:
        t_s = f"{est_pop_sec:.2f} s" if est_pop_sec is not None else "n/a"
        print(f"  --verify-pop   : 1 query, {args.pop_shots} shots, est {est_pop_cost:.4f} Q (sim time: {t_s})")
    if args.submit:
        t_s = f"{est_submit_sec:.2f} s" if est_submit_sec is not None else "n/a"
        print(f"  --submit ghz5  : 1 task attempt, {TASK_SUBMIT_COST_Q:.4f} Q (preflight sim time: {t_s})")
    print(f"  Total est cost : {total_est_q:.4f} Q (budget cap --max-q: {args.max_q:.4f} Q)")
    print(f"  Q total        : {q_now:.4f} -> {q_after:.4f} (efficiency {eff_now*100:.2f}% -> {eff_after*100:.2f}%)")
    print("=" * 80)

    if args.dry_run:
        print("[DRY-RUN] 0 Q spent. No live calls executed.")
        return 0
    if total_est_q > float(args.max_q) + 1e-9:
        print(f"[BUDGET GUARD] Estimated cost {total_est_q:.4f} Q exceeds --max-q={args.max_q:.4f} Q.", file=sys.stderr)
        return 2
    if q_after >= q_cap:
        print(f"[CAP GUARD] Projected Q={q_after:.2f} would exceed server cap {q_cap:.2f}.", file=sys.stderr)
        return 2

    if total_est_q > 0.0 and not args.yes:
        ans = input(f"Proceed with live GHZ5 v2 execution (~{total_est_q:.4f} Q)? [y/N]: ").strip().lower()
        if ans not in ("y", "yes"):
            print("Aborted by user (0 Q spent).")
            return 0

    spent = 0.0
    pop_summary: dict[str, Any] | None = None
    submit_summary: dict[str, Any] | None = None

    try:
        if need_live_pop:
            res_pop = device.run(ops, measure=list(ALL_QUBITS), shots=int(args.pop_shots))
            spent += float(res_pop.cost or 0.0)
            save_single_experiment(
                pop_path,
                res_pop,
                ops,
                metadata={"task": "ghz5", "mode": args.mode, "kind": "ghz5_v2_populations"},
            )
        if res_pop is not None:
            pop_summary = analyze_ghz5_v2_populations(res_pop, params)
            print("\n=== Live GHZ5 v2 Z-Basis Populations ===")
            print(
                f"  P(00000) = {pop_summary['p00000']*100:.2f}%, P(11111) = {pop_summary['p11111']*100:.2f}% "
                f"-> P(GHZ) = {pop_summary['ghz_population']*100:.2f}% +/- {pop_summary['ghz_population_se']*100:.2f}%"
            )
            print(f"  Q1 flip errors (01000+10111) = {pop_summary['p_q1_flip_errors']*100:.2f}% (was 14.67% in #206!)")
            print(f"  Top states     : {pop_summary['top_states'][:5]}")

        if args.submit:
            if spent + TASK_SUBMIT_COST_Q > float(args.max_q) + 1e-9:
                raise RuntimeError(
                    f"Spent {spent:.4f} Q + submit {TASK_SUBMIT_COST_Q:.4f} Q exceeds --max-q={args.max_q:.4f} Q."
                )
            attempt = device.submit_task("ghz5", ops)
            spent += float(attempt.get("cost", TASK_SUBMIT_COST_Q))
            qn = attempt.get("query_number")
            task_fname = f"task_ghz5_q{qn}.json" if qn is not None else "task_ghz5_latest.json"
            task_payload = {
                "task_id": "ghz5",
                "score": attempt.get("score"),
                "best_score": attempt.get("best_score"),
                "query_number": qn,
                "cost": attempt.get("cost", TASK_SUBMIT_COST_Q),
                "query_cost_total": attempt.get("query_cost_total"),
                "mode": args.mode,
                "operations": ops,
                "timestamp_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
            }
            save_json_atomic(out_dir / task_fname, sanitize_for_json(task_payload))
            submit_summary = {
                "task_id": "ghz5",
                "score": attempt.get("score"),
                "best_score": attempt.get("best_score"),
                "query_number": qn,
                "file": str(out_dir / task_fname),
            }
            print("\n=== Live GHZ5 v2 Task Submission ===")
            print(
                f"  Query #{qn}: ghz5 F' = {attempt.get('score')} (best = {attempt.get('best_score')}) "
                f"-> saved to {out_dir / task_fname}"
            )
    except ConnectionLost as exc:
        print(f"\n[CONNECTION LOST] {exc}\nDo NOT blindly retry! Check dev.last_queries() and use --resume.", file=sys.stderr)
        return 3
    except RuntimeError as exc:
        print(f"\n[BUDGET GUARD] {exc}", file=sys.stderr)
        return 2
    except QHackError as exc:
        print(f"\n[SERVER ERROR HTTP {exc.status}] {exc.detail}", file=sys.stderr)
        return 1

    summary_path = out_dir / "ghz5_v2_summary.json"
    existing_out: dict[str, Any] = load_json(summary_path) if summary_path.exists() else {}
    qnums: set[int] = set(int(q) for q in existing_out.get("query_numbers", []))
    if pop_summary and pop_summary.get("query_number") is not None:
        qnums.add(int(pop_summary["query_number"]))
    if submit_summary and submit_summary.get("query_number") is not None:
        qnums.add(int(submit_summary["query_number"]))

    merged_summary = {
        "task_id": "ghz5",
        "timestamp_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        "mode": args.mode,
        "last_run_spent_q": round(float(spent), 4),
        "query_numbers": sorted(qnums),
        "sources": sources,
        "populations": pop_summary if pop_summary is not None else existing_out.get("populations"),
        "submission": submit_summary if submit_summary is not None else existing_out.get("submission"),
    }
    save_json_atomic(summary_path, sanitize_for_json(merged_summary))

    status_after = device.status()
    print(
        f"\nSaved summary  : {summary_path}\n"
        f"Spent this run : {spent:.4f} Q | Total Q = {float(status_after['query_cost_total']):.4f} "
        f"| Efficiency = {float(status_after['efficiency']) * 100:.2f}%"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
