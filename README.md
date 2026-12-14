# HackatonQubiTO26 — Decoding Artifact X-5 (Winning Project)

> **1st Place Live (`308.36` pts)** · **Team: Pretty Entangled Tardigrades** · **QuTOHack 2026: The Alien Quantum Chip**

This repository contains the complete calibration suite, physics discovery pipeline, offline 5-qubit Lindblad digital twin, quantum state-preparation circuits, and LAN analysis dashboard behind our winning solution to **QuTOHack 2026**.

---

## What the Challenge Consisted Of

**The Alien Quantum Chip (Artifact X-5)** was a 24-hour quantum characterization and optimal-control hackathon where teams operated a simulated 5-qubit superconducting-like processor remotely through an HTTP/Python API (`qhack_client.py`).

Every team faced the same black-box hardware constraints:
- **Unknown Hardware & Scrambled Labels:** Five qubits (`0–4`) with scrambled labels, an unpublished coupling graph, unknown drive amplitudes, unknown coherence times, and only approximate zero-flux $0\to 1$ frequencies.
- **Raw Analog Readout:** Experiments returned raw complex $(I, Q)$ points per shot—no pre-classified bitstrings—requiring teams to build their own readout classifiers.
- **Non-Textbook ("Alien") Physics:** The chip obeyed hidden physical laws not described in standard textbooks, breaking naive textbook pulse sequences.
- **Strict Query-Budget Economics:** Every charged experiment, calibration report, or task attempt added to a cumulative query cost $Q$, shrinking the global efficiency multiplier:
  $$\text{efficiency} = \frac{1}{1 + Q / 600}$$
- **Three-Part Scoring (`final_score = live_score + law_bonus`):**
  1. **Tasks (`500` pts max):** Prepare 5-qubit entangled states — **`ghz5`** (`350` pts) and **`w5`** (`150` pts) — scored by normalized fidelity $F' = \max(0, (F - F_{\text{base}}) / (1 - F_{\text{base}}))$ above an unpublished textbook baseline, weighted by `efficiency` (`live_score = task_points × efficiency`).
  2. **Query Efficiency:** Lower $Q$ preserves more task points and breaks ties.
  3. **Discovery Report (`law_bonus`, up to `175` unpenalized pts):** A free JSON report submitted with calibrated chip parameters (with error bars), `coupled_pairs`, and quantitative models of the hidden alien laws, graded at the end.

---

## Our Winning Project

Starting from `Q = 0`, **Pretty Entangled Tardigrades** combined disciplined budget-guarded engineering, hypothesis-driven physics, and an exact offline 5-qubit digital twin to hold **#1 on the live leaderboard (`308.36` pts)** across **`364` queries (`Q = 175.682`, `77.35%` efficiency)** while submitting a **5-law, 10-claim, 14-estimate Discovery Report (`0 Q`)**.

### Headline Results

| Deliverable | Score / Status | Key Technique |
|---|---|---|
| **Live Leaderboard** | **#1 (`308.36` pts)** | `175.682 Q` across `364` queries (`77.35%` efficiency) |
| **`w5` State Preparation** | **`F' = 0.917`** (Attempt #1, `#273`) | `300.96 ns` zero-`CZ` native `XY` flux-exchange spanning tree (`branch_q4_q3`), `91.33%` raw one-hot population |
| **`ghz5` State Preparation** | **`F' = 0.746`** (`#294`, raw $F \approx 0.873\text{–}0.886$) | `789.8 ns`, `11`-op zero-idle interleaved circuit using `80 ns` selective `CNOT(0→3)` + `Q1` revival window (`511.3 ns`) |
| **Discovery Report (`0 Q`)** | **Accepted (`14` estimates, `10` claims)** | Exact 5-edge topology + 5 multi-experiment-verified alien laws (targeting up to `+175` bonus pts) |

### Exact Topology & Five Discovered Alien Laws

By enforcing `Q0`/`Q3` isolation and disproving false positives (such as apparent `(1, 3)` and `(2, 3)` couplings, `Q3 → Q0` flux crosstalk, and an anti-parallel `(Q0, Q1)` DFS), we locked the exact 5-edge coupling graph **`[[0,1], [0,2], [0,3], [0,4], [3,4]]`** and proved five non-textbook laws:

1. **Pure Longitudinal `(Q0, Q3)` Static $ZZ$ (`+20.10 ± 0.25 MHz`, `g_03 = 0.0 ± 0.3 MHz`):** Exciting `Q0` shifts `Q3` by `+20.10 MHz` (and vice versa `+19.93 MHz`), while resonant `XY` swap sweeps proved zero transverse exchange. We exploited this to replace `CZ(0,3)` with an **`80 ns` selective `CNOT(0→3)` (`98%` flip)**.
2. **`Q1` Non-Markovian Coherence Revival (`T_rev = 491 ± 35 ns`, `f_rev = 2.04 ± 0.15 MHz`):** `Q1` Ramsey visibility dips to `0.50–0.59` around `~200 ns` regardless of gate type, then revives cleanly to `0.77–1.00` at `490–540 ns`. In `ghz5` v3, we interleaved `Q2 + Q3 + CZ(0,1)` directly inside `Q1`'s `511.3 ns` revival window with **zero idle time**.
3. **`Q0` Low-Frequency Echo Inversion & High-Flux Dephasing:** `Q0` Hahn Echo refocuses completely at `800 ns` (`1.028`), inverts negative at `10 ± 2 µs` (`-0.213`), revives at `55 µs`, and suffers strong flux-dependent dephasing at `φ = +0.25` (`T2_eff = 2.38 µs`).
4. **Native `CZ(0, 1)` `+14.5% ± 1.6%` Over-Rotation (`> 9σ`):** Across five independent calibrations, `cz(0, 1)` reached $\pi$ conditional phase at `T_π = 174.9 ± 5.0 ns` instead of the nominal `200 ns` (whereas `CZ(0,4)` and `CZ(0,2)` matched `~200 ns`), despite zero idle `ZZ(0,1)`.
5. **`Q3` Frequency-Resonant Dark TLS Defect (`f_TLS = 5.1424 ± 0.005 GHz`):** Parametric `T1(φ)` spectroscopy uncovered a `27.8σ` lifetime collapse on `Q3` at `|φ| ≈ 0.118` (`FWHM = 7.6 ± 3.8 MHz`, `T1_min = 1.72 ± 0.94 µs` — a **23×** drop from `40.2 µs`).

### Why `W5` Hit `F' = 0.917` on Attempt #1

Instead of compiling controlled rotations out of `CZ` gates (which enter `|11⟩`, trigger `+20.10 MHz` `ZZ(0,3)` and `CZ(0,1)` over-rotation, and exceed `800 ns`), we kept the entire circuit inside the **1-excitation subspace** using resonant `XY` partial-`iSWAP`s across a cycle-free spanning tree (`Q0 → Q4 → Q3`, `Q0 → Q2`, `Q0 → Q1`). This required zero `CZ` gates, zero phase calibration, and only `300.96 ns` total duration.

### Engineering & Tooling Highlights

- **Zero-Waste Budget Discipline:** Every live script quotes cost and simulation time for free (`dev.quote()`, `dev.quote_time()`), supports `--dry-run` (`0 Q`), enforces `--max-q` caps, parallelizes independent qubits in a single shot, and writes every sweep point atomically to disk for seamless `--resume`.
- **Offline 5-Qubit Digital Twin (`phase3_ghz/simulator.py`):** Exact 3-level Lindblad + resonant `XY` + static `ZZ` density-matrix simulator used to validate circuits and pulse schedules at `0 Q` before touching live hardware.
- **Pure NumPy + Stdlib Core & Offline Tests:** `phase1/` and `tests/` use only Python stdlib + NumPy, with offline unit test suites verifying fitting, sign conventions, EM readout guards, and circuit builders.

For the full narrative, experimental data, and query-by-query evidence, see [FINAL_REPORT.md](FINAL_REPORT.md) and [PROGRESS_REPORT.md](PROGRESS_REPORT.md).

---

## Repository Structure

| Path | Purpose |
|---|---|
| `phase1/` | Core single-qubit calibration (`run_phase1.py`, `analysis.py`, `context.py`, `storage.py`) & `(Q0, Q3)` `ZZ` characterization |
| `phase2/` | Precision coherence, topology, crosstalk, all-pairs `ZZ`, SQUID flux curves, anharmonicity & DRAG (`step1`–`step8`) |
| `phase3_ghz/` | 5-qubit Lindblad digital twin (`simulator.py`), `ghz5` (`v1`–`v5`) & `w5` pipelines, TLS/flux probes, & `submit_discovery_report.py` |
| `dashboard/` | LAN web dashboard for inspecting `.json`/`.csv`/`.npz` sweeps and running Gemini AI analysis |
| `tests/` | Offline unit test suites (`0 Q`) |
| `results/` | Saved experimental sweeps, summaries, and technical reports |

---

## Running the LAN Dashboard

1. Copy `.env.example` to `.env` and fill in `QHACK_API_KEY`, `GEMINI_API_KEY`, and `DASHBOARD_PASSWORD`.
2. Start the server:
   ```bash
   ./run_dashboard.sh
   ```
3. Open the printed **LAN URL** (e.g. `http://<your-ip>:8000`) from any browser on the same network and sign in with `DASHBOARD_PASSWORD`.

---

## Phase 1: Core Single-Qubit Calibration (`phase1/`)

The Phase 1 calibration suite characterizes all 5 qubits in parallel (IQ readout classifiers, exact flux-0 frequencies via anti-aliased quadrature Ramsey, error-amplified $\pi$/$\pi/2$ pulse amplitudes, $T_1$, $T_2^*$, and anomaly diagnostics) using only Python standard library + NumPy.

### Per-Step Code & Result Layout

Each calibration step is isolated in its own module under `phase1/steps/` and saves dashboard-compatible JSON files into its own per-step folder under `results/phase1/run_YYYYMMDD_HHMMSS/`:

| Step | Module | Output File(s) under `results/phase1/run_YYYYMMDD_HHMMSS/` |
|---|---|---|
| 0 | `phase1/steps/step0_recon.py` | `step0_recon/device_info.json` |
| 1 | `phase1/steps/step1_ground.py` | `step1_ground/ground_baseline.json` |
| 2 (+2b) | `phase1/steps/step2_rabi_coarse.py` | `step2_rabi_coarse/rabi_coarse.json` (plus `freq_search_q<k>.json` & `rabi_reprobe.json` if a qubit is flat/detuned) |
| 3 | `phase1/steps/step3_excited.py` | `step3_excited/excited_baseline.json` |
| 4 | `phase1/steps/step4_ramsey.py` | `step4_ramsey/ramsey_x.json`, `step4_ramsey/ramsey_y.json` (idle `[0, 10, 40, 180, 900, 4500]` ns, ±50 MHz Nyquist) |
| 5 | `phase1/steps/step5_rabi_refined.py` | `step5_rabi_refined/rabi_refined.json` |
| 6 | `phase1/steps/step6_t1.py` | `step6_t1/t1_decay.json` |
| Summary | `phase1/run_phase1.py` | `phase1_summary.json` (at the run root) |

### Running Phase 1

1. **Free Dry-Run (0 Q — always run first!):**
   ```bash
   .venv/bin/python phase1/run_phase1.py --dry-run
   ```
   (`--dry` is also accepted as a shorthand alias.)

2. **Live Calibration Run (charged, ~19.57 Q nominal):**
   ```bash
   .venv/bin/python phase1/run_phase1.py --max-q 35
   ```

3. **Running a Subset of Steps or Resuming After an Interruption:**
   ```bash
   .venv/bin/python phase1/run_phase1.py --resume-dir results/phase1/run_YYYYMMDD_HHMMSS
   .venv/bin/python phase1/run_phase1.py --steps 4,5,6 --resume-dir results/phase1/run_YYYYMMDD_HHMMSS
   ```

4. **Running Unit Tests (100% offline, 0 Q):**
   ```bash
   .venv/bin/python -m unittest discover -s tests -v
   ```

---

## Phase 2: Precision Coherence & Alien-Physics Surveillance (`phase2/`)

Phase 2 builds directly on the Phase 1 calibrated parameters (`results/phase1/run_01/phase1_summary.json` + exact Q3 $|0\rangle_0$ frequency from `q0_q3_zz_summary.json`, and automatically chains Q3's recalibrated $\pi$/$\pi/2$ amplitudes from Step 2 into Steps 3–7). Every script uses only Python standard library + NumPy, saves dashboard-compatible JSON sweeps atomically after every query, enforces pre-query `--max-q` guards, never retries after `ConnectionLost`, and supports `--dry-run` / `--dry` (0 Q) and `--resume`.

### Per-Step Code & Result Layout

Shared helpers live in `phase2/common.py`. Each experiment has its own dedicated script and output directory under `results/phase2/run_01/`:

| Step | Script | Nominal Cost (100 shots) | Output Directory (`results/phase2/run_01/...`) & Key Files |
|---|---|---|---|
| 1 | `phase2/step1_cz_topology.py` | 10 queries (~6.40 Q) | `step1_cz_topology/` (`cz_ctrl0.json`, `cz_ctrl1.json`, `cz_topology_summary.json`) |
| 2 | `phase2/step2_q3_recal.py` | 5 queries (~1.09 Q) | `step2_q3_recal/` (`q3_rabi_refined.json`, `q3_recal_summary.json`) |
| 3 | `phase2/step3_coherence_long.py` | 26 queries (~14.80 Q) | `step3_coherence_long/` (`t1_long_{q0124,q3}.json`, `t2_long_q0124_{x,y}.json`, `t2_long_q3_{x,y}.json`, `echo_{q0124,q3}.json`, `coherence_summary.json`) |
| 4 | `phase2/step4_crosstalk_scan.py` | 5 queries (~2.08 Q) | `step4_crosstalk/` (`crosstalk_scan.json`, `crosstalk_summary.json`) |
| 5 | `phase2/step5_zz_all_pairs.py` | 20 queries (~7.83 Q) | `step5_zz_all_pairs/` (`zz_spokes_{base,q0,q3}_{x,y}.json`, `zz_sym_q0_q3_{x,y}.json`, `zz_all_pairs_summary.json`) |
| 6 | `phase2/step6_flux_probe.py` | 28 queries (~9.84 Q) | `step6_flux_probe/` (`flux_curve_{q0124,q3}_{x,y}.json`, `flux_dephasing_{q0124,q3}.json`, `flux_crosstalk_{main,q3}.json`, `flux_probe_summary.json`) |
| 7 | `phase2/step7_leakage_drag.py` | 22 queries (~8.01 Q) | `step7_leakage_drag/` (`ef_spectroscopy_{q0124,q3}.json`, `drag_sweep_{q0124,q3}.json`, `leakage_drag_summary.json`) |

### Running Phase 2 (Always `--dry-run` First!)

```bash
# Step 2: Recalibrate isolated Q3 pi/pi2 amplitudes at true f_3(|0>_0) (~1.09 Q)
.venv/bin/python phase2/step2_q3_recal.py --dry-run
.venv/bin/python phase2/step2_q3_recal.py --max-q 3

# Step 3: Q0/Q3-isolated long-window T1 (up to 160 us), T2* & Hahn Echo (~14.80 Q)
# Supports `--substeps t1,t2,echo` to run any subset independently
.venv/bin/python phase2/step3_coherence_long.py --dry-run
.venv/bin/python phase2/step3_coherence_long.py --max-q 18

# Step 4: 5x5 drive/readout crosstalk & |2> leakage scan (~2.08 Q)
.venv/bin/python phase2/step4_crosstalk_scan.py --dry-run
.venv/bin/python phase2/step4_crosstalk_scan.py --max-q 4

# Step 5: Static ZZ on all 6 hub-spoke pairs + (Q3 -> Q0) symmetry check (~7.83 Q)
.venv/bin/python phase2/step5_zz_all_pairs.py --dry-run
.venv/bin/python phase2/step5_zz_all_pairs.py --max-q 12

# Step 6: SQUID flux curves, flux-dependent dephasing & 5x5 flux crosstalk (~9.84 Q)
# Supports `--substeps curve,dephasing,crosstalk`
.venv/bin/python phase2/step6_flux_probe.py --dry-run
.venv/bin/python phase2/step6_flux_probe.py --max-q 14

# Step 7: Q0/Q3-isolated 1->2 anharmonicity spectroscopy & 2D-metric 3*pi DRAG (~8.01 Q)
# Supports `--substeps ef,drag`
.venv/bin/python phase2/step7_leakage_drag.py --dry-run
.venv/bin/python phase2/step7_leakage_drag.py --max-q 12
```

Add `--resume` to any Step 2–7 command to skip already-saved sweep points without re-spending Q, or `--yes` (`-y`) to skip the interactive `[y/N]` prompt.

---

## Phase 3: `ghz5` & `w5` Calibration, Offline Twin & Verification (`phase3_ghz/`)

Phase 3 turns the confirmed Artifact X-5 physics into:
- **`ghz5` (`F' = 0.746`):** An Alien-Aware `789.8 ns` zero-idle interleaved `Selective-CNOT` + `Q1`-revival circuit (`step4_ghz5_v2_verify_and_submit.py`).
- **`w5` (`F' = 0.917`):** A `300.96 ns` zero-`CZ` native `XY` flux-exchange spanning tree (`step3_w5_verify_and_submit.py`).

### Modules & Result Layout

| Module | Cost | Output Directory (`results/phase3_ghz/...`) & Key Files |
|---|---|---|
| `phase3_ghz/simulator.py` | **0 Q** (offline) | Exact 5-qubit Lindblad density-matrix twin ($\rho \in \mathbb{C}^{32\times 32}$), `ghz5` / `w5` builders, selective-pulse optimizer & broadband parity simulator |
| `phase3_ghz/step1_cz_and_cnot_cal.py` | 8 queries (~3.7 Q) | `step1_cz_cnot_cal/` (`cz_star_{x,y}.json`, `cnot_sel_q0_{0,1}.json`, `cz_cnot_cal_summary.json`) |
| `phase3_ghz/step2_ghz_verify_and_submit.py` | 0 Q (`--sim-only`), ~7.6 Q verify, 5.0 Q submit | `step2_ghz5/` (`ghz5_circuit.json`, `ghz5_sim_comparison.json`, `ghz5_populations.json`, `ghz5_parity.json`, `ghz5_verify_summary.json`) |
| `phase3_ghz/step3_w5_verify_and_submit.py` | 0 Q (`--sim-only`), ~0.6 Q verify, 5.0 Q submit | `w5_run_01/` (`w5_circuit.json`, `w5_populations.json`, `w5_verify_summary.json`) |
| `phase3_ghz/step4_ghz5_v2_verify_and_submit.py` | 0 Q (`--sim-only`), verify + 5.0 Q submit | `ghz5_v2_run_01/` (`ghz5_v3` interleaved circuit & verification) |
| `phase3_ghz/step6_t1_flux_scan.py` & `step7_flux_alien_probes.py` | ~8.19 Q / ~5.07 Q | Flux-dependent `Q3` TLS & `Q0` dephasing characterization |
| `phase3_ghz/submit_discovery_report.py` | **0 Q** | Validated Discovery Report submission (`results/discovery_report_ack.json`) |

### Running Phase 3 (`ghz5` Baseline Pipeline)

```bash
# 1. Run 0-Q offline 5-qubit Lindblad digital twin comparison
.venv/bin/python phase3_ghz/step2_ghz_verify_and_submit.py --sim-only

# 2. Step 1: In-context Q0-star CZ phase & Selective CNOT(0->3) calibration (~3.7 Q)
.venv/bin/python phase3_ghz/step1_cz_and_cnot_cal.py --dry-run
.venv/bin/python phase3_ghz/step1_cz_and_cnot_cal.py --max-q 6

# 3. Step 2: Live Z-population & broadband parity verification (~7.6 Q)
.venv/bin/python phase3_ghz/step2_ghz_verify_and_submit.py --verify-pop --verify-parity --dry-run
.venv/bin/python phase3_ghz/step2_ghz_verify_and_submit.py --verify-pop --verify-parity --max-q 10

# 4. Step 2: Submit `ghz5` task (5.0 Q, OFF by default; always dry-run first!)
.venv/bin/python phase3_ghz/step2_ghz_verify_and_submit.py --submit --dry-run
.venv/bin/python phase3_ghz/step2_ghz_verify_and_submit.py --submit --max-q 6
```

---

## Saving Results from Python Scripts (for Dashboard Upload)

The dashboard automatically parses `.json` files (as well as `.csv`, `.npz`, `.txt`) and runs Gemini AI analysis on them. Below are copy-paste snippets for saving each type of `qhack_client` output.

### 1. Single Experiment (`dev.run(...)`)

```python
import json
from qhack_client import Device, pulse

dev = Device()
ops = [pulse(0, amplitude=0.35, frequency_ghz=5.12, duration_ns=40)]
res = dev.run(ops, measure=[0], shots=500)

payload = {
    "query_number": res.query_number,
    "cost": res.cost,
    "query_cost_total": res.query_cost_total,
    "operations": ops,
    "result": {
        "qubits": res.qubits,
        "i": res.i.tolist(),
        "q": res.q.tolist(),
    },
}
with open(f"exp_q{res.query_number}.json", "w") as f:
    json.dump(payload, f, indent=2)
```

### 2. Parameter Sweep (e.g. Rabi, Ramsey, Spectroscopy, Flux)

Save a dict with the sweep axis (`amplitudes`, `frequencies_ghz`, `durations_ns`, `fluxes`, `phases_rad`, or `x`) and a `results` list — the dashboard will automatically plot mean I/Q vs the sweep axis:

```python
import json
import numpy as np
from qhack_client import Device, pulse

dev = Device()
amps = np.linspace(0.0, 1.0, 21)
results = []

for amp in amps:
    ops = [pulse(0, amplitude=float(amp), frequency_ghz=5.12, duration_ns=40)]
    res = dev.run(ops, measure=[0], shots=200)
    results.append({
        "query_number": res.query_number,
        "cost": res.cost,
        "x": float(amp),
        "result": {
            "qubits": res.qubits,
            "i": res.i.tolist(),
            "q": res.q.tolist(),
        },
    })

with open("rabi_sweep_q0.json", "w") as f:
    json.dump({"amplitudes": amps.tolist(), "results": results}, f, indent=2)
```

### 3. Calibration Report (`dev.calibration(...)`)

```python
import json
from qhack_client import Device

dev = Device()
cal = dev.calibration("q0.t1_us")
with open(f"cal_q{cal['query_number']}.json", "w") as f:
    json.dump(cal, f, indent=2)
```

### 4. Device Info (`dev.info()`) & Task Submissions (`dev.submit_task(...)`)

```python
import json
from qhack_client import Device

dev = Device()

with open("device_info.json", "w") as f:
    json.dump(dev.info(), f, indent=2)

# Task submission:
# task_res = dev.submit_task("ghz5", ops)
# with open(f"task_ghz5_q{task_res['query_number']}.json", "w") as f:
#     json.dump(task_res, f, indent=2)
```
