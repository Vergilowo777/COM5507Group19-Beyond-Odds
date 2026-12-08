#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python collector.py --max-events 12 --max-markets 12 --max-trade-pages 2 --max-price-tokens 8
printf '
完成：打开 data/runs/ 最新文件夹，查看 report_for_ppt.md 和 quality_report.csv。
'
