"""
Check for new trades and print them (cron job will send via Hermes).
"""
import sys
import os
sys.path.insert(0, r"C:\Vantage_MT5_ServerBot\Vantage MT5 trading\mt5_bot\logs")
from watcher import check_trades

result = check_trades()
if result:
    for msg in result:
        print(msg)
        print("---")
