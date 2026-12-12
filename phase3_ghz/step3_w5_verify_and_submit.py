"""Phase 3 Step 3 — Native Partial-iSWAP `w5` Builder, Verification & Task Submission.

Builds the 13-operation native flux-tuned partial-iSWAP `w5` circuit STRICTLY from
real measured hardware calibrations (NEVER alters any parameter based on simulator outputs):
  - `q0_freq` and `q0_amp` from `high_fidelity_cal_summary.json` (or explicit CLI overrides)
  - `w5_exchange` resonance fluxes (`phi_res`) and transverse couplings (`g_mhz`) from
    `high_fidelity_cal_summary.json` (or explicit CLI overrides)

Modes:
  1. `--sim-only` (0 Q, zero network calls):
     Builds the exact measured circuit, runs a read-only offline digital-twin sanity check
     using the measured parameters, and saves `w5_circuit.json` + `w5_sim_preview.json`.
  2. `--verify-pop` (1 query, default 150 shots, ~0.8-1.0 Q):
     Measures all 5 qubits in the Z basis to confirm balanced ~20% populations on the
     five one-hot states (`10000, 01000, 00100, 00010, 00001`), low `P(00000)`, and low
     multi-excitation leakage. Saves `w5_populations.json` (dashboard `experiment` format).
  3. `--submit` (OFF by default, 5.0 Q):
     Calls `dev.submit_task("w5", ops)` after free preflight `quote()` + `quote_time() < 120 s`
     + `--max-q` check + interactive `[y/N]` confirmation. Saves `task_w5_q<N>.json` in exact
     `dashboard/parser.py` Case 5 (`task_submission`) format.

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
    parse_pair_float_map,
    resolve_q0_prereq,
)
from phase3_ghz.simulator import (
    DIM,
    N_QUBITS,
    W5_BASIS_INDICES,
    W5_TREES,
    ChipModel,
    bitstring_of,
    build_w5_iswap_ops,
    simulate_ops,
    w5_fidelity,
)
from qhack_client import ConnectionLost, Device, QHackError, Result

DEFAULT_OUTPUT_DIR = Path("results/phase3_ghz/w5_run_01")
DEFAULT_CAL_SUMMARY = Path("results/phase3_ghz/high_fidelity_cal") / DEFAULT_CAL_SUMMARY_NAME
DEFAULT_COHERENCE_SUMMARY = Path("results/phase2/run_01/step3_coherence_long/coherence_summary.json")
DEFAULT_CZ_TOPOLOGY = Path("results/phase2/run_01/step1_cz_topology/cz_topology_summary.json")
DEFAULT_MAX_Q = 8.0
TASK_SUBMIT_COST_Q = 5.0


def parse_pair_positive_float_map(raw: str | None, *, label: str) -> dict[tuple[int, int], float]:
    """Parse `'0-1:2.5,0-3:4.1'` into `{(a, b): positive_float}`."""
    if not raw or not str(raw).strip():
        return {}
    out: dict[tuple[int, int], float] = {}
    for tok in str(raw).split(","):
        s = tok.strip()
        if not s:
            continue
        if ":" not in s or "-" not in s:
            raise ValueError(f"Invalid {label} token {s!r}; expected 'a-b:val'")
        p_str, v_str = s.split(":", 1)
        a_s, b_s = p_str.split("-", 1)
        a, b = int(a_s.strip()), int(b_s.strip())
        v = float(v_str.strip())
        if a == b or a not in range(5) or b not in range(5):
            raise ValueError(f"Invalid qubit pair ({a},{b}) in {label}")
        if not math.isfinite(v) or v <= 0.0:
            raise ValueError(f"Value for ({a},{b}) in {label} must be finite and > 0, got {v}")
        out[(a, b)] = v
    return out


def extract_measured_w5_edges(
    cal_summary: Mapping[str, Any],
    *,
    required_edges: Sequence[tuple[int, int]],
    cli_flux_overrides: Mapping[tuple[int, int], float] | None = None,
    cli_g_overrides: Mapping[tuple[int, int], float] | None = None,
    cli_idle_overrides: Mapping[tuple[int, int], float] | None = None,
) -> dict[tuple[int, int], dict[str, Any]]:
    """Load strictly measured `w5_exchange` edge calibrations (plus explicit CLI overrides).

    Never invents or fits parameters from a simulator; raises RuntimeError if any required
    spanning-tree edge lacks a measured resonance flux or measured coupling/duration.
    """
    fl_ov = dict(cli_flux_overrides or {})
    g_ov = dict(cli_g_overrides or {})
    t_ov = dict(cli_idle_overrides or {})

    w5_block = cal_summary.get("tasks", {}).get("w5_exchange", {})
    if not isinstance(w5_block, dict):
        w5_block = {}

    flux_by_pair: dict[tuple[int, int], tuple[float, str]] = {}
    time_by_pair: dict[tuple[int, int], tuple[float, float | None, str]] = {}

    for key, entry in w5_block.items():
        if not isinstance(entry, dict):
            continue
        pr = entry.get("pair")
        if not (isinstance(pr, list) and len(pr) == 2):
            continue
        pair = (int(pr[0]), int(pr[1]))
        mode = str(entry.get("mode", ""))
        if mode == "flux" and entry.get("best_flux") is not None:
            flux_by_pair[pair] = (float(entry["best_flux"]), f"cal_summary:{key}.best_flux")
        elif mode == "time":
            fit = entry.get("fit")
            phi_used = entry.get("phi_res_est")
            if isinstance(fit, dict) and fit.get("g_mhz") is not None:
                g_val = float(fit["g_mhz"])
                amp_val = float(fit.get("amplitude", 1.0))
                # Reject low-contrast / off-resonant / non-swapping fits (e.g. A < 0.50)
                if math.isfinite(g_val) and g_val > 0.0 and amp_val >= 0.50:
                    time_by_pair[pair] = (
                        g_val,
                        float(phi_used) if phi_used is not None else None,
                        f"cal_summary:{key}.fit.g_mhz",
                    )

    edges_out: dict[tuple[int, int], dict[str, Any]] = {}
    missing: list[str] = []

    for src, dst in required_edges:
        pair = (int(src), int(dst))
        rev = (int(dst), int(src))

        # Determine measured resonance flux (priority: CLI override > time-scan phi_res_est > flux-scan best_flux)
        phi_val: float | None = None
        phi_src = ""
        tuned_q = pair[0]
        if pair in fl_ov:
            phi_val, phi_src = float(fl_ov[pair]), "cli:--edge-flux"
        elif rev in fl_ov:
            phi_val, phi_src, tuned_q = float(fl_ov[rev]), "cli:--edge-flux", rev[0]
        elif pair in time_by_pair and time_by_pair[pair][1] is not None:
            phi_val, phi_src = float(time_by_pair[pair][1]), "cal_summary:time_phi_res_est"
        elif rev in time_by_pair and time_by_pair[rev][1] is not None:
            phi_val, phi_src, tuned_q = float(time_by_pair[rev][1]), "cal_summary:time_phi_res_est", rev[0]
        elif pair in flux_by_pair:
            phi_val, phi_src = flux_by_pair[pair]
        elif rev in flux_by_pair:
            phi_val, phi_src = flux_by_pair[rev]
            tuned_q = rev[0]

        # Determine measured g_mhz or explicit idle_ns override
        idle_val: float | None = None
        g_val: float | None = None
        rate_src = ""
        if pair in t_ov:
            idle_val, rate_src = float(t_ov[pair]), "cli:--edge-idle-ns"
        elif rev in t_ov:
            idle_val, rate_src = float(t_ov[rev]), "cli:--edge-idle-ns"

        if pair in g_ov:
            g_val, rate_src = float(g_ov[pair]), rate_src or "cli:--edge-g-mhz"
        elif rev in g_ov:
            g_val, rate_src = float(g_ov[rev]), rate_src or "cli:--edge-g-mhz"
        elif pair in time_by_pair:
            g_val = time_by_pair[pair][0]
            rate_src = rate_src or time_by_pair[pair][2]
        elif rev in time_by_pair:
            g_val = time_by_pair[rev][0]
            rate_src = rate_src or time_by_pair[rev][2]

        if phi_val is None or (g_val is None and idle_val is None):
            missing.append(f"{src}-{dst} (phi={'OK' if phi_val is not None else 'MISSING'}, g/idle={'OK' if (g_val or idle_val) else 'MISSING'})")
            continue

        rec: dict[str, Any] = {
            "tuned_qubit": tuned_q,
            "phi_res": float(phi_val),
            "phi_source": phi_src,
            "rate_source": rate_src,
        }
        if g_val is not None:
            rec["g_mhz"] = float(g_val)
        if idle_val is not None:
            rec["idle_ns"] = float(idle_val)
        edges_out[pair] = rec

    if missing:
        raise RuntimeError(
            "Missing measured `w5_exchange` calibrations for spanning-tree edge(s): "
            + ", ".join(missing)
            + ". Run `phase3_ghz/high_fidelity_cal.py --task w5_exchange` first (or pass explicit "
            "`--edge-flux` and `--edge-g-mhz`/`--edge-idle-ns`)."
        )

    return edges_out


def analyze_w5_populations(
    res: Result,
    params: Mapping[int, Mapping[str, Any]],
    *,
    top_k: int = 8,
) -> dict[str, Any]:
    """Classify all 5 qubits shot-by-shot and compute W5 one-hot population metrics."""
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

    per_qubit = {f"q{q}": round(float(probs[W5_BASIS_INDICES[q]]), 5) for q in ALL_QUBITS}
    per_vals = [float(probs[i]) for i in W5_BASIS_INDICES]
    p_one_hot = float(sum(per_vals))
    p_one_hot_se = math.sqrt(max(p_one_hot * (1.0 - p_one_hot), 1e-9) / max(n_shots, 1))
    p00000 = float(probs[0])
    w5_set = set(W5_BASIS_INDICES)
    p_multi_exc = float(sum(float(probs[i]) for i in range(1, DIM) if i not in w5_set))

    # Ideal uniform overlap upper bound from diagonal populations alone: (sum_k sqrt(p_k))^2 / 5
    diag_fidelity_upper_bound = float((sum(math.sqrt(max(p, 0.0)) for p in per_vals) ** 2) / 5.0)
    balance_spread = float(max(per_vals) - min(per_vals))

    top_idx = np.argsort(probs)[::-1][:top_k]
    top_states = [
        {
            "bitstring": bitstring_of(int(i)),
            "prob": round(float(probs[int(i)]), 5),
            "count": int(counts[int(i)]),
            "is_w5_basis": int(i) in w5_set,
        }
        for i in top_idx
        if int(counts[int(i)]) > 0
    ]

    return {
        "shots": n_shots,
        "query_number": getattr(res, "query_number", None),
        "p_one_hot": round(p_one_hot, 5),
        "p_one_hot_se": round(p_one_hot_se, 5),
        "diag_fidelity_upper_bound": round(diag_fidelity_upper_bound, 5),
        "balance_spread": round(balance_spread, 5),
        "per_qubit_probs": per_qubit,
        "p00000": round(p00000, 5),
        "p_multi_exc": round(p_multi_exc, 5),
        "top_states": top_states,
    }


def _extract_operations_duration_ns(ops: Sequence[Mapping[str, Any]]) -> float:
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
        description="Build, verify, and submit the native partial-iSWAP `w5` state from measured calibrations."
    )
    ap.add_argument("--summary", type=Path, default=DEFAULT_SUMMARY, help="Phase 1 summary JSON.")
    ap.add_argument("--zz-summary", type=Path, default=DEFAULT_ZZ_SUMMARY, help="Phase 1 Q0-Q3 ZZ summary JSON.")
    ap.add_argument("--q3-recal", type=Path, default=DEFAULT_Q3_RECAL, help="Phase 2 Step 2 Q3 recal summary JSON.")
    ap.add_argument(
        "--coherence-summary",
        type=Path,
        default=DEFAULT_COHERENCE_SUMMARY,
        help="Phase 2 Step 3 coherence summary JSON (for read-only twin preview).",
    )
    ap.add_argument(
        "--cz-topology",
        type=Path,
        default=DEFAULT_CZ_TOPOLOGY,
        help="Phase 2 Step 1 CZ topology summary JSON.",
    )
    ap.add_argument(
        "--flux-summary",
        type=Path,
        default=DEFAULT_FLUX_SUMMARY,
        help="Phase 2 Step 6 flux summary JSON (for read-only twin preview).",
    )
    ap.add_argument(
        "--leakage-summary",
        type=Path,
        default=DEFAULT_LEAKAGE_SUMMARY,
        help="Phase 2 Step 7 leakage summary JSON (for read-only twin preview).",
    )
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
        "--tree",
        choices=tuple(sorted(W5_TREES.keys())),
        default="star_q4_q3_q2_q1",
        help="Spanning tree schedule (default: star_q4_q3_q2_q1).",
    )
    ap.add_argument("--q0-freq", type=float, default=None, help="Explicit measured Q0 frequency (GHz).")
    ap.add_argument("--q0-pi-amp", type=float, default=None, help="Explicit measured Q0 pi_amp.")
    ap.add_argument("--q0-drag", type=float, default=0.0, help="Q0 DRAG in ns (default: 0.0).")
    ap.add_argument(
        "--edge-flux",
        type=str,
        default=None,
        help="Explicit measured resonance fluxes e.g. '0-4:0.193,0-3:0.103,0-2:0.168,0-1:0.143'.",
    )
    ap.add_argument(
        "--edge-g-mhz",
        type=str,
        default=None,
        help="Explicit measured XY couplings g in MHz e.g. '0-4:3.5,0-3:5.0,0-2:3.0,0-1:2.0'.",
    )
    ap.add_argument(
        "--edge-idle-ns",
        type=str,
        default=None,
        help="Optional explicit measured swap durations in ns e.g. '0-4:21.1,0-3:16.7,0-2:32.6,0-1:62.5'.",
    )
    ap.add_argument("--sim-only", action="store_true", help="Run 0-Q offline preview only (no network calls).")
    ap.add_argument("--verify-pop", action="store_true", help="Run 1 live Z-population check (~0.8-1.0 Q).")
    ap.add_argument("--pop-shots", type=int, default=150, help="Shots for --verify-pop (default: 150, min 100).")
    ap.add_argument("--submit", action="store_true", help="Submit `w5` circuit via dev.submit_task (5.0 Q).")
    ap.add_argument("--dry-run", "--dry", dest="dry_run", action="store_true", help="Quote & validate at 0 Q.")
    ap.add_argument("--resume", action="store_true", help="Reuse existing saved w5_populations.json if present.")
    ap.add_argument("--max-q", type=float, default=DEFAULT_MAX_Q, help=f"Max Q budget guard (default: {DEFAULT_MAX_Q}).")
    ap.add_argument("--yes", action="store_true", help="Skip interactive [y/N] prompt.")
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
    if abs(float(args.q0_drag)) > 5.0:
        print(f"Error: --q0-drag must be in [-5, 5] ns, got {args.q0_drag}", file=sys.stderr)
        return 1

    # Load base Phase 1 + Q3 calibrations (read-only)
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

    tree_steps = W5_TREES[args.tree]
    required_edges = [(s, t) for s, t, _ in tree_steps]

    try:
        q0_f, q0_pi, f_src, a_src = resolve_q0_prereq(
            cal_summary,
            cli_freq=args.q0_freq,
            cli_pi_amp=args.q0_pi_amp,
            require_freq=True,
            require_amp=True,
            task_name="step3_w5",
        )
        edge_cals = extract_measured_w5_edges(
            cal_summary,
            required_edges=required_edges,
            cli_flux_overrides=parse_pair_float_map(args.edge_flux),
            cli_g_overrides=parse_pair_positive_float_map(args.edge_g_mhz, label="--edge-g-mhz"),
            cli_idle_overrides=parse_pair_positive_float_map(args.edge_idle_ns, label="--edge-idle-ns"),
        )
        ops, step_records = build_w5_iswap_ops(
            q0_freq_ghz=float(q0_f),
            q0_pi_amp=float(q0_pi),
            edge_cals=edge_cals,
            tree=args.tree,
            q0_drag_ns=float(args.q0_drag),
            pulse_ns=PULSE_NS,
        )
    except (ValueError, RuntimeError, KeyError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if len(ops) > 25:
        print(f"Error: W5 circuit has {len(ops)} ops (> 25 safe limit).", file=sys.stderr)
        return 1

    total_dur_ns = _extract_operations_duration_ns(ops)
    if total_dur_ns > 70_200.0:
        print(f"Error: W5 circuit duration {total_dur_ns:.1f} ns exceeds 70.2 us safe limit.", file=sys.stderr)
        return 1

    # Read-only offline digital-twin preview (NEVER alters any parameter in `ops`!)
    model = ChipModel.from_measured_results(
        summary_path=resolve_path(args.summary),
        zz_summary_path=resolve_path(args.zz_summary),
        q3_recal_path=resolve_path(args.q3_recal),
        coherence_summary_path=resolve_path(args.coherence_summary),
        cz_topology_path=resolve_path(args.cz_topology),
        high_fidelity_cal_path=cal_path if cal_path.exists() else None,
        flux_summary_path=resolve_path(args.flux_summary),
        leakage_summary_path=resolve_path(args.leakage_summary),
    )
    model.freqs_ghz[0] = float(q0_f)
    model.pi_amps[0] = float(q0_pi)
    model.qubit_drag_ns[0] = float(args.q0_drag)
    for rec in step_records:
        pr = (min(rec["source_qubit"], rec["target_qubit"]), max(rec["source_qubit"], rec["target_qubit"]))
        model.xy_coupling_mhz[pr] = float(rec["g_mhz"])

    sim_ideal = simulate_ops(ops, model, dt_ns=1.0, include_decoherence=False)
    sim_noisy = simulate_ops(ops, model, dt_ns=1.0, include_decoherence=True)
    fid_ideal = w5_fidelity(sim_ideal["rho"])
    fid_noisy = w5_fidelity(sim_noisy["rho"])

    out_dir = resolve_path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    circuit_payload = {
        "task_id": "w5",
        "timestamp_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        "tree": args.tree,
        "n_operations": len(ops),
        "total_duration_ns": round(total_dur_ns, 3),
        "q0_freq_ghz": float(q0_f),
        "q0_freq_source": f_src,
        "q0_pi_amp": float(q0_pi),
        "q0_amp_source": a_src,
        "q0_drag_ns": float(args.q0_drag),
        "swap_steps": step_records,
        "edge_sources": {
            f"{a}-{b}": {
                "phi_source": info["phi_source"],
                "rate_source": info["rate_source"],
            }
            for (a, b), info in edge_cals.items()
        },
        "operations": ops,
    }
    save_json_atomic(out_dir / "w5_circuit.json", sanitize_for_json(circuit_payload))

    preview_payload = {
        "timestamp_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        "cost_q": 0.0,
        "note": "Read-only offline digital-twin sanity check; NO hardware parameters were altered by the simulator.",
        "tree": args.tree,
        "n_operations": len(ops),
        "total_duration_ns": round(total_dur_ns, 3),
        "unitary_ideal": fid_ideal,
        "noisy_preview": fid_noisy,
    }
    save_json_atomic(out_dir / "w5_sim_preview.json", sanitize_for_json(preview_payload))

    print("=" * 80)
    print(f"Artifact X-5 Native Partial-iSWAP `w5` Circuit ({args.tree})")
    print("=" * 80)
    print(f"  Operations     : {len(ops)} ops, total duration = {total_dur_ns:.2f} ns")
    print(f"  Q0 calibration : f0 = {q0_f:.6f} GHz ({f_src}), pi_amp = {q0_pi:.5f} ({a_src}), drag = {args.q0_drag:+.3f} ns")
    for s in step_records:
        print(
            f"  Swap Q{s['source_qubit']}->Q{s['target_qubit']} (frac={s['swap_fraction']:.4f}, theta={s['theta_rad']:.4f} rad): "
            f"flux(Q{s['tuned_qubit']})={s['phi_res']:+.5f}, g={s['g_mhz']:.3f} MHz, idle={s['idle_ns']:.2f} ns"
        )
    print(
        f"  Read-only twin : ideal F = {fid_ideal['fidelity']:.5f} (P_one_hot={fid_ideal['p_one_hot']:.4f}) | "
        f"noisy F = {fid_noisy['fidelity']:.5f} (P_one_hot={fid_noisy['p_one_hot']:.4f})"
    )
    print(f"  Saved locally  : {out_dir / 'w5_circuit.json'} & {out_dir / 'w5_sim_preview.json'}")
    print("=" * 80)

    if args.sim_only or (not args.verify_pop and not args.submit):
        if not args.sim_only:
            print("Neither --verify-pop nor --submit was requested; exiting after 0-Q offline preview.")
        return 0

    device = init_device(dev)
    if device is None:
        return 1

    # Free preflight quote & time check (always runs even for --submit!)
    status_before = device.status()
    pricing = device.pricing()
    q0_const = float(pricing.get("Q0", 600.0))
    q_now = float(status_before["query_cost_total"])
    q_cap = float(status_before.get("query_cost_cap", 5000.0))

    pop_path = out_dir / "w5_populations.json"
    need_live_pop = False
    res_pop: Result | None = None
    if args.verify_pop:
        if args.resume and pop_path.exists():
            res_pop, saved_ops, _ = load_experiment(pop_path)
            if int(res_pop.shots) != int(args.pop_shots) or len(saved_ops) != len(ops):
                print("Resume mismatch on w5_populations.json; will re-run.", file=sys.stderr)
                res_pop = None
                need_live_pop = True
            else:
                print(f"[Resume] Loaded existing w5_populations.json (query #{res_pop.query_number}, 0 Q).")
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
        # Free preflight simulation-time check on the exact operations list
        est_submit_sec = device.quote_time(ops, measure=list(ALL_QUBITS), shots=100)
        if est_submit_sec is not None and float(est_submit_sec) >= 120.0:
            print(f"[ABORT] Submit circuit sim time {est_submit_sec:.1f}s >= 120s limit.", file=sys.stderr)
            return 1

    total_est_q = est_pop_cost + est_submit_cost
    q_after = q_now + total_est_q
    eff_now = 1.0 / (1.0 + q_now / q0_const)
    eff_after = 1.0 / (1.0 + q_after / q0_const)

    print("\n" + "=" * 80)
    print("W5 Live Execution Quote & Safety Plan")
    print("=" * 80)
    if need_live_pop:
        t_s = f"{est_pop_sec:.2f} s" if est_pop_sec is not None else "n/a"
        print(f"  --verify-pop   : 1 query, {args.pop_shots} shots, est {est_pop_cost:.4f} Q (sim time: {t_s})")
    if args.submit:
        t_s = f"{est_submit_sec:.2f} s" if est_submit_sec is not None else "n/a"
        print(f"  --submit w5    : 1 task attempt, {TASK_SUBMIT_COST_Q:.4f} Q (preflight sim time: {t_s})")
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
        ans = input(f"Proceed with live W5 execution (~{total_est_q:.4f} Q)? [y/N]: ").strip().lower()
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
                metadata={"task": "w5", "tree": args.tree, "kind": "w5_populations"},
            )

        if res_pop is not None:
            pop_summary = analyze_w5_populations(res_pop, qparams)
            print("\n=== Live W5 Z-Basis Populations ===")
            print(
                f"  P(one-hot)     = {pop_summary['p_one_hot']*100:.2f}% +/- {pop_summary['p_one_hot_se']*100:.2f}% "
                f"(diag F upper bound = {pop_summary['diag_fidelity_upper_bound']:.4f})"
            )
            print(f"  Per-qubit P(1) = {pop_summary['per_qubit_probs']} (spread = {pop_summary['balance_spread']*100:.2f}%)")
            print(f"  P(00000)       = {pop_summary['p00000']*100:.2f}% | P(multi-exc) = {pop_summary['p_multi_exc']*100:.2f}%")

        if args.submit:
            if spent + TASK_SUBMIT_COST_Q > float(args.max_q) + 1e-9:
                raise RuntimeError(
                    f"Spent {spent:.4f} Q + submit {TASK_SUBMIT_COST_Q:.4f} Q exceeds --max-q={args.max_q:.4f} Q."
                )
            attempt = device.submit_task("w5", ops)
            spent += float(attempt.get("cost", TASK_SUBMIT_COST_Q))
            qn = attempt.get("query_number")
            task_fname = f"task_w5_q{qn}.json" if qn is not None else "task_w5_latest.json"
            task_payload = {
                "task_id": "w5",
                "score": attempt.get("score"),
                "best_score": attempt.get("best_score"),
                "query_number": qn,
                "cost": attempt.get("cost", TASK_SUBMIT_COST_Q),
                "query_cost_total": attempt.get("query_cost_total"),
                "tree": args.tree,
                "operations": ops,
                "timestamp_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
            }
            save_json_atomic(out_dir / task_fname, sanitize_for_json(task_payload))
            submit_summary = {
                "task_id": "w5",
                "score": attempt.get("score"),
                "best_score": attempt.get("best_score"),
                "query_number": qn,
                "file": str(out_dir / task_fname),
            }
            print("\n=== Live W5 Task Submission ===")
            print(
                f"  Query #{qn}: w5 F' = {attempt.get('score')} (best = {attempt.get('best_score')}) "
                f"-> saved to {out_dir / task_fname}"
            )
    except ConnectionLost as exc:
        print(
            f"\n[CONNECTION LOST] {exc}\n"
            f"Do NOT blindly retry! Check dev.last_queries() and re-run with --resume.",
            file=sys.stderr,
        )
        return 3
    except RuntimeError as exc:
        print(f"\n[BUDGET GUARD] {exc}", file=sys.stderr)
        return 2
    except QHackError as exc:
        print(f"\n[SERVER ERROR HTTP {exc.status}] {exc.detail}", file=sys.stderr)
        return 1

    # Non-destructive merge into w5_verify_summary.json
    summary_path = out_dir / "w5_verify_summary.json"
    existing_out: dict[str, Any] = load_json(summary_path) if summary_path.exists() else {}
    qnums: set[int] = set(int(q) for q in existing_out.get("query_numbers", []))
    if pop_summary and pop_summary.get("query_number") is not None:
        qnums.add(int(pop_summary["query_number"]))
    if submit_summary and submit_summary.get("query_number") is not None:
        qnums.add(int(submit_summary["query_number"]))

    merged_summary = {
        "task_id": "w5",
        "timestamp_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        "tree": args.tree,
        "last_run_spent_q": round(float(spent), 4),
        "query_numbers": sorted(qnums),
        "sources": sources,
        "sim_preview_noisy_fidelity": round(float(fid_noisy["fidelity"]), 5),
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
