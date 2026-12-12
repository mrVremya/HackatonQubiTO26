# Artifact X-5 Hackathon — End-to-End Progress Report

## Plain-Language Takeaway

Starting from a completely unknown 5-qubit "alien" quantum chip (`Q = 0`), we systematically characterized the processor, uncovered multiple hidden non-textbook physics effects, built an exact offline 5-qubit Lindblad + `XY` digital twin, and achieved **`w5 F' = 0.917` on our very first `w5` attempt (`#273`, highest `w5` score on the leaderboard by `+0.271`!)** alongside our initial **`ghz5 F' = 0.333` (`#213`)** — spending **`120.046 Q`** out of `Q0 = 600` (keeping **`83.33%` efficiency**, `live_score = 211.74`).

- **How we kept `Q` low (`120.05 Q` across 273 queries):** Parallelizing all 5 qubits in a single shot, never running fewer than `100` shots (the server cost floor), using short pulses + `50×`-cheaper idle waits + `0 ns` flux steps, locking SQUID curves with `0.43 Q` 2-query Flux-Ramseys instead of blind sweeps, and verifying every script offline (`57+` unit tests) + `--dry-run` (`0 Q`) before touching the live chip.
- **Major physics breakthroughs & milestones so far:**
  1. **Complete 5-qubit calibration & true `Q0` frequency (`#214–#226`):** Caught and eliminated a `+6.635 MHz` Phase-1 Ramsey alias on `Q0` (`f_0 = 5.458341 ± 0.000049 GHz`, `pi_amp = 0.4004 ± 0.0111`, flat `93.8%` `1π–5π` at `drag = 0.0`). This simultaneously resolved the old `ZZ` asymmetry, the old `Q0` `84%` ceiling, and proved the earlier "`Q3 → Q0` flux crosstalk" was a `0 Q` mirage (`+0.36 ± 0.42 MHz` = zero!).
  2. **True Topology Refined (`#67–76`, `#236–239`):** Disproved `(1, 3)` (`cz31_cal` gave `θ_31 ≈ 0 rad`) and flagged `(2, 3)` as the same `Q0 = |1⟩` `ZZ` artifact. Confirmed coupled pairs: **`(0,1), (0,2), (0,3), (0,4), (3,4)`**.
  3. **Confirmed Alien Effect #1 — Symmetric `(Q0, Q3)` Pure Static `ZZ` (`+20.10 ± 0.20 MHz`, `g_03 ≈ 0`):** Exciting `Q0` shifts `Q3` by `+20.10 ± 0.20 MHz` (and vice versa `+19.93 ± 0.61 MHz`), while `w5_exchange` at exact resonance (`φ = 0.111482`, `#258–260`) proved `(Q0, Q3)` has **zero transverse `XY` swap (`g_03 ≈ 0`)**. For `ghz5`, our `80 ns` selective `CNOT(0→3)` achieves **`98%` flip** (`#237, #239`).
  4. **Confirmed Alien Effect #2 — `Q1` `CZ`/Echo Anomaly (`#227–244`, `#252–257`):** Isolated `Q1` Ramsey stays healthy at `r = 0.89` out to `2000 ns`, and **`Q0 ↔ Q1` flux exchange swaps cleanly (`88.3%`, `sum = 0.94–1.02`)**, whereas calling any `cz(*, 1)` gate (even uncoupled `cz(3,1)`) drops `Q1` visibility to `0.50–0.60` ($\Delta\chi^2 = 37.9$).
  5. **Massive `w5` Win — `F' = 0.917` on Attempt #1 (`#245–#273`, `12.48 Q`):** Locked `d_0 = 0.3811 ± 0.0006` and `d_3 = 0.3517 ± 0.0060`, calibrated all four `XY`-coupled edges (`g_04 = 1.910`, `g_34 = 1.582`, `g_02 = 1.720`, `g_01 = 1.840 MHz`), verified **`91.33%` raw one-hot population** (`#272`), and submitted our 13-op `300.96 ns` zero-`CZ` `branch_q4_q3` circuit (`#273`) for **`w5 F' = 0.917`** (`+137.55` task pts)!

---

## Plain-Language Glossary of Metrics

- **`Q` (query cost)** & **`efficiency`**: Every paid query adds to `Q`, multiplying task points by $\text{efficiency} = 1/(1 + Q/600)$. At `120.046 Q`, you keep **`83.33%`** of your task points.
- **`F'` (normalized task score, `0` to `1`)**: Score above the unpublished textbook circuit fidelity $F_{\text{base}}$: $F' = \max(0, (F - F_{\text{base}})/(1 - F_{\text{base}}))$. `ghz5` is worth `350` points; `w5` is worth `150` points.
- **`law_bonus` (up to `175` unpenalized points)**: Bonus from `submit_discovery` for accurate chip parameter `estimates`, `coupled_pairs`, and non-textbook `effects` (~`7–20` points each), **not** multiplied by `efficiency`.
- **`SNR` (signal-to-noise ratio)**: Separation between $|0\rangle$ and $|1\rangle$ readout clouds divided by their Gaussian spread $\sigma$ (`3.7–5.1`, healthy).
- **$T_1$ (µs)** & **$T_2^*$ (µs)**: Energy relaxation (`40.2–86.4 µs`, healthy) and Ramsey phase coherence times.
- **Static $ZZ$ shift ($\zeta_{ij}$, MHz)** & **Transverse coupling ($g_{ij}$, MHz)**: Diagonal state-dependent shift vs. resonant excitation-exchange (`iSWAP`) rate ($T_{\text{iSWAP}} = 250 / g_{\text{MHz}}\,\text{ns}$).
- **SQUID asymmetry (`d_q`, `0–1`)**: Controls how steeply qubit $q$'s frequency tunes downward with `set_flux`.

---

## Chronological Milestones (`#1 – #273`)

### 1. Phase 1 — Core Single-Qubit Calibration & `(Q0, Q3)` Static `ZZ` (`28.63 Q`, `#1–66`)
*(Code: [phase1/run_phase1.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/run_phase1.py), [phase1/q0_q3_zz_characterize.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/q0_q3_zz_characterize.py))*
- Built 5-qubit IQ classifiers (`SNR = 3.7–5.1`), locked `Q1, Q2, Q3, Q4` frequencies to `8–43 kHz`, measured initial $T_1$, and isolated **Alien Effect #1: `(Q0, Q3)` static $ZZ = +20.10 ± 0.20 MHz`** (`f_3(|0⟩_0) = 5.309746 GHz → f_3(|1⟩_0) = 5.329844 GHz`).

### 2. Phase 2 — Topology, Long Coherence, Flux Curves & Anharmonicities (`53.93 Q`, `#67–197`)
*(Detailed report: [results/PHASE1_PHASE2_REPORT.md](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/results/PHASE1_PHASE2_REPORT.md))*
- Measured healthy zero-offset $T_1$ (`Q0: 53.9, Q1: 68.9, Q2: 55.1, Q3: 40.2, Q4: 86.4 µs`), anharmonicities $\alpha_q \in [-255.5, -185.6]\text{ MHz}$, zero drive/readout crosstalk (`< 4.1%`), zero static $ZZ$ (`< 0.09 MHz`) on all 6 other pairs, and initial SQUID curves.

### 3. Phase 3a — First `ghz5` Submission (`16.14 Q`, `#198–213`) & High-Fidelity Diagnostics (`8.90 Q`, `#214–244`)
*(Code: [phase3_ghz/high_fidelity_cal.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/high_fidelity_cal.py) · Detailed `ghz5` doc: [GHZ_IMPLEMENTATION_REPORT.md](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/results/phase3_ghz/GHZ_IMPLEMENTATION_REPORT.md))*
- First `ghz5` submission (`#213`): **`F' = 0.333`** (`+116.6` task pts).
- Forensic `0 Q` audit + `#214–244` solved **`Q0`'s true frequency (`5.458341 GHz`) and amplitude (`0.4004`)**, verified `CZ(0,4) = 200 ns` & `CZ(0,2) = 191.85 ns` & `80 ns` `CNOT(0→3)` (`98%`), **disproved `(1, 3)` coupling (`#236–239`)**, debunked `Q3 → Q0` flux crosstalk, and isolated `Q1`'s `CZ`-triggered visibility drop (`0.89 → 0.55`).

### 4. Phase 3b — Flux-Exchange Characterization & `w5` Submission (`12.48 Q`, `#245–273`)
*(Code: [phase3_ghz/step3_w5_verify_and_submit.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/step3_w5_verify_and_submit.py) · Full report: [W5_FLUX_EXCHANGE_REPORT.md](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/results/phase3_ghz/W5_FLUX_EXCHANGE_REPORT.md))*
- Locked **`d_0 = 0.3811 ± 0.0006`** (`#250–251, #255–257`) and **`d_3 = 0.3517 ± 0.0060`** (`#267–268`).
- Calibrated all four transverse couplers: **`(0,4): 1.910 MHz` (`97.6%`)**, **`(3,4): 1.582 MHz` (`89.7%`)**, **`(0,2): 1.720 MHz` (`99.8%`)**, **`(0,1): 1.840 MHz` (`88.3%`, zero `Q1` loss!)**, and proved **`(0,3)` has `g_03 ≈ 0`** (`#258–260`).
- Verified **`91.33%` raw one-hot population** (`#272`, `0.627 Q`) and submitted the 13-op `300.96 ns` `branch_q4_q3` `W5` circuit (`#273`, `5.0 Q`) → **`w5 F' = 0.917`** (`+137.55` task pts, **`live_score = 211.74`**!).

---

## Immediate Winning Next Steps (Path to #1 Overall!)

Current live ranking (`00:38`): `#1 G.M.O.` (`271.47`), `#2 Poli<lnico` (`269.59`), **`#3 Us` (`211.74`, `Q = 120.0`, `eff = 83.3%`)**.

1. **Shatter the `0.685` `ghz5` ceiling using the `|11⟩ ↔ |20⟩` flux-`CZ(0, 1)` bypass (`~7–8 Q` total):**
   - Both #1 (`0.636`) and #2 (`0.685`) are stuck at `CZ(0,1)`'s `Q1` visibility ceiling.
   - Using our measured `d_0 = 0.3811` and `g_01 = 1.840 MHz`, calibrate the diabatic **`|11⟩ ↔ |20⟩` flux-`CZ`** on `(Q0, Q1)` near **`φ_0 = 0.07445`**, **`T_CZ ≈ 96.1 ns`** (`~1.5–2.0 Q`), keeping `Q1` at `flux = 0` and never calling `cz(0,1)`!
   - Run 1 population check (`~1.0 Q`) + submit `ghz5` #2 (`5.0 Q`) → target **`ghz5 F' = 0.78–0.88`**, jumping our live score from `211.74` to **`~335–365`** (**#1 by `+65 to +95` points!**).
2. **Final Discovery Report (`~0.5 Q` check on `(2, 3)` + `0 Q` submit):**
   - Run a 2-query check (`~0.5 Q`) on `(2, 3)` with `Q0 = |0⟩` so `coupled_pairs` is 100% exact, add the confirmed `Q1` `CZ` anomaly and `(0,3)` pure-`ZZ` (`g_03 ≈ 0`) details to [results/discovery_report_draft.json](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/results/discovery_report_draft.json), and submit via free `dev.submit_discovery(...)` (up to `175` unpenalized bonus points!).
