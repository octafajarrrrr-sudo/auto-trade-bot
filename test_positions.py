import ccxt
import sys
import os

sys.path.insert(0, '/home/ubuntu/auto-trade-bot')
from core.config import BINANCE_API_KEY, BINANCE_SECRET_KEY
from execution.auto_trader import _symbol_futures, _conn

ex = ccxt.binanceusdm({
    'apiKey': BINANCE_API_KEY,
    'secret': BINANCE_SECRET_KEY,
    'options': {'defaultType': 'future'},
    'enableRateLimit': True,
})

try:
    ex.load_markets()
    print("=== AUTO_TRADES DOGE ENTRIES IN DB (WITH ALL COLUMNS) ===")
    with _conn() as c:
        cur = c.execute("SELECT id, symbol, direction, status, exit_reason, sl_order_id, tp1_order_id, tp2_order_id, quantity, entry_price, sl_price, tp1_price, tp2_price FROM auto_trades WHERE symbol='DOGE' ORDER BY id DESC")
        rows = cur.fetchall()
        for r in rows:
            print(f"Trade #{r[0]}: sym={r[1]}, dir={r[2]}, status={r[3]}, reason={r[4]}, sl_id={r[5]}, tp1_id={r[6]}, tp2_id={r[7]}, qty={r[8]}, entry={r[9]}, sl={r[10]}, tp1={r[11]}, tp2={r[12]}")
            
except Exception as e:
    import traceback
    traceback.print_exc()
