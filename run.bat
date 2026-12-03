@echo off
cd /d "%~dp0"
python -m pip install -q duckdb openpyxl
python run.py
pause
