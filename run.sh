#!/usr/bin/env bash
# Mac / Linux launcher:  ./run.sh
set -e
cd "$(dirname "$0")"
[ -d .venv ] || python3 -m venv .venv
. .venv/bin/activate
pip install -q Flask
export GH_PIN="${GH_PIN:-1234}"
echo "Rider app    : http://127.0.0.1:5000/rider"
echo "Control room : http://127.0.0.1:5000/dispatch  (PIN $GH_PIN)"
python app.py
