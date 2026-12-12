#!/usr/bin/env python3
"""Phase 1 Core Single-Qubit Calibration CLI for Artifact X-5 (The Alien Quantum Chip).

Orchestrates the per-step modules in `phase1/steps/` and writes per-step outputs under
`results/phase1/run_YYYYMMDD_HHMMSS/` (or `--output-dir`):
  Step 0: `phase1/steps/step0_recon.py`        -> `step0_recon/device_info.json`
  Step 1: `phase1/steps/step1_ground.py`       -> `step1_ground/ground_baseline.json`
  Step 2: `phase1/steps/step2_rabi_coarse.py`  -> `step2_rabi_coarse/rabi_coarse.json`
                                                  (+ `freq_search_q<k>.json`, `rabi_reprobe.json` if 2b triggers)
  Step 3: `phase1/steps/step3_excited.py`      -> `step3_excited/excited_baseline.json`
  Step 4: `phase1/steps/step4_ramsey.py`       -> `step4_ramsey/ramsey_x.json`, `ramsey_y.json`
  Step 5: `phase1/steps/step5_rabi_refined.py` -> `step5_rabi_refined/rabi_refined.json`
  Step 6: `phase1/steps/step6_t1.py`           -> `step6_t1/t1_decay.json`
  Summary                                      -> `phase1_summary.json`

Run `--dry-run` (or `--dry`) first (100% free, 0 Q) to inspect exact server quotes and sim times.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import os
import sys
from pathlib import Path
from typing import Any, Sequence

# Allow running directly as `python phase1/run_phase1.py` or `python -m phase1.run_phase1`
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# Optionally load .env from repo root (never log or expose secrets)
try:
    from dotenv import load_dotenv

    load_dotenv(REPO_ROOT / ".env")
except ImportError:
    pass

# Ensure macOS Python trusts HTTPS certificates when run standalone
if not os.environ.get("SSL_CERT_FILE"):
    try:
        import certifi

        os.environ["SSL_CERT_FILE"] = certifi.where()
    except ImportError:
        pass

from qhack_client import ConnectionLost, Device, QHackError  # noqa: E402

from phase1.context import (  # noqa: E402
    ALL_STEPS,
    DEFAULT_PULSE_NS,
    MAX_SIM_SECONDS_LIMIT,
    SWEEP_SHOTS,
    BudgetExceededError,
    Phase1Context,
    efficiency_from_q,
    extract_q0,
    extract_qubits_and_approx_freqs,
)
from phase1.steps import STEP_MODULES, step2_rabi_coarse  # noqa: E402


# ---------------------------------------------------------------------------
# Free Dry-Run Quote Planner & Report Formatting
# ---------------------------------------------------------------------------


def _quote_experiment_free(
    dev: Any,
    ops: list[dict[str, Any]],
    measure: list[int],
    shots: int,
) -> tuple[float, float | None]:
    """Call free dev.quote and dev.quote_time, gracefully handling quote_time -> None."""
    cost = float(dev.quote(ops, measure=measure, shots=shots))
    sec_raw = dev.quote_time(ops, measure=measure, shots=shots)
    seconds = float(sec_raw) if sec_raw is not None else None
    return cost, seconds


def build_step_quote_plan(
    dev: Any,
    info: dict[str, Any],
    steps: Sequence[int],
    *,
    pulse_ns: float = DEFAULT_PULSE_NS,
    resume_dir: Path | None = None,
) -> dict[str, Any]:
    """Compute exact server quotes & simulation times for every selected step (100% FREE)."""
    qubits, _ = extract_qubits_and_approx_freqs(info)
    n_qubits = len(qubits)

    step_rows: list[dict[str, Any]] = []
    max_single_sec: float | None = None
    any_time_available = False

    for s_id in sorted(set(steps)):
        mod = STEP_MODULES[s_id]
        spec = mod.build_dry_run_specs(info, pulse_ns=pulse_ns, resume_dir=resume_dir)
        if spec.get("is_free_step"):
            step_rows.append(
                {
                    "step": spec["step"],
                    "name": spec["name"],
                    "label": spec["label"],
                    "queries": 0,
                    "skipped_queries": int(spec["skipped_queries"]),
                    "shots": 0,
                    "cost_q": 0.0,
                    "sim_seconds": 0.0,
                    "max_query_seconds": 0.0,
                    "files": list(spec["files"]),
                }
            )
            continue

        total_cost = 0.0
        total_sec = 0.0
        has_sec = False
        step_max_sec: float | None = None
        for ops in spec["ops_list"]:
            c, s = _quote_experiment_free(dev, ops, spec["measure"], int(spec["shots"]))
            total_cost += c
            if s is not None:
                has_sec = True
                any_time_available = True
                total_sec += s
                step_max_sec = s if step_max_sec is None else max(step_max_sec, s)
                max_single_sec = s if max_single_sec is None else max(max_single_sec, s)

        step_rows.append(
            {
                "step": spec["step"],
                "name": spec["name"],
                "label": spec["label"],
                "queries": len(spec["ops_list"]),
                "skipped_queries": int(spec["skipped_queries"]),
                "shots": int(spec["shots"]),
                "cost_q": total_cost,
                "sim_seconds": total_sec if has_sec else None,
                "max_query_seconds": step_max_sec,
                "files": list(spec["files"]),
            }
        )

    # Quote representative conditional Step 2b (per flat qubit: 11 freq points + 4-pt Rabi reprobe)
    s2_spec = step2_rabi_coarse.build_dry_run_specs(info, pulse_ns=pulse_ns, resume_dir=resume_dir)
    c_2b_pt, s_2b_pt = _quote_experiment_free(dev, s2_spec["step2b_sample_ops"], qubits, SWEEP_SHOTS)
    c_2b_reprobe_5q, s_2b_reprobe_5q = _quote_experiment_free(
        dev, s2_spec["step2b_reprobe_5q_sample_ops"], qubits, SWEEP_SHOTS
    )
    n_freq = int(s2_spec["step2b_n_freq_points"])
    n_reprobe = int(s2_spec["step2b_n_reprobe_points"])
    step2b_per_qubit_cost = c_2b_pt * n_freq
    step2b_reprobe_cost = c_2b_pt * n_reprobe
    step2b_reprobe_5q_cost = c_2b_reprobe_5q * n_reprobe
    step2b_per_qubit_sec = (s_2b_pt * n_freq) if s_2b_pt is not None else None
    step2b_reprobe_sec = (s_2b_pt * n_reprobe) if s_2b_pt is not None else None
    step2b_reprobe_5q_sec = (s_2b_reprobe_5q * n_reprobe) if s_2b_reprobe_5q is not None else None

    total_queries = sum(int(r["queries"]) for r in step_rows)
    total_cost_q = sum(float(r["cost_q"]) for r in step_rows)
    total_sim_sec = (
        sum(float(r["sim_seconds"] or 0.0) for r in step_rows) if any_time_available else None
    )

    return {
        "rows": step_rows,
        "total_queries": total_queries,
        "total_cost_q": total_cost_q,
        "total_sim_seconds": total_sim_sec,
        "max_single_query_seconds": max_single_sec,
        "step2b_per_qubit_cost_q": step2b_per_qubit_cost,
        "step2b_per_qubit_seconds": step2b_per_qubit_sec,
        "step2b_reprobe_cost_q": step2b_reprobe_cost,
        "step2b_reprobe_seconds": step2b_reprobe_sec,
        "step2b_reprobe_5q_cost_q": step2b_reprobe_5q_cost,
        "step2b_reprobe_5q_seconds": step2b_reprobe_5q_sec,
        "step2b_worst_case_5q_cost_q": step2b_per_qubit_cost * n_qubits + step2b_reprobe_5q_cost,
        "n_qubits": n_qubits,
    }


def format_dry_run_report(
    plan: dict[str, Any],
    status_before: dict[str, Any],
    pricing: dict[str, Any],
    output_dir: Path,
    max_q: float,
    *,
    status_after: dict[str, Any] | None = None,
) -> str:
    """Format a human-readable Phase 1 dry-run quote & safety verification table."""
    q0 = extract_q0(pricing)
    cur_q = float(status_before.get("query_cost_total", 0.0))
    cap_q = status_before.get("query_cost_cap")
    proj_q = cur_q + float(plan["total_cost_q"])
    cur_eff = efficiency_from_q(cur_q, q0)
    proj_eff = efficiency_from_q(proj_q, q0)

    def _fmt_sec(val: float | None) -> str:
        return "N/A" if val is None else f"{val:6.2f} s"

    lines = [
        "=" * 84,
        "Phase 1 Core Single-Qubit Calibration — Quote & Safety Plan",
        "=" * 84,
        f"{'Step':<5} {'Description':<29} {'Queries':>7} {'Shots':>6} {'Cost (Q)':>10} {'Sim Time':>10}",
        "-" * 84,
    ]
    for r in plan["rows"]:
        q_str = str(r["queries"])
        if r["skipped_queries"]:
            q_str = f"{r['queries']}(-{r['skipped_queries']})"
        lines.append(
            f"{r['step']:<5} {r['label']:<29} {q_str:>7} {r['shots']:>6} "
            f"{r['cost_q']:>10.4f} {_fmt_sec(r['sim_seconds']):>10}"
        )
    lines.append("-" * 84)
    lines.append(
        f"{'TOTAL':<5} {'Nominal Phase 1 (excl. 2b)':<29} {plan['total_queries']:>7} {'':>6} "
        f"{plan['total_cost_q']:>10.4f} {_fmt_sec(plan['total_sim_seconds']):>10}"
    )
    lines.append("=" * 84)

    lines.append(
        f"Team Q cost       : {cur_q:.4f} Q -> {proj_q:.4f} Q  "
        f"(delta = +{plan['total_cost_q']:.4f} Q, Q0 = {q0:.0f})"
    )
    lines.append(f"Efficiency        : {cur_eff:.4%} -> {proj_eff:.4%}")

    budget_ok = plan["total_cost_q"] <= max_q + 1e-9
    lines.append(
        f"Run --max-q guard : {'PASS' if budget_ok else 'EXCEEDS'} "
        f"({plan['total_cost_q']:.4f} Q vs limit {max_q:.2f} Q)"
    )

    if cap_q is not None:
        cap_ok = proj_q < float(cap_q)
        lines.append(
            f"Server safety cap : {'PASS' if cap_ok else 'EXCEEDS'} "
            f"({proj_q:.4f} Q vs cap {float(cap_q):.1f} Q)"
        )

    max_s = plan["max_single_query_seconds"]
    if max_s is None:
        lines.append(
            f"Max query sim time: N/A (server did not return 'seconds'; limit < {MAX_SIM_SECONDS_LIMIT:.0f} s)"
        )
    else:
        sim_ok = max_s < MAX_SIM_SECONDS_LIMIT
        lines.append(
            f"Max query sim time: {'PASS' if sim_ok else 'EXCEEDS'} "
            f"({max_s:.2f} s < {MAX_SIM_SECONDS_LIMIT:.0f} s limit)"
        )

    s2b_q = plan["step2b_per_qubit_cost_q"]
    s2b_rep = plan["step2b_reprobe_cost_q"]
    s2b_5q = plan["step2b_worst_case_5q_cost_q"]
    s2b_s = _fmt_sec(plan["step2b_per_qubit_seconds"]).strip()
    lines.append(
        f"Conditional Step 2b: +{s2b_q:.4f} Q ({s2b_s}) per flat qubit (11 freqs)"
        f" + {s2b_rep:.4f} Q reprobe if triggered; worst-case all {plan['n_qubits']}q = +{s2b_5q:.4f} Q"
    )

    planned_files = [f for r in plan["rows"] for f in r["files"]] + ["phase1_summary.json"]
    lines.append(f"Output directory  : {output_dir}")
    lines.append("Planned files     :")
    for rel_f in planned_files:
        lines.append(f"  - {rel_f}")

    if status_after is not None:
        after_q = float(status_after.get("query_cost_total", cur_q))
        delta_q = after_q - cur_q
        lines.append(
            f"Dry-run check     : Q before = {cur_q:.4f} | Q after = {after_q:.4f} "
            f"| delta Q = {delta_q:.4f} ({'FREE OK' if abs(delta_q) < 1e-9 else 'UNEXPECTED CHARGE!'})"
        )
    lines.append("=" * 84)
    return "\n".join(lines)


def run_dry_run(
    dev: Any,
    steps: Sequence[int],
    output_dir: Path,
    max_q: float,
    *,
    pulse_ns: float = DEFAULT_PULSE_NS,
    resume_dir: Path | None = None,
) -> dict[str, Any]:
    """Execute 100% free dry-run: quote all steps, print report, and verify delta Q == 0."""
    status_before = dev.status()
    info = dev.info()
    pricing = dev.pricing()
    plan = build_step_quote_plan(dev, info, steps, pulse_ns=pulse_ns, resume_dir=resume_dir)
    status_after = dev.status()

    q_before = float(status_before.get("query_cost_total", 0.0))
    q_after = float(status_after.get("query_cost_total", 0.0))
    delta_q = q_after - q_before

    report = format_dry_run_report(
        plan, status_before, pricing, output_dir, max_q, status_after=status_after
    )
    print(report)

    if abs(delta_q) > 1e-9:
        raise RuntimeError(f"Dry-run invariant violated: delta Q = {delta_q} != 0")

    return {
        "plan": plan,
        "status_before": status_before,
        "status_after": status_after,
        "pricing": pricing,
        "info": info,
        "delta_q": delta_q,
        "report": report,
    }


# ---------------------------------------------------------------------------
# Live Orchestrator (delegating each step to phase1/steps/step<N>_*.py)
# ---------------------------------------------------------------------------


class Phase1Runner:
    """Orchestrates live Phase 1 calibration across `phase1/steps/step0..6`."""

    def __init__(
        self,
        dev: Any,
        output_dir: Path,
        *,
        resume_dir: Path | None = None,
        max_q: float = 35.0,
        pulse_ns: float = DEFAULT_PULSE_NS,
    ) -> None:
        self.ctx = Phase1Context(
            dev,
            output_dir,
            resume_dir=resume_dir,
            max_q=max_q,
            pulse_ns=pulse_ns,
        )

    @property
    def spent_this_run_q(self) -> float:
        return self.ctx.spent_this_run_q

    def _load_prereqs_for_subset(self, steps: Sequence[int]) -> None:
        """Load already-saved prior steps when running a subset (e.g. --steps 4,5,6 --resume-dir)."""
        step_set = set(steps)
        if 0 not in step_set:
            STEP_MODULES[0].run_step(self.ctx)
        prereq_map = {
            1: (2, 3, 4, 5, 6),
            2: (3, 4, 5, 6),
            3: (4, 5, 6),
            4: (5, 6),
            5: (6,),
        }
        for pre_id, dependents in prereq_map.items():
            if pre_id not in step_set and any(d in step_set for d in dependents):
                mod = STEP_MODULES[pre_id]
                if mod.has_saved_artifacts(self.ctx):
                    mod.run_step(self.ctx, allow_live=False)

    def execute(self, steps: Sequence[int]) -> dict[str, Any]:
        """Run all requested steps in order, saving `phase1_summary.json` after each step."""
        self.ctx.output_dir.mkdir(parents=True, exist_ok=True)
        pricing = self.ctx.dev.pricing()
        self.ctx.q0 = extract_q0(pricing)

        self._load_prereqs_for_subset(steps)

        for s_id in sorted(set(steps)):
            if s_id not in STEP_MODULES:
                raise ValueError(f"Unknown step number: {s_id}. Valid steps are 0..6.")
            STEP_MODULES[s_id].run_step(self.ctx)
            self.ctx.save_summary()

        summary_path = self.ctx.save_summary()
        print(f"\n[Phase 1 Complete] Summary saved to {summary_path}")
        return self.ctx.build_summary()


# ---------------------------------------------------------------------------
# CLI Argument Parsing & Main Entry Point
# ---------------------------------------------------------------------------


def parse_steps_arg(raw: str) -> list[int]:
    steps: list[int] = []
    for token in raw.split(","):
        tok = token.strip()
        if not tok:
            continue
        val = int(tok)
        if val not in ALL_STEPS:
            raise argparse.ArgumentTypeError(f"Invalid step {val}; expected 0..6")
        if val not in steps:
            steps.append(val)
    if not steps:
        raise argparse.ArgumentTypeError("At least one step must be selected")
    return sorted(steps)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Phase 1 Core Single-Qubit Calibration for Artifact X-5.",
    )
    parser.add_argument(
        "--dry-run",
        "--dry",
        dest="dry_run",
        action="store_true",
        help="Quote all planned queries for free (0 Q), verify safety limits, and exit.",
    )
    parser.add_argument(
        "--steps",
        type=parse_steps_arg,
        default=list(ALL_STEPS),
        help="Comma-separated steps to run (default: 0,1,2,3,4,5,6).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Directory for output JSONs (default: results/phase1/run_YYYYMMDD_HHMMSS).",
    )
    parser.add_argument(
        "--resume-dir",
        type=Path,
        default=None,
        help="Resume from an existing run directory, skipping already-completed steps/points.",
    )
    parser.add_argument(
        "--max-q",
        type=float,
        default=35.0,
        help="Hard Q budget guard for this run (default: 35.0).",
    )
    parser.add_argument(
        "--yes",
        "-y",
        action="store_true",
        help="Skip interactive [y/N] confirmation prompt in live mode.",
    )
    parser.add_argument(
        "--pulse-duration-ns",
        type=float,
        default=DEFAULT_PULSE_NS,
        help=f"Single-qubit Gaussian pulse duration in ns (default: {DEFAULT_PULSE_NS}).",
    )
    return parser


def resolve_output_dir(output_dir: Path | None, resume_dir: Path | None) -> Path:
    if output_dir is not None:
        return output_dir if output_dir.is_absolute() else (REPO_ROOT / output_dir)
    if resume_dir is not None:
        return resume_dir if resume_dir.is_absolute() else (REPO_ROOT / resume_dir)
    stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    return REPO_ROOT / "results" / "phase1" / f"run_{stamp}"


def main(argv: Sequence[str] | None = None, *, dev: Any | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    resume_dir = None
    if args.resume_dir is not None:
        resume_dir = (
            args.resume_dir if args.resume_dir.is_absolute() else (REPO_ROOT / args.resume_dir)
        )
    output_dir = resolve_output_dir(args.output_dir, resume_dir)

    if dev is None:
        if not os.environ.get("QHACK_URL") or not os.environ.get("QHACK_API_KEY"):
            print(
                "Error: set QHACK_URL and QHACK_API_KEY (or configure .env) first.",
                file=sys.stderr,
            )
            return 1
        dev = Device()

    if args.dry_run:
        run_dry_run(
            dev,
            args.steps,
            output_dir,
            args.max_q,
            pulse_ns=args.pulse_duration_ns,
            resume_dir=resume_dir,
        )
        return 0

    # Live mode: print free dry-run quote table first and confirm before spending any Q
    dry_info = run_dry_run(
        dev,
        args.steps,
        output_dir,
        args.max_q,
        pulse_ns=args.pulse_duration_ns,
        resume_dir=resume_dir,
    )
    nominal_cost = float(dry_info["plan"]["total_cost_q"])
    if nominal_cost > args.max_q + 1e-9:
        print(
            f"Aborting: nominal cost {nominal_cost:.4f} Q exceeds --max-q {args.max_q:.4f} Q.",
            file=sys.stderr,
        )
        return 2

    max_single_sec = dry_info["plan"]["max_single_query_seconds"]
    if max_single_sec is not None and max_single_sec >= MAX_SIM_SECONDS_LIMIT:
        print(
            f"Aborting: max single-query sim time {max_single_sec:.2f} s >= "
            f"{MAX_SIM_SECONDS_LIMIT:.0f} s server limit.",
            file=sys.stderr,
        )
        return 2

    if not args.yes:
        try:
            answer = input("Proceed with LIVE execution (charged)? [y/N]: ").strip().lower()
        except EOFError:
            answer = ""
        if answer not in ("y", "yes"):
            print("Aborted by user. 0 Q spent.")
            return 0

    runner = Phase1Runner(
        dev,
        output_dir,
        resume_dir=resume_dir,
        max_q=args.max_q,
        pulse_ns=args.pulse_duration_ns,
    )
    runner.execute(args.steps)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except BudgetExceededError as exc:
        print(f"Budget guard triggered: {exc}", file=sys.stderr)
        sys.exit(2)
    except ConnectionLost as exc:
        print(f"ConnectionLost: {exc}", file=sys.stderr)
        sys.exit(3)
    except QHackError as exc:
        print(f"Server error HTTP {exc.status}: {exc.detail}", file=sys.stderr)
        sys.exit(1)
