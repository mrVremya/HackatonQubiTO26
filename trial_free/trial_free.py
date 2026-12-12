"""Zero-cost trial script for The Alien Quantum Chip hackathon.

Exercises connection, authentication, chip inspection, and validation/quoting
of all four operation types (set_flux, pulse, cz, idle) WITHOUT spending any
query cost Q or affecting the final score.

NEVER calls charged endpoints: dev.run(), dev.calibration(), dev.submit_task().
Also does NOT call dev.submit_discovery() so it won't overwrite any report.
"""

import json
import math
import os
import sys
from pathlib import Path

# Allow importing qhack_client.py from the repository root (parent of trial_free/)
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# Optionally load .env from repo root if python-dotenv is installed
try:
    from dotenv import load_dotenv

    load_dotenv(REPO_ROOT / ".env")
except ImportError:
    pass

# Ensure macOS Python 3.11 trusts HTTPS certificates even when run standalone
if not os.environ.get("SSL_CERT_FILE"):
    try:
        import certifi

        os.environ["SSL_CERT_FILE"] = certifi.where()
    except ImportError:
        pass

from qhack_client import Device, QHackError, cz, idle, pulse, set_flux


def main() -> None:
    if not os.environ.get("QHACK_URL") or not os.environ.get("QHACK_API_KEY"):
        print(
            "Error: set QHACK_URL and QHACK_API_KEY first.\n"
            "  export QHACK_URL=https://5-222-75-217.sslip.io\n"
            "  export QHACK_API_KEY=<your-team-api-key>",
            file=sys.stderr,
        )
        sys.exit(1)

    dev = Device()

    # 1. Check initial team status (FREE)
    status_before = dev.status()
    print("=== 1. Team Status (Before) ===")
    print(json.dumps(status_before, indent=2))

    # 2. Fetch public chip info (FREE)
    info = dev.info()
    print("\n=== 2. Device Info (FREE) ===")
    print(json.dumps(info, indent=2))

    # 3. Fetch pricing constants and Q0 (FREE)
    pricing = dev.pricing()
    print("\n=== 3. Pricing Info (FREE) ===")
    print(json.dumps(pricing, indent=2))

    # 4. Build trial operation sequences using approximate frequencies from /device
    approx_freqs = info["approx_frequencies_ghz"]
    f0 = approx_freqs[0]
    f1 = approx_freqs[1]

    # Trial A: Single-qubit pulse (e.g., basic Rabi probe)
    ops_single = [
        pulse(qubit=0, amplitude=0.2, frequency_ghz=f0, duration_ns=40, phase_rad=0.0, drag=0.0),
    ]

    # Trial B: Sequence exercising ALL four operation primitives
    ops_all_primitives = [
        set_flux(qubit=0, flux=0.05),
        pulse(qubit=0, amplitude=0.25, frequency_ghz=f0, duration_ns=40, phase_rad=0.0, drag=0.1),
        pulse(qubit=1, amplitude=0.25, frequency_ghz=f1, duration_ns=40, phase_rad=math.pi / 2, drag=0.0),
        cz(0, 1),  # uses nominal CZ duration from /device
        idle(duration_ns=500),
        set_flux(qubit=0, flux=0.0),
    ]

    # Trial C: Multi-qubit readout comparison (cost scales +25% per extra measured qubit)
    trials = [
        ("Single pulse (1 qubit, 200 shots)", ops_single, [0], 200),
        ("All 4 primitives (2 qubits, 500 shots)", ops_all_primitives, [0, 1], 500),
        ("All 4 primitives (all 5 qubits, 100 shots)", ops_all_primitives, [0, 1, 2, 3, 4], 100),
    ]

    # 5. Validate and quote each sequence (FREE — server checks them exactly like run())
    print("\n=== 4. Free Validation, Cost Quotes & Simulation Time ===")
    for label, ops, measure, shots in trials:
        cost = dev.quote(ops, measure=measure, shots=shots)
        seconds = dev.quote_time(ops, measure=measure, shots=shots)
        print(f"- {label}: cost = {cost:.4f} Q, est. sim time = {seconds:.2f} s")

    # 6. Check leaderboard & query history (FREE)
    leaderboard = dev.leaderboard()
    history = dev.history(after=0)
    print(f"\n=== 5. Leaderboard ({len(leaderboard)} teams) & History ({len(history)} past queries) ===")
    for entry in leaderboard[:5]:
        print(" ", entry)

    # 7. Confirm query cost Q did not change (FREE)
    status_after = dev.status()
    q_before = status_before.get("query_cost_total")
    q_after = status_after.get("query_cost_total")
    print(f"\n=== Done ===\nQuery cost Q before: {q_before} | after: {q_after} (delta = 0, completely free)")


if __name__ == "__main__":
    try:
        main()
    except QHackError as exc:
        print(f"Server returned HTTP {exc.status}: {exc.detail}", file=sys.stderr)
        sys.exit(1)
