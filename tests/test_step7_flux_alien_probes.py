"""Offline unit tests for phase3_ghz/step7_flux_alien_probes.py and step6 --measure-target-only."""

from __future__ import annotations

import math
import tempfile
import unittest
from pathlib import Path
from typing import Any

import numpy as np

from phase1.storage import save_sweep
from phase3_ghz import step6_t1_flux_scan as s6
from phase3_ghz import step7_flux_alien_probes as s7


def _mock_qparams() -> dict[int, dict[str, Any]]:
    freqs = {0: 5.458341, 1: 5.171586, 2: 5.061387, 3: 5.309746, 4: 4.930193}
    amps = {0: 0.4004, 1: 0.410, 2: 0.428, 3: 0.3727, 4: 0.1365}
    out: dict[int, dict[str, Any]] = {}
    for q in range(5):
        out[q] = {
            "freq_ghz": freqs[q],
            "pi_amp": amps[q],
            "clf": {
                "c0_i": -1.0,
                "c0_q": 0.0,
                "c1_i": 1.0,
                "c1_q": 0.0,
                "sep": 2.0,
                "sigma": 0.25,
                "snr": 8.0,
            },
        }
    return out


def _synth_iq(p1: float, shots: int = 200, seed: int = 0) -> tuple[list[float], list[float]]:
    rng = np.random.default_rng(seed)
    n1 = int(round(max(0.0, min(1.0, p1)) * shots))
    n0 = shots - n1
    i_vals = np.concatenate([rng.normal(-1.0, 0.05, n0), rng.normal(1.0, 0.05, n1)])
    q_vals = rng.normal(0.0, 0.05, shots)
    return i_vals.tolist(), q_vals.tolist()


class _FakeDevice:
    def __init__(self) -> None:
        self.run_calls = 0

    def status(self) -> dict[str, Any]:
        return {"query_cost_total": 156.5, "efficiency": 600.0 / 756.5, "live_score": 316.0}

    def pricing(self) -> dict[str, Any]:
        return {"q0": 600.0}

    def quote(self, ops: list[dict[str, Any]], measure: list[int], shots: int) -> float:
        t_eff = sum(
            op["duration_ns"] * (0.02 if op["op"] == "idle" else 1.0)
            for op in ops
            if "duration_ns" in op
        )
        return max(shots / 500.0, 0.2) * (1.0 + t_eff / 1000.0) * (1.0 + 0.25 * (len(measure) - 1))

    def quote_time(self, ops: list[dict[str, Any]], measure: list[int], shots: int) -> float:
        return 1.0

    def run(self, *args: Any, **kwargs: Any) -> Any:
        self.run_calls += 1
        raise AssertionError("dev.run() must never be called during --dry-run!")


class TestStep7FluxAlienProbes(unittest.TestCase):
    def setUp(self) -> None:
        self.qp = _mock_qparams()
        self.q0_f = 5.458341
        self.q0_pi = 0.4004

    def test_step6_measure_target_only(self) -> None:
        g_all = s6.build_t1_flux_group(
            "q3", self.qp, q0_freq_ghz=self.q0_f, q0_pi_amp=self.q0_pi, fluxes=[0.114, 0.117], idle_ns=1000.0
        )
        g_only = s6.build_t1_flux_group(
            "q3",
            self.qp,
            q0_freq_ghz=self.q0_f,
            q0_pi_amp=self.q0_pi,
            fluxes=[0.114, 0.117],
            idle_ns=1000.0,
            measure_target_only=True,
        )
        self.assertEqual(g_all["specs"][0]["measure"], [0, 1, 2, 3, 4])
        self.assertEqual(g_only["specs"][0]["measure"], [3])

    def test_crosstalk_covers_all_20_pairs_and_isolates_q0_q3(self) -> None:
        built = s7.build_crosstalk_probe(self.qp, q0_freq_ghz=self.q0_f, q0_pi_amp=self.q0_pi)
        self.assertEqual(len(built["specs"]), 8)
        self.assertEqual(built["warnings"], [])
        pairs: set[tuple[int, int]] = set()
        for sp in built["specs"]:
            meta = sp["point_meta"]
            agg = meta["aggressor"]
            specs = meta["spectators"]
            self.assertFalse(0 in specs and 3 in specs)
            self.assertNotIn(agg, specs)
            for s in specs:
                pairs.add((agg, s))
            for op in sp["ops"]:
                if op["op"] == "idle":
                    self.assertGreater(op["duration_ns"], 0.0)
                if op["op"] == "set_flux":
                    self.assertLessEqual(abs(op["flux"]), 0.5)
                if op["op"] == "pulse":
                    self.assertGreater(op["amplitude"], 0.0)
                    self.assertLessEqual(op["amplitude"], 1.0)
        self.assertEqual(len(pairs), 20)

    def test_symmetry_and_dephasing_zero_collisions(self) -> None:
        sym = s7.build_symmetry_probe(self.qp, q0_freq_ghz=self.q0_f, q0_pi_amp=self.q0_pi)
        deph = s7.build_dephasing_probe(self.qp, q0_freq_ghz=self.q0_f, q0_pi_amp=self.q0_pi)
        self.assertEqual(len(sym["specs"]), 2)
        self.assertEqual(len(deph["specs"]), 4)
        self.assertEqual(sym["warnings"], [])
        self.assertEqual(deph["warnings"], [])

    def test_analyze_crosstalk_recovers_injected_coupling(self) -> None:
        built = s7.build_crosstalk_probe(self.qp, q0_freq_ghz=self.q0_f, q0_pi_amp=self.q0_pi)
        m_true = 0.008  # Q4 -> Q3
        slope3 = abs(s7.squid_slope_ghz_per_flux(3, s7.DEFAULT_PHI_SPEC, self.qp[3]["freq_ghz"]))
        dtheta = 4.0 * math.pi * slope3 * m_true * s7.DEFAULT_PHI_AGG * s7.DEFAULT_CROSSTALK_TAU_NS
        sy_true = math.sin(dtheta)

        pts = []
        for i, sp in enumerate(built["specs"]):
            agg = sp["point_meta"]["aggressor"]
            meas = sp["measure"]
            ii, qq = [], []
            for q in meas:
                ro_scale = 1.0 - s6.ANOMALOUS_RO_P10.get(q, 0.0)
                sy = sy_true if (agg == 4 and q == 3) else 0.0
                p1 = 0.5 * (sy + 1.0) * ro_scale
                iv, qv = _synth_iq(p1, shots=200, seed=100 + i * 10 + q)
                ii.append(iv)
                qq.append(qv)
            pts.append(
                {
                    "query_number": 400 + i,
                    "point_meta": sp["point_meta"],
                    "result": {"qubits": meas, "i": ii, "q": qq},
                }
            )
        res = s7.analyze_crosstalk_probe(pts, self.qp, q0_freq_ghz=self.q0_f)
        self.assertEqual(len(res["detected_pairs"]), 1)
        hit = res["detected_pairs"][0]
        self.assertEqual((hit["aggressor"], hit["spectator"]), (4, 3))
        self.assertAlmostEqual(hit["m_est"], m_true, delta=0.001)

    def test_analyze_symmetry_and_dephasing_flags(self) -> None:
        sym = s7.build_symmetry_probe(self.qp, q0_freq_ghz=self.q0_f, q0_pi_amp=self.q0_pi)
        pts_sym = []
        for i, sp in enumerate(sym["specs"]):
            meas = sp["measure"]
            ii, qq = [], []
            for q in meas:
                ro_scale = 1.0 - s6.ANOMALOUS_RO_P10.get(q, 0.0)
                sy = 0.7 if q == 2 else 0.0
                iv, qv = _synth_iq(0.5 * (sy + 1.0) * ro_scale, shots=200, seed=200 + q)
                ii.append(iv)
                qq.append(qv)
            pts_sym.append({"query_number": 410 + i, "point_meta": sp["point_meta"], "result": {"qubits": meas, "i": ii, "q": qq}})
        res_sym = s7.analyze_symmetry_probe(pts_sym, self.qp, q0_freq_ghz=self.q0_f)
        self.assertEqual([a["qubit"] for a in res_sym["anomalies"]], [2])

        deph = s7.build_dephasing_probe(self.qp, q0_freq_ghz=self.q0_f, q0_pi_amp=self.q0_pi)
        pts_d = []
        for i, sp in enumerate(deph["specs"]):
            meas = sp["measure"]
            quad = sp["point_meta"]["quadrature"]
            ii, qq = [], []
            for q in meas:
                ro_scale = 1.0 - s6.ANOMALOUS_RO_P10.get(q, 0.0)
                s_val = (0.15 if q == 1 else 0.85) if quad == "X" else 0.0
                iv, qv = _synth_iq(0.5 * (s_val + 1.0) * ro_scale, shots=200, seed=300 + i * 10 + q)
                ii.append(iv)
                qq.append(qv)
            pts_d.append({"query_number": 420 + i, "point_meta": sp["point_meta"], "result": {"qubits": meas, "i": ii, "q": qq}})
        res_d = s7.analyze_dephasing_probe(pts_d, self.qp, q0_freq_ghz=self.q0_f)
        self.assertEqual([a["qubit"] for a in res_d["anomalies"]], [1])

    def test_dry_run_makes_zero_charged_calls(self) -> None:
        fake = _FakeDevice()
        with tempfile.TemporaryDirectory() as td:
            rc = s7.main(["--dry-run", "--output-dir", td], dev=fake)
            # Also verify save_sweep accepts axis_name for all 3 probes
            for builder in (s7.build_crosstalk_probe, s7.build_symmetry_probe, s7.build_dephasing_probe):
                b = builder(self.qp, q0_freq_ghz=self.q0_f, q0_pi_amp=self.q0_pi)
                save_sweep(Path(td) / b["filename"], b["axis_name"], b["axis_values"], [], metadata=b["metadata"])
        self.assertEqual(rc, 0)
        self.assertEqual(fake.run_calls, 0)


if __name__ == "__main__":
    unittest.main()
