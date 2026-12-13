# Artifact X-5 Hackathon — End-to-End Progress Report

## Plain-Language Takeaway

Starting from a completely unknown 5-qubit "alien" quantum chip (`Q = 0`), we systematically characterized the processor, uncovered multiple hidden non-textbook physics laws, built an exact offline 5-qubit Lindblad + `XY` digital twin, and climbed to **#1 on the live leaderboard (`SCORE = 324.32`, `+24.95` points ahead of #2 `G.M.O.` at `299.37`)** with **`w5 F' = 0.917` (`#273`, best on the board by `+0.271`!)** and **`ghz5 F' = 0.746` (`#294`, raw physical fidelity `F ≈ 0.873–0.886`)** — spending **`137.514 Q`** out of `Q0 = 600` (**`81.35%` efficiency**).

- **How we kept `Q` low (`137.51 Q` across 294 queries):** Parallelizing all 5 qubits in a single shot, never running fewer than `100` shots (the server cost floor), using short pulses + `50×`-cheaper idle waits + `0 ns` flux steps, locking SQUID curves with `0.43 Q` 2-query Flux-Ramseys, and verifying every script offline (`65` unit tests) + `--dry-run` (`0 Q`) before touching the live chip.
- **Major physics breakthroughs & milestones so far:**
  1. **Complete 5-qubit calibration & true `Q0` frequency (`#214–#226`):** Caught and eliminated a `+6.635 MHz` Phase-1 Ramsey alias on `Q0` (`f_0 = 5.458341 ± 0.000049 GHz`, `pi_amp = 0.4004 ± 0.0111`, flat `93.8%` `1π–5π` at `drag = 0.0`), simultaneously proving earlier "`Q3 → Q0` flux crosstalk" was a `0 Q` mirage (`+0.36 ± 0.42 MHz` = zero!).
  2. **True Topology Refined (`#67–76`, `#236–239`):** Disproved `(1, 3)` (`cz31_cal` gave `θ_31 ≈ 0 rad`) and flagged `(2, 3)` as the same `Q0 = |1⟩` `ZZ` artifact. Confirmed coupled pairs: **`(0,1), (0,2), (0,3), (0,4), (3,4)`**.
  3. **Confirmed Alien Effect #1 — Symmetric `(Q0, Q3)` Pure Static `ZZ` (`+20.10 ± 0.20 MHz`, `g_03 ≈ 0`):** Exciting `Q0` shifts `Q3` by `+20.10 ± 0.20 MHz` (and vice versa `+19.93 ± 0.61 MHz`), while `w5_exchange` at exact resonance (`φ = 0.111482`, `#258–260`) proved `(Q0, Q3)` has **zero transverse `XY` swap (`g_03 ≈ 0`)**. For `ghz5`, our `80 ns` selective `CNOT(0→3)` achieves **`98%` flip** (`#237, #239`).
  4. **Confirmed Alien Effect #2 — `Q1` Non-Markovian Coherence Revival (`f ≈ 2.04 MHz`, `T_rev ≈ 491 ns`, `#227–244`, `#279–292`):** `Q1`'s `~0.55` visibility dip around `~200 ns` occurred across `CZ(0,1)` (`0.549`), uncoupled `CZ(3,1)` (`0.501`), and `flux-CZ` with `Q0 = |0⟩` (`0.588`), then revived cleanly to **`0.77–1.00`** at **`t_cc ≈ 490–540 ns`** (`#283–286`, `#289–292`) and `2000 ns`, while Hahn Echo at `500 ns` anti-refocused to `0.472`.
  5. **Confirmed Alien Effect #3 — `(Q0, Q1)` Correlated Non-Markovian Dephasing (`Z = +3.47σ`):** Across all 18 simultaneous Ramsey/Echo runs (`idle ≥ 150 ns`), `(Q0, Q1)` is the only non-`ZZ` pair with significant shot-by-shot noise correlation (`χ² = 38.8`, `dof = 18`), and `Q0` & `Q1` share identical negative Hahn Echo at `10 µs` (`-0.213`, `-0.280`) and `55 µs` Ramsey revivals (`0.323`, `0.494`).
  6. **Massive `w5` Win — `F' = 0.917` on Attempt #1 (`#245–#273`, `12.48 Q`):** Locked `d_0 = 0.3811 ± 0.0006` and `d_3 = 0.3517 ± 0.0060`, calibrated all four `XY` edges (`g_04 = 1.910`, `g_34 = 1.582`, `g_02 = 1.720`, `g_01 = 1.840 MHz`), verified `91.33%` raw one-hot population (`#272`), and submitted our 13-op `300.96 ns` `branch_q4_q3` circuit (`#273`) for **`w5 F' = 0.917`**.
  7. **`GHZ5` v2 → v3 Leap to #1 — `F' = 0.333 → 0.644 → 0.746` (`#274–#294`, `17.47 Q`):** Confirmed `|11⟩ ↔ |20⟩` at `φ_CZ ≈ 0.0785` (`α₀ = -212.9 MHz`, `#274–#278`), proved `Q1` revival across `CZ(0,1)` (`#283–#288` → `F' = 0.644`), then interleaved `Q2 + Q3 + CZ(0,1)` inside `Q1`'s `511 ns` revival window (`#289–#294`) to cut total duration **`1090 → 789.8 ns`** (`11 ops`, zero idle, `r_ctrl1 = 1.006`, `Q1` flip errors slashed `14.7% → 5.3%`, **`ghz5 F' = 0.746`**, **`SCORE = 324.32` #1!**).

---

## Plain-Language Glossary of Metrics

- **`Q` (query cost)** & **`efficiency`**: Every paid query adds to `Q`, multiplying task points by $\text{efficiency} = 1/(1 + Q/600)$. At `137.514 Q`, we keep **`81.35%`** of our task points.
- **`F'` (normalized task score, `0` to `1`)**: Score above the unpublished textbook circuit fidelity $F_{\text{base}}$: $F' = \max(0, (F - F_{\text{base}})/(1 - F_{\text{base}}))$. `ghz5` is worth `350` points (`F_base >= 0.50`, so `F' = 0.746` means raw fidelity `F ≈ 0.873–0.886`); `w5` is worth `150` points.
- **`law_bonus` (up to `175` unpenalized points)**: Bonus from `submit_discovery` for accurate chip parameter `estimates`, `coupled_pairs`, and non-textbook `effects`, **not** multiplied by `efficiency`.
- **`SNR` (signal-to-noise ratio)**: Separation between $|0\rangle$ and $|1\rangle$ readout clouds divided by their Gaussian spread $\sigma$ (`3.7–5.1`, healthy).
- **$T_1$ (µs)** & **$T_2^*$ (µs)**: Energy relaxation (`40.2–86.4 µs`, healthy) and Ramsey phase coherence times.
- **Static $ZZ$ shift ($\zeta_{ij}$, MHz)** & **Transverse coupling ($g_{ij}$, MHz)**: Diagonal state-dependent shift vs. resonant excitation-exchange (`iSWAP`) rate ($T_{\text{iSWAP}} = 250 / g_{\text{MHz}}\,\text{ns}$).
- **SQUID asymmetry (`d_q`, `0–1`)**: Controls how steeply qubit $q$'s frequency tunes downward with `set_flux`.

---

## Chronological Milestones (`#1 – #294`)

### 1. Phase 1 — Core Single-Qubit Calibration & `(Q0, Q3)` Static `ZZ` (`28.63 Q`, `#1–66`)
*(Code: [phase1/run_phase1.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/run_phase1.py), [phase1/q0_q3_zz_characterize.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/q0_q3_zz_characterize.py))*
- Built 5-qubit IQ classifiers (`SNR = 3.7–5.1`), locked `Q1, Q2, Q3, Q4` frequencies to `8–43 kHz`, measured initial $T_1$, and isolated **Alien Effect #1: `(Q0, Q3)` static $ZZ = +20.10 ± 0.20 MHz`** (`f_3(|0⟩_0) = 5.309746 GHz → f_3(|1⟩_0) = 5.329844 GHz`).

### 2. Phase 2 — Topology, Long Coherence, Flux Curves & Anharmonicities (`53.93 Q`, `#67–197`)
*(Detailed report: [results/PHASE1_PHASE2_REPORT.md](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/results/PHASE1_PHASE2_REPORT.md))*
- Measured healthy zero-offset $T_1$ (`Q0: 53.9, Q1: 68.9, Q2: 55.1, Q3: 40.2, Q4: 86.4 µs`), anharmonicities $\alpha_q \in [-255.5, -185.6]\text{ MHz}$, zero drive/readout crosstalk (`< 4.1%`), zero static $ZZ$ (`< 0.09 MHz`) on all 6 other pairs, and initial SQUID curves.

### 3. Phase 3a — First `ghz5` Submission (`16.14 Q`, `#198–213`) & High-Fidelity Diagnostics (`8.90 Q`, `#214–244`)
*(Code: [phase3_ghz/high_fidelity_cal.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/high_fidelity_cal.py) · Detailed `ghz5` v1 doc: [GHZ_IMPLEMENTATION_REPORT.md](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/results/phase3_ghz/GHZ_IMPLEMENTATION_REPORT.md))*
- First `ghz5` submission (`#213`): **`F' = 0.333`**.
- Forensic `0 Q` audit + `#214–244` solved **`Q0`'s true frequency (`5.458341 GHz`) and amplitude (`0.4004`)**, verified `CZ(0,4) = 200 ns`, `CZ(0,2) = 191.85 ns`, `80 ns` `CNOT(0→3)` (`98%`), **disproved `(1, 3)` coupling (`#236–239`)**, and debunked `Q3 → Q0` flux crosstalk.

### 4. Phase 3b — Flux-Exchange Characterization & `w5` Submission (`12.48 Q`, `#245–273`)
*(Code: [phase3_ghz/step3_w5_verify_and_submit.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/step3_w5_verify_and_submit.py) · Full report: [W5_FLUX_EXCHANGE_REPORT.md](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/results/phase3_ghz/W5_FLUX_EXCHANGE_REPORT.md))*
- Locked **`d_0 = 0.3811 ± 0.0006`** and **`d_3 = 0.3517 ± 0.0060`**, calibrated all four `XY` edges (`0-4, 3-4, 0-2, 0-1`), proved `(0,3)` has `g_03 ≈ 0`, verified **`91.33%` one-hot population** (`#272`), and submitted `branch_q4_q3` (`#273`) → **`w5 F' = 0.917`**.

### 5. Phase 3c — `Q1` Revival Discovery & `789.8 ns` Interleaved `GHZ5` v3 (`17.47 Q`, `#274–294`)
*(Code: [phase3_ghz/step4_ghz5_v2_verify_and_submit.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/step4_ghz5_v2_verify_and_submit.py) · Full report: [GHZ5_V2_V3_REPORT.md](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/results/phase3_ghz/GHZ5_V2_V3_REPORT.md))*
- Mapped `|11⟩ ↔ |20⟩` at `φ_CZ ≈ 0.0785` (`α₀ = -212.9 MHz`, `#274–282`), proved `Q1` `2.04 MHz` coherence revival across `CZ(0,1)` (`#283–286`, `#288` → `F' = 0.644`), then interleaved `Q2 + Q3 + CZ(0,1)` inside `Q1`'s `511 ns` window (`#289–294`, `789.8 ns`, `11 ops`, zero idle, `r_ctrl1 = 1.006`, `Q1` flips `5.33%`) → **`ghz5 F' = 0.746`**, **`SCORE = 324.32` (#1 overall!)**.

---

## Next Strategic Priorities (Securing #1 Before Sunday 12:00)

Current lead: **Us `324.32`** vs **`#2 G.M.O.` `299.37`** (`+24.95` pts; `G.M.O.` has `ghz5 = 0.752`, `w5 = 0.571`, `Q = 99.2`).

1. **Test `(Q0, Q1)` Correlated Dephasing / Decoherence-Free Subspace & Mid-Circuit `Q0` Echo (`~1–2 Q` diagnostic → potential `ghz5 F' = 0.82–0.90`!):**
   - Test a 2-qubit Bell-state parity probe (`|00⟩+|11⟩` vs `|01⟩+|10⟩`) and/or a midpoint `Q0` spin echo (`X(Q0)` at `t ≈ 395 ns`) to see if we can cancel `Q0`'s `T2* = 7.4 µs` slow dephasing + `(Q0, Q1)` correlated noise, pushing `ghz5 F'` past `0.85` (`+30 to +45` live pts!).
2. **Maximize the Unpenalized `175`-Point Discovery Report (`~0.5 Q` `(2, 3)` check + `0 Q` submit):**
   - Run a 2-query check (`~0.5 Q`) on `(2, 3)` coupling with `Q0 = |0⟩` so `coupled_pairs` is 100% airtight, finalize [results/discovery_report_draft.json](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/results/discovery_report_draft.json) with all discovered parameters and non-textbook laws (`(0,3)` pure-`ZZ` `g_03 ≈ 0`, `Q1` `2.04 MHz` revival, `(Q0, Q1)` correlated dephasing, `Q0` readout decay), and submit via free `dev.submit_discovery(...)`.
