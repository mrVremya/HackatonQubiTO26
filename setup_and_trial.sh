#!/usr/bin/env bash
set -euo pipefail

# Move to the workspace directory containing this script
cd "$(dirname "$0")"

echo "=== 2. Setting up virtual environment and installing dependencies ==="
if [[ ! -d ".venv" ]]; then
  python3 -m venv .venv
fi

export QHACK_URL=https://5-222-75-217.sslip.io
export QHACK_API_KEY=qh_VNx0KMggj1taaAHEvo2vQ2E8wcN0OP5Z

if [[ "$QHACK_API_KEY" == "PASTE_YOUR_API_KEY_HERE" || -z "$QHACK_API_KEY" ]]; then
  echo "Error: replace PASTE_YOUR_API_KEY_HERE with your team's API key in setup_and_trial.sh." >&2
  exit 1
fi

echo "=== 1. Checking Python version ==="
python3 --version


# shellcheck disable=SC1091
# source .venv/bin/activate
# pip install --upgrade pip --quiet
# pip install numpy matplotlib certifi
# export SSL_CERT_FILE="$(python3 -c 'import certifi; print(certifi.where())')"

# echo "=== 3. Downloading client and example files (free) ==="
# curl -fsSLO "$QHACK_URL/client/qhack_client.py"
# curl -fsSLO "$QHACK_URL/client/rabi_sweep.py"
# curl -fsSLO "$QHACK_URL/client/rabi_sweep.ipynb"

echo "=== 4. Checking server health (free) ==="
curl -fsS "$QHACK_URL/health"
echo ""

# echo "=== 5. Running zero-cost trial script ==="
# python3 trial_free/trial_free.py
