"""
Vantage MT5 Bot Trade Watcher
Monitors trades.csv for new entries and exits, reports via WhatsApp.
"""
import csv
import os
import sys
import json
import time
import requests
from datetime import datetime, timezone, timedelta

LOG_DIR = r"C:\Vantage_MT5_ServerBot\Vantage MT5 trading\mt5_bot\logs"
TRADES_FILE = os.path.join(LOG_DIR, "trades.csv")
STATE_FILE = os.path.join(LOG_DIR, ".watcher_state.json")

IST = timezone(timedelta(hours=5, minutes=30))


def load_state():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r") as f:
            return json.load(f)
    return {"last_line": 0, "open_trades": {}, "notified": []}


def save_state(state):
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=2)


def read_new_trades(last_line):
    """Read new lines from trades.csv since last_line."""
    new_trades = []
    if not os.path.exists(TRADES_FILE):
        return new_trades, last_line
    
    with open(TRADES_FILE, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        lines = list(reader)
    
    total_lines = len(lines)
    if total_lines > last_line:
        new_trades = lines[last_line:]
    
    return new_trades, total_lines


def format_trade_msg(trade):
    """Format a trade update message."""
    event = trade.get("event", "").strip()
    symbol = trade.get("symbol", "").strip()
    trade_type = trade.get("type", "").strip()
    entry_price = trade.get("entry_price", "").strip()
    exit_price = trade.get("exit_price", "").strip()
    pnl = trade.get("pnl", "").strip()
    exit_reason = trade.get("exit_reason", "").strip()
    trade_time = trade.get("trade_time", "").strip()
    lot_size = trade.get("lot_size", "").strip()
    sl = trade.get("stop_loss", "").strip()
    tp = trade.get("take_profit", "").strip()
    
    if event == "ENTRY":
        msg = (
            f"⚡ TRADE OPENED\n"
            f"Symbol: {symbol}\n"
            f"Type: {trade_type}\n"
            f"Entry: {entry_price}\n"
            f"Lot: {lot_size}\n"
            f"SL: {sl}\n"
            f"TP: {tp}\n"
            f"Time: {trade_time}"
        )
    elif event == "EXIT":
        pnl_val = float(pnl) if pnl else 0
        pnl_emoji = "🟢 PROFIT" if pnl_val > 0 else "🔴 LOSS" if pnl_val < 0 else "⚪ BREAK EVEN"
        msg = (
            f"❌ TRADE CLOSED\n"
            f"Symbol: {symbol}\n"
            f"Type: {trade_type}\n"
            f"Entry: {entry_price}\n"
            f"Exit: {exit_price}\n"
            f"Exit Reason: {exit_reason}\n"
            f"Result: {pnl_emoji}\n"
            f"PnL: ${pnl}\n"
            f"Time: {trade_time}"
        )
    else:
        msg = f"Trade update: {event} {symbol}"
    
    return msg


def check_trades():
    """Main check function."""
    state = load_state()
    new_trades, total_lines = read_new_trades(state["last_line"])
    
    if not new_trades:
        state["last_line"] = total_lines
        save_state(state)
        return None
    
    messages = []
    for trade in new_trades:
        event = trade.get("event", "").strip()
        trade_id = trade.get("id", "").strip() or trade.get("position_id", "").strip()
        trade_date = trade.get("trade_date", "").strip()
        
        if event == "ENTRY":
            state["open_trades"][trade_id] = {
                "symbol": trade.get("symbol", "").strip(),
                "type": trade.get("type", "").strip(),
                "entry": trade.get("entry_price", "").strip(),
                "sl": trade.get("stop_loss", "").strip(),
                "tp": trade.get("take_profit", "").strip(),
                "lot": trade.get("lot_size", "").strip(),
                "time": trade.get("trade_time", "").strip(),
            }
            msg_key = f"entry_{trade_id}_{trade_date}"
            if msg_key not in state["notified"]:
                state["notified"].append(msg_key)
                messages.append(format_trade_msg(trade))
                
        elif event == "EXIT":
            open_info = state["open_trades"].pop(trade_id, {})
            msg_key = f"exit_{trade_id}_{trade_date}"
            if msg_key not in state["notified"]:
                state["notified"].append(msg_key)
                messages.append(format_trade_msg(trade))
    
    # Keep notified list manageable
    state["notified"] = state["notified"][-200:]
    state["last_line"] = total_lines
    save_state(state)
    
    return messages


if __name__ == "__main__":
    result = check_trades()
    if result:
        for msg in result:
            print(msg)
            print("---")
    else:
        print("No new trades")
