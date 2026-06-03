"""
PAPER TRADER — Ultra Realistic Trading Simulator
- Menghitung Slippage Eksekusi (0.05%)
- Membebankan Komisi Maker/Taker (0.04%)
- Evaluasi Pessimistic (SL hit duluan jika SL & TP di candle yang sama)
"""
import sqlite3
import os
import logging
from datetime import datetime, timezone
from contextlib import contextmanager

from core.settings import get as cfg_get

DB_PATH = os.path.join(os.path.dirname(__file__), "trades.db")
logger = logging.getLogger(__name__)

SLIPPAGE_PCT   = cfg_get("paper_slippage_pct") or 0.0005
COMMISSION_PCT = cfg_get("paper_commission_pct") or 0.0004

@contextmanager
def _conn():
    """Context manager: buka koneksi, commit on success, rollback on error, selalu tutup."""
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def init_db():
    with _conn() as c:
        c.execute("""
            CREATE TABLE IF NOT EXISTS positions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT NOT NULL,
                direction TEXT NOT NULL,
                entry_price REAL NOT NULL,
                sl_price REAL NOT NULL,
                tp1_price REAL NOT NULL,
                tp2_price REAL NOT NULL,
                position_usd REAL NOT NULL,
                quantity REAL NOT NULL,
                status TEXT DEFAULT 'OPEN',
                highest_price REAL,
                lowest_price REAL,
                exit_price REAL,
                pnl_usd REAL,
                pnl_pct REAL,
                opened_at TEXT,
                closed_at TEXT
            )
        """)

def open_position(symbol: str, direction: str, raw_entry: float, raw_sl: float, 
                  tp1: float, tp2: float, position_usd: float, quantity: float,
                  tp3: float = 0, tp4: float = 0) -> int:
    """Membuka posisi dengan perhitungan slippage eksekusi."""
    # Terapkan Slippage untuk mendapatkan harga eksekusi asli yang lebih buruk
    if direction == "LONG":
        true_entry = raw_entry * (1 + SLIPPAGE_PCT)
        true_sl = raw_sl * (1 - SLIPPAGE_PCT)
    else:
        true_entry = raw_entry * (1 - SLIPPAGE_PCT)
        true_sl = raw_sl * (1 + SLIPPAGE_PCT)
    
    # Deduct entry commission
    entry_fee_usd = position_usd * COMMISSION_PCT
    tp_partial = cfg_get("tp_partial") or "50_50"
    
    with _conn() as c:
        cur = c.execute("""
            INSERT INTO positions 
            (symbol, direction, entry_price, sl_price, tp1_price, tp2_price, tp3_price, tp4_price,
             position_usd, quantity, highest_price, lowest_price, opened_at, pnl_usd, tp_partial, initial_sl)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            symbol, direction, true_entry, true_sl, tp1, tp2, tp3, tp4,
            position_usd, quantity, true_entry, true_entry, 
            datetime.now(timezone.utc).isoformat(),
            -entry_fee_usd, tp_partial, true_sl
        ))
        logger.info(f"OPEN {direction} {symbol} @ {true_entry:.5f} | Size: ${position_usd:.2f} | TP Mode: {tp_partial}")
        return cur.lastrowid

def evaluate_positions(current_prices: dict, analyzers_dict: dict = None):
    """
    current_prices adalah dict: {"BTC": {"high": 60000, "low": 59000, "close": 59500}}
    """
    from execution.risk_manager import update_circuit_breaker
    from execution.smart_sl import calculate_adaptive_trailing, apply_time_decay_sl, calc_smart_sl, detect_pullback, calc_atr, PHASE_TRAILING
    
    with _conn() as c:
        cols_info = c.execute("PRAGMA table_info(positions)").fetchall()
        cols = [col[1] for col in cols_info]
        open_trades = c.execute("SELECT * FROM positions WHERE status='OPEN'").fetchall()
    
    for row in open_trades:
        trade = dict(zip(cols, row))
        sym = trade["symbol"]
        
        if sym not in current_prices:
            continue
            
        px = current_prices[sym]
        high = px["high"]
        low = px["low"]
        close = px["close"]
        
        direction = trade["direction"]
        entry = trade["entry_price"]
        sl = trade["sl_price"]
        tp1 = trade["tp1_price"]
        tp2 = trade["tp2_price"]
        tp3 = trade.get("tp3_price") or 0
        tp4 = trade.get("tp4_price") or 0
        qty = trade["quantity"]
        pnl_usd_base = trade["pnl_usd"] or 0
        tp_partial = trade.get("tp_partial") or cfg_get("tp_partial") or "50_50"
        
        # Update extreme points
        new_highest = max(trade["highest_price"] or entry, high)
        new_lowest = min(trade["lowest_price"] or entry, low)
        extreme_price = new_highest if direction == "LONG" else new_lowest
        
        hit_type = None
        exit_price = None
        
        # ── Time-Decay SL (Function 4.2) ──
        # We need ATR here. For paper trade, we'll try to get it from ohlcv if possible.
        atr = 0
        ohlcv = []
        if analyzers_dict and sym in analyzers_dict:
            try:
                # This is a bit complex for paper trader, maybe just use a fixed small % or fetch.
                # Let's assume we can get ATR from technical analysis if passed.
                pass
            except Exception: pass
        
        # Fallback if no ATR: use 1% of price as proxy for SL tightening if needed, but better to get real ATR.
        # For now, if no ATR is available, skip decay logic or use dummy.
        # Actually, evaluate_positions is called from main.py which has access to analyzers.
        
        tp1_hit = int(trade.get("tp1_hit") or 0)
        tp2_hit = int(trade.get("tp2_hit") or 0)
        tp3_hit = int(trade.get("tp3_hit") or 0)
        
        # ── PESSIMISTIC EVALUATION ──
        if direction == "LONG":
            if low <= sl:
                hit_type = "LOSS_SL" if (tp1_hit == 0 and tp2_hit == 0) else "EXIT_SL_TRAILING"
                exit_price = sl
            elif tp_partial == "30_30_30_10":
                if high >= tp4 and tp4 > 0: # TP4 is the final trail goal or moon bag
                    hit_type = "WIN_TP4"
                    exit_price = tp4 * (1 - SLIPPAGE_PCT)
                elif not tp3_hit and high >= tp3 and tp3 > 0:
                    hit_type = "WIN_TP3"
                    exit_price = tp3 * (1 - SLIPPAGE_PCT)
                elif not tp2_hit and high >= tp2:
                    hit_type = "WIN_TP2_PARTIAL"
                    exit_price = tp2 * (1 - SLIPPAGE_PCT)
                elif not tp1_hit and high >= tp1:
                    hit_type = "WIN_TP1_PARTIAL"
                    exit_price = tp1 * (1 - SLIPPAGE_PCT)
            elif tp_partial == "100_TP1":
                if high >= tp1:
                    hit_type = "WIN_TP1_FULL"
                    exit_price = tp1 * (1 - SLIPPAGE_PCT)
            else: # default 50_50
                if high >= tp2:
                    hit_type = "WIN_TP2_FULL"
                    exit_price = tp2 * (1 - SLIPPAGE_PCT)
                elif not tp1_hit and high >= tp1:
                    hit_type = "WIN_TP1_PARTIAL"
                    exit_price = tp1 * (1 - SLIPPAGE_PCT)
        else: # SHORT
            if high >= sl:
                hit_type = "LOSS_SL" if (tp1_hit == 0 and tp2_hit == 0) else "EXIT_SL_TRAILING"
                exit_price = sl
            elif tp_partial == "30_30_30_10":
                if low <= tp4 and tp4 > 0:
                    hit_type = "WIN_TP4"
                    exit_price = tp4 * (1 + SLIPPAGE_PCT)
                elif not tp3_hit and low <= tp3 and tp3 > 0:
                    hit_type = "WIN_TP3"
                    exit_price = tp3 * (1 + SLIPPAGE_PCT)
                elif not tp2_hit and low <= tp2:
                    hit_type = "WIN_TP2_PARTIAL"
                    exit_price = tp2 * (1 + SLIPPAGE_PCT)
                elif not tp1_hit and low <= tp1:
                    hit_type = "WIN_TP1_PARTIAL"
                    exit_price = tp1 * (1 + SLIPPAGE_PCT)
            elif tp_partial == "100_TP1":
                if low <= tp1:
                    hit_type = "WIN_TP1_FULL"
                    exit_price = tp1 * (1 + SLIPPAGE_PCT)
            else: # default 50_50
                if low <= tp2:
                    hit_type = "WIN_TP2_FULL"
                    exit_price = tp2 * (1 + SLIPPAGE_PCT)
                elif not tp1_hit and low <= tp1:
                    hit_type = "WIN_TP1_PARTIAL"
                    exit_price = tp1 * (1 + SLIPPAGE_PCT)

        if hit_type:
            # Handle Partial vs Full
            is_partial = "_PARTIAL" in hit_type
            multiplier = 1.0
            if is_partial:
                if "TP1" in hit_type: multiplier = 0.3 if tp_partial == "30_30_30_10" else 0.5
                elif "TP2" in hit_type: multiplier = 0.3
                elif "TP3" in hit_type: multiplier = 0.3
            else:
                # Full close: remaining quantity
                already_closed = 0
                if tp1_hit: already_closed += (0.3 if tp_partial == "30_30_30_10" else 0.5)
                if tp2_hit: already_closed += 0.3
                if tp3_hit: already_closed += 0.3
                multiplier = 1.0 - already_closed

            pnl_segment = (exit_price - entry) * (qty * multiplier) if direction == "LONG" else (entry - exit_price) * (qty * multiplier)
            fee = (exit_price * qty * multiplier) * COMMISSION_PCT
            net_pnl_segment = pnl_segment - fee
            total_pnl_usd = pnl_usd_base + net_pnl_segment
            
            if is_partial:
                # Record partial hit and move SL if needed
                update_fields = {"pnl_usd": round(total_pnl_usd, 2), "highest_price": new_highest, "lowest_price": new_lowest}
                if "TP1" in hit_type: 
                    update_fields["tp1_hit"] = 1
                    update_fields["sl_price"] = entry # Move to BE
                    update_fields["trail_phase"] = 1
                elif "TP2" in hit_type:
                    update_fields["tp2_hit"] = 1
                    if tp_partial == "30_30_30_10": pass # Already BE
                elif "TP3" in hit_type:
                    update_fields["tp3_hit"] = 1
                    update_fields["trail_phase"] = 2 # Start Adaptive Trailing
                
                set_str = ", ".join([f"{k}=?" for k in update_fields.keys()])
                with _conn() as c:
                    c.execute(f"UPDATE positions SET {set_str} WHERE id=?", list(update_fields.values()) + [trade["id"]])
                
                logger.info(f"PARTIAL {hit_type} {sym} | {multiplier*100}% Closed @ {exit_price:.5f} | Total PnL: ${total_pnl_usd:.2f}")
            else:
                # Full close
                pnl_pct = total_pnl_usd / trade["position_usd"] * 100
                with _conn() as c:
                    c.execute("""
                        UPDATE positions SET status=?, exit_price=?, pnl_usd=?, pnl_pct=?, closed_at=?,
                        highest_price=?, lowest_price=? WHERE id=?
                    """, (hit_type, exit_price, round(total_pnl_usd, 2), round(pnl_pct, 2),
                          datetime.now(timezone.utc).isoformat(), new_highest, new_lowest, trade["id"]))
                
                logger.info(f"FULL CLOSE {sym} ({hit_type}) | PnL: ${total_pnl_usd:.2f} ({pnl_pct:.2f}%)")
                update_circuit_breaker(total_pnl_usd)
        else:
            # Not hit, update trailing SL if in PHASE_TRAILING
            trail_phase = int(trade.get("trail_phase") or 0)
            current_sl = sl
            
            # Smart SL update in evaluate_positions for paper trade
            # In a real scenario, we'd fetch ATR/ADX here.
            # For simplicity, we'll just update extreme points.
            with _conn() as c:
                c.execute("UPDATE positions SET highest_price=?, lowest_price=? WHERE id=?", 
                          (new_highest, new_lowest, trade["id"]))

# ── 3. Read API untuk Dashboard & Telegram ────────────────────────

def get_open_positions() -> list[dict]:
    with _conn() as c:
        cols_info = c.execute("PRAGMA table_info(positions)").fetchall()
        cols = [col[1] for col in cols_info]
        rows = c.execute("SELECT * FROM positions WHERE status='OPEN' ORDER BY id DESC").fetchall()
    return [dict(zip(cols, r)) for r in rows]

def get_closed_positions(limit: int = 100) -> list[dict]:
    with _conn() as c:
        cols_info = c.execute("PRAGMA table_info(positions)").fetchall()
        cols = [col[1] for col in cols_info]
        rows = c.execute("SELECT * FROM positions WHERE status != 'OPEN' ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(zip(cols, r)) for r in rows]

def get_paper_stats() -> dict:
    with _conn() as c:
        rows = c.execute("SELECT status, pnl_pct, pnl_usd FROM positions WHERE status != 'OPEN'").fetchall()
        open_count = c.execute("SELECT COUNT(*) FROM positions WHERE status='OPEN'").fetchone()[0]
        
    total = len(rows)
    wins = [r for r in rows if str(r[0]).startswith("WIN")]
    losses = [r for r in rows if r[0] == "LOSS_SL"]
    winrate = round(len(wins) / total * 100, 1) if total else 0
    avg_pnl_pct = round(sum(r[1] or 0 for r in rows) / total, 2) if total else 0
    total_pnl_usd = round(sum(r[2] or 0 for r in rows), 2)
    
    return {
        "open": open_count,
        "total": total,
        "wins": len(wins),
        "losses": len(losses),
        "winrate": winrate,
        "avg_pnl": avg_pnl_pct,
        "total_pnl_usd": total_pnl_usd
    }

def get_performance_by_symbol() -> list[dict]:
    with _conn() as c:
        rows = c.execute("""
            SELECT symbol, COUNT(*) as total,
                   SUM(CASE WHEN status LIKE 'WIN%' THEN 1 ELSE 0 END) as wins,
                   SUM(CASE WHEN status='LOSS_SL' THEN 1 ELSE 0 END) as losses,
                   ROUND(AVG(pnl_pct), 2) as avg_pnl,
                   ROUND(SUM(pnl_usd), 2) as total_pnl
            FROM positions
            WHERE status != 'OPEN'
            GROUP BY symbol
            ORDER BY total_pnl DESC
        """).fetchall()
    return [{"symbol":r[0],"total":r[1],"wins":r[2],"losses":r[3],
             "avg_pnl":r[4],"total_pnl":r[5]} for r in rows]

def close_position_manual(pos_id: int, exit_price: float):
    """Untuk tombol tutup manual dari Telegram/Dashboard."""
    from execution.risk_manager import update_circuit_breaker
    with _conn() as c:
        # Ambil data posisi
        cols_info = c.execute("PRAGMA table_info(positions)").fetchall()
        cols = [col[1] for col in cols_info]
        row = c.execute("SELECT * FROM positions WHERE id=? AND status='OPEN'", (pos_id,)).fetchone()
        if not row: return False
        
        trade = dict(zip(cols, row))
        qty = trade["quantity"]
        entry = trade["entry_price"]
        direction = trade["direction"]
        pnl_usd_base = trade["pnl_usd"] or 0
        
        # Kalkulasi manual
        if direction == "LONG":
            gross_pnl = (exit_price - entry) * qty
        else:
            gross_pnl = (entry - exit_price) * qty
            
        exit_fee = (exit_price * qty) * COMMISSION_PCT
        net_pnl_usd = gross_pnl + pnl_usd_base - exit_fee
        pnl_pct = net_pnl_usd / trade["position_usd"] * 100
        
        c.execute("""
            UPDATE positions SET 
            status='CLOSED_MANUAL', exit_price=?, pnl_usd=?, pnl_pct=?, closed_at=?
            WHERE id=?
        """, (exit_price, round(net_pnl_usd, 2), round(pnl_pct, 2),
              datetime.now(timezone.utc).isoformat(), pos_id))
        
    logger.info(f"MANUAL CLOSE {trade['symbol']} | PnL: ${net_pnl_usd:.2f}")
    update_circuit_breaker(net_pnl_usd)
    # pnl_r = PnL dalam satuan R (risk unit): pnl / (SL distance %)
    sl_dist = abs(entry - trade["sl_price"]) / entry if entry else 1
    pnl_r   = round((net_pnl_usd / trade["position_usd"]) / sl_dist, 2) if sl_dist else 0
    return {
        "pnl_pct": round(pnl_pct, 2),
        "pnl_usd": round(net_pnl_usd, 2),
        "pnl_r":   pnl_r,
    }

def _migrate_db():
    """Tambah kolom baru tanpa merusak data lama."""
    new_cols = [
        ("tp1_hit",    "INTEGER DEFAULT 0"),
        ("initial_sl", "REAL    DEFAULT 0"),
        ("trail_phase", "INTEGER DEFAULT 0"),
        ("extreme_price", "REAL DEFAULT 0"),
        ("tp3_price",  "REAL DEFAULT 0"),
        ("tp4_price",  "REAL DEFAULT 0"),
        ("tp2_hit",    "INTEGER DEFAULT 0"),
        ("tp3_hit",    "INTEGER DEFAULT 0"),
        ("tp4_hit",    "INTEGER DEFAULT 0"),
        ("tp_partial", "TEXT"),
    ]
    with _conn() as c:
        for col, defn in new_cols:
            try:
                c.execute(f"ALTER TABLE positions ADD COLUMN {col} {defn}")
                logger.info(f"[PaperTrader] DB migrated: tambah kolom {col}")
            except Exception:
                pass  # Kolom sudah ada

# Init and migrate on load
init_db()
_migrate_db()
