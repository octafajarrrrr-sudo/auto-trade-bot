import sys
import os
import json
import sqlite3
import asyncio
from datetime import datetime, timezone

# Add parent directory to path so imports work correctly
sys.path.append("/home/ubuntu/auto-trade-bot")

from analysis.analyzer import CryptoBiasAnalyzer
from core.settings import load as cfg_load, save as cfg_save
import ccxt

async def main():
    print("=== MANUAL TRIGGER & FORCE EXECUTION ===")
    
    # 1. Force min_score to 9 in core/settings.json and settings.json
    paths = [
        "/home/ubuntu/auto-trade-bot/core/settings.json",
        "/home/ubuntu/auto-trade-bot/settings.json"
    ]
    for p in paths:
        if os.path.exists(p):
            try:
                with open(p, "r") as f:
                    data = json.load(f)
                data["min_score"] = 9
                data["auto_trade_enabled"] = True
                with open(p, "w") as f:
                    json.dump(data, f, indent=2)
                print(f"Updated settings at {p}: min_score=9, auto_trade_enabled=True")
            except Exception as e:
                print(f"Error updating {p}: {e}")

    # 2. Run scan
    print("Initializing Analyzer...")
    analyzer = CryptoBiasAnalyzer()
    
    print("Fetching candidate markets...")
    # Scan top volume candidates
    market = await analyzer.scan_market_by_volume(min_vol=5_000_000, max_symbols=15)
    if not market:
        print("No candidates found via volume scan, using default watch list: SOL, BTC, ETH")
        market = [("SOL", 10000000), ("BTC", 10000000), ("ETH", 10000000)]
        
    print(f"Analyzing {len(market)} candidates...")
    candidates = []
    
    for sym, vol in market:
        try:
            print(f"Scanning {sym}...")
            res = await analyzer.quick_scan(sym)
            if res:
                report, direction, score, ticker, tech, fund, bd = res
                if direction != "SKIP":
                    candidates.append({
                        "symbol": sym,
                        "direction": direction,
                        "score": score,
                        "ticker": ticker,
                        "tech": tech,
                        "fund": fund,
                        "bd": bd,
                        "report": report
                    })
                    print(f"Found active signal: {sym} {direction} Score={score}")
        except Exception as e:
            print(f"Error scanning {sym}: {e}")
            
    # 3. Determine natural vs boosted signal
    target_signal = None
    natural = False
    
    # Check if we have a natural score >= 9
    for c in candidates:
        if c["score"] >= 9:
            target_signal = c
            natural = True
            print(f"Detected natural high conviction signal: {c['symbol']} Score={c['score']}")
            break
            
    if not target_signal and candidates:
        # Sort candidates by score descending
        candidates.sort(key=lambda x: x["score"], reverse=True)
        target_signal = candidates[0]
        print(f"No natural high-conviction signal. Boosting highest candidate: {target_signal['symbol']} Score={target_signal['score']} -> 9")
        target_signal["score"] = 9
    
    # If still no target signal (no signals with bias at all), use SOL or BTC
    if not target_signal:
        print("No biased candidates. Force-creating a SOL LONG setup...")
        # Get SOL ticker
        ticker = await analyzer.get_binance_ticker("SOL")
        current_price = ticker["price"]
        target_signal = {
            "symbol": "SOL",
            "direction": "LONG",
            "score": 9,
            "ticker": ticker,
            "tech": {
                "execution": {
                    "entry": current_price,
                    "sl": current_price * 0.985,
                    "tp": {"TP1": current_price * 1.02, "TP2": current_price * 1.035},
                    "entry_mode": "MARKET"
                }
            },
            "exec_override": True
        }

    # 4. Insert into watchlist (ob_zones.db) as WATCHING with boundary surrounding current price
    symbol = target_signal["symbol"]
    direction = "LONG" if "LONG" in target_signal["direction"] or target_signal.get("exec_override") else "SHORT"
    score = target_signal["score"]
    
    ticker_data = target_signal.get("ticker") or await analyzer.get_binance_ticker(symbol)
    current_price = ticker_data["price"]
    
    # Set OB boundary very close to current price to trigger market entry immediately
    ob_low = current_price * 0.9995
    ob_high = current_price * 1.0005
    
    exec_data = {
        "entry": current_price,
        "sl": current_price * 0.985 if direction == "LONG" else current_price * 1.015,
        "tp": {
            "TP1": current_price * 1.02 if direction == "LONG" else current_price * 0.98,
            "TP2": current_price * 1.035 if direction == "LONG" else current_price * 0.965
        },
        "entry_mode": "MARKET"
    }
    
    db_path = "/home/ubuntu/auto-trade-bot/execution/ob_zones.db"
    with sqlite3.connect(db_path) as c:
        # Expire any other watching zones for this symbol to avoid conflicts
        c.execute("UPDATE ob_zones SET status='EXPIRED' WHERE symbol=? AND status='WATCHING'", (symbol,))
        # Insert
        c.execute("""
            INSERT INTO ob_zones 
            (symbol, direction, ob_high, ob_low, strength, bias, score, exec_data, created_at, status) 
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'WATCHING')
        """, (
            symbol,
            direction,
            ob_high,
            ob_low,
            5,
            f"BULLISH" if direction == "LONG" else "BEARISH",
            score,
            json.dumps(exec_data),
            datetime.now(timezone.utc).isoformat()
        ))
        
    print(f"Successfully inserted zone into ob_zones.db:")
    print(f"Symbol: {symbol} | Direction: {direction} | Price: {current_price}")
    print(f"OB Range: {ob_low} - {ob_high} (Touch triggered!)")
    print(f"SL: {exec_data['sl']} | TP1: {exec_data['tp']['TP1']} | TP2: {exec_data['tp']['TP2']}")
    
    # Close session
    await analyzer.close()
    
    # 5. Kill main.py so it restarts and reloads the watchlist
    print("Killing main.py process to trigger reload via systemd auto-restart...")
    os.system('pkill -f "python main.py" || kill -9 $(pgrep -f "python main.py")')
    print("Process killed. Systemd should restart the bot in 5 seconds.")

if __name__ == "__main__":
    asyncio.run(main())