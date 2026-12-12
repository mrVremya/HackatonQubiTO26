"""Shared environment, calibration-loading, quoting, and budget-guarded sweep helpers for Phase 2.

Uses ONLY Python standard library + NumPy (+ optional python-dotenv / certifi).
NEVER calls dev.submit_task(), dev.submit_discovery(), or dev.calibration().
"""

from __future__ import annotations

import argparse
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

from phase1.analysis import classify_iq
from phase1.storage import load_sweep, make_sweep_point, save_sweep
from qhack_client import Device

ALL_QUBITS: list[int] = [0, 1, 2, 3, 4]
PULSE_NS: float = 40.0
AMP_MIN: float = 0.005
AMP_MAX: float = 1.0

DEFAULT_SUMMARY = Path("results/phase1/run_01/phase1_summary.json")
DEFAULT_ZZ_SUMMARY = Path("results/phase1/run_01/q0_q3_zz/q0_q3_zz_summary.json")
DEFAULT_Q3_RECAL = Path("results/phase2/run_01/step2_q3_recal/q3_recal_summary.json")
DEFAULT_PHASE1_T1 = Path("results/phase1/run_01/step6_t1/t1_decay.json")


def setup_env() -> None:
    """Ensure repo root is on sys.path, load .env if present, and configure SSL_CERT_FILE."""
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


def resolve_path(path: str | Path) -> Path:
    """Resolve a path relative to REPO_ROOT if it is not already absolute."""
    p = Path(path)
    return p if p.is_absolute() else (REPO_ROOT / p)


def load_json(path: str | Path) -> dict[str, Any]:
    """Load a JSON file from disk."""
    with Path(path).open("r", encoding="utf-8") as fh:
        return json.load(fh)


def clamp_amp(amp: float) -> float:
    """Clamp a pulse amplitude strictly to the hardware-safe range [0.005, 1.0]."""
    val = float(amp)
    if not math.isfinite(val):
        raise ValueError(f"Non-finite amplitude: {amp!r}")
    return float(min(max(val, AMP_MIN), AMP_MAX))


def load_calibrated_params(
    summary_path: str | Path,
    zz_summary_path: str | Path | None = None,
    q3_recal_path: str | Path | None = None,
) -> tuple[dict[int, dict[str, Any]], dict[str, Any]]:
    """Load calibrated single-qubit gate & readout parameters for all 5 qubits.

    Reads `freq_ghz`, `pi_amp`, `pi2_amp`, and `clf` (`iq_classifier`) from `summary_path`.
    Automatically applies:
      1. Q3's true |0>_0 frequency from `zz_summary_path` (`fit_q0_0["freq_ghz"]`) if present.
      2. Q3's recalibrated `pi_amp` and `pi2_amp` from `q3_recal_path` if present.
    Clamps all pulse amplitudes strictly to `[0.005, 1.0]`.

    Returns `(params_by_qubit, sources_meta)`.
    """
    sum_p = resolve_path(summary_path)
    if not sum_p.exists():
        raise FileNotFoundError(f"Summary file not found: {sum_p}")
    summary = load_json(sum_p)

    zz_override: dict[str, Any] | None = None
    zz_used = False
    if zz_summary_path is not None:
        zz_p = resolve_path(zz_summary_path)
        if zz_p.exists():
            zz_override = load_json(zz_p)

    q3_override: dict[str, Any] | None = None
    q3_recal_used = False
    if q3_recal_path is not None:
        q3_p = resolve_path(q3_recal_path)
        if q3_p.exists():
            q3_override = load_json(q3_p)

    params: dict[int, dict[str, Any]] = {}
    for q in ALL_QUBITS:
        qd = summary["qubits"][str(q)]
        freq = float(qd["freq_ghz"])
        pi_amp = clamp_amp(float(qd["pi_amp"]))
        pi2_amp = clamp_amp(float(qd["pi2_amp"]))

        if q == 3 and zz_override and isinstance(zz_override.get("fit_q0_0"), dict):
            if "freq_ghz" in zz_override["fit_q0_0"]:
                freq = float(zz_override["fit_q0_0"]["freq_ghz"])
                zz_used = True

        if q == 3 and q3_override:
            fit_block = q3_override.get("fit") if isinstance(q3_override.get("fit"), dict) else {}
            if "pi_amp" in q3_override:
                pi_amp = clamp_amp(float(q3_override["pi_amp"]))
                q3_recal_used = True
            elif "pi_amp" in fit_block:
                pi_amp = clamp_amp(float(fit_block["pi_amp"]))
                q3_recal_used = True
            if "pi2_amp" in q3_override:
                pi2_amp = clamp_amp(float(q3_override["pi2_amp"]))
            elif "pi2_amp" in fit_block:
                pi2_amp = clamp_amp(float(fit_block["pi2_amp"]))
            elif q3_recal_used:
                pi2_amp = clamp_amp(0.5 * pi_amp)

        params[q] = {
            "freq_ghz": freq,
            "pi_amp": pi_amp,
            "pi2_amp": pi2_amp,
            "clf": qd["iq_classifier"],
        }

    sources = {
        "summary_path": str(sum_p),
        "q3_freq_source": str(resolve_path(zz_summary_path)) if zz_used and zz_summary_path else "phase1_summary.json",
        "q3_amp_source": str(resolve_path(q3_recal_path)) if q3_recal_used and q3_recal_path else "phase1_summary.json",
        "q3_zz_override_applied": zz_used,
        "q3_recal_override_applied": q3_recal_used,
    }
    return params, sources


def add_common_args(
    ap: argparse.ArgumentParser,
    *,
    default_output_dir: Path,
    default_max_q: float,
    default_shots: int = 100,
) -> argparse.ArgumentParser:
    """Register standard Phase 2 CLI flags on an ArgumentParser."""
    ap.add_argument(
        "--summary",
        type=Path,
        default=DEFAULT_SUMMARY,
        help=f"Path to Phase 1 summary JSON (default: {DEFAULT_SUMMARY}).",
    )
    ap.add_argument(
        "--zz-summary",
        type=Path,
        default=DEFAULT_ZZ_SUMMARY,
        help=f"Optional (Q0,Q3) ZZ summary JSON for exact Q3 frequency (default: {DEFAULT_ZZ_SUMMARY}).",
    )
    ap.add_argument(
        "--q3-recal",
        type=Path,
        default=DEFAULT_Q3_RECAL,
        help=f"Optional Q3 recalibration summary JSON for exact Q3 pi/pi2 amps (default: {DEFAULT_Q3_RECAL}).",
    )
    ap.add_argument(
        "--output-dir",
        type=Path,
        default=default_output_dir,
        help=f"Output directory for sweeps and summary JSON (default: {default_output_dir}).",
    )
    ap.add_argument(
        "--shots",
        type=int,
        default=default_shots,
        help=f"Shots per query in [100, 2000] (default: {default_shots}).",
    )
    ap.add_argument(
        "--max-q",
        type=float,
        default=default_max_q,
        help=f"Hard Q budget guard for this run (default: {default_max_q}).",
    )
    ap.add_argument(
        "--dry-run",
        "--dry",
        dest="dry_run",
        action="store_true",
        help="Quote all planned queries via free endpoints only (0 Q spent).",
    )
    ap.add_argument(
        "--yes",
        "-y",
        action="store_true",
        help="Skip interactive [y/N] confirmation prompt.",
    )
    ap.add_argument(
        "--resume",
        action="store_true",
        help="Skip already-saved sweep points in --output-dir without re-spending Q.",
    )
    return ap


def validate_shots(shots: int) -> bool:
    """Validate shots is within the Phase 2 policy range [100, 2000]."""
    if shots < 100 or shots > 2000:
        print("Error: --shots must be in [100, 2000].", file=sys.stderr)
        return False
    return True


def init_device(dev: Device | None = None) -> Device | None:
    """Return injected device (for tests) or instantiate qhack_client.Device() from env."""
    if dev is not None:
        return dev
    setup_env()
    if not os.environ.get("QHACK_URL") or not os.environ.get("QHACK_API_KEY"):
        print("Error: set QHACK_URL and QHACK_API_KEY (or configure .env) first.", file=sys.stderr)
        return None
    return Device()


def get_resume_split(
    specs: Sequence[dict[str, Any]],
    sweep_path: Path,
    resume: bool,
    *,
    shots: int | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return `(existing_raw_points, remaining_specs)` for incremental `--resume`.

    Validates that every already-saved point matches the planned sweep axis value
    (`ValueError` on mismatch or extra points) and warns if saved shot counts differ
    from the requested `shots`.
    """
    if not resume or not sweep_path.exists():
        return [], list(specs)
    loaded = load_sweep(sweep_path)
    existing = list(loaded["raw_points"])
    axis_vals = list(loaded["axis_values"])
    if len(existing) > len(specs):
        raise ValueError(
            f"Resume mismatch in {sweep_path}: saved {len(existing)} points > planned {len(specs)} specs"
        )

    warned_shots = False
    for k, pt in enumerate(existing):
        saved_x = float(pt.get("x", axis_vals[k] if k < len(axis_vals) else k))
        planned_x = float(specs[k]["x"])
        if not math.isclose(saved_x, planned_x, rel_tol=1e-6, abs_tol=1e-9):
            raise ValueError(
                f"Resume axis mismatch in {sweep_path} at index {k}: "
                f"saved x={saved_x} != planned x={planned_x}"
            )
        if shots is not None and not warned_shots:
            i_block = pt.get("result", {}).get("i", [])
            if i_block and isinstance(i_block[0], list):
                saved_shots = len(i_block[0])
                if saved_shots != int(shots):
                    print(
                        f"[RESUME WARNING] {sweep_path.name}: saved point {k} has {saved_shots} shots "
                        f"vs requested --shots={int(shots)}.",
                        file=sys.stderr,
                    )
                    warned_shots = True

    n_done = len(existing)
    return existing, list(specs)[n_done:]


def quote_specs(
    dev: Device,
    specs: Sequence[dict[str, Any]],
    shots: int,
) -> dict[str, Any]:
    """Quote total Q cost and simulation time for a list of experiment specs (100% free)."""
    total_q = 0.0
    total_s: float | None = 0.0
    max_s = 0.0
    per_query_q: list[float] = []

    for sp in specs:
        c = float(dev.quote(sp["ops"], measure=sp["measure"], shots=int(shots)))
        sec = dev.quote_time(sp["ops"], measure=sp["measure"], shots=int(shots))
        total_q += c
        per_query_q.append(c)
        if sec is None:
            total_s = None
        else:
            sf = float(sec)
            max_s = max(max_s, sf)
            if total_s is not None:
                total_s += sf

    return {
        "n_queries": len(specs),
        "total_q": total_q,
        "total_seconds": total_s,
        "max_single_seconds": max_s,
        "per_query_q": per_query_q,
    }


def print_quote_banner(
    title: str,
    quote: dict[str, Any],
    status_before: dict[str, Any],
    pricing: dict[str, Any],
    *,
    shots: int,
    output_dir: Path,
    total_planned_queries: int | None = None,
    skipped_resume_queries: int = 0,
    extra_lines: Sequence[str] | None = None,
) -> None:
    """Print a standardized pre-run quote, efficiency impact, and safety banner."""
    q_before = float(status_before["query_cost_total"])
    q0_const = float(pricing.get("Q0", pricing.get("q0", 600.0)))
    q_proj = q_before + float(quote["total_q"])
    eff_now = 1.0 / (1.0 + q_before / q0_const)
    eff_proj = 1.0 / (1.0 + q_proj / q0_const)
    time_str = f"{quote['total_seconds']:.2f} s" if quote["total_seconds"] is not None else "N/A"
    max_s = float(quote["max_single_seconds"])

    print("=" * 78)
    print(title)
    print("=" * 78)
    if extra_lines:
        for line in extra_lines:
            print(line)
    if skipped_resume_queries > 0 and total_planned_queries is not None:
        print(
            f"Queries        : {quote['n_queries']} remaining of {total_planned_queries} "
            f"({skipped_resume_queries} already saved via --resume), shots = {shots}"
        )
    else:
        print(f"Queries        : {quote['n_queries']}, shots = {shots}")
    print(f"Estimated cost : {quote['total_q']:.4f} Q  (Q: {q_before:.4f} -> {q_proj:.4f})")
    print(f"Efficiency     : {eff_now * 100:.4f}% -> {eff_proj * 100:.4f}%")
    print(f"Est. sim time  : {time_str}  (max single query: {max_s:.2f} s < 120 s)")
    print(f"Output dir     : {output_dir}")
    print("=" * 78)


def confirm_or_abort(
    dev: Device,
    args: argparse.Namespace,
    quote: dict[str, Any],
    status_before: dict[str, Any],
    prompt_label: str,
) -> tuple[bool, int]:
    """Handle `--dry-run`, budget/cap/120s safety checks, and interactive `[y/N]` prompt.

    Returns `(should_proceed, exit_code_if_stopping)`.
    """
    q_before = float(status_before["query_cost_total"])
    cap = float(status_before.get("query_cost_cap", 5000.0))
    total_q = float(quote["total_q"])
    q_proj = q_before + total_q

    exceeds_limits = (
        total_q > float(args.max_q) + 1e-9
        or q_proj > cap
        or float(quote["max_single_seconds"]) >= 120.0
    )

    if args.dry_run:
        if exceeds_limits:
            print(
                "[DRY-RUN WARNING] Plan exceeds --max-q, server cap, or 120 s simulation limit "
                f"(planned={total_q:.4f} Q, max-q={float(args.max_q):.4f} Q, "
                f"projected_Q={q_proj:.4f}/{cap:.1f}, max_sim={float(quote['max_single_seconds']):.2f} s) "
                "— a live run with these flags will abort."
            )
        q_after = float(dev.status()["query_cost_total"])
        print(
            f"Dry-run check  : Q before = {q_before:.4f} | Q after = {q_after:.4f} | "
            f"delta Q = {q_after - q_before:.4f} (FREE OK)"
        )
        return False, 0

    if exceeds_limits:
        print(
            "Aborting: plan exceeds --max-q, server cap, or 120 s simulation limit "
            f"(planned={total_q:.4f} Q, max-q={float(args.max_q):.4f} Q, "
            f"max_sim={float(quote['max_single_seconds']):.2f} s).",
            file=sys.stderr,
        )
        return False, 2

    if quote["n_queries"] == 0:
        print("All planned sweep points already exist (--resume): 0 Q needed, proceeding to analysis.")
        return True, 0

    if not args.yes:
        try:
            ans = input(
                f"Proceed with {prompt_label} ({quote['n_queries']} queries, {total_q:.4f} Q)? [y/N] "
            ).strip().lower()
        except EOFError:
            ans = ""
        if ans not in ("y", "yes"):
            print("Aborted — nothing spent.")
            return False, 0

    return True, 0


def run_sweep_specs(
    dev: Device,
    specs: Sequence[dict[str, Any]],
    *,
    sweep_path: Path,
    axis_name: str,
    axis_values: Sequence[float],
    shots: int,
    max_q: float,
    spent_so_far: float,
    resume: bool = False,
    metadata: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], float]:
    """Execute a sweep with pre-query quote guard, atomic incremental saving, and `--resume`.

    Does NOT catch `ConnectionLost` (caller must abort cleanly without retrying).
    """
    pts, remaining = get_resume_split(specs, sweep_path, resume, shots=shots)
    spent = float(spent_so_far)

    if remaining:
        sweep_path.parent.mkdir(parents=True, exist_ok=True)
    for sp in remaining:
        c = float(dev.quote(sp["ops"], measure=sp["measure"], shots=int(shots)))
        if spent + c > float(max_q) + 1e-9:
            raise RuntimeError(
                f"Budget guard reached before running query ({spent + c:.4f} > {float(max_q):.4f} Q)"
            )
        res = dev.run(sp["ops"], measure=sp["measure"], shots=int(shots))
        spent += float(res.cost if res.cost is not None else c)
        pts.append(
            make_sweep_point(
                float(sp["x"]),
                res,
                sp["ops"],
                point_meta=sp.get("point_meta"),
            )
        )
        save_sweep(
            sweep_path,
            axis_name,
            axis_values,
            pts,
            metadata=metadata,
        )

    return pts, spent


def pt_iq(pt: dict[str, Any], q: int) -> np.ndarray:
    """Extract complex IQ array `I + 1j*Q` for qubit `q` from a saved sweep point dict."""
    res_block = pt["result"]
    idx = res_block["qubits"].index(int(q))
    return np.asarray(res_block["i"][idx], dtype=float) + 1j * np.asarray(
        res_block["q"][idx], dtype=float
    )


def pt_classify(pt: dict[str, Any], q: int, clf: dict[str, Any]) -> dict[str, Any]:
    """Classify IQ shots for qubit `q` in a saved sweep point dict."""
    return classify_iq(pt_iq(pt, q), clf)


def collect_query_numbers(*point_lists: Sequence[dict[str, Any]]) -> list[int]:
    """Collect sorted unique non-None integer query numbers across sweep point lists."""
    qnums: set[int] = set()
    for pts in point_lists:
        for pt in pts:
            qn = pt.get("query_number")
            if qn is not None:
                qnums.add(int(qn))
    return sorted(qnums)
