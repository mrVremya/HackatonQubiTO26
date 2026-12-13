"""Offline unit and physics tests for `phase3_ghz/step6_t1_flux_scan.py`.

NEVER calls live server endpoints; uses mock Devices strictly offline.
Uses ONLY Python standard library + NumPy.
"""

from __future__ import annotations

import contextlib
import io
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

import numpy as np

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from dashboard.parser import parse_uploaded_bytes
from phase2.common import load_calibrated_params
from phase3_ghz.step6_t1_flux_scan import (
    DEFAULT_PHASE1_SUMMARY,
    DEFAULT_Q3_RECAL,
    DEFAULT_ZZ_SUMMARY,
    build_t1_flux_group,
    find_near_crossings,
    main,
    parse_flux_list,
    predict_squid_freq_ghz,
)


class _MockResult:
    def __init__(
        self,
        qubits: list[int],
        i_arr: list[list[float]],
        q_arr: list[list[float]],
        cost: float,
        qnum: int,
        tot: float,
    ) -> None:
        self.qubits = qubits
        self.i = np.asarray(i_arr, dtype=np.float64)
        self.q = np.asarray(q_arr, dtype=np.float64)
        self.cost = cost
        self.query_number = qnum
        self.query_cost_total = tot


class _MockDevice:
    """Offline mock Device simulating T1(phi), optional TLS dip, and optional neighbor XY swap."""

    def __init__(
        self,
        qparams: dict[int, dict[str, Any]],
        *,
        tls_dip: tuple[int, float, float] | None = None,
        swap_event: tuple[int, int, float] | None = None,
        quote_time_none: bool = False,
    ) -> None:
        self.qparams = qparams
        self.tls_dip = tls_dip
        self.swap_event = swap_event
        self.quote_time_none = quote_time_none
        self.run_calls = 0
        self.q_total = 148.939
        self.qnum = 310
        self.rng = np.random.default_rng(42)

    def status(self) -> dict[str, Any]:
        return {
            "query_cost_total": self.q_total,
            "efficiency": 1.0 / (1.0 + self.q_total / 600.0),
            "queries": self.qnum,
        }

    def pricing(self) -> dict[str, Any]:
        return {"min_shots": 100, "idle_weight": 0.02}

    def quote(
        self, ops: list[dict[str, Any]], shots: int = 100, measure: list[int] | None = None
    ) -> float:
        eff_ns = 0.0
        for op in ops:
            if op["op"] == "pulse":
                eff_ns += float(op["duration_ns"])
            elif op["op"] == "idle":
                eff_ns += float(op["duration_ns"]) / 50.0
        return round(0.05 + 0.00055 * eff_ns * (shots / 100.0), 4)

    def quote_time(
        self, ops: list[dict[str, Any]], shots: int = 100, measure: list[int] | None = None
    ) -> float | None:
        return None if self.quote_time_none else 0.5

    def run(
        self, ops: list[dict[str, Any]], shots: int = 100, measure: list[int] | None = None
    ) -> _MockResult:
        self.run_calls += 1
        self.qnum += 1
        c = self.quote(ops, shots=shots)
        self.q_total += c
        qs = list(measure) if measure is not None else [0, 1, 2, 3, 4]

        excited = {op["qubit"] for op in ops if op["op"] == "pulse"}
        flux_map: dict[int, float] = {}
        for op in ops:
            if op["op"] == "set_flux" and abs(float(op["flux"])) > 1e-12:
                flux_map[int(op["qubit"])] = float(op["flux"])
        t_us = sum(float(op["duration_ns"]) for op in ops if op["op"] == "idle") / 1000.0

        t1_nom = {0: 53.9, 1: 68.9, 2: 55.1, 3: 40.2, 4: 86.4}
        ro_p10 = {0: 0.0864, 1: 0.0363, 2: 0.0088, 3: 0.0051, 4: 0.0162}
        p1_true = {q: (math.exp(-t_us / t1_nom[q]) if q in excited else 0.0) for q in qs}

        if self.tls_dip is not None:
            dq, dphi, dp1 = self.tls_dip
            if dq in excited and math.isclose(flux_map.get(dq, 0.0), dphi, abs_tol=1e-4):
                p1_true[dq] = dp1

        if self.swap_event is not None:
            sq, dq, sphi = self.swap_event
            if sq in excited and math.isclose(flux_map.get(sq, 0.0), sphi, abs_tol=1e-4):
                p1_true[sq] = 0.05
                p1_true[dq] = 0.85

        i_list: list[list[float]] = []
        q_list: list[list[float]] = []
        for q in qs:
            clf = self.qparams[q]["clf"]
            p_obs = p1_true[q] * (1.0 - ro_p10[q])
            states = self.rng.random(shots) < p_obs
            sig = 0.15
            ii = np.where(states, clf["c1_i"], clf["c0_i"]) + self.rng.normal(0.0, sig, size=shots)
            qq = np.where(states, clf["c1_q"], clf["c0_q"]) + self.rng.normal(0.0, sig, size=shots)
            i_list.append(ii.tolist())
            q_list.append(qq.tolist())
        return _MockResult(qs, i_list, q_list, c, self.qnum, self.q_total)


class TestStep6T1FluxScan(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.qparams, _ = load_calibrated_params(
            DEFAULT_PHASE1_SUMMARY, zz_summary_path=DEFAULT_ZZ_SUMMARY, q3_recal_path=DEFAULT_Q3_RECAL
        )

    def test_parse_flux_list_and_bounds(self) -> None:
        self.assertEqual(parse_flux_list("0.12, 0.25, 0.50"), [0.12, 0.25, 0.5])
        self.assertEqual(parse_flux_list("0.25, 0.25", include_zero=True), [0.0, 0.25])
        with self.assertRaises(ValueError):
            parse_flux_list("0.60")
        with self.assertRaises(ValueError):
            parse_flux_list("-0.55")

    def test_squid_predictions_and_crossing_warnings(self) -> None:
        f0_at_0155 = predict_squid_freq_ghz(0, 0.1550, 5.458341)
        self.assertAlmostEqual(f0_at_0155, 5.1716, delta=0.015)
        self.assertEqual(find_near_crossings([0, 1, 2, 3, 4], [0.12, 0.25, 0.35, 0.45, 0.50]), [])
        self.assertEqual(len(find_near_crossings([0], [0.155])), 1)
        self.assertEqual(len(find_near_crossings([3], [0.179])), 1)

    def test_group_builders_q0_q3_isolation_and_limits(self) -> None:
        for gname in ("spokes", "q0", "q3"):
            g = build_t1_flux_group(
                gname,
                self.qparams,
                q0_freq_ghz=5.458341,
                q0_pi_amp=0.400422,
                fluxes=[0.0, 0.25, 0.5],
                idle_ns=10000.0,
            )
            self.assertEqual(len(g["specs"]), 3)
            for sp in g["specs"]:
                ops = sp["ops"]
                driven = {op["qubit"] for op in ops if op["op"] == "pulse"}
                self.assertFalse(0 in driven and 3 in driven)
                for op in ops:
                    if op["op"] == "idle":
                        self.assertGreater(op["duration_ns"], 0.0)
                    if op["op"] == "pulse":
                        self.assertGreaterEqual(op["amplitude"], 0.005)
                        self.assertLessEqual(op["amplitude"], 1.0)
                    if op["op"] == "set_flux":
                        self.assertGreaterEqual(op["flux"], -0.5)
                        self.assertLessEqual(op["flux"], 0.5)
            # phi=0.0 omits redundant set_flux
            self.assertTrue(all(op["op"] != "set_flux" for op in g["specs"][0]["ops"]))

    def test_dry_run_makes_zero_charged_calls(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            dev = _MockDevice(self.qparams, quote_time_none=True)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = main(
                    [
                        "--groups",
                        "spokes,q0,q3",
                        "--fluxes",
                        "0.12,0.25,0.35,0.45,0.50",
                        "--idle-ns",
                        "10000",
                        "--output-dir",
                        td,
                        "--dry-run",
                    ],
                    dev=dev,
                )
            self.assertEqual(rc, 0)
            self.assertEqual(dev.run_calls, 0)

    def test_tls_dip_vs_neighbor_swap_resume_and_parser_compat(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td)
            dev1 = _MockDevice(self.qparams, tls_dip=(1, 0.35, 0.15))
            with contextlib.redirect_stdout(io.StringIO()):
                rc1 = main(
                    [
                        "--groups",
                        "spokes",
                        "--fluxes",
                        "0.25,0.35,0.50",
                        "--idle-ns",
                        "10000",
                        "--output-dir",
                        td,
                        "--max-q",
                        "5.0",
                        "--yes",
                    ],
                    dev=dev1,
                )
            self.assertEqual(rc1, 0)
            self.assertEqual(dev1.run_calls, 3)

            # Re-running spokes with --resume must make ZERO extra live calls!
            dev_res = _MockDevice(self.qparams)
            with contextlib.redirect_stdout(io.StringIO()):
                rc_res = main(
                    [
                        "--groups",
                        "spokes",
                        "--fluxes",
                        "0.25,0.35,0.50",
                        "--idle-ns",
                        "10000",
                        "--output-dir",
                        td,
                        "--resume",
                        "--yes",
                    ],
                    dev=dev_res,
                )
            self.assertEqual(rc_res, 0)
            self.assertEqual(dev_res.run_calls, 0)

            # Run q0 with an intentional Q0->Q1 swap at phi=0.155
            dev2 = _MockDevice(self.qparams, swap_event=(0, 1, 0.155))
            with contextlib.redirect_stdout(io.StringIO()):
                rc2 = main(
                    [
                        "--groups",
                        "q0",
                        "--fluxes",
                        "0.155,0.35",
                        "--idle-ns",
                        "10000",
                        "--output-dir",
                        td,
                        "--max-q",
                        "5.0",
                        "--yes",
                    ],
                    dev=dev2,
                )
            self.assertEqual(rc2, 0)
            self.assertEqual(dev2.run_calls, 2)

            summary_path = out_dir / "t1_flux_scan_summary.json"
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
            self.assertEqual(summary["completed_groups"], ["q0", "spokes"])

            q1_rows = {r["phi"]: r for r in summary["groups"]["spokes"]["qubits"]["1"]["rows"]}
            self.assertEqual(q1_rows[0.35]["status"], "TLS_OR_EXTRA_DECAY_DIP")
            self.assertEqual(q1_rows[0.25]["status"], "NORMAL")

            q0_rows = {r["phi"]: r for r in summary["groups"]["q0"]["qubits"]["0"]["rows"]}
            self.assertEqual(q0_rows[0.155]["status"], "SWAP_WITH_NEIGHBOR")
            self.assertEqual(summary["groups"]["q0"]["anomalies"], [])
            self.assertEqual(len(summary["all_anomalies"]), 1)
            self.assertEqual(summary["all_anomalies"][0]["qubit"], 1)

            # Dashboard parser compatibility: sweep JSON parsed as sweep, summary NOT misclassified as discovery_report
            sweep_parsed = parse_uploaded_bytes(
                "t1_flux_spokes.json", (out_dir / "t1_flux_spokes.json").read_bytes()
            )
            self.assertEqual(sweep_parsed["detected_kind"], "sweep")
            sum_parsed = parse_uploaded_bytes(
                "t1_flux_scan_summary.json", summary_path.read_bytes()
            )
            self.assertNotEqual(sum_parsed["detected_kind"], "discovery_report")


if __name__ == "__main__":
    unittest.main()
