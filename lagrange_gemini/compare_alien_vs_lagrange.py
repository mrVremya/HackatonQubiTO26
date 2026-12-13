#!/usr/bin/env python3
"""Compare Artifact X-5 (Alien Chip) vs. Lagrange (IQM Spark) GHZ5 & W5 fidelities with MEM.

Reads ONLY already-saved measurement files (zero live server or QPU calls):
  - Artifact X-5 IQ calibration: results/phase1/run_01/phase1_summary.json
  - Artifact X-5 best GHZ5 (v3, #293/#294): results/phase3_ghz/ghz5_v3/ghz5_v2_populations.json
  - Artifact X-5 best W5 (run_01, #272/#273): results/phase3_ghz/w5_run_01/w5_populations.json
  - Lagrange IQM Spark benchmark: lagrange_gemini/lagrange_results/benchmark_summary.json

Computes the exact same classical Z-basis Bhattacharyya/Hellinger fidelity and separable
tensor-product Measurement Error Mitigation (MEM / REM) with simplex projection as
``optimize_lagrange_ghz5_w5.py``, and saves a side-by-side comparison histogram + JSON
summary into ``lagrange_gemini/lagrange_results/``.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


REPO_ROOT = Path(__file__).resolve().parent.parent
PHASE1_SUMMARY = REPO_ROOT / "results/phase1/run_01/phase1_summary.json"
GROUND_BASELINE = REPO_ROOT / "results/phase1/run_01/step1_ground/ground_baseline.json"
ALIEN_GHZ5_POP = REPO_ROOT / "results/phase3_ghz/ghz5_v3/ghz5_v2_populations.json"
ALIEN_GHZ5_SUM = REPO_ROOT / "results/phase3_ghz/ghz5_v3/ghz5_v2_summary.json"
ALIEN_W5_POP = REPO_ROOT / "results/phase3_ghz/w5_run_01/w5_populations.json"
ALIEN_W5_SUM = REPO_ROOT / "results/phase3_ghz/w5_run_01/w5_verify_summary.json"
LAGRANGE_SUMMARY = Path(__file__).resolve().parent / "lagrange_results/benchmark_summary.json"
OUT_DIR = Path(__file__).resolve().parent / "lagrange_results"

GHZ5_IDEAL = {"00000": 0.5, "11111": 0.5}
W5_IDEAL = {
    "10000": 0.2,
    "01000": 0.2,
    "00100": 0.2,
    "00010": 0.2,
    "00001": 0.2,
}


def compute_classical_fidelity(probs: dict[str, float], ideal: dict[str, float]) -> float:
    """Exact Hellinger / Bhattacharyya fidelity F(P, Q) = (sum_s sqrt(P(s)*Q(s)))^2."""
    return float(
        sum(math.sqrt(max(0.0, probs.get(s, 0.0)) * p_id) for s, p_id in ideal.items()) ** 2
    )


def project_to_simplex(v: np.ndarray) -> np.ndarray:
    """Euclidean projection onto {x >= 0, sum(x) = 1} (Duchi et al., 2008)."""
    u = np.sort(v)[::-1]
    cssv = np.cumsum(u) - 1.0
    ind = np.arange(1, len(v) + 1)
    cond = u - cssv / ind > 0
    rho = ind[cond][-1]
    theta = cssv[cond][-1] / float(rho)
    return np.maximum(v - theta, 0.0)


def classify_alien_shots(result: dict[str, Any], clfs: dict[int, dict[str, Any]]) -> dict[str, int]:
    """Threshold Artifact X-5 single-shot IQ clouds into 5-bit strings q0 q1 q2 q3 q4."""
    n_shots = len(result["i"][0])
    counts: dict[str, int] = {}
    for s in range(n_shots):
        bits = []
        for q in range(5):
            idx = result["qubits"].index(q)
            clf = clfs[q]
            pt = np.array([result["i"][idx][s], result["q"][idx][s]], dtype=float)
            c0 = np.array([clf["c0_i"], clf["c0_q"]], dtype=float)
            u = np.array([clf["unit_i"], clf["unit_q"]], dtype=float)
            proj = float(((pt - c0) @ u) / clf["sep"])
            bits.append("1" if proj > 0.5 else "0")
        bstr = "".join(bits)
        counts[bstr] = counts.get(bstr, 0) + 1
    return counts


def apply_mem_q0_msb(
    counts: dict[str, int],
    e01_list: list[float],
    e10_list: list[float],
) -> dict[str, float]:
    """Apply separable 5-qubit MEM M^{-1} + simplex projection for bitstring order q0..q4."""
    n = 5
    total = sum(counts.values())
    p_raw = np.zeros(1 << n, dtype=float)
    if total > 0:
        for bstr, cnt in counts.items():
            p_raw[int(bstr, 2)] = cnt / total

    tensor = p_raw.reshape([2] * n)
    for q in range(n):
        e01, e10 = e01_list[q], e10_list[q]
        m_q = np.array([[1.0 - e01, e10], [e01, 1.0 - e10]], dtype=float)
        m_inv = np.linalg.inv(m_q)
        tensor = np.tensordot(m_inv, tensor, axes=([1], [q]))
        tensor = np.moveaxis(tensor, 0, q)

    p_mit = project_to_simplex(tensor.reshape(-1))
    return {
        format(idx, f"0{n}b"): float(prob)
        for idx, prob in enumerate(p_mit)
        if prob > 1e-6
    }


def main() -> None:
    with open(PHASE1_SUMMARY, encoding="utf-8") as f:
        p1 = json.load(f)
    with open(GROUND_BASELINE, encoding="utf-8") as f:
        gnd = json.load(f)
    with open(ALIEN_GHZ5_POP, encoding="utf-8") as f:
        alien_ghz_pop = json.load(f)
    with open(ALIEN_GHZ5_SUM, encoding="utf-8") as f:
        alien_ghz_sum = json.load(f)
    with open(ALIEN_W5_POP, encoding="utf-8") as f:
        alien_w5_pop = json.load(f)
    with open(ALIEN_W5_SUM, encoding="utf-8") as f:
        alien_w5_sum = json.load(f)
    with open(LAGRANGE_SUMMARY, encoding="utf-8") as f:
        lag = json.load(f)

    clfs = {q: p1["qubits"][str(q)]["iq_classifier"] for q in range(5)}

    # 1. Pure IQ-Gaussian overlap readout error matrix for Artifact X-5
    gauss_e01 = [
        0.5 * math.erfc(clfs[q]["sep"] / (2.0 * math.sqrt(2.0) * clfs[q]["sigma0"]))
        for q in range(5)
    ]
    gauss_e10 = [
        0.5 * math.erfc(clfs[q]["sep"] / (2.0 * math.sqrt(2.0) * clfs[q]["sigma1"]))
        for q in range(5)
    ]

    # Check empirical ground-state error from Phase 1 ground_baseline (n=300) for reference
    emp_gnd_e01 = []
    for q in range(5):
        res = gnd["result"]
        idx = res["qubits"].index(q)
        pts = np.column_stack([res["i"][idx], res["q"][idx]])
        c0 = np.array([clfs[q]["c0_i"], clfs[q]["c0_q"]])
        u = np.array([clfs[q]["unit_i"], clfs[q]["unit_q"]])
        proj = ((pts - c0) @ u) / clfs[q]["sep"]
        emp_gnd_e01.append(float(np.mean(proj > 0.5)))

    # 2. Classify & mitigate Artifact X-5 GHZ5 (v3, best live F'=0.746) & W5 (run_01, best live F'=0.917)
    alien_ghz_counts = classify_alien_shots(alien_ghz_pop["result"], clfs)
    alien_ghz_shots = sum(alien_ghz_counts.values())
    alien_ghz_raw_probs = {k: v / alien_ghz_shots for k, v in alien_ghz_counts.items()}
    alien_ghz_mem_probs = apply_mem_q0_msb(alien_ghz_counts, gauss_e01, gauss_e10)
    alien_ghz_f_raw = compute_classical_fidelity(alien_ghz_raw_probs, GHZ5_IDEAL)
    alien_ghz_f_mem = compute_classical_fidelity(alien_ghz_mem_probs, GHZ5_IDEAL)
    alien_ghz_f_true = float(alien_ghz_sum["submission"]["score"])

    alien_w5_counts = classify_alien_shots(alien_w5_pop["result"], clfs)
    alien_w5_shots = sum(alien_w5_counts.values())
    alien_w5_raw_probs = {k: v / alien_w5_shots for k, v in alien_w5_counts.items()}
    alien_w5_mem_probs = apply_mem_q0_msb(alien_w5_counts, gauss_e01, gauss_e10)
    alien_w5_f_raw = compute_classical_fidelity(alien_w5_raw_probs, W5_IDEAL)
    alien_w5_f_mem = compute_classical_fidelity(alien_w5_mem_probs, W5_IDEAL)
    alien_w5_f_true = float(alien_w5_sum["submission"]["score"])

    # 3. Extract Lagrange IQM Spark metrics
    lag_ghz_base = lag["ghz5"]["Textbook (Before)"]["fidelity"]
    lag_ghz_raw = lag["ghz5"]["Custom Cal-Opt"]["fidelity"]
    lag_ghz_mem = lag["ghz5"]["Custom + Cal-REM"]["fidelity"]
    lag_ghz_mem_probs = lag["ghz5"]["Custom + Cal-REM"]["probs"]
    lag_ghz_raw_probs = lag["ghz5"]["Custom Cal-Opt"]["probs"]

    lag_w5_base = lag["w5"]["Textbook (Before)"]["fidelity"]
    lag_w5_raw = lag["w5"]["Custom Cal-Opt"]["fidelity"]
    lag_w5_mem = lag["w5"]["Custom + Cal-REM"]["fidelity"]
    lag_w5_mem_probs = lag["w5"]["Custom + Cal-REM"]["probs"]
    lag_w5_raw_probs = lag["w5"]["Custom Cal-Opt"]["probs"]

    # 4. Save comparison JSON summary
    summary = {
        "alien_readout_model": {
            "method": "IQ-Gaussian overlap from phase1_summary.json (pure readout, no gate SPAM absorbed)",
            "per_qubit": {
                f"Q{q}": {
                    "snr": clfs[q]["snr"],
                    "gauss_e01": gauss_e01[q],
                    "gauss_e10": gauss_e10[q],
                    "emp_ground_e01_n300": emp_gnd_e01[q],
                }
                for q in range(5)
            },
        },
        "ghz5": {
            "lagrange_textbook_raw_f_cl": lag_ghz_base,
            "lagrange_custom_raw_f_cl": lag_ghz_raw,
            "lagrange_custom_mem_f_cl": lag_ghz_mem,
            "alien_v3_shots": alien_ghz_shots,
            "alien_v3_raw_f_cl": alien_ghz_f_raw,
            "alien_v3_mem_f_cl": alien_ghz_f_mem,
            "alien_v3_true_quantum_f": alien_ghz_f_true,
            "alien_v3_raw_probs": alien_ghz_raw_probs,
            "alien_v3_mem_probs": alien_ghz_mem_probs,
        },
        "w5": {
            "lagrange_textbook_raw_f_cl": lag_w5_base,
            "lagrange_custom_raw_f_cl": lag_w5_raw,
            "lagrange_custom_mem_f_cl": lag_w5_mem,
            "alien_run01_shots": alien_w5_shots,
            "alien_run01_raw_f_cl": alien_w5_f_raw,
            "alien_run01_mem_f_cl": alien_w5_f_mem,
            "alien_run01_true_quantum_f": alien_w5_f_true,
            "alien_run01_raw_probs": alien_w5_raw_probs,
            "alien_run01_mem_probs": alien_w5_mem_probs,
        },
    }
    summary_path = OUT_DIR / "alien_vs_lagrange_summary.json"
    with open(summary_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)

    # 5. Build 2x2 publication-quality comparison figure
    fig, axes = plt.subplots(2, 2, figsize=(16.5, 11.0))
    fig.patch.set_facecolor("#ffffff")

    # --- Top Row: Fidelity Bar Comparisons ---
    top_specs = [
        (
            axes[0, 0],
            "GHZ5 Fidelity: Lagrange IQM Spark vs. Artifact X-5 (Alien Chip)",
            [
                "Lagrange\nTextbook\n(Raw Z)",
                "Lagrange\nCustom Opt\n(Raw Z)",
                "Lagrange\nCustom + MEM\n(Mitigated Z)",
                "Alien X-5\nv3 Best\n(Raw Z)",
                "Alien X-5\nv3 + MEM\n(Mitigated Z)",
                "Alien X-5\nServer F'\n(Norm. Quantum)",
            ],
            [lag_ghz_base, lag_ghz_raw, lag_ghz_mem, alien_ghz_f_raw, alien_ghz_f_mem, alien_ghz_f_true],
            ["#94a3b8", "#10b981", "#7c3aed", "#f59e0b", "#ea580c", "#0f766e"],
            ["", "", "", "", "", "//"],
        ),
        (
            axes[0, 1],
            "W5 Fidelity: Lagrange IQM Spark vs. Artifact X-5 (Alien Chip)",
            [
                "Lagrange\nTextbook\n(Raw Z)",
                "Lagrange\nCustom Opt\n(Raw Z)",
                "Lagrange\nCustom + MEM\n(Mitigated Z)",
                "Alien X-5\nZero-CZ Best\n(Raw Z)",
                "Alien X-5\n+ MEM\n(Mitigated Z)",
                "Alien X-5\nServer F'\n(Norm. Quantum)",
            ],
            [lag_w5_base, lag_w5_raw, lag_w5_mem, alien_w5_f_raw, alien_w5_f_mem, alien_w5_f_true],
            ["#94a3b8", "#10b981", "#7c3aed", "#f59e0b", "#ea580c", "#0f766e"],
            ["", "", "", "", "", "//"],
        ),
    ]

    for ax, title, labels, vals, colors, hatches in top_specs:
        x = np.arange(len(labels))
        bars = ax.bar(x, vals, color=colors, width=0.62, edgecolor="#1e293b", linewidth=0.9, zorder=3)
        for bar, h in zip(bars, hatches):
            if h:
                bar.set_hatch(h)
        ax.axvline(2.5, color="#475569", linestyle="--", linewidth=1.2, alpha=0.75, zorder=2)
        ax.text(1.0, 1.075, "Lagrange IQM Spark (1024 shots)", ha="center", va="center",
                fontsize=9.5, fontweight="bold", color="#334155",
                bbox={"facecolor": "#f1f5f9", "edgecolor": "#cbd5e1", "boxstyle": "round,pad=0.25"})
        ax.text(4.0, 1.075, "Artifact X-5 Alien Chip (150 shots)", ha="center", va="center",
                fontsize=9.5, fontweight="bold", color="#9a3412",
                bbox={"facecolor": "#fff7ed", "edgecolor": "#fdba74", "boxstyle": "round,pad=0.25"})

        for bar, v in zip(bars, vals):
            ax.text(
                bar.get_x() + bar.get_width() / 2.0,
                v + 0.014,
                f"{v:.4f}",
                ha="center",
                va="bottom",
                fontsize=9.0,
                fontweight="bold",
                color="#0f172a",
                zorder=5,
            )

        ax.set_xticks(x)
        ax.set_xticklabels(labels, fontsize=8.5)
        ax.set_ylim(0.0, 1.15)
        ax.set_ylabel("Fidelity (Z-basis $F_{cl}$  /  Hatched = Norm. Quantum $F'$)", fontsize=9.5, fontweight="bold")
        ax.set_title(title, fontsize=11.5, fontweight="bold", pad=10, color="#0f172a")
        ax.grid(axis="y", linestyle=":", alpha=0.6, zorder=0)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)

    # --- Bottom Left: GHZ5 Bitstring Distribution Histogram (MEM vs Raw) ---
    ax_g = axes[1, 0]
    ghz_keys = ["00000", "11111", "01111", "10111", "11101", "00100", "01000", "other"]
    ghz_shown = set(ghz_keys[:-1])

    def extract_probs(pmap: dict[str, float], keys: list[str], shown: set[str]) -> list[float]:
        out = []
        for k in keys:
            if k == "other":
                out.append(sum(p for b, p in pmap.items() if b not in shown))
            else:
                out.append(pmap.get(k, 0.0))
        return out

    x = np.arange(len(ghz_keys))
    w = 0.20
    g_lag_raw = extract_probs(lag_ghz_raw_probs, ghz_keys, ghz_shown)
    g_lag_mem = extract_probs(lag_ghz_mem_probs, ghz_keys, ghz_shown)
    g_ali_raw = extract_probs(alien_ghz_raw_probs, ghz_keys, ghz_shown)
    g_ali_mem = extract_probs(alien_ghz_mem_probs, ghz_keys, ghz_shown)

    ax_g.bar(x - 1.5 * w, g_lag_raw, width=w, label=f"Lagrange Raw (F={lag_ghz_raw:.3f})", color="#6ee7b7", edgecolor="#1e293b", linewidth=0.6, zorder=3)
    ax_g.bar(x - 0.5 * w, g_lag_mem, width=w, label=f"Lagrange + MEM (F={lag_ghz_mem:.3f})", color="#7c3aed", edgecolor="#1e293b", linewidth=0.6, zorder=3)
    ax_g.bar(x + 0.5 * w, g_ali_raw, width=w, label=f"Alien X-5 Raw (F={alien_ghz_f_raw:.3f})", color="#fcd34d", edgecolor="#1e293b", linewidth=0.6, zorder=3)
    ax_g.bar(x + 1.5 * w, g_ali_mem, width=w, label=f"Alien X-5 + MEM (F={alien_ghz_f_mem:.3f})", color="#ea580c", edgecolor="#1e293b", linewidth=0.6, zorder=3)

    ax_g.axhline(0.5, color="#047857", linestyle="--", linewidth=1.2, alpha=0.85, label="Ideal target (0.50)", zorder=4)
    ax_g.set_xticks(x)
    ax_g.set_xticklabels(ghz_keys, fontsize=9.0, family="monospace")
    ax_g.set_ylim(0.0, 0.62)
    ax_g.set_ylabel("Probability", fontsize=9.5, fontweight="bold")
    ax_g.set_title("GHZ5 Bitstring Distribution: Raw vs. MEM (Lagrange vs. Alien X-5)", fontsize=11.0, fontweight="bold", pad=8)
    ax_g.grid(axis="y", linestyle=":", alpha=0.55, zorder=0)
    ax_g.spines["top"].set_visible(False)
    ax_g.spines["right"].set_visible(False)
    ax_g.legend(loc="upper right", fontsize=8.0, frameon=True, facecolor="#f8fafc")

    # --- Bottom Right: W5 Bitstring Distribution Histogram (MEM vs Raw) ---
    ax_w = axes[1, 1]
    w5_keys = ["10000", "01000", "00100", "00010", "00001", "00000", "other"]
    w5_shown = set(w5_keys[:-1])

    xw = np.arange(len(w5_keys))
    w_lag_raw = extract_probs(lag_w5_raw_probs, w5_keys, w5_shown)
    w_lag_mem = extract_probs(lag_w5_mem_probs, w5_keys, w5_shown)
    w_ali_raw = extract_probs(alien_w5_raw_probs, w5_keys, w5_shown)
    w_ali_mem = extract_probs(alien_w5_mem_probs, w5_keys, w5_shown)

    ax_w.bar(xw - 1.5 * w, w_lag_raw, width=w, label=f"Lagrange Raw (F={lag_w5_raw:.3f})", color="#6ee7b7", edgecolor="#1e293b", linewidth=0.6, zorder=3)
    ax_w.bar(xw - 0.5 * w, w_lag_mem, width=w, label=f"Lagrange + MEM (F={lag_w5_mem:.3f})", color="#7c3aed", edgecolor="#1e293b", linewidth=0.6, zorder=3)
    ax_w.bar(xw + 0.5 * w, w_ali_raw, width=w, label=f"Alien X-5 Raw (F={alien_w5_f_raw:.3f})", color="#fcd34d", edgecolor="#1e293b", linewidth=0.6, zorder=3)
    ax_w.bar(xw + 1.5 * w, w_ali_mem, width=w, label=f"Alien X-5 + MEM (F={alien_w5_f_mem:.3f})", color="#ea580c", edgecolor="#1e293b", linewidth=0.6, zorder=3)

    ax_w.axhline(0.2, color="#047857", linestyle="--", linewidth=1.2, alpha=0.85, label="Ideal target (0.20)", zorder=4)
    ax_w.set_xticks(xw)
    ax_w.set_xticklabels(w5_keys, fontsize=9.0, family="monospace")
    ax_w.set_ylim(0.0, 0.32)
    ax_w.set_ylabel("Probability", fontsize=9.5, fontweight="bold")
    ax_w.set_title("W5 Bitstring Distribution: Raw vs. MEM (Lagrange vs. Alien X-5)", fontsize=11.0, fontweight="bold", pad=8)
    ax_w.grid(axis="y", linestyle=":", alpha=0.55, zorder=0)
    ax_w.spines["top"].set_visible(False)
    ax_w.spines["right"].set_visible(False)
    ax_w.legend(loc="upper right", fontsize=8.0, frameon=True, facecolor="#f8fafc")

    fig.suptitle(
        "GHZ5 & W5 Benchmark: Lagrange IQM Spark vs. Artifact X-5 (Alien Chip) — Raw, MEM, and Normalized Quantum Fidelity",
        fontsize=13.0,
        fontweight="bold",
        y=0.985,
    )
    fig.text(
        0.5,
        0.952,
        "Note: MEM (Measurement Error Mitigation) is classical readout post-processing used ONLY as a diagnostic to separate readout error from gate/decoherence error.\n"
        "It does NOT improve the physical quantum state fidelity, and we do NOT use it as a strategy to increase entangled-state fidelity.",
        ha="center",
        va="top",
        fontsize=9.2,
        fontweight="bold",
        color="#7f1d1d",
        bbox={"facecolor": "#fef2f2", "edgecolor": "#fca5a5", "boxstyle": "round,pad=0.35", "linewidth": 1.1},
    )
    plt.tight_layout(rect=[0, 0, 1, 0.905])
    out_png = OUT_DIR / "alien_vs_lagrange_comparison.png"
    fig.savefig(out_png, dpi=180, bbox_inches="tight")
    plt.close(fig)

    print(f"Saved: {out_png}")
    print(f"Saved: {summary_path}")
    print(f"GHZ5 | Lagrange Raw={lag_ghz_raw:.4f} MEM={lag_ghz_mem:.4f} | Alien Raw={alien_ghz_f_raw:.4f} MEM={alien_ghz_f_mem:.4f} TrueF'={alien_ghz_f_true:.4f}")
    print(f"W5   | Lagrange Raw={lag_w5_raw:.4f} MEM={lag_w5_mem:.4f} | Alien Raw={alien_w5_f_raw:.4f} MEM={alien_w5_f_mem:.4f} TrueF'={alien_w5_f_true:.4f}")


if __name__ == "__main__":
    main()
