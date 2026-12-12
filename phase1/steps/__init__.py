"""Per-step calibration modules for Phase 1 Core Single-Qubit Calibration."""

from . import (
    step0_recon,
    step1_ground,
    step2_rabi_coarse,
    step3_excited,
    step4_ramsey,
    step5_rabi_refined,
    step6_t1,
)

STEP_MODULES = {
    0: step0_recon,
    1: step1_ground,
    2: step2_rabi_coarse,
    3: step3_excited,
    4: step4_ramsey,
    5: step5_rabi_refined,
    6: step6_t1,
}

__all__ = [
    "STEP_MODULES",
    "step0_recon",
    "step1_ground",
    "step2_rabi_coarse",
    "step3_excited",
    "step4_ramsey",
    "step5_rabi_refined",
    "step6_t1",
]
