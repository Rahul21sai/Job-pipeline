"""Run the real monitor loop in its own process with local fakes at the network edge.

Arguments: work folder, Telegram port. The board reads its listings from board.json.
"""
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch

work, port = Path(sys.argv[1]), int(sys.argv[2])
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

# The owner's .env must not reach this process.
with patch("dotenv.dotenv_values", return_value={}), patch("dotenv.load_dotenv"):
    from jobfinder import config, monitor, monitor_delivery, priority_prepare, watch

config.ROOT = work
config.DB_PATH = work / "jobs.db"
watch.STATE = work / "watch.db"
priority_prepare.MASTER = work / "master.txt"
os.environ["TELEGRAM_BOT_TOKEN"] = "123456789:" + "A" * 35
os.environ["TELEGRAM_CHAT_ID"] = "123456789"
monitor_delivery.connector_vault.directory = lambda: work / "accounts"
monitor_delivery.HTTPSConnection = lambda _host, timeout: HTTPConnection("127.0.0.1", port, timeout=timeout)


def fetch(source, raw):
    jobs = json.loads((work / "board.json").read_text(encoding="utf-8"))
    return watch.snapshot(source.board, get=lambda _: {"jobs": jobs}, capture=raw)


monitor._fetch = fetch
source = monitor.Source("greenhouse:hackerrank", "HackerRank", 1)
raise SystemExit(monitor.run(monitor.Settings((source,), "telegram", False)))
