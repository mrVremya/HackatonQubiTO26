"""Shared calibration state, budget guard, and pulse builders for Phase 1 step modules."""

from __future__ import annotations

import datetime as _dt
import sys
from pathlib import Path
from typing import Any, Sequence

from qhack_client import ConnectionLost, Result, pulse

from phase1.storage import load_sweep, sanitize_for_json, save_json_atomic

DEFAULT_PULSE_NS = 40.0
BASELINE_SHOTS = 300
SWEEP_SHOTS = 100
MAX_SIM_SECONDS_LIMIT = 120.0
ALL_STEPS = (0, 1, 2, 3, 4, 5, 6)


class BudgetExceededError(RuntimeError):
    """Raised before sending a charged query that would exceed --max-q."""


def clamp_amp(amp: float, lo: float = 0.005, hi: float = 1.0) -> float:
    """Clamp hardware drive amplitude safely inside (0, 1]."""
    return float(max(lo, min(hi, float(amp))))


def extract_q0(pricing: dict[str, Any]) -> float:
    """Extract Q0 efficiency constant from dev.pricing()."""
    for key in ("Q0", "q0", "efficiency_q0"):
        val = pricing.get(key)
        if isinstance(val, (int, float)) and val > 0:
            return float(val)
    return 600.0


def efficiency_from_q(q_total: float, q0: float) -> float:
    """Compute efficiency = 1 / (1 + Q / Q0)."""
    return 1.0 / (1.0 + max(0.0, float(q_total)) / max(float(q0), 1e-9))


def build_parallel_pulses(
    qubits: Sequence[int],
    amps: dict[int, float],
    freqs_ghz: dict[int, float],
    duration_ns: float = DEFAULT_PULSE_NS,
    phase_rad: float = 0.0,
) -> list[dict[str, Any]]:
    """Build sequential single-qubit Gaussian pulses across all target qubits."""
    return [
        pulse(
            int(q),
            amplitude=clamp_amp(amps[int(q)]),
            frequency_ghz=float(freqs_ghz[int(q)]),
            duration_ns=float(duration_ns),
            phase_rad=float(phase_rad),
            drag=0.0,
        )
        for q in qubits
    ]


def completed_sweep_count(resume_dir: Path | None, rel_path: str) -> int:
    """Count already-completed sweep points in a resumed run directory."""
    if resume_dir is None:
        return 0
    path = resume_dir / rel_path
    if not path.exists():
        return 0
    try:
        return len(load_sweep(path)["points"])
    except Exception:
        return 0


def exists_artifact(resume_dir: Path | None, rel_path: str) -> bool:
    """Check whether a saved single-file artifact exists in `resume_dir`."""
    return resume_dir is not None and (resume_dir / rel_path).exists()


def extract_qubits_and_approx_freqs(info: dict[str, Any]) -> tuple[list[int], dict[int, float]]:
    """Extract qubit indices and approximate flux-0 frequencies from dev.info()."""
    approx_list = [float(f) for f in info["approx_frequencies_ghz"]]
    n_qubits = int(info.get("n_qubits", len(approx_list)))
    qubits = list(range(n_qubits))
    freqs = {q: approx_list[q] for q in qubits}
    return qubits, freqs


class Phase1Context:
    """Mutable shared context passed across Phase 1 step modules."""

    def __init__(
        self,
        dev: Any,
        output_dir: Path,
        *,
        resume_dir: Path | None = None,
        max_q: float = 35.0,
        pulse_ns: float = DEFAULT_PULSE_NS,
    ) -> None:
        self.dev = dev
        self.output_dir = Path(output_dir)
        self.resume_dir = Path(resume_dir) if resume_dir is not None else None
        self.max_q = float(max_q)
        self.pulse_ns = float(pulse_ns)

        self.spent_this_run_q = 0.0
        self.last_query_cost_total: float | None = None
        self.query_numbers: list[int] = []
        self.completed_steps: list[str] = []
        self.q0: float = 600.0

        # Calibration state populated progressively across Steps 0-6
        self.info: dict[str, Any] | None = None
        self.qubits: list[int] = []
        self.approx_freqs: dict[int, float] = {}
        self.working_freqs: dict[int, float] = {}
        self.calibrated_freqs: dict[int, float] = {}
        self.freq_err_ghz: dict[int, float] = {}

        self.res_ground: Result | None = None
        self.c0: dict[int, complex] = {}
        self.sigma0: dict[int, float] = {}

        self.rabi_coarse_fits: dict[int, dict[str, Any]] = {}
        self.freq_search_fits: dict[int, dict[str, Any]] = {}
        self.rabi_reprobe_fits: dict[int, dict[str, Any]] = {}
        self.pi_amp_coarse: dict[int, float] = {}
        self.pi_amp: dict[int, float] = {}
        self.pi2_amp: dict[int, float] = {}

        self.res_excited: Result | None = None
        self.iq_classifiers: dict[int, dict[str, Any]] = {}

        self.ramsey_fits: dict[int, dict[str, Any]] = {}
        self.refined_rabi_fits: dict[int, dict[str, Any]] = {}
        self.t1_fits: dict[int, dict[str, Any]] = {}

    def step_output_path(self, rel_path: str) -> Path:
        """Resolve an output path relative to the run root (e.g. 'step1_ground/ground_baseline.json')."""
        return self.output_dir / rel_path

    def find_resume_file(self, rel_path: str) -> Path | None:
        """Look up a previously saved artifact when resuming (`output_dir` first, then `resume_dir`).

        Returns None immediately when `resume_dir` is not set so fresh runs never silently
        reuse files left over in `output_dir`.
        """
        if self.resume_dir is None:
            return None
        candidates: list[Path] = [self.output_dir / rel_path]
        if self.resume_dir != self.output_dir:
            candidates.append(self.resume_dir / rel_path)
        for path in candidates:
            if path.exists():
                return path
        return None

    def record_query_number(self, qnum: int | None) -> None:
        if qnum is not None and int(qnum) not in self.query_numbers:
            self.query_numbers.append(int(qnum))

    def mark_step_completed(self, step_tag: str) -> None:
        if step_tag not in self.completed_steps:
            self.completed_steps.append(step_tag)

    def guarded_run(self, ops: list[dict[str, Any]], measure: list[int], shots: int) -> Result:
        """Quote for free, enforce --max-q guard, and execute dev.run() safely without blind retries."""
        quoted_cost = float(self.dev.quote(ops, measure=measure, shots=shots))
        if self.spent_this_run_q + quoted_cost > self.max_q + 1e-9:
            self.save_summary(aborted_reason="max_q_budget_exceeded")
            raise BudgetExceededError(
                f"Aborting before charged query: spent {self.spent_this_run_q:.4f} Q + "
                f"next query {quoted_cost:.4f} Q > --max-q {self.max_q:.4f} Q. "
                f"All completed results have been saved to {self.output_dir}."
            )

        try:
            res = self.dev.run(ops, measure=measure, shots=shots)
        except ConnectionLost:
            self.save_summary(aborted_reason="connection_lost")
            print(
                "\n[CONNECTION LOST] A charged query's response was lost and was NOT retried.\n"
                "Recovery steps:\n"
                "  1. Inspect `dev.last_queries()` in Python to check status ('pending' / 'ok' / 'error').\n"
                "  2. If 'ok', re-download the data for free with `dev.result(query_number)`.\n"
                "  3. Resume remaining steps without re-spending Q via:\n"
                f"     python phase1/run_phase1.py --resume-dir {self.output_dir}\n",
                file=sys.stderr,
            )
            raise

        actual_cost = float(res.cost) if res.cost is not None else quoted_cost
        self.spent_this_run_q += actual_cost
        if res.query_cost_total is not None:
            self.last_query_cost_total = float(res.query_cost_total)
        self.record_query_number(res.query_number)
        return res

    def build_summary(self, *, aborted_reason: str | None = None) -> dict[str, Any]:
        """Build the consolidated Phase 1 calibration summary & anomaly report."""
        qubits_summary: dict[str, Any] = {}
        discovery_draft: dict[str, dict[str, float]] = {}

        for q in self.qubits:
            anomalies: list[str] = []
            clf = self.iq_classifiers.get(q)
            rabi_c = self.rabi_coarse_fits.get(q)
            ramsey = self.ramsey_fits.get(q)
            rabi_ref = self.refined_rabi_fits.get(q)
            t1 = self.t1_fits.get(q)

            if clf:
                anomalies.extend(clf.get("anomalies", []))
            if rabi_c and rabi_c.get("is_flat"):
                anomalies.append("coarse_rabi_flat_triggered_step2b")
            if ramsey:
                anomalies.extend(ramsey.get("anomalies", []))
            if rabi_ref:
                anomalies.extend(rabi_ref.get("anomalies", []))
            if t1:
                anomalies.extend(t1.get("anomalies", []))

            t1_us = t1["t1_us"] if t1 else None
            t2_us = ramsey["t2_us"] if ramsey else None
            t2_over_2t1 = None
            if t1_us and t2_us and t1_us > 0:
                t2_over_2t1 = float(t2_us / (2.0 * t1_us))
                if t2_over_2t1 > 1.15:
                    anomalies.append(f"t2_exceeds_2t1_limit (T2/2T1={t2_over_2t1:.2f})")

            qubits_summary[str(q)] = {
                "approx_freq_ghz": self.approx_freqs.get(q),
                "freq_ghz": self.calibrated_freqs.get(q),
                "freq_err_ghz": self.freq_err_ghz.get(q),
                "pi_amp_coarse": self.pi_amp_coarse.get(q),
                "pi_amp": self.pi_amp.get(q),
                "pi2_amp": self.pi2_amp.get(q),
                "pi_amp_err": rabi_ref["pi_amp_err"] if rabi_ref else None,
                "t1_us": t1_us,
                "t1_err_us": t1["t1_err_us"] if t1 else None,
                "t1_offset": t1["offset"] if t1 else None,
                "t2_us": t2_us,
                "t2_err_us": ramsey["t2_err_us"] if ramsey else None,
                "t2_over_2t1": t2_over_2t1,
                "iq_classifier": clf,
                "coarse_rabi_fit": rabi_c,
                "freq_search_fit": self.freq_search_fits.get(q),
                "rabi_reprobe_fit": self.rabi_reprobe_fits.get(q),
                "ramsey_fit": ramsey,
                "refined_rabi_fit": rabi_ref,
                "t1_fit": t1,
                "anomalies": anomalies,
            }

            if ramsey:
                discovery_draft[f"q{q}.freq_ghz"] = {
                    "value": float(ramsey["freq_ghz"]),
                    "uncertainty": max(float(ramsey["freq_err_ghz"]), 1e-6),
                }
                discovery_draft[f"q{q}.t2_us"] = {
                    "value": float(ramsey["t2_us"]),
                    "uncertainty": max(float(ramsey["t2_err_us"]), 0.05),
                }
            if t1:
                discovery_draft[f"q{q}.t1_us"] = {
                    "value": float(t1["t1_us"]),
                    "uncertainty": max(float(t1["t1_err_us"]), 0.1),
                }

        eff = (
            efficiency_from_q(self.last_query_cost_total, self.q0)
            if self.last_query_cost_total is not None
            else None
        )
        return sanitize_for_json(
            {
                "phase": "phase1",
                "timestamp_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
                "output_dir": str(self.output_dir),
                "completed_steps": list(self.completed_steps),
                "aborted_reason": aborted_reason,
                "query_numbers": sorted(self.query_numbers),
                "cost_summary": {
                    "spent_this_run_q": round(self.spent_this_run_q, 6),
                    "query_cost_total": self.last_query_cost_total,
                    "q0": self.q0,
                    "efficiency": eff,
                    "max_q_guard": self.max_q,
                },
                "qubits": qubits_summary,
                "discovery_estimates_draft": discovery_draft,
            }
        )

    def save_summary(self, *, aborted_reason: str | None = None) -> Path:
        summary = self.build_summary(aborted_reason=aborted_reason)
        return save_json_atomic(self.output_dir / "phase1_summary.json", summary)
