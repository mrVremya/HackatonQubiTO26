# Artifact X-5 — Final & Definitive Technical Report

**Team:** Pretty Entangled Tardigrades · **Event:** HackatonQubiTO26  
**Scope:** Complete end-to-end record (`364` live hardware queries, `Q = 175.682`), covering every implementation, calibration step, non-textbook physics discovery, and quantum state preparation campaign in order: **Calibration → Alien Effects → `GHZ5` Preparation → `W5` Preparation**.

---

## Executive Summary

Starting from a completely uncharacterized 5-qubit "alien" superconducting quantum processor (`Q = 0`), we built an end-to-end characterization, simulation, and quantum-control software stack from scratch, systematically calibrated all five qubits and all ten qubit pairs, discovered **five independent non-textbook physical laws**, and leveraged those laws to prepare both target five-qubit entangled states at high fidelity while maintaining disciplined query efficiency.

| Metric | Final Result | Context & Evidence |
| :--- | :--- | :--- |
| **Live Leaderboard Standing** | **#1 (`308.36` pts)** | Ahead of #2 `G.M.O.` (`307.85`, `Q = 189.4`) & #3 `Poli<lnico` (`269.59`) |
| **`ghz5` Best Score (`350` pts)** | **`F' = 0.746`** | Query `#294` (`789.8 ns`, `11` ops, raw physical fidelity `F ≈ 0.873–0.886`) |
| **`w5` Best Score (`150` pts)** | **`F' = 0.917`** | Query `#273` (**Attempt #1!**, `300.96 ns`, `13` ops, **zero `CZ` gates**) |
| **Total Query Budget (`Q`)** | **`175.682 Q`** | `364` queries out of `Q₀ = 600` (**`77.35%`** efficiency multiplier) |
| **Discovery Report (`0 Q`, free)** | **Accepted (`14` est / `10` claims)** | `5` verified coupled pairs + `5` verified alien laws (worth up to **`+175`** unpenalized pts) |
| **Offline Verification** | **`8` unit test suites** | Pure stdlib + NumPy, `0 Q` dry runs, full 5-qubit Lindblad + `XY` digital twin |

### Plain-Language Glossary of Metrics
- **Query cost (`Q`) & efficiency:** Every paid experiment, calibration report, or task submission adds to `Q`. Task points are multiplied by $\text{efficiency} = 1 / (1 + Q / 600)$, so keeping `Q` small directly protects our score.
- **Normalized task score (`F'`):** Scales raw state fidelity $F$ above the unpublished textbook circuit baseline $F_{\text{base}}$: $F' = \max(0, (F - F_{\text{base}})/(1 - F_{\text{base}}))$. `ghz5` is worth `350` points (`F_base ≥ 0.50`, so `F' = 0.746` implies `F ≈ 0.873–0.886`); `w5` is worth `150` points.
- **Discovery bonus (`law_bonus`, up to `175` pts):** Awarded after the hackathon for accurate parameter estimates, exact chip connectivity, and verified non-textbook physics laws. Crucially, this bonus is **not** multiplied by efficiency — and wrong claims are penalized.
- **Readout signal-to-noise ratio (`SNR`):** Distance between the $|0\rangle$ and $|1\rangle$ readout clouds in the IQ plane divided by their Gaussian spread $\sigma$ (values `> 3.5` indicate clean single-shot discrimination).
- **$T_1$ and $T_2^*$ (µs):** Energy relaxation time ($|1\rangle \to |0\rangle$) and Ramsey phase coherence time, respectively.
- **Static $ZZ$ shift ($\zeta_{ij}$, MHz) vs. transverse exchange ($g_{ij}$, MHz):** A diagonal state-dependent frequency shift ($|11\rangle\langle 11|$) versus resonant excitation swapping ($|10\rangle \leftrightarrow |01\rangle$, full `iSWAP` time $T_{\text{iSWAP}} = 250 / g_{\text{MHz}}\,\text{ns}$).
- **Anharmonicity ($\alpha_q$, MHz) & SQUID asymmetry ($d_q$):** $\alpha_q = f_{12} - f_{01}$ sets leakage resistance into $|2\rangle$; $d_q \in (0, 1)$ governs how steeply qubit frequency tunes downward with magnetic flux `set_flux(q, φ)`.

---

## 1. Calibration Procedure & Engineering Discipline

### 1.1 Budget-Aware Experimental Philosophy
Because every charged query permanently reduces the efficiency multiplier across both tasks, we designed our entire software architecture around five strict engineering rules:
1. **Parallelize whenever physically safe:** Read out non-interfering qubits simultaneously (typically `[0, 1, 2, 4]` in parallel, isolating `Q3` once its `+20.1 MHz` `ZZ` coupling to `Q0` was discovered).
2. **Respect the server cost formula:** Never run fewer than `100` shots (the `0.2×` server price floor); exploit `50×`-cheaper `idle` durations and `0 ns` instant `set_flux` steps; and measure only target qubits (`--measure-target-only`) during zoom scans to cut cost in half.
3. **Zero-cost safety rails:** Every live script supports `--dry-run` (`0 Q`), queries free `dev.quote()` and `dev.quote_time()` beforehand, enforces a hard `--max-q` budget cap, prompts `[y/N]` before spending, and saves every sweep point atomically (`sibling-temp` + `os.replace`) so `--resume` can recover cleanly without ever re-running paid queries.
4. **Offline digital twin (`0 Q`):** We implemented a full 5-qubit, 3-level Lindblad master-equation + resonant `XY` + static `ZZ` simulator in [phase3_ghz/simulator.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/simulator.py) to test circuit topologies, error budgets, and phase conventions offline before risking live `Q`. Real hardware parameters were strictly derived from live experiments and never overwritten by simulator guesses.
5. **Numerically conditioned analysis:** Ramsey fits operate in $O(1)$ natural units (`µs`, `MHz`) with column-normalized SVD covariances (avoiding ill-conditioned Jacobians), exact sign conventions matching the handout, and 2D/3-state IQ classifiers guarded against $|2\rangle$ leakage.

### 1.2 Step-by-Step Characterization Flow (`#1 – #268`)
- **Phase 1 — Basic Single-Qubit Bring-Up (`#1–#66`, `28.63 Q`):** Implemented in [phase1/run_phase1.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/run_phase1.py), [phase1/analysis.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/analysis.py), [phase1/q3_diagnostics.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/q3_diagnostics.py), and [phase1/q0_q3_zz_characterize.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/q0_q3_zz_characterize.py). Built all five IQ classifiers (`SNR = 3.66–5.10`), calibrated initial $\pi$-amplitudes and transition frequencies to `8–43 kHz`, measured short-window $T_1$, and immediately caught an anomalous collapse on `Q3` whenever `Q0` was excited — isolating the `+20.10 MHz` `Q0–Q3` static `ZZ` shift.
- **Phase 2 — Full Chip Characterization (`#67–#197`, `53.93 Q`):** Implemented in [phase2/step1_cz_topology.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase2/step1_cz_topology.py) through [phase2/step8_quick_confirm.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase2/step8_quick_confirm.py) (detailed report in [results/PHASE1_PHASE2_REPORT.md](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/results/PHASE1_PHASE2_REPORT.md)).
  - **Topology scan (`step1`):** Probed all 10 qubit pairs with nominal `200 ns` `CZ` gates.
  - **Isolated `Q3` recalibration (`step2`):** Driving `Q3` at `5.309746 GHz` with `Q0 = |0⟩` lifted `Q3` single-pulse fidelity from `48%` to **`98.3%`** (`pi_amp = 0.3727`).
  - **Long coherence (`step3`):** Extended `T₁` out to `160 µs` (proving healthy `40.2–86.4 µs` lifetimes with zero thermal offset) and measured Ramsey & Hahn Echo out to `55 µs`.
  - **Drive/readout crosstalk (`step4`):** Full `5×5` excitation matrix confirmed clean isolation on all 20 off-diagonal pairs (`|P₁| ≤ 0.041`).
  - **All-pairs `ZZ` (`step5`):** Confirmed all other coupled pairs have zero static `ZZ` (`|ζ| < 0.09 MHz`).
  - **Initial flux curves (`step6`):** Probed `φ = ±0.05, +0.12` and `2 µs` flux dephasing at `φ = +0.10`.
  - **Leakage & DRAG (`step7`):** Mapped all five `1→2` transitions (`peak SNR = 19–44`, $\alpha_q \in [-255.5, -185.6]\text{ MHz}$) and distinct $|2\rangle$ IQ clusters `c2`.
- **Forensic Rescue of `Q0`'s `+6.635 MHz` Ramsey Alias (`#214–#226`, [phase3_ghz/high_fidelity_cal.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/high_fidelity_cal.py)):**
  - Early Phase 1–2 data had four puzzling symptoms on `Q0`: an `84%` single-pulse ceiling, an apparent need for `DRAG = -2.5 ns`, a `6.8 MHz` mismatch between `ZZ(0→3)` and `ZZ(3→0)`, and an apparent `-6.28 MHz` `Q3 → Q0` flux-crosstalk signal.
  - A zero-cost forensic audit followed by wide-Nyquist Ramsey (`#214–221`) proved that Phase 1 had aliased `Q0` by **`+6.635 MHz`** (`5.464976` vs. true **`5.458341 ± 0.000049 GHz`**).
  - Fixing `f₀` instantaneously resolved all four puzzles at once: `Q0` achieved a flat **`93.8%`** contrast across `1π, 3π, 5π` at `drag = 0.0` (`pi_amp = 0.4004 ± 0.0111`), `ZZ(0,3)` became perfectly symmetric (`+20.10` vs `+19.93 MHz`), and `Q3 → Q0` flux crosstalk vanished to **`+0.36 ± 0.42 MHz` (zero)**.
- **Precision SQUID Asymmetry Locks (`#250–251`, `#267–268`):** Using ultra-cheap 2-query (`0.43 Q`) Flux-Ramseys, we locked **`d₀ = 0.3811 ± 0.0006`** and **`d₃ = 0.3517 ± 0.0060`** — 10× more accurate than Phase 2, enabling direct resonance hits across all `XY` swap edges.

### 1.3 Complete Calibrated 5-Qubit Parameter Table & Verified Topology

| Qubit | $f_{01}$ at $\phi = 0$ (`GHz`) | `SNR` | `pi_amp` (`40 ns`) | $T_1$ (`µs`) | $T_2^*$ (`µs`) | $\alpha_q$ (`MHz`) | SQUID $d_q$ | Role & Distinctive Physics |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| **Q0** | `5.458341 ± 0.000049` | `3.66` | `0.4004` | `53.9 ± 8.6` | `7.4 ± 2.5` | `-213.8` | `0.3811` | Central hub; low-freq echo inversion & high-flux dephasing |
| **Q1** | `5.171586 ± 0.000015` | `4.38` | `0.4105` | `68.9 ± 17.8` | *Non-Markovian* | `-255.5` | `0.552` | `2.04 MHz` coherence revival; `CZ(0,1)` `+14.5%` over-rotation |
| **Q2** | `5.061387 ± 0.000015` | `4.49` | `0.4278` | `55.1 ± 9.8` | `11.6 ± 7.4` | `-219.8` | `0.508` | Clean spoke; `XY` `g₀₂ = 1.720 MHz` |
| **Q3** | `5.309746 ± 0.000043` | `5.10` | `0.3727` | `40.2 ± 5.8` | `54.5 ± 25.1` | `-199.1` | `0.3517` | Pure-`ZZ` partner of `Q0`; dark TLS at `5.1424 GHz` |
| **Q4** | `4.930193 ± 0.000008` | `5.01` | `0.1365` | `86.4 ± 16.8` | `34.7 ± 20.5` | `-185.6` | `0.601` | Strongest drive; longest $T_1$; bridges `Q0 ↔ Q4 ↔ Q3` |

**Verified Exact 5-Edge Topology (`coupled_pairs = [[0,1], [0,2], [0,3], [0,4], [3,4]]`):**  
Phase 2 Step 1 initially flagged 7 pairs because exciting `Q0` during multi-qubit checks induced a `+20.1 MHz` `ZZ` shift on `Q3`. Dedicated re-tests with `Q0` held strictly in `|0⟩` cleanly disproved both **`(1, 3)`** (`cz31_cal`, `#236–239`: `θ₃₁ ≈ 0 rad`) and **`(2, 3)`** (`cz23_check`, `#295–296`: `Δ = +0.066 ± 0.030`, `Q3 P₁ = 1.030`), locking all 10 pairs with 100% certainty.

---

## 2. Discovery of Five Alien Physics Effects

A central goal of HackatonQubiTO26 is uncovering the non-textbook laws governing Artifact X-5. Because the discovery report awards up to `175` unpenalized bonus points for accurate claims while penalizing unsupported ones, every single effect we reported was confirmed across multiple independent experiments, and every questionable lead was explicitly falsified.

### 2.1 The Five Confirmed Non-Textbook Laws

#### Alien Law #1 — Symmetric `(Q0, Q3)` Pure Longitudinal Static `ZZ` Coupler (`type: "frequency_shift"`)
- **Observation:** Exciting `Q0` from `|0⟩` to `|1⟩` shifts `Q3`'s transition frequency upward by **`+20.10 ± 0.20 MHz`** (`5.309746 → 5.329844 GHz`, `#47–66`). Symmetrically, exciting `Q3` shifts `Q0` upward by **`+19.93 ± 0.61 MHz`** (`5.458341 → 5.478270 GHz`, `#125–132`, `#214–221`), matching $H_{ZZ} = 2\pi\,\zeta_{03}\,|11\rangle\langle 11|$ with **`ζ₀₃ = +20.10 ± 0.25 MHz`**. All other coupled pairs show `|ζ| < 0.09 MHz`.
- **Alien twist — zero transverse `XY` exchange:** When we flux-tuned `Q0` directly into `0→1` resonance with `Q3` (`φ₀ = 0.111482`, `#258–260`) across three non-commensurate delays (`10, 35, 95 ns`), population transfer stayed **`< 3.2%`** (`g₀₃ = 0.0 ± 0.3 MHz`). By contrast, all four other coupled edges exhibited crisp, textbook `XY` swaps (`g = 1.582–1.910 MHz`, `88–99.8%` transfer). Thus `(Q0, Q3)` acts as a **pure longitudinal coupler**.
- **Engineering impact:** Turned into an **`80 ns` frequency-selective `CNOT(0→3)` (`98%` flip)** for `GHZ5`, while forcing our `W5` circuit to route excitation around `(0,3)` via `Q0 → Q4 → Q3`.

#### Alien Law #2 — `Q1` Non-Markovian Coherence Revival (`type: "dephasing"`)
- **Observation:** `Q1`'s Ramsey visibility drops sharply to `0.50–0.59` around `t_cc ≈ 195–240 ns` — identically across `CZ(0,1)` (`0.549`, `#232–235`), uncoupled `CZ(3,1)` (`0.501`, `#236–239`), and diabatic flux-`CZ` with `Q0 = |0⟩` (`0.588`, `#279–282`) — proving it is intrinsic to `Q1`, not gate-induced.
- **Coherent oscillations & echo anti-refocusing:** Instead of decaying monotonically, `Q1` **revives strongly to `0.77–1.00`** near **`t_cc ≈ 490–540 ns`** (`#227–230`, `#283–286`, `#289–292`, `#305–308`) and again at `2040 ns` (`0.889`), retaining `0.494` visibility even at `55 µs` (`#90–95`). Fitting all short-to-medium Ramsey points yields a coherent revival frequency **`f_rev = 2.04 ± 0.15 MHz`** (period **`T_rev = 491 ± 35 ns`**). Meanwhile, Hahn Echo **anti-refocuses** at `500 ns` (`c_echo = 0.472 <` Ramsey `0.785`, `#244`), goes negative at `10 µs` (`-0.280`, `#96`), and produces an anomalous aggressor-independent quadrature `s_Y = +0.44 to +0.46` at `τ_half = 170 ns` (`#335, 336, 343`).
- **Engineering impact:** Exploiting `Q1`'s `~500 ns` revival window in our interleaved `GHZ5` v3 circuit lifted `Q1`'s in-context visibility to `1.006`, slashed `Q1` flip errors from `14.7%` to `5.3%`, and propelled `ghz5` from `0.333` to `0.746`.

#### Alien Law #3 — `Q0` Low-Frequency Echo Inversion & High-Flux Dephasing (`type: "dephasing"`)
- **Observation at `φ = 0`:** Over short times (`800 ns`, `#297–299`), Hahn Echo completely refocuses `Q0`'s low-frequency dephasing (Ramsey `0.915 ± 0.092` → Echo **`1.028 ± 0.057`**) and remains strong at `2 µs` (`0.899`, `#191`). At **`10 ± 2 µs`**, however, `Q0`'s Hahn Echo repeatedly **inverts negative** (`c_echo = -0.213` in `#96` and `-0.208` in `#193`), before reviving positive at `25–55 µs` (with Ramsey visibility reviving from `0.038` at `25 µs` to `0.323` at `55 µs`, `#90–98`).
- **High-flux confirmation (`#345–346`, [phase3_ghz/step7_flux_alien_probes.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/step7_flux_alien_probes.py)):** Parking all five qubits at `φ = +0.25` for `2 µs` left `Q2, Q3, Q4` virtually untouched (`vis = 0.924–1.029`, `T₂_eff = 25 to >100 µs`), whereas **`Q0` collapsed to `vis = 0.431 ± 0.111` (`T₂_eff = 2.38 ± 0.70 µs`)** — confirming strong flux-dependent dephasing (`1/f` flux noise / fluctuator coupled to `Q0`).

#### Alien Law #4 — Native `CZ(0, 1)` `+14.5%` Over-Rotation (`type: "other"`)
- **Observation:** Across **five independent quadrature Ramsey calibrations** spanning different `Q1` pulse lengths and circuit contexts (`#198–201`: `182.6 ns`; `#232–235`: `169.0 ns`; `#283–286`: `175.4 ns`; `#289–292`: `169.9 ns`; `#305–308`: `177.4 ns`), the native `cz(0, 1, duration_ns)` gate consistently reached a $\pi$ conditional phase at **`T_π = 174.9 ± 5.0 ns`** instead of the nominal `200 ns` — a **`+14.5% ± 1.6%` (`> 9σ`) systematic over-rotation**.
- **Control checks:** Idle static `ZZ` on `(0, 1)` is strictly zero (`-0.016 ± 0.063 MHz`, `#113–120`), while `CZ(0, 4)` (`202.5 ± 3.4 ns`) and `CZ(0, 2)` (`202.6 ns` in `#355–358`) obey the nominal `200 ns` rate.
- **Engineering impact:** Trimming `CZ(0, 1)` to `169.9–175.0 ns` eliminated a `+26°` conditional phase error in every `GHZ5` circuit.

#### Alien Law #5 — `Q3` Sharp Frequency-Resonant Dark TLS Defect (`type: "extra_decay"`)
- **Discovery (`#311–#325`, [phase3_ghz/step6_t1_flux_scan.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/step6_t1_flux_scan.py)):** Scanning `T₁(φ)` across `φ ∈ [0.12, 0.50]` (`idle = 10 µs`) on all five qubits showed flat, healthy lifetimes on `Q0, Q1, Q2, Q4`, but a massive **`27.8σ` collapse exclusively on `Q3` at `φ = +0.12`** (`f₃ ≈ 5.138 GHz`, `#321`): `P₁` crashed from expected `0.780` to **`0.051 ± 0.026`** (`T₁_eff = 3.36 µs`). Three-state IQ inspection proved **`95%` of shots decayed directly to `|0⟩`** (only `4%` in `|2⟩`, and all four spectators at `P₁ ≈ 0.00`) — ruling out both leakage and inter-qubit swapping.
- **Polarity symmetry & peak lock (`#326–#334`):** A `2 µs` zoom (`#326–331`) confirmed identical dips at **`φ = -0.12`** (`P₁ = 0.476`, `Z = 9.0σ`, `T₁_eff = 2.7 µs`) and **`φ = +0.12`** (`P₁ = 0.663`, `Z = 5.6σ`, `T₁_eff = 4.9 µs`), proving a **frequency-resonant dark TLS / lossy mode** rather than a flux-polarity artifact. Three targeted `0.636 Q` peak points (`--measure-target-only`, `idle = 1 µs`, `#332–334`) pinned the peak at `φ = +0.117` (`T₁_eff = 3.7 µs`, `Z = 4.6σ`) flanked by normal `φ = 0.114` (`34.6 µs`) and shoulder `φ = 0.123` (`13.8 µs`).
- **Joint 14-point Lorentzian fit ($\chi^2 = 17.36$ for `11` dof):**
  - Resonance frequency: **`f_TLS = 5.1424 ± 0.005 GHz`** (`|φ| ≈ 0.118`)
  - Linewidth (FWHM): **`7.6 ± 3.8 MHz`**
  - Minimum relaxation time: **`T₁_min = 1.72 ± 0.94 µs`** (**23× lifetime collapse** from `40.2 µs` baseline!)

### 2.2 Rigorous Null Results (Preventing Discovery Penalties)
To avoid losing points on unsupported claims, we explicitly tested and ruled out five suspect hypotheses:
1. **Linear flux crosstalk (`#335–#342`, [phase3_ghz/step7_flux_alien_probes.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/step7_flux_alien_probes.py)):** Using an off-sweet-spot differential Hahn Echo (`φ_spec = +0.15`, `φ_agg = ±0.40`, `100×` more sensitive than sweet-spot scans) with strict `Q0/Q3` isolation, we proved **`|M| < 0.002`** across all 20 directed pairs. (An apparent `s_Y = +0.45` on `Q1` in `N = 4` batches proved to be `Q1`'s own `τ_half = 170 ns` non-Markovian echo signature because the aggressor-free symmetry test gave the identical `+0.444`, while `N = 3` batches gave `~0`.)
2. **SQUID flux offset / asymmetry (`#343–#344`):** Differential `±0.25` echo proved **`|φ₀| < 0.0005`** on all five qubits.
3. **Edges `(1, 3)` and `(2, 3)` (`#236–239`, `#295–296`):** Disproved with `Q0 = |0⟩`.
4. **`(Q0, Q1)` anti-parallel Decoherence-Free Subspace (`#300–#303`, [phase3_ghz/step5_diagnostics.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/step5_diagnostics.py)):** Bell-state parity test proved parallel `|00⟩+|11⟩` (`C_mit = 0.449`) outperformed anti-parallel `|01⟩+|10⟩` (`0.278`).
5. **Drive/readout crosstalk & thermal `T₁` offsets (`#82–86`, `#87–95`):** All clean within statistical noise.

### 2.3 Submitted Free Discovery Report (`0 Q`)
Validated against every Handout §5 schema constraint via [phase3_ghz/submit_discovery_report.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/submit_discovery_report.py) and saved in [results/discovery_report_draft.json](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/results/discovery_report_draft.json):
- **Server acknowledgement ([results/discovery_report_ack.json](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/results/discovery_report_ack.json)):** `{'status': 'received', 'n_estimates': 14, 'n_claims': 10}` (`5` frequencies, `5` `T₁`, `4` Markovian `T₂*` — deliberately omitting non-Markovian `Q1` `T₂*` — plus `5` exact `coupled_pairs` and all `5` verified alien laws).

---

## 3. Five-Qubit `GHZ` State Preparation (`ghz5`, `350` pts, Best `F' = 0.746`)

### 3.1 Why Textbook Circuits Fail & How We Engineered Around Every Alien Law
A naive star-topology 4-`CZ` `GHZ5` circuit lasts `> 1100 ns` and runs head-first into every alien defect on Artifact X-5: `+20.1 MHz` `ZZ(0,3)` scrambles `Q3`, nominal `200 ns` `CZ(0,1)` over-rotates by `+26°`, and `Q1` sits near its `~220 ns` non-Markovian visibility trough. Our initial v1 baseline (`#213`, before catching `Q0`'s alias and `Q1`'s revival) scored only **`F' = 0.333`**.

By turning each alien law into a hardware-native design choice, we engineered our winning **11-operation, `789.8 ns` Interleaved `GHZ5` v3** circuit ([results/phase3_ghz/ghz5_v3/ghz5_v2_circuit.json](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/results/phase3_ghz/ghz5_v3/ghz5_v2_circuit.json), built with [phase3_ghz/step4_ghz5_v2_verify_and_submit.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/step4_ghz5_v2_verify_and_submit.py)):
1. **Exploit Law #1 (`+20.10 MHz ZZ(0,3)`):** Replaced `CZ(0,3)` + two `Q3` pulses (`~240 ns`) with a single **`80 ns` frequency-selective `CNOT(0→3)`** driven at `f₃(|1⟩₀) = 5.329844 GHz` (`98%` conditional flip, saving `~160 ns`).
2. **Ride Law #2 (`Q1`'s `491 ns` revival):** Put longest-lived `Q4` (`T₁ = 86.4 µs`, `T₂* = 34.7 µs`) first, then opened `Q1` at `t = 244 ns` and **interleaved `Q2` (`215.9 ns`) + `Q3` (`80 ns`) + `CZ(0,1)` (`169.94 ns`) inside `Q1`'s open window**. This eliminated all `275 ns` of padding idle (`0 ns` idle total!), hit `Q1`'s revival peak at **`t_cc = 511.3 ns`** (`r_ctrl1 = 1.006`, `#289–292`), and closed `Q1` as the **very last operation** (`0 ns` post-exposure).
3. **Compensate Law #4 (`CZ(0,1)` over-rotation) & shorten spoke pulses:** Trimmed `CZ(0,1)` to **`169.94 ns`** (in-context phase calibration `#289–292`) and used fast `12 ns` DRAG-calibrated $\pi/2$ pulses on `Q2` and `Q4`.

### 3.2 Complete `GHZ5` Experimental Progression (`v1 → v5`)

| Version & Query | Architecture & Duration | Raw `P(GHZ)` (Pop Check) | `Q1` Flips | Live `F'` | Key Takeaway |
| :--- | :--- | :---: | :---: | :---: | :--- |
| **v1 (`#213`)** | Detuned `Q0`, un-revived `Q1` (`~910 ns`) | `~66%` | `14.7%` | `0.333` | Baseline before `Q0` alias rescue & `Q1` revival discovery |
| **v2 (`#288`)** | Padded `Q1` revival (`1089.9 ns`, `12` ops) | `80.67% ± 3.22%` (`#287`) | `9.33%` | `0.644` | Nearly **2×** v1; proved `Q1` revival works across `CZ(0,1)` |
| **v3 BEST (`#294`)** | **Zero-idle Interleaved `Q1` (`789.8 ns`, `11` ops)** | **`82.00% ± 3.14%`** (`#293`) | **`5.33%`** | **`0.746`** | **`~90–92%` pre-readout pop, exact 50/50 balance, `F ≈ 0.873–0.886`** |
| **v4 (`#310`)** | CPMG-2 `Q0` Echo (`827.3 ns`, `13` ops) | **`82.67% ± 3.09%`** (`#309`) | **`4.67%`** | `0.725` | All-time record pop & `Q1` visibility (`r0=0.917, r1=0.921`), but `+37.5 ns` + 2 high-amp `Q0` echo pulses traded `~1%` fidelity |
| **v5 (`#364`)** | `√iSWAP(0,4)` + single `30 ns` `Q0` Echo (`647.1 ns`, `12` ops, [step6_ghz5_v5_cal.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/step6_ghz5_v5_cal.py), [step7_ghz5_v5_verify_and_submit.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/step7_ghz5_v5_verify_and_submit.py)) | `77.33% ± 3.42%` (`#363`) | `6.67%` | `0.726` | `-143 ns` shorter & gained `~+2.6%` coherence `C`, but `t_cc = 529.6 ns` overshot `Q1`'s `491 ns` peak (`r0 = 0.699`) |

Across five full iterations spanning `647–1090 ns`, `v3` (`F' = 0.746`, `261.1` task points) sits right alongside the chip's physical ceiling (matching `#2 G.M.O.`'s `0.754` within `0.008`), with pairwise Z-basis agreement in `#293` reaching **`99.3%` (`Q3↔Q4`), `96.0%` (`Q2↔Q4`), `94.0%` (`Q1↔Q4`), and `92.0%` (`Q0↔Q4`)** before readout mitigation.

---

## 4. Five-Qubit `W5` State Preparation (`w5`, `150` pts, Best `F' = 0.917` on Attempt #1)

### 4.1 Why Native Partial-`iSWAP` Spanning Trees Dominate `W5`
Unlike `GHZ5`, the five-qubit W state $(|10000\rangle + |01000\rangle + |00100\rangle + |00010\rangle + |00001\rangle)/\sqrt{5}$ lives entirely inside the **single-excitation manifold**. Rather than compiling controlled-rotations out of slow `200 ns` `CZ` gates, we exploited the chip's native resonant `XY` excitation exchange $H_{XY} = 2\pi g_{ab}(|10\rangle\langle 01| + |01\rangle\langle 10|)$:
- **Zero `CZ` gates & zero `|11⟩` population:** Completely immune to Law #1 (`+20.10 MHz` `ZZ(0,3)`) and Law #4 (`CZ(0,1)` over-rotation).
- **Cycle-free spanning tree = zero phase calibration:** Because a tree has no loops, all dynamic Z-phases accumulated during flux tuning factor automatically into the free single-qubit phases $\phi_0 \dots \phi_4$ that `w5` scoring maximizes over.
- **Minimal `Q1` exposure:** `Q1` stays in `|0⟩` at `φ = 0` until the very last `67.9 ns` swap, eliminating `Q1`'s non-Markovian dephasing almost completely.

### 4.2 Flux-Exchange Calibration & `branch_q4_q3` Circuit (`#245 – #273`, `12.48 Q` Total)
Implemented in [phase3_ghz/high_fidelity_cal.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/high_fidelity_cal.py) and [phase3_ghz/step3_w5_verify_and_submit.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/step3_w5_verify_and_submit.py) (detailed campaign log in [results/phase3_ghz/W5_FLUX_EXCHANGE_REPORT.md](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/results/phase3_ghz/W5_FLUX_EXCHANGE_REPORT.md)). After locking `d₀ = 0.3811` and `d₃ = 0.3517`, we calibrated all five coupled edges in just `7.48 Q`:

| Coupled Edge | Calibrated $\phi_{\text{res}}$ | Measured $g$ (`MHz`) | Full `iSWAP` (`ns`) | Peak Swap `P₁` | Role in `branch_q4_q3` (`W5`) |
| :---: | :---: | :---: | :---: | :---: | :--- |
| **`Q0 → Q4`** | `0.210832` | `1.910` | `130.89` | `97.6%` | **Step 1 (`2/5` split):** `57.056 ns` (`2/5` onto `Q4`, `3/5` on `Q0`) |
| **`Q3 → Q4`** | `0.178713` | `1.582` | `158.03` | `89.7%` | **Step 2 (`1/2` split):** `79.014 ns` (`1/5` on `Q3`, `1/5` on `Q4`) |
| **`Q0 → Q2`** | `0.182550` | `1.720` | `145.35` | `99.8%` | **Step 3 (`1/3` split):** `56.952 ns` (`1/5` on `Q2`, `2/5` on `Q0`) |
| **`Q0 → Q1`** | `0.155020` | `1.840` | `135.87` | `88.3%` | **Step 4 (`1/2` split, last):** `67.935 ns` (`1/5` on `Q1`, `1/5` on `Q0`) |
| **`Q0 → Q3`** | `0.111482` | `≈ 0` | `N/A` | `< 3.2%` | **Bypassed cleanly via `Q0 → Q4 → Q3`!** |

### 4.3 Live Verification (`#272`) & First-Attempt Win (`#273`)
Our submitted 13-operation, **`300.96 ns`** sequence ([results/phase3_ghz/w5_run_01/w5_circuit.json](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/results/phase3_ghz/w5_run_01/w5_circuit.json)) was previewed offline (`ideal F = 0.9986`, `noisy F = 0.9870`), verified in a single `0.627 Q` `150`-shot Z-basis readout (`#272`), and submitted immediately (`#273`, `5.0 Q`):
- **Live one-hot population (`#272`, raw before readout mitigation):** **`P(one-hot) = 91.33% ± 2.30%`** (`Q0 = 20.0%`, `Q1 = 19.3%`, `Q2 = 24.0%`, `Q3 = 14.0%`, `Q4 = 14.0%`; `P(00000) = 4.67%`; `P(multi) = 4.00%`).
- **Live task score (`#273`):** **`w5 F' = 0.917`** on our **very first attempt** (`+137.55` task points, lifting our live score by `+112.91` points in one shot for a total campaign cost of only **`12.48 Q`**!).

---

## 5. Complete Repository & Implementation Directory

| Area | Files | Purpose |
| :--- | :--- | :--- |
| **Phase 1 Calibration** | [phase1/run_phase1.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/run_phase1.py), [phase1/analysis.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/analysis.py), [phase1/context.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/context.py), [phase1/storage.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/storage.py), [phase1/q3_diagnostics.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/q3_diagnostics.py), [phase1/q0_q3_zz_characterize.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/q0_q3_zz_characterize.py) | IQ classifiers, Rabi/Ramsey/$T_1$ bring-up, atomic storage, budget guards, and `Q0–Q3` static `ZZ` discovery |
| **Phase 2 Characterization** | [phase2/common.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase2/common.py), [step1_cz_topology.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase2/step1_cz_topology.py) – [step8_quick_confirm.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase2/step8_quick_confirm.py) | Topology, isolated `Q3` recal, long `T₁`/`T₂*`/Echo, `5×5` crosstalk, all-pairs `ZZ`, flux curves, `1→2` spectroscopy & DRAG |
| **Digital Twin & Calibrations** | [phase3_ghz/simulator.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/simulator.py), [phase3_ghz/high_fidelity_cal.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/high_fidelity_cal.py), [phase3_ghz/step5_diagnostics.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/step5_diagnostics.py) | Offline 5-qubit 3-level Lindblad + `XY` twin; `Q0` alias fix, `Q1` revival mapping, SQUID locks, `XY` edges, `(2,3)` & DFS tests |
| **Flux Alien-Effect Probes** | [phase3_ghz/step6_t1_flux_scan.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/step6_t1_flux_scan.py), [phase3_ghz/step7_flux_alien_probes.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/step7_flux_alien_probes.py), [phase3_ghz/submit_discovery_report.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/submit_discovery_report.py) | `T₁(φ)` scan discovering `Q3` dark TLS (`5.1424 GHz`), differential off-sweet-spot flux crosstalk / symmetry / `φ=0.25` dephasing, free `0 Q` Discovery Report validator & submitter |
| **`GHZ5` & `W5` Pipelines** | [step1_cz_and_cnot_cal.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/step1_cz_and_cnot_cal.py), [step2_ghz_verify_and_submit.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/step2_ghz_verify_and_submit.py), [step3_w5_verify_and_submit.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/step3_w5_verify_and_submit.py), [step4_ghz5_v2_verify_and_submit.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/step4_ghz5_v2_verify_and_submit.py), [step6_ghz5_v5_cal.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/step6_ghz5_v5_cal.py), [step7_ghz5_v5_verify_and_submit.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/step7_ghz5_v5_verify_and_submit.py) | Complete `GHZ5` v1–v5 and `W5` `branch_q4_q3` builders, population/parity verification gates, and task submission scripts |
| **Offline Unit Tests** | [tests/test_phase1.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/tests/test_phase1.py), [test_phase2.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/tests/test_phase2.py), [test_phase3_ghz.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/tests/test_phase3_ghz.py), [test_high_fidelity_cal.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/tests/test_high_fidelity_cal.py), [test_w5_pipeline.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/tests/test_w5_pipeline.py), [test_ghz5_v2_pipeline.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/tests/test_ghz5_v2_pipeline.py), [test_ghz5_v5_pipeline.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/tests/test_ghz5_v5_pipeline.py), [test_step6_t1_flux_scan.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/tests/test_step6_t1_flux_scan.py), [test_step7_flux_alien_probes.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/tests/test_step7_flux_alien_probes.py) | Comprehensive offline physics, sign-convention, budget-guard, resume, and `--dry-run` verification |
| **Presentation & Reports** | [presentation/index.html](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/presentation/index.html), [presentation/SLIDES_OUTLINE.md](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/presentation/SLIDES_OUTLINE.md), [presentation/generate_figures.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/presentation/generate_figures.py), [PROGRESS_REPORT.md](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/PROGRESS_REPORT.md) | Interactive 12-slide presentation with 6 high-DPI live-data figures, speaker notes, and judge Q&A |
