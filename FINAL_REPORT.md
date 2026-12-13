# Decoding Artifact X-5: Final & Definitive Technical Report

**Team:** Pretty Entangled Tardigrades · **Event:** HackatonQubiTO26  
**Final Standing:** **#1 Live (`308.36` pts)** · **`ghz5 F' = 0.746`** (`#294`) · **`w5 F' = 0.917`** (`#273`, Attempt #1) · **`Q = 175.682`** across `364` queries (`77.35%` efficiency) · **Free Discovery Report Accepted (`0 Q`, `14` estimates / `10` claims, up to `+175` unpenalized bonus points)**

---

## How to Read This Report

This report tells the complete story of how we characterized an unknown 5-qubit "alien" quantum processor from scratch (`Q = 0`) and turned its non-textbook physics into high-fidelity 5-qubit entangled states. Rather than listing isolated numbers, each section explains the **logical chain of reasoning connecting every step to the next**: what question we asked, why we chose a specific experiment, what unexpected result appeared, how we tested and falsified competing explanations, and how each discovery shaped the next implementation.

The report follows four chapters in order:
1. **Calibration Procedure** — building a trustworthy physical map under a strict query budget.
2. **Discovery of Alien Effects** — following anomalies, falsifying mirages, and proving five non-textbook laws.
3. **`GHZ5` State Preparation** — iteratively turning every alien law into a circuit-design advantage.
4. **`W5` State Preparation** — designing a native flux-exchange spanning tree structurally immune to the chip's defects.

---

## 1. Calibration Procedure: From a Black Box to a Verified Physical Map

### 1.1 Starting Constraints & Why We Built Safety Rails First
When the chip opened at `Q = 0`, we knew almost nothing: five scrambled qubit labels (`0–4`), approximate `0→1` transition frequencies at zero flux, unknown connectivity, unknown drive strengths, unknown coherence times, and raw complex `(I, Q)` readout points with no pre-classified bits. Crucially, every paid query permanently shrinks the global efficiency multiplier $\text{efficiency} = 1 / (1 + Q / 600)$, while `100` shots is the server's cost floor (`0.2×`), `idle` waits are `50×` cheaper than pulses, and `set_flux` is instantaneous and free in time.

**Logical design decision:** Before touching the live chip, we engineered our entire software pipeline ([phase1/context.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/context.py), [phase1/storage.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/storage.py), [phase2/common.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase2/common.py)) around five discipline rules:
- **Parallelize independent qubits** in a single shot to divide query cost by up to `4–5×`.
- **Never spend blindly:** Every script quotes its exact cost and simulation time for free (`dev.quote()`, `dev.quote_time()`), supports a zero-cost `--dry-run`, enforces a `--max-q` cap, and asks for `[y/N]` confirmation.
- **Never repeat paid work:** Every single sweep point is written atomically to disk so `--resume` recovers seamlessly from any interruption.
- **Simulate before spending:** We built a full offline 5-qubit, 3-level Lindblad + resonant `XY` + static `ZZ` digital twin ([phase3_ghz/simulator.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/simulator.py)) and `8` offline unit-test suites (`tests/`) to verify math, sign conventions, and circuit fidelity at `0 Q` — while strictly forbidding simulator parameters from ever overwriting live hardware calibrations.

### 1.2 Step 1 → Step 2: Building a Readout Ruler Without Knowing `|1⟩` (`#1–#32`)
The first chicken-and-egg problem on any superconducting chip is readout classification: you cannot measure `P(|1⟩)` until you know where the `|1⟩` IQ cloud sits, and you cannot prepare `|1⟩` until you calibrate a $\pi$-pulse.

We broke this circularity in [phase1/run_phase1.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/run_phase1.py) and [phase1/analysis.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/analysis.py) through a clean bootstrap sequence:
1. Measure all five qubits with **no pulses** to establish each qubit's ground-state cloud center $c_0$ and Gaussian spread $\sigma_0$.
2. Run a **parallel coarse Rabi amplitude sweep** at the approximate frequencies and project each qubit's 2D mean IQ trajectory onto its principal axis of variation anchored at $c_0$. This fits the oscillation period and locates an approximate $\pi$-amplitude *before* any `|1⟩` classifier exists.
3. Measure the excited cloud at that $\pi$-amplitude to locate $c_1$. Because a slightly detuned initial pulse can leave a bimodal mixture of `|0⟩` and `|1⟩` shots, we added a **guarded 2-component Expectation-Maximization (EM)** step that extracts the true $c_1$ cluster while verifying it does not drift into $|2\rangle$ leakage.
4. With $(c_0, c_1, \sigma)$ calibrated (`SNR = 3.66–5.10`), every shot $z_s = I_s + i Q_s$ is projected onto the $c_0 \to c_1$ axis ($x_s = \operatorname{Re}[(z_s - c_0)\overline{(c_1 - c_0)}] / |c_1 - c_0|^2$). Taking the mean $\bar{x}$ yields an **unbiased linear population estimator** (`p1_proj`) immune to symmetric Gaussian overlap at any SNR, while thresholding $x_s > 0.5$ gives single-shot bits (`states`) for joint 5-qubit bitstrings.
5. Finally, we ran **quadrature Ramsey sweeps** (both `X` and `Y` closing pulses, fitted in well-conditioned `µs` / `MHz` natural units with SVD covariances) to lock transition frequencies to `8–43 kHz` and measure initial $T_1$ and $T_2^*$.

### 1.3 Step 2 → Step 3: Why `Q3` Collapsed in Parallel — and How That Changed Every Future Experiment (`#33–#66`)
Immediately after Phase 1, an unmistakable puzzle appeared: `Q1, Q2, Q4` reached healthy Rabi contrast, yet **`Q3` collapsed unpredictably** (`P₁ ≈ 0.48` with distorted fringes).

- **Hypothesis:** Because all five qubits were driven simultaneously, perhaps `Q3` itself was fine, and *one of its neighbors* was shifting `Q3` whenever that neighbor was excited.
- **Test 1 — Isolation ([phase1/q3_diagnostics.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/q3_diagnostics.py), `#33–#38`):** We excited `Q3` completely alone with all other qubits left in `|0⟩`. Immediately, `Q3`'s collapse vanished and its single-pulse contrast jumped toward `100%`! This proved the disturbance came from a spectator qubit.
- **Test 2 — Spectator identification (`#39–#46`):** To find *which* qubit caused it, we measured `Q3` while exciting `Q0, Q1, Q2, Q4` one at a time. Exciting `Q1, Q2,` or `Q4` had zero effect; exciting **`Q0` alone** shifted `Q3` completely off resonance.
- **Test 3 — Exact `Q0–Q3` characterization ([phase1/q0_q3_zz_characterize.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/q0_q3_zz_characterize.py), `#47–#66`):** Running targeted `Q3` spectroscopy and Ramsey with `Q0 = |0⟩` vs. `Q0 = |1⟩` locked `f₃(|0⟩₀) = 5.309746 ± 0.000043 GHz` and `f₃(|1⟩₀) = 5.329844 ± 0.000197 GHz` — our first confirmed alien effect (**`+20.10 ± 0.20 MHz` static `ZZ`**).

**Logical consequence for all of Phase 2:** From this moment on, we **never** excited `Q0` and `Q3` simultaneously during characterization. Every Phase 2 sweep (`T₁`, `T₂*`, Hahn Echo, `1→2` spectroscopy, flux curves) split cleanly into two isolated groups — **`[0, 1, 2, 4]` in parallel** and **`[3]` isolated** — preserving speed while eliminating `ZZ` cross-contamination.

### 1.4 Step 3 → Step 4: Full Chip Characterization in Phase 2 (`#67–#197`)
With `Q0/Q3` isolation in place, we systematically mapped every standard physical axis of the chip ([results/PHASE1_PHASE2_REPORT.md](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/results/PHASE1_PHASE2_REPORT.md)):
1. **Coupling topology ([phase2/step1_cz_topology.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase2/step1_cz_topology.py), `#67–#76`):** Tested nominal `200 ns` `CZ` gates across all 10 pairs.
2. **Isolated `Q3` recalibration ([phase2/step2_q3_recal.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase2/step2_q3_recal.py), `#77–#81`):** Recalibrating `Q3` at `5.309746 GHz` with `Q0 = |0⟩` dropped its `π`-amp from `0.484` to `0.3727` and lifted its isolated flip fidelity to **`98.3%`**.
3. **Drive/readout crosstalk ([phase2/step4_crosstalk_scan.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase2/step4_crosstalk_scan.py), `#82–#86`):** Exciting each qubit individually while reading all five proved all 20 off-diagonal pairs were clean (`|P₁| ≤ 0.041`).
4. **Long coherence ([phase2/step3_coherence_long.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase2/step3_coherence_long.py), `#87–#112`):** Extending `T₁` delays out to `160 µs` resolved suspicious Phase-1 `T₁` fit offsets (proving zero thermal pumping and healthy lifetimes `40.2–86.4 µs`), while Ramsey and Hahn Echo out to `55 µs` revealed clean decay on `Q2, Q3, Q4` — and a shocking **negative Hahn Echo inversion at `10 µs` on both `Q0` (`-0.213`) and `Q1` (`-0.280`)**!
5. **All-pairs static `ZZ` ([phase2/step5_zz_all_pairs.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase2/step5_zz_all_pairs.py), `#113–#132`):** Confirmed every pair except `(Q0, Q3)` had zero static `ZZ` (`|ζ| < 0.09 MHz`).
6. **Initial flux probe ([phase2/step6_flux_probe.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase2/step6_flux_probe.py), `#133–#160`):** Measured SQUID asymmetries $d_q$ at `φ = ±0.05, +0.12`, checked `2 µs` dephasing at `φ = +0.10`, and scanned `5×5` sweet-spot flux crosstalk.
7. **Anharmonicity & DRAG ([phase2/step7_leakage_drag.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase2/step7_leakage_drag.py), `#161–#182`):** Mapped every qubit's `1→2` transition (`peak SNR = 19–44`, $\alpha_q \in [-255.5, -185.6]\text{ MHz}$) and calibrated distinct $|2\rangle$ IQ centers `c2`.

### 1.5 Step 4 → Step 5: The Forensic Rescue of `Q0` — Unifying Four Puzzles Into One Root Cause (`#214–#226`)
At the end of Phase 2, four strange anomalies all clustered on `Q0`:
1. `Q0`'s single $\pi$-pulse topped out at `83.8%` with an elongated IQ cloud.
2. Adding a huge `DRAG = -2.5 ns` miraculously boosted `Q0`'s `3π` excitation from `80%` to `95%`.
3. Measuring `ZZ` in the reverse direction (`Q3 → Q0`) gave **`+13.3 MHz`** instead of `+20.1 MHz` — a `6.8 MHz` asymmetry that violates $H_{ZZ} = 2\pi\zeta|11\rangle\langle 11|$!
4. Biasing `Q3` to `φ = +0.25` seemed to shift `Q0` by **`-6.28 MHz`** (apparent `Q3 → Q0` flux crosstalk).

**The critical deduction:** Rather than rushing to claim three separate alien laws on `Q0`, we noticed an astonishing numerical coincidence: the `ZZ` mismatch (`20.1 - 13.3 = +6.8 MHz`) matched the apparent `Q3 → Q0` flux shift (`-6.28 MHz`) in magnitude! If Phase 1's Ramsey sweep on `Q0` had **aliased across its Nyquist limit by `+6.6 MHz`**, then *one single calibration error* would simultaneously cause all four effects: driving `Q0` `6.6 MHz` off resonance caps single-pulse fidelity at `~84%`, makes negative DRAG act as an artificial frequency shift compensating the detuning, under-reports `ZZ(3→0)` by `6.6 MHz`, and injects a constant `6.6 MHz` phase ramp into flux-crosstalk measurements!

**Decisive test ([phase3_ghz/high_fidelity_cal.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/high_fidelity_cal.py), `#214–#226`):** A wide-Nyquist Ramsey on `Q0` immediately proved its true flux-0 frequency is **`5.458341 ± 0.000049 GHz`** — **exactly `6.635 MHz` lower** than Phase 1's aliased value! At the true frequency:
- `Q0` hit a flat **`93.8%`** contrast across `1π, 3π, 5π` at `drag = 0.0` (`pi_amp = 0.4004 ± 0.0111`).
- `ZZ(3→0)` immediately became **`+19.93 ± 0.61 MHz`**, matching `ZZ(0→3) = +20.10 MHz` to within `0.3σ`.
- `Q3 → Q0` flux crosstalk vanished to **`+0.36 ± 0.42 MHz` (zero)** at `0 Q` cost, saving us from a costly false discovery claim!

### 1.6 Step 5 → Step 6: Locking Exact 5-Edge Topology & Precision SQUID Curves (`#236–#296`)
Two final calibration refinements closed every loose end:
- **Refining the coupling graph:** Phase 2 Step 1 had flagged `7` pairs (including `(1, 3)` and `(2, 3)`). Reasoning that `Q0 = |1⟩` `ZZ` contamination could fake a conditional phase on `Q3`, we re-tested **`CZ(1, 3)`** (`#236–#239`: `θ₃₁ ≈ 0 rad`) and **`CZ(2, 3)`** (`#295–#296`: `Δ = +0.066 ± 0.030`, `Q3 P₁ = 1.030`) with `Q0` held strictly in `|0⟩`. Both were cleanly disproved, sealing the exact **5-edge topology**: **`[[0,1], [0,2], [0,3], [0,4], [3,4]]`**.
- **Precision SQUID locks (`#250–251`, `#267–268`):** Because Phase 2's detuned `Q0` had biased its SQUID fit to `d₀ ≈ 0`, we ran two ultra-cheap `0.43 Q` 2-query Flux-Ramseys that locked **`d₀ = 0.3811 ± 0.0006`** and **`d₃ = 0.3517 ± 0.0060`** — 10× tighter than Phase 2.

| Qubit | $f_{01}$ at $\phi = 0$ (`GHz`) | `SNR` | `pi_amp` (`40 ns`) | $T_1$ (`µs`) | $T_2^*$ (`µs`) | $\alpha_q$ (`MHz`) | SQUID $d_q$ |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Q0** | `5.458341 ± 0.000049` | `3.66` | `0.4004` | `53.9 ± 8.6` | `7.4 ± 2.5` | `-213.8` | `0.3811` |
| **Q1** | `5.171586 ± 0.000015` | `4.38` | `0.4105` | `68.9 ± 17.8` | *Non-Markovian* | `-255.5` | `0.552` |
| **Q2** | `5.061387 ± 0.000015` | `4.49` | `0.4278` | `55.1 ± 9.8` | `11.6 ± 7.4` | `-219.8` | `0.508` |
| **Q3** | `5.309746 ± 0.000043` | `5.10` | `0.3727` | `40.2 ± 5.8` | `54.5 ± 25.1` | `-199.1` | `0.3517` |
| **Q4** | `4.930193 ± 0.000008` | `5.01` | `0.1365` | `86.4 ± 16.8` | `34.7 ± 20.5` | `-185.6` | `0.601` |

---

## 2. Discovery of Alien Effects: Hypothesis, Falsification & Five Proven Laws

Every alien effect we discovered followed the same scientific discipline: **observe an anomaly → formulate competing hypotheses → run the cheapest decisive experiment to kill the wrong ones → fit quantitative parameters with honest error bars**.

### 2.1 Alien Law #1 — `(Q0, Q3)` Pure Longitudinal Static `ZZ` Coupler (`frequency_shift`)
- **How we found it:** Phase 1 revealed the symmetric `+20.10 ± 0.25 MHz` static `ZZ` shift (`#47–66`, `#125–132`, `#214–221`) while all other coupled pairs had `|ζ| < 0.09 MHz`. Later, when mapping resonant `XY` excitation swaps for `W5` using our precision SQUID curve `d₀ = 0.3811`, tuning `Q0` into resonance with `Q4`, `Q2`, and `Q1` immediately produced `88–99.8%` swaps (`g = 1.72–1.91 MHz`). Expecting the same on `(Q0, Q3)`, we tuned `Q0` to exact resonance with `Q3` (`φ₀ = 0.111482`, `#258–260`) at three non-commensurate delays (`10, 35, 95 ns`) — and saw **`< 3.2%` population transfer**!
- **Logical conclusion:** `(Q0, Q3)` has strong diagonal longitudinal coupling (`ζ₀₃ = +20.10 ± 0.25 MHz`) and **zero transverse `XY` coupling (`g₀₃ = 0.0 ± 0.3 MHz`)** — a pure longitudinal coupler.

### 2.2 Alien Law #2 — `Q1` Non-Markovian Coherence Revival (`dephasing`)
- **How we found it:** After our first `GHZ5` submission scored only `0.333`, diagnostics showed `Q1`'s Ramsey visibility collapsing to `0.549` across a `170–200 ns` `CZ(0,1)` gate (`#232–235`). Our **first hypothesis** was that the built-in `cz(0,1)` gate was defective and noisy.
- **How we falsified our own hypothesis:** We tested `Q1` across two completely different controls at the same `~200–240 ns` timescale: (1) an *uncoupled* `CZ(3,1)` (`#236–239`), which gave **`r = 0.501`**, and (2) a diabatic `|11⟩ ↔ |20⟩` flux-`CZ` with `Q0 = |0⟩` (`#279–282`), which gave **`r = 0.588`**. Seeing the exact same dip with no `cz(0,1)` gate proved the loss was **intrinsic to `Q1`**, not the gate!
- **The crucial paradox & breakthrough:** How could `Q1` lose half its coherence in `200 ns`, yet Phase 2 had measured `Q1` visibility still at `0.494` after **`55,000 ns`** (`#90–95`)? The only physical way coherence drops at `200 ns` yet persists at `55 µs` is **coherent non-Markovian oscillation (revival)**! Sweeping `Q1` out to `~500 ns` (`#227–230`, `#283–286`, `#289–292`) confirmed a striking revival back to **`r = 0.77–1.00`** at **`T_rev = 491 ± 35 ns`** (**`f_rev = 2.04 ± 0.15 MHz`**) and again at `2040 ns` (`0.889`), while Hahn Echo **anti-refocused** at `500 ns` (`c_echo = 0.472 <` Ramsey `0.785`, `#244`), inverted negative at `10 µs` (`-0.280`, `#96`), and produced an aggressor-independent quadrature `s_Y = +0.45` at `τ_half = 170 ns` (`#335, 336, 343`).

### 2.3 Alien Law #3 — `Q0` Low-Frequency Echo Inversion & High-Flux Dephasing (`dephasing`)
- **How we found it:** Phase 2 showed `Q0` inverting to negative Hahn Echo contrast at `10 µs` (`c_echo = -0.213` in `#96`, `-0.208` in `#193`) and reviving positive at `25–55 µs` (Ramsey reviving from `0.038` to `0.323`).
- **Logical follow-ups:**
  1. *Does `Q0` refocus at short circuit timescales?* At `T = 800 ns` ([phase3_ghz/step5_diagnostics.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/step5_diagnostics.py), `#297–299`), Hahn Echo lifted `Q0` from `0.915 ± 0.092` to **`1.028 ± 0.057`** — proving strong low-frequency noise cancellation.
  2. *Do `Q0` and `Q1` share a correlated decoherence-free subspace (DFS)?* Because both inverted at `10 µs`, we ran a targeted 2-qubit Bell-state parity test (`#300–303`) comparing parallel `|00⟩+|11⟩` against anti-parallel `|01⟩+|10⟩`. Parallel (`C_mit = 0.449`) beat anti-parallel (`0.278`), cleanly **ruling out** an anti-parallel DFS and preventing a false claim.
  3. *Is `Q0`'s noise flux-dependent?* In Step 7 ([phase3_ghz/step7_flux_alien_probes.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/step7_flux_alien_probes.py), `#345–346`), holding all five qubits at `φ = +0.25` for `2 µs` left `Q2, Q3, Q4` rock-solid (`vis = 0.924–1.029`, `T₂_eff = 25 to >100 µs`), while **`Q0` dropped sharply to `vis = 0.431 ± 0.111` (`T₂_eff = 2.38 ± 0.70 µs`)** — directly confirming strong flux-dependent dephasing on `Q0`.

### 2.4 Alien Law #4 — Native `CZ(0, 1)` `+14.5%` Over-Rotation (`other`)
- **How we found it:** Across **five independent quadrature Ramsey calibrations** spanning different `Q1` pulse lengths and circuit contexts (`#198–201`: `182.6 ns`; `#232–235`: `169.0 ns`; `#283–286`: `175.4 ns`; `#289–292`: `169.9 ns`; `#305–308`: `177.4 ns`), `cz(0, 1, duration_ns)` consistently reached a $\pi$ conditional phase at **`T_π = 174.9 ± 5.0 ns`** rather than the nominal `200 ns` (**`+14.5% ± 1.6%`, `> 9σ`**). Because idle `ZZ(0,1) = 0` (`#113–120`) and both `CZ(0,4)` (`202.5 ns`) and `CZ(0,2)` (`202.6 ns`, `#355–358`) obeyed the nominal `200 ns` rate, this proved a genuine gate-specific over-rotation on `(Q0, Q1)`.

### 2.5 Alien Law #5 — `Q3` Frequency-Resonant Dark TLS Defect (`extra_decay`)
- **Why we looked here:** Even after securing `#1` live, the scoring math showed massive upside in unexplored physics: spending `5–8 Q` lowers live score by only `~2–3` points, while **each** new alien law is worth **`+7 to +20` unpenalized bonus points**. Auditing our Phase 2 flux data exposed three glaring blind spots: we had **never** measured `T₁(φ)` at non-zero flux on any qubit, never tuned spokes past `|φ| = 0.12`, and had only checked flux crosstalk at the `φ = 0` sweet spot (where $df/d\phi = 0$, quadratically suppressing linear crosstalk by `10–100×`!).
- **Step 1 — Wide `T₁(φ)` scan ([phase3_ghz/step6_t1_flux_scan.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/step6_t1_flux_scan.py), `#311–#325`, `4.96 Q`):** We excited `Q0`, `Q3`, and the mutually uncoupled spokes `[1, 2, 4]` separately across `φ ∈ [0.12, 0.25, 0.35, 0.45, 0.50]` (`idle = 10 µs`) while monitoring all 5 qubits. `Q0, Q1, Q2, Q4` stayed flat across the entire range, but **`Q3` at `φ = +0.12` (`f ≈ 5.138 GHz`, `#321`) crashed from expected `P₁ = 0.780` to `0.051 ± 0.026` — a `27.8σ` collapse (`T₁_eff = 3.36 µs`)!**
- **Step 2 — `0 Q` mechanism check:** Could `Q3` have swapped into a neighbor or leaked to `|2⟩`? Checking the saved IQ clouds of `#321` cost `0 Q`: all four spectators sat at `P₁ ≈ 0.00`, and 3-state classification on `Q3` placed **`95%` of shots squarely in `|0⟩`** (`P₂ = 4%`) — proving genuine energy relaxation (`extra_decay`) into a dark lossy mode.
- **Step 3 — Frequency-symmetry zoom (`#326–#331`, `2.59 Q`, `idle = 2 µs`):** Because `10 µs` was nearly saturated at zero, we zoomed around `φ ∈ [-0.12, 0.10, 0.11, 0.12, 0.13, 0.14]` at `idle = 2 µs`. Crucially, **`φ = -0.12` (`Z = 9.0σ`, `T₁_eff = 2.7 µs`)** reproduced the **`φ = +0.12` (`Z = 5.6σ`, `T₁_eff = 4.9 µs`)** dip — proving it is a **frequency-resonant dark TLS**, not a flux-polarity artifact!
- **Step 4 — `0.636 Q` peak lock (`#332–#334`, `--measure-target-only`, `idle = 1 µs`):** Our Lorentzian fit showed the peak sat right between `0.11` and `0.12`, leaving linewidth and minimum $T_1$ partially correlated. Adding `--measure-target-only` (`measure = [3]`, halving query cost) and measuring just three points (`0.114, 0.117, 0.123`) pinned the sharp peak at `φ = 0.117` (`T₁_eff = 3.7 µs`, `Z = 4.6σ`). A joint **14-point Lorentzian fit** ($\chi^2 = 17.36 / 11$ dof) locked:
  - **`f_TLS = 5.1424 ± 0.005 GHz`** (`|φ| ≈ 0.118`)
  - **`FWHM = 7.6 ± 3.8 MHz`**
  - **`T₁_min = 1.72 ± 0.94 µs`** (**23× lifetime collapse** from `40.2 µs`!)

### 2.6 Step 7 Differential Flux Probes & Clean Falsification (`#335–#348`)
To close our remaining flux blind spots with maximum sensitivity, we built [phase3_ghz/step7_flux_alien_probes.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/step7_flux_alien_probes.py):
- **Off-sweet-spot differential flux crosstalk (`#335–#342`):** By parking spectators at `φ = +0.15` (steep linear slope) and running a Hahn Echo with each aggressor switching `+0.40` in half 1 and `-0.40` in half 2 (with strict `Q0/Q3` isolation), spectators' own flux phase canceled identically while any linear crosstalk added coherently (`100×` more sensitive than Phase 2!). Result: **clean null across all 20 directed pairs (`|M| < 0.002`)**.
- **Large-flux symmetry (`#343–#344`):** Differential `±0.25` echo proved **`|φ₀| < 0.0005`** on all five qubits. (Notably, `Q1` gave the exact same `s_Y = +0.45` in all `N = 4` echo batches — including the aggressor-free symmetry test — and `~0` in `N = 3` batches, saving us from misinterpreting `Q1`'s own non-Markovian echo behavior as flux crosstalk!)

All five proven laws and 14 calibrated estimates were validated offline and submitted for free (`0 Q`) via [phase3_ghz/submit_discovery_report.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/submit_discovery_report.py) (**server ack: `{'status': 'received', 'n_estimates': 14, 'n_claims': 10}`**, [results/discovery_report_ack.json](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/results/discovery_report_ack.json)).

---

## 3. `GHZ5` State Preparation: Turning Alien Laws Into Circuit Speed (`F' = 0.746`)

### 3.1 From v1 (`0.333`) to v2 (`0.644`): Solving `Q0`, `Q3`, and `Q1` One by One
Our first `GHZ5` submission ([phase3_ghz/step2_ghz_verify_and_submit.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/step2_ghz_verify_and_submit.py), `#213`, **`F' = 0.333`**) ran before we caught `Q0`'s `+6.6 MHz` alias and while `Q1` was sitting right in its `~200 ns` visibility trough (`14.7%` `Q1` flip errors).

Once we understood Laws #1, #2, and #4, three logical upgrades followed immediately:
1. **Replace `CZ(0, 3)` with an `80 ns` selective `CNOT(0→3)`:** Instead of fighting the `+20.10 MHz` `ZZ(0,3)` shift, we used it! A single `80 ns` $\pi$-pulse on `Q3` at `f₃(|1⟩₀) = 5.329844 GHz` flips `Q3` with `98%` probability when `Q0 = |1⟩` and leaves `Q3` untouched when `Q0 = |0⟩` — saving `~160 ns` and two pulses.
2. **Test diabatic `|11⟩ ↔ |20⟩` flux-`CZ(0,1)` vs. revived native `CZ(0,1)` (`#274–#286`):** We first mapped the `|11⟩ ↔ |20⟩` avoided crossing at `φ_CZ = 0.0785` (`p₂ = 0.707`, confirming `α₀ = -212.9 MHz`). Crucially, seeing `Q1` still drop to `r = 0.588` at `196 ns` proved `Q1` needed its `~491 ns` **revival window** regardless of which entangling gate we used.
3. **v2 (`#283–#288`, `1089.9 ns`):** Keeping clean native `CZ(0,1)` trimmed to `175.4 ns` (Law #4) and padding `Q1`'s window to `t_cc = 490 ns` jumped `Q1` visibility from `0.55 → 0.80`, lifted raw `P(GHZ)` to `80.67%` (`#287`), and nearly **doubled** our score to **`F' = 0.644`** (`#288`).

### 3.2 The v3 Breakthrough (`0.746`): Zero-Idle Interleaved `Q1` Architecture (`789.8 ns`)
Looking closely at v2 (`1089.9 ns`), we spotted a massive inefficiency: **`274.6 ns` was pure wasted idle time** waiting for `Q1` to reach its `~500 ns` revival peak while `Q0, Q2, Q3, Q4` silently decohered!

**The architectural insight ([phase3_ghz/step4_ghz5_v2_verify_and_submit.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/step4_ghz5_v2_verify_and_submit.py)):** Instead of padding `Q1` with empty idle time, we **interleaved the rest of the circuit inside `Q1`'s revival window**:
1. Entangle longest-lived `Q4` (`T₁ = 86.4 µs`, `T₂* = 34.7 µs`) first using `12 ns` DRAG pulses + `200 ns` `CZ(0,4)`.
2. Open `Q1` (`40 ns` $\pi/2_X$) at `t = 244 ns`.
3. While `Q1` evolves freely toward its revival peak, execute **`Q2` (`12 + 191.85 CZ(0,2) + 12 = 215.9 ns`) + `Q3` (`80 ns` selective `CNOT`) + `CZ(0,1)` (`169.94 ns`)** — **zero nanoseconds of idle!**
4. Close `Q1` (`40 ns` $\pi/2$) at `t = 789.8 ns` — hitting **`t_cc = 511.3 ns`** dead-on its revival peak (`r_ctrl1 = 1.006`, `#289–292`) and leaving `Q1` with **`0 ns` of post-closing exposure**!

**Result (`#293–#294`):** Total circuit time dropped by **`-300 ns`** (`1089.9 → 789.8 ns`), `Q1` flip errors fell from `14.7% → 9.3% → 5.33%`, raw `P(GHZ)` reached **`82.00% ± 3.14%`** (`~90–92%` pre-readout with exact 50/50 balance), and **`ghz5` vaulted to `F' = 0.746`** (raw physical fidelity **`F ≈ 0.873–0.886`**), propelling us to **`#1` overall**.

### 3.3 Probing the Physical Ceiling: v4 CPMG-2 (`0.725`) & v5 `√iSWAP` + Echo (`0.726`)
To verify whether we could push past `0.746`, we tested two principled hypotheses targeting `Q0`'s low-frequency dephasing (Law #3):
- **v4 — CPMG-2 `Q0` Echo (`#304–#310`, `827.3 ns`, `13` ops):** Added two midpoint `20 ns` `X(Q0)` echo pulses inside the interleaved schedule. In-context calibration hit our highest balanced `Q1` visibility (`r₀ = 0.917, r₁ = 0.921`), and `#309` achieved our **all-time record raw `P(GHZ) = 82.67%` and lowest `Q1` flips (`4.67%`)**, yet `#310` scored **`0.725`**: the `+37.5 ns` extra duration plus two high-amplitude (`0.80`) `Q0` echo pulses traded `~1%` raw fidelity against `Q0` dephasing.
- **v5 — `√iSWAP(0,4)` + Single Midpoint `30 ns` `Q0` Echo ([phase3_ghz/step6_ghz5_v5_cal.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/step6_ghz5_v5_cal.py), [phase3_ghz/step7_ghz5_v5_verify_and_submit.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/step7_ghz5_v5_verify_and_submit.py), `#349–#364`, `647.1 ns`, `12` ops):** Replaced the slow `224 ns` `CZ(0,4)` block with a `67.5 ns` resonant `√iSWAP(0,4)` (`-143 ns` shorter than v3!) and used a single `30 ns` `X(Q0)` pulse simultaneously to align `(Q0, Q2, Q4)` and echo `Q0`. While v5 genuinely improved coherence `C` by `~+2.6%`, using a longer `202.56 ns` `CZ(0,2)` + `16 ns` `Q2` pulses pushed `t_cc(Q1)` to **`529.6 ns`** (`+39 ns` past `Q1`'s `491 ns` peak), dropping `r_ctrl0` to `0.699` and raw `P(GHZ)` to `77.33%` (`F' = 0.726`, `#364`).

Together, v3 (`0.746`), v4 (`0.725`), and v5 (`0.726`) confirmed that our **`789.8 ns` zero-idle v3** sits right at Artifact X-5's physical performance ceiling.

---

## 4. `W5` State Preparation: Structural Immunity via Native Partial-`iSWAP`s (`F' = 0.917`)

### 4.1 The Key Insight: Never Leave the Single-Excitation Manifold
A textbook `W5` circuit compiles controlled rotations out of `CZ` gates — which on Artifact X-5 would create `|11⟩` states, trigger `+20.10 MHz` `ZZ(0,3)`, suffer `CZ(0,1)` over-rotation, require delicate phase tracking, and last `> 800 ns`.

**Our logical shortcut:** The `W5` state $(|10000\rangle + |01000\rangle + |00100\rangle + |00010\rangle + |00001\rangle)/\sqrt{5}$ lives **entirely inside the 1-excitation subspace**. On a flux-tunable transmon chip, resonant `XY` excitation exchange $H_{XY} = 2\pi g_{ab}(|10\rangle\langle 01| + |01\rangle\langle 10|)$ acts natively inside that exact subspace! Starting from `|10000⟩` and splitting amplitude sequentially across a **cycle-free spanning tree** achieves four simultaneous wins:
1. **Zero `CZ` gates and zero `|11⟩` population** → `100%` immune to Law #1 (`ZZ(0,3)`) and Law #4 (`CZ(0,1)` over-rotation).
2. **Zero phase calibration required** → because a spanning tree has no closed loops, every dynamic Z-phase picked up during flux tuning factors cleanly into the five free local phases $\phi_0 \dots \phi_4$ that `w5` scoring maximizes over.
3. **Ultra-short total duration (`300.96 ns`)** → `2.6×` shorter than `GHZ5` v3, slashing `T₁` and `T₂*` decay.
4. **Minimal `Q1` exposure** → `Q1` stays in `|0⟩` at `φ = 0` until the final `67.9 ns` swap, nearly eliminating Law #2 (`Q1` non-Markovian dephasing).

### 4.2 Mapping All Five Edges & Bypassing `(Q0, Q3)` (`#245–#271`, `7.48 Q`)
Using our precision SQUID asymmetries (`d₀ = 0.3811`, `d₃ = 0.3517`), we predicted exact resonance fluxes for all five edges and calibrated each exchange rate in just 3 queries per edge ([results/phase3_ghz/W5_FLUX_EXCHANGE_REPORT.md](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/results/phase3_ghz/W5_FLUX_EXCHANGE_REPORT.md)):
- **`Q0 ↔ Q4`** (`φ₀ = 0.210832`): **`g₀₄ = 1.910 MHz`** (`T_iSWAP = 130.89 ns`, `97.6%` peak swap).
- **`Q3 ↔ Q4`** (`φ₃ = 0.178713`): **`g₃₄ = 1.582 MHz`** (`T_iSWAP = 158.03 ns`, `89.7%` peak swap).
- **`Q0 ↔ Q2`** (`φ₀ = 0.182550`): **`g₀₂ = 1.720 MHz`** (`T_iSWAP = 145.35 ns`, `99.8%` peak swap).
- **`Q0 ↔ Q1`** (`φ₀ = 0.155020`): **`g₀₁ = 1.840 MHz`** (`T_iSWAP = 135.87 ns`, `88.3%` peak swap, zero `Q1` loss!).
- **`Q0 ↔ Q3`** (`φ₀ = 0.111482`): **`g₀₃ ≈ 0 MHz`** (`< 3.2%` transfer) — proving we had to route excitation to `Q3` through `Q4`!

### 4.3 The `branch_q4_q3` Circuit, Live Verification (`#272`) & First-Attempt Victory (`#273`)
Implementing this exact topology in [phase3_ghz/step3_w5_verify_and_submit.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/step3_w5_verify_and_submit.py) yielded a clean 13-operation, **`300.96 ns`** sequence ([results/phase3_ghz/w5_run_01/w5_circuit.json](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/results/phase3_ghz/w5_run_01/w5_circuit.json)):
1. `X(Q0)` (`40 ns`) → `|10000⟩`
2. `Q0 → Q4` (`φ₀ = 0.210832`, `idle = 57.056 ns`) → splits **`2/5`** onto `Q4`, leaving `3/5` on `Q0`
3. `Q4 → Q3` (`φ₃ = 0.178713`, `idle = 79.014 ns`) → splits **`1/2`** of `Q4` onto `Q3` (`1/5` on `Q4`, `1/5` on `Q3`)
4. `Q0 → Q2` (`φ₀ = 0.182550`, `idle = 56.952 ns`) → splits **`1/3`** of `Q0` onto `Q2` (`1/5` on `Q2`, `2/5` on `Q0`)
5. `Q0 → Q1` (`φ₀ = 0.155020`, `idle = 67.935 ns`) → splits **`1/2`** of `Q0` onto `Q1` (`1/5` on `Q1`, `1/5` on `Q0`)

**Offline preview & live execution:**
- Offline digital-twin preview predicted `ideal F = 0.9986` and `noisy F = 0.9870`.
- A single `0.627 Q` live Z-basis verification (`#272`, `150` shots) confirmed **`P(one-hot) = 91.33% ± 2.30%`** (`Q0 = 20.0%`, `Q1 = 19.3%`, `Q2 = 24.0%`, `Q3 = 14.0%`, `Q4 = 14.0%`; `P(00000) = 4.67%`; `P(multi) = 4.00%`).
- Passing our population gate cleanly, we submitted `#273` (`5.0 Q`) and immediately achieved **`w5 F' = 0.917` on our very first attempt** (`+137.55` task points, jumping our live score by `+112.91` points in one shot for a total campaign cost of only **`12.48 Q`**!).

---

## 5. Complete Implementation & Deliverable Index

- **Calibration & Phase 1–2 Scripts:** [phase1/run_phase1.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/run_phase1.py), [phase1/analysis.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/analysis.py), [phase1/q3_diagnostics.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/q3_diagnostics.py), [phase1/q0_q3_zz_characterize.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/q0_q3_zz_characterize.py), [phase2/common.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase2/common.py), and [phase2/step1_cz_topology.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase2/step1_cz_topology.py) – [phase2/step8_quick_confirm.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase2/step8_quick_confirm.py).
- **Digital Twin, Alien-Effect Probes & Discovery Submission:** [phase3_ghz/simulator.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/simulator.py), [phase3_ghz/high_fidelity_cal.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/high_fidelity_cal.py), [phase3_ghz/step5_diagnostics.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/step5_diagnostics.py), [phase3_ghz/step6_t1_flux_scan.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/step6_t1_flux_scan.py), [phase3_ghz/step7_flux_alien_probes.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/step7_flux_alien_probes.py), and [phase3_ghz/submit_discovery_report.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/submit_discovery_report.py).
- **`GHZ5` & `W5` State Preparation Pipelines:** [phase3_ghz/step1_cz_and_cnot_cal.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/step1_cz_and_cnot_cal.py), [phase3_ghz/step2_ghz_verify_and_submit.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/step2_ghz_verify_and_submit.py), [phase3_ghz/step3_w5_verify_and_submit.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/step3_w5_verify_and_submit.py), [phase3_ghz/step4_ghz5_v2_verify_and_submit.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/step4_ghz5_v2_verify_and_submit.py), [phase3_ghz/step6_ghz5_v5_cal.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/step6_ghz5_v5_cal.py), and [phase3_ghz/step7_ghz5_v5_verify_and_submit.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase3_ghz/step7_ghz5_v5_verify_and_submit.py).
- **Offline Verification Suites:** `tests/test_phase1.py`, `test_phase2.py`, `test_phase3_ghz.py`, `test_high_fidelity_cal.py`, `test_w5_pipeline.py`, `test_ghz5_v2_pipeline.py`, `test_ghz5_v5_pipeline.py`, `test_step6_t1_flux_scan.py`, and `test_step7_flux_alien_probes.py`.
- **Interactive Presentation & Speaker Notes:** [presentation/index.html](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/presentation/index.html), [presentation/SLIDES_OUTLINE.md](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/presentation/SLIDES_OUTLINE.md), and [presentation/generate_figures.py](file:///Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/presentation/generate_figures.py).
