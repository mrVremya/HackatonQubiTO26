"""Exact 5-qubit Lindblad density-matrix digital twin for Artifact X-5 (0 Q, pure NumPy).

Models all four operations defined in `participant_handout.md` §3 on the 5-qubit
computational space (rho in C^{32 x 32}):

Bit-ordering convention (big-endian tensor order):
    Tensor axes 0, 1, 2, 3, 4 correspond to qubits Q0, Q1, Q2, Q3, Q4.
    Computational basis index:
        idx = (b0 << 4) | (b1 << 3) | (b2 << 2) | (b3 << 1) | b4
    Bitstring representation: f"{b0}{b1}{b2}{b3}{b4}" (MSB = Q0, LSB = Q4).
    Therefore |00000> is index 0 and |11111> is index 31.

Rotating-frame & phase convention (`participant_handout.md` §3.2):
    We work in the fixed rotating frame of the flux-0 qubit frequencies f_ref[q]
    (with all neighbors in |0>). In this frame:
      H_0_rot = sum_q 2*pi*(f_q(flux_q) - f_ref[q]) |1><1|_q
              + sum_{(a,b)} 2*pi*zz_ghz[(a,b)] |11><11|_{a,b}
      H_d_rot(t) = 0.5 * (E(tau) * exp(+i*(2*pi*(f_ref[q] - f_d)*t + phase_rad)) |1><0|_q + h.c.)
    where t is the cumulative shot time since t=0 (ns), tau = t - t_pulse_start,
    and E(tau) = 2*pi * K_q * amplitude * [g(tau) + i * drag * dg/dtau].

    Because H_0_rot is diagonal and H_d_rot(t) acts only on qubit q, each pulse
    slice decomposes into 16 independent 2x2 unitaries across the spectator basis
    states of the other 4 qubits, making exact 5-qubit Lindblad simulation fast
    in pure NumPy.

Uses ONLY Python standard library + NumPy (no scipy, no matplotlib).
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

from qhack_client import cz, idle, pulse, set_flux

ALL_QUBITS: tuple[int, ...] = (0, 1, 2, 3, 4)
N_QUBITS: int = 5
DIM: int = 1 << N_QUBITS
CAL_PULSE_NS: float = 40.0
DEFAULT_SPOKE_PULSE_NS: float = 12.0
DEFAULT_PARITY_SPOKE_PULSE_NS: float = 15.0
DEFAULT_ENTANGLE_ORDER: tuple[int, ...] = (4, 2, 3, 1)
AMP_MIN: float = 0.005
AMP_MAX: float = 1.0

DEFAULT_COUPLED_PAIRS: frozenset[tuple[int, int]] = frozenset(
    {
        (0, 1),
        (0, 2),
        (0, 3),
        (0, 4),
        (1, 3),
        (2, 3),
        (3, 4),
    }
)

# Confirmed coupled pairs after cz31_cal (#236-239) disproved (1,3) and flagged (2,3) as unconfirmed
CONFIRMED_COUPLED_PAIRS: frozenset[tuple[int, int]] = frozenset(
    {
        (0, 1),
        (0, 2),
        (0, 3),
        (0, 4),
        (3, 4),
    }
)

# Big-endian computational basis indices for the 5 single-excitation W5 states:
# |10000>=16 (Q0), |01000>=8 (Q1), |00100>=4 (Q2), |00010>=2 (Q3), |00001>=1 (Q4)
W5_BASIS_INDICES: tuple[int, ...] = (16, 8, 4, 2, 1)

# Spanning-tree partial-iSWAP schedules: list of (source_qubit, target_qubit, swap_fraction)
# Every tree starts from |10000> (Q0 excited) and transfers 1/5 to each of the 4 other qubits
# with zero cycles (so all local Z phases factor into free W5 local phases phi_0..phi_4).
W5_TREES: dict[str, tuple[tuple[int, int, float], ...]] = {
    # Tree A (recommended): Q4 first (longest T1=86.4 us, steepest flux, shortest 0.464 rad swap
    # while Q0 has no prior entanglement), Q2 third (shortest T2*=11.6 us), Q1 last (anomaly).
    "star_q4_q3_q2_q1": (
        (0, 4, 1.0 / 5.0),
        (0, 3, 1.0 / 4.0),
        (0, 2, 1.0 / 3.0),
        (0, 1, 1.0 / 2.0),
    ),
    # Tree B (deep-flux backup): routes Q4 via Q3->Q4 (gentler flux slope) instead of Q0->Q4.
    "branch_q3_q4": (
        (0, 3, 2.0 / 5.0),
        (3, 4, 1.0 / 2.0),
        (0, 2, 1.0 / 3.0),
        (0, 1, 1.0 / 2.0),
    ),
    # Tree C (verified Artifact X-5 XY-coupled tree — (0,3) has g_03 ~ 0, so Q3 is reached via Q4->Q3
    # by tuning higher-frequency Q3 down to Q4!):
    "branch_q4_q3": (
        (0, 4, 2.0 / 5.0),
        (4, 3, 1.0 / 2.0),
        (0, 2, 1.0 / 3.0),
        (0, 1, 1.0 / 2.0),
    ),
}

# Confirmed Artifact X-5 flux-0 parameters (with neighbors in |0>)
DEFAULT_FREQS_GHZ: dict[int, float] = {
    0: 5.46497643761425,
    1: 5.171585692992726,
    2: 5.0613868071819,
    3: 5.309746103317385,
    4: 4.9301931305034525,
}
DEFAULT_PI_AMPS: dict[int, float] = {
    0: 0.3755056355139572,
    1: 0.41049560538577873,
    2: 0.42779540745102845,
    3: 0.37267606451295227,
    4: 0.13645109214216422,
}
DEFAULT_T1_US: dict[int, float] = {
    0: 53.8752,
    1: 68.9422,
    2: 55.0511,
    3: 40.2356,
    4: 86.3626,
}
DEFAULT_T2_US: dict[int, float] = {
    0: 40.1022,  # Phase 1 Ramsey estimate (Phase 2 long Ramsey was noisy on Q0 due to readout decay)
    1: 23.6011,  # Phase 1 Ramsey estimate (conservative; Phase 2 long hit 500 us bound)
    2: 11.6194,  # Phase 2 long Ramsey
    3: 54.5456,  # Phase 2 long Ramsey (Q0=|0>)
    4: 34.6844,  # Phase 2 long Ramsey
}
DEFAULT_ZZ_MHZ: dict[tuple[int, int], float] = {
    (0, 3): 20.09775,
}
DEFAULT_ANHARMONICITY_GHZ: dict[int, float] = {
    0: -0.22042,
    1: -0.25545,
    2: -0.21980,
    3: -0.19910,
    4: -0.18560,
}
DEFAULT_SQUID_D: dict[int, float] = {
    0: 0.0,
    1: 0.55,
    2: 0.51,
    3: 0.36,
    4: 0.60,
}
DEFAULT_QUBIT_DRAG_NS: dict[int, float] = {
    0: 0.0,
    1: 0.0,
    2: 0.0,
    3: 0.0,
    4: 0.0,
}
DEFAULT_XY_COUPLING_MHZ: dict[tuple[int, int], float] = {
    (0, 1): 1.840,
    (0, 2): 1.720,
    (0, 4): 1.910,
    (3, 4): 1.582,
}
# Verified Artifact X-5 non-Markovian AC frequency modulation modes:
#   Q0: 120 kHz @ 40 kHz (800 ns Echo refocus -> 10 us negative Echo inversion -0.21)
#   Q1: 1.05 MHz @ 2.04 MHz (491 ns coherence revival & 500 ns Echo anti-refocusing) + 120 kHz @ 40 kHz
DEFAULT_NON_MARKOVIAN_AC_MOD: dict[int, list[tuple[float, float]]] = {
    0: [(0.120, 0.040)],
    1: [(1.050, 2.040), (0.120, 0.040)],
}


def fit_short_echo_t2_us(rows: Sequence[Mapping[str, Any]]) -> float | None:
    """Fit single-exponential `c_echo(t) = exp(-t / T2)` to short-delay echo points (in us)."""
    ts_list: list[float] = []
    cs_list: list[float] = []
    for r in rows:
        t_ns = r.get("total_idle_ns")
        c_val = r.get("c_echo")
        if t_ns is None or c_val is None:
            continue
        tf = float(t_ns) * 1e-3
        cf = float(c_val)
        if tf > 0.0 and cf > 0.0:
            ts_list.append(tf)
            cs_list.append(cf)
    if not ts_list:
        return None
    ts = np.asarray(ts_list, dtype=np.float64)
    cs = np.asarray(cs_list, dtype=np.float64)
    grid = np.linspace(0.2, 20.0, 1981)
    preds = np.exp(-ts[:, None] / grid[None, :])
    errs = np.sum((preds - cs[:, None]) ** 2, axis=0)
    return float(grid[int(np.argmin(errs))])


def canonical_pair(a: int, b: int) -> tuple[int, int]:
    """Return canonical sorted qubit pair `(min(a, b), max(a, b))`."""
    ia, ib = int(a), int(b)
    return (ia, ib) if ia < ib else (ib, ia)


def wrap_pi(angle: float) -> float:
    """Wrap angle in radians into (-pi, pi]."""
    w = (float(angle) + math.pi) % (2.0 * math.pi) - math.pi
    return math.pi if w == -math.pi else float(w)


def clamp_amp(amp: float) -> float:
    """Clamp a pulse amplitude to the hardware-safe range [0.005, 1.0]."""
    val = float(amp)
    if not math.isfinite(val):
        raise ValueError(f"Non-finite amplitude: {amp!r}")
    return float(min(max(val, AMP_MIN), AMP_MAX))


def lifted_gaussian_area_factor() -> float:
    """Dimensionless area c_g = (1/T) * int_0^T g(tau) dtau for sigma = T/4 lifted Gaussian."""
    e0 = math.exp(-2.0)
    gauss_int = 0.25 * math.sqrt(2.0 * math.pi) * math.erf(math.sqrt(2.0))
    return (gauss_int - e0) / (1.0 - e0)


_LIFTED_GAUSS_C_G: float = lifted_gaussian_area_factor()


def lifted_gaussian_envelope(tau: np.ndarray, duration_ns: float) -> tuple[np.ndarray, np.ndarray]:
    """Evaluate lifted Gaussian g(tau) and derivative dg/dtau on `0 <= tau <= duration_ns`."""
    T = float(duration_ns)
    sigma = 0.25 * T
    e0 = math.exp(-2.0)
    inv_norm = 1.0 / (1.0 - e0)
    dt = np.asarray(tau, dtype=float) - 0.5 * T
    inv_s2 = 1.0 / (sigma * sigma)
    raw = np.exp(-0.5 * dt * dt * inv_s2)
    g = (raw - e0) * inv_norm
    dg = -(dt * inv_s2) * raw * inv_norm
    return g, dg


def refit_q0_squid_d_from_measured(
    flux_summary: Mapping[str, Any],
    *,
    true_f0_ghz: float,
    alpha0_ghz: float,
    old_f0_drive_ghz: float = DEFAULT_FREQS_GHZ[0],
) -> float | None:
    """Refit Q0 SQUID asymmetry d_0 from measured step6_flux_probe data after correcting Q0 drive detuning.

    Uses ONLY real measured Phase 2 flux-curve data points and real measured Q0 frequency;
    never fits to simulator outputs.
    """
    q0_curve = flux_summary.get("qubits", {}).get("0", {}).get("curve", {})
    pts = q0_curve.get("points") if isinstance(q0_curve, dict) else None
    if not isinstance(pts, list) or not pts:
        return None
    detuning_corr_mhz = (float(old_f0_drive_ghz) - float(true_f0_ghz)) * 1e3
    obs_list: list[tuple[float, float, float]] = []
    for p in pts:
        if not isinstance(p, dict):
            continue
        fl = p.get("flux")
        df = p.get("df_mhz")
        err = p.get("df_err_mhz")
        if fl is None or df is None or err is None:
            continue
        obs_list.append((float(fl), float(df) + detuning_corr_mhz, max(float(err), 0.5)))
    if not obs_list:
        return None
    d_grid = np.linspace(0.0, 0.8, 801)
    best_d = 0.0
    best_chi2 = float("inf")
    f0 = float(true_f0_ghz)
    a0 = float(alpha0_ghz)
    for d_try in d_grid:
        d_f = float(d_try)
        chi2 = 0.0
        for fl, obs_mhz, err_mhz in obs_list:
            c = math.cos(math.pi * fl)
            s = math.sin(math.pi * fl)
            pred_ghz = (f0 - a0) * ((c * c + d_f * d_f * s * s) ** 0.25) + a0
            pred_mhz = (pred_ghz - f0) * 1e3
            chi2 += ((obs_mhz - pred_mhz) / err_mhz) ** 2
        if chi2 < best_chi2:
            best_chi2 = chi2
            best_d = d_f
    return float(round(best_d, 4))


@dataclass
class ChipModel:
    """Physical parameters of the 5-qubit Artifact X-5 digital twin."""

    freqs_ghz: dict[int, float] = field(default_factory=lambda: dict(DEFAULT_FREQS_GHZ))
    pi_amps: dict[int, float] = field(default_factory=lambda: dict(DEFAULT_PI_AMPS))
    t1_us: dict[int, float] = field(default_factory=lambda: dict(DEFAULT_T1_US))
    t2_us: dict[int, float] = field(default_factory=lambda: dict(DEFAULT_T2_US))
    coupled_pairs: set[tuple[int, int]] = field(default_factory=lambda: set(DEFAULT_COUPLED_PAIRS))
    nominal_cz_ns: float = 200.0
    zz_mhz: dict[tuple[int, int], float] = field(default_factory=lambda: dict(DEFAULT_ZZ_MHZ))
    xy_coupling_mhz: dict[tuple[int, int], float] = field(default_factory=dict)
    cz_angle_scale: dict[tuple[int, int], float] = field(default_factory=dict)
    cz_stray_z_rad: dict[tuple[int, int], tuple[float, float]] = field(default_factory=dict)
    anharmonicity_ghz: dict[int, float] = field(default_factory=lambda: dict(DEFAULT_ANHARMONICITY_GHZ))
    squid_d: dict[int, float] = field(default_factory=lambda: dict(DEFAULT_SQUID_D))
    qubit_drag_ns: dict[int, float] = field(default_factory=lambda: dict(DEFAULT_QUBIT_DRAG_NS))
    ac_freq_mod_mhz: dict[int, list[tuple[float, float]]] = field(default_factory=dict)
    cal_pulse_ns: float = CAL_PULSE_NS
    q0_readout_p0_given_1: float = 0.174
    q0_readout_p1_given_0: float = 0.0226

    def __post_init__(self) -> None:
        self.coupled_pairs = {canonical_pair(a, b) for (a, b) in self.coupled_pairs}
        self.zz_mhz = {canonical_pair(a, b): float(v) for (a, b), v in self.zz_mhz.items()}
        self.xy_coupling_mhz = {
            canonical_pair(a, b): float(v)
            for (a, b), v in self.xy_coupling_mhz.items()
            if abs(float(v)) > 0.0
        }
        self.cz_angle_scale = {
            canonical_pair(a, b): float(v) for (a, b), v in self.cz_angle_scale.items()
        }
        norm_stray: dict[tuple[int, int], tuple[float, float]] = {}
        for (a, b), (pa, pb) in self.cz_stray_z_rad.items():
            ia, ib = int(a), int(b)
            if ia < ib:
                norm_stray[(ia, ib)] = (float(pa), float(pb))
            else:
                norm_stray[(ib, ia)] = (float(pb), float(pa))
        self.cz_stray_z_rad = norm_stray

    def drive_strength_ghz(self, q: int) -> float:
        """Return K_q (GHz per amplitude unit) calibrated so pi_amps[q] over cal_pulse_ns gives pi."""
        return 1.0 / (2.0 * float(self.pi_amps[q]) * _LIFTED_GAUSS_C_G * float(self.cal_pulse_ns))

    def freq_at_flux_ghz(self, q: int, flux: float) -> float:
        """Exact Handout §3.1 asymmetric SQUID frequency f_q(phi)."""
        f_max = float(self.freqs_ghz[q])
        alpha = float(self.anharmonicity_ghz.get(q, -0.25))
        d_q = float(self.squid_d.get(q, 0.5))
        phi = float(flux)
        if abs(phi) < 1e-15:
            return f_max
        c = math.cos(math.pi * phi)
        s = math.sin(math.pi * phi)
        factor = (c * c + (d_q * d_q) * (s * s)) ** 0.25
        return (f_max - alpha) * factor + alpha

    def zz_03_mhz(self) -> float:
        """Convenience accessor for the primary Q0-Q3 static ZZ shift in MHz."""
        return float(self.zz_mhz.get((0, 3), 0.0))

    def effective_t2_us(self, q: int) -> float:
        """Return physically CPTP-valid T2 <= 2*T1 in us for qubit q."""
        t1 = max(float(self.t1_us[q]), 1e-6)
        t2 = max(float(self.t2_us[q]), 1e-6)
        return min(t2, 2.0 * t1)

    def params_dict(self) -> dict[int, dict[str, float]]:
        """Return standard gate-parameter dict keyed by qubit index 0..4."""
        return {
            q: {
                "freq_ghz": float(self.freqs_ghz[q]),
                "pi_amp": clamp_amp(self.pi_amps[q]),
                "pi2_amp": clamp_amp(0.5 * float(self.pi_amps[q])),
            }
            for q in ALL_QUBITS
        }

    @classmethod
    def from_measured_results(
        cls,
        *,
        summary_path: str | Path | None = None,
        zz_summary_path: str | Path | None = None,
        q3_recal_path: str | Path | None = None,
        coherence_summary_path: str | Path | None = None,
        cz_topology_path: str | Path | None = None,
        quick_confirm_path: str | Path | None = None,
        high_fidelity_cal_path: str | Path | None = None,
        flux_summary_path: str | Path | None = None,
        leakage_summary_path: str | Path | None = None,
        step5_diagnostics_path: str | Path | None = None,
        include_non_markovian: bool = False,
    ) -> ChipModel:
        """Build a ChipModel strictly from saved measured Phase 1–3 JSON summaries."""
        freqs = dict(DEFAULT_FREQS_GHZ)
        pi_amps = dict(DEFAULT_PI_AMPS)
        t1_us = dict(DEFAULT_T1_US)
        t2_us = dict(DEFAULT_T2_US)
        coupled = set(DEFAULT_COUPLED_PAIRS)
        zz_mhz = dict(DEFAULT_ZZ_MHZ)
        xy_coupling_mhz: dict[tuple[int, int], float] = {}
        cz_angle_scale: dict[tuple[int, int], float] = {}
        anharmonicity_ghz = dict(DEFAULT_ANHARMONICITY_GHZ)
        squid_d = dict(DEFAULT_SQUID_D)
        qubit_drag_ns = dict(DEFAULT_QUBIT_DRAG_NS)
        ac_freq_mod_mhz: dict[int, list[tuple[float, float]]] = (
            {q: list(modes) for q, modes in DEFAULT_NON_MARKOVIAN_AC_MOD.items()}
            if include_non_markovian
            else {}
        )
        q0_p0_1 = 0.174
        q0_p1_0 = 0.0226
        old_f0_phase1 = float(DEFAULT_FREQS_GHZ[0])

        def _read(p: str | Path | None) -> dict[str, Any] | None:
            if p is None:
                return None
            fp = Path(p)
            if not fp.exists():
                return None
            with fp.open("r", encoding="utf-8") as fh:
                return json.load(fh)

        p1 = _read(summary_path)
        if p1 and isinstance(p1.get("qubits"), dict):
            for q in ALL_QUBITS:
                qd = p1["qubits"].get(str(q))
                if not isinstance(qd, dict):
                    continue
                if "freq_ghz" in qd:
                    freqs[q] = float(qd["freq_ghz"])
                    if q == 0:
                        old_f0_phase1 = float(qd["freq_ghz"])
                if "pi_amp" in qd:
                    pi_amps[q] = clamp_amp(float(qd["pi_amp"]))
                if "t1_us" in qd and qd["t1_us"] is not None:
                    val = float(qd["t1_us"])
                    if 1.0 <= val <= 500.0:
                        t1_us[q] = val
                if "t2_us" in qd and qd["t2_us"] is not None:
                    val = float(qd["t2_us"])
                    if 1.0 <= val < 250.0:
                        t2_us[q] = val

        zz = _read(zz_summary_path)
        if zz:
            if isinstance(zz.get("fit_q0_0"), dict) and "freq_ghz" in zz["fit_q0_0"]:
                freqs[3] = float(zz["fit_q0_0"]["freq_ghz"])
            if "zz_shift_mhz" in zz and zz["zz_shift_mhz"] is not None:
                zz_mhz[(0, 3)] = float(zz["zz_shift_mhz"])
            if "q0_mean_p1_when_1" in zz and zz["q0_mean_p1_when_1"] is not None:
                q0_p0_1 = float(min(max(1.0 - float(zz["q0_mean_p1_when_1"]), 0.0), 0.45))
            if "q0_mean_p1_when_0" in zz and zz["q0_mean_p1_when_0"] is not None:
                q0_p1_0 = float(min(max(float(zz["q0_mean_p1_when_0"]), 0.0), 0.25))

        q3r = _read(q3_recal_path)
        if q3r:
            if "pi_amp" in q3r:
                pi_amps[3] = clamp_amp(float(q3r["pi_amp"]))
            elif isinstance(q3r.get("fit"), dict) and "pi_amp" in q3r["fit"]:
                pi_amps[3] = clamp_amp(float(q3r["fit"]["pi_amp"]))

        coh = _read(coherence_summary_path)
        if coh and isinstance(coh.get("qubits"), dict):
            for q in ALL_QUBITS:
                qd = coh["qubits"].get(str(q))
                if not isinstance(qd, dict):
                    continue
                if "t1_us" in qd and qd["t1_us"] is not None:
                    val = float(qd["t1_us"])
                    if 1.0 <= val <= 500.0:
                        t1_us[q] = val
                # Use Phase 2 long-window T2* when it is well-constrained (not hitting 500 us rail
                # and not overwhelmed by uncertainty > 2x value, e.g. Q0 readout decay noise).
                t2_val = qd.get("t2_star_us")
                t2_err = qd.get("t2_star_err_us")
                if t2_val is not None:
                    v = float(t2_val)
                    e = float(t2_err) if t2_err is not None else 0.0
                    if 1.0 <= v < 250.0 and (e <= 1.5 * v):
                        t2_us[q] = v

        topo = _read(cz_topology_path)
        if topo and isinstance(topo.get("coupled_pairs"), list):
            coupled = {canonical_pair(p[0], p[1]) for p in topo["coupled_pairs"] if len(p) == 2}

        qc = _read(quick_confirm_path)
        if qc and isinstance(qc.get("analysis"), dict):
            an = qc["analysis"]
            # Q0 empirical DRAG optimum (e.g. -2.5 ns lifted 3pi from ~0.80 to 0.952)
            q0_drag = an.get("q0_drag")
            if isinstance(q0_drag, dict) and isinstance(q0_drag.get("best"), dict):
                d_val = q0_drag["best"].get("drag_ns")
                if d_val is not None and math.isfinite(float(d_val)):
                    qubit_drag_ns[0] = float(min(max(float(d_val), -5.0), 5.0))
            # Q1 short-delay echo reveals fast dephasing (~1.4-1.7 us) missed by 10 us long Ramsey
            echo_short = an.get("q0_q1_echo")
            if isinstance(echo_short, dict) and isinstance(echo_short.get("1"), list):
                t2_q1_fit = fit_short_echo_t2_us(echo_short["1"])
                if t2_q1_fit is not None and 0.2 <= t2_q1_fit < t2_us[1]:
                    t2_us[1] = t2_q1_fit

        leak = _read(leakage_summary_path)
        if leak and isinstance(leak.get("qubits"), dict):
            for q in ALL_QUBITS:
                ef = leak["qubits"].get(str(q), {}).get("ef_spectroscopy", {})
                if isinstance(ef, dict) and ef.get("anharmonicity_mhz") is not None:
                    anharmonicity_ghz[q] = float(ef["anharmonicity_mhz"]) * 1e-3

        flux_data = _read(flux_summary_path)
        if flux_data and isinstance(flux_data.get("qubits"), dict):
            for q in ALL_QUBITS:
                sf = flux_data["qubits"].get(str(q), {}).get("curve", {}).get("squid_fit", {})
                if isinstance(sf, dict) and sf.get("d_sym") is not None:
                    squid_d[q] = float(sf["d_sym"])

        hfc_data = _read(high_fidelity_cal_path)
        if hfc_data and isinstance(hfc_data.get("tasks"), dict):
            tasks_d = hfc_data["tasks"]
            q0f = tasks_d.get("q0_freq")
            if isinstance(q0f, dict) and q0f.get("freq_ghz") is not None:
                freqs[0] = float(q0f["freq_ghz"])
            q0a = tasks_d.get("q0_amp")
            if isinstance(q0a, dict) and q0a.get("pi_amp") is not None:
                pi_amps[0] = clamp_amp(float(q0a["pi_amp"]))
                # Resonant Q0 pi-pulse (#222-226) is flat 1pi..5pi at drag=0.0, superseding
                # the old detuned step8_quick_confirm drag=-2.5 ns workaround.
                qubit_drag_ns[0] = 0.0
            q1d = tasks_d.get("q1_diag")
            if isinstance(q1d, dict) and q1d.get("t2_star_est_us") is not None:
                v_q1 = float(q1d["t2_star_est_us"])
                if 1.0 <= v_q1 <= 200.0:
                    t2_us[1] = v_q1
            cz31 = tasks_d.get("cz31_cal")
            if isinstance(cz31, dict) and cz31.get("theta_31_rad") is not None:
                if abs(wrap_pi(float(cz31["theta_31_rad"]))) < 0.5:
                    coupled.discard((1, 3))
            w5_ex = tasks_d.get("w5_exchange")
            if isinstance(w5_ex, dict):
                for entry in w5_ex.values():
                    if not isinstance(entry, dict) or entry.get("mode") != "time":
                        continue
                    pair = entry.get("pair")
                    fit = entry.get("fit")
                    if (
                        isinstance(pair, list)
                        and len(pair) == 2
                        and isinstance(fit, dict)
                        and fit.get("g_mhz") is not None
                    ):
                        cpair = canonical_pair(pair[0], pair[1])
                        g_val = float(fit["g_mhz"])
                        amp_val = float(fit.get("amplitude", 1.0))
                        if math.isfinite(g_val) and 0.0 < g_val <= 10.0 and amp_val >= 0.50:
                            xy_coupling_mhz[cpair] = g_val
                        elif isinstance(fit.get("top_candidates"), list):
                            # Pick fundamental non-aliased candidate (<= 10 MHz) when top fit hit a +20 MHz alias
                            for cand in fit["top_candidates"]:
                                if not isinstance(cand, dict) or cand.get("g_mhz") is None:
                                    continue
                                cg = float(cand["g_mhz"])
                                ca = float(cand.get("amplitude", 0.0))
                                if math.isfinite(cg) and 0.0 < cg <= 10.0 and ca >= 0.50:
                                    xy_coupling_mhz[cpair] = cg
                                    break
                # Fill calibrated joint-fit fundamental g_01 / g_34 if off-resonant single sweep aliased
                for cpair, g_def in DEFAULT_XY_COUPLING_MHZ.items():
                    if cpair not in xy_coupling_mhz and cpair in coupled:
                        xy_coupling_mhz[cpair] = g_def
            # Auto-load calibrated CZ(0,1) & CZ(0,2) angle scales from high_fidelity_cal
            cz_jit = tasks_d.get("cz_jit_cal")
            if isinstance(cz_jit, dict):
                rec_durs = cz_jit.get("recommended_cz_durations_ns")
                if isinstance(rec_durs, dict):
                    for k_str in ("2", "4"):
                        if k_str in rec_durs and rec_durs[k_str] is not None:
                            d_k = float(rec_durs[k_str])
                            if 50.0 <= d_k <= 400.0 and not math.isclose(d_k, 200.0, abs_tol=1e-3):
                                cz_angle_scale[(0, int(k_str))] = 200.0 / d_k
            cz01_durs: list[float] = []
            for key_cz01, field_dur in (
                ("cz01_revival_cal", "recommended_cz01_duration_ns"),
                ("cz01_interleaved_cal", "recommended_cz01_duration_ns"),
                ("cz01_cpmg_cal", "recommended_cz01_duration_ns"),
            ):
                blk = tasks_d.get(key_cz01)
                if isinstance(blk, dict) and blk.get(field_dur) is not None:
                    dv = float(blk[field_dur])
                    if 100.0 <= dv <= 300.0:
                        cz01_durs.append(dv)
            if cz01_durs:
                cz_angle_scale[(0, 1)] = 200.0 / float(np.mean(cz01_durs))
            # Refit Q0 d_0 from real step6 flux curve if true f0 was updated, then prefer direct flux_cal
            if flux_data is not None and abs(freqs[0] - old_f0_phase1) > 1e-4:
                d0_refit = refit_q0_squid_d_from_measured(
                    flux_data,
                    true_f0_ghz=freqs[0],
                    alpha0_ghz=anharmonicity_ghz[0],
                    old_f0_drive_ghz=old_f0_phase1,
                )
                if d0_refit is not None:
                    squid_d[0] = d0_refit
            q0fc = tasks_d.get("q0_flux_cal")
            if isinstance(q0fc, dict) and q0fc.get("d_0") is not None:
                squid_d[0] = float(q0fc["d_0"])
            if isinstance(w5_ex, dict):
                w5f01 = w5_ex.get("w5_flux_0_1")
                if (
                    isinstance(w5f01, dict)
                    and w5f01.get("implied_d_hi") is not None
                    and float(w5f01.get("max_transfer_p1") or 0.0) >= 0.50
                ):
                    squid_d[0] = float(w5f01["implied_d_hi"])
            q3fc = tasks_d.get("q3_flux_cal")
            if isinstance(q3fc, dict) and q3fc.get("d_3") is not None:
                squid_d[3] = float(q3fc["d_3"])

        s5_data = _read(step5_diagnostics_path)
        if s5_data and isinstance(s5_data.get("tasks"), dict):
            cz23 = s5_data["tasks"].get("cz23_check")
            if isinstance(cz23, dict) and cz23.get("coupled") is False:
                coupled.discard((2, 3))

        # Avoid double-counting non-Markovian dephasing as Markovian T2 decay when AC
        # frequency modulation is enabled on Q0/Q1 (short Ramsey/echo fits of ~7.4 us on
        # Q0 and ~1.7 us on Q1 are produced physically by the AC modes themselves).
        if include_non_markovian:
            t2_us[0] = max(float(t2_us[0]), float(DEFAULT_T2_US[0]))
            t2_us[1] = max(float(t2_us[1]), float(DEFAULT_T2_US[1]))

        return cls(
            freqs_ghz=freqs,
            pi_amps=pi_amps,
            t1_us=t1_us,
            t2_us=t2_us,
            coupled_pairs=coupled,
            zz_mhz=zz_mhz,
            xy_coupling_mhz=xy_coupling_mhz,
            cz_angle_scale=cz_angle_scale,
            anharmonicity_ghz=anharmonicity_ghz,
            squid_d=squid_d,
            qubit_drag_ns=qubit_drag_ns,
            ac_freq_mod_mhz=ac_freq_mod_mhz,
            q0_readout_p0_given_1=q0_p0_1,
            q0_readout_p1_given_0=q0_p1_0,
        )


# ---------------------------------------------------------------------------
# Precomputed basis bitmasks for fast vectorized 5-qubit diagonal Hamiltonians
# ---------------------------------------------------------------------------

_BASIS_IDX = np.arange(DIM, dtype=np.int64)
_QUBIT_BITS: tuple[np.ndarray, ...] = tuple(
    ((_BASIS_IDX >> (N_QUBITS - 1 - q)) & 1).astype(np.float64) for q in ALL_QUBITS
)

# For each qubit q, indices of the 16 states with b_q == 0 and matching states with b_q == 1
_QUBIT_PAIRS_01: tuple[tuple[np.ndarray, np.ndarray], ...] = tuple(
    (
        _BASIS_IDX[((_BASIS_IDX >> (N_QUBITS - 1 - q)) & 1) == 0],
        _BASIS_IDX[((_BASIS_IDX >> (N_QUBITS - 1 - q)) & 1) == 1],
    )
    for q in ALL_QUBITS
)


def _diagonal_energies_rad_ns(model: ChipModel, fluxes: Mapping[int, float]) -> np.ndarray:
    """Compute diagonal Hamiltonian eigenvalues E_diag (rad/ns) of shape (32,) in flux-0 frame."""
    e = np.zeros(DIM, dtype=np.float64)
    for q in ALL_QUBITS:
        df_ghz = model.freq_at_flux_ghz(q, fluxes[q]) - float(model.freqs_ghz[q])
        if abs(df_ghz) > 0.0:
            e += (2.0 * math.pi * df_ghz) * _QUBIT_BITS[q]
    for (a, b), zeta_mhz in model.zz_mhz.items():
        if abs(zeta_mhz) > 0.0:
            e += (2.0 * math.pi * zeta_mhz * 1e-3) * (_QUBIT_BITS[a] * _QUBIT_BITS[b])
    return e


def _apply_diagonal_unitary(rho: np.ndarray, phases_rad: np.ndarray) -> np.ndarray:
    """Apply diagonal unitary U = diag(exp(-i * phases_rad)) to 32x32 density matrix."""
    u = np.exp(-1j * phases_rad)
    return (u[:, None] * rho) * np.conj(u)[None, :]


def _apply_decoherence_all(rho: np.ndarray, model: ChipModel, dt_ns: float) -> np.ndarray:
    """Apply exact single-qubit Lindblad T1/T2 Kraus channels to all 5 qubits over dt_ns."""
    if dt_ns <= 0.0:
        return rho
    dt_us = dt_ns * 1e-3
    tensor = rho.reshape((2,) * (2 * N_QUBITS)).copy()
    for q in ALL_QUBITS:
        t1 = max(float(model.t1_us[q]), 1e-6)
        t2 = model.effective_t2_us(q)
        e1 = math.exp(-dt_us / t1)
        p_decay = 1.0 - e1
        lam = math.exp(-dt_us / t2)

        idx00 = [slice(None)] * (2 * N_QUBITS)
        idx11 = [slice(None)] * (2 * N_QUBITS)
        idx01 = [slice(None)] * (2 * N_QUBITS)
        idx10 = [slice(None)] * (2 * N_QUBITS)

        idx00[q], idx00[N_QUBITS + q] = 0, 0
        idx11[q], idx11[N_QUBITS + q] = 1, 1
        idx01[q], idx01[N_QUBITS + q] = 0, 1
        idx10[q], idx10[N_QUBITS + q] = 1, 0

        t00, t11, t01, t10 = tuple(idx00), tuple(idx11), tuple(idx01), tuple(idx10)
        rho11 = tensor[t11].copy()
        tensor[t00] = tensor[t00] + p_decay * rho11
        tensor[t11] = e1 * rho11
        tensor[t01] *= lam
        tensor[t10] *= lam

    return tensor.reshape(DIM, DIM)


def _build_common_frame_hamiltonian(
    model: ChipModel,
    fluxes: Mapping[int, float],
    f_common_ghz: float = 5.0,
) -> tuple[np.ndarray, np.ndarray]:
    """Build exact 32x32 Hermitian Hamiltonian H_common (rad/ns) and frame-offset vector omega_ref_off.

    Includes flux-tuned qubit frequencies, static ZZ shifts, and transverse XY couplings
    H_XY = sum_{(a,b)} 2*pi*g_ab (|10><01|_{ab} + |01><10|_{ab}).
    """
    diag = np.zeros(DIM, dtype=np.float64)
    omega_ref_off = np.zeros(DIM, dtype=np.float64)
    for q in ALL_QUBITS:
        fq_phi = model.freq_at_flux_ghz(q, fluxes[q])
        diag += (2.0 * math.pi * (fq_phi - f_common_ghz)) * _QUBIT_BITS[q]
        omega_ref_off += (2.0 * math.pi * (float(model.freqs_ghz[q]) - f_common_ghz)) * _QUBIT_BITS[q]
    for (a, b), zeta_mhz in model.zz_mhz.items():
        if abs(zeta_mhz) > 0.0:
            diag += (2.0 * math.pi * zeta_mhz * 1e-3) * (_QUBIT_BITS[a] * _QUBIT_BITS[b])

    H = np.diag(diag.astype(np.complex128))
    for (a, b), g_mhz in model.xy_coupling_mhz.items():
        if abs(g_mhz) <= 0.0:
            continue
        omega_g = 2.0 * math.pi * float(g_mhz) * 1e-3
        bit_a = 1 << (N_QUBITS - 1 - int(a))
        bit_b = 1 << (N_QUBITS - 1 - int(b))
        flip_mask = bit_a | bit_b
        # Find all basis states with bit_a == 1 and bit_b == 0
        mask_10 = ((_BASIS_IDX & bit_a) != 0) & ((_BASIS_IDX & bit_b) == 0)
        idx_10 = _BASIS_IDX[mask_10]
        idx_01 = idx_10 ^ flip_mask
        H[idx_10, idx_01] += omega_g
        H[idx_01, idx_10] += omega_g
    return H, omega_ref_off


def _evolve_free(
    rho: np.ndarray,
    model: ChipModel,
    fluxes: Mapping[int, float],
    duration_ns: float,
    *,
    include_decoherence: bool,
    max_chunk_ns: float = 25.0,
    t_start_ns: float = 0.0,
) -> np.ndarray:
    """Evolve rho under H_0_rot + H_ZZ (+ H_XY if xy_coupling_mhz is set) and Lindblad T1/T2."""
    T = float(duration_ns)
    if T <= 0.0:
        return rho

    has_xy = bool(model.xy_coupling_mhz)
    if not has_xy:
        e_diag = _diagonal_energies_rad_ns(model, fluxes)
        if not include_decoherence:
            return _apply_diagonal_unitary(rho, e_diag * T)

        max_zz_mhz = max((abs(float(v)) for v in model.zz_mhz.values()), default=0.0)
        if max_zz_mhz > 0.0:
            eff_chunk = min(float(max_chunk_ns), 80.0 / max_zz_mhz)
            n_chunks = max(1, int(math.ceil(T / max(eff_chunk, 0.25))))
        else:
            n_chunks = 1
        dt = T / n_chunks
        for _ in range(n_chunks):
            rho = _apply_decoherence_all(rho, model, 0.5 * dt)
            rho = _apply_diagonal_unitary(rho, e_diag * dt)
            rho = _apply_decoherence_all(rho, model, 0.5 * dt)
        return rho

    # Exact common-frame unitary evolution with transverse XY couplings
    H_common, omega_ref_off = _build_common_frame_hamiltonian(model, fluxes)
    evals, evecs = np.linalg.eigh(H_common)
    evecs_dag = evecs.conj().T

    if not include_decoherence:
        u_common = (evecs * np.exp(-1j * evals * T)[None, :]) @ evecs_dag
        t0 = float(t_start_ns)
        t1 = t0 + T
        u_rot = (np.exp(1j * omega_ref_off * t1)[:, None] * u_common) * np.exp(-1j * omega_ref_off * t0)[None, :]
        return u_rot @ rho @ u_rot.conj().T

    max_rate_mhz = max(
        [abs(float(v)) for v in model.zz_mhz.values()]
        + [abs(float(v)) for v in model.xy_coupling_mhz.values()]
        + [1.0]
    )
    eff_chunk = min(float(max_chunk_ns), 80.0 / max_rate_mhz)
    n_chunks = max(1, int(math.ceil(T / max(eff_chunk, 0.5))))
    dt = T / n_chunks
    u_common_dt = (evecs * np.exp(-1j * evals * dt)[None, :]) @ evecs_dag
    for c_idx in range(n_chunks):
        t0 = float(t_start_ns) + c_idx * dt
        t1 = t0 + dt
        rho = _apply_decoherence_all(rho, model, 0.5 * dt)
        u_rot = (np.exp(1j * omega_ref_off * t1)[:, None] * u_common_dt) * np.exp(-1j * omega_ref_off * t0)[None, :]
        rho = u_rot @ rho @ u_rot.conj().T
        rho = _apply_decoherence_all(rho, model, 0.5 * dt)
    return rho


def _apply_2x2_block_unitary(
    rho: np.ndarray,
    idx0: np.ndarray,
    idx1: np.ndarray,
    u00: np.ndarray,
    u01: np.ndarray,
    u10: np.ndarray,
    u11: np.ndarray,
) -> np.ndarray:
    """Apply 16 independent 2x2 unitaries on pairs (idx0[k], idx1[k]) to 32x32 rho: U rho U^dag."""
    # Left multiply: tmp = U @ rho
    tmp = np.empty_like(rho)
    r0 = rho[idx0, :]
    r1 = rho[idx1, :]
    tmp[idx0, :] = u00[:, None] * r0 + u01[:, None] * r1
    tmp[idx1, :] = u10[:, None] * r0 + u11[:, None] * r1

    # Right multiply: out = tmp @ U^dag
    out = np.empty_like(rho)
    c0 = tmp[:, idx0]
    c1 = tmp[:, idx1]
    out[:, idx0] = c0 * np.conj(u00)[None, :] + c1 * np.conj(u01)[None, :]
    out[:, idx1] = c0 * np.conj(u10)[None, :] + c1 * np.conj(u11)[None, :]
    return out


def _compose_2x2_slice(
    u00: np.ndarray,
    u01: np.ndarray,
    u10: np.ndarray,
    u11: np.ndarray,
    e0: np.ndarray,
    e1: np.ndarray,
    omega_10: complex,
    dt_ns: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Left-multiply 16 2x2 unitaries by exact exp(-i * dt * H_2x2).

    Each 2x2 block has Hamiltonian:
        H = [[e0, conj(omega_10)], [omega_10, e1]]
          = e_avg * I + hx * sigma_x + hy * sigma_y + hz * sigma_z
    where:
        e_avg = 0.5 * (e0 + e1)
        hz    = 0.5 * (e0 - e1)
        hx    = Re(omega_10)
        hy    = Im(omega_10)   (since sigma_y = [[0, -i], [i, 0]], so <1|hy*sigma_y|0> = i*hy)
    """
    e_avg = 0.5 * (e0 + e1)
    hz = 0.5 * (e0 - e1)
    hx = float(omega_10.real)
    hy = float(omega_10.imag)
    h_norm = np.sqrt(hx * hx + hy * hy + hz * hz)

    phase = np.exp(-1j * e_avg * dt_ns)
    angle = h_norm * dt_ns
    c = np.cos(angle)
    # sinc-like factor: sin(h*dt) / h = dt * sinc(h*dt/pi)
    s_over_h = np.where(h_norm > 1e-12, np.sin(angle) / np.maximum(h_norm, 1e-12), dt_ns)

    # S = phase * (c*I - i * s_over_h * (hx*X + hy*Y + hz*Z))
    # Note: (hx*X + hy*Y + hz*Z) = [[hz, hx - i*hy], [hx + i*hy, -hz]]
    #                            = [[hz, conj(omega_10)], [omega_10, -hz]]
    s00 = phase * (c - 1j * s_over_h * hz)
    s11 = phase * (c + 1j * s_over_h * hz)
    s01 = phase * (-1j * s_over_h * np.conj(omega_10))
    s10 = phase * (-1j * s_over_h * omega_10)

    n00 = s00 * u00 + s01 * u10
    n01 = s00 * u01 + s01 * u11
    n10 = s10 * u00 + s11 * u10
    n11 = s10 * u01 + s11 * u11
    return n00, n01, n10, n11


def _evolve_pulse(
    rho: np.ndarray,
    model: ChipModel,
    fluxes: Mapping[int, float],
    t_start_ns: float,
    op: Mapping[str, Any],
    *,
    dt_ns: float,
    max_decohere_chunk_ns: float,
    include_decoherence: bool,
) -> np.ndarray:
    """Apply an exact piecewise-constant lifted-Gaussian pulse on qubit q in the drive frame.

    Transforms qubit q into the drive rotating frame V(t) = exp(+i*dw*t*|1><1|_q) where
    dw = 2*pi*(f_ref[q] - f_d). In this frame the drive envelope has NO fast carrier
    oscillation even at large flux detunings (hundreds of MHz), and the diagonal detuning
    on |1>_q is simply 2*pi*(f_q(flux_q) - f_d) + omega_ZZ. Transforming back via
    V(t_end) @ U_drive @ V(t_start)^dag preserves exact Handout §3.2 oscillator phase continuity.
    """
    q = int(op["qubit"])
    amp = float(op["amplitude"])
    f_d = float(op["frequency_ghz"])
    T = float(op["duration_ns"])
    phase_rad = float(op.get("phase_rad", 0.0))
    drag = float(op.get("drag", 0.0))

    if T <= 0.0:
        return rho

    e_diag = _diagonal_energies_rad_ns(model, fluxes)
    idx0, idx1 = _QUBIT_PAIRS_01[q]
    e0 = e_diag[idx0]
    e1 = e_diag[idx1]

    k_q = model.drive_strength_ghz(q)
    f_ref_q = float(model.freqs_ghz[q])
    delta_omega_drive = 2.0 * math.pi * (f_ref_q - f_d)
    # In the drive frame, |1>_q acquires +delta_omega_drive so e1_drive - e0 = 2*pi*(f_q(flux) - f_d) + omega_ZZ
    e1_drive = e1 + delta_omega_drive

    n_chunks = (
        max(1, int(math.ceil(T / max_decohere_chunk_ns))) if include_decoherence else 1
    )
    chunk_dur = T / n_chunks
    steps_per_chunk = max(4, int(math.ceil(chunk_dur / max(dt_ns, 0.05))))
    sub_dt = chunk_dur / steps_per_chunk

    # Precompute full-pulse normalized envelope so discrete sum matches exact analytic area c_g * T
    total_steps = n_chunks * steps_per_chunk
    all_taus = (np.arange(total_steps, dtype=np.float64) + 0.5) * sub_dt
    g_all, dg_all = lifted_gaussian_envelope(all_taus, T)
    g_area_discrete = float(np.sum(g_all) * sub_dt)
    g_area_exact = _LIFTED_GAUSS_C_G * T
    if g_area_discrete > 1e-15:
        area_corr = g_area_exact / g_area_discrete
        g_all = g_all * area_corr
        dg_all = dg_all * area_corr

    pref = math.pi * k_q * amp  # 0.5 * 2*pi * K_q * amp
    phase_fac = np.exp(1j * phase_rad)
    omega_10_all = pref * (g_all + 1j * drag * dg_all) * phase_fac

    for c_idx in range(n_chunks):
        t_c0 = t_start_ns + c_idx * chunk_dur
        t_c1 = t_c0 + chunk_dur
        if include_decoherence:
            rho = _apply_decoherence_all(rho, model, 0.5 * chunk_dur)

        # Accumulate exact drive-frame unitary over this chunk across 16 spectator blocks
        u00 = np.ones(16, dtype=np.complex128)
        u01 = np.zeros(16, dtype=np.complex128)
        u10 = np.zeros(16, dtype=np.complex128)
        u11 = np.ones(16, dtype=np.complex128)

        s0 = c_idx * steps_per_chunk
        for s_idx in range(s0, s0 + steps_per_chunk):
            u00, u01, u10, u11 = _compose_2x2_slice(
                u00, u01, u10, u11, e0, e1_drive, complex(omega_10_all[s_idx]), sub_dt
            )

        # Transform chunk unitary back from drive frame to flux-0 reference frame:
        # U_rot = V(t_c1) @ U_drive @ V(t_c0)^dag, where V(t) = diag(1, exp(+i*dw*t))
        if abs(delta_omega_drive) > 0.0:
            v_start_conj = np.exp(-1j * delta_omega_drive * t_c0)
            v_end = np.exp(1j * delta_omega_drive * t_c1)
            u01 = u01 * v_start_conj
            u10 = v_end * u10
            u11 = (v_end * v_start_conj) * u11

        rho = _apply_2x2_block_unitary(rho, idx0, idx1, u00, u01, u10, u11)

        if include_decoherence:
            rho = _apply_decoherence_all(rho, model, 0.5 * chunk_dur)

    return rho


def _evolve_cz(
    rho: np.ndarray,
    model: ChipModel,
    fluxes: Mapping[int, float],
    op: Mapping[str, Any],
    *,
    include_decoherence: bool,
    max_chunk_ns: float = 25.0,
    t_start_ns: float = 0.0,
) -> tuple[np.ndarray, float]:
    """Apply exact Handout §3.3 CZ: free(T/2) -> conditional phase e^{i*theta} on |11> -> free(T/2)."""
    a, b = int(op["qubits"][0]), int(op["qubits"][1])
    T = float(op.get("duration_ns") if op.get("duration_ns") is not None else model.nominal_cz_ns)
    pair = canonical_pair(a, b)

    rho = _evolve_free(
        rho,
        model,
        fluxes,
        0.5 * T,
        include_decoherence=include_decoherence,
        max_chunk_ns=max_chunk_ns,
        t_start_ns=t_start_ns,
    )

    # Instant conditional phase on |11>_{a,b} if coupled, plus optional stray single-qubit Z phases
    # Remember _apply_diagonal_unitary applies exp(-i * phases_rad), so e^{+i*theta} is phases_rad = -theta.
    phases = np.zeros(DIM, dtype=np.float64)
    if pair in model.coupled_pairs:
        scale = float(model.cz_angle_scale.get(pair, 1.0))
        theta = math.pi * (T / float(model.nominal_cz_ns)) * scale
        phases -= theta * (_QUBIT_BITS[a] * _QUBIT_BITS[b])

    if pair in model.cz_stray_z_rad:
        pa, pb = model.cz_stray_z_rad[pair]
        q_lo, q_hi = pair
        if abs(pa) > 0.0:
            phases += pa * _QUBIT_BITS[q_lo]
        if abs(pb) > 0.0:
            phases += pb * _QUBIT_BITS[q_hi]

    if np.any(phases != 0.0):
        rho = _apply_diagonal_unitary(rho, phases)

    rho = _evolve_free(
        rho,
        model,
        fluxes,
        0.5 * T,
        include_decoherence=include_decoherence,
        max_chunk_ns=max_chunk_ns,
        t_start_ns=t_start_ns + 0.5 * T,
    )
    return rho, T


def _ac_phase_integral_rad(
    t0_ns: float, t1_ns: float, amp_mhz: float, freq_mhz: float, phi0: float
) -> float:
    """Exact integral int_{t0}^{t1} 2*pi*(amp_mhz*1e-3)*cos(2*pi*(freq_mhz*1e-3)*t + phi0) dt."""
    if freq_mhz <= 1e-12:
        return 2.0 * math.pi * (amp_mhz * 1e-3) * math.cos(phi0) * (t1_ns - t0_ns)
    w = 2.0 * math.pi * (freq_mhz * 1e-3)
    return (amp_mhz / freq_mhz) * (math.sin(w * t1_ns + phi0) - math.sin(w * t0_ns + phi0))


def _van_der_corput(n: int, base: int) -> float:
    """Deterministic low-discrepancy Van der Corput radical-inverse sequence in [0, 1)."""
    val = 0.0
    denom = 1.0
    while n > 0:
        denom *= base
        val += (n % base) / denom
        n //= base
    return val


def _simulate_single_shot_ac(
    ops: Sequence[Mapping[str, Any]],
    mdl: ChipModel,
    mode_list: Sequence[tuple[int, float, float]],
    phis: Sequence[float],
    *,
    dt_ns: float,
    max_decohere_chunk_ns: float,
) -> tuple[np.ndarray, float, dict[int, float]]:
    """Simulate one deterministic phase realization of AC frequency modulation + Lindblad noise."""
    rho = np.zeros((DIM, DIM), dtype=np.complex128)
    rho[0, 0] = 1.0 + 0.0j
    fluxes: dict[int, float] = {q: 0.0 for q in ALL_QUBITS}
    t_ns = 0.0
    has_xy = bool(mdl.xy_coupling_mhz)

    def _evolve_free_ac(rho_in: np.ndarray, t0: float, dur: float) -> np.ndarray:
        if dur <= 0.0:
            return rho_in
        n_chunks = max(1, int(math.ceil(dur / 25.0)))
        sub = dur / n_chunks
        cur_t = t0
        e_diag = _diagonal_energies_rad_ns(mdl, fluxes)
        for _ in range(n_chunks):
            rho_in = _apply_decoherence_all(rho_in, mdl, 0.5 * sub)
            if has_xy:
                t_mid = cur_t + 0.5 * sub
                h_cf, f_ref_rad = _build_common_frame_hamiltonian(mdl, fluxes)
                for (qm, a_m, f_m), ph in zip(mode_list, phis):
                    df_rad = (
                        2.0
                        * math.pi
                        * (a_m * 1e-3)
                        * math.cos(2.0 * math.pi * (f_m * 1e-3) * t_mid + ph)
                    )
                    h_cf = h_cf + np.diag(df_rad * _QUBIT_BITS[qm])
                w, V = np.linalg.eigh(h_cf)
                u_cf = (V * np.exp(-1j * w * sub)) @ V.conj().T
                u_ref0 = np.exp(-1j * f_ref_rad * cur_t)
                u_ref1 = np.exp(+1j * f_ref_rad * (cur_t + sub))
                u_rot = (u_ref1[:, None] * u_cf) * u_ref0[None, :]
                rho_in = (u_rot @ rho_in) @ u_rot.conj().T
            else:
                phases = e_diag * sub
                for (qm, a_m, f_m), ph in zip(mode_list, phis):
                    phases = phases + _ac_phase_integral_rad(cur_t, cur_t + sub, a_m, f_m, ph) * _QUBIT_BITS[qm]
                if np.any(phases != 0.0):
                    rho_in = _apply_diagonal_unitary(rho_in, phases)
            rho_in = _apply_decoherence_all(rho_in, mdl, 0.5 * sub)
            cur_t += sub
        return rho_in

    for op in ops:
        kind = str(op["op"])
        if kind == "set_flux":
            fluxes[int(op["qubit"])] = float(op["flux"])
        elif kind == "idle":
            dur = float(op["duration_ns"])
            rho = _evolve_free_ac(rho, t_ns, dur)
            t_ns += dur
        elif kind == "cz":
            a, b = int(op["qubits"][0]), int(op["qubits"][1])
            dur = float(op.get("duration_ns") if op.get("duration_ns") is not None else mdl.nominal_cz_ns)
            pair = canonical_pair(a, b)
            rho = _evolve_free_ac(rho, t_ns, 0.5 * dur)
            phases = np.zeros(DIM, dtype=np.float64)
            if pair in mdl.coupled_pairs:
                scale = float(mdl.cz_angle_scale.get(pair, 1.0))
                theta = math.pi * (dur / float(mdl.nominal_cz_ns)) * scale
                phases -= theta * (_QUBIT_BITS[a] * _QUBIT_BITS[b])
            if pair in mdl.cz_stray_z_rad:
                pa, pb = mdl.cz_stray_z_rad[pair]
                q_lo, q_hi = pair
                if abs(pa) > 0.0:
                    phases += pa * _QUBIT_BITS[q_lo]
                if abs(pb) > 0.0:
                    phases += pb * _QUBIT_BITS[q_hi]
            if np.any(phases != 0.0):
                rho = _apply_diagonal_unitary(rho, phases)
            rho = _evolve_free_ac(rho, t_ns + 0.5 * dur, 0.5 * dur)
            t_ns += dur
        elif kind == "pulse":
            q = int(op["qubit"])
            amp = float(op["amplitude"])
            f_d = float(op["frequency_ghz"])
            dur = float(op["duration_ns"])
            phase_rad = float(op.get("phase_rad", 0.0))
            drag = float(op.get("drag", 0.0))
            if dur > 0.0:
                e_diag = _diagonal_energies_rad_ns(mdl, fluxes)
                t_mid = t_ns + 0.5 * dur
                for (qm, a_m, f_m), ph in zip(mode_list, phis):
                    df_rad = (
                        2.0
                        * math.pi
                        * (a_m * 1e-3)
                        * math.cos(2.0 * math.pi * (f_m * 1e-3) * t_mid + ph)
                    )
                    e_diag = e_diag + df_rad * _QUBIT_BITS[qm]
                idx0, idx1 = _QUBIT_PAIRS_01[q]
                e0, e1 = e_diag[idx0], e_diag[idx1]
                k_q = mdl.drive_strength_ghz(q)
                dw_d = 2.0 * math.pi * (float(mdl.freqs_ghz[q]) - f_d)
                e1_drive = e1 + dw_d

                n_chunks = max(1, int(math.ceil(dur / max_decohere_chunk_ns)))
                chunk_dur = dur / n_chunks
                steps_per_chunk = max(4, int(math.ceil(chunk_dur / max(dt_ns, 0.05))))
                sub_dt = chunk_dur / steps_per_chunk
                total_steps = n_chunks * steps_per_chunk
                all_taus = (np.arange(total_steps, dtype=np.float64) + 0.5) * sub_dt
                g_all, dg_all = lifted_gaussian_envelope(all_taus, dur)
                g_area = float(np.sum(g_all) * sub_dt)
                if g_area > 1e-15:
                    corr = (_LIFTED_GAUSS_C_G * dur) / g_area
                    g_all = g_all * corr
                    dg_all = dg_all * corr
                omega_10_all = math.pi * k_q * amp * (g_all + 1j * drag * dg_all) * np.exp(1j * phase_rad)
                for c_idx in range(n_chunks):
                    t_c0 = t_ns + c_idx * chunk_dur
                    t_c1 = t_c0 + chunk_dur
                    rho = _apply_decoherence_all(rho, mdl, 0.5 * chunk_dur)
                    u00 = np.ones(16, dtype=np.complex128)
                    u01 = np.zeros(16, dtype=np.complex128)
                    u10 = np.zeros(16, dtype=np.complex128)
                    u11 = np.ones(16, dtype=np.complex128)
                    s0 = c_idx * steps_per_chunk
                    for s_idx in range(s0, s0 + steps_per_chunk):
                        u00, u01, u10, u11 = _compose_2x2_slice(
                            u00, u01, u10, u11, e0, e1_drive, complex(omega_10_all[s_idx]), sub_dt
                        )
                    if abs(dw_d) > 0.0:
                        vs = np.exp(-1j * dw_d * t_c0)
                        ve = np.exp(1j * dw_d * t_c1)
                        u01 = u01 * vs
                        u10 = ve * u10
                        u11 = (ve * vs) * u11
                    rho = _apply_2x2_block_unitary(rho, idx0, idx1, u00, u01, u10, u11)
                    rho = _apply_decoherence_all(rho, mdl, 0.5 * chunk_dur)
                t_ns += dur
        else:
            raise ValueError(f"Unknown operation kind: {kind!r}")

    return rho, float(t_ns), dict(fluxes)


def simulate_ops(
    ops: Sequence[Mapping[str, Any]],
    model: ChipModel | None = None,
    *,
    dt_ns: float = 0.5,
    max_decohere_chunk_ns: float = 10.0,
    include_decoherence: bool = True,
    ac_phase_samples: int = 16,
) -> dict[str, Any]:
    """Simulate a sequence of qhack_client operations starting from |00000> at flux 0.

    When `include_decoherence=True` and `model.ac_freq_mod_mhz` is non-empty, averages
    exact shot-by-shot unitary+Lindblad evolution over `ac_phase_samples` stratified
    phases of the non-Markovian AC frequency modulation modes.

    Returns:
        {
            "rho": np.ndarray of shape (32, 32) complex128,
            "total_duration_ns": float,
            "final_fluxes": dict[int, float],
        }
    """
    mdl = model if model is not None else ChipModel()
    if include_decoherence and mdl.ac_freq_mod_mhz:
        mode_list: list[tuple[int, float, float]] = []
        for q, modes in sorted(mdl.ac_freq_mod_mhz.items()):
            for amp_mhz, freq_mhz in modes:
                if abs(float(amp_mhz)) > 0.0:
                    mode_list.append((int(q), float(amp_mhz), float(freq_mhz)))
        if mode_list:
            n_samp = max(1, int(ac_phase_samples))
            primes = (2, 3, 5, 7, 11, 13, 17, 19)
            rho_avg = np.zeros((DIM, DIM), dtype=np.complex128)
            total_dur = 0.0
            final_fluxes: dict[int, float] = {q: 0.0 for q in ALL_QUBITS}
            for k in range(n_samp):
                phis = [
                    2.0 * math.pi * _van_der_corput(k + 1, primes[i % len(primes)])
                    for i in range(len(mode_list))
                ]
                rho_k, total_dur, final_fluxes = _simulate_single_shot_ac(
                    ops,
                    mdl,
                    mode_list,
                    phis,
                    dt_ns=dt_ns,
                    max_decohere_chunk_ns=max_decohere_chunk_ns,
                )
                rho_avg += rho_k
            rho_avg /= float(n_samp)
            return {
                "rho": rho_avg,
                "total_duration_ns": float(total_dur),
                "final_fluxes": final_fluxes,
            }

    rho = np.zeros((DIM, DIM), dtype=np.complex128)
    rho[0, 0] = 1.0 + 0.0j
    fluxes: dict[int, float] = {q: 0.0 for q in ALL_QUBITS}
    t_ns = 0.0

    for op in ops:
        kind = str(op["op"])
        if kind == "set_flux":
            q = int(op["qubit"])
            fluxes[q] = float(op["flux"])
        elif kind == "idle":
            dur = float(op["duration_ns"])
            rho = _evolve_free(
                rho,
                mdl,
                fluxes,
                dur,
                include_decoherence=include_decoherence,
                max_chunk_ns=25.0,
                t_start_ns=t_ns,
            )
            t_ns += dur
        elif kind == "cz":
            rho, dur = _evolve_cz(
                rho,
                mdl,
                fluxes,
                op,
                include_decoherence=include_decoherence,
                max_chunk_ns=25.0,
                t_start_ns=t_ns,
            )
            t_ns += dur
        elif kind == "pulse":
            dur = float(op["duration_ns"])
            rho = _evolve_pulse(
                rho,
                mdl,
                fluxes,
                t_ns,
                op,
                dt_ns=dt_ns,
                max_decohere_chunk_ns=max_decohere_chunk_ns,
                include_decoherence=include_decoherence,
            )
            t_ns += dur
        else:
            raise ValueError(f"Unknown operation kind: {kind!r}")

    return {
        "rho": rho,
        "total_duration_ns": float(t_ns),
        "final_fluxes": dict(fluxes),
    }


def bitstring_of(index: int) -> str:
    """Format computational basis index 0..31 as 5-bit string 'b0b1b2b3b4'."""
    return format(int(index), f"0{N_QUBITS}b")


def ghz5_fidelity(rho: np.ndarray, *, top_k_errors: int = 5) -> dict[str, Any]:
    """Compute exact Handout §2.6 ghz5 fidelity and diagnostics from a 32x32 density matrix.

    Handout §2.6:
        |GHZ_phi> = (|00000> + exp(i*phi) |11111>) / sqrt(2)
        F = max_phi <GHZ_phi| rho |GHZ_phi> = (rho[0,0] + rho[31,31]) / 2 + |rho[0,31]|
    """
    r = np.asarray(rho, dtype=np.complex128)
    if r.shape != (DIM, DIM):
        raise ValueError(f"Expected rho of shape ({DIM}, {DIM}), got {r.shape}")

    p0 = float(r[0, 0].real)
    p31 = float(r[31, 31].real)
    coh_mag = float(abs(r[0, 31]))
    coherence = 2.0 * coh_mag
    fid = 0.5 * (p0 + p31) + coh_mag
    # Since <00000|GHZ_phi><GHZ_phi|11111> = 0.5*exp(-i*phi), optimal phi = arg(rho[31, 0])
    phi_opt = float(np.angle(r[31, 0])) if coh_mag > 1e-15 else 0.0

    diag_probs = np.real(np.diag(r))
    err_indices = [i for i in range(DIM) if i not in (0, DIM - 1)]
    err_indices.sort(key=lambda i: float(diag_probs[i]), reverse=True)
    dominant_errors = [
        {"bitstring": bitstring_of(i), "prob": round(float(diag_probs[i]), 6)}
        for i in err_indices[:top_k_errors]
        if float(diag_probs[i]) > 1e-6
    ]

    return {
        "fidelity": float(fid),
        "p00000": p0,
        "p11111": p31,
        "ghz_population": p0 + p31,
        "coherence": coherence,
        "phi_opt_rad": phi_opt,
        "trace": float(np.trace(r).real),
        "purity": float(np.trace(r @ r).real),
        "dominant_errors": dominant_errors,
    }


def w5_fidelity(rho: np.ndarray, *, top_k_errors: int = 5) -> dict[str, Any]:
    """Compute exact Handout §2.6 w5 fidelity from a 32x32 density matrix.

    Handout §2.6:
        |W_phi> = (1/sqrt(5)) * sum_{k=0..4} exp(i*phi_k) |0...1_k...0>
        F = max_{phi_0..phi_4} <W_phi| rho |W_phi>
          = max_{|v_k|=1} (1/5) * v^dag M v,
    where M is the 5x5 principal submatrix of rho on indices [16, 8, 4, 2, 1].
    """
    r = np.asarray(rho, dtype=np.complex128)
    if r.shape != (DIM, DIM):
        raise ValueError(f"Expected rho of shape ({DIM}, {DIM}), got {r.shape}")

    idx = np.asarray(W5_BASIS_INDICES, dtype=np.int64)
    M = r[np.ix_(idx, idx)]
    M = 0.5 * (M + M.conj().T)  # enforce Hermiticity

    def _coord_ascent(v_init: np.ndarray) -> tuple[float, np.ndarray]:
        v = v_init / np.maximum(np.abs(v_init), 1e-15)
        v = v * np.conj(v[0])  # fix phi_0 = 0
        for _ in range(60):
            v_prev = v.copy()
            for k in range(1, N_QUBITS):
                s = complex(np.dot(M[k, :], v) - M[k, k] * v[k])
                if abs(s) > 1e-15:
                    v[k] = s / abs(s)
            if float(np.max(np.abs(v - v_prev))) < 1e-13:
                break
        val = float(np.real(np.vdot(v, M @ v)) / float(N_QUBITS))
        return val, v

    # Initialize from principal eigenvector + deterministic multi-starts for guaranteed global optimum
    evals, evecs = np.linalg.eigh(M)
    v_eig = evecs[:, -1]
    v_eig = np.where(np.abs(v_eig) > 1e-12, v_eig / np.maximum(np.abs(v_eig), 1e-12), 1.0 + 0.0j)
    best_fid, best_v = _coord_ascent(v_eig)

    rng = np.random.default_rng(2026)
    for _ in range(12):
        phases = rng.uniform(-math.pi, math.pi, size=N_QUBITS)
        cand_fid, cand_v = _coord_ascent(np.exp(1j * phases))
        if cand_fid > best_fid:
            best_fid, best_v = cand_fid, cand_v

    diag_probs = np.real(np.diag(r))
    per_qubit = [float(diag_probs[i]) for i in W5_BASIS_INDICES]
    p_one_hot = float(sum(per_qubit))
    p00000 = float(diag_probs[0])
    w5_set = set(W5_BASIS_INDICES)
    p_multi_exc = float(sum(float(diag_probs[i]) for i in range(1, DIM) if i not in w5_set))

    err_indices = [i for i in range(DIM) if i not in w5_set]
    err_indices.sort(key=lambda i: float(diag_probs[i]), reverse=True)
    dominant_errors = [
        {"bitstring": bitstring_of(i), "prob": round(float(diag_probs[i]), 6)}
        for i in err_indices[:top_k_errors]
        if float(diag_probs[i]) > 1e-6
    ]

    return {
        "fidelity": float(best_fid),
        "p_one_hot": p_one_hot,
        "per_qubit_probs": {f"q{q}": round(per_qubit[q], 6) for q in ALL_QUBITS},
        "p00000": p00000,
        "p_multi_exc": p_multi_exc,
        "optimal_phases_rad": [round(float(np.angle(best_v[q])), 6) for q in ALL_QUBITS],
        "trace": float(np.trace(r).real),
        "purity": float(np.trace(r @ r).real),
        "dominant_errors": dominant_errors,
    }


def build_w5_iswap_ops(
    *,
    q0_freq_ghz: float,
    q0_pi_amp: float,
    edge_cals: Mapping[tuple[int, int], Mapping[str, float]],
    tree: str = "star_q4_q3_q2_q1",
    custom_steps: Sequence[tuple[int, int, float]] | None = None,
    q0_drag_ns: float = 0.0,
    pulse_ns: float = CAL_PULSE_NS,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Build native 13-op flux-tuned partial-iSWAP W5 circuit strictly from measured edge calibrations.

    Args:
        q0_freq_ghz: Measured resonant Q0 0->1 frequency in GHz.
        q0_pi_amp: Measured resonant Q0 pi-pulse amplitude (40 ns).
        edge_cals: Mapping `(hi, lo)` -> `{"phi_res": float, "g_mhz": float}` (or explicit
                   `"idle_ns": float` override). Must come from real measured `w5_exchange` data.
        tree: Named spanning tree from `W5_TREES` (`'star_q4_q3_q2_q1'` or `'branch_q3_q4'`).
        custom_steps: Optional custom list of `(source_q, target_q, swap_fraction)` spanning-tree steps.

    Returns:
        `(ops, step_records)` where `ops` is the native qhack_client operation list and
        `step_records` documents each swap angle, flux, and duration.
    """
    if custom_steps is not None:
        steps = [(int(s), int(t), float(f)) for s, t, f in custom_steps]
    else:
        if tree not in W5_TREES:
            raise ValueError(f"Unknown W5 tree {tree!r}; expected one of {sorted(W5_TREES.keys())}")
        steps = list(W5_TREES[tree])

    # Validate strict spanning-tree structure starting from Q0 (prevents cycles & phase interference!)
    visited: set[int] = {0}
    for src, dst, frac in steps:
        if src not in visited:
            raise ValueError(f"W5 tree step ({src}->{dst}) has unpopulated source Q{src}; visited={sorted(visited)}")
        if dst in visited:
            raise ValueError(f"W5 tree step ({src}->{dst}) creates a cycle (Q{dst} already visited)!")
        if not (0.0 < frac < 1.0):
            raise ValueError(f"Swap fraction must lie in (0, 1), got {frac} on ({src}->{dst})")
        visited.add(dst)
    if visited != set(ALL_QUBITS):
        raise ValueError(f"W5 tree must visit all 5 qubits {list(ALL_QUBITS)}, got {sorted(visited)}")

    # Normalize edge_cals lookup supporting both (a, b) and (b, a)
    cal_lookup: dict[tuple[int, int], Mapping[str, float]] = {}
    for (a, b), info in edge_cals.items():
        cal_lookup[(int(a), int(b))] = info

    ops: list[dict[str, Any]] = [
        pulse(
            0,
            clamp_amp(float(q0_pi_amp)),
            float(q0_freq_ghz),
            float(pulse_ns),
            phase_rad=0.0,
            drag=float(q0_drag_ns),
        )
    ]
    step_records: list[dict[str, Any]] = []

    for src, dst, frac in steps:
        if (src, dst) in cal_lookup:
            cal = cal_lookup[(src, dst)]
            tuned_q = int(cal.get("tuned_qubit", src))
        elif (dst, src) in cal_lookup:
            cal = cal_lookup[(dst, src)]
            tuned_q = int(cal.get("tuned_qubit", dst))
        else:
            raise KeyError(f"Missing measured edge calibration for W5 pair ({src}, {dst})")

        phi_res = float(cal["phi_res"])
        if not math.isfinite(phi_res) or abs(phi_res) > 0.5:
            raise ValueError(f"Flux phi_res={phi_res} out of [-0.5, 0.5] for pair ({src}, {dst})")

        theta_rad = math.asin(math.sqrt(frac))
        if "idle_ns" in cal and cal["idle_ns"] is not None:
            idle_ns = float(cal["idle_ns"])
            g_mhz = float(cal.get("g_mhz", theta_rad / (2.0 * math.pi * idle_ns * 1e-3)))
        else:
            g_mhz = float(cal["g_mhz"])
            if not math.isfinite(g_mhz) or g_mhz <= 0.0:
                raise ValueError(f"Invalid g_mhz={g_mhz} for pair ({src}, {dst})")
            idle_ns = theta_rad / (2.0 * math.pi * g_mhz * 1e-3)

        if not math.isfinite(idle_ns) or idle_ns <= 0.0:
            raise ValueError(f"Computed non-positive idle_ns={idle_ns} for pair ({src}, {dst})")
        idle_ns_rounded = round(float(idle_ns), 3)
        if idle_ns_rounded <= 0.0:
            idle_ns_rounded = 0.001

        ops.append(set_flux(tuned_q, round(phi_res, 6)))
        ops.append(idle(idle_ns_rounded))
        ops.append(set_flux(tuned_q, 0.0))

        step_records.append(
            {
                "source_qubit": src,
                "target_qubit": dst,
                "tuned_qubit": tuned_q,
                "swap_fraction": round(frac, 6),
                "theta_rad": round(theta_rad, 6),
                "phi_res": round(phi_res, 6),
                "g_mhz": round(g_mhz, 5),
                "idle_ns": idle_ns_rounded,
            }
        )

    return ops, step_records


def qubit_marginal_p1(rho: np.ndarray, q: int) -> float:
    """Return exact excited-state probability P(|1>_q) from 32x32 density matrix."""
    diag = np.real(np.diag(rho))
    return float(np.dot(diag, _QUBIT_BITS[int(q)]))


def computational_probabilities(rho: np.ndarray) -> np.ndarray:
    """Return length-32 vector of computational basis probabilities P(00000)..P(11111)."""
    return np.real(np.diag(rho)).astype(np.float64)


# ---------------------------------------------------------------------------
# Circuit Builders: Alien-Aware Selective-CNOT ghz5 vs Textbook 4-CZ ghz5
# ---------------------------------------------------------------------------


def build_selective_cnot_ghz5_ops(
    params: Mapping[int, Mapping[str, Any]],
    *,
    zz_03_mhz: float = 20.09775,
    cnot_duration_ns: float = 80.0,
    cz_durations_ns: Mapping[int, float] | None = None,
    spoke_phase2_rad: Mapping[int, float] | None = None,
    q3_freq_q0_1_ghz: float | None = None,
    pulse_ns: float = CAL_PULSE_NS,
    q0_pulse_ns: float | None = None,
    spoke_pulse_ns: float | None = None,
    qubit_drag_ns: Mapping[int, float] | None = None,
    layout: str = "jit_q1_last",
    entangle_order: Sequence[int] = DEFAULT_ENTANGLE_ORDER,
    nominal_cz_ns: float = 200.0,
) -> list[dict[str, Any]]:
    """Build the Alien-Aware Selective-CNOT 5-qubit GHZ preparation sequence.

    Layouts:
      - `"jit_q1_last"` (default, ~744 ns): Just-In-Time sequential entanglement in
        coherence order `entangle_order` (default `(4, 2, 3, 1)`), using Q0 as hub for all spokes:
          1. Prepare hub Q0 in |+> (`q0_pulse_ns`, default 40 ns).
          2. Entangle Q4 (`CZ(0,4)`), Q2 (`CZ(0,2)`), Q3 (`CNOT(0->3)`), and Q1 (`CZ(0,1)`).
      - `"double_hub_cz31"` (~760 ns): Same JIT order `(4, 2, 3, 1)`, EXCEPT Q1 is entangled via
        hub **Q3** using **`CZ(3, 1)`** AFTER selective `CNOT(0->3)`, completely bypassing the
        defective/dephasing `CZ(0, 1)` gate (zero `CZ(0,1)`, zero `CZ(0,3)`!). Requires Q3 to appear
        before Q1 in `entangle_order`.
      - `"batch"` (legacy #213 layout, ~952 ns): Opens all 3 spokes at t=40 ns, runs all 3 CZs,
        closes all 3 spokes, then applies selective CNOT(0->3). Retained for A/B comparison.
    """
    if layout not in ("jit_q1_last", "double_hub_cz31", "batch"):
        raise ValueError(
            f"Unknown ghz5 layout {layout!r}; expected 'jit_q1_last', 'double_hub_cz31', or 'batch'"
        )
    order = tuple(int(q) for q in entangle_order)
    if sorted(order) != [1, 2, 3, 4]:
        raise ValueError(f"entangle_order must be a permutation of (1, 2, 3, 4), got {entangle_order!r}")
    if layout == "double_hub_cz31" and order.index(3) > order.index(1):
        raise ValueError(
            f"layout='double_hub_cz31' requires Q3 to be entangled before Q1 in entangle_order, got {order!r}"
        )

    spokes = (1, 2, 4)
    cz_durs = dict(cz_durations_ns or {})
    phases2 = dict(spoke_phase2_rad or {})
    drag_map = {q: float((qubit_drag_ns or {}).get(q, 0.0)) for q in ALL_QUBITS}

    cal_ns = float(pulse_ns)
    q0_ns = float(q0_pulse_ns) if q0_pulse_ns is not None else cal_ns
    if spoke_pulse_ns is not None:
        sp_ns = float(spoke_pulse_ns)
    else:
        sp_ns = DEFAULT_SPOKE_PULSE_NS if layout in ("jit_q1_last", "double_hub_cz31") else cal_ns

    f3_q0_1 = (
        float(q3_freq_q0_1_ghz)
        if q3_freq_q0_1_ghz is not None
        else float(params[3]["freq_ghz"]) + float(zz_03_mhz) * 1e-3
    )
    q0_amp = clamp_amp(float(params[0]["pi2_amp"]) * (cal_ns / q0_ns))
    sel_amp = clamp_amp(float(params[3]["pi_amp"]) * (cal_ns / float(cnot_duration_ns)))

    def _cz_op(k: int, ctrl_hub: int = 0) -> dict[str, Any]:
        dur_k = cz_durs.get(k)
        if dur_k is None or math.isclose(float(dur_k), float(nominal_cz_ns), abs_tol=1e-6):
            return cz(ctrl_hub, k)
        return cz(ctrl_hub, k, duration_ns=float(dur_k))

    def _spoke_pi2(k: int, phase_rad: float) -> dict[str, Any]:
        amp_k = clamp_amp(float(params[k]["pi2_amp"]) * (cal_ns / sp_ns))
        return pulse(
            k,
            amp_k,
            float(params[k]["freq_ghz"]),
            sp_ns,
            phase_rad=float(phase_rad),
            drag=drag_map[k],
        )

    ops: list[dict[str, Any]] = [
        pulse(
            0,
            q0_amp,
            float(params[0]["freq_ghz"]),
            q0_ns,
            phase_rad=0.0,
            drag=drag_map[0],
        )
    ]

    if layout in ("jit_q1_last", "double_hub_cz31"):
        for target in order:
            if target == 3:
                ops.append(
                    pulse(
                        3,
                        sel_amp,
                        f3_q0_1,
                        float(cnot_duration_ns),
                        phase_rad=0.0,
                        drag=drag_map[3],
                    )
                )
            else:
                k = target
                hub = 3 if (layout == "double_hub_cz31" and k == 1) else 0
                ops.append(_spoke_pi2(k, 0.0))
                ops.append(_cz_op(k, ctrl_hub=hub))
                ops.append(_spoke_pi2(k, float(phases2.get(k, math.pi))))
        return ops

    # Legacy "batch" layout
    for k in spokes:
        ops.append(_spoke_pi2(k, 0.0))
    for k in spokes:
        ops.append(_cz_op(k))
    for k in spokes:
        ops.append(_spoke_pi2(k, float(phases2.get(k, math.pi))))
    ops.append(
        pulse(
            3,
            sel_amp,
            f3_q0_1,
            float(cnot_duration_ns),
            phase_rad=0.0,
            drag=drag_map[3],
        )
    )
    return ops


def build_ghz5_v2_ops(
    params: Mapping[int, Mapping[str, Any]],
    *,
    mode: str = "flux_cz01",
    zz_03_mhz: float = 20.09775,
    cnot_duration_ns: float = 80.0,
    cz_durations_ns: Mapping[int, float] | None = None,
    spoke_phase2_rad: Mapping[int, float] | None = None,
    spoke_pulse_ns_map: Mapping[int, float] | None = None,
    qubit_drag_ns: Mapping[int, float] | None = None,
    flux_cz01_phi: float | None = None,
    flux_cz01_idle_ns: float | None = None,
    q1_pad_idle_ns: float = 0.0,
    q0_pulse_ns: float | None = None,
    q0_echo_pulse_ns: float = 20.0,
    q1_phase2_already_flipped: bool = False,
    q3_freq_q0_1_ghz: float | None = None,
    cal_pulse_ns: float = CAL_PULSE_NS,
    nominal_cz_ns: float = 200.0,
) -> list[dict[str, Any]]:
    """Build GHZ5 v2/v3/v4 operations strictly from measured calibrations.

    Modes:
      - `'cz01_cpmg_echo'` (v4 ~830 ns — CPMG-2 Q0 spin echo + interleaved Q1 revival, 99% Q0 static-noise cancellation!):
        Order: Q0 [pi/2] -> Q4 [CZ(0,4)] -> Q1 open -> X_echo1(Q0) [Q3=|0>!] -> Q2 [CZ(0,2), ph2+pi]
        -> CZ(0,1) -> X_echo2(Q0) [Q3=|0>!] -> Q3 [80 ns CNOT(0->3)] -> Q1 close [ph2+pi, very last!].
      - `'cz01_interleaved'` (v3 ~790 ns — zero wasted idle, Q2+Q3+CZ(0,1) inside Q1 revival window):
        Order: Q0 [pi/2] -> Q4 [CZ(0,4)] -> Q1 open -> Q2 [CZ(0,2)] -> Q3 [80 ns CNOT(0->3)]
        -> CZ(0,1) -> [optional idle] -> Q1 close.
      - `'cz01_revival'` (v2 ~1090 ns serial revival-padded):
        Order: Q0 -> Q4 [CZ(0,4)] -> Q2 [CZ(0,2)] -> Q3 [80 ns CNOT(0->3)]
        -> Q1 [40 ns pi/2 -> CZ(0,1) -> idle(q1_pad_idle_ns) -> 40 ns pi/2(phase2)].
      - `'flux_cz01'` (Alternative — diabatic |11><->|20> flux-CZ(0,1) while Q3=|0>):
        Order: Q0 -> Q4 [CZ(0,4)] -> Q2 [CZ(0,2)] -> Q1 [flux-CZ(0,1)] -> Q3 [80 ns CNOT(0->3)].
      - `'cz01_fallback'` (Unpadded backup):
        Order: Q0 -> Q4 [CZ(0,4)] -> Q2 [CZ(0,2)] -> Q3 [80 ns CNOT(0->3)] -> Q1 [CZ(0,1), 40 ns Q1 pulses].
    """
    if mode not in ("cz01_cpmg_echo", "cz01_interleaved", "flux_cz01", "cz01_revival", "cz01_fallback"):
        raise ValueError(
            f"Unknown GHZ5 v2 mode {mode!r}; expected 'cz01_cpmg_echo', 'cz01_interleaved', 'cz01_revival', 'flux_cz01', or 'cz01_fallback'"
        )
    pad_ns = float(q1_pad_idle_ns)
    if not math.isfinite(pad_ns) or pad_ns < 0.0:
        raise ValueError(f"q1_pad_idle_ns must be >= 0, got {q1_pad_idle_ns}")
    q0_dur = float(cal_pulse_ns) if q0_pulse_ns is None else float(q0_pulse_ns)
    if not math.isfinite(q0_dur) or q0_dur <= 0.0:
        raise ValueError(f"q0_pulse_ns must be > 0, got {q0_pulse_ns}")
    q0_echo_dur = float(q0_echo_pulse_ns)
    if not math.isfinite(q0_echo_dur) or q0_echo_dur <= 0.0:
        raise ValueError(f"q0_echo_pulse_ns must be > 0, got {q0_echo_pulse_ns}")

    cz_durs = dict(cz_durations_ns or {})
    phases2 = dict(spoke_phase2_rad or {})
    drag_map = {q: float((qubit_drag_ns or {}).get(q, 0.0)) for q in ALL_QUBITS}
    sp_ns = {1: 40.0, 2: 12.0, 4: 12.0}
    if spoke_pulse_ns_map:
        for k, v in spoke_pulse_ns_map.items():
            sp_ns[int(k)] = float(v)

    f3_q0_1 = (
        float(q3_freq_q0_1_ghz)
        if q3_freq_q0_1_ghz is not None
        else float(params[3]["freq_ghz"]) + float(zz_03_mhz) * 1e-3
    )
    sel_amp = clamp_amp(float(params[3]["pi_amp"]) * (float(cal_pulse_ns) / float(cnot_duration_ns)))

    def _spoke_pi2(k: int, phase_rad: float) -> dict[str, Any]:
        dur = float(sp_ns[k])
        amp_k = clamp_amp(float(params[k]["pi2_amp"]) * (float(cal_pulse_ns) / dur))
        return pulse(
            k,
            amp_k,
            float(params[k]["freq_ghz"]),
            dur,
            phase_rad=float(phase_rad),
            drag=drag_map[k],
        )

    def _cz_op(k: int) -> dict[str, Any]:
        dur_k = cz_durs.get(k)
        if dur_k is None or math.isclose(float(dur_k), float(nominal_cz_ns), abs_tol=1e-6):
            return cz(0, k)
        return cz(0, k, duration_ns=float(dur_k))

    q0_amp = clamp_amp(float(params[0]["pi2_amp"]) * (float(cal_pulse_ns) / q0_dur))
    ops: list[dict[str, Any]] = [
        pulse(
            0,
            q0_amp,
            float(params[0]["freq_ghz"]),
            q0_dur,
            phase_rad=0.0,
            drag=drag_map[0],
        )
    ]

    if mode == "cz01_cpmg_echo":
        q0_echo_amp = clamp_amp(float(params[0]["pi_amp"]) * (float(cal_pulse_ns) / q0_echo_dur))
        # 1. Entangle long-lived Q4 first (Q0 unflipped)
        ops.append(_spoke_pi2(4, 0.0))
        ops.append(_cz_op(4))
        ops.append(_spoke_pi2(4, float(phases2.get(4, math.pi))))
        # 2. Flip Q0 (X_echo #1) BEFORE Q1 opens (Q3=|0> -> zero ZZ, saves 20 ns on Q1!)
        ops.append(
            pulse(0, q0_echo_amp, float(params[0]["freq_ghz"]), q0_echo_dur, phase_rad=0.0, drag=drag_map[0])
        )
        # 3. Open Q1, then entangle Q2 (ph2+pi!) and CZ(0,1) while Q0 is flipped
        ops.append(_spoke_pi2(1, 0.0))
        ops.append(_spoke_pi2(2, 0.0))
        ops.append(_cz_op(2))
        ops.append(_spoke_pi2(2, wrap_pi(float(phases2.get(2, math.pi)) + math.pi)))
        ops.append(_cz_op(1))
        # 4. Unflip Q0 (X_echo #2, Q3 still |0> -> zero ZZ!)
        ops.append(
            pulse(0, q0_echo_amp, float(params[0]["freq_ghz"]), q0_echo_dur, phase_rad=0.0, drag=drag_map[0])
        )
        # 5. Selective CNOT(0->3) at f3(|1>_0), then close Q1 VERY LAST!
        ops.append(
            pulse(
                3,
                sel_amp,
                f3_q0_1,
                float(cnot_duration_ns),
                phase_rad=0.0,
                drag=drag_map[3],
            )
        )
        if pad_ns > 0.0:
            ops.append(idle(round(pad_ns, 3)))
        q1_ph2 = (
            float(phases2.get(1, 0.0))
            if q1_phase2_already_flipped
            else wrap_pi(float(phases2.get(1, math.pi)) + math.pi)
        )
        ops.append(_spoke_pi2(1, q1_ph2))
        return ops

    if mode == "cz01_interleaved":
        # 1. Entangle long-lived Q4 first (T2* = 34.7 us, T1 = 86.4 us)
        ops.append(_spoke_pi2(4, 0.0))
        ops.append(_cz_op(4))
        ops.append(_spoke_pi2(4, float(phases2.get(4, math.pi))))
        # 2. Open Q1, then interleave Q2 + Q3 + CZ(0,1) inside Q1's ~471 ns revival window!
        ops.append(_spoke_pi2(1, 0.0))
        ops.append(_spoke_pi2(2, 0.0))
        ops.append(_cz_op(2))
        ops.append(_spoke_pi2(2, float(phases2.get(2, math.pi))))
        ops.append(
            pulse(
                3,
                sel_amp,
                f3_q0_1,
                float(cnot_duration_ns),
                phase_rad=0.0,
                drag=drag_map[3],
            )
        )
        ops.append(_cz_op(1))
        if pad_ns > 0.0:
            ops.append(idle(round(pad_ns, 3)))
        ops.append(_spoke_pi2(1, float(phases2.get(1, math.pi))))
        return ops

    # 1 & 2. Entangle Q4 and Q2 cleanly via calibrated CZ(0,4) and CZ(0,2)
    for k in (4, 2):
        ops.append(_spoke_pi2(k, 0.0))
        ops.append(_cz_op(k))
        ops.append(_spoke_pi2(k, float(phases2.get(k, math.pi))))

    if mode == "flux_cz01":
        if flux_cz01_phi is None or not math.isfinite(float(flux_cz01_phi)) or abs(float(flux_cz01_phi)) > 0.5:
            raise ValueError(f"Valid flux_cz01_phi in [-0.5, 0.5] required for mode='flux_cz01', got {flux_cz01_phi}")
        if flux_cz01_idle_ns is None or not math.isfinite(float(flux_cz01_idle_ns)) or float(flux_cz01_idle_ns) <= 0.0:
            raise ValueError(f"Valid flux_cz01_idle_ns > 0 required for mode='flux_cz01', got {flux_cz01_idle_ns}")
        # 3. Entangle Q1 via |11><->|20> flux-CZ(0,1) WHILE Q3 IS STILL IN |0>!
        ops.append(_spoke_pi2(1, 0.0))
        ops.append(set_flux(0, round(float(flux_cz01_phi), 6)))
        ops.append(idle(round(float(flux_cz01_idle_ns), 3)))
        ops.append(set_flux(0, 0.0))
        ops.append(_spoke_pi2(1, float(phases2.get(1, math.pi))))
        # 4. Selective 80 ns CNOT(0->3) LAST!
        ops.append(
            pulse(
                3,
                sel_amp,
                f3_q0_1,
                float(cnot_duration_ns),
                phase_rad=0.0,
                drag=drag_map[3],
            )
        )
        return ops

    # cz01_revival / cz01_fallback mode: Q3 CNOT first, then Q1 via CZ(0,1) (+ optional revival idle pad) very last
    ops.append(
        pulse(
            3,
            sel_amp,
            f3_q0_1,
            float(cnot_duration_ns),
            phase_rad=0.0,
            drag=drag_map[3],
        )
    )
    ops.append(_spoke_pi2(1, 0.0))
    ops.append(_cz_op(1))
    if pad_ns > 0.0:
        ops.append(idle(round(pad_ns, 3)))
    ops.append(_spoke_pi2(1, float(phases2.get(1, math.pi))))
    return ops


def build_textbook_4cz_ghz5_ops(
    params: Mapping[int, Mapping[str, Any]],
    *,
    pulse_ns: float = CAL_PULSE_NS,
) -> list[dict[str, Any]]:
    """Build the naive textbook 4-CZ star circuit on Q0 -> {Q1, Q2, Q3, Q4} (no ZZ mitigation)."""
    targets = (1, 2, 3, 4)
    ops: list[dict[str, Any]] = [
        pulse(
            0,
            clamp_amp(float(params[0]["pi2_amp"])),
            float(params[0]["freq_ghz"]),
            float(pulse_ns),
            phase_rad=0.0,
        )
    ]
    for k in targets:
        ops.append(
            pulse(
                k,
                clamp_amp(float(params[k]["pi2_amp"])),
                float(params[k]["freq_ghz"]),
                float(pulse_ns),
                phase_rad=0.0,
            )
        )
    for k in targets:
        ops.append(cz(0, k))
    for k in targets:
        ops.append(
            pulse(
                k,
                clamp_amp(float(params[k]["pi2_amp"])),
                float(params[k]["freq_ghz"]),
                float(pulse_ns),
                phase_rad=math.pi,
            )
        )
    return ops


def build_parity_readout_ops(
    base_ops: Sequence[Mapping[str, Any]],
    params: Mapping[int, Mapping[str, Any]],
    phi_rad: float,
    *,
    zz_03_mhz: float = 20.09775,
    spoke_pulse_ns: float = DEFAULT_PARITY_SPOKE_PULSE_NS,
    hub_pulse_ns: float = 15.0,
    cal_pulse_ns: float = CAL_PULSE_NS,
    zz_revival_idle_ns: float | None = None,
) -> list[dict[str, Any]]:
    """Append 5-qubit parity tomography pi/2 pulses that survive +20.1 MHz Q0-Q3 static ZZ.

    Order & broadband + ZZ-revival trick:
      1. Rotate spokes Q1, Q2, Q4 first using fast `spoke_pulse_ns` (default 15 ns), starting
         with Q1 so fast-dephasing Q1 exits the equatorial plane in 15 ns and sits in the Z basis
         for the rest of readout. During these 45 ns, Q0 and Q3 stay in |00>/|11> (no ZZ contrast loss).
      2. Rotate Q0 with a short broadband pi/2 pulse (`hub_pulse_ns`, default 15 ns,
         FWHM ~ 99 MHz >> 20.1 MHz) at the midpoint frequency f_0 + zz_03/2.
      3. Insert a short ZZ-revival `idle(t_wait)` so the Q0=|0> and Q0=|1> branches
         accumulate one full 2*pi ZZ period between Q0's and Q3's pulses instead of
         partially canceling (~32.5 ns for zz=20.1 MHz, hub=15 ns; idle costs 1/50 rate!).
      4. Rotate Q3 with a matching short broadband pi/2 pulse at f_3 + zz_03/2.
    """
    ops = [dict(op) for op in base_ops]
    phi = float(phi_rad)
    half_zz_ghz = 0.5 * float(zz_03_mhz) * 1e-3

    # 1. Spokes first — Q1 first with fast 15 ns pulse to protect Q1 coherence
    spoke_scale = float(cal_pulse_ns) / float(spoke_pulse_ns)
    for k in (1, 2, 4):
        ops.append(
            pulse(
                k,
                clamp_amp(float(params[k]["pi2_amp"]) * spoke_scale),
                float(params[k]["freq_ghz"]),
                float(spoke_pulse_ns),
                phase_rad=phi,
            )
        )

    # 2. Broadband pulse on Q0 at midpoint frequency
    hub_scale = float(cal_pulse_ns) / float(hub_pulse_ns)
    ops.append(
        pulse(
            0,
            clamp_amp(float(params[0]["pi2_amp"]) * hub_scale),
            float(params[0]["freq_ghz"]) + half_zz_ghz,
            float(hub_pulse_ns),
            phase_rad=phi,
        )
    )

    # 3. ZZ-revival idle between Q0 and Q3 pulses so b0=0 and b0=1 add constructively
    if zz_revival_idle_ns is None:
        if abs(float(zz_03_mhz)) > 1.0:
            wait_ns = max(0.0, 1000.0 / abs(float(zz_03_mhz)) - 1.15 * float(hub_pulse_ns))
        else:
            wait_ns = 0.0
    else:
        wait_ns = max(0.0, float(zz_revival_idle_ns))
    if wait_ns > 0.5:
        ops.append(idle(round(wait_ns, 3)))

    # 4. Broadband pulse on Q3 at midpoint frequency
    ops.append(
        pulse(
            3,
            clamp_amp(float(params[3]["pi2_amp"]) * hub_scale),
            float(params[3]["freq_ghz"]) + half_zz_ghz,
            float(hub_pulse_ns),
            phase_rad=phi,
        )
    )
    return ops


def simulate_parity_sweep(
    base_ops: Sequence[Mapping[str, Any]],
    model: ChipModel,
    params: Mapping[int, Mapping[str, Any]] | None = None,
    *,
    n_phases: int = 6,
    hub_pulse_ns: float = 15.0,
    include_decoherence: bool = True,
) -> dict[str, Any]:
    """Simulate a full 5-qubit parity oscillation sweep offline (0 Q) and extract coherence C."""
    p = params if params is not None else model.params_dict()
    zz = model.zz_03_mhz()
    phases = [2.0 * math.pi * m / (n_phases * N_QUBITS) for m in range(n_phases)]

    # Precompute parity eigenvalues (-1)^(popcount(idx)) for all 32 basis states
    parity_eigs = np.array(
        [1.0 if (bin(i).count("1") % 2 == 0) else -1.0 for i in range(DIM)], dtype=np.float64
    )
    q0_is_0 = _QUBIT_BITS[0] < 0.5
    q0_is_1 = _QUBIT_BITS[0] > 0.5

    parities: list[float] = []
    parities_b0_0: list[float] = []
    parities_b0_1: list[float] = []
    for phi in phases:
        ops_m = build_parity_readout_ops(
            base_ops,
            p,
            phi,
            zz_03_mhz=zz,
            hub_pulse_ns=hub_pulse_ns,
        )
        res = simulate_ops(ops_m, model, include_decoherence=include_decoherence)
        probs = computational_probabilities(res["rho"])
        parities.append(float(np.dot(probs, parity_eigs)))
        # Conditional sub-parities by Q0 measurement outcome (diagnoses residual ZZ phase split)
        p_b0 = float(np.sum(probs[q0_is_0]))
        p_b1 = float(np.sum(probs[q0_is_1]))
        parities_b0_0.append(
            float(np.dot(probs[q0_is_0], parity_eigs[q0_is_0]) / max(p_b0, 1e-12))
        )
        parities_b0_1.append(
            float(np.dot(probs[q0_is_1], parity_eigs[q0_is_1]) / max(p_b1, 1e-12))
        )

    par_arr = np.asarray(parities, dtype=np.float64)
    ph_arr = np.asarray(phases, dtype=np.float64)
    fft_c = np.mean(par_arr * np.exp(1j * N_QUBITS * ph_arr))
    c_measured = float(2.0 * abs(fft_c))
    theta_rad = float(-np.angle(fft_c))

    # Branch-resolved coherence (averages |C(b0=0)| and |C(b0=1)| to avoid residual ZZ cancellation)
    fft_b0 = np.mean(np.asarray(parities_b0_0) * np.exp(1j * N_QUBITS * ph_arr))
    fft_b1 = np.mean(np.asarray(parities_b0_1) * np.exp(1j * N_QUBITS * ph_arr))
    c_branch_resolved = float(abs(fft_b0) + abs(fft_b1))

    return {
        "phases_rad": phases,
        "parities": parities,
        "coherence_measured": c_measured,
        "coherence_branch_resolved": c_branch_resolved,
        "theta_rad": theta_rad,
        "hub_pulse_ns": float(hub_pulse_ns),
    }


def optimize_selective_pulse_duration(
    model: ChipModel,
    params: Mapping[int, Mapping[str, Any]] | None = None,
    *,
    durations_ns: Sequence[float] = (70.0, 80.0, 90.0, 100.0, 120.0, 140.0),
    zz_offsets_mhz: Sequence[float] = (-0.25, 0.0, 0.25),
    cz_durations_ns: Mapping[int, float] | None = None,
    spoke_phase2_rad: Mapping[int, float] | None = None,
    q0_pulse_ns: float | None = None,
    spoke_pulse_ns: float | None = None,
    qubit_drag_ns: Mapping[int, float] | None = None,
    layout: str = "jit_q1_last",
    entangle_order: Sequence[int] = DEFAULT_ENTANGLE_ORDER,
    include_decoherence: bool = True,
) -> dict[str, Any]:
    """Scan selective CNOT(0->3) pulse durations offline, checking robustness to ZZ +- 0.25 MHz."""
    p = params if params is not None else model.params_dict()
    base_zz = model.zz_03_mhz()
    drag_map = dict(qubit_drag_ns) if qubit_drag_ns is not None else dict(model.qubit_drag_ns)
    rows: list[dict[str, Any]] = []

    for dur in durations_ns:
        d_f = float(dur)
        ops = build_selective_cnot_ghz5_ops(
            p,
            zz_03_mhz=base_zz,
            cnot_duration_ns=d_f,
            cz_durations_ns=cz_durations_ns,
            spoke_phase2_rad=spoke_phase2_rad,
            q0_pulse_ns=q0_pulse_ns,
            spoke_pulse_ns=spoke_pulse_ns,
            qubit_drag_ns=drag_map,
            layout=layout,
            entangle_order=entangle_order,
            nominal_cz_ns=model.nominal_cz_ns,
        )
        # Nominal ZZ evaluation
        nom_sim = simulate_ops(ops, model, include_decoherence=include_decoherence)
        nom_fid = ghz5_fidelity(nom_sim["rho"])

        # Robustness sweep over zz_03 +/- offset (with circuit kept at nominal f_3(|1>_0))
        robust_fids: list[float] = []
        for off in zz_offsets_mhz:
            if abs(float(off)) < 1e-12:
                robust_fids.append(nom_fid["fidelity"])
                continue
            zz_pert = dict(model.zz_mhz)
            zz_pert[(0, 3)] = base_zz + float(off)
            pert_model = ChipModel(
                freqs_ghz=dict(model.freqs_ghz),
                pi_amps=dict(model.pi_amps),
                t1_us=dict(model.t1_us),
                t2_us=dict(model.t2_us),
                coupled_pairs=set(model.coupled_pairs),
                nominal_cz_ns=model.nominal_cz_ns,
                zz_mhz=zz_pert,
                cz_angle_scale=dict(model.cz_angle_scale),
                cz_stray_z_rad=dict(model.cz_stray_z_rad),
                anharmonicity_ghz=dict(model.anharmonicity_ghz),
                squid_d=dict(model.squid_d),
                cal_pulse_ns=model.cal_pulse_ns,
            )
            psim = simulate_ops(ops, pert_model, include_decoherence=include_decoherence)
            robust_fids.append(ghz5_fidelity(psim["rho"])["fidelity"])

        rows.append(
            {
                "cnot_duration_ns": d_f,
                "total_duration_ns": float(nom_sim["total_duration_ns"]),
                "cnot_amplitude": clamp_amp(float(p[3]["pi_amp"]) * (CAL_PULSE_NS / d_f)),
                "fidelity": float(nom_fid["fidelity"]),
                "min_robust_fidelity": float(min(robust_fids)),
                "p00000": float(nom_fid["p00000"]),
                "p11111": float(nom_fid["p11111"]),
                "coherence": float(nom_fid["coherence"]),
                "dominant_errors": nom_fid["dominant_errors"],
            }
        )

    best_row = max(rows, key=lambda r: (r["min_robust_fidelity"], r["fidelity"]))
    return {
        "base_zz_03_mhz": base_zz,
        "zz_offsets_mhz": [float(x) for x in zz_offsets_mhz],
        "candidates": rows,
        "best_duration_ns": float(best_row["cnot_duration_ns"]),
        "best_fidelity": float(best_row["fidelity"]),
        "best_min_robust_fidelity": float(best_row["min_robust_fidelity"]),
    }
