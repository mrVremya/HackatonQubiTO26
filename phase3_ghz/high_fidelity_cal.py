"""Parametric High-Fidelity Calibration Suite for Artifact X-5 (GHZ5 + W5 + Discovery).

Designed for low-Q, step-by-step execution with human-in-the-loop intermediate analysis
between tasks. Every task can be run independently via `--task <name>` (or a comma list),
supports `--dry-run` / `--dry` (0 Q), `--resume`, `--max-q`, `--yes`, atomic per-query
saving, and non-destructive merging into `high_fidelity_cal_summary.json`.

NEVER calls `dev.submit_task()`, `dev.submit_discovery()`, or `dev.calibration()`.
Uses ONLY Python standard library + NumPy (+ optional python-dotenv / certifi).

Available tasks (`--task`):
  1. `q0_freq`     (8 queries, ~1.75 Q at default 4 delays; 6 queries ~1.30 Q with 3 delays):
                   Isolated Q0 (Q3 in |0>) quadrature Ramsey around true ~5.458275 GHz
                   to lock f0 to ~10-20 kHz and eliminate the +6.70 MHz Phase-1 alias.
  2. `q0_amp`      (5 queries, ~1.12 Q):
                   Isolated Q0 resonant pi/pi2 recalibration (1pi + 3pi + 5pi) at the
                   newly locked f0 (requires `q0_freq` summary or explicit `--q0-freq`).
  3. `q1_diag`     (5 queries, ~1.12 Q):
                   Isolated Q1 (Q0, Q3 in |0>) short Ramsey (X&Y at 500, 2000 ns) +
                   isolated Q1 Hahn Echo (2000 ns) to separate intrinsic Q1 T2 from
                   Q0/CZ(0,1) errors.
  4. `cz_jit_cal`  (4 queries, ~2.35 Q):
                   In-context JIT calibration of CZ(0,4), CZ(0,2), CZ(0,1) with corrected
                   resonant Q0, configurable `--spoke-pulse-ns` (default 12 ns) and
                   textbook 3-level DRAG (`-0.5/(2*pi*alpha_k)`). Extracts refined CZ
                   durations and exact JIT closing phases `spoke_phase2_rad`.
  5. `flux_xtalk`  (4 queries, ~0.88 Q):
                   Clean Q3->Q0 flux crosstalk Ramsey on isolated resonant Q0 using
                   identical idle duration (`50 ns`) for flux(3)=0 vs flux(3)=+0.25 so
                   any residual Q0 detuning cancels 100%.
  6. `w5_exchange` (~3 queries per pair, ~0.75-3.0 Q):
                   Flux-tuned resonant excitation exchange (iSWAP) calibration for `w5`
                   (1-excitation subspace, 100% immune to Q0-Q3 static ZZ). Supports
                   `--w5-mode time` (measure g_ab & T_iSWAP) and `--w5-mode flux`
                   (fine-tune resonance flux phi*).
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

from phase1.analysis import fit_quadrature_ramsey, fit_refined_rabi, project_iq
from phase1.storage import save_json_atomic, sanitize_for_json
from phase2.common import (
    DEFAULT_Q3_RECAL,
    DEFAULT_SUMMARY,
    DEFAULT_ZZ_SUMMARY,
    PULSE_NS,
    add_common_args,
    clamp_amp,
    collect_query_numbers,
    confirm_or_abort,
    get_resume_split,
    init_device,
    load_calibrated_params,
    load_json,
    print_quote_banner,
    pt_classify,
    pt_iq,
    quote_specs,
    resolve_path,
    run_sweep_specs,
    setup_env,
    validate_shots,
)
from phase3_ghz.simulator import (
    CONFIRMED_COUPLED_PAIRS,
    DEFAULT_ANHARMONICITY_GHZ,
    DEFAULT_COUPLED_PAIRS,
    DEFAULT_SQUID_D,
    canonical_pair,
    refit_q0_squid_d_from_measured,
    wrap_pi,
)
from qhack_client import ConnectionLost, Device, QHackError, cz, idle, pulse, set_flux

DEFAULT_OUTPUT_DIR = Path("results/phase3_ghz/high_fidelity_cal")
DEFAULT_CAL_SUMMARY_NAME = "high_fidelity_cal_summary.json"
DEFAULT_FLUX_SUMMARY = Path("results/phase2/run_01/step6_flux_probe/flux_probe_summary.json")
DEFAULT_LEAKAGE_SUMMARY = Path("results/phase2/run_01/step7_leakage_drag/leakage_drag_summary.json")
DEFAULT_PHASE3_STEP1 = Path("results/phase3_ghz/run_01/step1_cz_cnot_cal/cz_cnot_cal_summary.json")

ALL_TASKS: tuple[str, ...] = (
    "q0_freq",
    "q0_amp",
    "q0_flux_cal",
    "q3_flux_cal",
    "q1_diag",
    "cz_jit_cal",
    "cz31_cal",
    "cz01_revival_cal",
    "cz01_interleaved_cal",
    "cz01_cpmg_cal",
    "flux_cz01_cal",
    "flux_xtalk",
    "w5_exchange",
)

TASK_DESCRIPTIONS: dict[str, tuple[str, str, str]] = {
    "q0_freq": (
        "Isolated Q0 quadrature Ramsey around ~5.458275 GHz (fixes +6.70 MHz alias)",
        "none",
        "~1.75 Q (8 queries)",
    ),
    "q0_amp": (
        "Isolated Q0 resonant 1pi/3pi/5pi amplitude recalibration at locked f0",
        "q0_freq (or --q0-freq)",
        "~1.12 Q (5 queries)",
    ),
    "q0_flux_cal": (
        "Isolated Q0 2-query Flux-Ramsey at phi=0.155 (10 ns) to lock SQUID d_0 & all W5 fluxes",
        "q0_freq + q0_amp (or CLI overrides)",
        "~0.43 Q (2 queries)",
    ),
    "q3_flux_cal": (
        "Isolated Q3 2-query Flux-Ramsey at phi=0.165 (10 ns, Q0=|0>) to lock SQUID d_3 & (3,4) W5 flux",
        "none (uses Phase 1/2 Q3 freq & pi_amp)",
        "~0.43 Q (2 queries)",
    ),
    "q1_diag": (
        "Isolated Q1 short Ramsey (X&Y) + isolated Q1 Hahn Echo (diagnoses Q1 error)",
        "none",
        "~1.12 Q (5 queries)",
    ),
    "cz_jit_cal": (
        "In-context JIT CZ(0,4),(0,2),(0,1) duration & closing-phase cal with true Q0",
        "q0_freq + q0_amp (or CLI overrides)",
        "~2.35 Q (4 queries)",
    ),
    "cz31_cal": (
        "Verify & calibrate CZ(3,1) visibility, duration, and Q1 closing phase (replaces noisy CZ(0,1))",
        "none (or q0_freq+q0_amp if --cz31-with-q0)",
        "~1.26 Q (4 queries)",
    ),
    "cz01_revival_cal": (
        "Verify Q1 ~2.04 MHz coherence revival across CZ(0,1) + padded idle (t_cc ~ 490 ns) & lock Q1 phase2",
        "q0_freq + q0_amp (or CLI overrides)",
        "~1.05 Q (4 queries)",
    ),
    "cz01_interleaved_cal": (
        "In-context 795 ns interleaved GHZ5 Q1 cal: Q1 wraps Q2+Q3+CZ(0,1) (t_cc ~ 511 ns, 0 idle)",
        "q0_freq + q0_amp + cz_jit_cal",
        "~1.35 Q (4 queries)",
    ),
    "cz01_cpmg_cal": (
        "In-context CPMG-2 Q0-Echo GHZ5 v4 Q1 cal: X_echo1 -> Q1 wraps Q2+CZ(0,1)+X_echo2+Q3(70ns) (t_cc ~ 516 ns)",
        "q0_freq + q0_amp + cz_jit_cal",
        "~1.55 Q (4 queries)",
    ),
    "flux_cz01_cal": (
        "Diabatic |11><->|20> flux-CZ(0,1) calibration (mode='dip' ~1.35 Q, mode='phase' ~1.32 Q; bypasses CZ(0,1))",
        "q0_freq + q0_amp (or CLI overrides)",
        "~1.35 Q (dip) / ~1.32 Q (phase)",
    ),
    "flux_xtalk": (
        "Clean Q3->Q0 flux crosstalk Ramsey (matched 50 ns idle, flux=0 vs +0.25)",
        "q0_freq + q0_amp (or CLI overrides)",
        "~0.88 Q (4 queries)",
    ),
    "w5_exchange": (
        "Flux-tuned resonant iSWAP coupling g_ab calibration for W5 (1-excitation)",
        "q0_freq + q0_amp if pair uses Q0",
        "~0.75 Q / pair (3 queries/pair)",
    ),
}

# Defaults grounded in our offline forensic analysis of Artifact X-5
DEFAULT_Q0_INIT_FREQ_GHZ = 5.458275
DEFAULT_Q0_INIT_PI_AMP = 0.395
DEFAULT_Q0_RAMSEY_NS = (0.0, 70.0, 380.0, 2200.0)  # non-commensurate, Nyquist +/-7.14 MHz, ~11 kHz prec
DEFAULT_Q0_RABI_SCHEDULE: tuple[tuple[int, float], ...] = (
    (1, 0.92),
    (1, 1.00),
    (1, 1.08),
    (3, 1.00),
    (5, 1.00),
)
DEFAULT_Q1_RAMSEY_NS = (500.0, 2000.0)
DEFAULT_Q1_ECHO_NS = 2000.0
DEFAULT_SPOKE_PULSE_NS = 12.0
DEFAULT_JIT_CZ_ORDER: tuple[int, ...] = (4, 2, 1)
DEFAULT_CZ_DURATIONS_NS: dict[int, float] = {1: 182.6, 2: 174.35, 4: 200.0}
DEFAULT_CZ31_DURATION_NS = 200.0
DEFAULT_CZ31_CNOT_NS = 80.0
DEFAULT_ZZ_03_MHZ = 20.09775
DEFAULT_CZ_RECAL_THRESHOLD_RAD = 0.10
DEFAULT_FLUX_IDLE_NS = 50.0
DEFAULT_FLUX_VAL = 0.25
DEFAULT_W5_PAIRS = ((0, 1), (0, 3), (0, 2), (0, 4))
DEFAULT_W5_SWAP_NS = (20.0, 50.0, 100.0)
DEFAULT_W5_FLUX_DELTAS = (-0.015, -0.0075, 0.0, 0.0075, 0.015)
DEFAULT_W5_FLUX_PROBE_IDLE_NS = 40.0

DEFAULT_Q0_FLUX_PROBE = 0.155
DEFAULT_Q0_FLUX_IDLE_NS = 10.0
DEFAULT_Q0_FLUX_PRIOR_D = 0.22
DEFAULT_Q3_FLUX_PROBE = 0.165
DEFAULT_Q3_FLUX_IDLE_NS = 10.0
DEFAULT_Q3_FLUX_PRIOR_D = 0.3572
DEFAULT_W5_SAVED_FLUX_MIN_P1 = 0.15

DEFAULT_FLUX_CZ_SCAN = (0.0717, 0.0749, 0.0781, 0.0813, 0.0845)
DEFAULT_FLUX_CZ_DIP_IDLE_NS = 48.0  # half-cycle |11> -> |20> for g_ef = sqrt(2)*1.840 = 2.602 MHz
DEFAULT_FLUX_CZ_PHASE_IDLE_NS = 96.1  # full cycle |11> -> |20> -> -|11>
DEFAULT_FLUX_CZ_Q1_PULSE_NS = 40.0  # cleanest Q1 regime (r ~ 0.89)
DEFAULT_CZ01_REVIVAL_DUR_NS = 169.02  # measured from cz_jit_cal (#232-#235)
DEFAULT_CZ01_REVIVAL_PAD_NS = 281.0   # 169.02 + 281.0 = 450.02 ns idle -> t_cc = 490.02 ns (~T_rev)
DEFAULT_CZ01_REVIVAL_Q1_PULSE_NS = 40.0

DEFAULT_MAX_Q_BY_TASK: dict[str, float] = {
    "q0_freq": 3.0,
    "q0_amp": 2.5,
    "q0_flux_cal": 1.0,
    "q3_flux_cal": 1.0,
    "q1_diag": 2.5,
    "cz_jit_cal": 4.0,
    "cz31_cal": 2.5,
    "cz01_revival_cal": 2.5,
    "cz01_interleaved_cal": 2.5,
    "cz01_cpmg_cal": 2.5,
    "flux_cz01_cal": 3.0,
    "flux_xtalk": 2.0,
    "w5_exchange": 5.0,
}


# ---------------------------------------------------------------------------
# Parsing & Parameter Helpers
# ---------------------------------------------------------------------------


def parse_tasks(raw: str) -> list[str]:
    """Parse `--task` into an ordered deduplicated list of valid task names."""
    parts = [s.strip().lower() for s in str(raw).split(",") if s.strip()]
    if not parts:
        raise ValueError(f"--task must specify at least one task from: {', '.join(ALL_TASKS)}")
    if parts == ["all"]:
        return list(ALL_TASKS)
    out: list[str] = []
    for p in parts:
        if p not in ALL_TASKS:
            raise ValueError(f"Unknown task {p!r}. Valid tasks: {', '.join(ALL_TASKS)} (or 'list').")
        if p not in out:
            out.append(p)
    return out


def parse_float_csv(raw: str, *, allow_zero: bool = True, allow_negative: bool = False) -> list[float]:
    """Parse a comma-separated list of finite floats."""
    vals: list[float] = []
    for tok in str(raw).split(","):
        s = tok.strip()
        if not s:
            continue
        v = float(s)
        if not math.isfinite(v):
            raise ValueError(f"Non-finite number in list: {raw!r}")
        if not allow_negative and v < 0.0:
            raise ValueError(f"Negative value not allowed: {v}")
        if not allow_zero and v == 0.0:
            raise ValueError("Zero value not allowed here (never emit idle(0)).")
        vals.append(v)
    if not vals:
        raise ValueError(f"Empty float list: {raw!r}")
    return vals


def parse_rabi_schedule(raw: str) -> list[tuple[int, float]]:
    """Parse `'1:0.92,1:1.00,1:1.08,3:1.00,5:1.00'` into `[(k_pulses, mult), ...]`."""
    out: list[tuple[int, float]] = []
    for tok in str(raw).split(","):
        s = tok.strip()
        if not s:
            continue
        if ":" not in s:
            raise ValueError(f"Invalid schedule token {s!r}; expected 'count:mult' e.g. '3:1.0'")
        k_str, m_str = s.split(":", 1)
        k = int(k_str.strip())
        m = float(m_str.strip())
        if k < 1 or k > 25 or not math.isfinite(m) or m <= 0.0:
            raise ValueError(f"Invalid schedule entry ({k}, {m})")
        out.append((k, m))
    if not out:
        raise ValueError("Empty Rabi schedule")
    return out


def parse_int_float_map(raw: str) -> dict[int, float]:
    """Parse `'1:182.6,2:174.35,4:200.0'` into `{int: float}`."""
    out: dict[int, float] = {}
    for tok in str(raw).split(","):
        s = tok.strip()
        if not s:
            continue
        if ":" not in s:
            raise ValueError(f"Invalid map token {s!r}; expected 'key:val'")
        k_str, v_str = s.split(":", 1)
        k = int(k_str.strip())
        v = float(v_str.strip())
        if not math.isfinite(v):
            raise ValueError(f"Non-finite value for key {k}: {v}")
        out[k] = v
    return out


def parse_pairs(raw: str) -> list[tuple[int, int]]:
    """Parse `'0-3,0-1,0-2,0-4'` into `[(a, b), ...]` preserving source->target order."""
    out: list[tuple[int, int]] = []
    for tok in str(raw).split(","):
        s = tok.strip()
        if not s:
            continue
        sep = "-" if "-" in s else ":"
        if sep not in s:
            raise ValueError(f"Invalid pair {s!r}; expected 'a-b' e.g. '0-3'")
        a_s, b_s = s.split(sep, 1)
        a, b = int(a_s.strip()), int(b_s.strip())
        if a == b or a not in range(5) or b not in range(5):
            raise ValueError(f"Invalid qubit pair ({a}, {b})")
        out.append((a, b))
    if not out:
        raise ValueError("Empty --w5-pairs")
    return out


def parse_pair_float_map(raw: str | None) -> dict[tuple[int, int], float]:
    """Parse `'0-3:0.103,0-1:0.142'` into `{(a, b): float}`."""
    if not raw or not str(raw).strip():
        return {}
    out: dict[tuple[int, int], float] = {}
    for tok in str(raw).split(","):
        s = tok.strip()
        if not s:
            continue
        if ":" not in s or "-" not in s:
            raise ValueError(f"Invalid pair-float entry {s!r}; expected 'a-b:val'")
        p_str, v_str = s.split(":", 1)
        a_s, b_s = p_str.split("-", 1)
        a, b = int(a_s.strip()), int(b_s.strip())
        v = float(v_str.strip())
        if not math.isfinite(v) or abs(v) > 0.5:
            raise ValueError(f"Flux override out of [-0.5, 0.5] for ({a},{b}): {v}")
        out[(a, b)] = v
    return out


def load_chip_extras(
    flux_summary_path: Path | None = DEFAULT_FLUX_SUMMARY,
    leakage_summary_path: Path | None = DEFAULT_LEAKAGE_SUMMARY,
    *,
    true_q0_freq_ghz: float | None = None,
    old_q0_freq_ghz: float | None = None,
) -> tuple[dict[int, float], dict[int, float]]:
    """Load measured anharmonicities (GHz) and SQUID d_q from Phase 2 summaries (with defaults).

    If `true_q0_freq_ghz` is supplied (from live `q0_freq` measurement) and differs from the
    Phase 1 drive frequency used during Step 6 flux probe, refits `d_0` directly from the
    measured Step 6 flux points (100% measured data, zero simulator alteration).
    """
    alphas = dict(DEFAULT_ANHARMONICITY_GHZ)
    squid_d = dict(DEFAULT_SQUID_D)

    if leakage_summary_path is not None:
        lp = resolve_path(leakage_summary_path)
        if lp.exists():
            ldata = load_json(lp)
            qblock = ldata.get("qubits", {})
            for q in range(5):
                ef = qblock.get(str(q), {}).get("ef_spectroscopy", {})
                if isinstance(ef, dict) and ef.get("anharmonicity_mhz") is not None:
                    alphas[q] = float(ef["anharmonicity_mhz"]) * 1e-3

    if flux_summary_path is not None:
        fp = resolve_path(flux_summary_path)
        if fp.exists():
            fdata = load_json(fp)
            qblock = fdata.get("qubits", {})
            for q in range(5):
                sf = qblock.get(str(q), {}).get("curve", {}).get("squid_fit", {})
                if isinstance(sf, dict) and sf.get("d_sym") is not None:
                    squid_d[q] = float(sf["d_sym"])
            if (
                true_q0_freq_ghz is not None
                and old_q0_freq_ghz is not None
                and abs(float(true_q0_freq_ghz) - float(old_q0_freq_ghz)) > 1e-4
            ):
                d0_refit = refit_q0_squid_d_from_measured(
                    fdata,
                    true_f0_ghz=float(true_q0_freq_ghz),
                    alpha0_ghz=alphas[0],
                    old_f0_drive_ghz=float(old_q0_freq_ghz),
                )
                if d0_refit is not None:
                    squid_d[0] = d0_refit

    return alphas, squid_d


def estimate_implied_squid_d(
    f_max_ghz: float,
    f_target_ghz: float,
    alpha_ghz: float,
    phi: float,
) -> float | None:
    """Invert Handout §3.1 SQUID equation for d_q given measured resonance flux phi."""
    s2 = math.sin(math.pi * float(phi)) ** 2
    c2 = math.cos(math.pi * float(phi)) ** 2
    if s2 < 1e-9:
        return None
    r = (float(f_target_ghz) - float(alpha_ghz)) / max(float(f_max_ghz) - float(alpha_ghz), 1e-9)
    if r <= 0.0 or r >= 1.0:
        return None
    d2 = (r ** 4 - c2) / s2
    if d2 < 0.0:
        return 0.0
    if d2 > 1.0:
        return None
    return float(round(math.sqrt(d2), 4))


def compute_textbook_drag_ns(alpha_ghz: float) -> float:
    """Optimal phase-cancelling 3-level DRAG coefficient: -0.5 / (2*pi*alpha_ghz) in ns."""
    if abs(alpha_ghz) < 1e-6:
        return 0.0
    val = -0.5 / (2.0 * math.pi * float(alpha_ghz))
    return float(min(max(val, -5.0), 5.0))


def resolve_spoke_drags(raw: str, alphas_ghz: Mapping[int, float]) -> dict[int, float]:
    """Resolve `--spoke-drag` ('auto', 'none', or '1:0.31,2:0.36,4:0.43')."""
    s = str(raw).strip().lower()
    if s in ("none", "0", "0.0", "off"):
        return {1: 0.0, 2: 0.0, 4: 0.0}
    if s == "auto":
        return {q: round(compute_textbook_drag_ns(alphas_ghz[q]), 4) for q in (1, 2, 4)}
    parsed = parse_int_float_map(raw)
    out = {1: 0.0, 2: 0.0, 4: 0.0}
    for q, val in parsed.items():
        if q not in out:
            raise ValueError(f"Spoke DRAG key must be in (1, 2, 4), got {q}")
        if abs(val) > 5.0:
            raise ValueError(f"DRAG out of [-5, 5] ns for Q{q}: {val}")
        out[q] = float(val)
    return out


def squid_flux_for_target_freq(
    f_max_ghz: float,
    f_target_ghz: float,
    alpha_ghz: float,
    d_q: float,
) -> float:
    """Invert Handout §3.1 asymmetric SQUID curve to find phi in [0, 0.5] where f_q(phi) == f_target."""
    if f_target_ghz >= f_max_ghz:
        raise ValueError(
            f"Cannot flux-tune downward from f_max={f_max_ghz:.6f} GHz to higher f_target={f_target_ghz:.6f} GHz"
        )
    denom = float(f_max_ghz) - float(alpha_ghz)
    r = (float(f_target_ghz) - float(alpha_ghz)) / denom
    if r <= 0.0 or r >= 1.0:
        raise ValueError(f"Target frequency ratio r={r:.4f} out of (0, 1)")
    r4 = r ** 4
    d2 = float(d_q) ** 2
    if r4 < d2:
        raise ValueError(
            f"Target f={f_target_ghz:.4f} GHz below SQUID minimum (r^4={r4:.4f} < d^2={d2:.4f})"
        )
    sin2 = (1.0 - r4) / max(1.0 - d2, 1e-12)
    sin2 = min(max(sin2, 0.0), 1.0)
    phi = math.asin(math.sqrt(sin2)) / math.pi
    return float(min(max(phi, 0.0), 0.5))


def load_existing_summary(out_dir: Path) -> dict[str, Any]:
    """Load existing `high_fidelity_cal_summary.json` if present (read-only), else empty dict."""
    p = out_dir / DEFAULT_CAL_SUMMARY_NAME
    if p.exists():
        return load_json(p)
    return {}


def resolve_q0_prereq(
    existing_summary: Mapping[str, Any],
    *,
    cli_freq: float | None,
    cli_pi_amp: float | None,
    require_freq: bool,
    require_amp: bool,
    task_name: str,
) -> tuple[float | None, float | None, str, str]:
    """Read-only prerequisite loader (`allow_live=False`): raises RuntimeError if required Q0 cal is missing."""
    tasks_block = existing_summary.get("tasks", {}) if isinstance(existing_summary, Mapping) else {}

    freq_val: float | None = None
    freq_src = "none"
    if cli_freq is not None:
        freq_val = float(cli_freq)
        freq_src = "cli:--q0-freq"
    else:
        q0f = tasks_block.get("q0_freq", {})
        if isinstance(q0f, Mapping) and q0f.get("freq_ghz") is not None:
            freq_val = float(q0f["freq_ghz"])
            freq_src = f"{DEFAULT_CAL_SUMMARY_NAME}:q0_freq"

    amp_val: float | None = None
    amp_src = "none"
    if cli_pi_amp is not None:
        amp_val = clamp_amp(float(cli_pi_amp))
        amp_src = "cli:--q0-pi-amp"
    else:
        q0a = tasks_block.get("q0_amp", {})
        if isinstance(q0a, Mapping) and q0a.get("pi_amp") is not None:
            amp_val = clamp_amp(float(q0a["pi_amp"]))
            amp_src = f"{DEFAULT_CAL_SUMMARY_NAME}:q0_amp"

    if require_freq and freq_val is None:
        raise RuntimeError(
            f"Task '{task_name}' requires calibrated Q0 frequency (from task 'q0_freq' in "
            f"{DEFAULT_CAL_SUMMARY_NAME} or explicit --q0-freq). Run `--task q0_freq` first."
        )
    if require_amp and amp_val is None:
        raise RuntimeError(
            f"Task '{task_name}' requires calibrated resonant Q0 pi_amp (from task 'q0_amp' in "
            f"{DEFAULT_CAL_SUMMARY_NAME} or explicit --q0-pi-amp). Run `--task q0_amp` first."
        )
    return freq_val, amp_val, freq_src, amp_src


# ---------------------------------------------------------------------------
# Complex / Signal / Fitting Helpers
# ---------------------------------------------------------------------------


def _complex_z(p1x: float, se_x: float, p1y: float, se_y: float) -> tuple[complex, float, float]:
    """Handout §3.2 quadrature vector Z = s_X - i*s_Y => arg(Z) = +2*pi*df*t + theta0."""
    sx = 2.0 * float(p1x) - 1.0
    sy = 2.0 * float(p1y) - 1.0
    z = complex(sx, -sy)
    mag = float(abs(z))
    se_s = math.hypot(2.0 * float(se_x), 2.0 * float(se_y))
    se_theta = (se_s / max(mag, 0.05)) / math.sqrt(2.0)
    return z, mag, max(se_theta, 1e-3)


def _postselected_p1(
    pt: Mapping[str, Any],
    target_q: int,
    ctrl_q: int,
    params: Mapping[int, Mapping[str, Any]],
) -> tuple[float | None, float | None, int]:
    """Target P(|1>) conditioned on control qubit hard-classified as |1>."""
    ctrl_clf = pt_classify(dict(pt), ctrl_q, params[ctrl_q]["clf"])
    mask = np.asarray(ctrl_clf["states"], dtype=int) == 1
    n_sel = int(np.sum(mask))
    if n_sel < 5:
        return None, None, n_sel
    z_t = pt_iq(dict(pt), target_q)[mask]
    proj = project_iq(z_t, params[target_q]["clf"])
    p1 = float(np.mean(proj))
    se = float(np.std(proj, ddof=1) / math.sqrt(n_sel)) if n_sel > 1 else 0.5
    return p1, max(se, 1.0 / (2.0 * n_sel)), n_sel


def fit_exchange_oscillation(
    times_ns: Sequence[float],
    p1_target: Sequence[float],
    *,
    g_min_mhz: float = 0.5,
    g_max_mhz: float = 35.0,
) -> dict[str, Any]:
    """Fit P1_target(t) = A * sin^2(2*pi * g_mhz * t_us) via global pure-NumPy grid search."""
    ts_us = np.asarray(times_ns, dtype=np.float64) * 1e-3
    ys = np.asarray(p1_target, dtype=np.float64)
    n_grid = int(round((float(g_max_mhz) - float(g_min_mhz)) * 100.0)) + 1
    grid_g = np.linspace(float(g_min_mhz), float(g_max_mhz), max(n_grid, 501))  # 0.01 MHz step

    # Basis s(t) = sin^2(2*pi*g*t_us)
    basis = np.sin(2.0 * math.pi * grid_g[:, None] * ts_us[None, :]) ** 2  # (G, N)
    denom = np.sum(basis * basis, axis=1)
    amp = np.clip(np.sum(basis * ys[None, :], axis=1) / np.maximum(denom, 1e-12), 0.1, 1.15)
    preds = amp[:, None] * basis
    rmses = np.sqrt(np.mean((preds - ys[None, :]) ** 2, axis=1))

    best_idx = int(np.argmin(rmses))
    g_best = float(grid_g[best_idx])
    a_best = float(amp[best_idx])
    rmse_best = float(rmses[best_idx])
    t_iswap_ns = float(250.0 / g_best) if g_best > 1e-6 else None  # 2*pi*g*T = pi/2 => T = 1/(4g) = 250/g ns

    # Also return top 3 distinct local minima in case short 3-point sweep has harmonics
    order = np.argsort(rmses)
    candidates: list[dict[str, float]] = []
    for idx in order:
        g_val = float(grid_g[int(idx)])
        if all(abs(g_val - c["g_mhz"]) > 0.75 for c in candidates):
            candidates.append(
                {
                    "g_mhz": round(g_val, 3),
                    "amplitude": round(float(amp[int(idx)]), 4),
                    "t_iswap_ns": round(250.0 / g_val, 2),
                    "rmse": round(float(rmses[int(idx)]), 4),
                }
            )
            if len(candidates) >= 3:
                break

    return {
        "g_mhz": round(g_best, 3),
        "amplitude": round(a_best, 4),
        "t_iswap_ns": round(t_iswap_ns, 2) if t_iswap_ns is not None else None,
        "rmse": round(rmse_best, 4),
        "top_candidates": candidates,
    }


# ---------------------------------------------------------------------------
# Task Plan Builders (100% Pure, Zero Side Effects)
# ---------------------------------------------------------------------------


def build_q0_freq_groups(
    *,
    f_drive_ghz: float,
    pi2_amp: float,
    ramsey_ns: Sequence[float],
    drag_ns: float = 0.0,
) -> dict[str, dict[str, Any]]:
    """Build isolated Q0 X & Y quadrature Ramsey groups."""
    groups: dict[str, dict[str, Any]] = {}
    amp2 = clamp_amp(pi2_amp)
    for quad, ph2 in (("x", 0.0), ("y", math.pi / 2.0)):
        specs: list[dict[str, Any]] = []
        for t_ns in ramsey_ns:
            tf = float(t_ns)
            ops: list[dict[str, Any]] = [
                pulse(0, amp2, float(f_drive_ghz), PULSE_NS, phase_rad=0.0, drag=float(drag_ns))
            ]
            if tf > 0.0:
                ops.append(idle(tf))
            ops.append(
                pulse(0, amp2, float(f_drive_ghz), PULSE_NS, phase_rad=ph2, drag=float(drag_ns))
            )
            specs.append(
                {
                    "x": tf,
                    "ops": ops,
                    "measure": [0],
                    "point_meta": {
                        "task": "q0_freq",
                        "quadrature": quad.upper(),
                        "f_drive_ghz": float(f_drive_ghz),
                        "idle_ns": tf,
                    },
                }
            )
        groups[f"q0_freq_{quad}"] = {
            "filename": f"q0_freq_ramsey_{quad}.json",
            "axis_name": "durations_ns",
            "axis_values": [float(t) for t in ramsey_ns],
            "specs": specs,
            "metadata": {
                "task": "q0_freq",
                "qubit": 0,
                "quadrature": quad.upper(),
                "f_drive_ghz": float(f_drive_ghz),
                "pi2_amp": amp2,
                "drag_ns": float(drag_ns),
            },
        }
    return groups


def build_q0_amp_groups(
    *,
    freq_ghz: float,
    init_pi_amp: float,
    schedule: Sequence[tuple[int, float]],
    drag_ns: float = 0.0,
) -> dict[str, dict[str, Any]]:
    """Build isolated Q0 resonant 1pi/3pi/5pi amplitude calibration group."""
    specs: list[dict[str, Any]] = []
    axis_values: list[float] = []
    for k_pulses, mult in schedule:
        amp = clamp_amp(float(mult) * float(init_pi_amp))
        eff_amp = float(k_pulses * amp)
        ops = [
            pulse(0, amp, float(freq_ghz), PULSE_NS, phase_rad=0.0, drag=float(drag_ns))
            for _ in range(int(k_pulses))
        ]
        specs.append(
            {
                "x": eff_amp,
                "pulse_count": int(k_pulses),
                "amplitude": amp,
                "multiplier": float(mult),
                "ops": ops,
                "measure": [0],
                "point_meta": {
                    "task": "q0_amp",
                    "qubit": 0,
                    "pulse_count": int(k_pulses),
                    "single_pulse_amp": amp,
                    "effective_amp": eff_amp,
                    "freq_ghz": float(freq_ghz),
                    "drag_ns": float(drag_ns),
                },
            }
        )
        axis_values.append(eff_amp)

    return {
        "q0_amp": {
            "filename": "q0_rabi_refined.json",
            "axis_name": "amplitudes",
            "axis_values": axis_values,
            "specs": specs,
            "metadata": {
                "task": "q0_amp",
                "qubit": 0,
                "freq_ghz": float(freq_ghz),
                "init_pi_amp": float(init_pi_amp),
                "drag_ns": float(drag_ns),
                "schedule": [[int(k), float(m)] for k, m in schedule],
            },
        }
    }


def build_q0_flux_cal_groups(
    *,
    q0_freq_ghz: float,
    q0_pi2_amp: float,
    q0_drag_ns: float = 0.0,
    phi_probe: float = DEFAULT_Q0_FLUX_PROBE,
    idle_ns: float = DEFAULT_Q0_FLUX_IDLE_NS,
) -> dict[str, dict[str, Any]]:
    """Build 2-query isolated Q0 X/Y Flux-Ramsey at phi_probe to lock SQUID d_0."""
    if idle_ns <= 0.0:
        raise ValueError("--q0-flux-idle-ns must be > 0 (never emit idle(0))")
    if not (0.0 < abs(phi_probe) <= 0.5):
        raise ValueError(f"--q0-flux-probe must lie in (0, 0.5], got {phi_probe}")

    amp2 = clamp_amp(q0_pi2_amp)
    groups: dict[str, dict[str, Any]] = {}
    for axis_lbl, ph2 in (("x", 0.0), ("y", 0.5 * math.pi)):
        ops = [
            pulse(0, amp2, float(q0_freq_ghz), PULSE_NS, phase_rad=0.0, drag=float(q0_drag_ns)),
            set_flux(0, float(phi_probe)),
            idle(float(idle_ns)),
            set_flux(0, 0.0),
            pulse(0, amp2, float(q0_freq_ghz), PULSE_NS, phase_rad=ph2, drag=float(q0_drag_ns)),
        ]
        groups[f"q0_flux_cal_{axis_lbl}"] = {
            "filename": f"q0_flux_cal_{axis_lbl}.json",
            "axis_name": "fluxes",
            "axis_values": [float(phi_probe)],
            "specs": [
                {
                    "x": float(phi_probe),
                    "ops": ops,
                    "measure": [0],
                    "point_meta": {
                        "task": "q0_flux_cal",
                        "axis": axis_lbl.upper(),
                        "phi_probe": float(phi_probe),
                        "idle_ns": float(idle_ns),
                    },
                }
            ],
            "metadata": {
                "task": "q0_flux_cal",
                "axis": axis_lbl.upper(),
                "q0_freq_ghz": float(q0_freq_ghz),
                "phi_probe": float(phi_probe),
                "idle_ns": float(idle_ns),
            },
        }
    return groups


def build_q3_flux_cal_groups(
    *,
    q3_freq_ghz: float,
    q3_pi2_amp: float,
    q3_drag_ns: float = 0.0,
    phi_probe: float = DEFAULT_Q3_FLUX_PROBE,
    idle_ns: float = DEFAULT_Q3_FLUX_IDLE_NS,
) -> dict[str, dict[str, Any]]:
    """Build 2-query isolated Q3 X/Y Flux-Ramsey at phi_probe (Q0=|0>) to lock SQUID d_3 for (3,4)."""
    if idle_ns <= 0.0:
        raise ValueError("--q3-flux-idle-ns must be > 0 (never emit idle(0))")
    if not (0.0 < abs(phi_probe) <= 0.5):
        raise ValueError(f"--q3-flux-probe must lie in (0, 0.5], got {phi_probe}")

    amp2 = clamp_amp(q3_pi2_amp)
    groups: dict[str, dict[str, Any]] = {}
    for axis_lbl, ph2 in (("x", 0.0), ("y", 0.5 * math.pi)):
        ops = [
            pulse(3, amp2, float(q3_freq_ghz), PULSE_NS, phase_rad=0.0, drag=float(q3_drag_ns)),
            set_flux(3, float(phi_probe)),
            idle(float(idle_ns)),
            set_flux(3, 0.0),
            pulse(3, amp2, float(q3_freq_ghz), PULSE_NS, phase_rad=ph2, drag=float(q3_drag_ns)),
        ]
        groups[f"q3_flux_cal_{axis_lbl}"] = {
            "filename": f"q3_flux_cal_{axis_lbl}.json",
            "axis_name": "fluxes",
            "axis_values": [float(phi_probe)],
            "specs": [
                {
                    "x": float(phi_probe),
                    "ops": ops,
                    "measure": [3],
                    "point_meta": {
                        "task": "q3_flux_cal",
                        "axis": axis_lbl.upper(),
                        "phi_probe": float(phi_probe),
                        "idle_ns": float(idle_ns),
                    },
                }
            ],
            "metadata": {
                "task": "q3_flux_cal",
                "axis": axis_lbl.upper(),
                "q3_freq_ghz": float(q3_freq_ghz),
                "phi_probe": float(phi_probe),
                "idle_ns": float(idle_ns),
            },
        }
    return groups


def build_q1_diag_groups(
    qparams: Mapping[int, Mapping[str, Any]],
    *,
    ramsey_ns: Sequence[float],
    echo_ns: float,
) -> dict[str, dict[str, Any]]:
    """Build isolated Q1 short Ramsey (X & Y) + isolated Q1 Hahn Echo groups."""
    q1 = qparams[1]
    f1 = float(q1["freq_ghz"])
    pi1 = clamp_amp(float(q1["pi_amp"]))
    pi2_1 = clamp_amp(float(q1["pi2_amp"]))
    groups: dict[str, dict[str, Any]] = {}

    for quad, ph2 in (("x", 0.0), ("y", math.pi / 2.0)):
        specs: list[dict[str, Any]] = []
        for t_ns in ramsey_ns:
            tf = float(t_ns)
            ops: list[dict[str, Any]] = [pulse(1, pi2_1, f1, PULSE_NS, phase_rad=0.0)]
            if tf > 0.0:
                ops.append(idle(tf))
            ops.append(pulse(1, pi2_1, f1, PULSE_NS, phase_rad=ph2))
            specs.append(
                {
                    "x": tf,
                    "ops": ops,
                    "measure": [1],
                    "point_meta": {"task": "q1_diag", "sub": "ramsey", "quadrature": quad.upper(), "idle_ns": tf},
                }
            )
        groups[f"q1_ramsey_{quad}"] = {
            "filename": f"q1_isolated_ramsey_{quad}.json",
            "axis_name": "durations_ns",
            "axis_values": [float(t) for t in ramsey_ns],
            "specs": specs,
            "metadata": {"task": "q1_diag", "sub": "ramsey", "qubit": 1, "quadrature": quad.upper(), "freq_ghz": f1},
        }

    half = float(echo_ns) / 2.0
    echo_ops: list[dict[str, Any]] = [pulse(1, pi2_1, f1, PULSE_NS, phase_rad=0.0)]
    if half > 0.0:
        echo_ops.append(idle(half))
    echo_ops.append(pulse(1, pi1, f1, PULSE_NS, phase_rad=0.0))
    if half > 0.0:
        echo_ops.append(idle(half))
    echo_ops.append(pulse(1, pi2_1, f1, PULSE_NS, phase_rad=0.0))

    groups["q1_echo"] = {
        "filename": "q1_isolated_echo.json",
        "axis_name": "durations_ns",
        "axis_values": [float(echo_ns)],
        "specs": [
            {
                "x": float(echo_ns),
                "ops": echo_ops,
                "measure": [1],
                "point_meta": {"task": "q1_diag", "sub": "echo", "total_idle_ns": float(echo_ns)},
            }
        ],
        "metadata": {"task": "q1_diag", "sub": "echo", "qubit": 1, "freq_ghz": f1},
    }
    return groups


def build_cz_jit_cal_groups(
    qparams: Mapping[int, Mapping[str, Any]],
    *,
    q0_freq_ghz: float,
    q0_pi_amp: float,
    q0_drag_ns: float,
    spoke_pulse_ns: float,
    spoke_drags_ns: Mapping[int, float],
    cz_durations_ns: Mapping[int, float],
) -> dict[str, dict[str, Any]]:
    """Build 4-query (ctrl=0/1, X/Y) in-context JIT calibration for CZ(0,4), CZ(0,2), CZ(0,1)."""
    groups: dict[str, dict[str, Any]] = {}
    t_sp = float(spoke_pulse_ns)
    scale_sp = PULSE_NS / t_sp

    for quad, ph2 in (("x", 0.0), ("y", math.pi / 2.0)):
        specs: list[dict[str, Any]] = []
        for ctrl in (0, 1):
            ops: list[dict[str, Any]] = []
            if ctrl == 1:
                ops.append(
                    pulse(
                        0,
                        clamp_amp(q0_pi_amp),
                        float(q0_freq_ghz),
                        PULSE_NS,
                        phase_rad=0.0,
                        drag=float(q0_drag_ns),
                    )
                )
            for k in DEFAULT_JIT_CZ_ORDER:
                fk = float(qparams[k]["freq_ghz"])
                amp2_k = clamp_amp(float(qparams[k]["pi2_amp"]) * scale_sp)
                dk = float(spoke_drags_ns.get(k, 0.0))
                dur_k = float(cz_durations_ns[k])
                ops.append(pulse(k, amp2_k, fk, t_sp, phase_rad=0.0, drag=dk))
                if math.isclose(dur_k, 200.0, abs_tol=1e-6):
                    ops.append(cz(0, k))
                else:
                    ops.append(cz(0, k, duration_ns=dur_k))
                ops.append(pulse(k, amp2_k, fk, t_sp, phase_rad=ph2, drag=dk))
            specs.append(
                {
                    "x": float(ctrl),
                    "ops": ops,
                    "measure": [0, 1, 2, 4],
                    "point_meta": {
                        "task": "cz_jit_cal",
                        "ctrl_state": int(ctrl),
                        "quadrature": quad.upper(),
                        "spoke_pulse_ns": t_sp,
                    },
                }
            )
        groups[f"cz_jit_{quad}"] = {
            "filename": f"cz_jit_{quad}.json",
            "axis_name": "x",
            "axis_values": [0.0, 1.0],
            "specs": specs,
            "metadata": {
                "task": "cz_jit_cal",
                "quadrature": quad.upper(),
                "layout": "jit_sequential",
                "entangle_order": list(DEFAULT_JIT_CZ_ORDER),
                "q0_freq_ghz": float(q0_freq_ghz),
                "q0_pi_amp": clamp_amp(q0_pi_amp),
                "spoke_pulse_ns": t_sp,
                "spoke_drags_ns": {str(k): float(spoke_drags_ns.get(k, 0.0)) for k in DEFAULT_JIT_CZ_ORDER},
                "used_cz_durations_ns": {str(k): float(cz_durations_ns[k]) for k in DEFAULT_JIT_CZ_ORDER},
            },
        }
    return groups


def build_cz31_cal_groups(
    qparams: Mapping[int, Mapping[str, Any]],
    *,
    spoke_pulse_ns: float,
    q1_drag_ns: float,
    cz31_duration_ns: float = DEFAULT_CZ31_DURATION_NS,
    with_q0: bool = False,
    q0_freq_ghz: float | None = None,
    q0_pi_amp: float | None = None,
    q0_drag_ns: float = 0.0,
    cnot_duration_ns: float = DEFAULT_CZ31_CNOT_NS,
    f3_q0_1_ghz: float | None = None,
) -> dict[str, dict[str, Any]]:
    """Build 4-query (ctrl=0/1, X/Y) visibility, angle & closing-phase calibration for CZ(3, 1).

    When `with_q0=False` (default, ~1.26 Q, measure=[3, 1]):
      Isolated (Q3, Q1) check with Q0 untouched in |0>. Cleanly tests whether CZ(3,1) preserves
      Q1 coherence (unlike noisy CZ(0,1)) and extracts theta_31, duration, and phase2_comp_rad.

    When `with_q0=True` (in-context GHZ5 branch test, ~1.66 Q, measure=[0, 3, 1]):
      ctrl=0 has (Q0,Q3)=|00>; ctrl=1 prepares |11> via resonant pi(Q0) + selective CNOT(0->3)
      so CZ(3,1) is verified in the exact double-hub GHZ5 context.
    """
    groups: dict[str, dict[str, Any]] = {}
    t_sp = float(spoke_pulse_ns)
    scale_sp = PULSE_NS / t_sp
    f1 = float(qparams[1]["freq_ghz"])
    amp2_1 = clamp_amp(float(qparams[1]["pi2_amp"]) * scale_sp)
    f3 = float(qparams[3]["freq_ghz"])
    pi3 = clamp_amp(float(qparams[3]["pi_amp"]))
    dur31 = float(cz31_duration_ns)
    meas = [0, 3, 1] if with_q0 else [3, 1]

    if with_q0:
        if q0_freq_ghz is None or q0_pi_amp is None:
            raise RuntimeError("build_cz31_cal_groups(with_q0=True) requires q0_freq_ghz and q0_pi_amp")
        f3_1 = float(f3_q0_1_ghz) if f3_q0_1_ghz is not None else (f3 + DEFAULT_ZZ_03_MHZ * 1e-3)
        sel_amp = clamp_amp(pi3 * (PULSE_NS / float(cnot_duration_ns)))

    for quad, ph2 in (("x", 0.0), ("y", math.pi / 2.0)):
        specs: list[dict[str, Any]] = []
        for ctrl in (0, 1):
            ops: list[dict[str, Any]] = []
            if ctrl == 1:
                if with_q0:
                    ops.append(
                        pulse(
                            0,
                            clamp_amp(float(q0_pi_amp)),
                            float(q0_freq_ghz),
                            PULSE_NS,
                            phase_rad=0.0,
                            drag=float(q0_drag_ns),
                        )
                    )
                    ops.append(
                        pulse(
                            3,
                            sel_amp,
                            f3_1,
                            float(cnot_duration_ns),
                            phase_rad=0.0,
                        )
                    )
                else:
                    ops.append(pulse(3, pi3, f3, PULSE_NS, phase_rad=0.0))

            ops.append(pulse(1, amp2_1, f1, t_sp, phase_rad=0.0, drag=float(q1_drag_ns)))
            if math.isclose(dur31, 200.0, abs_tol=1e-6):
                ops.append(cz(3, 1))
            else:
                ops.append(cz(3, 1, duration_ns=dur31))
            ops.append(pulse(1, amp2_1, f1, t_sp, phase_rad=ph2, drag=float(q1_drag_ns)))

            specs.append(
                {
                    "x": float(ctrl),
                    "ops": ops,
                    "measure": meas,
                    "point_meta": {
                        "task": "cz31_cal",
                        "ctrl_state": int(ctrl),
                        "quadrature": quad.upper(),
                        "with_q0": bool(with_q0),
                        "spoke_pulse_ns": t_sp,
                        "cz31_duration_ns": dur31,
                    },
                }
            )
        suffix = "with_q0_" if with_q0 else ""
        groups[f"cz31_{quad}"] = {
            "filename": f"cz31_cal_{suffix}{quad}.json",
            "axis_name": "x",
            "axis_values": [0.0, 1.0],
            "specs": specs,
            "metadata": {
                "task": "cz31_cal",
                "edge": [3, 1],
                "quadrature": quad.upper(),
                "with_q0": bool(with_q0),
                "spoke_pulse_ns": t_sp,
                "q1_drag_ns": float(q1_drag_ns),
                "used_cz31_duration_ns": dur31,
            },
        }
    return groups


def build_flux_cz01_cal_groups(
    qparams: Mapping[int, Mapping[str, Any]],
    *,
    q0_freq_ghz: float,
    q0_pi_amp: float,
    q0_drag_ns: float = 0.0,
    mode: str = "dip",
    flux_values: Sequence[float] = DEFAULT_FLUX_CZ_SCAN,
    dip_idle_ns: float = DEFAULT_FLUX_CZ_DIP_IDLE_NS,
    phi_cz: float | None = None,
    phase_idle_ns: float = DEFAULT_FLUX_CZ_PHASE_IDLE_NS,
    q1_pulse_ns: float = DEFAULT_FLUX_CZ_Q1_PULSE_NS,
    q1_drag_ns: float = 0.0,
) -> dict[str, dict[str, Any]]:
    """Build diabatic |11><->|20> flux-CZ(0,1) calibration sweeps (`dip` or `phase` mode).

    Note: Q3 stays strictly in |0> during both calibration and GHZ5 v2 (flux-CZ(0,1) runs
    BEFORE selective CNOT(0->3)), completely avoiding +20.1 MHz Q0-Q3 ZZ detuning.
    """
    f0 = float(q0_freq_ghz)
    pi0 = clamp_amp(q0_pi_amp)
    f1 = float(qparams[1]["freq_ghz"])
    pi1 = clamp_amp(float(qparams[1]["pi_amp"]))

    if mode == "dip":
        if dip_idle_ns <= 0.0:
            raise ValueError("--flux-cz-dip-ns must be > 0 (never emit idle(0))")
        vals = [float(v) for v in flux_values]
        if not vals or any(not math.isfinite(v) or abs(v) > 0.5 for v in vals):
            raise ValueError(f"Invalid --flux-cz-scan fluxes: {vals}")
        specs: list[dict[str, Any]] = []
        for phi in vals:
            ops = [
                pulse(0, pi0, f0, PULSE_NS, phase_rad=0.0, drag=float(q0_drag_ns)),
                pulse(1, pi1, f1, PULSE_NS, phase_rad=0.0, drag=0.0),
                set_flux(0, phi),
                idle(float(dip_idle_ns)),
                set_flux(0, 0.0),
            ]
            specs.append(
                {
                    "x": phi,
                    "ops": ops,
                    "measure": [0, 1],
                    "point_meta": {
                        "task": "flux_cz01_cal",
                        "mode": "dip",
                        "phi": phi,
                        "idle_ns": float(dip_idle_ns),
                    },
                }
            )
        return {
            "flux_cz01_dip": {
                "filename": "flux_cz01_dip.json",
                "axis_name": "fluxes",
                "axis_values": vals,
                "specs": specs,
                "metadata": {
                    "task": "flux_cz01_cal",
                    "mode": "dip",
                    "idle_ns": float(dip_idle_ns),
                    "q0_freq_ghz": f0,
                },
            }
        }

    if mode == "phase":
        if phi_cz is None or not math.isfinite(float(phi_cz)) or abs(float(phi_cz)) > 0.5:
            raise ValueError(f"Valid --flux-cz-phi in [-0.5, 0.5] required for phase mode, got {phi_cz}")
        if phase_idle_ns <= 0.0:
            raise ValueError("--flux-cz-phase-ns must be > 0 (never emit idle(0))")
        pi2_1 = clamp_amp(float(qparams[1]["pi2_amp"]) * (PULSE_NS / float(q1_pulse_ns)))
        groups: dict[str, dict[str, Any]] = {}
        for axis_lbl, ph2 in (("x", 0.0), ("y", 0.5 * math.pi)):
            specs_ax: list[dict[str, Any]] = []
            for ctrl_state in (0, 1):
                ops = []
                if ctrl_state == 1:
                    ops.append(pulse(0, pi0, f0, PULSE_NS, phase_rad=0.0, drag=float(q0_drag_ns)))
                ops.append(pulse(1, pi2_1, f1, float(q1_pulse_ns), phase_rad=0.0, drag=float(q1_drag_ns)))
                ops.append(set_flux(0, float(phi_cz)))
                ops.append(idle(float(phase_idle_ns)))
                ops.append(set_flux(0, 0.0))
                ops.append(pulse(1, pi2_1, f1, float(q1_pulse_ns), phase_rad=ph2, drag=float(q1_drag_ns)))
                specs_ax.append(
                    {
                        "x": float(ctrl_state),
                        "ops": ops,
                        "measure": [0, 1],
                        "point_meta": {
                            "task": "flux_cz01_cal",
                            "mode": "phase",
                            "axis": axis_lbl.upper(),
                            "ctrl_state": ctrl_state,
                            "phi_cz": float(phi_cz),
                            "idle_ns": float(phase_idle_ns),
                        },
                    }
                )
            groups[f"flux_cz01_phase_{axis_lbl}"] = {
                "filename": f"flux_cz01_phase_{axis_lbl}.json",
                "axis_name": "x",
                "axis_values": [0.0, 1.0],
                "specs": specs_ax,
                "metadata": {
                    "task": "flux_cz01_cal",
                    "mode": "phase",
                    "axis": axis_lbl.upper(),
                    "phi_cz": float(phi_cz),
                    "idle_ns": float(phase_idle_ns),
                    "q1_pulse_ns": float(q1_pulse_ns),
                    "q1_drag_ns": float(q1_drag_ns),
                },
            }
        return groups

    raise ValueError(f"Unknown --flux-cz-mode {mode!r}; expected 'dip' or 'phase'")


def build_cz01_revival_cal_groups(
    qparams: Mapping[int, Mapping[str, Any]],
    *,
    q0_freq_ghz: float,
    q0_pi_amp: float,
    q0_drag_ns: float = 0.0,
    cz01_duration_ns: float = DEFAULT_CZ01_REVIVAL_DUR_NS,
    pad_idle_ns: float = DEFAULT_CZ01_REVIVAL_PAD_NS,
    q1_pulse_ns: float = DEFAULT_CZ01_REVIVAL_Q1_PULSE_NS,
    q1_drag_ns: float = 0.0,
) -> dict[str, dict[str, Any]]:
    """Build 4-query Q1 Ramsey across CZ(0,1) + optional revival idle pad (Q0=|0> vs |1>)."""
    dur = float(cz01_duration_ns)
    pad = float(pad_idle_ns)
    if not math.isfinite(dur) or dur <= 0.0:
        raise ValueError(f"--cz01-duration-ns must be > 0, got {cz01_duration_ns}")
    if not math.isfinite(pad) or pad < 0.0:
        raise ValueError(f"--cz01-pad-idle-ns must be >= 0, got {pad_idle_ns}")
    if not math.isfinite(float(q1_pulse_ns)) or float(q1_pulse_ns) <= 0.0:
        raise ValueError(f"--cz01-q1-pulse-ns must be > 0, got {q1_pulse_ns}")

    f0 = float(q0_freq_ghz)
    pi0 = clamp_amp(q0_pi_amp)
    f1 = float(qparams[1]["freq_ghz"])
    pi2_1 = clamp_amp(float(qparams[1]["pi2_amp"]) * (PULSE_NS / float(q1_pulse_ns)))
    cz_op = cz(0, 1) if math.isclose(dur, 200.0, abs_tol=1e-6) else cz(0, 1, duration_ns=round(dur, 3))

    groups: dict[str, dict[str, Any]] = {}
    for axis_lbl, ph2 in (("x", 0.0), ("y", 0.5 * math.pi)):
        specs_ax: list[dict[str, Any]] = []
        for ctrl_state in (0, 1):
            ops: list[dict[str, Any]] = []
            if ctrl_state == 1:
                ops.append(pulse(0, pi0, f0, PULSE_NS, phase_rad=0.0, drag=float(q0_drag_ns)))
            ops.append(pulse(1, pi2_1, f1, float(q1_pulse_ns), phase_rad=0.0, drag=float(q1_drag_ns)))
            ops.append(dict(cz_op))
            if pad > 0.0:
                ops.append(idle(round(pad, 3)))
            ops.append(pulse(1, pi2_1, f1, float(q1_pulse_ns), phase_rad=ph2, drag=float(q1_drag_ns)))
            specs_ax.append(
                {
                    "x": float(ctrl_state),
                    "ops": ops,
                    "measure": [0, 1],
                    "point_meta": {
                        "task": "cz01_revival_cal",
                        "axis": axis_lbl.upper(),
                        "ctrl_state": ctrl_state,
                        "cz01_duration_ns": round(dur, 3),
                        "pad_idle_ns": round(pad, 3),
                    },
                }
            )
        groups[f"cz01_revival_{axis_lbl}"] = {
            "filename": f"cz01_revival_{axis_lbl}.json",
            "axis_name": "x",
            "axis_values": [0.0, 1.0],
            "specs": specs_ax,
            "metadata": {
                "task": "cz01_revival_cal",
                "axis": axis_lbl.upper(),
                "cz01_duration_ns": round(dur, 3),
                "pad_idle_ns": round(pad, 3),
                "total_q1_idle_ns": round(dur + pad, 3),
                "t_center_to_center_ns": round(dur + pad + float(q1_pulse_ns), 3),
                "q1_pulse_ns": float(q1_pulse_ns),
                "q1_drag_ns": float(q1_drag_ns),
            },
        }
    return groups


def build_cz01_interleaved_cal_groups(
    qparams: Mapping[int, Mapping[str, Any]],
    *,
    q0_freq_ghz: float,
    q0_pi_amp: float,
    q0_drag_ns: float = 0.0,
    cz01_duration_ns: float = 175.42,
    cz02_duration_ns: float = 191.85,
    q2_phase2_rad: float = 2.96353,
    q2_pulse_ns: float = 12.0,
    q2_drag_ns: float = 0.3621,
    cnot_duration_ns: float = 80.0,
    f3_q0_1_ghz: float | None = None,
    extra_pad_idle_ns: float = 0.0,
    q1_pulse_ns: float = DEFAULT_CZ01_REVIVAL_Q1_PULSE_NS,
    q1_drag_ns: float = 0.0,
) -> dict[str, dict[str, Any]]:
    """Build 4-query in-context Q1 Ramsey wrapping Q2[CZ(0,2)] + Q3[80 ns CNOT] + CZ(0,1) (~511 ns t_cc)."""
    dur1 = float(cz01_duration_ns)
    dur2 = float(cz02_duration_ns)
    pad = float(extra_pad_idle_ns)
    if not math.isfinite(dur1) or dur1 <= 0.0:
        raise ValueError(f"--cz01-duration-ns must be > 0, got {cz01_duration_ns}")
    if not math.isfinite(pad) or pad < 0.0:
        raise ValueError(f"--cz01-interleaved-pad-ns must be >= 0, got {extra_pad_idle_ns}")

    f0 = float(q0_freq_ghz)
    pi0 = clamp_amp(q0_pi_amp)
    f1 = float(qparams[1]["freq_ghz"])
    pi2_1 = clamp_amp(float(qparams[1]["pi2_amp"]) * (PULSE_NS / float(q1_pulse_ns)))
    f2 = float(qparams[2]["freq_ghz"])
    pi2_2 = clamp_amp(float(qparams[2]["pi2_amp"]) * (PULSE_NS / float(q2_pulse_ns)))
    f3_1 = (
        float(f3_q0_1_ghz)
        if f3_q0_1_ghz is not None
        else float(qparams[3]["freq_ghz"]) + DEFAULT_ZZ_03_MHZ * 1e-3
    )
    sel3_amp = clamp_amp(float(qparams[3]["pi_amp"]) * (PULSE_NS / float(cnot_duration_ns)))

    cz2_op = cz(0, 2) if math.isclose(dur2, 200.0, abs_tol=1e-6) else cz(0, 2, duration_ns=round(dur2, 3))
    cz1_op = cz(0, 1) if math.isclose(dur1, 200.0, abs_tol=1e-6) else cz(0, 1, duration_ns=round(dur1, 3))
    interleaved_overhead = 2.0 * float(q2_pulse_ns) + dur2 + float(cnot_duration_ns)

    groups: dict[str, dict[str, Any]] = {}
    for axis_lbl, ph2 in (("x", 0.0), ("y", 0.5 * math.pi)):
        specs_ax: list[dict[str, Any]] = []
        for ctrl_state in (0, 1):
            ops: list[dict[str, Any]] = []
            if ctrl_state == 1:
                ops.append(pulse(0, pi0, f0, PULSE_NS, phase_rad=0.0, drag=float(q0_drag_ns)))
            ops.append(pulse(1, pi2_1, f1, float(q1_pulse_ns), phase_rad=0.0, drag=float(q1_drag_ns)))
            ops.append(pulse(2, pi2_2, f2, float(q2_pulse_ns), phase_rad=0.0, drag=float(q2_drag_ns)))
            ops.append(dict(cz2_op))
            ops.append(pulse(2, pi2_2, f2, float(q2_pulse_ns), phase_rad=float(q2_phase2_rad), drag=float(q2_drag_ns)))
            ops.append(pulse(3, sel3_amp, f3_1, float(cnot_duration_ns), phase_rad=0.0, drag=0.0))
            ops.append(dict(cz1_op))
            if pad > 0.0:
                ops.append(idle(round(pad, 3)))
            ops.append(pulse(1, pi2_1, f1, float(q1_pulse_ns), phase_rad=ph2, drag=float(q1_drag_ns)))
            specs_ax.append(
                {
                    "x": float(ctrl_state),
                    "ops": ops,
                    "measure": [0, 1],
                    "point_meta": {
                        "task": "cz01_interleaved_cal",
                        "axis": axis_lbl.upper(),
                        "ctrl_state": ctrl_state,
                        "cz01_duration_ns": round(dur1, 3),
                        "extra_pad_idle_ns": round(pad, 3),
                    },
                }
            )
        tot_idle = interleaved_overhead + dur1 + pad
        groups[f"cz01_interleaved_{axis_lbl}"] = {
            "filename": f"cz01_interleaved_{axis_lbl}.json",
            "axis_name": "x",
            "axis_values": [0.0, 1.0],
            "specs": specs_ax,
            "metadata": {
                "task": "cz01_interleaved_cal",
                "axis": axis_lbl.upper(),
                "cz01_duration_ns": round(dur1, 3),
                "interleaved_overhead_ns": round(interleaved_overhead, 3),
                "extra_pad_idle_ns": round(pad, 3),
                "total_q1_idle_ns": round(tot_idle, 3),
                "t_center_to_center_ns": round(tot_idle + float(q1_pulse_ns), 3),
                "q1_pulse_ns": float(q1_pulse_ns),
                "q1_drag_ns": float(q1_drag_ns),
            },
        }
    return groups


def build_cz01_cpmg_cal_groups(
    qparams: Mapping[int, Mapping[str, Any]],
    *,
    q0_freq_ghz: float,
    q0_pi_amp: float,
    q0_drag_ns: float = 0.0,
    q0_echo_pulse_ns: float = 20.0,
    cz01_duration_ns: float = 169.94,
    cz02_duration_ns: float = 191.85,
    q2_phase2_rad: float = 2.96353,
    q2_pulse_ns: float = 12.0,
    q2_drag_ns: float = 0.3621,
    cnot_duration_ns: float = 70.0,
    f3_q0_1_ghz: float | None = None,
    extra_pad_idle_ns: float = 0.0,
    q1_pulse_ns: float = DEFAULT_CZ01_REVIVAL_Q1_PULSE_NS,
    q1_drag_ns: float = 0.0,
) -> dict[str, dict[str, Any]]:
    """Build 4-query in-context Q1 cal for CPMG-2 GHZ5 v4: X_echo1 -> Q1 wraps Q2(ph2+pi)+CZ(0,1)+X_echo2+Q3(70ns)."""
    dur1 = float(cz01_duration_ns)
    dur2 = float(cz02_duration_ns)
    pad = float(extra_pad_idle_ns)
    echo_ns = float(q0_echo_pulse_ns)
    f0 = float(q0_freq_ghz)
    pi0 = clamp_amp(q0_pi_amp)
    pi0_echo = clamp_amp(float(q0_pi_amp) * (PULSE_NS / echo_ns))
    f1 = float(qparams[1]["freq_ghz"])
    pi2_1 = clamp_amp(float(qparams[1]["pi2_amp"]) * (PULSE_NS / float(q1_pulse_ns)))
    f2 = float(qparams[2]["freq_ghz"])
    pi2_2 = clamp_amp(float(qparams[2]["pi2_amp"]) * (PULSE_NS / float(q2_pulse_ns)))
    f3_1 = (
        float(f3_q0_1_ghz)
        if f3_q0_1_ghz is not None
        else float(qparams[3]["freq_ghz"]) + DEFAULT_ZZ_03_MHZ * 1e-3
    )
    sel3_amp = clamp_amp(float(qparams[3]["pi_amp"]) * (PULSE_NS / float(cnot_duration_ns)))
    cz2_op = cz(0, 2) if math.isclose(dur2, 200.0, abs_tol=1e-6) else cz(0, 2, duration_ns=round(dur2, 3))
    cz1_op = cz(0, 1) if math.isclose(dur1, 200.0, abs_tol=1e-6) else cz(0, 1, duration_ns=round(dur1, 3))
    q2_ph2_flip = wrap_pi(float(q2_phase2_rad) + math.pi)
    cpmg_overhead = 2.0 * float(q2_pulse_ns) + dur2 + echo_ns + float(cnot_duration_ns)

    groups: dict[str, dict[str, Any]] = {}
    for axis_lbl, ph2 in (("x", 0.0), ("y", 0.5 * math.pi)):
        specs_ax: list[dict[str, Any]] = []
        for ctrl_state in (0, 1):
            ops: list[dict[str, Any]] = []
            if ctrl_state == 1:
                ops.append(pulse(0, pi0, f0, PULSE_NS, phase_rad=0.0, drag=float(q0_drag_ns)))
            # X_echo #1 BEFORE Q1 opens!
            ops.append(pulse(0, pi0_echo, f0, echo_ns, phase_rad=0.0, drag=float(q0_drag_ns)))
            ops.append(pulse(1, pi2_1, f1, float(q1_pulse_ns), phase_rad=0.0, drag=float(q1_drag_ns)))
            ops.append(pulse(2, pi2_2, f2, float(q2_pulse_ns), phase_rad=0.0, drag=float(q2_drag_ns)))
            ops.append(dict(cz2_op))
            ops.append(pulse(2, pi2_2, f2, float(q2_pulse_ns), phase_rad=q2_ph2_flip, drag=float(q2_drag_ns)))
            ops.append(dict(cz1_op))
            # X_echo #2 unflips Q0 (Q3 still |0>!)
            ops.append(pulse(0, pi0_echo, f0, echo_ns, phase_rad=0.0, drag=float(q0_drag_ns)))
            ops.append(pulse(3, sel3_amp, f3_1, float(cnot_duration_ns), phase_rad=0.0, drag=0.0))
            if pad > 0.0:
                ops.append(idle(round(pad, 3)))
            ops.append(pulse(1, pi2_1, f1, float(q1_pulse_ns), phase_rad=ph2, drag=float(q1_drag_ns)))
            specs_ax.append(
                {
                    "x": float(ctrl_state),
                    "ops": ops,
                    "measure": [0, 1],
                    "point_meta": {
                        "task": "cz01_cpmg_cal",
                        "axis": axis_lbl.upper(),
                        "ctrl_state": ctrl_state,
                        "cz01_duration_ns": round(dur1, 3),
                        "cnot_duration_ns": float(cnot_duration_ns),
                    },
                }
            )
        tot_idle = cpmg_overhead + dur1 + pad
        groups[f"cz01_cpmg_{axis_lbl}"] = {
            "filename": f"cz01_cpmg_{axis_lbl}.json",
            "axis_name": "x",
            "axis_values": [0.0, 1.0],
            "specs": specs_ax,
            "metadata": {
                "task": "cz01_cpmg_cal",
                "axis": axis_lbl.upper(),
                "cz01_duration_ns": round(dur1, 3),
                "cnot_duration_ns": float(cnot_duration_ns),
                "q0_echo_pulse_ns": echo_ns,
                "cpmg_overhead_ns": round(cpmg_overhead, 3),
                "extra_pad_idle_ns": round(pad, 3),
                "total_q1_idle_ns": round(tot_idle, 3),
                "t_center_to_center_ns": round(tot_idle + float(q1_pulse_ns), 3),
                "q1_pulse_ns": float(q1_pulse_ns),
                "q1_drag_ns": float(q1_drag_ns),
            },
        }
    return groups


def build_flux_xtalk_groups(
    *,
    q0_freq_ghz: float,
    q0_pi2_amp: float,
    q0_drag_ns: float,
    flux_qubit: int,
    flux_val: float,
    idle_ns: float,
) -> dict[str, dict[str, Any]]:
    """Build 4-query matched-idle Flux-Ramsey on resonant Q0 (flux=0.0 vs flux=flux_val)."""
    if idle_ns <= 0.0:
        raise ValueError("--flux-idle-ns must be > 0 (never emit idle(0))")
    groups: dict[str, dict[str, Any]] = {}
    amp2 = clamp_amp(q0_pi2_amp)
    flux_points = [0.0, float(flux_val)]

    for quad, ph2 in (("x", 0.0), ("y", math.pi / 2.0)):
        specs: list[dict[str, Any]] = []
        for phi in flux_points:
            ops: list[dict[str, Any]] = [
                pulse(0, amp2, float(q0_freq_ghz), PULSE_NS, phase_rad=0.0, drag=float(q0_drag_ns))
            ]
            if abs(phi) > 1e-12:
                ops.append(set_flux(int(flux_qubit), float(phi)))
            ops.append(idle(float(idle_ns)))
            if abs(phi) > 1e-12:
                ops.append(set_flux(int(flux_qubit), 0.0))
            ops.append(
                pulse(0, amp2, float(q0_freq_ghz), PULSE_NS, phase_rad=ph2, drag=float(q0_drag_ns))
            )
            specs.append(
                {
                    "x": float(phi),
                    "ops": ops,
                    "measure": [0],
                    "point_meta": {
                        "task": "flux_xtalk",
                        "quadrature": quad.upper(),
                        "flux_qubit": int(flux_qubit),
                        "flux": float(phi),
                        "idle_ns": float(idle_ns),
                    },
                }
            )
        groups[f"flux_xtalk_{quad}"] = {
            "filename": f"flux_xtalk_q{flux_qubit}_to_q0_{quad}.json",
            "axis_name": "x",
            "axis_values": flux_points,
            "specs": specs,
            "metadata": {
                "task": "flux_xtalk",
                "flux_qubit": int(flux_qubit),
                "spectator_qubit": 0,
                "quadrature": quad.upper(),
                "idle_ns": float(idle_ns),
                "q0_freq_ghz": float(q0_freq_ghz),
            },
        }
    return groups


def build_w5_exchange_groups(
    qparams: Mapping[int, Mapping[str, Any]],
    *,
    alphas_ghz: Mapping[int, float],
    squid_d: Mapping[int, float],
    pairs: Sequence[tuple[int, int]],
    mode: str,
    swap_ns: Sequence[float],
    flux_deltas: Sequence[float],
    flux_probe_idle_ns: float,
    flux_overrides: Mapping[tuple[int, int], float],
    saved_fluxes: Mapping[tuple[int, int], float] | None = None,
) -> dict[str, dict[str, Any]]:
    """Build flux-tuned resonant excitation exchange (iSWAP) sweeps for `w5`."""
    saved_map = dict(saved_fluxes or {})
    groups: dict[str, dict[str, Any]] = {}
    for a, b in pairs:
        if canonical_pair(a, b) not in DEFAULT_COUPLED_PAIRS:
            raise ValueError(f"Pair ({a}, {b}) is not in Artifact X-5 coupled_pairs!")
        fa = float(qparams[a]["freq_ghz"])
        fb = float(qparams[b]["freq_ghz"])
        # Always tune the higher-frequency qubit down to the lower-frequency one
        if fa >= fb:
            hi, lo = a, b
        else:
            hi, lo = b, a
        f_hi = float(qparams[hi]["freq_ghz"])
        f_lo = float(qparams[lo]["freq_ghz"])
        pi_hi = clamp_amp(float(qparams[hi]["pi_amp"]))

        if (a, b) in flux_overrides:
            phi_res = float(flux_overrides[(a, b)])
            flux_source = "cli_override"
        elif (hi, lo) in flux_overrides:
            phi_res = float(flux_overrides[(hi, lo)])
            flux_source = "cli_override"
        elif mode == "time" and (hi, lo) in saved_map:
            phi_res = float(saved_map[(hi, lo)])
            flux_source = "saved_w5_flux"
        elif mode == "time" and (a, b) in saved_map:
            phi_res = float(saved_map[(a, b)])
            flux_source = "saved_w5_flux"
        else:
            phi_res = squid_flux_for_target_freq(f_hi, f_lo, alphas_ghz[hi], squid_d[hi])
            flux_source = "squid_analytic"

        tag = f"{hi}_{lo}"
        specs: list[dict[str, Any]] = []
        if mode == "time":
            axis_name = "durations_ns"
            axis_values = [float(t) for t in swap_ns]
            for t_ns in swap_ns:
                tf = float(t_ns)
                if tf <= 0.0:
                    raise ValueError("--w5-swap-ns must be strictly > 0 (never emit idle(0))")
                ops = [
                    pulse(hi, pi_hi, f_hi, PULSE_NS, phase_rad=0.0),
                    set_flux(hi, phi_res),
                    idle(tf),
                    set_flux(hi, 0.0),
                ]
                specs.append(
                    {
                        "x": tf,
                        "ops": ops,
                        "measure": [hi, lo],
                        "point_meta": {
                            "task": "w5_exchange",
                            "mode": "time",
                            "tuned_qubit": hi,
                            "target_qubit": lo,
                            "phi_res": phi_res,
                            "idle_ns": tf,
                        },
                    }
                )
        elif mode == "flux":
            axis_name = "x"
            tf = float(flux_probe_idle_ns)
            if tf <= 0.0:
                raise ValueError("--w5-flux-idle-ns must be > 0")
            axis_values = [float(min(max(phi_res + df, -0.5), 0.5)) for df in flux_deltas]
            for phi in axis_values:
                ops = [
                    pulse(hi, pi_hi, f_hi, PULSE_NS, phase_rad=0.0),
                    set_flux(hi, phi),
                    idle(tf),
                    set_flux(hi, 0.0),
                ]
                specs.append(
                    {
                        "x": phi,
                        "ops": ops,
                        "measure": [hi, lo],
                        "point_meta": {
                            "task": "w5_exchange",
                            "mode": "flux",
                            "tuned_qubit": hi,
                            "target_qubit": lo,
                            "phi": phi,
                            "idle_ns": tf,
                        },
                    }
                )
        else:
            raise ValueError(f"Unknown --w5-mode {mode!r}; expected 'time' or 'flux'")

        groups[f"w5_{mode}_{tag}"] = {
            "filename": f"w5_exchange_{mode}_q{hi}_to_q{lo}.json",
            "axis_name": axis_name,
            "axis_values": axis_values,
            "specs": specs,
            "metadata": {
                "task": "w5_exchange",
                "mode": mode,
                "tuned_qubit": hi,
                "target_qubit": lo,
                "f_hi_ghz": f_hi,
                "f_lo_ghz": f_lo,
                "phi_res_est": round(phi_res, 6),
                "flux_source": flux_source,
                "d_hi": round(float(squid_d[hi]), 5),
                "alpha_hi_ghz": round(float(alphas_ghz[hi]), 5),
            },
        }
    return groups


# ---------------------------------------------------------------------------
# Analysis Functions
# ---------------------------------------------------------------------------


def analyze_q0_freq(
    pts_x: Sequence[dict[str, Any]],
    pts_y: Sequence[dict[str, Any]],
    clf0: dict[str, Any],
    *,
    f_drive_ghz: float,
    shots: int,
) -> dict[str, Any]:
    """Fit isolated Q0 quadrature Ramsey using `phase1.analysis.fit_quadrature_ramsey`."""
    idles = [float(pt["x"]) for pt in pts_x]
    p1x, se_x, p1y, se_y = [], [], [], []
    rows = []
    for ptx, pty in zip(pts_x, pts_y):
        cx = pt_classify(ptx, 0, clf0)
        cy = pt_classify(pty, 0, clf0)
        p1x.append(float(cx["p1"]))
        se_x.append(float(cx["p1_se"]))
        p1y.append(float(cy["p1"]))
        se_y.append(float(cy["p1_se"]))
        z, mag, _ = _complex_z(cx["p1"], cx["p1_se"], cy["p1"], cy["p1_se"])
        rows.append(
            {
                "idle_ns": float(ptx["x"]),
                "s_x": round(float(z.real), 4),
                "s_y": round(float(-z.imag), 4),
                "visibility": round(mag, 4),
                "phase_rad": round(float(np.angle(z)), 4),
                "queries": [ptx.get("query_number"), pty.get("query_number")],
            }
        )

    fit = fit_quadrature_ramsey(
        idles,
        p1x,
        p1y,
        float(f_drive_ghz),
        p1_x_se=se_x,
        p1_y_se=se_y,
        shots=int(shots),
    )

    diffs = [idles[i + 1] - idles[i] for i in range(len(idles) - 1) if idles[i + 1] > idles[i]]
    min_dt = min(diffs) if diffs else 1.0
    f_nyq_mhz = 500.0 / min_dt
    near_nyq = abs(float(fit["df_mhz"])) > 0.85 * f_nyq_mhz

    return {
        "f_drive_ghz": float(f_drive_ghz),
        "freq_ghz": float(fit["freq_ghz"]),
        "freq_err_ghz": float(fit["freq_err_ghz"]),
        "df_mhz": round(float(fit["df_mhz"]), 4),
        "df_err_mhz": round(float(fit["df_err_mhz"]), 4),
        "t2_us": round(float(fit["t2_us"]), 3),
        "t2_err_us": round(float(fit["t2_err_us"]), 3),
        "nyquist_mhz": round(f_nyq_mhz, 3),
        "near_ramsey_nyquist_limit": bool(near_nyq),
        "fit": fit,
        "points": rows,
        "query_numbers": collect_query_numbers(pts_x, pts_y),
    }


def analyze_q0_amp(
    pts: Sequence[dict[str, Any]],
    specs: Sequence[dict[str, Any]],
    clf0: dict[str, Any],
    *,
    freq_ghz: float,
    init_pi_amp: float,
) -> dict[str, Any]:
    """Fit isolated Q0 resonant pi/pi2 amplitude via `phase1.analysis.fit_refined_rabi`."""
    pulse_counts, amps, p1s, ses = [], [], [], []
    rows = []
    for sp, pt in zip(specs, pts):
        cl = pt_classify(pt, 0, clf0)
        k_p = int(sp["pulse_count"])
        amp = float(sp["amplitude"])
        pulse_counts.append(k_p)
        amps.append(amp)
        p1s.append(float(cl["p1"]))
        ses.append(float(cl["p1_se"]))
        rows.append(
            {
                "query_number": pt.get("query_number"),
                "pulse_count": k_p,
                "single_pulse_amp": round(amp, 6),
                "effective_amp": round(k_p * amp, 6),
                "p1": round(float(cl["p1"]), 4),
                "p1_se": round(float(cl["p1_se"]), 4),
                "p1_hard": round(float(cl["p1_hard"]), 4),
            }
        )

    fit = fit_refined_rabi(
        pulse_counts,
        amps,
        p1s,
        init_pi_amp=float(init_pi_amp),
        p1_se=ses,
        anchor_zero=True,
    )
    pi_amp = clamp_amp(float(fit["pi_amp"]))
    pi2_amp = clamp_amp(0.5 * pi_amp)
    return {
        "freq_ghz": float(freq_ghz),
        "init_pi_amp": float(init_pi_amp),
        "pi_amp": pi_amp,
        "pi2_amp": pi2_amp,
        "pi_amp_err": float(fit["pi_amp_err"]),
        "contrast": round(float(fit["contrast"]), 4),
        "fit": fit,
        "points": rows,
        "query_numbers": collect_query_numbers(pts),
    }


def analyze_q0_flux_cal(
    pts_x: Sequence[dict[str, Any]],
    pts_y: Sequence[dict[str, Any]],
    clf0: Mapping[str, Any],
    *,
    q0_freq_ghz: float,
    alpha0_ghz: float,
    phi_probe: float,
    idle_ns: float,
    prior_d0: float = DEFAULT_Q0_FLUX_PRIOR_D,
    qparams: Mapping[int, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Extract Q0 frequency at phi_probe, exact SQUID d_0, and predicted W5 resonance fluxes."""
    px = pt_classify(pts_x[0], 0, clf0)
    py = pt_classify(pts_y[0], 0, clf0)
    sx = 2.0 * float(px["p1"]) - 1.0
    sy = 2.0 * float(py["p1"]) - 1.0
    sx_se = 2.0 * float(px["p1_se"])
    sy_se = 2.0 * float(py["p1_se"])
    vis = float(math.hypot(sx, sy))
    theta_meas = float(math.atan2(-sy, sx))
    if vis > 1e-6:
        theta_se = float(math.hypot(sx * sy_se, sy * sx_se) / (vis * vis))
    else:
        theta_se = math.pi

    c = math.cos(math.pi * float(phi_probe))
    s = math.sin(math.pi * float(phi_probe))
    f_prior_ghz = (float(q0_freq_ghz) - float(alpha0_ghz)) * ((c * c + float(prior_d0) ** 2 * s * s) ** 0.25) + float(alpha0_ghz)
    df_prior_ghz = f_prior_ghz - float(q0_freq_ghz)
    theta_prior = 2.0 * math.pi * df_prior_ghz * float(idle_ns)

    delta_wrap = wrap_pi(theta_meas - theta_prior)
    theta_unwrapped = theta_prior + delta_wrap
    df_ghz = theta_unwrapped / (2.0 * math.pi * float(idle_ns))
    df_err_ghz = theta_se / (2.0 * math.pi * float(idle_ns))
    f_meas_ghz = float(q0_freq_ghz) + df_ghz

    d0_est = estimate_implied_squid_d(float(q0_freq_ghz), f_meas_ghz, float(alpha0_ghz), float(phi_probe))
    d0_plus = estimate_implied_squid_d(float(q0_freq_ghz), f_meas_ghz + df_err_ghz, float(alpha0_ghz), float(phi_probe))
    d0_minus = estimate_implied_squid_d(float(q0_freq_ghz), f_meas_ghz - df_err_ghz, float(alpha0_ghz), float(phi_probe))
    d0_err: float | None = None
    if d0_est is not None and d0_plus is not None and d0_minus is not None:
        d0_err = round(0.5 * abs(d0_plus - d0_minus), 4)

    predicted_w5_fluxes: dict[str, float] = {}
    phi_cz_11_20_q01: float | None = None
    if d0_est is not None and qparams is not None:
        for k in (3, 1, 2, 4):
            try:
                predicted_w5_fluxes[f"0-{k}"] = round(
                    squid_flux_for_target_freq(
                        float(q0_freq_ghz), float(qparams[k]["freq_ghz"]), float(alpha0_ghz), float(d0_est)
                    ),
                    6,
                )
            except ValueError:
                pass
        try:
            f_ef_target = float(qparams[1]["freq_ghz"]) - float(alpha0_ghz)
            if f_ef_target < float(q0_freq_ghz):
                phi_cz_11_20_q01 = round(
                    squid_flux_for_target_freq(
                        float(q0_freq_ghz), f_ef_target, float(alpha0_ghz), float(d0_est)
                    ),
                    6,
                )
        except ValueError:
            pass

    return {
        "phi_probe": float(phi_probe),
        "idle_ns": float(idle_ns),
        "prior_d0": float(prior_d0),
        "s_x": round(sx, 4),
        "s_y": round(sy, 4),
        "visibility": round(vis, 4),
        "theta_meas_rad": round(theta_meas, 5),
        "theta_unwrapped_rad": round(theta_unwrapped, 5),
        "delta_from_prior_rad": round(delta_wrap, 5),
        "near_nyquist_edge": bool(abs(delta_wrap) > 0.85 * math.pi),
        "nyquist_half_window_mhz": round(500.0 / float(idle_ns), 2),
        "df_mhz": round(df_ghz * 1e3, 3),
        "df_err_mhz": round(df_err_ghz * 1e3, 3),
        "f_at_flux_ghz": round(f_meas_ghz, 6),
        "d_0": d0_est,
        "d_0_err": d0_err,
        "predicted_w5_fluxes": predicted_w5_fluxes,
        "predicted_phi_11_20_01": phi_cz_11_20_q01,
        "query_numbers": collect_query_numbers(pts_x, pts_y),
    }


def analyze_q3_flux_cal(
    pts_x: Sequence[dict[str, Any]],
    pts_y: Sequence[dict[str, Any]],
    clf3: Mapping[str, Any],
    *,
    q3_freq_ghz: float,
    alpha3_ghz: float,
    phi_probe: float,
    idle_ns: float,
    prior_d3: float = DEFAULT_Q3_FLUX_PRIOR_D,
    q4_freq_ghz: float | None = None,
) -> dict[str, Any]:
    """Extract Q3 frequency at phi_probe, exact SQUID d_3, and predicted (3->4) resonance flux."""
    px = pt_classify(pts_x[0], 3, clf3)
    py = pt_classify(pts_y[0], 3, clf3)
    sx = 2.0 * float(px["p1"]) - 1.0
    sy = 2.0 * float(py["p1"]) - 1.0
    sx_se = 2.0 * float(px["p1_se"])
    sy_se = 2.0 * float(py["p1_se"])
    vis = float(math.hypot(sx, sy))
    theta_meas = float(math.atan2(-sy, sx))
    theta_se = float(math.hypot(sx * sy_se, sy * sx_se) / (vis * vis)) if vis > 1e-6 else math.pi

    c = math.cos(math.pi * float(phi_probe))
    s = math.sin(math.pi * float(phi_probe))
    f_prior_ghz = (float(q3_freq_ghz) - float(alpha3_ghz)) * ((c * c + float(prior_d3) ** 2 * s * s) ** 0.25) + float(alpha3_ghz)
    df_prior_ghz = f_prior_ghz - float(q3_freq_ghz)
    theta_prior = 2.0 * math.pi * df_prior_ghz * float(idle_ns)

    delta_wrap = wrap_pi(theta_meas - theta_prior)
    theta_unwrapped = theta_prior + delta_wrap
    df_ghz = theta_unwrapped / (2.0 * math.pi * float(idle_ns))
    df_err_ghz = theta_se / (2.0 * math.pi * float(idle_ns))
    f_meas_ghz = float(q3_freq_ghz) + df_ghz

    d3_est = estimate_implied_squid_d(float(q3_freq_ghz), f_meas_ghz, float(alpha3_ghz), float(phi_probe))
    d3_plus = estimate_implied_squid_d(float(q3_freq_ghz), f_meas_ghz + df_err_ghz, float(alpha3_ghz), float(phi_probe))
    d3_minus = estimate_implied_squid_d(float(q3_freq_ghz), f_meas_ghz - df_err_ghz, float(alpha3_ghz), float(phi_probe))
    d3_err: float | None = None
    if d3_est is not None and d3_plus is not None and d3_minus is not None:
        d3_err = round(0.5 * abs(d3_plus - d3_minus), 4)

    predicted_phi_34: float | None = None
    if d3_est is not None and q4_freq_ghz is not None:
        try:
            predicted_phi_34 = round(
                squid_flux_for_target_freq(
                    float(q3_freq_ghz), float(q4_freq_ghz), float(alpha3_ghz), float(d3_est)
                ),
                6,
            )
        except ValueError:
            pass

    return {
        "phi_probe": float(phi_probe),
        "idle_ns": float(idle_ns),
        "prior_d3": float(prior_d3),
        "s_x": round(sx, 4),
        "s_y": round(sy, 4),
        "visibility": round(vis, 4),
        "theta_meas_rad": round(theta_meas, 5),
        "theta_unwrapped_rad": round(theta_unwrapped, 5),
        "delta_from_prior_rad": round(delta_wrap, 5),
        "near_nyquist_edge": bool(abs(delta_wrap) > 0.85 * math.pi),
        "nyquist_half_window_mhz": round(500.0 / float(idle_ns), 2),
        "df_mhz": round(df_ghz * 1e3, 3),
        "df_err_mhz": round(df_err_ghz * 1e3, 3),
        "f_at_flux_ghz": round(f_meas_ghz, 6),
        "d_3": d3_est,
        "d_3_err": d3_err,
        "predicted_phi_34": predicted_phi_34,
        "query_numbers": collect_query_numbers(pts_x, pts_y),
    }


def analyze_q1_diag(
    pts_x: Sequence[dict[str, Any]],
    pts_y: Sequence[dict[str, Any]],
    pts_echo: Sequence[dict[str, Any]],
    clf1: dict[str, Any],
) -> dict[str, Any]:
    """Analyze isolated Q1 short Ramsey visibility/phase + isolated Q1 Hahn Echo."""
    ramsey_rows = []
    ts_us = []
    vis_list = []
    for ptx, pty in zip(pts_x, pts_y):
        cx = pt_classify(ptx, 1, clf1)
        cy = pt_classify(pty, 1, clf1)
        z, mag, se_th = _complex_z(cx["p1"], cx["p1_se"], cy["p1"], cy["p1_se"])
        se_r = math.hypot(2.0 * float(cx["p1_se"]), 2.0 * float(cy["p1_se"])) / math.sqrt(2.0)
        t_ns = float(ptx["x"])
        ts_us.append(t_ns * 1e-3)
        vis_list.append(mag)
        ramsey_rows.append(
            {
                "idle_ns": t_ns,
                "s_x": round(float(z.real), 4),
                "s_y": round(float(-z.imag), 4),
                "visibility": round(mag, 4),
                "visibility_se": round(se_r, 4),
                "phase_rad": round(float(np.angle(z)), 4),
                "phase_se_rad": round(se_th, 4),
                "queries": [ptx.get("query_number"), pty.get("query_number")],
            }
        )

    # Estimate T2* assuming initial visibility ~0.95 (or ratio between points if >=2)
    t2_star_est_us: float | None = None
    if len(ts_us) >= 2 and vis_list[0] > 0.08 and vis_list[-1] > 0.05 and vis_list[-1] < vis_list[0]:
        dt_us = ts_us[-1] - ts_us[0]
        if dt_us > 0.0:
            t2_star_est_us = float(dt_us / math.log(vis_list[0] / vis_list[-1]))
    elif ts_us and 0.05 < vis_list[-1] < 0.95 and ts_us[-1] > 0.0:
        t2_star_est_us = float(ts_us[-1] / math.log(1.0 / vis_list[-1]))

    # Residual Q1 detuning from phase difference between first and last Ramsey point
    df_q1_khz: float | None = None
    if len(ramsey_rows) >= 2:
        dth = wrap_pi(ramsey_rows[-1]["phase_rad"] - ramsey_rows[0]["phase_rad"])
        dt_us = ts_us[-1] - ts_us[0]
        if dt_us > 0.0:
            df_q1_khz = float(dth / (2.0 * math.pi * dt_us) * 1000.0)

    # Isolated Echo
    echo_pt = pts_echo[0]
    ce = pt_classify(echo_pt, 1, clf1)
    c_echo = 1.0 - 2.0 * float(ce["p1"])
    c_echo_se = 2.0 * float(ce["p1_se"])
    t_echo_us = float(echo_pt["x"]) * 1e-3
    t2_echo_est_us = float(t_echo_us / math.log(1.0 / c_echo)) if 0.05 < c_echo < 0.95 else None

    # Automated physical verdict to guide GHZ5 architecture
    vis_last = vis_list[-1] if vis_list else 0.0
    if c_echo > 0.70 and vis_last > 0.65:
        diagnosis = (
            "Q1_ISOLATED_HEALTHY: Q1 has long intrinsic coherence when isolated! "
            "Previous Q1 errors came from Q0/CZ(0,1) — consider switching Q1 to hub Q3 via CZ(3,1)."
        )
    elif c_echo > vis_last + 0.25:
        diagnosis = (
            "Q1_SLOW_NOISE: Echo significantly outperforms Ramsey (quasistatic/1/f dephasing). "
            "Use jit_q1_last (and/or midpoint echo on Q1)."
        )
    else:
        diagnosis = (
            "Q1_INTRINSIC_FAST_DEPHASING: Both isolated Ramsey and Echo decay rapidly. "
            "Use jit_q1_last layout (entangle Q1 last, minimizing Q1 active time to ~200 ns)."
        )

    return {
        "ramsey": ramsey_rows,
        "echo": {
            "total_idle_ns": float(echo_pt["x"]),
            "p1": round(float(ce["p1"]), 4),
            "c_echo": round(c_echo, 4),
            "c_echo_se": round(c_echo_se, 4),
            "t2_echo_est_us": round(t2_echo_est_us, 3) if t2_echo_est_us is not None else None,
            "query_number": echo_pt.get("query_number"),
        },
        "t2_star_est_us": round(t2_star_est_us, 3) if t2_star_est_us is not None else None,
        "residual_df_khz": round(df_q1_khz, 2) if df_q1_khz is not None else None,
        "diagnosis": diagnosis,
        "query_numbers": collect_query_numbers(pts_x, pts_y, pts_echo),
    }


def analyze_cz_jit_cal(
    pts_x: Sequence[dict[str, Any]],
    pts_y: Sequence[dict[str, Any]],
    qparams: Mapping[int, Mapping[str, Any]],
    *,
    used_cz_durations_ns: Mapping[int, float],
    recal_threshold_rad: float = DEFAULT_CZ_RECAL_THRESHOLD_RAD,
) -> dict[str, Any]:
    """Extract JIT stray phases phi0, conditional CZ phases theta_0k, and refined durations."""
    pt_x0, pt_x1 = pts_x[0], pts_x[1]
    pt_y0, pt_y1 = pts_y[0], pts_y[1]

    q0_diag = {
        "p1_when_ctrl0_x": round(float(pt_classify(pt_x0, 0, qparams[0]["clf"])["p1"]), 4),
        "p1_when_ctrl0_y": round(float(pt_classify(pt_y0, 0, qparams[0]["clf"])["p1"]), 4),
        "p1_when_ctrl1_x": round(float(pt_classify(pt_x1, 0, qparams[0]["clf"])["p1"]), 4),
        "p1_when_ctrl1_y": round(float(pt_classify(pt_y1, 0, qparams[0]["clf"])["p1"]), 4),
    }

    spokes_out: dict[str, Any] = {}
    rec_durs: dict[str, float] = {}
    rec_phases: dict[str, float] = {}

    for k in DEFAULT_JIT_CZ_ORDER:
        clf_k = qparams[k]["clf"]
        cx0 = pt_classify(pt_x0, k, clf_k)
        cy0 = pt_classify(pt_y0, k, clf_k)
        cx1 = pt_classify(pt_x1, k, clf_k)
        cy1 = pt_classify(pt_y1, k, clf_k)

        z0, r0, _ = _complex_z(cx0["p1"], cx0["p1_se"], cy0["p1"], cy0["p1_se"])
        z1, r1, _ = _complex_z(cx1["p1"], cx1["p1_se"], cy1["p1"], cy1["p1_se"])
        phi0 = float(math.atan2(z0.imag, z0.real))
        phi1 = float(math.atan2(z1.imag, z1.real))
        theta_err = wrap_pi((phi0 - phi1) - math.pi)
        theta_0k = float(math.pi + theta_err)

        # Post-selected on Q0 == |1>
        px1_ps, _, nx_ps = _postselected_p1(pt_x1, k, 0, qparams)
        py1_ps, _, ny_ps = _postselected_p1(pt_y1, k, 0, qparams)
        if px1_ps is not None and py1_ps is not None:
            z1_ps, r1_ps, _ = _complex_z(px1_ps, 0.05, py1_ps, 0.05)
            phi1_ps = float(math.atan2(z1_ps.imag, z1_ps.real))
            theta_err_ps = wrap_pi((phi0 - phi1_ps) - math.pi)
            theta_0k_ps = float(math.pi + theta_err_ps)
        else:
            r1_ps, phi1_ps, theta_err_ps, theta_0k_ps = None, None, None, None

        # Prefer post-selected theta if Q0 control flip had any residual error; otherwise raw
        theta_use = theta_0k_ps if (theta_0k_ps is not None and r1_ps is not None and r1_ps > 0.25) else theta_0k
        err_use = wrap_pi(theta_use - math.pi)
        used_dur = float(used_cz_durations_ns[k])
        recal = abs(err_use) > float(recal_threshold_rad) and 0.5 < theta_use < (2.0 * math.pi - 0.5) and r0 > 0.25
        rec_dur = float(min(max(used_dur * math.pi / theta_use, 50.0), 500.0)) if recal else used_dur
        phase2_comp = wrap_pi(math.pi - phi0)

        rec_durs[str(k)] = round(rec_dur, 2)
        rec_phases[str(k)] = round(phase2_comp, 5)
        spokes_out[str(k)] = {
            "spoke": int(k),
            "used_cz_duration_ns": used_dur,
            "r_ctrl0": round(r0, 4),
            "phi0_rad": round(phi0, 5),
            "r_ctrl1": round(r1, 4),
            "phi1_rad": round(phi1, 5),
            "theta_0k_rad": round(theta_0k, 5),
            "theta_err_rad": round(theta_err, 5),
            "postselected_q0_1": {
                "n_shots_x": int(nx_ps),
                "n_shots_y": int(ny_ps),
                "r": round(r1_ps, 4) if r1_ps is not None else None,
                "theta_0k_rad": round(theta_0k_ps, 5) if theta_0k_ps is not None else None,
                "theta_err_rad": round(theta_err_ps, 5) if theta_err_ps is not None else None,
            },
            "phase2_comp_rad": round(phase2_comp, 5),
            "recalibrate_duration": bool(recal),
            "recommended_cz_duration_ns": round(rec_dur, 2),
        }

    return {
        "q0_control_diagnostics": q0_diag,
        "spokes": spokes_out,
        "recommended_cz_durations_ns": rec_durs,
        "recommended_spoke_phase2_rad": rec_phases,
        "query_numbers": collect_query_numbers(pts_x, pts_y),
    }


def analyze_cz31_cal(
    pts_x: Sequence[dict[str, Any]],
    pts_y: Sequence[dict[str, Any]],
    qparams: Mapping[int, Mapping[str, Any]],
    *,
    used_cz31_duration_ns: float,
    with_q0: bool = False,
    recal_threshold_rad: float = DEFAULT_CZ_RECAL_THRESHOLD_RAD,
) -> dict[str, Any]:
    """Extract CZ(3, 1) Q1 visibility, conditional phase theta_31, duration, and closing phase."""
    pt_x0, pt_x1 = pts_x[0], pts_x[1]
    pt_y0, pt_y1 = pts_y[0], pts_y[1]

    ctrl_diag: dict[str, Any] = {
        "q3_p1_when_ctrl0_x": round(float(pt_classify(pt_x0, 3, qparams[3]["clf"])["p1"]), 4),
        "q3_p1_when_ctrl0_y": round(float(pt_classify(pt_y0, 3, qparams[3]["clf"])["p1"]), 4),
        "q3_p1_when_ctrl1_x": round(float(pt_classify(pt_x1, 3, qparams[3]["clf"])["p1"]), 4),
        "q3_p1_when_ctrl1_y": round(float(pt_classify(pt_y1, 3, qparams[3]["clf"])["p1"]), 4),
    }
    if with_q0:
        ctrl_diag["q0_p1_when_ctrl0_x"] = round(float(pt_classify(pt_x0, 0, qparams[0]["clf"])["p1"]), 4)
        ctrl_diag["q0_p1_when_ctrl0_y"] = round(float(pt_classify(pt_y0, 0, qparams[0]["clf"])["p1"]), 4)
        ctrl_diag["q0_p1_when_ctrl1_x"] = round(float(pt_classify(pt_x1, 0, qparams[0]["clf"])["p1"]), 4)
        ctrl_diag["q0_p1_when_ctrl1_y"] = round(float(pt_classify(pt_y1, 0, qparams[0]["clf"])["p1"]), 4)

    clf1 = qparams[1]["clf"]
    cx0 = pt_classify(pt_x0, 1, clf1)
    cy0 = pt_classify(pt_y0, 1, clf1)
    cx1 = pt_classify(pt_x1, 1, clf1)
    cy1 = pt_classify(pt_y1, 1, clf1)

    z0, r0, _ = _complex_z(cx0["p1"], cx0["p1_se"], cy0["p1"], cy0["p1_se"])
    z1, r1, _ = _complex_z(cx1["p1"], cx1["p1_se"], cy1["p1"], cy1["p1_se"])
    phi0 = float(math.atan2(z0.imag, z0.real))
    phi1 = float(math.atan2(z1.imag, z1.real))
    theta_err = wrap_pi((phi0 - phi1) - math.pi)
    theta_31 = float(math.pi + theta_err)

    px1_ps, _, nx_ps = _postselected_p1(pt_x1, 1, 3, qparams)
    py1_ps, _, ny_ps = _postselected_p1(pt_y1, 1, 3, qparams)
    if px1_ps is not None and py1_ps is not None:
        z1_ps, r1_ps, _ = _complex_z(px1_ps, 0.05, py1_ps, 0.05)
        phi1_ps = float(math.atan2(z1_ps.imag, z1_ps.real))
        theta_err_ps = wrap_pi((phi0 - phi1_ps) - math.pi)
        theta_31_ps = float(math.pi + theta_err_ps)
    else:
        r1_ps, theta_err_ps, theta_31_ps = None, None, None

    theta_use = theta_31_ps if (theta_31_ps is not None and r1_ps is not None and r1_ps > 0.25) else theta_31
    err_use = wrap_pi(theta_use - math.pi)
    used_dur = float(used_cz31_duration_ns)
    recal = abs(err_use) > float(recal_threshold_rad) and 0.5 < theta_use < (2.0 * math.pi - 0.5) and r0 > 0.25
    rec_dur = float(min(max(used_dur * math.pi / theta_use, 50.0), 500.0)) if recal else used_dur
    phase2_comp = wrap_pi(math.pi - phi0)

    r1_check = r1_ps if r1_ps is not None else r1
    if r0 >= 0.75 and r1_check >= 0.70:
        verdict = (
            "CZ31_HEALTHY: CZ(3,1) preserves Q1 coherence cleanly! "
            "Switch GHZ5 to double-hub architecture (Q0->{Q4,Q2,Q3}, Q3->Q1 via CZ(3,1))."
        )
    else:
        verdict = (
            f"CZ31_DEGRADED: Q1 visibility dropped during CZ(3,1) (r0={r0:.3f}, r1={r1_check:.3f}). "
            "Investigate Q1 interaction or flux-tuned iSWAP alternative."
        )

    return {
        "edge": [3, 1],
        "with_q0": bool(with_q0),
        "used_cz31_duration_ns": used_dur,
        "control_diagnostics": ctrl_diag,
        "r_ctrl0": round(r0, 4),
        "phi0_rad": round(phi0, 5),
        "r_ctrl1": round(r1, 4),
        "phi1_rad": round(phi1, 5),
        "theta_31_rad": round(theta_31, 5),
        "theta_err_rad": round(theta_err, 5),
        "postselected_q3_1": {
            "n_shots_x": int(nx_ps),
            "n_shots_y": int(ny_ps),
            "r": round(r1_ps, 4) if r1_ps is not None else None,
            "theta_31_rad": round(theta_31_ps, 5) if theta_31_ps is not None else None,
            "theta_err_rad": round(theta_err_ps, 5) if theta_err_ps is not None else None,
        },
        "phase2_comp_rad": round(phase2_comp, 5),
        "recalibrate_duration": bool(recal),
        "recommended_cz31_duration_ns": round(rec_dur, 2),
        "verdict": verdict,
        "query_numbers": collect_query_numbers(pts_x, pts_y),
    }


def analyze_flux_cz01_dip(
    pts: Sequence[dict[str, Any]],
    qparams: Mapping[int, Mapping[str, Any]],
    *,
    idle_ns: float,
) -> dict[str, Any]:
    """Analyze |11> -> |20> dip scan on (Q0, Q1): minimum P1(Q1) pinpoints exact phi_CZ."""
    rows: list[dict[str, Any]] = []
    phis: list[float] = []
    p1_q1s: list[float] = []
    for pt in pts:
        c0 = pt_classify(pt, 0, qparams[0]["clf"])
        c1 = pt_classify(pt, 1, qparams[1]["clf"])
        phi = float(pt["x"])
        phis.append(phi)
        p1_q1s.append(float(c1["p1"]))
        rows.append(
            {
                "phi": round(phi, 6),
                "query_number": pt.get("query_number"),
                "p1_q0": round(float(c0["p1"]), 4),
                "p1_q1": round(float(c1["p1"]), 4),
                "p1_q1_hard": round(float(c1["p1_hard"]), 4),
            }
        )
    best_i = int(np.argmin(p1_q1s))
    min_p1 = float(p1_q1s[best_i])
    max_p1 = float(max(p1_q1s))
    dip_depth = max_p1 - min_p1
    found = bool(min_p1 < 0.65 and dip_depth >= 0.20)
    verdict = (
        f"FLUX_CZ_DIP_FOUND: Strong |11>->|20> dip at phi={phis[best_i]:.5f} (P1(Q1)={min_p1:.3f}, depth={dip_depth:.3f}). "
        f"Proceed to `--task flux_cz01_cal --flux-cz-mode phase`!"
        if found
        else f"NO_CLEAR_DIP: Min P1(Q1)={min_p1:.3f} (depth={dip_depth:.3f}) across [{min(phis):.4f}, {max(phis):.4f}]. "
        f"Widen --flux-cz-scan or fall back to CZ(0,1)."
    )
    return {
        "mode": "dip",
        "idle_ns": float(idle_ns),
        "best_flux": round(float(phis[best_i]), 6),
        "min_p1_q1": round(min_p1, 4),
        "dip_depth": round(dip_depth, 4),
        "dip_found": found,
        "verdict": verdict,
        "rows": rows,
        "query_numbers": collect_query_numbers(pts),
    }


def analyze_flux_cz01_phase(
    pts_x: Sequence[dict[str, Any]],
    pts_y: Sequence[dict[str, Any]],
    qparams: Mapping[int, Mapping[str, Any]],
    *,
    phi_cz: float,
    used_idle_ns: float,
    q1_pulse_ns: float,
    q1_drag_ns: float,
) -> dict[str, Any]:
    """Analyze in-context Q1 Ramsey across |11><->|20> flux-CZ(0,1) for visibility, theta_01, and closing phase."""
    pt_x0, pt_x1 = pts_x[0], pts_x[1]
    pt_y0, pt_y1 = pts_y[0], pts_y[1]

    q0_diag = {
        "p1_when_ctrl0_x": round(float(pt_classify(pt_x0, 0, qparams[0]["clf"])["p1"]), 4),
        "p1_when_ctrl0_y": round(float(pt_classify(pt_y0, 0, qparams[0]["clf"])["p1"]), 4),
        "p1_when_ctrl1_x": round(float(pt_classify(pt_x1, 0, qparams[0]["clf"])["p1"]), 4),
        "p1_when_ctrl1_y": round(float(pt_classify(pt_y1, 0, qparams[0]["clf"])["p1"]), 4),
    }
    cx0 = pt_classify(pt_x0, 1, qparams[1]["clf"])
    cy0 = pt_classify(pt_y0, 1, qparams[1]["clf"])
    cx1 = pt_classify(pt_x1, 1, qparams[1]["clf"])
    cy1 = pt_classify(pt_y1, 1, qparams[1]["clf"])

    z0, r0, _ = _complex_z(cx0["p1"], cx0["p1_se"], cy0["p1"], cy0["p1_se"])
    z1, r1, _ = _complex_z(cx1["p1"], cx1["p1_se"], cy1["p1"], cy1["p1_se"])
    phi0 = float(math.atan2(z0.imag, z0.real))
    phi1 = float(math.atan2(z1.imag, z1.real))
    theta_err = wrap_pi((phi0 - phi1) - math.pi)
    theta_01 = float(math.pi + theta_err)

    px1_ps, _, nx_ps = _postselected_p1(pt_x1, 1, 0, qparams)
    py1_ps, _, ny_ps = _postselected_p1(pt_y1, 1, 0, qparams)
    if px1_ps is not None and py1_ps is not None:
        z1_ps, r1_ps, _ = _complex_z(px1_ps, 0.05, py1_ps, 0.05)
        phi1_ps = float(math.atan2(z1_ps.imag, z1_ps.real))
        theta_err_ps = wrap_pi((phi0 - phi1_ps) - math.pi)
        theta_01_ps = float(math.pi + theta_err_ps)
    else:
        r1_ps, theta_err_ps, theta_01_ps = None, None, None

    r1_eff = r1_ps if (r1_ps is not None and r1_ps > 0.25) else r1
    phase2_comp = wrap_pi(math.pi - phi0)
    healthy = bool(r0 >= 0.72 and r1_eff >= 0.70 and abs(theta_err) < 0.45)
    verdict = (
        f"FLUX_CZ01_HEALTHY: Q1 visibility preserved (r0={r0:.3f}, r1={r1_eff:.3f} vs CZ(0,1)~0.55) "
        f"and theta_01={theta_01:.3f} rad! Use mode='flux_cz01' in step4_ghz5_v2!"
        if healthy
        else f"FLUX_CZ01_CHECK: r0={r0:.3f}, r1={r1_eff:.3f}, theta_01={theta_01:.3f} rad (err={theta_err:+.3f}). "
        f"Inspect Q0 return population & refine phi_cz/idle_ns before submit."
    )
    return {
        "mode": "phase",
        "phi_cz": round(float(phi_cz), 6),
        "used_idle_ns": round(float(used_idle_ns), 3),
        "q1_pulse_ns": float(q1_pulse_ns),
        "q1_drag_ns": float(q1_drag_ns),
        "q0_control_diagnostics": q0_diag,
        "r_ctrl0": round(r0, 4),
        "phi0_rad": round(phi0, 5),
        "r_ctrl1": round(r1, 4),
        "phi1_rad": round(phi1, 5),
        "theta_01_rad": round(theta_01, 5),
        "theta_err_rad": round(theta_err, 5),
        "postselected_q0_1": {
            "n_shots_x": int(nx_ps),
            "n_shots_y": int(ny_ps),
            "r": round(r1_ps, 4) if r1_ps is not None else None,
            "theta_01_rad": round(theta_01_ps, 5) if theta_01_ps is not None else None,
            "theta_err_rad": round(theta_err_ps, 5) if theta_err_ps is not None else None,
        },
        "phase2_comp_rad": round(phase2_comp, 5),
        "healthy": healthy,
        "verdict": verdict,
        "query_numbers": collect_query_numbers(pts_x, pts_y),
    }


def analyze_cz01_revival_cal(
    pts_x: Sequence[dict[str, Any]],
    pts_y: Sequence[dict[str, Any]],
    qparams: Mapping[int, Mapping[str, Any]],
    *,
    used_cz01_duration_ns: float,
    pad_idle_ns: float,
    q1_pulse_ns: float,
    q1_drag_ns: float,
    recal_threshold_rad: float = DEFAULT_CZ_RECAL_THRESHOLD_RAD,
    ctrl_flipped: bool = False,
) -> dict[str, Any]:
    """Analyze Q1 coherence revival & CZ(0,1) conditional phase across CZ(0,1) + padded/interleaved wait."""
    pt_x0, pt_x1 = pts_x[0], pts_x[1]
    pt_y0, pt_y1 = pts_y[0], pts_y[1]

    q0_diag = {
        "p1_when_ctrl0_x": round(float(pt_classify(pt_x0, 0, qparams[0]["clf"])["p1"]), 4),
        "p1_when_ctrl0_y": round(float(pt_classify(pt_y0, 0, qparams[0]["clf"])["p1"]), 4),
        "p1_when_ctrl1_x": round(float(pt_classify(pt_x1, 0, qparams[0]["clf"])["p1"]), 4),
        "p1_when_ctrl1_y": round(float(pt_classify(pt_y1, 0, qparams[0]["clf"])["p1"]), 4),
    }
    cx0 = pt_classify(pt_x0, 1, qparams[1]["clf"])
    cy0 = pt_classify(pt_y0, 1, qparams[1]["clf"])
    cx1 = pt_classify(pt_x1, 1, qparams[1]["clf"])
    cy1 = pt_classify(pt_y1, 1, qparams[1]["clf"])

    z0, r0, _ = _complex_z(cx0["p1"], cx0["p1_se"], cy0["p1"], cy0["p1_se"])
    z1, r1, _ = _complex_z(cx1["p1"], cx1["p1_se"], cy1["p1"], cy1["p1_se"])
    phi0 = float(math.atan2(z0.imag, z0.real))
    phi1 = float(math.atan2(z1.imag, z1.real))
    dphi = (phi1 - phi0) if ctrl_flipped else (phi0 - phi1)
    theta_err = wrap_pi(dphi - math.pi)
    theta_01 = float(math.pi + theta_err)

    px1_ps, _, nx_ps = _postselected_p1(pt_x1, 1, 0, qparams)
    py1_ps, _, ny_ps = _postselected_p1(pt_y1, 1, 0, qparams)
    if px1_ps is not None and py1_ps is not None:
        z1_ps, r1_ps, _ = _complex_z(px1_ps, 0.05, py1_ps, 0.05)
        phi1_ps = float(math.atan2(z1_ps.imag, z1_ps.real))
        dphi_ps = (phi1_ps - phi0) if ctrl_flipped else (phi0 - phi1_ps)
        theta_err_ps = wrap_pi(dphi_ps - math.pi)
        theta_01_ps = float(math.pi + theta_err_ps)
    else:
        r1_ps, theta_err_ps, theta_01_ps = None, None, None

    r1_eff = r1_ps if (r1_ps is not None and r1_ps > 0.25) else r1
    theta_eff = theta_01_ps if (theta_01_ps is not None and r1_ps is not None and r1_ps > 0.35) else theta_01
    err_eff = wrap_pi(theta_eff - math.pi)
    recal = abs(err_eff) > float(recal_threshold_rad) and 0.5 < theta_eff < 5.5
    rec_dur = (
        round(min(max(float(used_cz01_duration_ns) * (math.pi / theta_eff), 40.0), 400.0), 2)
        if recal
        else round(float(used_cz01_duration_ns), 2)
    )
    total_idle = float(used_cz01_duration_ns) + float(pad_idle_ns)
    rec_pad = round(max(0.0, total_idle - rec_dur), 2)
    phase2_comp = wrap_pi(math.pi - phi0)
    revival_ok = bool(r0 >= 0.72 and r1_eff >= 0.68)
    verdict = (
        f"Q1_REVIVAL_CONFIRMED: Q1 visibility jumped to r0={r0:.3f}, r1={r1_eff:.3f} (vs ~0.55 at 200 ns!) "
        f"with theta_01={theta_eff:.3f} rad! Use `--mode cz01_revival` in step4_ghz5_v2!"
        if revival_ok
        else f"Q1_REVIVAL_CHECK: r0={r0:.3f}, r1={r1_eff:.3f}, theta_01={theta_eff:.3f} rad (err={err_eff:+.3f}). "
        f"Compare with unpadded CZ(0,1) before submitting."
    )
    return {
        "edge": [0, 1],
        "used_cz01_duration_ns": round(float(used_cz01_duration_ns), 3),
        "pad_idle_ns": round(float(pad_idle_ns), 3),
        "total_q1_idle_ns": round(total_idle, 3),
        "t_center_to_center_ns": round(total_idle + float(q1_pulse_ns), 3),
        "q1_pulse_ns": float(q1_pulse_ns),
        "q1_drag_ns": float(q1_drag_ns),
        "q0_control_diagnostics": q0_diag,
        "r_ctrl0": round(r0, 4),
        "phi0_rad": round(phi0, 5),
        "r_ctrl1": round(r1, 4),
        "phi1_rad": round(phi1, 5),
        "theta_01_rad": round(theta_01, 5),
        "theta_err_rad": round(theta_err, 5),
        "postselected_q0_1": {
            "n_shots_x": int(nx_ps),
            "n_shots_y": int(ny_ps),
            "r": round(r1_ps, 4) if r1_ps is not None else None,
            "theta_01_rad": round(theta_01_ps, 5) if theta_01_ps is not None else None,
            "theta_err_rad": round(theta_err_ps, 5) if theta_err_ps is not None else None,
        },
        "recalibrate_duration": bool(recal),
        "recommended_cz01_duration_ns": rec_dur,
        "recommended_pad_idle_ns": rec_pad,
        "phase2_comp_rad": round(phase2_comp, 5),
        "revival_confirmed": revival_ok,
        "verdict": verdict,
        "query_numbers": collect_query_numbers(pts_x, pts_y),
    }


def analyze_flux_xtalk(
    pts_x: Sequence[dict[str, Any]],
    pts_y: Sequence[dict[str, Any]],
    clf0: dict[str, Any],
    *,
    flux_qubit: int,
    flux_val: float,
    idle_ns: float,
) -> dict[str, Any]:
    """Compute unbiased flux crosstalk df_mhz from matched-idle flux=0 vs flux=flux_val."""
    rows = []
    zs = []
    for ptx, pty in zip(pts_x, pts_y):
        cx = pt_classify(ptx, 0, clf0)
        cy = pt_classify(pty, 0, clf0)
        z, mag, se_th = _complex_z(cx["p1"], cx["p1_se"], cy["p1"], cy["p1_se"])
        zs.append((float(ptx["x"]), z, mag, se_th))
        rows.append(
            {
                "flux": float(ptx["x"]),
                "s_x": round(float(z.real), 4),
                "s_y": round(float(-z.imag), 4),
                "visibility": round(mag, 4),
                "phase_rad": round(float(np.angle(z)), 4),
                "queries": [ptx.get("query_number"), pty.get("query_number")],
            }
        )

    _, z0, _, se0 = zs[0]
    _, z1, _, se1 = zs[1]
    dth = wrap_pi(float(np.angle(z1 / z0)))
    df_mhz = float(dth / (2.0 * math.pi * float(idle_ns)) * 1000.0)
    df_err_mhz = float(math.hypot(se0, se1) / (2.0 * math.pi * float(idle_ns)) * 1000.0)
    z_score = abs(df_mhz) / max(df_err_mhz, 1e-6)

    return {
        "flux_qubit": int(flux_qubit),
        "spectator_qubit": 0,
        "flux_applied": float(flux_val),
        "matched_idle_ns": float(idle_ns),
        "dtheta_rad": round(dth, 5),
        "df_mhz": round(df_mhz, 3),
        "df_err_mhz": round(df_err_mhz, 3),
        "z_score": round(z_score, 2),
        "nyquist_mhz": round(500.0 / float(idle_ns), 2),
        "significant_3sigma": bool(z_score >= 3.0),
        "rows": rows,
        "query_numbers": collect_query_numbers(pts_x, pts_y),
    }


def analyze_w5_exchange_group(
    pts: Sequence[dict[str, Any]],
    meta: Mapping[str, Any],
    qparams: Mapping[int, Mapping[str, Any]],
) -> dict[str, Any]:
    """Analyze one pair's flux-tuned exchange sweep (time or flux mode)."""
    hi = int(meta["tuned_qubit"])
    lo = int(meta["target_qubit"])
    mode = str(meta["mode"])
    rows = []
    xs = []
    p1_lo_list = []

    for pt in pts:
        c_hi = pt_classify(pt, hi, qparams[hi]["clf"])
        c_lo = pt_classify(pt, lo, qparams[lo]["clf"])
        xval = float(pt["x"])
        xs.append(xval)
        p1_lo_list.append(float(c_lo["p1"]))
        rows.append(
            {
                "x": xval,
                "query_number": pt.get("query_number"),
                f"p1_q{hi}": round(float(c_hi["p1"]), 4),
                f"p1_q{lo}": round(float(c_lo["p1"]), 4),
                "p1_sum": round(float(c_hi["p1"]) + float(c_lo["p1"]), 4),
            }
        )

    out: dict[str, Any] = {
        "pair": [hi, lo],
        "mode": mode,
        "phi_res_est": meta.get("phi_res_est"),
        "flux_source": meta.get("flux_source", "squid_analytic"),
        "rows": rows,
        "query_numbers": collect_query_numbers(pts),
    }
    if mode == "time":
        out["fit"] = fit_exchange_oscillation(xs, p1_lo_list)
    else:
        best_idx = int(np.argmax(p1_lo_list))
        best_fl = float(xs[best_idx])
        out["best_flux"] = round(best_fl, 6)
        out["max_transfer_p1"] = round(float(p1_lo_list[best_idx]), 4)
        if (
            meta.get("f_hi_ghz") is not None
            and meta.get("f_lo_ghz") is not None
            and meta.get("alpha_hi_ghz") is not None
        ):
            out["implied_d_hi"] = estimate_implied_squid_d(
                float(meta["f_hi_ghz"]),
                float(meta["f_lo_ghz"]),
                float(meta["alpha_hi_ghz"]),
                best_fl,
            )
    return out


# ---------------------------------------------------------------------------
# CLI & Main Entrypoint
# ---------------------------------------------------------------------------


def print_task_catalog() -> None:
    """Print available tasks, prerequisites, and estimated Q costs."""
    print("=" * 84)
    print("Artifact X-5 High-Fidelity Calibration Tasks (`phase3_ghz/high_fidelity_cal.py`)")
    print("=" * 84)
    for name in ALL_TASKS:
        desc, prereq, cost = TASK_DESCRIPTIONS[name]
        print(f"  {name:<12s} | {cost:<30s} | prereq: {prereq}")
        print(f"               {desc}")
    print("=" * 84)
    print("Example dry-run (0 Q): python phase3_ghz/high_fidelity_cal.py --task q0_freq --dry-run")


def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="Parametric high-fidelity calibration suite for Artifact X-5 (GHZ5 + W5)."
    )
    add_common_args(
        ap,
        default_output_dir=DEFAULT_OUTPUT_DIR,
        default_max_q=6.0,
        default_shots=100,
    )
    ap.add_argument(
        "--task",
        "--tasks",
        dest="task",
        type=str,
        default="list",
        help=f"Task(s) to run (comma-separated from: {', '.join(ALL_TASKS)}) or 'list' (default: list).",
    )
    ap.add_argument(
        "--flux-summary",
        type=Path,
        default=DEFAULT_FLUX_SUMMARY,
        help=f"Phase 2 flux probe summary for SQUID d_q (default: {DEFAULT_FLUX_SUMMARY}).",
    )
    ap.add_argument(
        "--leakage-summary",
        type=Path,
        default=DEFAULT_LEAKAGE_SUMMARY,
        help=f"Phase 2 leakage/DRAG summary for alpha_q (default: {DEFAULT_LEAKAGE_SUMMARY}).",
    )

    # Task 1a: q0_freq
    ap.add_argument(
        "--q0-init-freq",
        type=float,
        default=DEFAULT_Q0_INIT_FREQ_GHZ,
        help=f"Initial Q0 drive frequency in GHz for `q0_freq` (default: {DEFAULT_Q0_INIT_FREQ_GHZ}).",
    )
    ap.add_argument(
        "--q0-ramsey-ns",
        type=str,
        default=",".join(str(int(t)) for t in DEFAULT_Q0_RAMSEY_NS),
        help="Comma-separated idle delays in ns for `q0_freq` (default: 0,70,380,2200).",
    )

    # Task 1b + shared Q0 overrides
    ap.add_argument(
        "--q0-freq",
        type=float,
        default=None,
        help="Explicit Q0 frequency override in GHz (bypasses summary prerequisite).",
    )
    ap.add_argument(
        "--q0-pi-amp",
        type=float,
        default=None,
        help="Explicit Q0 resonant pi_amp override (bypasses summary prerequisite).",
    )
    ap.add_argument(
        "--q0-init-pi-amp",
        type=float,
        default=DEFAULT_Q0_INIT_PI_AMP,
        help=f"Initial Q0 resonant pi_amp guess for `q0_freq`/`q0_amp` (default: {DEFAULT_Q0_INIT_PI_AMP}).",
    )
    ap.add_argument(
        "--q0-rabi-schedule",
        type=str,
        default=",".join(f"{k}:{m:.2f}" for k, m in DEFAULT_Q0_RABI_SCHEDULE),
        help="Pulse-count:multiplier schedule for `q0_amp` (default: 1:0.92,1:1.00,1:1.08,3:1.00,5:1.00).",
    )
    ap.add_argument(
        "--q0-drag",
        type=float,
        default=0.0,
        help="DRAG coefficient in ns on Q0 pulses (default: 0.0).",
    )

    # Task 1c: q0_flux_cal
    ap.add_argument(
        "--q0-flux-probe",
        type=float,
        default=DEFAULT_Q0_FLUX_PROBE,
        help=f"Probe flux phi for `q0_flux_cal` (default: {DEFAULT_Q0_FLUX_PROBE}, collision-free).",
    )
    ap.add_argument(
        "--q0-flux-idle-ns",
        type=float,
        default=DEFAULT_Q0_FLUX_IDLE_NS,
        help=f"Idle duration in ns for `q0_flux_cal` (default: {DEFAULT_Q0_FLUX_IDLE_NS}, +/-50 MHz Nyquist).",
    )
    ap.add_argument(
        "--q0-flux-prior-d",
        type=float,
        default=DEFAULT_Q0_FLUX_PRIOR_D,
        help=f"Center d_0 prior for phase unwrapping in `q0_flux_cal` (default: {DEFAULT_Q0_FLUX_PRIOR_D}).",
    )

    # Task 1d: q3_flux_cal
    ap.add_argument(
        "--q3-flux-probe",
        type=float,
        default=DEFAULT_Q3_FLUX_PROBE,
        help=f"Probe flux phi for `q3_flux_cal` (default: {DEFAULT_Q3_FLUX_PROBE}, collision-free above Q4).",
    )
    ap.add_argument(
        "--q3-flux-idle-ns",
        type=float,
        default=DEFAULT_Q3_FLUX_IDLE_NS,
        help=f"Idle duration in ns for `q3_flux_cal` (default: {DEFAULT_Q3_FLUX_IDLE_NS}, +/-50 MHz Nyquist).",
    )
    ap.add_argument(
        "--q3-flux-prior-d",
        type=float,
        default=DEFAULT_Q3_FLUX_PRIOR_D,
        help=f"Center d_3 prior for phase unwrapping in `q3_flux_cal` (default: {DEFAULT_Q3_FLUX_PRIOR_D}).",
    )

    # Task 2: q1_diag
    ap.add_argument(
        "--q1-ramsey-ns",
        type=str,
        default=",".join(str(int(t)) for t in DEFAULT_Q1_RAMSEY_NS),
        help="Comma-separated idle delays in ns for `q1_diag` Ramsey (default: 500,2000).",
    )
    ap.add_argument(
        "--q1-echo-ns",
        type=float,
        default=DEFAULT_Q1_ECHO_NS,
        help=f"Total idle duration in ns for isolated Q1 Hahn Echo (default: {DEFAULT_Q1_ECHO_NS}).",
    )

    # Task 3: cz_jit_cal
    ap.add_argument(
        "--spoke-pulse-ns",
        type=float,
        default=DEFAULT_SPOKE_PULSE_NS,
        help=f"Spoke pi/2 pulse duration in ns for `cz_jit_cal` (default: {DEFAULT_SPOKE_PULSE_NS}).",
    )
    ap.add_argument(
        "--spoke-drag",
        type=str,
        default="auto",
        help="Spoke DRAG for `cz_jit_cal`: 'auto' (-0.5/(2*pi*alpha_k)), 'none', or '1:0.31,2:0.36,4:0.43'.",
    )
    ap.add_argument(
        "--cz-durations",
        type=str,
        default=",".join(f"{k}:{DEFAULT_CZ_DURATIONS_NS[k]}" for k in (1, 2, 4)),
        help="Initial CZ durations in ns for `cz_jit_cal` (default: 1:182.6,2:174.35,4:200.0).",
    )
    ap.add_argument(
        "--cz-recal-threshold",
        type=float,
        default=DEFAULT_CZ_RECAL_THRESHOLD_RAD,
        help=f"Phase error threshold (rad) to recommend CZ duration update (default: {DEFAULT_CZ_RECAL_THRESHOLD_RAD}).",
    )

    # Task 3b: cz31_cal
    ap.add_argument(
        "--cz31-duration-ns",
        type=float,
        default=DEFAULT_CZ31_DURATION_NS,
        help=f"Initial CZ(3,1) duration in ns for `cz31_cal` (default: {DEFAULT_CZ31_DURATION_NS}).",
    )
    ap.add_argument(
        "--cz31-with-q0",
        action="store_true",
        help="Run `cz31_cal` in full GHZ5 context (ctrl=1 prepares Q0=|1>,Q3=|1> via CNOT(0->3)).",
    )
    ap.add_argument(
        "--cz31-cnot-ns",
        type=float,
        default=DEFAULT_CZ31_CNOT_NS,
        help=f"Selective CNOT(0->3) duration in ns when --cz31-with-q0 is set (default: {DEFAULT_CZ31_CNOT_NS}).",
    )

    # Task 3b-rev: cz01_revival_cal
    ap.add_argument(
        "--cz01-duration-ns",
        type=float,
        default=None,
        help=f"CZ(0,1) duration in ns for `cz01_revival_cal` (default: auto from cz_jit_cal or {DEFAULT_CZ01_REVIVAL_DUR_NS}).",
    )
    ap.add_argument(
        "--cz01-pad-idle-ns",
        type=float,
        default=DEFAULT_CZ01_REVIVAL_PAD_NS,
        help=f"Extra revival idle pad in ns after CZ(0,1) (default: {DEFAULT_CZ01_REVIVAL_PAD_NS} -> t_cc ~ 490 ns).",
    )
    ap.add_argument(
        "--cz01-q1-pulse-ns",
        type=float,
        default=DEFAULT_CZ01_REVIVAL_Q1_PULSE_NS,
        help=f"Q1 pi/2 pulse duration in ns for `cz01_revival_cal` / `cz01_interleaved_cal` (default: {DEFAULT_CZ01_REVIVAL_Q1_PULSE_NS}).",
    )
    ap.add_argument(
        "--cz01-interleaved-pad-ns",
        type=float,
        default=0.0,
        help="Optional extra idle pad in ns for `cz01_interleaved_cal` after CZ(0,1) (default: 0.0 -> t_cc ~ 511 ns).",
    )

    # Task 3c: flux_cz01_cal
    ap.add_argument(
        "--flux-cz-mode",
        choices=("dip", "phase"),
        default="dip",
        help="Mode for `flux_cz01_cal`: 'dip' (find |11>->|20> resonance) or 'phase' (verify Q1 vis & pi phase).",
    )
    ap.add_argument(
        "--flux-cz-scan",
        type=str,
        default=",".join(f"{x:.4f}" for x in DEFAULT_FLUX_CZ_SCAN),
        help="Comma-separated Q0 fluxes for `flux_cz01_cal --flux-cz-mode dip` (default: 0.0717..0.0845).",
    )
    ap.add_argument(
        "--flux-cz-dip-ns",
        type=float,
        default=DEFAULT_FLUX_CZ_DIP_IDLE_NS,
        help=f"Half-cycle idle in ns for |11>->|20> dip scan (default: {DEFAULT_FLUX_CZ_DIP_IDLE_NS}).",
    )
    ap.add_argument(
        "--flux-cz-phi",
        type=float,
        default=None,
        help="Explicit Q0 flux phi_CZ for `flux_cz01_cal --flux-cz-mode phase` (auto-loads from dip if saved).",
    )
    ap.add_argument(
        "--flux-cz-phase-ns",
        type=float,
        default=DEFAULT_FLUX_CZ_PHASE_IDLE_NS,
        help=f"Full-cycle idle in ns for `flux_cz01_cal --flux-cz-mode phase` (default: {DEFAULT_FLUX_CZ_PHASE_IDLE_NS}).",
    )
    ap.add_argument(
        "--flux-cz-q1-pulse-ns",
        type=float,
        default=DEFAULT_FLUX_CZ_Q1_PULSE_NS,
        help=f"Q1 pi/2 pulse duration in ns for `flux_cz01_cal --flux-cz-mode phase` (default: {DEFAULT_FLUX_CZ_Q1_PULSE_NS}).",
    )

    # Task 4: flux_xtalk
    ap.add_argument(
        "--flux-qubit",
        type=int,
        default=3,
        help="Flux-biased aggressor qubit for `flux_xtalk` (default: 3).",
    )
    ap.add_argument(
        "--flux-val",
        type=float,
        default=DEFAULT_FLUX_VAL,
        help=f"Flux bias amplitude in [-0.5, 0.5] for `flux_xtalk` (default: {DEFAULT_FLUX_VAL}).",
    )
    ap.add_argument(
        "--flux-idle-ns",
        type=float,
        default=DEFAULT_FLUX_IDLE_NS,
        help=f"Matched idle duration in ns for `flux_xtalk` (default: {DEFAULT_FLUX_IDLE_NS}).",
    )

    # Task 5: w5_exchange
    ap.add_argument(
        "--w5-pairs",
        type=str,
        default=",".join(f"{a}-{b}" for a, b in DEFAULT_W5_PAIRS),
        help="Coupled pairs for `w5_exchange` (default: 0-3,0-1,0-2,0-4).",
    )
    ap.add_argument(
        "--w5-mode",
        choices=("time", "flux"),
        default="time",
        help="Sweep mode for `w5_exchange`: 'time' (measure g_ab) or 'flux' (fine-tune phi*) (default: time).",
    )
    ap.add_argument(
        "--w5-swap-ns",
        type=str,
        default=",".join(str(int(t)) for t in DEFAULT_W5_SWAP_NS),
        help="Comma-separated idle times in ns for `w5_exchange --w5-mode time` (default: 20,50,100).",
    )
    ap.add_argument(
        "--w5-flux-deltas",
        type=str,
        default=",".join(str(d) for d in DEFAULT_W5_FLUX_DELTAS),
        help="Flux offsets around phi_res for `w5_exchange --w5-mode flux` (default: -0.015,0.0,0.015).",
    )
    ap.add_argument(
        "--w5-flux-idle-ns",
        type=float,
        default=DEFAULT_W5_FLUX_PROBE_IDLE_NS,
        help=f"Fixed idle duration in ns for `w5_exchange --w5-mode flux` (default: {DEFAULT_W5_FLUX_PROBE_IDLE_NS}).",
    )
    ap.add_argument(
        "--w5-flux-override",
        type=str,
        default=None,
        help="Optional explicit resonance flux overrides e.g. '0-3:0.103,0-1:0.143'.",
    )
    ap.add_argument(
        "--q0-d-override",
        type=float,
        default=None,
        help="Optional measured Q0 SQUID asymmetry d_0 override in [0, 1) (e.g. 0.3811).",
    )
    ap.add_argument(
        "--q3-d-override",
        type=float,
        default=None,
        help="Optional measured Q3 SQUID asymmetry d_3 override in [0, 1).",
    )
    return ap


def main(argv: Sequence[str] | None = None, *, dev: Device | None = None) -> int:
    setup_env()
    ap = build_arg_parser()
    # Allow `--w5-flux-deltas -0.015,0,0.015` (leading minus + comma) without requiring `=`
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    norm_argv: list[str] = []
    i = 0
    while i < len(raw_argv):
        tok = raw_argv[i]
        if tok == "--w5-flux-deltas" and i + 1 < len(raw_argv) and raw_argv[i + 1].startswith("-"):
            norm_argv.append(f"--w5-flux-deltas={raw_argv[i + 1]}")
            i += 2
        else:
            norm_argv.append(tok)
            i += 1
    args = ap.parse_args(norm_argv)

    if str(args.task).strip().lower() == "list":
        print_task_catalog()
        return 0

    try:
        tasks = parse_tasks(args.task)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if not validate_shots(args.shots):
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

    out_dir = resolve_path(args.output_dir)
    existing_summary = load_existing_summary(out_dir)

    # Resolve live Q0 frequency if available so step6 flux curve refits d_0 from measured data
    old_q0_f = float(qparams[0]["freq_ghz"])
    live_q0_f: float | None = float(args.q0_freq) if args.q0_freq is not None else None
    if live_q0_f is None:
        q0f_saved = existing_summary.get("tasks", {}).get("q0_freq", {})
        if isinstance(q0f_saved, dict) and q0f_saved.get("freq_ghz") is not None:
            live_q0_f = float(q0f_saved["freq_ghz"])

    alphas_ghz, squid_d = load_chip_extras(
        args.flux_summary,
        args.leakage_summary,
        true_q0_freq_ghz=live_q0_f,
        old_q0_freq_ghz=old_q0_f,
    )
    # If live `q0_flux_cal` / `q3_flux_cal` already measured d_0 / d_3 directly, use them (strictly measured data)
    q0fc_saved = existing_summary.get("tasks", {}).get("q0_flux_cal", {})
    if isinstance(q0fc_saved, dict) and q0fc_saved.get("d_0") is not None:
        squid_d[0] = float(q0fc_saved["d_0"])
    w5f01_saved = existing_summary.get("tasks", {}).get("w5_exchange", {}).get("w5_flux_0_1", {})
    if (
        isinstance(w5f01_saved, dict)
        and w5f01_saved.get("implied_d_hi") is not None
        and float(w5f01_saved.get("max_transfer_p1") or 0.0) >= 0.50
    ):
        squid_d[0] = float(w5f01_saved["implied_d_hi"])
    q3fc_saved = existing_summary.get("tasks", {}).get("q3_flux_cal", {})
    if isinstance(q3fc_saved, dict) and q3fc_saved.get("d_3") is not None:
        squid_d[3] = float(q3fc_saved["d_3"])
    if args.q0_d_override is not None:
        d_ov = float(args.q0_d_override)
        if not math.isfinite(d_ov) or not (0.0 <= d_ov < 1.0):
            print(f"Error: --q0-d-override must be in [0, 1), got {d_ov}", file=sys.stderr)
            return 1
        squid_d[0] = d_ov
    if args.q3_d_override is not None:
        d3_ov = float(args.q3_d_override)
        if not math.isfinite(d3_ov) or not (0.0 <= d3_ov < 1.0):
            print(f"Error: --q3-d-override must be in [0, 1), got {d3_ov}", file=sys.stderr)
            return 1
        squid_d[3] = d3_ov

    # Build groups across requested tasks (with strict read-only prerequisite checks)
    all_groups: dict[str, dict[str, Any]] = {}
    task_context: dict[str, Any] = {}
    extra_banner: list[str] = [f"Tasks          : {', '.join(tasks)}"]

    try:
        if "q0_freq" in tasks:
            q0_ramsey_ns = parse_float_csv(args.q0_ramsey_ns, allow_zero=True)
            g = build_q0_freq_groups(
                f_drive_ghz=float(args.q0_init_freq),
                pi2_amp=0.5 * float(args.q0_init_pi_amp),
                ramsey_ns=q0_ramsey_ns,
                drag_ns=float(args.q0_drag),
            )
            all_groups.update(g)
            task_context["q0_freq"] = {"f_drive_ghz": float(args.q0_init_freq), "ramsey_ns": q0_ramsey_ns}
            extra_banner.append(
                f"q0_freq        : f_drive={args.q0_init_freq:.6f} GHz, idle_ns={q0_ramsey_ns}, Q0 isolated"
            )

        if "q0_amp" in tasks:
            if "q0_freq" in tasks and args.q0_freq is None:
                raise RuntimeError(
                    "Do not chain `q0_freq,q0_amp` in one run: run `q0_freq` first, inspect the fitted "
                    "f0, then run `q0_amp` (it automatically loads f0 from high_fidelity_cal_summary.json)."
                )
            q0_f, _, f_src, _ = resolve_q0_prereq(
                existing_summary,
                cli_freq=args.q0_freq,
                cli_pi_amp=None,
                require_freq=True,
                require_amp=False,
                task_name="q0_amp",
            )
            sched = parse_rabi_schedule(args.q0_rabi_schedule)
            g = build_q0_amp_groups(
                freq_ghz=float(q0_f),
                init_pi_amp=float(args.q0_init_pi_amp),
                schedule=sched,
                drag_ns=float(args.q0_drag),
            )
            all_groups.update(g)
            task_context["q0_amp"] = {
                "freq_ghz": float(q0_f),
                "freq_source": f_src,
                "init_pi_amp": float(args.q0_init_pi_amp),
                "schedule": sched,
            }
            extra_banner.append(
                f"q0_amp         : f0={q0_f:.6f} GHz ({f_src}), init_pi_amp={args.q0_init_pi_amp:.4f}, schedule={sched}"
            )

        if "q0_flux_cal" in tasks:
            q0_f, q0_pi, f_src, a_src = resolve_q0_prereq(
                existing_summary,
                cli_freq=args.q0_freq,
                cli_pi_amp=args.q0_pi_amp,
                require_freq=True,
                require_amp=True,
                task_name="q0_flux_cal",
            )
            g = build_q0_flux_cal_groups(
                q0_freq_ghz=float(q0_f),
                q0_pi2_amp=0.5 * float(q0_pi),
                q0_drag_ns=float(args.q0_drag),
                phi_probe=float(args.q0_flux_probe),
                idle_ns=float(args.q0_flux_idle_ns),
            )
            all_groups.update(g)
            task_context["q0_flux_cal"] = {
                "q0_freq_ghz": float(q0_f),
                "phi_probe": float(args.q0_flux_probe),
                "idle_ns": float(args.q0_flux_idle_ns),
                "prior_d0": float(args.q0_flux_prior_d),
            }
            extra_banner.append(
                f"q0_flux_cal    : Q0 isolated Flux-Ramsey at phi={args.q0_flux_probe:.4f}, "
                f"idle={args.q0_flux_idle_ns:.1f} ns (prior d0={args.q0_flux_prior_d:.2f})"
            )

        if "q3_flux_cal" in tasks:
            g = build_q3_flux_cal_groups(
                q3_freq_ghz=float(qparams[3]["freq_ghz"]),
                q3_pi2_amp=0.5 * float(qparams[3]["pi_amp"]),
                phi_probe=float(args.q3_flux_probe),
                idle_ns=float(args.q3_flux_idle_ns),
            )
            all_groups.update(g)
            task_context["q3_flux_cal"] = {
                "q3_freq_ghz": float(qparams[3]["freq_ghz"]),
                "phi_probe": float(args.q3_flux_probe),
                "idle_ns": float(args.q3_flux_idle_ns),
                "prior_d3": float(args.q3_flux_prior_d),
            }
            extra_banner.append(
                f"q3_flux_cal    : Q3 isolated Flux-Ramsey at phi={args.q3_flux_probe:.4f}, "
                f"idle={args.q3_flux_idle_ns:.1f} ns (prior d3={args.q3_flux_prior_d:.4f})"
            )

        if "q1_diag" in tasks:
            q1_ramsey_ns = parse_float_csv(args.q1_ramsey_ns, allow_zero=True)
            g = build_q1_diag_groups(
                qparams,
                ramsey_ns=q1_ramsey_ns,
                echo_ns=float(args.q1_echo_ns),
            )
            all_groups.update(g)
            task_context["q1_diag"] = {"ramsey_ns": q1_ramsey_ns, "echo_ns": float(args.q1_echo_ns)}
            extra_banner.append(
                f"q1_diag        : Q1 isolated, Ramsey idle_ns={q1_ramsey_ns} + Echo {args.q1_echo_ns:.0f} ns"
            )

        if "cz_jit_cal" in tasks:
            q0_f, q0_pi, f_src, a_src = resolve_q0_prereq(
                existing_summary,
                cli_freq=args.q0_freq,
                cli_pi_amp=args.q0_pi_amp,
                require_freq=True,
                require_amp=True,
                task_name="cz_jit_cal",
            )
            spoke_drags = resolve_spoke_drags(args.spoke_drag, alphas_ghz)
            cz_durs = dict(DEFAULT_CZ_DURATIONS_NS)
            cz_durs.update(parse_int_float_map(args.cz_durations))
            g = build_cz_jit_cal_groups(
                qparams,
                q0_freq_ghz=float(q0_f),
                q0_pi_amp=float(q0_pi),
                q0_drag_ns=float(args.q0_drag),
                spoke_pulse_ns=float(args.spoke_pulse_ns),
                spoke_drags_ns=spoke_drags,
                cz_durations_ns=cz_durs,
            )
            all_groups.update(g)
            task_context["cz_jit_cal"] = {
                "q0_freq_ghz": float(q0_f),
                "q0_pi_amp": float(q0_pi),
                "q0_freq_source": f_src,
                "q0_amp_source": a_src,
                "spoke_pulse_ns": float(args.spoke_pulse_ns),
                "spoke_drags_ns": spoke_drags,
                "used_cz_durations_ns": cz_durs,
            }
            extra_banner.append(
                f"cz_jit_cal     : Q0=({q0_f:.6f} GHz, pi={q0_pi:.4f}), T_sp={args.spoke_pulse_ns} ns, "
                f"drag={spoke_drags}, CZ_ns={cz_durs}"
            )

        if "cz31_cal" in tasks:
            spoke_drags = resolve_spoke_drags(args.spoke_drag, alphas_ghz)
            q1_drag = float(spoke_drags[1])
            q0_f_opt: float | None = None
            q0_pi_opt: float | None = None
            f3_1_opt: float | None = None
            if args.cz31_with_q0:
                q0_f_opt, q0_pi_opt, _, _ = resolve_q0_prereq(
                    existing_summary,
                    cli_freq=args.q0_freq,
                    cli_pi_amp=args.q0_pi_amp,
                    require_freq=True,
                    require_amp=True,
                    task_name="cz31_cal --cz31-with-q0",
                )
                zp = resolve_path(args.zz_summary)
                if zp.exists():
                    zdata = load_json(zp)
                    if isinstance(zdata.get("fit_q0_1"), dict) and "freq_ghz" in zdata["fit_q0_1"]:
                        f3_1_opt = float(zdata["fit_q0_1"]["freq_ghz"])
            g = build_cz31_cal_groups(
                qparams,
                spoke_pulse_ns=float(args.spoke_pulse_ns),
                q1_drag_ns=q1_drag,
                cz31_duration_ns=float(args.cz31_duration_ns),
                with_q0=bool(args.cz31_with_q0),
                q0_freq_ghz=q0_f_opt,
                q0_pi_amp=q0_pi_opt,
                q0_drag_ns=float(args.q0_drag),
                cnot_duration_ns=float(args.cz31_cnot_ns),
                f3_q0_1_ghz=f3_1_opt,
            )
            all_groups.update(g)
            task_context["cz31_cal"] = {
                "used_cz31_duration_ns": float(args.cz31_duration_ns),
                "with_q0": bool(args.cz31_with_q0),
                "spoke_pulse_ns": float(args.spoke_pulse_ns),
                "q1_drag_ns": q1_drag,
            }
            mode_lbl = "with Q0=|1>+CNOT(0->3)" if args.cz31_with_q0 else "isolated (Q3,Q1), Q0=|0>"
            extra_banner.append(
                f"cz31_cal       : CZ(3,1) dur={args.cz31_duration_ns} ns, {mode_lbl}, "
                f"T_sp={args.spoke_pulse_ns} ns, drag_Q1={q1_drag:+.4f} ns"
            )

        if "cz01_revival_cal" in tasks:
            q0_f, q0_pi, _, _ = resolve_q0_prereq(
                existing_summary,
                cli_freq=args.q0_freq,
                cli_pi_amp=args.q0_pi_amp,
                require_freq=True,
                require_amp=True,
                task_name="cz01_revival_cal",
            )
            cz01_dur = args.cz01_duration_ns
            if cz01_dur is None:
                cz_jit_saved = existing_summary.get("tasks", {}).get("cz_jit_cal", {})
                rec_d = cz_jit_saved.get("recommended_cz_durations_ns", {}) if isinstance(cz_jit_saved, dict) else {}
                cz01_dur = float(rec_d.get("1", DEFAULT_CZ01_REVIVAL_DUR_NS))
            else:
                cz01_dur = float(cz01_dur)
            g = build_cz01_revival_cal_groups(
                qparams,
                q0_freq_ghz=float(q0_f),
                q0_pi_amp=float(q0_pi),
                q0_drag_ns=float(args.q0_drag),
                cz01_duration_ns=cz01_dur,
                pad_idle_ns=float(args.cz01_pad_idle_ns),
                q1_pulse_ns=float(args.cz01_q1_pulse_ns),
                q1_drag_ns=0.0,
            )
            all_groups.update(g)
            task_context["cz01_revival_cal"] = {
                "used_cz01_duration_ns": cz01_dur,
                "pad_idle_ns": float(args.cz01_pad_idle_ns),
                "q1_pulse_ns": float(args.cz01_q1_pulse_ns),
                "q1_drag_ns": 0.0,
            }
            t_cc = cz01_dur + float(args.cz01_pad_idle_ns) + float(args.cz01_q1_pulse_ns)
            extra_banner.append(
                f"cz01_revival   : CZ(0,1)={cz01_dur:.2f} ns + idle={args.cz01_pad_idle_ns:.1f} ns "
                f"(Q1_pulse={args.cz01_q1_pulse_ns:.1f} ns -> t_cc={t_cc:.1f} ns)"
            )

        if "cz01_interleaved_cal" in tasks:
            q0_f, q0_pi, _, _ = resolve_q0_prereq(
                existing_summary,
                cli_freq=args.q0_freq,
                cli_pi_amp=args.q0_pi_amp,
                require_freq=True,
                require_amp=True,
                task_name="cz01_interleaved_cal",
            )
            cz_jit_saved = existing_summary.get("tasks", {}).get("cz_jit_cal", {})
            rev_saved = existing_summary.get("tasks", {}).get("cz01_revival_cal", {})
            rec_d = cz_jit_saved.get("recommended_cz_durations_ns", {}) if isinstance(cz_jit_saved, dict) else {}
            rec_p = cz_jit_saved.get("recommended_spoke_phase2_rad", {}) if isinstance(cz_jit_saved, dict) else {}
            sp_dr = cz_jit_saved.get("spoke_drags_ns", {}) if isinstance(cz_jit_saved, dict) else {}
            cz01_dur = args.cz01_duration_ns
            if cz01_dur is None:
                if isinstance(rev_saved, dict) and rev_saved.get("recommended_cz01_duration_ns") is not None:
                    cz01_dur = float(rev_saved["recommended_cz01_duration_ns"])
                else:
                    cz01_dur = float(rec_d.get("1", DEFAULT_CZ01_REVIVAL_DUR_NS))
            else:
                cz01_dur = float(cz01_dur)
            cz02_dur = float(rec_d.get("2", 191.85))
            q2_ph2 = float(rec_p.get("2", 2.96353))
            q2_pns = float(cz_jit_saved.get("spoke_pulse_ns", 12.0)) if isinstance(cz_jit_saved, dict) else 12.0
            q2_dr = float(sp_dr.get("2", 0.3621))
            f3_1_opt = None
            zp = resolve_path(args.zz_summary)
            if zp.exists():
                zdata = load_json(zp)
                if isinstance(zdata.get("fit_q0_1"), dict) and "freq_ghz" in zdata["fit_q0_1"]:
                    f3_1_opt = float(zdata["fit_q0_1"]["freq_ghz"])
            g = build_cz01_interleaved_cal_groups(
                qparams,
                q0_freq_ghz=float(q0_f),
                q0_pi_amp=float(q0_pi),
                q0_drag_ns=float(args.q0_drag),
                cz01_duration_ns=cz01_dur,
                cz02_duration_ns=cz02_dur,
                q2_phase2_rad=q2_ph2,
                q2_pulse_ns=q2_pns,
                q2_drag_ns=q2_dr,
                cnot_duration_ns=80.0,
                f3_q0_1_ghz=f3_1_opt,
                extra_pad_idle_ns=float(args.cz01_interleaved_pad_ns),
                q1_pulse_ns=float(args.cz01_q1_pulse_ns),
                q1_drag_ns=0.0,
            )
            all_groups.update(g)
            ov = 2.0 * q2_pns + cz02_dur + 80.0
            task_context["cz01_interleaved_cal"] = {
                "used_cz01_duration_ns": cz01_dur,
                "interleaved_overhead_ns": ov,
                "extra_pad_idle_ns": float(args.cz01_interleaved_pad_ns),
                "q1_pulse_ns": float(args.cz01_q1_pulse_ns),
                "q1_drag_ns": 0.0,
            }
            t_cc = ov + cz01_dur + float(args.cz01_interleaved_pad_ns) + float(args.cz01_q1_pulse_ns)
            extra_banner.append(
                f"cz01_interlv   : Q1 wraps Q2({2*q2_pns+cz02_dur:.1f}ns)+Q3(80ns)+CZ(0,1)={cz01_dur:.2f}ns "
                f"+pad={args.cz01_interleaved_pad_ns:.1f}ns -> t_cc={t_cc:.1f} ns"
            )

        if "cz01_cpmg_cal" in tasks:
            q0_f, q0_pi, _, _ = resolve_q0_prereq(
                existing_summary,
                cli_freq=args.q0_freq,
                cli_pi_amp=args.q0_pi_amp,
                require_freq=True,
                require_amp=True,
                task_name="cz01_cpmg_cal",
            )
            cz_jit_saved = existing_summary.get("tasks", {}).get("cz_jit_cal", {})
            il_saved = existing_summary.get("tasks", {}).get("cz01_interleaved_cal", {})
            rec_d = cz_jit_saved.get("recommended_cz_durations_ns", {}) if isinstance(cz_jit_saved, dict) else {}
            rec_p = cz_jit_saved.get("recommended_spoke_phase2_rad", {}) if isinstance(cz_jit_saved, dict) else {}
            sp_dr = cz_jit_saved.get("spoke_drags_ns", {}) if isinstance(cz_jit_saved, dict) else {}
            cz01_dur = args.cz01_duration_ns
            if cz01_dur is None:
                if isinstance(il_saved, dict) and il_saved.get("recommended_cz01_duration_ns") is not None:
                    cz01_dur = float(il_saved["recommended_cz01_duration_ns"])
                else:
                    cz01_dur = float(rec_d.get("1", 169.94))
            else:
                cz01_dur = float(cz01_dur)
            cz02_dur = float(rec_d.get("2", 191.85))
            q2_ph2 = float(rec_p.get("2", 2.96353))
            q2_pns = float(cz_jit_saved.get("spoke_pulse_ns", 12.0)) if isinstance(cz_jit_saved, dict) else 12.0
            q2_dr = float(sp_dr.get("2", 0.3621))
            f3_1_opt = None
            zp = resolve_path(args.zz_summary)
            if zp.exists():
                zdata = load_json(zp)
                if isinstance(zdata.get("fit_q0_1"), dict) and "freq_ghz" in zdata["fit_q0_1"]:
                    f3_1_opt = float(zdata["fit_q0_1"]["freq_ghz"])
            cnot_ns = 70.0
            echo_ns = 20.0
            g = build_cz01_cpmg_cal_groups(
                qparams,
                q0_freq_ghz=float(q0_f),
                q0_pi_amp=float(q0_pi),
                q0_drag_ns=float(args.q0_drag),
                q0_echo_pulse_ns=echo_ns,
                cz01_duration_ns=cz01_dur,
                cz02_duration_ns=cz02_dur,
                q2_phase2_rad=q2_ph2,
                q2_pulse_ns=q2_pns,
                q2_drag_ns=q2_dr,
                cnot_duration_ns=cnot_ns,
                f3_q0_1_ghz=f3_1_opt,
                extra_pad_idle_ns=float(args.cz01_interleaved_pad_ns),
                q1_pulse_ns=float(args.cz01_q1_pulse_ns),
                q1_drag_ns=0.0,
            )
            all_groups.update(g)
            ov = 2.0 * q2_pns + cz02_dur + echo_ns + cnot_ns
            task_context["cz01_cpmg_cal"] = {
                "used_cz01_duration_ns": cz01_dur,
                "cpmg_overhead_ns": ov,
                "cnot_duration_ns": cnot_ns,
                "q0_echo_pulse_ns": echo_ns,
                "extra_pad_idle_ns": float(args.cz01_interleaved_pad_ns),
                "q1_pulse_ns": float(args.cz01_q1_pulse_ns),
                "q1_drag_ns": 0.0,
            }
            t_cc = ov + cz01_dur + float(args.cz01_interleaved_pad_ns) + float(args.cz01_q1_pulse_ns)
            extra_banner.append(
                f"cz01_cpmg      : X_echo1(20ns) -> Q1 wraps Q2({2*q2_pns+cz02_dur:.1f}ns)+CZ(0,1)={cz01_dur:.2f}ns"
                f"+X_echo2(20ns)+Q3(70ns) -> t_cc={t_cc:.1f} ns"
            )

        if "flux_cz01_cal" in tasks:
            q0_f, q0_pi, _, _ = resolve_q0_prereq(
                existing_summary,
                cli_freq=args.q0_freq,
                cli_pi_amp=args.q0_pi_amp,
                require_freq=True,
                require_amp=True,
                task_name="flux_cz01_cal",
            )
            fcz_mode = str(args.flux_cz_mode)
            phi_vals = parse_float_csv(args.flux_cz_scan, allow_zero=False)
            phi_cz_use: float | None = float(args.flux_cz_phi) if args.flux_cz_phi is not None else None
            if fcz_mode == "phase" and phi_cz_use is None:
                dip_saved = existing_summary.get("tasks", {}).get("flux_cz01_cal", {}).get("dip", {})
                if isinstance(dip_saved, dict) and dip_saved.get("best_flux") is not None and dip_saved.get("dip_found"):
                    phi_cz_use = float(dip_saved["best_flux"])
                else:
                    raise RuntimeError(
                        "`flux_cz01_cal --flux-cz-mode phase` requires a found dip in high_fidelity_cal_summary.json "
                        "(run `--flux-cz-mode dip` first, or pass `--flux-cz-phi <phi>`)."
                    )
            g = build_flux_cz01_cal_groups(
                qparams,
                q0_freq_ghz=float(q0_f),
                q0_pi_amp=float(q0_pi),
                q0_drag_ns=float(args.q0_drag),
                mode=fcz_mode,
                flux_values=phi_vals,
                dip_idle_ns=float(args.flux_cz_dip_ns),
                phi_cz=phi_cz_use,
                phase_idle_ns=float(args.flux_cz_phase_ns),
                q1_pulse_ns=float(args.flux_cz_q1_pulse_ns),
                q1_drag_ns=0.0,
            )
            all_groups.update(g)
            task_context["flux_cz01_cal"] = {
                "mode": fcz_mode,
                "dip_idle_ns": float(args.flux_cz_dip_ns),
                "phi_cz": phi_cz_use,
                "phase_idle_ns": float(args.flux_cz_phase_ns),
                "q1_pulse_ns": float(args.flux_cz_q1_pulse_ns),
                "q1_drag_ns": 0.0,
            }
            if fcz_mode == "dip":
                extra_banner.append(
                    f"flux_cz01_cal  : mode=dip (|11>->|20>), idle={args.flux_cz_dip_ns:.1f} ns, phis={phi_vals}"
                )
            else:
                extra_banner.append(
                    f"flux_cz01_cal  : mode=phase, phi_cz={phi_cz_use:.5f}, idle={args.flux_cz_phase_ns:.1f} ns, Q1_pulse={args.flux_cz_q1_pulse_ns:.1f} ns"
                )

        if "flux_xtalk" in tasks:
            q0_f, q0_pi, f_src, a_src = resolve_q0_prereq(
                existing_summary,
                cli_freq=args.q0_freq,
                cli_pi_amp=args.q0_pi_amp,
                require_freq=True,
                require_amp=True,
                task_name="flux_xtalk",
            )
            g = build_flux_xtalk_groups(
                q0_freq_ghz=float(q0_f),
                q0_pi2_amp=0.5 * float(q0_pi),
                q0_drag_ns=float(args.q0_drag),
                flux_qubit=int(args.flux_qubit),
                flux_val=float(args.flux_val),
                idle_ns=float(args.flux_idle_ns),
            )
            all_groups.update(g)
            task_context["flux_xtalk"] = {
                "q0_freq_ghz": float(q0_f),
                "flux_qubit": int(args.flux_qubit),
                "flux_val": float(args.flux_val),
                "idle_ns": float(args.flux_idle_ns),
            }
            extra_banner.append(
                f"flux_xtalk     : Q{args.flux_qubit}->Q0 flux={args.flux_val:+.3f} vs 0.0, matched idle={args.flux_idle_ns:.1f} ns"
            )

        if "w5_exchange" in tasks:
            pairs = parse_pairs(args.w5_pairs)
            uses_q0 = any(0 in p for p in pairs)
            if uses_q0:
                q0_f, q0_pi, _, _ = resolve_q0_prereq(
                    existing_summary,
                    cli_freq=args.q0_freq,
                    cli_pi_amp=args.q0_pi_amp,
                    require_freq=True,
                    require_amp=True,
                    task_name="w5_exchange",
                )
                qparams[0] = dict(qparams[0])
                qparams[0]["freq_ghz"] = float(q0_f)
                qparams[0]["pi_amp"] = clamp_amp(float(q0_pi))
                qparams[0]["pi2_amp"] = clamp_amp(0.5 * float(q0_pi))
            swap_ns = parse_float_csv(args.w5_swap_ns, allow_zero=False)
            flux_deltas = parse_float_csv(args.w5_flux_deltas, allow_zero=True, allow_negative=True)
            overrides = parse_pair_float_map(args.w5_flux_override)
            # Reuse previously measured w5_exchange flux peaks for mode=time ONLY when real transfer >= 0.15
            saved_w5_fluxes: dict[tuple[int, int], float] = {}
            w5_saved = existing_summary.get("tasks", {}).get("w5_exchange", {})
            if isinstance(w5_saved, dict):
                for entry in w5_saved.values():
                    if (
                        isinstance(entry, dict)
                        and entry.get("mode") == "flux"
                        and entry.get("best_flux") is not None
                        and float(entry.get("max_transfer_p1") or 0.0) >= DEFAULT_W5_SAVED_FLUX_MIN_P1
                    ):
                        pr = entry.get("pair")
                        if isinstance(pr, list) and len(pr) == 2:
                            saved_w5_fluxes[(int(pr[0]), int(pr[1]))] = float(entry["best_flux"])
            for a_p, b_p in pairs:
                if canonical_pair(a_p, b_p) not in CONFIRMED_COUPLED_PAIRS:
                    extra_banner.append(
                        f"WARNING        : Pair ({a_p},{b_p}) is NOT in CONFIRMED_COUPLED_PAIRS (e.g. (1,3) disproved by cz31_cal)!"
                    )
            g = build_w5_exchange_groups(
                qparams,
                alphas_ghz=alphas_ghz,
                squid_d=squid_d,
                pairs=pairs,
                mode=str(args.w5_mode),
                swap_ns=swap_ns,
                flux_deltas=flux_deltas,
                flux_probe_idle_ns=float(args.w5_flux_idle_ns),
                flux_overrides=overrides,
                saved_fluxes=saved_w5_fluxes,
            )
            all_groups.update(g)
            task_context["w5_exchange"] = {"pairs": pairs, "mode": str(args.w5_mode), "group_keys": list(g.keys())}
            phi_str = ", ".join(
                f"({gv['metadata']['tuned_qubit']}->{gv['metadata']['target_qubit']}):"
                f"phi={gv['metadata']['phi_res_est']:.4f}[{gv['metadata']['flux_source']}]"
                for gv in g.values()
            )
            extra_banner.append(
                f"w5_exchange    : mode={args.w5_mode}, d0={squid_d[0]:.4f}, d3={squid_d[3]:.4f}, {phi_str}"
            )
    except (ValueError, RuntimeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    device = init_device(dev)
    if device is None:
        return 1

    # Compute exact resume split and free pre-run quote across all planned groups
    remaining_specs: list[dict[str, Any]] = []
    total_planned = 0
    skipped_resume = 0
    try:
        for g in all_groups.values():
            total_planned += len(g["specs"])
            existing_pts, rem = get_resume_split(
                g["specs"], out_dir / g["filename"], args.resume, shots=args.shots
            )
            skipped_resume += len(existing_pts)
            remaining_specs.extend(rem)
    except ValueError as exc:
        print(f"Resume error: {exc}", file=sys.stderr)
        return 1

    status_before = device.status()
    pricing = device.pricing()
    quote = quote_specs(device, remaining_specs, args.shots)

    print_quote_banner(
        f"Artifact X-5 High-Fidelity Calibration — {', '.join(tasks)}",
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
        device, args, quote, status_before, f"High-Fidelity Cal ({', '.join(tasks)})"
    )
    if not proceed:
        return exit_code

    # Execute planned sweeps with atomic incremental saves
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
        print(
            f"\n[CONNECTION LOST] {exc}\n"
            f"Partial sweep data saved atomically in {out_dir}. Do NOT blindly retry; "
            f"inspect dev.last_queries() and re-run with --resume.",
            file=sys.stderr,
        )
        return 3
    except RuntimeError as exc:
        print(f"\n[BUDGET GUARD] {exc}", file=sys.stderr)
        return 2
    except QHackError as exc:
        print(f"\n[SERVER ERROR HTTP {exc.status}] {exc.detail}", file=sys.stderr)
        return 1

    # Analyze each completed task and merge non-destructively into summary JSON
    merged_tasks: dict[str, Any] = dict(existing_summary.get("tasks", {}))
    all_qnums: set[int] = set(int(q) for q in existing_summary.get("query_numbers", []))

    if "q0_freq" in tasks:
        res_q0f = analyze_q0_freq(
            res_map["q0_freq_x"],
            res_map["q0_freq_y"],
            qparams[0]["clf"],
            f_drive_ghz=task_context["q0_freq"]["f_drive_ghz"],
            shots=args.shots,
        )
        merged_tasks["q0_freq"] = res_q0f
        all_qnums.update(res_q0f["query_numbers"])
        print("\n=== Task `q0_freq` Results (Isolated Q0 Frequency) ===")
        print(
            f"  f0           = {res_q0f['freq_ghz']:.6f} +/- {res_q0f['freq_err_ghz']*1e6:.1f} kHz "
            f"(df = {res_q0f['df_mhz']:+.3f} +/- {res_q0f['df_err_mhz']:.3f} MHz from {res_q0f['f_drive_ghz']:.6f})"
        )
        print(f"  T2*(Q0)      = {res_q0f['t2_us']:.2f} +/- {res_q0f['t2_err_us']:.2f} us")
        if res_q0f["near_ramsey_nyquist_limit"]:
            print("  [WARNING] |df| > 0.85 * Nyquist — re-center --q0-init-freq!")
        for row in res_q0f["points"]:
            print(
                f"    idle={row['idle_ns']:6.1f} ns: sX={row['s_x']:+.3f} sY={row['s_y']:+.3f} "
                f"vis={row['visibility']:.3f} ph={row['phase_rad']:+.3f}"
            )

    if "q0_amp" in tasks:
        res_q0a = analyze_q0_amp(
            res_map["q0_amp"],
            all_groups["q0_amp"]["specs"],
            qparams[0]["clf"],
            freq_ghz=task_context["q0_amp"]["freq_ghz"],
            init_pi_amp=task_context["q0_amp"]["init_pi_amp"],
        )
        merged_tasks["q0_amp"] = res_q0a
        all_qnums.update(res_q0a["query_numbers"])
        print("\n=== Task `q0_amp` Results (Isolated Q0 Resonant Amplitude) ===")
        print(
            f"  pi_amp(Q0)   = {res_q0a['pi_amp']:.6f} +/- {res_q0a['pi_amp_err']:.6f} "
            f"(pi2_amp = {res_q0a['pi2_amp']:.6f}, contrast = {res_q0a['contrast']:.3f})"
        )
        for row in res_q0a["points"]:
            print(
                f"    {row['pulse_count']}x amp={row['single_pulse_amp']:.4f}: "
                f"P1={row['p1']:.3f} +/- {row['p1_se']:.3f} (hard={row['p1_hard']:.2f})"
            )

    if "q0_flux_cal" in tasks:
        tc_fc = task_context["q0_flux_cal"]
        res_q0fc = analyze_q0_flux_cal(
            res_map["q0_flux_cal_x"],
            res_map["q0_flux_cal_y"],
            qparams[0]["clf"],
            q0_freq_ghz=tc_fc["q0_freq_ghz"],
            alpha0_ghz=alphas_ghz[0],
            phi_probe=tc_fc["phi_probe"],
            idle_ns=tc_fc["idle_ns"],
            prior_d0=tc_fc["prior_d0"],
            qparams=qparams,
        )
        merged_tasks["q0_flux_cal"] = res_q0fc
        all_qnums.update(res_q0fc["query_numbers"])
        print("\n=== Task `q0_flux_cal` Results (Isolated Q0 SQUID d_0 Lock) ===")
        print(
            f"  phi={res_q0fc['phi_probe']:.4f}, idle={res_q0fc['idle_ns']:.1f} ns: "
            f"sX={res_q0fc['s_x']:+.3f}, sY={res_q0fc['s_y']:+.3f}, vis={res_q0fc['visibility']:.3f}"
        )
        print(
            f"  df(Q0)       = {res_q0fc['df_mhz']:+.2f} +/- {res_q0fc['df_err_mhz']:.2f} MHz "
            f"-> f0(phi) = {res_q0fc['f_at_flux_ghz']:.6f} GHz"
        )
        print(f"  Measured d_0 = {res_q0fc['d_0']} +/- {res_q0fc['d_0_err']}")
        if res_q0fc["near_nyquist_edge"]:
            print("  [WARNING] Phase near +/-pi Nyquist edge — verify with a shorter idle_ns!")
        print(f"  Predicted W5 fluxes : {res_q0fc['predicted_w5_fluxes']}")
        print(f"  Predicted |11><->|20> CZ(0,1) flux: {res_q0fc['predicted_phi_11_20_01']}")

    if "q3_flux_cal" in tasks:
        tc_fc3 = task_context["q3_flux_cal"]
        res_q3fc = analyze_q3_flux_cal(
            res_map["q3_flux_cal_x"],
            res_map["q3_flux_cal_y"],
            qparams[3]["clf"],
            q3_freq_ghz=tc_fc3["q3_freq_ghz"],
            alpha3_ghz=alphas_ghz[3],
            phi_probe=tc_fc3["phi_probe"],
            idle_ns=tc_fc3["idle_ns"],
            prior_d3=tc_fc3["prior_d3"],
            q4_freq_ghz=float(qparams[4]["freq_ghz"]),
        )
        merged_tasks["q3_flux_cal"] = res_q3fc
        all_qnums.update(res_q3fc["query_numbers"])
        print("\n=== Task `q3_flux_cal` Results (Isolated Q3 SQUID d_3 Lock) ===")
        print(
            f"  phi={res_q3fc['phi_probe']:.4f}, idle={res_q3fc['idle_ns']:.1f} ns: "
            f"sX={res_q3fc['s_x']:+.3f}, sY={res_q3fc['s_y']:+.3f}, vis={res_q3fc['visibility']:.3f}"
        )
        print(
            f"  df(Q3)       = {res_q3fc['df_mhz']:+.2f} +/- {res_q3fc['df_err_mhz']:.2f} MHz "
            f"-> f3(phi) = {res_q3fc['f_at_flux_ghz']:.6f} GHz"
        )
        print(f"  Measured d_3 = {res_q3fc['d_3']} +/- {res_q3fc['d_3_err']}")
        if res_q3fc["near_nyquist_edge"]:
            print("  [WARNING] Phase near +/-pi Nyquist edge — verify with a shorter idle_ns!")
        print(f"  Predicted W5 flux (3->4) : {res_q3fc['predicted_phi_34']}")

    if "q1_diag" in tasks:
        res_q1 = analyze_q1_diag(
            res_map["q1_ramsey_x"],
            res_map["q1_ramsey_y"],
            res_map["q1_echo"],
            qparams[1]["clf"],
        )
        merged_tasks["q1_diag"] = res_q1
        all_qnums.update(res_q1["query_numbers"])
        print("\n=== Task `q1_diag` Results (Isolated Q1 Ramsey + Echo) ===")
        for row in res_q1["ramsey"]:
            print(
                f"  Ramsey idle={row['idle_ns']:6.1f} ns: vis={row['visibility']:.3f} +/- {row['visibility_se']:.3f}, "
                f"ph={row['phase_rad']:+.3f}"
            )
        ec = res_q1["echo"]
        print(
            f"  Echo   idle={ec['total_idle_ns']:6.1f} ns: c_echo={ec['c_echo']:+.3f} +/- {ec['c_echo_se']:.3f} "
            f"(P1={ec['p1']:.3f})"
        )
        print(
            f"  T2* est      = {res_q1['t2_star_est_us']} us | T2_echo est = {ec['t2_echo_est_us']} us | "
            f"df_Q1 = {res_q1['residual_df_khz']} kHz"
        )
        print(f"  Diagnosis    : {res_q1['diagnosis']}")

    if "cz_jit_cal" in tasks:
        res_cz = analyze_cz_jit_cal(
            res_map["cz_jit_x"],
            res_map["cz_jit_y"],
            qparams,
            used_cz_durations_ns=task_context["cz_jit_cal"]["used_cz_durations_ns"],
            recal_threshold_rad=float(args.cz_recal_threshold),
        )
        res_cz["spoke_pulse_ns"] = task_context["cz_jit_cal"]["spoke_pulse_ns"]
        res_cz["spoke_drags_ns"] = task_context["cz_jit_cal"]["spoke_drags_ns"]
        merged_tasks["cz_jit_cal"] = res_cz
        all_qnums.update(res_cz["query_numbers"])
        print("\n=== Task `cz_jit_cal` Results (In-Context JIT CZ Calibration) ===")
        print(f"  Q0 ctrl diag : {res_cz['q0_control_diagnostics']}")
        for k_s, sp in res_cz["spokes"].items():
            ps = sp["postselected_q0_1"]
            print(
                f"  Spoke Q{k_s} (used {sp['used_cz_duration_ns']} ns): r0={sp['r_ctrl0']:.3f}, r1={sp['r_ctrl1']:.3f}, "
                f"theta_err={sp['theta_err_rad']:+.3f} rad (ps={ps['theta_err_rad']}), "
                f"rec_dur={sp['recommended_cz_duration_ns']} ns, phase2={sp['phase2_comp_rad']:+.4f} rad"
            )

    if "cz31_cal" in tasks:
        res_cz31 = analyze_cz31_cal(
            res_map["cz31_x"],
            res_map["cz31_y"],
            qparams,
            used_cz31_duration_ns=task_context["cz31_cal"]["used_cz31_duration_ns"],
            with_q0=task_context["cz31_cal"]["with_q0"],
            recal_threshold_rad=float(args.cz_recal_threshold),
        )
        res_cz31["spoke_pulse_ns"] = task_context["cz31_cal"]["spoke_pulse_ns"]
        res_cz31["q1_drag_ns"] = task_context["cz31_cal"]["q1_drag_ns"]
        merged_tasks["cz31_cal"] = res_cz31
        all_qnums.update(res_cz31["query_numbers"])
        ps31 = res_cz31["postselected_q3_1"]
        print("\n=== Task `cz31_cal` Results (CZ(3,1) Visibility, Duration & Closing Phase) ===")
        print(f"  Ctrl diag    : {res_cz31['control_diagnostics']}")
        print(
            f"  Q1 vis       : r_ctrl0 = {res_cz31['r_ctrl0']:.3f}, r_ctrl1 = {res_cz31['r_ctrl1']:.3f} "
            f"(post-sel Q3=1: {ps31['r']})"
        )
        print(
            f"  CZ(3,1) phase: theta_31 = {res_cz31['theta_31_rad']:.4f} rad "
            f"(err = {res_cz31['theta_err_rad']:+.4f}, ps = {ps31['theta_err_rad']})"
        )
        print(
            f"  Recommended  : duration = {res_cz31['recommended_cz31_duration_ns']} ns, "
            f"Q1 phase2_comp = {res_cz31['phase2_comp_rad']:+.5f} rad"
        )
        print(f"  Verdict      : {res_cz31['verdict']}")

    if "cz01_revival_cal" in tasks:
        tc_rev = task_context["cz01_revival_cal"]
        res_rev = analyze_cz01_revival_cal(
            res_map["cz01_revival_x"],
            res_map["cz01_revival_y"],
            qparams,
            used_cz01_duration_ns=tc_rev["used_cz01_duration_ns"],
            pad_idle_ns=tc_rev["pad_idle_ns"],
            q1_pulse_ns=tc_rev["q1_pulse_ns"],
            q1_drag_ns=tc_rev["q1_drag_ns"],
            recal_threshold_rad=float(args.cz_recal_threshold),
        )
        merged_tasks["cz01_revival_cal"] = res_rev
        all_qnums.update(res_rev["query_numbers"])
        ps_rev = res_rev["postselected_q0_1"]
        print("\n=== Task `cz01_revival_cal` Results (CZ(0,1) + Q1 Revival Pad) ===")
        print(
            f"  Timing       : CZ(0,1)={res_rev['used_cz01_duration_ns']} ns + idle={res_rev['pad_idle_ns']} ns "
            f"(t_idle={res_rev['total_q1_idle_ns']} ns, t_cc={res_rev['t_center_to_center_ns']} ns)"
        )
        print(f"  Q0 ctrl diag : {res_rev['q0_control_diagnostics']}")
        print(
            f"  Q1 vis       : r_ctrl0 = {res_rev['r_ctrl0']:.3f}, r_ctrl1 = {res_rev['r_ctrl1']:.3f} "
            f"(post-sel Q0=1: {ps_rev['r']})"
        )
        print(
            f"  CZ(0,1) phase: theta_01 = {res_rev['theta_01_rad']:.4f} rad "
            f"(err = {res_rev['theta_err_rad']:+.4f}, ps_err = {ps_rev['theta_err_rad']})"
        )
        print(
            f"  Recommended  : CZ(0,1)={res_rev['recommended_cz01_duration_ns']} ns, "
            f"pad_idle={res_rev['recommended_pad_idle_ns']} ns, Q1 phase2={res_rev['phase2_comp_rad']:+.5f} rad"
        )
        print(f"  Verdict      : {res_rev['verdict']}")

    if "cz01_interleaved_cal" in tasks:
        tc_il = task_context["cz01_interleaved_cal"]
        eff_pad = float(tc_il["interleaved_overhead_ns"]) + float(tc_il["extra_pad_idle_ns"])
        res_il = analyze_cz01_revival_cal(
            res_map["cz01_interleaved_x"],
            res_map["cz01_interleaved_y"],
            qparams,
            used_cz01_duration_ns=tc_il["used_cz01_duration_ns"],
            pad_idle_ns=eff_pad,
            q1_pulse_ns=tc_il["q1_pulse_ns"],
            q1_drag_ns=tc_il["q1_drag_ns"],
            recal_threshold_rad=float(args.cz_recal_threshold),
        )
        res_il["interleaved_overhead_ns"] = round(float(tc_il["interleaved_overhead_ns"]), 3)
        res_il["extra_pad_idle_ns"] = round(float(tc_il["extra_pad_idle_ns"]), 3)
        merged_tasks["cz01_interleaved_cal"] = res_il
        all_qnums.update(res_il["query_numbers"])
        ps_il = res_il["postselected_q0_1"]
        print("\n=== Task `cz01_interleaved_cal` Results (In-Context 795 ns Interleaved Q1 Cal) ===")
        print(
            f"  Timing       : Q2+Q3({res_il['interleaved_overhead_ns']} ns) + CZ(0,1)={res_il['used_cz01_duration_ns']} ns "
            f"+ pad={res_il['extra_pad_idle_ns']} ns -> t_idle={res_il['total_q1_idle_ns']} ns, t_cc={res_il['t_center_to_center_ns']} ns"
        )
        print(f"  Q0 ctrl diag : {res_il['q0_control_diagnostics']}")
        print(
            f"  Q1 vis       : r_ctrl0 = {res_il['r_ctrl0']:.3f}, r_ctrl1 = {res_il['r_ctrl1']:.3f} "
            f"(post-sel Q0=1: {ps_il['r']})"
        )
        print(
            f"  CZ(0,1) phase: theta_01 = {res_il['theta_01_rad']:.4f} rad "
            f"(err = {res_il['theta_err_rad']:+.4f}, ps_err = {ps_il['theta_err_rad']})"
        )
        print(
            f"  Recommended  : CZ(0,1)={res_il['recommended_cz01_duration_ns']} ns, "
            f"Q1 phase2={res_il['phase2_comp_rad']:+.5f} rad (extra_pad={res_il['extra_pad_idle_ns']} ns)"
        )
        print(f"  Verdict      : {res_il['verdict']}")

    if "cz01_cpmg_cal" in tasks:
        tc_cp = task_context["cz01_cpmg_cal"]
        eff_pad = float(tc_cp["cpmg_overhead_ns"]) + float(tc_cp["extra_pad_idle_ns"])
        res_cp = analyze_cz01_revival_cal(
            res_map["cz01_cpmg_x"],
            res_map["cz01_cpmg_y"],
            qparams,
            used_cz01_duration_ns=tc_cp["used_cz01_duration_ns"],
            pad_idle_ns=eff_pad,
            q1_pulse_ns=tc_cp["q1_pulse_ns"],
            q1_drag_ns=tc_cp["q1_drag_ns"],
            recal_threshold_rad=float(args.cz_recal_threshold),
            ctrl_flipped=True,
        )
        res_cp["cpmg_overhead_ns"] = round(float(tc_cp["cpmg_overhead_ns"]), 3)
        res_cp["cnot_duration_ns"] = float(tc_cp["cnot_duration_ns"])
        res_cp["q0_echo_pulse_ns"] = float(tc_cp["q0_echo_pulse_ns"])
        res_cp["extra_pad_idle_ns"] = round(float(tc_cp["extra_pad_idle_ns"]), 3)
        res_cp["q1_phase2_already_flipped"] = True
        merged_tasks["cz01_cpmg_cal"] = res_cp
        all_qnums.update(res_cp["query_numbers"])
        ps_cp = res_cp["postselected_q0_1"]
        print("\n=== Task `cz01_cpmg_cal` Results (In-Context CPMG-2 Q0-Echo GHZ5 v4 Q1 Cal) ===")
        print(
            f"  Timing       : Q2+X_echo2+Q3({res_cp['cpmg_overhead_ns']} ns) + CZ(0,1)={res_cp['used_cz01_duration_ns']} ns "
            f"-> t_idle={res_cp['total_q1_idle_ns']} ns, t_cc={res_cp['t_center_to_center_ns']} ns"
        )
        print(f"  Q0 ctrl diag : {res_cp['q0_control_diagnostics']}")
        print(
            f"  Q1 vis       : r_ctrl0 = {res_cp['r_ctrl0']:.3f}, r_ctrl1 = {res_cp['r_ctrl1']:.3f} "
            f"(post-sel Q0=1: {ps_cp['r']})"
        )
        print(
            f"  CZ(0,1) phase: theta_01 = {res_cp['theta_01_rad']:.4f} rad "
            f"(err = {res_cp['theta_err_rad']:+.4f}, ps_err = {ps_cp['theta_err_rad']})"
        )
        print(
            f"  Recommended  : CZ(0,1)={res_cp['recommended_cz01_duration_ns']} ns, "
            f"Q1 phase2={res_cp['phase2_comp_rad']:+.5f} rad (already flipped!)"
        )
        print(f"  Verdict      : {res_cp['verdict']}")

    if "flux_cz01_cal" in tasks:
        tc_fcz = task_context["flux_cz01_cal"]
        fcz_prev = dict(merged_tasks.get("flux_cz01_cal", {}))
        if tc_fcz["mode"] == "dip":
            res_dip = analyze_flux_cz01_dip(
                res_map["flux_cz01_dip"],
                qparams,
                idle_ns=tc_fcz["dip_idle_ns"],
            )
            fcz_prev["dip"] = res_dip
            all_qnums.update(res_dip["query_numbers"])
            print("\n=== Task `flux_cz01_cal` Results (|11> -> |20> Dip Scan) ===")
            print(f"  Best flux    = {res_dip['best_flux']:.5f} (min P1(Q1) = {res_dip['min_p1_q1']:.3f}, depth = {res_dip['dip_depth']:.3f})")
            for row in res_dip["rows"]:
                print(f"    phi={row['phi']:.5f}: P1(Q0)={row['p1_q0']:.3f}, P1(Q1)={row['p1_q1']:.3f} (hard={row['p1_q1_hard']:.2f})")
            print(f"  Verdict      : {res_dip['verdict']}")
        else:
            res_ph = analyze_flux_cz01_phase(
                res_map["flux_cz01_phase_x"],
                res_map["flux_cz01_phase_y"],
                qparams,
                phi_cz=tc_fcz["phi_cz"],
                used_idle_ns=tc_fcz["phase_idle_ns"],
                q1_pulse_ns=tc_fcz["q1_pulse_ns"],
                q1_drag_ns=tc_fcz["q1_drag_ns"],
            )
            fcz_prev["phase"] = res_ph
            all_qnums.update(res_ph["query_numbers"])
            ps_fcz = res_ph["postselected_q0_1"]
            print("\n=== Task `flux_cz01_cal` Results (|11><->|20> Flux-CZ Phase & Visibility) ===")
            print(f"  Q0 ctrl diag : {res_ph['q0_control_diagnostics']}")
            print(f"  Q1 vis       : r_ctrl0 = {res_ph['r_ctrl0']:.3f}, r_ctrl1 = {res_ph['r_ctrl1']:.3f} (ps = {ps_fcz['r']})")
            print(f"  Phase theta  : {res_ph['theta_01_rad']:.4f} rad (err = {res_ph['theta_err_rad']:+.4f}, ps_err = {ps_fcz['theta_err_rad']})")
            print(f"  Q1 phase2    : {res_ph['phase2_comp_rad']:+.5f} rad")
            print(f"  Verdict      : {res_ph['verdict']}")
        merged_tasks["flux_cz01_cal"] = fcz_prev

    if "flux_xtalk" in tasks:
        res_fx = analyze_flux_xtalk(
            res_map["flux_xtalk_x"],
            res_map["flux_xtalk_y"],
            qparams[0]["clf"],
            flux_qubit=task_context["flux_xtalk"]["flux_qubit"],
            flux_val=task_context["flux_xtalk"]["flux_val"],
            idle_ns=task_context["flux_xtalk"]["idle_ns"],
        )
        merged_tasks["flux_xtalk"] = res_fx
        all_qnums.update(res_fx["query_numbers"])
        print("\n=== Task `flux_xtalk` Results (Matched-Idle Q3->Q0 Flux Crosstalk) ===")
        print(
            f"  df(Q{res_fx['flux_qubit']}->Q0) = {res_fx['df_mhz']:+.3f} +/- {res_fx['df_err_mhz']:.3f} MHz "
            f"(dtheta={res_fx['dtheta_rad']:+.4f} rad, Z={res_fx['z_score']:.2f}, sig3={res_fx['significant_3sigma']})"
        )

    if "w5_exchange" in tasks:
        w5_prev = dict(merged_tasks.get("w5_exchange", {}))
        for gkey in task_context["w5_exchange"]["group_keys"]:
            meta = all_groups[gkey]["metadata"]
            res_pair = analyze_w5_exchange_group(res_map[gkey], meta, qparams)
            w5_prev[gkey] = res_pair
            all_qnums.update(res_pair["query_numbers"])
            hi, lo = res_pair["pair"]
            if res_pair["mode"] == "time":
                fit = res_pair["fit"]
                print(
                    f"\n=== Task `w5_exchange` Q{hi}->Q{lo} (time, phi={res_pair['phi_res_est']}) ===\n"
                    f"  g = {fit['g_mhz']:.3f} MHz, T_iSWAP = {fit['t_iswap_ns']} ns, "
                    f"A = {fit['amplitude']:.3f}, rmse = {fit['rmse']:.4f}"
                )
            else:
                imp_d = res_pair.get("implied_d_hi")
                imp_s = f", implied d_{hi} = {imp_d:.4f}" if imp_d is not None else ""
                print(
                    f"\n=== Task `w5_exchange` Q{hi}->Q{lo} (flux scan) ===\n"
                    f"  best_flux = {res_pair['best_flux']}, max_P1(Q{lo}) = {res_pair['max_transfer_p1']:.3f}{imp_s}"
                )
            for row in res_pair["rows"]:
                print(
                    f"    x={row['x']:7.3f}: P1(Q{hi})={row[f'p1_q{hi}']:.3f}, "
                    f"P1(Q{lo})={row[f'p1_q{lo}']:.3f}, sum={row['p1_sum']:.3f}"
                )
        merged_tasks["w5_exchange"] = w5_prev

    summary_payload: dict[str, Any] = {
        "suite": "high_fidelity_cal",
        "timestamp_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        "completed_tasks": sorted(merged_tasks.keys()),
        "last_run_tasks": list(tasks),
        "last_run_spent_q": round(float(spent), 4),
        "shots": int(args.shots),
        "query_numbers": sorted(all_qnums),
        "sources": sources,
        "tasks": merged_tasks,
    }
    summary_path = out_dir / DEFAULT_CAL_SUMMARY_NAME
    save_json_atomic(summary_path, sanitize_for_json(summary_payload))

    status_after = device.status()
    print(
        f"\nSaved summary  : {summary_path}\n"
        f"Spent this run : {spent:.4f} Q | Total Q = {float(status_after['query_cost_total']):.4f} "
        f"| Efficiency = {float(status_after['efficiency']) * 100:.2f}%"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
