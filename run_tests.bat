@echo off
setlocal
cd /d "%~dp0"
if not exist .venv python -m venv .venv
call .venv\Scripts\activate.bat
pip install -q -r requirements.txt
echo === API tests ===
python -m pytest -q tests
echo === Synthetic detector evaluation ===
python eval\run_eval.py --n 300 --seed 7
pause
