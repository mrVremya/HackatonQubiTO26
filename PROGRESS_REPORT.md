# Artifact X-5 Hackathon — End-to-End Progress Report

## Plain-Language Takeaway

Starting from a completely unknown 5-qubit "alien" quantum chip (`Q = 0`), we systematically characterized the processor, uncovered multiple hidden non-textbook physics effects, built an exact offline 5-qubit simulator, and achieved our **first scored `ghz5` submission (`F' = 0.333`, query `#213`)**—all while spending only **`98.67 Q`** out of `Q0 = 600` (keeping **`85.9%` efficiency**, very healthy).

- **How we kept `Q` low (`98.67 Q` across 213 queries):** Every script was designed around four cost-optimization principles—parallelizing all 5 qubits in a single shot, never running fewer than `100` shots (the server cost floor), using short pulses + `50×`-cheaper idle waits + `0 ns` flux steps, and validating every script via a **two-agent coding + independent physics verification workflow** plus a mandatory `0 Q` `--dry-run` before spending a single `Q`.
- **Major physics breakthroughs so far:**
  1. **Complete 5-qubit calibration & double-hub topology:** Locked all 5 transition frequencies to `8–43 kHz`, measured healthy $T_1$ lifetimes (`40–86 µs`), and mapped all `7` coupled pairs (`Q0` and `Q3` are central hubs connected to every other qubit; `Q1, Q2, Q4` are spokes).
  2. **Confirmed Alien Effect #1 — Massive `(Q0, Q3)` Static $ZZ$ Shift (`+20.10 ± 0.20 MHz`):** Exciting `Q0` to $|1\rangle$ shifts `Q3`'s frequency up by `20.10 MHz` (all other 6 coupled pairs have `< 0.09 MHz` shift).
  3. **Confirmed Alien Effect #2 — `Q3 → Q0` Flux Crosstalk (`-6.28 ± 0.42 MHz` at `flux = +0.25`):** Biasing `Q3`'s flux line shifts `Q0`'s frequency strongly.
  4. **Confirmed `Q0` DRAG Leakage/Phase Error (`drag = -2.5 ns`):** Adding `drag = -2.5 ns` boosted `Q0`'s `3π` excitation from `~80%` to **`95.2%`**.
  5. **First `ghz5` submission (`F' = 0.333`) + clear path to `F' > 0.75`:** Our Selective-CNOT `ghz5` circuit replaced the slow `200 ns` `CZ(0, 3)` with a single `120 ns` frequency-selective pulse on `Q3` (`93.8%` truth-table contrast!), reaching `75.8%` mitigated experimental fidelity and **`F' = 0.333`** on attempt #1—and the verification bitstrings immediately showed us why we left points on the table (`drag = 0` on `Q0`, plus `14.7%` single-qubit error on `Q1`).

---

## Plain-Language Glossary of Metrics

- **`Q` (query cost)** & **`efficiency`**: Every paid query adds to `Q`, which multiplies your task score by $\text{efficiency} = 1/(1 + Q/600)$. At `98.67 Q`, you keep **`85.9%`** of your task points (spending `600 Q` would cut them in half to `50%`).
- **`F'` (normalized task score, `0` to `1`)**: How much better your circuit performs than the unpublished textbook circuit fidelity $F_{\text{base}}$: $F' = \max(0, (F - F_{\text{base}})/(1 - F_{\text{base}}))$. `ghz5` is worth `350` points (`70%` of task score); `w5` is worth `150` points.
- **`law_bonus` (up to `175` unpenalized points)**: Bonus from `submit_discovery` for accurate chip parameter `estimates`, `coupled_pairs`, and non-textbook `effects` (~`7–20` points each), **not** multiplied by `efficiency`.
- **`SNR` (signal-to-noise ratio)**: Distance between $|0\rangle$ and $|1\rangle$ readout clouds divided by their Gaussian spread $\sigma$ (`> 3.5` is healthy; ours are `3.7–5.1`).
- **$T_1$ (energy relaxation, µs)** & **$T_2^*$ (Ramsey dephasing, µs)**: How long a qubit holds energy and quantum phase coherence.
- **Static $ZZ$ shift ($\zeta_{ij}$, MHz)**: State-dependent frequency shift where exciting qubit $i$ to $|1\rangle$ shifts qubit $j$'s transition frequency by $\zeta_{ij}$.
- **DRAG (in ns)**: Derivative-pulse correction on the quadrature channel that cancels $|1\rangle \to |2\rangle$ leakage and pulse phase errors during short microwave gates.

---

## How We Made All of the Progress (Chronological Methodology)

### 0. Strategy & Engineering Foundation (`0 Q`)
1. **Analyzed the scoring & pricing math first:** Derived the exact query-cost formula and identified 4 high-leverage savings:
   - Always batch all 5 qubits (`measure = [0,1,2,3,4]` costs only `2×` instead of `5×` — **2.5× more data per `Q`**).
   - Never run `< 100` shots (below 100 hits the `0.2` cost floor and wastes statistical precision for free).
   - Replace long spectroscopy pulses with short `40 ns` pulses + `50×`-cheaper `idle` waits and `0 ns` `set_flux` steps.
   - Skip `dev.calibration` (`3 Q`/param) and never optimize directly on `dev.submit_task` (`5 Q`/attempt)—fit an offline digital twin instead.
2. **Two-agent coding + verification workflow:** Every phase (`phase1/`, `phase2/`, `phase3_ghz/`) was built by a dedicated coding agent and independently audited by a read-only physics/logic verification agent before touching the live chip. This caught multiple real bugs *before* spending a single `Q` (e.g., Jacobian ill-conditioning on $T_2^*$ error bars, `Q0`-before-`Q3` $ZZ$ detuning in `T1` and `1→2` spectroscopy, 2D leakage-aware DRAG selection, and `ZZ`-revival waiting in 5-qubit parity readout).
3. **Zero-cost safety net:** Every script enforces `--dry-run` (`0 Q` quote + simulation time check `< 120 s`), `--max-q` budget guards, atomic per-query JSON saving compatible with the LAN dashboard (`dashboard/parser.py`), `--resume` recovery, and zero blind retries on `ConnectionLost`.

---

### 1. Phase 1 — Parallel 5-Qubit Core Calibration (`19.57 Q`, queries `#1–32`)
*(Code: [phase1/run_phase1.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/run_phase1.py) · Data: [results/phase1/run_01/phase1_summary.json](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/results/phase1/run_01/phase1_summary.json))*

- **Step 0 (`0 Q`):** Fetched approximate frequencies (`4.95–5.48 GHz`) and nominal `CZ` duration (`200 ns`).
- **Steps 1–3 (`6.48 Q`):** Measured $|0\rangle$ baseline (`300` shots), 8-point parallel coarse Rabi (`100` shots), and $|1\rangle$ baseline (`300` shots). Because `approx_frequencies_ghz` were off by `15–22 MHz`, our EM (Expectation-Maximization) separator isolated the true $|1\rangle$ IQ clouds cleanly on all 5 qubits (`SNR = 3.7–5.1`, $\sigma_0 \approx \sigma_1 \approx 0.33\text{–}0.37$).
- **Step 4 (`6.81 Q`):** Anti-aliased quadrature Ramsey (`idle = [0, 10, 40, 180, 900, 4500]` ns, $\pm 50\text{ MHz}$ capture range) locked `Q0`, `Q1`, `Q2`, and `Q4` frequencies to **`8–21 kHz`**—and immediately exposed a **major anomaly on `Q3`**, whose visibility collapsed at `40 ns` (`|Z| = 0.086`) and revived at `4500 ns` (`|Z| = 0.365`).
- **Steps 5–6 (`6.28 Q`):** Refined resonant $\pi$-pulses (`1π, 3π, 5π`) and initial parallel $T_1$ decay, confirming `Q3`'s $T_1$ was healthy and ruling out energy-loss defects.

---

### 2. Targeted `Q3` Diagnostics & Alien Effect #1 (`9.06 Q`, queries `#33–66`)
*(Code: [phase1/q3_diagnostics.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/q3_diagnostics.py), [phase1/q0_q3_zz_characterize.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/q0_q3_zz_characterize.py) · Data: [q0_q3_zz_summary.json](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/results/phase1/run_01/q0_q3_zz/q0_q3_zz_summary.json))*

- **Isolating `Q3` (`1.30 Q`):** Running Ramsey on `Q3` alone with neighbors in $|0\rangle$ made the `40 ns` collapse vanish completely (`|Z|` jumped from `0.086` → `0.742`), proving an inter-qubit interaction.
- **Spectator sweep (`2.24 Q`):** Flipping one neighbor at a time proved `Q1`, `Q2`, and `Q4` caused **zero** shift on `Q3`, while flipping `Q0` rotated `Q3`'s phase by `-131°` in `40 ns`.
- **Precision quadrature Ramsey (`5.52 Q`):** Measured `Q3`'s exact frequency with `Q0` in $|0\rangle$ (`5.309746 ± 0.000043 GHz`) vs. `Q0` in $|1\rangle$ (`5.329844 ± 0.000197 GHz`), locking in **Alien Effect #1: `(Q0, Q3)` static $ZZ$ shift = `+20.10 ± 0.20 MHz`**.

---

### 3. Phase 2 — Topology, Precision Coherence & Alien-Physics Surveillance (`~52.5 Q`, queries `#67–197`)
*(Code: `phase2/step1`–`step8` · Data: `results/phase2/run_01/`)*

- **Full `CZ` topology in 10 queries (`step1_cz_topology.py`, `6.40 Q`, `#67–76`):** Using 5 edge-disjoint $K_5$ matchings, we mapped all 10 pairs cleanly (`10×` contrast gap): **7 coupled pairs** (`[0,1], [0,2], [0,3], [0,4], [1,3], [2,3], [3,4]`) forming a **double-hub graph** (`Q0` and `Q3` are hubs; `Q1, Q2, Q4` are mutually uncoupled spokes).
- **`Q3` resonant recalibration (`step2_q3_recal.py`, `1.09 Q`, `#77–81`):** Recalibrated `Q3` at `5.309746 GHz` (`pi_amp = 0.3727 ± 0.0018`, `100%` contrast).
- **5×5 drive/readout crosstalk (`step4_crosstalk_scan.py`, `2.08 Q`, `#82–86`):** Confirmed **zero** drive or readout crosstalk (`< 4.1%` off-diagonal) and isolated `Q0`'s low `~83.8%` $\pi$-pulse ceiling (`elong = 1.72`).
- **Long $T_1$, $T_2^*$, and Hahn Echo (`step3_coherence_long.py`, `14.80 Q`, `#87–112`):** Measured clean, zero-offset $T_1$ across all 5 qubits (`Q0: 53.9 µs`, `Q1: 68.9 µs`, `Q2: 55.1 µs`, `Q3: 40.2 µs`, `Q4: 86.4 µs`), constrained $T_2^*$ on `Q2` (`11.6 µs`), `Q3` (`54.5 µs`), `Q4` (`34.7 µs`), and flagged anomalous negative echo on `Q0`/`Q1`.
- **All-pair $ZZ$, Flux Probe, Leakage/DRAG, & Quick Confirm (`steps 5–8`, `#113–197`, `step8_quick_confirm = 3.90 Q`):**
  - Confirmed all other 6 coupled pairs have negligible static $ZZ$ (`< 0.09 MHz`).
  - **Confirmed Alien Effect #2 — `Q3 → Q0` Flux Crosstalk (`#156, #187–190`):** Setting `set_flux(3, +0.25)` shifts `Q0`'s frequency by **`-6.28 ± 0.42 MHz`**.
  - **Confirmed `Q0` Optimal DRAG (`#183–186`):** Setting **`drag = -2.5 ns`** on `Q0` lifted `Q0`'s `3π` excitation from `~80%` to **`95.2%`** (`p1_2d = 0.89`, `dist_from_c1 = 0.064`)!
  - **Short-delay `Q0–Q1` echo (`#191–193`):** Confirmed `Q0` decays smoothly (`0.90 → 0.61 → -0.21` at `2, 5, 10 µs`) while `Q1` dephases rapidly (`0.27 → 0.15 → 0.04`).

---

### 4. Phase 3 — Alien-Aware `ghz5` Design, Verification & First Submission (`16.14 Q`, queries `#198–213`)
*(Code: `phase3_ghz/` · Data: `results/phase3_ghz/run_01/` · Detailed physics doc: [GHZ_IMPLEMENTATION_REPORT.md](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/results/phase3_ghz/GHZ_IMPLEMENTATION_REPORT.md))*

1. **Offline 5-qubit Lindblad Digital Twin (`0 Q`, [phase3_ghz/simulator.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/simulator.py)):**
   - Designed our **Selective-CNOT `ghz5`** circuit: entangle `Q0` with spokes `Q1, Q2, Q4` via 3 `CZ` gates (keeping `Q3` untouched in $|0\rangle$), then flip `Q3` conditionally with **one selective pulse** at `f_3(|1⟩_0) = 5.329844 GHz` (`+20.10 MHz` above `Q3`'s $|0\rangle_0$ frequency)—completely eliminating `CZ(0, 3)` and avoiding `Q0–Q3` $ZZ$ phase scrambling!
   - Offline prediction: **`91.6%` noisy fidelity** vs. `39.7%` for the naive textbook 4-CZ circuit.
2. **In-context `CZ` & Selective `CNOT(0→3)` Calibration (`step1_cz_and_cnot_cal.py`, `3.72 Q`, `#198–205`):**
   - Measured real-chip `CZ` over-rotation on `(0, 1)` (`+0.40 rad` → tuned to `177.39 ns`) and `(0, 2)` (`+0.46 rad` → tuned to `174.35 ns`), while `(0, 4)` was spot-on (`-0.02 rad` → `200.0 ns`).
   - Verified the selective `120 ns` `CNOT(0→3)` on real hardware: **only `1.4%` leakage** when `Q0 = |0⟩` and **`95.2%` flip (`100.1%` post-selected)** when `Q0 = |1⟩` → **`93.8%` raw truth-table contrast**!
3. **Real-Chip Verification & First `ghz5` Submission (`step2_ghz_verify_and_submit.py`, `12.42 Q`, `#206–213`):**
   - **Populations (`#206`, `2.35 Q`):** `P(00000) = 47.0%`, `P(11111) = 29.3%` raw (`45.9%` & `34.2%` mitigated → **`80.1%` GHZ population**).
   - **5-Qubit Parity Coherence (`#207–212`, `5.06 Q`):** `C = 0.580 ± 0.053` raw / **`0.715 ± 0.065` mitigated** → experimental fidelity **`F = 0.758` mitigated** (`0.672` raw).
   - **Task Submission (`#213`, `5.00 Q`):** **`ghz5` score `F' = 0.333`** (`+116.6` task points, cumulative `Q = 98.672`, **`85.9%` efficiency**).

---

## Immediate High-ROI Next Steps (How to Jump `ghz5` from `F' = 0.333` → `> 0.75`)

The verification bitstrings from query `#206` pinpointed the **exact two error sources** that held our first submission back from the simulator's `91.6%`:

1. **Apply `drag = -2.5 ns` on `Q0` (and check `Q1` DRAG) — `0 Q` to add!**
   - Query `#213` still used `drag = 0.0` on `Q0`, whereas `step8_quick_confirm` (`#185`) proved `drag = -2.5 ns` boosts `Q0`'s `3π` fidelity from `~80%` to **`95.2%`**!
2. **Fix `Q1`'s `14.7%` single-qubit error (`01000 = 8.0%` and `10111 = 6.7%` in `#206`)!**
   - Almost **all** non-GHZ leakage in `#206` (`14.7%` out of `20%` total error!) was a single bit-flip on **`Q1`**! Notice `step8_quick_confirm` (`#191`) also showed `Q1` dephasing fast (`c_echo = 0.27` at `2 µs`).
   - **Why:** In `#213`, `Q1` sat in superposition during all `552 ns` of the three `CZ` gates (`CZ(0,1)`, `CZ(0,2)`, `CZ(0,4)`). If we instead **entangle `Q1` LAST** among the spokes (`CZ(0,2)` → `CZ(0,4)` → put `Q1` in $|+\rangle$ → `CZ(0,1)` → close `Q1` immediately, cutting `Q1`'s superposition time by **3×** from `552 ns` down to `177 ns`!) AND add `drag = -2.5 ns` on `Q0`, `ghz5` fidelity should jump dramatically on attempt #2!
3. **Update & submit your Discovery Report (`0 Q`, free!):**
   - [results/discovery_report_draft.json](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/results/discovery_report_draft.json) is already structured with your frequencies, $T_1$, $T_2^*$, 7 `coupled_pairs`, `(Q0, Q3)` static $ZZ$, and `Q3 → Q0` flux crosstalk—submit an early draft now (free) and keep refining it as you prepare `w5`.
