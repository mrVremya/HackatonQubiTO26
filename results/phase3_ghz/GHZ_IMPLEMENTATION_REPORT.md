# Phase 3: Alien-Aware `ghz5` Implementation Report

## Plain-Language Takeaway

We built, independently verified (**`VERDICT: PASS`**, zero remaining issues), unit-tested (**42/42 tests passing**), and live-dry-run checked (`0.0000 Q` spent) the complete **Phase 3 `ghz5` implementation suite** in `phase3_ghz/`.

- **Core breakthrough:** Instead of fighting the alien **`+20.10 MHz` static $ZZ$ shift** between Qubit 0 (`Q0`) and Qubit 3 (`Q3`) with a slow `200 ns` `CZ(0, 3)` gate, our circuit **turns that alien shift into an ultra-fast, single-pulse `80 ns` conditional-NOT (`CNOT`) gate**.
- **Predicted performance (offline 5-qubit Lindblad simulator, `0 Q`):**
  - **Naive textbook 4-CZ `ghz5` (`1160 ns`):** `39.7%` fidelity (`44.1%` ideal, `P(11111) = 4.9%`) — severely broken by the `+20.10 MHz` `Q0–Q3` shift.
  - **Our Selective-CNOT `ghz5` (`960 ns`):** **`91.6%` noisy fidelity (`99.998%` ideal)** — a **+51.9 percentage-point jump** over textbook, corresponding to an estimated normalized leaderboard score **`F' ≈ 0.86`** (~`301 / 350` task points on `ghz5` alone!).
- **Total live cost to calibrate, verify, and submit `ghz5`:** **`16.14 Q`** (`3.72 Q` calibration + `7.42 Q` local verification + `5.00 Q` task submission), keeping team efficiency around **`~86%`** (`Q ≈ 81 → 97`, well below $Q_0 = 600$).

---

## Plain-Language Glossary of Metrics & Terms

- **GHZ state (`ghz5`, `350` task points — 70% of task score):** The 5-qubit entangled state $(|00000\rangle + e^{i\phi}|11111\rangle)/\sqrt{2}$, where all 5 qubits are either all `0` or all `1` simultaneously with quantum coherence between the two branches. Any relative phase $\phi$ is accepted.
- **Fidelity $F$ (`0` to `1`) & normalized score $F'$:** $F$ measures how close the chip's true quantum state $\rho$ is to the ideal GHZ state ($F = \frac{P(00000) + P(11111)}{2} + \frac{C}{2}$, where $C$ is the 5-qubit coherence). The server hides $F$ and reports $F' = \max(0, (F - F_{\text{base}})/(1 - F_{\text{base}}))$, where $F_{\text{base}}$ is the textbook circuit's fidelity.
- **`Q` (query cost) & `efficiency`:** Every paid query adds to `Q`, which scales task points by $\text{efficiency} = 1/(1 + Q/600)$. At `Q ≈ 81`, efficiency is **`88.0%`** (very healthy).
- **Static $ZZ$ shift ($\zeta_{03} = +20.10 \pm 0.20\text{ MHz}$):** An alien interaction where flipping `Q0` from $|0\rangle$ to $|1\rangle$ pushes `Q3`'s transition frequency up by `20.10 MHz` (from `5.309746 GHz` to `5.329844 GHz`).
- **$T_1$ (energy relaxation time, µs) & $T_2^*$ (Ramsey dephasing time, µs):** How long a qubit holds energy ($|1\rangle \to |0\rangle$) and phase coherence. Faster circuits lose less fidelity to $T_1$/$T_2^*$ decay.
- **Parity coherence $C$ (`0` to `1`):** Measured by rotating all 5 qubits along angles $\phi_m$ before readout and fitting the amplitude of the $\cos(5\phi_m + \theta)$ oscillation of even-vs-odd bitstring parity. A classical mixture of `00000` and `11111` has $C = 0$; a true GHZ state has $C \to 1$.
- **Readout assignment error (`Q0`):** When a qubit truly in $|1\rangle$ is misclassified as $|0\rangle$ during measurement. Because `ghz5` submissions are graded on the exact quantum state *before* readout, a readout error does **not** hurt your submission score—it only makes local verification plots look lower unless mitigated.

---

## 1. What Your Latest Phase 2 Results Revealed (Why Our Design Works)

Before writing Phase 3, we analyzed your completed Phase 2 runs (`step2_q3_recal`, `step3_coherence_long`, `step4_crosstalk`):

1. **`Q3` recalibration succeeded (`1.09 Q`):** At its true frequency (`5.309746 GHz`), `Q3`'s resonant 40 ns $\pi$-pulse amplitude dropped from `0.4838` to **`0.3727 ± 0.0018`**, raising `Q3`'s single-qubit excitation to **98.3–100%** (healthy) with $T_1 = 40.2 \pm 5.8\,\mu\text{s}$ and $T_2^* = 54.5 \pm 25.1\,\mu\text{s}$.
2. **All 5 $T_1$ lifetimes are healthy and decay cleanly to `0` (`14.80 Q`):**
   - `Q0`: `53.9 ± 8.6 µs` · `Q1`: `68.9 ± 17.8 µs` · `Q2`: `55.1 ± 9.8 µs` · `Q3`: `40.2 ± 5.8 µs` · `Q4`: `86.4 ± 16.8 µs`.
   - The earlier Phase 1 steady-state offsets (`B ≈ 0.15` on `Q0` and `Q4`) disappeared once `160 µs` was measured—so there is **no** thermal-pumping anomaly.
3. **Zero drive or readout crosstalk (`2.08 Q`):** Driving each qubit individually produced `< 4.1%` off-diagonal response on every spectator.
4. **Alien Effect #2 uncovered for `0 Q` — `Q0` Readout Assignment Error (~17% `|1⟩ → |0⟩`):**
   - Across `> 1,800` shots (`step5`, `q0_q3_zz`, `cz_topology`, `step4_crosstalk`, `t1_long`), `Q0` reads out around `81–84%` after a $\pi$-pulse—even though `3π` and `5π` pulses stay flat at `83–84%` (proving the gate isn't under-rotated) and `Q0` flips `Q4` via `CZ(0,4)` with **`91%` contrast** (proving `Q0` really *was* in $|1\rangle$ during the gate!).
   - **Impact:** Worth another **7–20 unpenalized bonus points** as a `readout` effect on `qubits: [0]`, and **zero penalty** on `submit_task("ghz5")`.
5. **Anomaly to watch — `(Q0, Q1)` echo/Ramsey oscillation (`~60–75 kHz` clue):**
   - In `step3_coherence_long`, both `Q0` and `Q1` showed negative echo signals (`c_echo = -0.21` and `-0.28`) at `10 µs` and shot-by-shot correlations (`corr(0,1) = -0.25` in X, `+0.27` in Y), pointing to a weak residual `ZZ` (~`60–75 kHz`) between `Q0` and `Q1`. Over our `960 ns` `ghz5` circuit, `70 kHz × 0.7 µs` is a small phase shift (~`17°`), which **Step 1 (`step1_cz_and_cnot_cal.py`) automatically measures and cancels** via `CZ` phase compensation!

---

## 2. How Our Alien-Aware `ghz5` Circuit Works (Step by Step)

Because Artifact X-5 has a **double-hub topology** where `Q0` connects to all 4 other qubits (`1, 2, 3, 4`) and spokes `Q1, Q2, Q4` do not connect to each other, our circuit prepares `ghz5` in **only `960 ns`** (`~1 µs`) with **zero `CZ(0, 3)` gates**:

1. **Superpose the hub `Q0` (`40 ns`):** Apply a $\pi/2$ pulse to `Q0` while `Q3` is still in $|0\rangle$ → `Q0` is 100% resonant at `5.464976 GHz`, creating $(|0\rangle + |1\rangle)_0/\sqrt{2}$.
2. **Prepare the 3 spokes `Q1, Q2, Q4` (`3 × 40 ns = 120 ns`):** Put `Q1, Q2, Q4` into $|+\rangle$ with $\pi/2$ pulses. (`Q3` stays untouched in $|0\rangle$.)
3. **Entangle `Q0` with the 3 spokes (`3 × 200 ns = 600 ns`):** Apply `CZ(0, 1)`, `CZ(0, 2)`, `CZ(0, 4)` (using exact calibrated durations if Step 1 finds any angle error).
4. **Close the 3 spoke CNOTs with calibrated phase compensation (`3 × 40 ns = 120 ns`):** Apply final $\pi/2$ pulses to `Q1, Q2, Q4` at `phase_rad = π − φ₀` (measured directly in-context by Step 1). This cancels any stray single-qubit Z phases accumulated during the three `CZ` gates, creating a clean 4-qubit GHZ state $(|0000\rangle + e^{i\phi}|1111\rangle)_{0124}/\sqrt{2}$ with `Q3` still in $|0\rangle$.
5. **Selective 1-pulse `CNOT(0 → 3)` (`80 ns`):** Apply **one** lifted-Gaussian $\pi$-pulse to `Q3` at `f_3(|1⟩_0) = 5.329844 GHz` (`amp = 0.1863`, duration `80 ns`):
   - In the `|1111⟩` branch (`Q0 = |1⟩`), `Q3` is **on resonance** and flips `|0⟩ → |1⟩` with `~100%` probability.
   - In the `|0000⟩` branch (`Q0 = |0⟩`), `Q3` is **detuned by `-20.10 MHz`** (right at a spectral null of an `80 ns` lifted Gaussian!) and leaks `< 0.004%` into `|1⟩`.
   - **Result:** Full 5-qubit GHZ state $(|00000\rangle + e^{i\phi}|11111\rangle)/\sqrt{2}$ in **`960 ns`**, saving `200 ns` over a 4-CZ circuit and completely avoiding `Q0–Q3` $ZZ$ phase scrambling!

---

## 3. Offline Digital Twin Benchmark (`0 Q`)

Tested with our exact pure-NumPy 5-qubit Lindblad density-matrix simulator ([phase3_ghz/simulator.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/simulator.py)) using your real measured frequencies, $T_1$/$T_2^*$ lifetimes, and `+20.10 MHz` `Q0–Q3` $ZZ$:

| Circuit | Total Duration | Noisy Fidelity $F$ | Ideal Unitary $F$ | $P(00000)$ | $P(11111)$ | Coherence $C$ |
|---|---:|---:|---:|---:|---:|---:|
| **Selective-CNOT `ghz5` (`80 ns`)** | **`960 ns`** | **`0.9156`** | **`0.99998`** | `0.475` | `0.461` | `0.895` |
| **Textbook 4-CZ `ghz5` (naive)** | `1160 ns` | `0.3970` | `0.4405` | `0.462` | `0.049` | `0.283` |

- **Robustness check:** Varying $\zeta_{03}$ across `20.10 ± 0.25 MHz` keeps `T_sel = 80 ns` at `F ≥ 0.9153` (and `T_sel = 120 ns` at `F ≥ 0.9106`).
- **Parity verification catch solved:** For 5-qubit parity tomography (`--verify-parity`), naive `40 ns` or back-to-back `15 ns` pulses on `Q0` and `Q3` suffer a `55%` false contrast drop from `+20.10 MHz` $ZZ$. Our script inserts a **`~32.5 ns` $ZZ$-revival `idle`** between `15 ns` broadband hub pulses centered at $f + \zeta/2$, recovering **`C_sim = 0.8996` vs. `C_true = 0.8950`** (~100% accuracy).

---

## 4. Files Built & Verified

| File | Purpose | Live Cost (`Q`) |
|---|---|---:|
| [phase3_ghz/simulator.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/simulator.py) | Pure-NumPy 5-qubit Lindblad density-matrix digital twin (`pulse`, `cz`, `idle`, `set_flux`, $T_1$/$T_2$, $ZZ$, circuit builders, optimizer) | **`0.00 Q`** |
| [phase3_ghz/step1_cz_and_cnot_cal.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/step1_cz_and_cnot_cal.py) | In-context `Q0`-star `CZ` phase & duration calibration (`4` queries, `2.60 Q`) + real-chip `80 ns` vs. `120 ns` selective `CNOT(0→3)` verification (`4` queries, `1.12 Q`) | **`3.72 Q`** (`63 s`) |
| [phase3_ghz/step2_ghz_verify_and_submit.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/step2_ghz_verify_and_submit.py) | Offline twin (`--sim-only`, `0 Q`), Z-population verification (`--verify-pop`, `2.35 Q`), 6-phase broadband parity coherence (`--verify-parity`, `5.06 Q`), and guarded task submission (`--submit`, OFF by default, `5.00 Q`) | **`0–12.42 Q`** |
| [tests/test_phase3_ghz.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/tests/test_phase3_ghz.py) | Comprehensive physics, sign-convention, parity, `--dry-run`, summary-merging, and `dashboard/parser.py` test suite (`42/42` total tests passing) | **`0.00 Q`** |
| [README.md](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/README.md) | Updated with Phase 3 table, output paths (`results/phase3_ghz/run_01/`), and copy-paste commands | — |

---

## 5. Exact Step-by-Step Commands to Run Next

Run from `/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26` (all dry-runs are already live-verified at `0.0000 Q`):

```bash
source .venv/bin/activate

# 1. Calibrate the 3 Q0-star CZ phases & verify 80 ns vs 120 ns selective CNOT(0->3) (~3.72 Q, ~63 s)
python phase3_ghz/step1_cz_and_cnot_cal.py

# 2. Check the updated offline digital twin with your measured Step 1 CZ calibration (0 Q)
python phase3_ghz/step2_ghz_verify_and_submit.py --sim-only

# 3. Verify GHZ populations & 5-qubit parity coherence on the real chip (~7.42 Q, ~153 s)
python phase3_ghz/step2_ghz_verify_and_submit.py --verify-pop --verify-parity

# 4. Only once Step 3 confirms high populations & coherence, submit ghz5 (5.00 Q)
python phase3_ghz/step2_ghz_verify_and_submit.py --submit --dry-run
python phase3_ghz/step2_ghz_verify_and_submit.py --submit
```

*(Every saved JSON file lands in `results/phase3_ghz/run_01/` ready for direct upload into the LAN dashboard: `cz_star_{x,y}.json`, `cnot_sel_q0_{0,1}.json`, `ghz5_populations.json`, `ghz5_parity.json`, and `task_ghz5_q<N>.json`.)*
