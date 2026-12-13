"""Phase 3 Step 7 — Targeted Flux Alien-Effect Probes (Crosstalk, Symmetry, High-Flux Dephasing).

Screens three completely unexplored flux regimes on Artifact X-5 with strict Q0/Q3 isolation
and minimal query cost (~4.3 Q total for all three probes):

  1. `crosstalk` (8 queries, ~2.3 Q):
     Differential off-sweet-spot Hahn Echo across all 20 directed (aggressor -> spectator) pairs.
     Spectators are parked at phi_spec=+0.15 (steep linear slope df/dphi ~ 2-3.5 GHz/flux) while
     the aggressor switches +0.40 (half 1) -> -0.40 (half 2) for tau=10 ns each. Spectators' own
     flux phase cancels identically; linear flux crosstalk M_{s,a} adds coherently (~100x more
     sensitive than Phase 2's sweet-spot scan!). Q0 and Q3 are never in superposition together.

  2. `symmetry` (2 queries, ~0.65 Q):
     Large-flux differential Hahn Echo (+0.25 in half 1 vs -0.25 in half 2, tau=10 ns) on
     [0, 1, 2, 4] and [3]. Directly tests f(+phi) == f(-phi) to ~0.0005 flux-offset precision.

  3. `dephasing` (4 queries, ~1.35 Q):
     Quadrature Ramsey (X & Y) at phi=+0.25, idle=2000 ns on [0, 1, 2, 4] and [3]. Tests for
     1/f flux noise (Gamma_phi ~ (df/dphi)^2) and flux-dependent dephasing on all 5 qubits.

NEVER executes charged server calls on `--dry-run`. Pure Python stdlib + NumPy.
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
from phase3_ghz.step6_t1_flux_scan import (
    ANOMALOUS_RO_P10,
    DEFAULT_PHASE1_SUMMARY,
    DEFAULT_Q3_RECAL,
    DEFAULT_ZZ_SUMMARY,
    XY_NEIGHBORS,
    predict_squid_freq_ghz,
)
from qhack_client import ConnectionLost, Device, QHackError, idle, pulse, set_flux

DEFAULT_CAL_SUMMARY = DEFAULT_HFC_DIR / DEFAULT_CAL_SUMMARY_NAME
DEFAULT_OUTPUT_DIR = Path("results/phase3_ghz/step7_flux_alien_probes")

ALL_PROBES: tuple[str, ...] = ("crosstalk", "symmetry", "dephasing")

DEFAULT_PHI_SPEC: float = 0.15
DEFAULT_PHI_AGG: float = 0.40
DEFAULT_CROSSTALK_TAU_NS: float = 10.0

DEFAULT_PHI_SYM: float = 0.25
DEFAULT_SYM_TAU_NS: float = 10.0

DEFAULT_PHI_DEPH: float = 0.25
DEFAULT_DEPH_IDLE_NS: float = 2000.0
DEFAULT_MAX_Q: float = 5.5

# Q0/Q3-isolated spectator batches for each aggressor in Probe A
CROSSTALK_BATCHES: tuple[tuple[str, int, tuple[int, ...]], ...] = (
    ("agg0_spec1234", 0, (1, 2, 3, 4)),
    ("agg3_spec0124", 3, (0, 1, 2, 4)),
    ("agg1_spec024", 1, (0, 2, 4)),
    ("agg1_spec3", 1, (3,)),
    ("agg2_spec014", 2, (0, 1, 4)),
    ("agg2_spec3", 2, (3,)),
    ("agg4_spec012", 4, (0, 1, 2)),
    ("agg4_spec3", 4, (3,)),
)

ISOLATED_GROUPS: tuple[tuple[str, tuple[int, ...]], ...] = (
    ("q0124", (0, 1, 2, 4)),
    ("q3", (3,)),
)


def squid_slope_ghz_per_flux(q: int, phi: float, f_max_ghz: float, eps: float = 1e-4) -> float:
    """Numerical derivative df_q/dphi (GHz per flux unit, negative for phi > 0)."""
    f_plus = predict_squid_freq_ghz(q, phi + eps, f_max_ghz)
    f_minus = predict_squid_freq_ghz(q, phi - eps, f_max_ghz)
    return float((f_plus - f_minus) / (2.0 * eps))


def get_qubit_drive(
    q: int,
    qparams: Mapping[int, Mapping[str, Any]],
    q0_freq_ghz: float,
    q0_pi_amp: float,
) -> tuple[float, float, float]:
    """Return (freq_ghz, pi_amp, pi2_amp) for qubit q."""
    if q == 0:
        fq = float(q0_freq_ghz)
        pi_amp = clamp_amp(float(q0_pi_amp))
    else:
        fq = float(qparams[q]["freq_ghz"])
        pi_amp = clamp_amp(float(qparams[q]["pi_amp"]))
    pi2_amp = clamp_amp(0.5 * pi_amp)
    return fq, pi_amp, pi2_amp


def check_frequency_collisions(
    flux_map: Mapping[int, float],
    qparams: Mapping[int, Mapping[str, Any]],
    q0_freq_ghz: float,
    *,
    min_sep_mhz: float = 40.0,
) -> list[str]:
    """Warn if any XY-coupled pair comes closer than `min_sep_mhz` under `flux_map`."""
    freqs: dict[int, float] = {}
    for q in ALL_QUBITS:
        f0 = float(q0_freq_ghz) if q == 0 else float(qparams[q]["freq_ghz"])
        freqs[q] = predict_squid_freq_ghz(q, float(flux_map.get(q, 0.0)), f0)
    warnings: list[str] = []
    seen: set[tuple[int, int]] = set()
    for a in ALL_QUBITS:
        for b in XY_NEIGHBORS.get(a, ()):
            pair = (min(a, b), max(a, b))
            if pair in seen:
                continue
            seen.add(pair)
            sep_mhz = abs(freqs[a] - freqs[b]) * 1000.0
            if sep_mhz < min_sep_mhz:
                warnings.append(
                    f"Coupled pair ({pair[0]},{pair[1]}) only {sep_mhz:.1f} MHz apart "
                    f"(Q{pair[0]}={freqs[pair[0]]:.3f}, Q{pair[1]}={freqs[pair[1]]:.3f} GHz)"
                )
    return warnings


def build_crosstalk_probe(
    qparams: Mapping[int, Mapping[str, Any]],
    *,
    q0_freq_ghz: float,
    q0_pi_amp: float,
    phi_spec: float = DEFAULT_PHI_SPEC,
    phi_agg: float = DEFAULT_PHI_AGG,
    tau_ns: float = DEFAULT_CROSSTALK_TAU_NS,
) -> dict[str, Any]:
    """Build 8 Q0/Q3-isolated differential flux-echo specs covering all 20 directed pairs."""
    if not (0.0 < abs(phi_spec) <= 0.5 and 0.0 < abs(phi_agg) <= 0.5):
        raise ValueError("phi_spec and phi_agg must be non-zero and in [-0.5, 0.5].")
    if tau_ns <= 0.0:
        raise ValueError("tau_ns must be > 0.")

    specs: list[dict[str, Any]] = []
    warnings: list[str] = []
    for idx, (label, agg, spectators) in enumerate(CROSSTALK_BATCHES):
        if 0 in spectators and 3 in spectators:
            raise AssertionError("Q0 and Q3 must never be spectators simultaneously!")
        if agg in spectators:
            raise AssertionError(f"Aggressor Q{agg} cannot also be a spectator.")

        # Check collisions in both half 1 (+phi_agg) and half 2 (-phi_agg)
        for sign_lbl, sgn in (("+", 1.0), ("-", -1.0)):
            fmap = {q: float(phi_spec) for q in spectators}
            fmap[agg] = float(sgn * phi_agg)
            for w in check_frequency_collisions(fmap, qparams, q0_freq_ghz):
                warnings.append(f"[{label} {sign_lbl}] {w}")

        ops: list[dict[str, Any]] = []
        # Step 1: pi/2_X on spectators (consistent ordering guarantees exact echo symmetry)
        for q in spectators:
            fq, _, pi2 = get_qubit_drive(q, qparams, q0_freq_ghz, q0_pi_amp)
            ops.append(pulse(q, pi2, fq, PULSE_NS, phase_rad=0.0, drag=0.0))
        # Half 1: spectators at +phi_spec, aggressor at +phi_agg
        for q in spectators:
            ops.append(set_flux(q, round(float(phi_spec), 6)))
        ops.append(set_flux(agg, round(float(phi_agg), 6)))
        ops.append(idle(round(float(tau_ns), 3)))
        ops.append(set_flux(agg, 0.0))
        for q in spectators:
            ops.append(set_flux(q, 0.0))
        # Midpoint pi_X on spectators (same order!)
        for q in spectators:
            fq, pi_a, _ = get_qubit_drive(q, qparams, q0_freq_ghz, q0_pi_amp)
            ops.append(pulse(q, pi_a, fq, PULSE_NS, phase_rad=0.0, drag=0.0))
        # Half 2: spectators at +phi_spec, aggressor at -phi_agg
        for q in spectators:
            ops.append(set_flux(q, round(float(phi_spec), 6)))
        ops.append(set_flux(agg, round(float(-phi_agg), 6)))
        ops.append(idle(round(float(tau_ns), 3)))
        ops.append(set_flux(agg, 0.0))
        for q in spectators:
            ops.append(set_flux(q, 0.0))
        # Readout pi/2_Y (phase +pi/2) -> s_Y = 0 when M=0, linear in M!
        for q in spectators:
            fq, _, pi2 = get_qubit_drive(q, qparams, q0_freq_ghz, q0_pi_amp)
            ops.append(pulse(q, pi2, fq, PULSE_NS, phase_rad=math.pi / 2.0, drag=0.0))

        specs.append(
            {
                "x": float(idx),
                "ops": ops,
                "measure": list(spectators),
                "point_meta": {
                    "probe": "crosstalk",
                    "label": label,
                    "aggressor": agg,
                    "spectators": list(spectators),
                    "phi_spec": round(float(phi_spec), 6),
                    "phi_agg": round(float(phi_agg), 6),
                    "tau_ns": round(float(tau_ns), 3),
                },
            }
        )

    return {
        "filename": "probe_a_flux_crosstalk.json",
        "axis_name": "x",
        "axis_values": [float(i) for i in range(len(specs))],
        "specs": specs,
        "warnings": warnings,
        "metadata": {
            "probe": "crosstalk",
            "phi_spec": round(float(phi_spec), 6),
            "phi_agg": round(float(phi_agg), 6),
            "tau_ns": round(float(tau_ns), 3),
        },
    }


def build_symmetry_probe(
    qparams: Mapping[int, Mapping[str, Any]],
    *,
    q0_freq_ghz: float,
    q0_pi_amp: float,
    phi_sym: float = DEFAULT_PHI_SYM,
    tau_ns: float = DEFAULT_SYM_TAU_NS,
) -> dict[str, Any]:
    """Build 2 Q0/Q3-isolated differential echo specs (+phi_sym vs -phi_sym)."""
    if not (0.0 < abs(phi_sym) <= 0.5) or tau_ns <= 0.0:
        raise ValueError("phi_sym must be in (0, 0.5] and tau_ns > 0.")

    specs: list[dict[str, Any]] = []
    warnings: list[str] = []
    for idx, (gname, qubits) in enumerate(ISOLATED_GROUPS):
        fmap = {q: float(phi_sym) for q in qubits}
        for w in check_frequency_collisions(fmap, qparams, q0_freq_ghz):
            warnings.append(f"[sym {gname}] {w}")

        ops: list[dict[str, Any]] = []
        for q in qubits:
            fq, _, pi2 = get_qubit_drive(q, qparams, q0_freq_ghz, q0_pi_amp)
            ops.append(pulse(q, pi2, fq, PULSE_NS, phase_rad=0.0, drag=0.0))
        for q in qubits:
            ops.append(set_flux(q, round(float(phi_sym), 6)))
        ops.append(idle(round(float(tau_ns), 3)))
        for q in qubits:
            ops.append(set_flux(q, 0.0))
        for q in qubits:
            fq, pi_a, _ = get_qubit_drive(q, qparams, q0_freq_ghz, q0_pi_amp)
            ops.append(pulse(q, pi_a, fq, PULSE_NS, phase_rad=0.0, drag=0.0))
        for q in qubits:
            ops.append(set_flux(q, round(float(-phi_sym), 6)))
        ops.append(idle(round(float(tau_ns), 3)))
        for q in qubits:
            ops.append(set_flux(q, 0.0))
        for q in qubits:
            fq, _, pi2 = get_qubit_drive(q, qparams, q0_freq_ghz, q0_pi_amp)
            ops.append(pulse(q, pi2, fq, PULSE_NS, phase_rad=math.pi / 2.0, drag=0.0))

        specs.append(
            {
                "x": float(idx),
                "ops": ops,
                "measure": list(qubits),
                "point_meta": {
                    "probe": "symmetry",
                    "group": gname,
                    "qubits": list(qubits),
                    "phi_sym": round(float(phi_sym), 6),
                    "tau_ns": round(float(tau_ns), 3),
                },
            }
        )

    return {
        "filename": "probe_c1_flux_symmetry.json",
        "axis_name": "x",
        "axis_values": [float(i) for i in range(len(specs))],
        "specs": specs,
        "warnings": warnings,
        "metadata": {
            "probe": "symmetry",
            "phi_sym": round(float(phi_sym), 6),
            "tau_ns": round(float(tau_ns), 3),
        },
    }


def build_dephasing_probe(
    qparams: Mapping[int, Mapping[str, Any]],
    *,
    q0_freq_ghz: float,
    q0_pi_amp: float,
    phi_deph: float = DEFAULT_PHI_DEPH,
    idle_ns: float = DEFAULT_DEPH_IDLE_NS,
) -> dict[str, Any]:
    """Build 4 Q0/Q3-isolated quadrature Ramsey specs (X & Y) at high flux phi_deph."""
    if not (0.0 < abs(phi_deph) <= 0.5) or idle_ns <= 0.0:
        raise ValueError("phi_deph must be in (0, 0.5] and idle_ns > 0.")

    specs: list[dict[str, Any]] = []
    warnings: list[str] = []
    idx = 0
    for gname, qubits in ISOLATED_GROUPS:
        fmap = {q: float(phi_deph) for q in qubits}
        for w in check_frequency_collisions(fmap, qparams, q0_freq_ghz):
            warnings.append(f"[deph {gname}] {w}")

        for quad, phase_rad in (("X", 0.0), ("Y", math.pi / 2.0)):
            ops: list[dict[str, Any]] = []
            for q in qubits:
                fq, _, pi2 = get_qubit_drive(q, qparams, q0_freq_ghz, q0_pi_amp)
                ops.append(pulse(q, pi2, fq, PULSE_NS, phase_rad=0.0, drag=0.0))
            for q in qubits:
                ops.append(set_flux(q, round(float(phi_deph), 6)))
            ops.append(idle(round(float(idle_ns), 3)))
            for q in qubits:
                ops.append(set_flux(q, 0.0))
            for q in qubits:
                fq, _, pi2 = get_qubit_drive(q, qparams, q0_freq_ghz, q0_pi_amp)
                ops.append(pulse(q, pi2, fq, PULSE_NS, phase_rad=phase_rad, drag=0.0))

            specs.append(
                {
                    "x": float(idx),
                    "ops": ops,
                    "measure": list(qubits),
                    "point_meta": {
                        "probe": "dephasing",
                        "group": gname,
                        "quadrature": quad,
                        "qubits": list(qubits),
                        "phi_deph": round(float(phi_deph), 6),
                        "idle_ns": round(float(idle_ns), 3),
                    },
                }
            )
            idx += 1

    return {
        "filename": "probe_c2_high_flux_dephasing.json",
        "axis_name": "x",
        "axis_values": [float(i) for i in range(len(specs))],
        "specs": specs,
        "warnings": warnings,
        "metadata": {
            "probe": "dephasing",
            "phi_deph": round(float(phi_deph), 6),
            "idle_ns": round(float(idle_ns), 3),
        },
    }


def analyze_crosstalk_probe(
    pts: Sequence[dict[str, Any]],
    qparams: Mapping[int, Mapping[str, Any]],
    *,
    q0_freq_ghz: float,
    phi_spec: float = DEFAULT_PHI_SPEC,
    phi_agg: float = DEFAULT_PHI_AGG,
    tau_ns: float = DEFAULT_CROSSTALK_TAU_NS,
    z_threshold: float = 3.5,
) -> dict[str, Any]:
    """Analyze differential flux-echo crosstalk across all 20 directed (agg -> spec) pairs."""
    sy_mat: list[list[float | None]] = [[None] * 5 for _ in range(5)]
    z_mat: list[list[float | None]] = [[None] * 5 for _ in range(5)]
    m_est_mat: list[list[float | None]] = [[None] * 5 for _ in range(5)]
    detected: list[dict[str, Any]] = []

    for pt in pts:
        meta = pt.get("point_meta", {})
        agg = int(meta["aggressor"])
        spectators = [int(q) for q in meta["spectators"]]
        qnum = pt.get("query_number")
        for s in spectators:
            cls = pt_classify(pt, s, qparams[s]["clf"])
            ro_scale = 1.0 - ANOMALOUS_RO_P10.get(s, 0.0)
            p1_mit = float(cls["p1"]) / ro_scale
            p1_se = float(cls["p1_se"]) / ro_scale
            sy = 2.0 * p1_mit - 1.0
            sy_se = 2.0 * p1_se
            z = abs(sy) / max(sy_se, 1e-4)

            f0 = float(q0_freq_ghz) if s == 0 else float(qparams[s]["freq_ghz"])
            slope_ghz = abs(squid_slope_ghz_per_flux(s, phi_spec, f0))
            dtheta_rad = math.asin(max(-0.999, min(0.999, sy)))
            # dtheta = 4 * pi * |df/dphi| * M * phi_agg * tau_ns
            denom = 4.0 * math.pi * slope_ghz * abs(phi_agg) * tau_ns
            m_est = dtheta_rad / denom if denom > 0 else 0.0
            m_se = (sy_se / max(math.sqrt(max(1.0 - min(abs(sy), 0.99) ** 2, 0.05)), 0.1)) / denom

            sy_mat[agg][s] = round(sy, 4)
            z_mat[agg][s] = round(z, 2)
            m_est_mat[agg][s] = round(m_est, 5)
            if z >= z_threshold:
                detected.append(
                    {
                        "aggressor": agg,
                        "spectator": s,
                        "query_number": qnum,
                        "s_y": round(sy, 4),
                        "s_y_se": round(sy_se, 4),
                        "z_score": round(z, 2),
                        "m_est": round(m_est, 5),
                        "m_se": round(m_se, 5),
                        "est_df_at_phi_agg_mhz": round(slope_ghz * m_est * abs(phi_agg) * 1000.0, 2),
                    }
                )

    verdict = (
        f"FLUX_CROSSTALK_DETECTED ({len(detected)} pair(s) >= {z_threshold:.1f}s): "
        + ", ".join(
            f"Q{d['aggressor']}->Q{d['spectator']} (sY={d['s_y']:+.3f}, Z={d['z_score']:.1f}, M~{d['m_est']:+.4f})"
            for d in detected
        )
        if detected
        else f"FLUX_CROSSTALK_CLEAN: all 20 directed pairs < {z_threshold:.1f} sigma (sensitivity |M| ~ 0.003)."
    )
    return {
        "probe": "crosstalk",
        "phi_spec": phi_spec,
        "phi_agg": phi_agg,
        "tau_ns": tau_ns,
        "s_y_matrix": sy_mat,
        "z_score_matrix": z_mat,
        "m_est_matrix": m_est_mat,
        "detected_pairs": detected,
        "verdict": verdict,
        "query_numbers": collect_query_numbers(pts),
    }


def analyze_symmetry_probe(
    pts: Sequence[dict[str, Any]],
    qparams: Mapping[int, Mapping[str, Any]],
    *,
    q0_freq_ghz: float,
    phi_sym: float = DEFAULT_PHI_SYM,
    tau_ns: float = DEFAULT_SYM_TAU_NS,
    z_threshold: float = 3.5,
) -> dict[str, Any]:
    """Analyze +/-phi_sym differential echo for SQUID flux offset / asymmetry."""
    per_qubit: dict[str, Any] = {}
    anomalies: list[dict[str, Any]] = []

    for pt in pts:
        meta = pt.get("point_meta", {})
        qnum = pt.get("query_number")
        for q in [int(x) for x in meta["qubits"]]:
            cls = pt_classify(pt, q, qparams[q]["clf"])
            ro_scale = 1.0 - ANOMALOUS_RO_P10.get(q, 0.0)
            p1_mit = float(cls["p1"]) / ro_scale
            p1_se = float(cls["p1_se"]) / ro_scale
            sy = 2.0 * p1_mit - 1.0
            sy_se = 2.0 * p1_se
            z = abs(sy) / max(sy_se, 1e-4)

            f0 = float(q0_freq_ghz) if q == 0 else float(qparams[q]["freq_ghz"])
            slope_ghz = abs(squid_slope_ghz_per_flux(q, phi_sym, f0))
            dtheta_rad = math.asin(max(-0.999, min(0.999, sy)))
            # dtheta = 4 * pi * |df/dphi| * phi0 * tau_ns
            denom = 4.0 * math.pi * slope_ghz * tau_ns
            phi0_est = dtheta_rad / denom if denom > 0 else 0.0
            phi0_se = sy_se / denom if denom > 0 else 0.0

            row = {
                "qubit": q,
                "query_number": qnum,
                "s_y": round(sy, 4),
                "s_y_se": round(sy_se, 4),
                "z_score": round(z, 2),
                "est_phi0": round(phi0_est, 6),
                "est_phi0_se": round(phi0_se, 6),
                "est_df_asym_mhz": round((dtheta_rad / (2.0 * math.pi * tau_ns)) * 1000.0, 2),
                "asymmetric": bool(z >= z_threshold),
            }
            per_qubit[str(q)] = row
            if row["asymmetric"]:
                anomalies.append(row)

    verdict = (
        f"FLUX_ASYMMETRY_DETECTED ({len(anomalies)} qubit(s)): "
        + ", ".join(
            f"Q{a['qubit']} (sY={a['s_y']:+.3f}, Z={a['z_score']:.1f}, phi0~{a['est_phi0']:+.5f})"
            for a in anomalies
        )
        if anomalies
        else f"FLUX_SYMMETRIC: all 5 qubits symmetric at +/-{phi_sym:.2f} (|phi0| < 0.001)."
    )
    return {
        "probe": "symmetry",
        "phi_sym": phi_sym,
        "tau_ns": tau_ns,
        "qubits": per_qubit,
        "anomalies": anomalies,
        "verdict": verdict,
        "query_numbers": collect_query_numbers(pts),
    }


def analyze_dephasing_probe(
    pts: Sequence[dict[str, Any]],
    qparams: Mapping[int, Mapping[str, Any]],
    *,
    q0_freq_ghz: float,
    phi_deph: float = DEFAULT_PHI_DEPH,
    idle_ns: float = DEFAULT_DEPH_IDLE_NS,
    vis_drop_threshold: float = 0.55,
) -> dict[str, Any]:
    """Analyze high-flux quadrature Ramsey visibility across all 5 qubits."""
    by_q: dict[int, dict[str, tuple[float, float, int | None]]] = {}
    for pt in pts:
        meta = pt.get("point_meta", {})
        quad = str(meta["quadrature"]).upper()
        qnum = pt.get("query_number")
        for q in [int(x) for x in meta["qubits"]]:
            cls = pt_classify(pt, q, qparams[q]["clf"])
            ro_scale = 1.0 - ANOMALOUS_RO_P10.get(q, 0.0)
            p1_mit = float(cls["p1"]) / ro_scale
            p1_se = float(cls["p1_se"]) / ro_scale
            s_val = 2.0 * p1_mit - 1.0
            s_se = 2.0 * p1_se
            by_q.setdefault(q, {})[quad] = (s_val, s_se, qnum)

    per_qubit: dict[str, Any] = {}
    anomalies: list[dict[str, Any]] = []
    t_us = float(idle_ns) / 1000.0
    for q in ALL_QUBITS:
        if q not in by_q or "X" not in by_q[q] or "Y" not in by_q[q]:
            continue
        sx, sx_se, qx = by_q[q]["X"]
        sy, sy_se, qy = by_q[q]["Y"]
        vis = math.hypot(sx, sy)
        vis_se = math.hypot(sx * sx_se, sy * sy_se) / max(vis, 1e-4)
        vis_deb = math.sqrt(max(0.0, vis * vis - 0.5 * (sx_se * sx_se + sy_se * sy_se)))
        if vis >= 0.995:
            t2_eff = None
        else:
            t2_eff = round(-t_us / math.log(min(max(vis, 1e-3), 0.995)), 2)

        f0 = float(q0_freq_ghz) if q == 0 else float(qparams[q]["freq_ghz"])
        row = {
            "qubit": q,
            "pred_freq_ghz": round(predict_squid_freq_ghz(q, phi_deph, f0), 5),
            "s_x": round(sx, 4),
            "s_y": round(sy, 4),
            "visibility": round(vis, 4),
            "visibility_debiased": round(vis_deb, 4),
            "visibility_se": round(vis_se, 4),
            "est_t2_at_flux_us": t2_eff,
            "queries": [qx, qy],
            "strong_flux_dephasing": bool(vis < vis_drop_threshold),
        }
        per_qubit[str(q)] = row
        if row["strong_flux_dephasing"]:
            anomalies.append(row)

    verdict = (
        f"HIGH_FLUX_DEPHASING_DETECTED ({len(anomalies)} qubit(s) vis < {vis_drop_threshold:.2f}): "
        + ", ".join(
            f"Q{a['qubit']} (vis={a['visibility']:.3f}+/-{a['visibility_se']:.3f}, T2_eff={a['est_t2_at_flux_us']} us)"
            for a in anomalies
        )
        if anomalies
        else f"HIGH_FLUX_DEPHASING_CLEAN: all 5 qubits retain vis >= {vis_drop_threshold:.2f} at phi={phi_deph:.2f}, idle={idle_ns:.0f} ns."
    )
    return {
        "probe": "dephasing",
        "phi_deph": phi_deph,
        "idle_ns": idle_ns,
        "qubits": per_qubit,
        "anomalies": anomalies,
        "verdict": verdict,
        "query_numbers": collect_query_numbers(pts),
    }


def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="Targeted flux alien-effect probes (crosstalk, symmetry, high-flux dephasing)."
    )
    ap.add_argument(
        "--probes",
        type=str,
        default=",".join(ALL_PROBES),
        help=f"Comma-separated probes from {','.join(ALL_PROBES)} (default: all).",
    )
    ap.add_argument("--phi-spec", type=float, default=DEFAULT_PHI_SPEC)
    ap.add_argument("--phi-agg", type=float, default=DEFAULT_PHI_AGG)
    ap.add_argument("--crosstalk-tau-ns", type=float, default=DEFAULT_CROSSTALK_TAU_NS)
    ap.add_argument("--phi-sym", type=float, default=DEFAULT_PHI_SYM)
    ap.add_argument("--sym-tau-ns", type=float, default=DEFAULT_SYM_TAU_NS)
    ap.add_argument("--phi-deph", type=float, default=DEFAULT_PHI_DEPH)
    ap.add_argument("--deph-idle-ns", type=float, default=DEFAULT_DEPH_IDLE_NS)
    ap.add_argument("--summary", type=Path, default=DEFAULT_PHASE1_SUMMARY)
    ap.add_argument("--zz-summary", type=Path, default=DEFAULT_ZZ_SUMMARY)
    ap.add_argument("--q3-recal", type=Path, default=DEFAULT_Q3_RECAL)
    ap.add_argument("--cal-summary", type=Path, default=DEFAULT_CAL_SUMMARY)
    ap.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    ap.add_argument("--shots", type=int, default=100)
    ap.add_argument("--dry-run", "--dry", dest="dry_run", action="store_true")
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--max-q", type=float, default=DEFAULT_MAX_Q)
    ap.add_argument("--yes", action="store_true")
    return ap


def main(argv: Sequence[str] | None = None, *, dev: Device | None = None) -> int:
    setup_env()
    ap = build_arg_parser()
    args = ap.parse_args(argv)

    probes = [p.strip().lower() for p in str(args.probes).split(",") if p.strip()]
    if not probes or any(p not in ALL_PROBES for p in probes):
        print(f"Error: --probes must be subset of {ALL_PROBES}, got {probes}", file=sys.stderr)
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
    try:
        q0_f, q0_pi, _, _ = resolve_q0_prereq(
            cal_summary,
            cli_freq=None,
            cli_pi_amp=None,
            require_freq=True,
            require_amp=True,
            task_name="step7_flux_alien_probes",
        )
    except RuntimeError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    built: dict[str, dict[str, Any]] = {}
    extra_banner: list[str] = []
    for pname in probes:
        if pname == "crosstalk":
            b = build_crosstalk_probe(
                qparams,
                q0_freq_ghz=float(q0_f),
                q0_pi_amp=float(q0_pi),
                phi_spec=float(args.phi_spec),
                phi_agg=float(args.phi_agg),
                tau_ns=float(args.crosstalk_tau_ns),
            )
            extra_banner.append(
                f"probe=crosstalk : {len(b['specs'])} queries, phi_spec={args.phi_spec:+.2f}, "
                f"phi_agg=+/-{args.phi_agg:.2f}, tau={args.crosstalk_tau_ns:.0f} ns (all 20 directed pairs)"
            )
        elif pname == "symmetry":
            b = build_symmetry_probe(
                qparams,
                q0_freq_ghz=float(q0_f),
                q0_pi_amp=float(q0_pi),
                phi_sym=float(args.phi_sym),
                tau_ns=float(args.sym_tau_ns),
            )
            extra_banner.append(
                f"probe=symmetry  : {len(b['specs'])} queries, phi=+/-{args.phi_sym:.2f}, tau={args.sym_tau_ns:.0f} ns"
            )
        else:
            b = build_dephasing_probe(
                qparams,
                q0_freq_ghz=float(q0_f),
                q0_pi_amp=float(q0_pi),
                phi_deph=float(args.phi_deph),
                idle_ns=float(args.deph_idle_ns),
            )
            extra_banner.append(
                f"probe=dephasing : {len(b['specs'])} queries, phi={args.phi_deph:+.2f}, idle={args.deph_idle_ns:.0f} ns"
            )
        built[pname] = b
        for w in b.get("warnings", []):
            extra_banner.append(f"  [WARN] {w}")

    device = init_device(dev)
    if device is None:
        return 1

    out_dir = resolve_path(args.output_dir)
    remaining_specs: list[dict[str, Any]] = []
    total_planned = 0
    skipped_resume = 0
    for b in built.values():
        total_planned += len(b["specs"])
        ex_pts, rem = get_resume_split(b["specs"], out_dir / b["filename"], args.resume, shots=args.shots)
        skipped_resume += len(ex_pts)
        remaining_specs.extend(rem)

    status_before = device.status()
    pricing = device.pricing()
    quote = quote_specs(device, remaining_specs, args.shots)
    print_quote_banner(
        f"Artifact X-5 Step 7 Flux Alien Probes — {', '.join(probes)}",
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
        device, args, quote, status_before, f"Step 7 Flux Alien Probes ({', '.join(probes)})"
    )
    if not proceed:
        return exit_code

    out_dir.mkdir(parents=True, exist_ok=True)
    res_map: dict[str, list[dict[str, Any]]] = {}
    spent = 0.0
    try:
        for pname, b in built.items():
            pts, spent = run_sweep_specs(
                device,
                b["specs"],
                sweep_path=out_dir / b["filename"],
                axis_name=b["axis_name"],
                axis_values=b["axis_values"],
                shots=args.shots,
                max_q=args.max_q,
                spent_so_far=spent,
                resume=args.resume,
                metadata=b["metadata"],
            )
            res_map[pname] = pts
    except ConnectionLost as exc:
        print(f"\n[CONNECTION LOST] {exc}\nRe-run with --resume after checking dev.last_queries().", file=sys.stderr)
        return 3
    except RuntimeError as exc:
        print(f"\n[BUDGET GUARD] {exc}", file=sys.stderr)
        return 2
    except QHackError as exc:
        print(f"\n[SERVER ERROR HTTP {exc.status}] {exc.detail}", file=sys.stderr)
        return 1

    summary_path = out_dir / "flux_alien_probes_summary.json"
    existing = load_json(summary_path) if summary_path.exists() else {}
    merged_probes: dict[str, Any] = dict(existing.get("probes", {}))
    all_qnums: set[int] = set(int(q) for q in existing.get("query_numbers", []))

    for pname in probes:
        if pname == "crosstalk":
            res_p = analyze_crosstalk_probe(
                res_map[pname],
                qparams,
                q0_freq_ghz=float(q0_f),
                phi_spec=float(args.phi_spec),
                phi_agg=float(args.phi_agg),
                tau_ns=float(args.crosstalk_tau_ns),
            )
            print("\n=== Probe A: Differential Flux Crosstalk (s_Y / Z / M_est) ===")
            for d in res_p["detected_pairs"]:
                print(
                    f"  [HIT] Q{d['aggressor']}->Q{d['spectator']}: sY={d['s_y']:+.3f}+/-{d['s_y_se']:.3f} "
                    f"(Z={d['z_score']:.1f}), M~{d['m_est']:+.4f}+/-{d['m_se']:.4f} "
                    f"(df~{d['est_df_at_phi_agg_mhz']:+.2f} MHz at phi={args.phi_agg:.2f})"
                )
            print(f"  Verdict: {res_p['verdict']}")
        elif pname == "symmetry":
            res_p = analyze_symmetry_probe(
                res_map[pname],
                qparams,
                q0_freq_ghz=float(q0_f),
                phi_sym=float(args.phi_sym),
                tau_ns=float(args.sym_tau_ns),
            )
            print(f"\n=== Probe C1: Flux Symmetry (+/-{args.phi_sym:.2f}, tau={args.sym_tau_ns:.0f} ns) ===")
            for q in ALL_QUBITS:
                r = res_p["qubits"][str(q)]
                print(
                    f"  Q{q}: sY={r['s_y']:+.3f}+/-{r['s_y_se']:.3f} (Z={r['z_score']:.1f}) | "
                    f"phi0~{r['est_phi0']:+.5f}+/-{r['est_phi0_se']:.5f} | asym={r['asymmetric']}"
                )
            print(f"  Verdict: {res_p['verdict']}")
        else:
            res_p = analyze_dephasing_probe(
                res_map[pname],
                qparams,
                q0_freq_ghz=float(q0_f),
                phi_deph=float(args.phi_deph),
                idle_ns=float(args.deph_idle_ns),
            )
            print(f"\n=== Probe C2: High-Flux Dephasing (phi={args.phi_deph:+.2f}, idle={args.deph_idle_ns:.0f} ns) ===")
            for q in ALL_QUBITS:
                r = res_p["qubits"][str(q)]
                t2_str = f"{r['est_t2_at_flux_us']:.2f} us" if r["est_t2_at_flux_us"] is not None else ">100 us"
                print(
                    f"  Q{q} (f~{r['pred_freq_ghz']:.3f} GHz): vis={r['visibility']:.3f}+/-{r['visibility_se']:.3f} "
                    f"(sX={r['s_x']:+.3f}, sY={r['s_y']:+.3f}) | T2_eff={t2_str:8s} | flag={r['strong_flux_dephasing']}"
                )
            print(f"  Verdict: {res_p['verdict']}")

        merged_probes[pname] = res_p
        all_qnums.update(res_p["query_numbers"])

    payload = {
        "suite": "step7_flux_alien_probes",
        "timestamp_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        "completed_probes": sorted(merged_probes.keys()),
        "last_run_spent_q": round(float(spent), 4),
        "shots": int(args.shots),
        "query_numbers": sorted(all_qnums),
        "sources": sources,
        "probes": merged_probes,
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
