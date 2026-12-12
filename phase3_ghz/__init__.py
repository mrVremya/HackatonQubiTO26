"""Phase 3 — Alien-Aware `ghz5` Calibration, 5-Qubit Lindblad Digital Twin, and Verification Suite.

Uses ONLY Python standard library + NumPy (+ optional python-dotenv / certifi).
"""

from .simulator import (
    ALL_QUBITS,
    DEFAULT_COUPLED_PAIRS,
    ChipModel,
    build_parity_readout_ops,
    build_selective_cnot_ghz5_ops,
    build_textbook_4cz_ghz5_ops,
    ghz5_fidelity,
    lifted_gaussian_area_factor,
    optimize_selective_pulse_duration,
    simulate_ops,
    simulate_parity_sweep,
)

__all__ = [
    "ALL_QUBITS",
    "DEFAULT_COUPLED_PAIRS",
    "ChipModel",
    "build_parity_readout_ops",
    "build_selective_cnot_ghz5_ops",
    "build_textbook_4cz_ghz5_ops",
    "ghz5_fidelity",
    "lifted_gaussian_area_factor",
    "optimize_selective_pulse_duration",
    "simulate_ops",
    "simulate_parity_sweep",
]
