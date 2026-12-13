"""Phase 3 Step 6 — Parametric Flux-Dependent T1(phi) / Swap Spectroscopy Scan.

Hunts for hidden resonant TLS defects, Purcell / resonator loss hotspots, or
flux-dependent extra decay (`type: "extra_decay"`) across phi in [-0.5, 0.5]
for all 5 qubits of Artifact X-5 while respecting Q0/Q3 isolation and avoiding
qubit-qubit resonant swap crossings.

Groups (selectable independently via `--groups`):
  - `spokes` (Q1, Q2, Q4 in parallel): mutually uncoupled and below Q0/Q3 ->
      ZERO inter-qubit crossings at any flux phi in [-0.5, +0.5]!
  - `q0`     (Q0 isolated, Q3=|0>): monitors all 5 qubits so any accidental
      Q0->Q{1,2,4} swap is cleanly distinguished from dark TLS/Purcell loss.
  - `q3`     (Q3 isolated, Q0=|0>): monitors all 5 qubits so any Q3->Q4 swap
      is cleanly distinguished from dark TLS/Purcell loss.

NEVER executes charged server calls on `--dry-run`. Always quotes first, checks
`--max-q`, aborts locally if estimated runtime >= 120 s, and prompts `[y/N]`
unless `--yes` is passed. Pure Python stdlib + NumPy.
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
    ALL_QUBITS,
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
from qhack_client import ConnectionLost, Device, QHackError, idle, pulse, set_flux

DEFAULT_PHASE1_SUMMARY = Path("results/phase1/run_01/phase1_summary.json")
DEFAULT_ZZ_SUMMARY = Path("results/phase1/run_01/q0_q3_zz/q0_q3_zz_summary.json")
DEFAULT_Q3_RECAL = Path("results/phase2/run_01/step2_q3_recal/q3_recal_summary.json")
DEFAULT_COHERENCE_SUMMARY = Path("results/phase2/run_01/step3_coherence_long/coherence_summary.json")
DEFAULT_CAL_SUMMARY = DEFAULT_HFC_DIR / DEFAULT_CAL_SUMMARY_NAME
DEFAULT_OUTPUT_DIR = Path("results/phase3_ghz/step6_t1_flux_scan")

ALL_GROUPS: tuple[str, ...] = ("spokes", "q0", "q3")
GROUP_QUBITS: dict[str, tuple[int, ...]] = {
    "spokes": (1, 2, 4),
    "q0": (0,),
    "q3": (3,),
}

# Safely avoids all known XY swap resonances (Q0: 0.155, 0.183, 0.211; Q3: 0.179)
# while spanning shallow slope -> steep slope -> lower sweet spot (0.50).
DEFAULT_FLUXES: tuple[float, ...] = (0.12, 0.25, 0.35, 0.45, 0.50)
DEFAULT_IDLE_NS: float = 10000.0
DEFAULT_MAX_Q: float = 4.5

# Calibrated SQUID asymmetries & anharmonicities (GHz) for frequency predictions
SQUID_D_DEFAULT: dict[int, float] = {
    0: 0.3811,
    1: 0.552,
    2: 0.508,
    3: 0.3517,
    4: 0.601,
}
ALPHA_GHZ_DEFAULT: dict[int, float] = {
    0: -0.2138,
    1: -0.2555,
    2: -0.2198,
    3: -0.1991,
    4: -0.1856,
}

# Verified XY-coupled neighbors and known swap resonance fluxes (for crossing warnings)
XY_NEIGHBORS: dict[int, tuple[int, ...]] = {
    0: (1, 2, 4),
    1: (0,),
    2: (0,),
    3: (4,),
    4: (0, 3),
}
KNOWN_SWAP_FLUXES: dict[int, tuple[tuple[int, float], ...]] = {
    0: ((1, 0.1550), (2, 0.1826), (4, 0.2108)),
    1: (),
    2: (),
    3: ((4, 0.1787),),
    4: (),
}
CROSSING_GUARD_PHI: float = 0.008

# Empirically calibrated anomalous |1> -> |0> readout relaxation probabilities (MLE)
ANOMALOUS_RO_P10: dict[int, float] = {
    0: 0.0864,
    1: 0.0363,
    2: 0.0088,
    3: 0.0051,
    4: 0.0162,
}


def predict_squid_freq_ghz(q: int, phi: float, f_max_ghz: float) -> float:
    """Predict qubit 0->1 frequency (GHz) at flux `phi` using the calibrated SQUID law."""
    d = float(SQUID_D_DEFAULT[q])
    alpha = float(ALPHA_GHZ_DEFAULT[q])
    c = math.cos(math.pi * float(phi))
    s = math.sin(math.pi * float(phi))
    factor = (c * c + (d * d) * (s * s)) ** 0.25
    return float((float(f_max_ghz) - alpha) * factor + alpha)


def find_near_crossings(qubits: Sequence[int], fluxes: Sequence[float]) -> list[str]:
    """Return human-readable warnings for any flux close to a known XY swap resonance."""
    warnings: list[str] = []
    for q in qubits:
        for nb, phi_res in KNOWN_SWAP_FLUXES.get(int(q), ()):
            for phi in fluxes:
                if abs(abs(float(phi)) - phi_res) <= CROSSING_GUARD_PHI:
                    warnings.append(
                        f"Q{q} at phi={phi:+.4f} is within +/-{CROSSING_GUARD_PHI:.3f} of Q{q}<->Q{nb} "
                        f"XY resonance (phi_res={phi_res:.4f}); spectator P1(Q{nb}) will flag any swap."
                    )
    return warnings


def parse_flux_list(raw: str, *, include_zero: bool = False) -> list[float]:
    """Parse and validate a comma-separated list of flux values strictly within [-0.5, 0.5]."""
    vals: list[float] = []
    for tok in str(raw).split(","):
        tok = tok.strip()
        if not tok:
            continue
        v = float(tok)
        if not math.isfinite(v) or abs(v) > 0.5 + 1e-12:
            raise ValueError(f"Flux value must be finite and in [-0.5, 0.5], got {v!r}")
        v = max(-0.5, min(0.5, v))
        vals.append(round(v, 6))
    if include_zero and all(abs(x) > 1e-9 for x in vals):
        vals.insert(0, 0.0)
    if not vals:
        raise ValueError("Flux list must contain at least one flux value.")
    # Deduplicate while preserving order
    dedup: list[float] = []
    for v in vals:
        if all(not math.isclose(v, u, abs_tol=1e-9) for u in dedup):
            dedup.append(v)
    return dedup


def load_baseline_t1_us(
    coherence_summary_path: Path | None,
    phase1_summary_path: Path,
) -> dict[int, tuple[float, float]]:
    """Load baseline T1(phi=0) [us] and SE for Q0..Q4 from step3 coherence (fallback phase1)."""
    out: dict[int, tuple[float, float]] = {}
    p1 = load_json(resolve_path(phase1_summary_path))
    coh: dict[str, Any] = {}
    if coherence_summary_path is not None:
        cp = resolve_path(coherence_summary_path)
        if cp.exists():
            coh = load_json(cp)
    for q in ALL_QUBITS:
        qs = str(q)
        if isinstance(coh.get("qubits"), dict) and qs in coh["qubits"] and "t1_us" in coh["qubits"][qs]:
            qd = coh["qubits"][qs]
            out[q] = (float(qd["t1_us"]), float(qd.get("t1_err_us", 10.0)))
        else:
            qd = p1["qubits"][qs]
            out[q] = (float(qd["t1_us"]), float(qd.get("t1_err_us", 10.0)))
    return out


def build_t1_flux_group(
    group_name: str,
    qparams: Mapping[int, Mapping[str, Any]],
    *,
    q0_freq_ghz: float,
    q0_pi_amp: float,
    fluxes: Sequence[float],
    idle_ns: float = DEFAULT_IDLE_NS,
    measure_target_only: bool = False,
) -> dict[str, Any]:
    """Build sweep specs for one isolated T1(phi) group (`spokes`, `q0`, or `q3`)."""
    if group_name not in GROUP_QUBITS:
        raise ValueError(f"Unknown group {group_name!r}; expected one of {ALL_GROUPS}")
    t_idle = float(idle_ns)
    if not math.isfinite(t_idle) or t_idle <= 0.0:
        raise ValueError(f"idle_ns must be finite and > 0 (never emit idle(0)), got {idle_ns!r}")

    target_qubits = list(GROUP_QUBITS[group_name])
    if 0 in target_qubits and 3 in target_qubits:
        raise AssertionError("Q0 and Q3 must NEVER be excited simultaneously during T1(phi) sweeps!")

    specs: list[dict[str, Any]] = []
    for phi_raw in fluxes:
        phi = float(phi_raw)
        if not math.isfinite(phi) or abs(phi) > 0.5:
            raise ValueError(f"Flux out of hardware bounds [-0.5, 0.5]: {phi!r}")
        ops: list[dict[str, Any]] = []
        pred_freqs: dict[str, float] = {}
        for q in target_qubits:
            if q == 0:
                fq = float(q0_freq_ghz)
                amp = clamp_amp(float(q0_pi_amp))
            else:
                fq = float(qparams[q]["freq_ghz"])
                amp = clamp_amp(float(qparams[q]["pi_amp"]))
            ops.append(pulse(q, amp, fq, PULSE_NS, phase_rad=0.0, drag=0.0))
            pred_freqs[str(q)] = round(predict_squid_freq_ghz(q, phi, fq), 5)

        if abs(phi) > 1e-12:
            for q in target_qubits:
                ops.append(set_flux(q, round(phi, 6)))
        ops.append(idle(round(t_idle, 3)))
        if abs(phi) > 1e-12:
            for q in target_qubits:
                ops.append(set_flux(q, 0.0))

        total_dur_ns = len(target_qubits) * PULSE_NS + t_idle
        if total_dur_ns > 200000.0:
            raise ValueError(f"Circuit duration {total_dur_ns:.1f} ns exceeds 200 us hardware limit.")

        specs.append(
            {
                "x": round(phi, 6),
                "ops": ops,
                "measure": list(target_qubits) if measure_target_only else list(ALL_QUBITS),
                "point_meta": {
                    "task": "t1_flux_scan",
                    "group": group_name,
                    "target_qubits": target_qubits,
                    "phi": round(phi, 6),
                    "idle_ns": round(t_idle, 3),
                    "pred_freq_ghz": pred_freqs,
                },
            }
        )

    return {
        "filename": f"t1_flux_{group_name}.json",
        "axis_name": "fluxes",
        "axis_values": [round(float(x), 6) for x in fluxes],
        "specs": specs,
        "metadata": {
            "task": "t1_flux_scan",
            "group": group_name,
            "target_qubits": target_qubits,
            "idle_ns": round(t_idle, 3),
            "fluxes": [round(float(x), 6) for x in fluxes],
        },
    }


def analyze_t1_flux_group(
    group_name: str,
    pts: Sequence[dict[str, Any]],
    qparams: Mapping[int, Mapping[str, Any]],
    baseline_t1: Mapping[int, tuple[float, float]],
    *,
    q0_freq_ghz: float,
    idle_ns: float,
    dip_z_threshold: float = 3.0,
    dip_delta_threshold: float = 0.15,
    neighbor_swap_threshold: float = 0.12,
) -> dict[str, Any]:
    """Analyze T1(phi) points, applying readout mitigation and separating TLS dips from XY swaps."""
    target_qubits = list(GROUP_QUBITS[group_name])
    t_us = float(idle_ns) / 1000.0
    per_qubit: dict[str, Any] = {}
    anomalies_found: list[dict[str, Any]] = []

    for q in target_qubits:
        t1_0, t1_0_se = baseline_t1[q]
        p1_exp = math.exp(-t_us / max(t1_0, 1e-3))
        ro_scale = 1.0 - ANOMALOUS_RO_P10.get(q, 0.0)
        fq0 = float(q0_freq_ghz) if q == 0 else float(qparams[q]["freq_ghz"])
        spectators = [s for s in ALL_QUBITS if s not in target_qubits]
        coupled_spectators = [s for s in XY_NEIGHBORS.get(q, ()) if s in spectators]

        rows: list[dict[str, Any]] = []
        dips: list[dict[str, Any]] = []
        for pt in pts:
            phi = float(pt["x"])
            cls_q = pt_classify(pt, q, qparams[q]["clf"])
            p1_raw = float(cls_q["p1"])
            p1_se = float(cls_q["p1_se"])
            p1_hard = float(cls_q["p1_hard"])
            p1_mit = p1_raw / ro_scale
            p1_mit_se = p1_se / ro_scale

            # Effective T1(phi) from single-delay decay (clipped for finite log)
            if p1_mit >= 0.995:
                t1_eff_us: float | None = None  # indistinguishable from T1 >> t_idle
            else:
                p_clip = min(max(p1_mit, 1e-3), 0.995)
                t1_eff_us = round(-t_us / math.log(p_clip), 2)

            # Check spectator populations (especially XY-coupled neighbors!)
            spec_p1: dict[str, float] = {}
            max_nb_p1 = 0.0
            max_nb_q: int | None = None
            for sq in spectators:
                if sq in pt["result"]["qubits"]:
                    sp = float(pt_classify(pt, sq, qparams[sq]["clf"])["p1"])
                    spec_p1[str(sq)] = round(sp, 4)
                    if sq in coupled_spectators and sp > max_nb_p1:
                        max_nb_p1 = sp
                        max_nb_q = sq

            drop = p1_exp - p1_mit
            z_drop = drop / max(p1_mit_se, 1e-4)
            is_swap = bool(drop >= dip_delta_threshold and max_nb_p1 >= neighbor_swap_threshold)
            is_tls_dip = bool(
                (not is_swap) and (drop >= dip_delta_threshold) and (z_drop >= dip_z_threshold)
            )
            status = "SWAP_WITH_NEIGHBOR" if is_swap else ("TLS_OR_EXTRA_DECAY_DIP" if is_tls_dip else "NORMAL")

            row = {
                "phi": round(phi, 6),
                "pred_freq_ghz": round(predict_squid_freq_ghz(q, phi, fq0), 5),
                "query_number": pt.get("query_number"),
                "p1_raw": round(p1_raw, 4),
                "p1_se": round(p1_se, 4),
                "p1_hard": round(p1_hard, 4),
                "p1_mit": round(p1_mit, 4),
                "p1_mit_se": round(p1_mit_se, 4),
                "p1_expected_from_t1_0": round(p1_exp, 4),
                "drop_vs_t1_0": round(drop, 4),
                "z_drop": round(z_drop, 2),
                "t1_eff_us": t1_eff_us,
                "spectator_p1": spec_p1,
                "max_coupled_neighbor_p1": round(max_nb_p1, 4),
                "max_coupled_neighbor_q": max_nb_q,
                "status": status,
            }
            rows.append(row)
            if is_tls_dip:
                dips.append(row)
                anomalies_found.append(
                    {
                        "qubit": q,
                        "phi": row["phi"],
                        "pred_freq_ghz": row["pred_freq_ghz"],
                        "p1_mit": row["p1_mit"],
                        "p1_expected": row["p1_expected_from_t1_0"],
                        "z_drop": row["z_drop"],
                        "t1_eff_us": row["t1_eff_us"],
                        "query_number": row["query_number"],
                    }
                )

        min_row = min(rows, key=lambda r: r["p1_mit"]) if rows else None
        per_qubit[str(q)] = {
            "qubit": q,
            "baseline_t1_us": round(t1_0, 2),
            "baseline_t1_err_us": round(t1_0_se, 2),
            "p1_expected_at_idle": round(p1_exp, 4),
            "ro_p10_mitigation": ANOMALOUS_RO_P10.get(q, 0.0),
            "n_points": len(rows),
            "n_tls_dips": len(dips),
            "min_p1_mit": min_row["p1_mit"] if min_row else None,
            "min_p1_phi": min_row["phi"] if min_row else None,
            "rows": rows,
        }

    verdict = (
        f"ANOMALY_DETECTED ({len(anomalies_found)} flux hotspot(s)): "
        + ", ".join(
            f"Q{a['qubit']}@phi={a['phi']} (f~{a['pred_freq_ghz']:.3f} GHz, P1_mit={a['p1_mit']:.3f} vs {a['p1_expected']:.3f}, Z={a['z_drop']:.1f}s, T1_eff={a['t1_eff_us']} us)"
            for a in anomalies_found
        )
        if anomalies_found
        else f"T1_FLUX_FLAT ({group_name}): no significant dark TLS / Purcell dips (Z >= {dip_z_threshold:.1f}, drop >= {dip_delta_threshold:.2f}) across {len(pts)} flux points at idle={idle_ns:.0f} ns."
    )

    return {
        "group": group_name,
        "target_qubits": target_qubits,
        "idle_ns": round(float(idle_ns), 3),
        "qubits": per_qubit,
        "anomalies": anomalies_found,
        "verdict": verdict,
        "query_numbers": collect_query_numbers(pts),
    }


def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="Parametric T1(phi) / Swap Spectroscopy flux anomaly scan on Artifact X-5."
    )
    ap.add_argument(
        "--groups",
        type=str,
        default=",".join(ALL_GROUPS),
        help=f"Comma-separated groups from {','.join(ALL_GROUPS)} (default: all).",
    )
    ap.add_argument(
        "--fluxes",
        type=str,
        default=",".join(str(x) for x in DEFAULT_FLUXES),
        help="Comma-separated flux values in [-0.5, 0.5] (default: 0.12,0.25,0.35,0.45,0.50).",
    )
    ap.add_argument(
        "--include-zero",
        action="store_true",
        help="Prepend phi=0.0 reference point at the same idle_ns.",
    )
    ap.add_argument(
        "--idle-ns",
        type=float,
        default=DEFAULT_IDLE_NS,
        help=f"Hold idle duration in ns at flux phi (default: {DEFAULT_IDLE_NS:.0f} ns = 10 us).",
    )
    ap.add_argument("--summary", type=Path, default=DEFAULT_PHASE1_SUMMARY)
    ap.add_argument("--zz-summary", type=Path, default=DEFAULT_ZZ_SUMMARY)
    ap.add_argument("--q3-recal", type=Path, default=DEFAULT_Q3_RECAL)
    ap.add_argument("--coherence-summary", type=Path, default=DEFAULT_COHERENCE_SUMMARY)
    ap.add_argument("--cal-summary", type=Path, default=DEFAULT_CAL_SUMMARY)
    ap.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    ap.add_argument("--shots", type=int, default=100, help="Shots per query (default: 100, min 100).")
    ap.add_argument(
        "--measure-target-only",
        action="store_true",
        help="Measure only the group's target qubit(s) instead of all 5 qubits (cuts cost in half for zoom scans).",
    )
    ap.add_argument("--dry-run", "--dry", dest="dry_run", action="store_true")
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--max-q", type=float, default=DEFAULT_MAX_Q)
    ap.add_argument("--yes", action="store_true")
    return ap


def main(argv: Sequence[str] | None = None, *, dev: Device | None = None) -> int:
    setup_env()
    ap = build_arg_parser()
    args = ap.parse_args(argv)

    groups = [g.strip().lower() for g in str(args.groups).split(",") if g.strip()]
    if not groups or any(g not in ALL_GROUPS for g in groups):
        print(f"Error: --groups must be subset of {ALL_GROUPS}, got {groups}", file=sys.stderr)
        return 1
    try:
        fluxes = parse_flux_list(args.fluxes, include_zero=bool(args.include_zero))
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    if not validate_shots(args.shots):
        return 1
    if not math.isfinite(float(args.idle_ns)) or float(args.idle_ns) <= 0.0:
        print(f"Error: --idle-ns must be finite and > 0, got {args.idle_ns}", file=sys.stderr)
        return 1
    if not math.isfinite(float(args.max_q)) or float(args.max_q) <= 0.0:
        print(f"Error: --max-q must be > 0, got {args.max_q}", file=sys.stderr)
        return 1

    qparams, sources = load_calibrated_params(
        args.summary, zz_summary_path=args.zz_summary, q3_recal_path=args.q3_recal
    )
    baseline_t1 = load_baseline_t1_us(args.coherence_summary, args.summary)
    cal_path = resolve_path(args.cal_summary)
    cal_summary = load_json(cal_path) if cal_path.exists() else {}
    try:
        q0_f, q0_pi, _, _ = resolve_q0_prereq(
            cal_summary,
            cli_freq=None,
            cli_pi_amp=None,
            require_freq=True,
            require_amp=True,
            task_name="step6_t1_flux_scan",
        )
    except RuntimeError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    all_groups: dict[str, dict[str, Any]] = {}
    extra_banner: list[str] = [
        f"Flux grid ({len(fluxes)} pts): {fluxes} | idle = {float(args.idle_ns):.0f} ns"
    ]
    for gname in groups:
        g = build_t1_flux_group(
            gname,
            qparams,
            q0_freq_ghz=float(q0_f),
            q0_pi_amp=float(q0_pi),
            fluxes=fluxes,
            idle_ns=float(args.idle_ns),
            measure_target_only=bool(args.measure_target_only),
        )
        all_groups[gname] = g
        tqs = GROUP_QUBITS[gname]
        meas_list = list(tqs) if args.measure_target_only else list(ALL_QUBITS)
        extra_banner.append(
            f"group={gname:6s} : {len(fluxes)} queries, target={list(tqs)}, measure={meas_list}"
        )
        for w in find_near_crossings(tqs, fluxes):
            extra_banner.append(f"  [WARN] {w}")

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
        f"Artifact X-5 Step 6 T1(phi) Swap Spectroscopy — {', '.join(groups)}",
        quote,
        status_before,
        pricing,
        shots=args.shots,
        output_dir=out_dir,
        total_planned_queries=total_planned,
        skipped_resume_queries=skipped_resume,
        extra_lines=extra_banner,
    )
    proceed, exit_code = confirm_or_abort(
        device, args, quote, status_before, f"T1(phi) Flux Scan ({', '.join(groups)})"
    )
    if not proceed:
        return exit_code

    out_dir.mkdir(parents=True, exist_ok=True)
    res_map: dict[str, list[dict[str, Any]]] = {}
    spent = 0.0
    try:
        for gname, g in all_groups.items():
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
            res_map[gname] = pts
    except ConnectionLost as exc:
        print(f"\n[CONNECTION LOST] {exc}\nRe-run with --resume after checking dev.last_queries().", file=sys.stderr)
        return 3
    except RuntimeError as exc:
        print(f"\n[BUDGET GUARD] {exc}", file=sys.stderr)
        return 2
    except QHackError as exc:
        print(f"\n[SERVER ERROR HTTP {exc.status}] {exc.detail}", file=sys.stderr)
        return 1

    summary_path = out_dir / "t1_flux_scan_summary.json"
    existing = load_json(summary_path) if summary_path.exists() else {}
    merged_groups: dict[str, Any] = dict(existing.get("groups", {}))
    all_qnums: set[int] = set(int(q) for q in existing.get("query_numbers", []))

    for gname in groups:
        res_g = analyze_t1_flux_group(
            gname,
            res_map[gname],
            qparams,
            baseline_t1,
            q0_freq_ghz=float(q0_f),
            idle_ns=float(args.idle_ns),
        )
        merged_groups[gname] = res_g
        all_qnums.update(res_g["query_numbers"])

        print(f"\n=== T1(phi) Group `{gname}` (idle = {float(args.idle_ns):.0f} ns) ===")
        for q in GROUP_QUBITS[gname]:
            qd = res_g["qubits"][str(q)]
            print(
                f"  Q{q} (baseline T1(0)={qd['baseline_t1_us']:.1f} us -> exp P1={qd['p1_expected_at_idle']:.3f}):"
            )
            for row in qd["rows"]:
                t1_str = f"{row['t1_eff_us']:.1f} us" if row["t1_eff_us"] is not None else ">200 us"
                print(
                    f"    phi={row['phi']:+.3f} (f~{row['pred_freq_ghz']:.3f} GHz) | "
                    f"P1_raw={row['p1_raw']:.3f} -> P1_mit={row['p1_mit']:.3f}+/-{row['p1_mit_se']:.3f} | "
                    f"T1_eff={t1_str:8s} | Z_drop={row['z_drop']:+.1f} | {row['status']}"
                )
        print(f"  Verdict: {res_g['verdict']}")

    all_anomalies = [a for g in merged_groups.values() for a in g.get("anomalies", [])]
    payload = {
        "suite": "step6_t1_flux_scan",
        "timestamp_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        "completed_groups": sorted(merged_groups.keys()),
        "last_run_spent_q": round(float(spent), 4),
        "shots": int(args.shots),
        "idle_ns": round(float(args.idle_ns), 3),
        "fluxes": fluxes,
        "query_numbers": sorted(all_qnums),
        "sources": sources,
        "groups": merged_groups,
        "all_anomalies": all_anomalies,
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
