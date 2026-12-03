#!/bin/sh
cd "$(dirname "$0")"
python3 -m pip install -q duckdb openpyxl
python3 run.py
