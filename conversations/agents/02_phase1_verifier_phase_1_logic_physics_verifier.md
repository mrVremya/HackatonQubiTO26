# Subagent 2: Phase 1 Logic & Physics Verifier (phase1-verifier)

- **Conversation ID:** `3b94e059-f6c2-4fc8-b273-3ab08b6cfb51`
- **Role:** Phase 1 Logic & Physics Verifier (`phase1-verifier`)
- **Parent Conversation:** `4ea399b8-b631-42de-9a9b-9080eacd1a2b`
- **Started (UTC):** `2026-12-12T13:29:26Z`
- **Models:** `gemini-4-neon-high`

---

<details>
<summary>Tool calls (4) — <code>2026-12-12T13:29:26Z</code></summary>

- `read_file`: /Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/participant_handout.md
- `read_file`: /Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/qhack_client.py
- `read_file`: /Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/dashboard/parser.py
- `read_file`: /Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/requirements.txt

</details>

<details>
<summary>Tool calls (6) — <code>2026-12-12T13:29:30Z</code></summary>

- `read_file`: /Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/__init__.py
- `read_file`: /Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/storage.py
- `read_file`: /Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/analysis.py
- `read_file`: /Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/context.py
- `read_file`: /Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/run_phase1.py
- `read_file`: /Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/steps/__init__.py

</details>

<details>
<summary>Tool calls (5) — <code>2026-12-12T13:29:35Z</code></summary>

- `read_file`: /Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/analysis.py
- `read_file`: /Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/steps/step0_recon.py
- `read_file`: /Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/steps/step1_ground.py
- `read_file`: /Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/steps/step2_rabi_coarse.py
- `read_file`: /Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/steps/step3_excited.py

</details>

<details>
<summary>Tool calls (5) — <code>2026-12-12T13:29:39Z</code></summary>

- `read_file`: /Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/steps/step4_ramsey.py
- `read_file`: /Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/steps/step5_rabi_refined.py
- `read_file`: /Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/steps/step6_t1.py
- `read_file`: /Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/tests/test_phase1.py
- `read_file`: /Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/README.md

</details>

<details>
<summary>Tool calls (1) — <code>2026-12-12T13:29:45Z</code></summary>

- `send_message`

</details>

### Message Sent to Agent (`2026-12-12T13:29:45Z`)

## Phase 1 Core Calibration Suite — Independent Verification Audit

**VERDICT: NEEDS_FIXES**

---

### Summary of Passed Areas
- **Ramsey Sign Convention & Analytical Model (Handout §3.2):** Verified from first principles. Under $H_{\text{rot}} = 2\pi(f_q - f_d)|1\rangle\langle 1| + \frac{1}{2}\Omega(\tau)(\cos\phi\,\sigma_x + \sin\phi\,\sigma_y)$, starting in $|0\rangle$ with $\phi_1=0$ gives $s_X = b_0 + A e^{-t/T_2}\cos(2\pi\,df\,t + \theta_0)$, $s_Y = b_0 - A e^{-t/T_2}\sin(2\pi\,df\,t + \theta_0)$, $Z = s_X - i s_Y \propto e^{+i(2\pi\,df\,t + \theta_0)}$, and `freq_ghz = f_drive_ghz + df` (exact shared DC offset $b_0$ even for detuned/imperfect pulses). Matched-filter normal equations and all analytical Jacobian derivatives in `fit_quadrature_ramsey`, `fit_rabi_cosine`, `fit_refined_rabi`, and `fit_t1_decay` are mathematically exact.
- **Zero-Cost `--dry-run` / `--dry` Guarantee:** Traced every branch; ZERO calls to `dev.run`, `dev.calibration`, `dev.submit_task`, or `dev.submit_discovery`. Handles `quote_time() -> None`, checks `delta Q == 0`, and nominal cost (`19.5856 Q`) matches Handout §4.2 to 4 decimal places.
- **Live Safety (`--max-q`, prompt, `ConnectionLost`):** 100% of charged calls route through `ctx.guarded_run()`, which calls free `dev.quote()` before `dev.run()`, aborts cleanly before exceeding `--max-q`, prompts `[y/N]` unless `--yes`, saves atomically after every point, and never retries on `ConnectionLost`.
- **API Limits & Qubit Indexing:** All generated ops satisfy server limits (no `idle(0)`, amplitudes in `(0, 1]`, ops $\le 25$, duration $\le 70.2\ \mu\text{s}$, shots $\in \{100, 300\}$). Every step indexes IQ data via `res[q]` (never raw `res.i[idx]`).
- **Dashboard Parser Compatibility:** Every JSON schema emitted by `phase1/storage.py` matches `dashboard/parser.py` (`device_info`, `experiment`, `sweep` with recognized axes and zero top-level key collisions; `phase1_summary.json` safely avoids falsely triggering `discovery_report`).
- **README & Dependencies:** README accurately documents modules, output paths, CLI flags, and nominal Q cost; zero undeclared third-party imports (only stdlib + `requirements.txt`).

---

### Findings Requiring Fixes

#### 1. [HIGH] Severe Jacobian ill-conditioning in `fit_quadrature_ramsey` ($\kappa(J^T J) \sim 10^{18}\text{–}10^{20}$) corrupts `t2_err_us` / `df_err_ghz` and impairs LM convergence
- **Files & Lines:**
  - `/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/analysis.py`: lines 57–92 (`_lm_fit`), lines 95–112 (`_param_errors_from_jac`), lines 774–839 (`fit_quadrature_ramsey`)
- **Root Cause:** `fit_quadrature_ramsey` fits `df` in GHz with `t_ns` in ns (up to 5000 ns) and `t2` in ns (up to 500,000 ns). For a typical transmon ($T_2 = 15\text{–}50\ \mu\text{s}$, $\sigma \approx 0.1$):
  - Column 0 (`d/ddf`) has magnitude $\sim 2\pi t / \sigma \approx 3 \times 10^5 \implies (J^T J)_{0,0} \approx 6.5 \times 10^{10}$.
  - Column 3 (`d/dt2`) has magnitude $\sim (t / T_2^2) / \sigma \approx 1.6 \times 10^{-5}$ (at $T_2 = 50\ \mu\text{s}$) to $1.4 \times 10^{-4}$ (at $T_2 = 15\ \mu\text{s}$) $\implies (J^T J)_{3,3} \approx 2.6 \times 10^{-10}$ to $2.1 \times 10^{-8}$.
  - The condition number of `jtj = J.T @ J` reaches **$3 \times 10^{18}$ to $2.5 \times 10^{20}$**, exceeding float64 reciprocal machine epsilon ($4.5 \times 10^{15}$).
  - Consequences:
    1. `_param_errors_from_jac` computes `np.linalg.inv(jtj)` (or `pinv` with default `rcond=1e-15`, which zeroes out the `t2` singular value), yielding corrupted, zero, or wildly wrong `t2_err_us` / `df_err_ghz` — which go directly into `discovery_estimates_draft` (graded on error-bar honesty per Handout §5).
    2. In `_lm_fit` line 60, `diag = np.maximum(np.diag(jtj), 1e-8)` clamps `(J^T J)_{3,3}` upward by ~40x at $T_2 = 50\ \mu\text{s}$, over-damping `t2` steps while `np.linalg.solve(lhs, g)` suffers numerical loss.
    3. In `_lm_fit` line 72, `norm(actual_step) < tol * (1 + norm(p))` is dominated by the $10^4\text{–}10^5$ scale of `t2_ns`.
  - Additionally, line 819 passes `th0_unwrap` without wrapping into $(-\pi, \pi]$, so `_lm_fit`'s `np.clip` at $\pm 4\pi$ could distort a non-zero-intercept unwrapped phase seed.
- **Recommended Fix:**
  1. Parameterize `fit_quadrature_ramsey` in O(1) natural units: `t_us = t_ns / 1000.0`, `df_mhz = df_ghz * 1000.0`, and `t2_us` (or decay rate `gamma2_per_us = 1.0 / t2_us`), converting back to `df_ghz` and `t2_us` at return; wrap `th0_unwrap = float(_wrap_pi(th0_unwrap))` before seeding LM.
  2. Replace `np.linalg.inv(J.T @ J)` in `_param_errors_from_jac` with column-normalized SVD of `J` (`s = np.maximum(np.linalg.norm(J, axis=0), 1e-30)`, SVD of `J / s`, invert singular values `> 1e-12 * s_max`, rescale covariance by `1/s`), avoiding condition-number squaring and `inf`/`nan` risks across all fitters.
  3. Use column-norm scaling in `_lm_fit` (and per-parameter relative step check) so LM is invariant to parameter units.
  4. Add unit test assertions in `tests/test_phase1.py` verifying finite, positive, realistic `t2_err_us` and `df_err_ghz` at both $T_2 = 12\ \mu\text{s}$ and $T_2 = 50\ \mu\text{s}$.

---

#### 2. [HIGH] `_load_prereqs_for_subset` can silently execute and CHARGE unrequested steps when resuming a partial run with `--steps`
- **Files & Lines:**
  - `/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/run_phase1.py`: lines 347–364 (`_load_prereqs_for_subset`)
  - `/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/steps/step2_rabi_coarse.py`: line 75 (`has_saved_artifacts`)
  - `/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/steps/step4_ramsey.py`: line 88 (`has_saved_artifacts`)
  - `/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/steps/step5_rabi_refined.py`: line 99 (`has_saved_artifacts`)
- **Root Cause:** `has_saved_artifacts(ctx)` only checks whether the JSON file exists on disk, NOT whether the sweep (and any triggered Step 2b) is complete. If a previous run crashed mid-Step 2 (e.g., 2/8 points) or mid-Step 4 (e.g., `ramsey_x` 6/6, `ramsey_y` 2/6), and the user runs `--steps 5,6 --resume-dir <dir>`, `_load_prereqs_for_subset` calls `STEP_MODULES[pre_id].run_step(self.ctx)`. `run_step` then silently calls `ctx.guarded_run()` to finish all missing points of the prerequisite step — spending unquoted Q on steps the user explicitly excluded from `--steps`!
- **Recommended Fix:**
  - Add a read-only mode (e.g., `run_step(ctx, *, allow_live: bool = True)`) to Steps 1–6: when `allow_live=False`, raise a clear `RuntimeError` if any required experiment or sweep point (including Step 2b for flat qubits) is missing instead of calling `ctx.guarded_run()`. Have `_load_prereqs_for_subset` call `mod.run_step(self.ctx, allow_live=False)`.
  - Add a unit test verifying `--steps 5,6 --resume-dir <partial_step4_dir>` raises cleanly with 0 `dev.run` calls.

---

#### 3. [MEDIUM] EM $|1\rangle$ separation in `fit_iq_classifier` can falsely lock onto a distant $|2\rangle$ leakage cloud as $|1\rangle$
- **Files & Lines:**
  - `/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/analysis.py`: lines 179–226 (`fit_iq_classifier`)
- **Root Cause:** When `iq1` is a bimodal $|1\rangle + |2\rangle$ mixture (rather than $|0\rangle + |1\rangle$) and `|c1 - c0| < |c1 - c2|`, `far_pts` initializes `c1_em` at `c2`. The E-step assigns the true $|1\rangle$ points to component 0 (fixed at `c0`) and the $|2\rangle$ points to component 1 (`c2`). All four acceptance criteria on lines 211–216 (`pi1 < 0.92`, `sep_em > 1.15 * sep`, `sep_em > 2.5 * sigma0`, `sigma1_em < 0.85 * sigma1`) pass because the code never checks whether component 0 actually matches the $|0\rangle$ cloud at `c0`!
- **Recommended Fix:** Before accepting the EM separation (lines 211–216), verify component 0 matches `c0` and `sigma0`:
  ```python
  w0 = 1.0 - w1
  w0_sum = float(np.sum(w0))
  d0_sq_final = (z1.real - c0.real) ** 2 + (z1.imag - c0.imag) ** 2
  sigma0_em = math.sqrt(max(0.5 * float(np.sum(w0 * d0_sq_final)) / max(w0_sum, 1.0), 0.0))
  c0_em_shift = float(abs(complex(np.sum(w0 * z1) / max(w0_sum, 1.0)) - c0))
  ```
  and require `w0_sum >= 5.0 and sigma0_em < 1.5 * sigma0 and c0_em_shift < 1.2 * sigma0`.

---

#### 4. [MEDIUM] Step 4 Ramsey Nyquist window ($\pm 25\ \text{MHz}$) aliases qubits detuned by $25\text{–}45\ \text{MHz}$ that aren't flat in Step 2
- **Files & Lines:**
  - `/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/steps/step4_ramsey.py`: line 29 (`RAMSEY_IDLE_NS = [0.0, 20.0, 80.0, 300.0, 1200.0, 5000.0]`)
  - `/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/analysis.py`: lines 707–711, 865–894
- **Root Cause:** A 40 ns lifted Gaussian pulse ($\sigma = 10$ ns) has spectral FWHM $\approx 37$ MHz, so a qubit detuned by 25–40 MHz from `approx_frequencies_ghz` can still excite noticeably in Step 2 (`is_flat == False`, skipping Step 2b). Because every delay in `RAMSEY_IDLE_NS` is a multiple of 20 ns (`gcd = 20 ns`), the unambiguous Nyquist band is strictly $[-25, +25]\ \text{MHz}$; any detuning $|df| > 25\ \text{MHz}$ aliases to $df \pm 50\ \text{MHz}$, corrupting `calibrated_freqs` for Steps 5 and 6.
- **Recommended Fix:** Shorten the minimum delay spacing, e.g., `RAMSEY_IDLE_NS = [0.0, 10.0, 40.0, 180.0, 900.0, 4500.0]` (Nyquist $\pm 50\ \text{MHz}$ at slightly *lower* Q cost, keeping ~4–5x spacing ratios for phase unwrapping), and add an anomaly flag in `fit_quadrature_ramsey` if `abs(df_opt) > 0.85 * f_nyq_ghz`.

---

#### 5. [MEDIUM] `fit_refined_rabi` upper bound (`1.35 * init_pi_amp`) can clip true resonant `pi_amp` after an off-resonant Step 2
- **Files & Lines:**
  - `/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/analysis.py`: lines 957–958 (`a_hi = min(1.50, 1.35 * float(init_pi_amp))`)
- **Root Cause:** Off-resonant Rabi oscillates faster ($\Omega_{\text{eff}} = \sqrt{\Omega^2 + \Delta\omega^2} > \Omega$), causing Step 2 to systematically underestimate `pi_amp`. At $\sim 20\text{–}22\ \text{MHz}$ detuning with 40 ns pulses, `true_pi_amp` can be $\sim 1.4\times$ the coarse Step 2 estimate, exceeding `1.35 * init_pi_amp` and getting clipped.
- **Recommended Fix:** Widen bounds to `a_lo = max(0.01, 0.60 * float(init_pi_amp))` and `a_hi = min(1.50, 1.65 * float(init_pi_amp))` with a denser grid (e.g., 1200 points).

---

#### 6. [MEDIUM] `Phase1Context.find_resume_file` silently resumes from `output_dir` when `--resume-dir` is omitted, and prioritizes stale `resume_dir` over newer `output_dir`
- **Files & Lines:**
  - `/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/context.py`: lines 146–156 (`find_resume_file`)
- **Root Cause:**
  1. When `self.resume_dir is None`, `self.output_dir != self.resume_dir` evaluates `True`, causing live execution to silently load pre-existing files in `--output-dir` even though `build_dry_run_specs(..., resume_dir=None)` quoted them as fresh queries.
  2. When both `--resume-dir dirA` and `--output-dir dirB` are passed and a resumed run is interrupted and retried with the same flags, `dirA` is checked *before* `dirB`, so a shorter partial sweep in `dirA` shadows newer progress already saved in `dirB`, re-spending Q on completed points.
- **Recommended Fix:** Return `None` immediately if `self.resume_dir is None`. When `self.resume_dir is not None`, check `self.output_dir / rel_path` first, then `self.resume_dir / rel_path`.

---

#### 7. [LOW] `pi2_amp` clipped to `0.5` instead of `1.0`, and `clamp_amp` lower-bound mismatch (`0.01` vs `0.005`)
- **Files & Lines:**
  - `/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/analysis.py`: lines 483, 1006
  - `/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/context.py`: line 25
- **Root Cause:** If `raw_pi_amp` is between `1.0` and `2.0` (e.g. `1.2`), `0.5 * raw_pi_amp = 0.6` is a completely valid hardware amplitude ($\le 1.0$) but gets unnecessarily clamped to `0.5`. Also `pi2_amp` allows `0.005` while `clamp_amp` clamps up to `0.01`.
- **Recommended Fix:** Clip `pi2_amp` to `[0.005, 1.0]` and set `clamp_amp(..., lo=0.005, hi=1.0)`.

---

#### 8. [LOW] `rabi_reprobe_fits` stored on `Phase1Context` but omitted from `phase1_summary.json`
- **Files & Lines:**
  - `/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/context.py`: lines 130, 231–252 (`build_summary`)
- **Root Cause:** `step2_rabi_coarse.py` populates `ctx.rabi_reprobe_fits[q]`, but `build_summary()` omits `"rabi_reprobe_fit"` from `qubits_summary[str(q)]`.
- **Recommended Fix:** Add `"rabi_reprobe_fit": self.rabi_reprobe_fits.get(q)` to `qubits_summary[str(q)]`.

---

#### 9. [LOW] Minor dry-run, edge-case, and hygiene items
- `/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/run_phase1.py` lines 151–155 & 175: `step2b_worst_case_5q_cost_q` prices the 4-point `rabi_reprobe` using a 1-pulse op instead of a 5-pulse op (underestimates worst-case 5q reprobe by `0.256 Q`).
- `/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/run_phase1.py` lines 496–510: Live mode checks `nominal_cost > args.max_q` before prompting, but does not abort early if `max_single_query_seconds >= 120.0` (server still refuses for free, but failing fast locally is cleaner).
- `/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/analysis.py` line 691: `a_init = max(float(mags[0]), 0.3)` assumes `idle_ns` is sorted; use `mags[int(np.argmin(t_ns))]`.
- `/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/analysis.py` line 54: unused local variable `n_params = len(p)`.
- `/Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/steps/step5_rabi_refined.py` line 169: On resume, prefer saved `metadata["initial_pi_amps"]` if present so `fit_refined_rabi` reproduces identically even if Step 2 was not loaded.


### Assistant (`2026-12-12T13:34:26Z`)

Audit complete and report sent to the caller (`VERDICT: NEEDS_FIXES`, with 2 HIGH, 4 MEDIUM, and 3 LOW findings).

---

<details>
<summary>Tool calls (4) — <code>2026-12-12T13:41:08Z</code></summary>

- `read_file`: /Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/analysis.py
- `read_file`: /Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/analysis.py
- `read_file`: /Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/context.py
- `read_file`: /Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/run_phase1.py

</details>

<details>
<summary>Tool calls (7) — <code>2026-12-12T13:41:13Z</code></summary>

- `read_file`: /Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/steps/step0_recon.py
- `read_file`: /Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/steps/step1_ground.py
- `read_file`: /Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/steps/step2_rabi_coarse.py
- `read_file`: /Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/steps/step3_excited.py
- `read_file`: /Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/steps/step4_ramsey.py
- `read_file`: /Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/steps/step5_rabi_refined.py
- `read_file`: /Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/phase1/steps/step6_t1.py

</details>

<details>
<summary>Tool calls (3) — <code>2026-12-12T13:41:28Z</code></summary>

- `read_file`: /Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/tests/test_phase1.py
- `read_file`: /Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/tests/test_phase1.py
- `read_file`: /Users/lorenzociocca/Desktop/Hackaton/HackatonQubiTO26/README.md

</details>

<details>
<summary>Tool calls (1) — <code>2026-12-12T13:41:33Z</code></summary>

- `send_message`

</details>

### Message Sent to Agent (`2026-12-12T13:41:33Z`)

## Phase 1 Core Calibration Suite — Re-Verification Audit

**VERDICT: PASS**

All 9 findings from the initial audit have been completely and cleanly resolved with zero regressions:

1. **[HIGH #1 — Resolved]** `phase1/analysis.py`:
   - `fit_quadrature_ramsey` now fits in well-conditioned O(1) natural units `p = [df_mhz, th0_rad, A, gamma2_per_us, b0]` with `t_us = t_ns / 1000.0` (so `2*pi*df_mhz*t_us == 2*pi*df_ghz*t_ns`).
   - Verified all 10 analytical Jacobian entries (including `d(pred_x)/d(gam) = -a*t_us*env*cos_a` and `d(pred_y)/d(gam) = +a*t_us*env*sin_a`), bounds (`gamma2 in [1/500, 1/0.02]`, guaranteed strictly positive), wrapped `th0_unwrap` seed, and exact delta-method error propagation `t2_err_us = gamma2_err / (gamma2_opt ** 2)`.
   - `_lm_fit` uses scale-invariant column-norm Marquardt damping (`Js = J / col_scale`, `step = step_s / col_scale`) and per-parameter relative step convergence.
   - `_param_errors_from_jac` uses column-normalized SVD of `J` (`diag_cov = (sum((vt.T**2) * inv_s2) / col_norms**2) * scale`), eliminating condition-number squaring and `inf`/`nan` risks (including safe zero-column handling).
2. **[HIGH #2 — Resolved]** `phase1/run_phase1.py` & `phase1/steps/step0..6`:
   - `_load_prereqs_for_subset` calls `mod.run_step(self.ctx, allow_live=False)`.
   - Every charged step (`step1_ground`, `step2_rabi_coarse` including `_run_step_2b` freq search + reprobe, `step3_excited`, `step4_ramsey` X & Y with `or` check in `has_saved_artifacts`, `step5_rabi_refined`, `step6_t1`) enforces `allow_live=False` before any `ctx.guarded_run()` call, raising a clear `RuntimeError` on missing/incomplete prerequisites with 0 Q spent.
3. **[MEDIUM #3 — Resolved]** `phase1/analysis.py` (`fit_iq_classifier`):
   - EM separation now checks `w0_sum >= 5.0`, `sigma0_em < 1.5 * sigma0`, and `c0_em_shift < 1.2 * sigma0`, preventing false lock-on to distant $|2\rangle$ leakage clouds while preserving genuine $|0\rangle + |1\rangle$ separation.
4. **[MEDIUM #4 — Resolved]** `phase1/steps/step4_ramsey.py`, `phase1/analysis.py`, `README.md`:
   - `RAMSEY_IDLE_NS = [0.0, 10.0, 40.0, 180.0, 900.0, 4500.0]` widens Nyquist to ±50 MHz (`gcd = 10 ns`) with matched-filter step `10 kHz` (22x finer than main lobe) and slightly lower nominal cost (`19.57008 Q`, reflected in README and tests); `near_ramsey_nyquist_limit` anomaly triggers above 85% of Nyquist.
5. **[MEDIUM #5 — Resolved]** `phase1/analysis.py` (`fit_refined_rabi`):
   - Search bounds widened to `[0.60, 1.65] * init_pi_amp` (clamped to `[0.01, 1.50]`) with 1200 grid points.
6. **[MEDIUM #6 — Resolved]** `phase1/context.py` (`find_resume_file`):
   - Returns `None` immediately when `resume_dir is None`; checks `output_dir` before `resume_dir` when resuming.
7. **[LOW #7, #8, #9 — Resolved]**
   - `pi2_amp` clipped to `[0.005, 1.0]` and `clamp_amp` aligned to `lo=0.005`.
   - `rabi_reprobe_fit` included in `phase1_summary.json`.
   - Worst-case 5-qubit Step 2b reprobe quoted with 5-pulse parallel op (`step2b_reprobe_5q_sample_ops`, free quote only); live mode aborts locally if `max_single_query_seconds >= 120 s`; `a_init` uses `argmin(t_ns)`; Step 5 preserves `metadata["initial_pi_amps"]` consistently across resume.

Zero remaining issues. Ready for live dry-run and calibration execution.

### Assistant (`2026-12-12T13:42:24Z`)

Re-verification complete and `VERDICT: PASS` sent to the caller.

---
