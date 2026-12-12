# Phase 1 & Q3 Diagnostic Report — First Confirmed Alien Effect on Artifact X-5

## Plain-Language Takeaway

We have completed **Phase 1 calibration** and our first targeted diagnostic (`46` queries total, **`23.11 Q`** spent out of `Q0 = 600`, keeping **`96.3%` efficiency**).

- **Good news:** Qubits **Q0, Q1, Q2, and Q4** are healthy and cleanly calibrated—exact transition frequencies locked to **8–21 kHz**, resonant $\pi$-pulses reaching **88–100%** excitation, and long energy-relaxation lifetimes ($T_1 \approx 52\text{–}88\,\mu\text{s}$).
- **Major discovery (confirmed alien / non-textbook effect):** We uncovered a **strong static $ZZ$ interaction (state-dependent frequency shift) specifically between Q0 and Q3**. Flipping Q0 from $|0\rangle$ to $|1\rangle$ shifts Q3's transition frequency by **several MHz (~5–10 MHz)**, causing Q3's Ramsey coherence to collapse in `40 ns` and later revive whenever Q0 is in a superposition. Qubits Q1, Q2, and Q4 have **zero** measurable effect on Q3.
- **Why this matters:**
  1. **Discovery bonus (`law_bonus`):** A strong static $ZZ$ shift on `(Q0, Q3)` is a prime non-textbook effect worth roughly **7–20 unpenalized points** once we measure its exact rate $\zeta_{03}$ with tight error bars.
  2. **Task fidelity (`ghz5` & `w5`):** Any naive circuit that leaves Q0 and Q3 simultaneously in superposition will pick up huge unwanted conditional phases (and frequency-detuned gate errors on Q3) unless we compensate or echo out this $ZZ$ interaction.

---

## Key Metrics & Terms Used in This Report

- **`Q` (query cost)** and **`efficiency`**: Every charged experiment adds to `Q`, which multiplies your task score by $\text{efficiency} = 1 / (1 + Q/600)$. Lower `Q` means higher efficiency (`23.11 Q` $\Rightarrow$ `96.3%`, very healthy).
- **`SNR` (signal-to-noise ratio)**: Separation between a qubit's $|0\rangle$ and $|1\rangle$ clouds in the IQ readout plane divided by their Gaussian spread $\sigma$. Values above `3.5` are healthy (`3.7–5.1` across all 5 qubits here).
- **`p_exc` (excited-state probability, $P(|1\rangle)$)**: Fraction of shots where a qubit is measured in $|1\rangle$ (`0` = ground state, `1` = excited state).
- **`EM` (Expectation-Maximization)**: Statistical algorithm used in Step 3 to separate a partially excited $|0\rangle + |1\rangle$ cloud into the true $|1\rangle$ center when a coarse pulse was still slightly off-resonance.
- **$T_1$ (energy relaxation time, in $\mu\text{s}$)**: How long a qubit stays in $|1\rangle$ before decaying to $|0\rangle$. Values of `50–90 µs` are very healthy.
- **$T_2^*$ (Ramsey dephasing time, in $\mu\text{s}$)**: How long a qubit retains quantum phase coherence during free evolution.
- **$|Z|$ (Ramsey visibility)**: Magnitude of the complex Ramsey signal $Z(t) = s_X(t) - i\,s_Y(t)$ combining X-axis (`phase=0`) and Y-axis (`phase=π/2`) measurements. It measures remaining phase coherence independent of oscillation angle (`~0.6–1.0` = strong coherence; `~0` = collapsed).
- **Static $ZZ$ shift ($\zeta_{ij}$, in MHz)**: A state-dependent frequency shift where putting qubit $i$ in $|1\rangle$ shifts qubit $j$'s $0 \to 1$ transition frequency by $\zeta_{ij}$ (Hamiltonian term $\frac{1}{2}\,2\pi\zeta_{ij}\,|11\rangle\langle 11|$ or $\frac{1}{4}\,2\pi\zeta_{ij}\,Z_i Z_j$).

---

## 1. How We Found the `(Q0, Q3)` Alien Effect

### Clue 1 — Step 4 Parallel Ramsey: Q3 Collapsed at `40 ns` and Revived at `4500 ns`
*(Evidence: queries `#11–22`)*

In Step 4, **all 5 qubits** were placed into the superposition $|+\rangle = (|0\rangle + |1\rangle)/\sqrt{2}$ simultaneously. While Q0, Q1, Q2, and Q4 showed clean long coherence ($T_2^* > 20\,\mu\text{s}$), **Q3's visibility plunged and came back**:

| Idle delay `t` | Q3 $P_1^{(X)}$ | Q3 $P_1^{(Y)}$ | Ramsey visibility $\|Z_{\text{ac}}\|$ | What happened |
|---:|---:|---:|---:|---|
| `0 ns` | `0.246` | `0.667` | **`0.636`** | Strong initial coherence |
| `10 ns` | `0.154` | `0.564` | **`0.581`** | Still coherent |
| `40 ns` | `0.418` | `0.394` | **`0.086`** | **Collapsed almost to zero** |
| `180 ns` | `0.286` | `0.449` | **`0.232`** | **Revived** |
| `900 ns` | `0.436` | `0.409` | **`0.130`** | Dipped again |
| `4500 ns` | `0.213` | `0.455` | **`0.365`** | **Strong revival after 4.5 µs** |

**Why this could NOT be ordinary dephasing:** If Q3 truly had $T_2^* = 23\text{ ns}$, then after `4500 ns` ($195 \times T_2^*$) its visibility would be $e^{-195} \approx 0$—not `0.365`. Collapse followed by revival is the textbook signature of **coherent beating between two frequencies** separated by $\Delta f \sim \frac{1}{2 \times 40\text{ ns}} \approx 10\text{ MHz}$.

### Clue 2 — Step 6 $T_1$: Q3's Energy Relaxation Is Completely Healthy
*(Evidence: queries `#28–32`)*

Measuring $T_1$ across `[0, 5, 15, 35, 70] µs` gave **$T_1 \approx 56\,\mu\text{s}$** on Q3 (with clean exponential decay, `RMSE = 0.033`), comparable to Q0 (`52 µs`), Q1 (`79 µs`), Q2 (`66 µs`), and Q4 (`88 µs`). This ruled out energy-loss defects on Q3 and confirmed the effect is purely a **frequency/phase interaction**.

### Clue 3 — Isolated Q3 Ramsey (`--test isolate`, `1.30 Q`): Collapse Disappeared!
*(Evidence: queries `#33–38`)*

We ran Ramsey **only on Q3** while keeping Q0, Q1, Q2, and Q4 untouched in $|0\rangle$, testing `idle = 0 ns`, `40 ns`, and `200 ns` (where `200 ns` matches Step 4's exact `240 ns` pulse-to-pulse evolution time):

| Condition | `idle = 0 ns` | `idle = 40 ns` | `idle = 200 ns` |
|---|---:|---:|---:|
| **Step 4** (all 5 qubits in $\|+\rangle$) | `|Z| = 0.636` | **`|Z| = 0.086`** *(collapsed)* | `|Z| = 0.232` *(at 180 ns)* |
| **Isolated Q3** (neighbors in $\|0\rangle$) | **`|Z| = 0.653`** | **`|Z| = 0.742`** *(no collapse!)* | **`|Z| = 0.406`** *(~5× higher)* |

**Why this mattered:** The instant we stopped exciting the other 4 qubits, Q3 stopped collapsing. That proved the effect is an **inter-qubit interaction**, not an intrinsic defect in Q3.

### Clue 4 — Spectator $ZZ$ Test (`--test zz`, `2.24 Q`): Only Q0 Shifts Q3!
*(Evidence: queries `#39–46`, specifically `#39` & `#43` for Q0)*

We flipped **one spectator qubit at a time** into $|1\rangle$ and ran Q3's `40 ns` Ramsey (reading both Q3 and the spectator):

| Spectator prepared in $\|1\rangle$ | Spectator $P_1$ (stayed in $\|1\rangle$?) | Q3 `P1_X` | Q3 `P1_Y` | Q3 phase (rad) | Shift vs. isolated Q3 (`0.180, 0.065`) |
|---|---:|---:|---:|---:|---|
| **None (isolated baseline)** | — | `0.180` | `0.065` | `+2.135` | *(baseline)* |
| **Q1** | `0.93` (yes) | `0.157` | `0.030` | `+2.136` | **None** (`+0.001 rad`) |
| **Q2** | `1.00` (yes) | `0.227` | `0.007` | `+1.959` | Negligible (`-0.18 rad`) |
| **Q4** | `1.03` (yes) | `0.269` | `0.050` | `+1.892` | Negligible (`-0.24 rad`) |
| **Q0** | `0.81` (yes) | **`0.908`** | **`0.456`** | **`-0.145`** | **MASSIVE (`-2.28 rad` / `-131°`)** |

**Physical interpretation:**
- Because Q0 stayed in $|1\rangle$ (`P1 = 0.81`, matching its normal $\pi$-pulse fidelity), Q0 and Q3 are **not** swapping excitations—instead, Q0's state shifts Q3's **transition frequency** (a static $ZZ$ interaction).
- Not only did Q3's phase jump by `-2.28 rad` (`-131°`) in `idle = 40 ns` (implying $|\zeta_{03}| \sim 5\text{–}10\text{ MHz}$), Q3's excitation jumped from `0.18` to **`0.91`**—showing that flipping Q0 to $|1\rangle$ pushed Q3's frequency right onto our `5.33 GHz` drive!
- This also explains why Q0 itself had the highest Ramsey fit RMSE (`0.129`) among the four well-behaved qubits in Step 4: Q0 and Q3 feel each other symmetrically!

---

## 2. Secondary Anomalies & Open Leads to Track

1. **Q1 `5π` contrast drop (Step 5):** Flagged `5pi_contrast_drop` (`RMSE = 0.082`)—could indicate mild leakage to $|2\rangle$ (needs DRAG tuning) or slightly faster decoherence under driving.
2. **Unconstrained $T_2^*$ on Q0, Q1, Q2, Q4:** Step 4's `4.5 µs` window was much shorter than their true $T_2^*$ (`> 20 µs`), so we need a quick long-delay Ramsey (`5–70 µs`) later before putting their $T_2^*$ in `submit_discovery`.
3. **Other coupled pairs:** Once we map the full coupling graph in Phase 2, we should check whether any other coupled pair has a strong static $ZZ$ shift like `(Q0, Q3)`.

---

## 3. Concrete Next Steps (Implemented & Ready to Run)

1. **Quantify exact $f_3(|0\rangle_0)$, $f_3(|1\rangle_0)$, and $\zeta_{03} \pm \sigma$ (`~5.5 Q`):**
   - Script: `phase1/q0_q3_zz_characterize.py`
   - Runs a 5-delay quadrature Ramsey (`[0, 10, 40, 180, 900]` ns, X & Y) on Q3 with Q0 in $|0\rangle$ vs. Q0 in $|1\rangle$ (`measure=[0, 3]`, `shots=100`).
   - Gives kHz-precision `q3.freq_ghz` (for `estimates` and calibrating Q3's $\pi$-pulse) and exact `zz_shift_mhz` with honest uncertainty (for `effects` in `submit_discovery`).
2. **Map the complete 5-qubit coupling graph (`coupled_pairs`, `~5.8 Q`):**
   - Script: `phase2/step1_cz_topology.py`
   - Tests all 10 pairs in just **10 queries** using 5 edge-disjoint $K_5$ matchings (`ctrl=|0>` vs `ctrl=|1>`).
   - Identifies every coupled pair on the chip for `submit_discovery` and for designing optimal `ghz5` / `w5` circuits.
