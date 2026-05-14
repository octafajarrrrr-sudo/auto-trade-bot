"""
AUTO TRADER — Binance USDT-M Futures Execution Engine
======================================================
- Eksekusi order nyata via Binance Futures API (ccxt)
- Hitung margin dari settings: persentase balance atau nilai USD tetap
- Set leverage otomatis sebelum entry
- Pasang SL sebagai stop-market order
- Pasang TP partial (reduce-only limit) sesuai setting tp_partial:
    TP1  → close 50% di TP1 (reduce-only), sisa 50% di TP2
    TP2  → close 100% di TP2 (tidak ada TP1 order)
    NONE → tidak pasang TP order (exit manual)
- Semua aktivitas dilog ke auto_trade.db (terpisah dari paper_trader)
"""

import ccxt
import sqlite3
import logging
import os
from contextlib import contextmanager
from datetime import datetime, timezone
from core.settings import get as cfg_get
from core.config import BINANCE_API_KEY, BINANCE_SECRET_KEY

logger = logging.getLogger(__name__)

# ── Database ──────────────────────────────────────────────────────────────────
DB_PATH = os.path.join(os.path.dirname(__file__), "auto_trade.db")

@contextmanager
def _conn():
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
            CREATE TABLE IF NOT EXISTS auto_trades (
                id             INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol         TEXT    NOT NULL,
                direction      TEXT    NOT NULL,
                entry_price    REAL    NOT NULL,
                sl_price       REAL    NOT NULL,
                tp1_price      REAL    NOT NULL,
                tp2_price      REAL    NOT NULL,
                margin_usd     REAL    NOT NULL,
                leverage       INTEGER NOT NULL,
                quantity       REAL    NOT NULL,
                position_usd   REAL    NOT NULL,
                tp_partial     TEXT    NOT NULL,

                -- order IDs Binance
                entry_order_id  TEXT,
                sl_order_id     TEXT,
                tp1_order_id    TEXT,
                tp2_order_id    TEXT,

                -- hasil
                status          TEXT    DEFAULT 'OPEN',
                exit_price      REAL,
                pnl_usd         REAL,
                pnl_pct         REAL,
                exit_reason     TEXT,

                opened_at       TEXT,
                closed_at       TEXT,
                notes           TEXT
            )
        """)

init_db()

# ── CCXT Exchange ─────────────────────────────────────────────────────────────
def _get_exchange() -> ccxt.binanceusdm:
    """Buat instance ccxt Binance USDT-M Futures."""
    return ccxt.binanceusdm({
        "apiKey":  BINANCE_API_KEY,
        "secret":  BINANCE_SECRET_KEY,
        "options": {"defaultType": "future"},
        "enableRateLimit": True,
    })

# ── Helpers ───────────────────────────────────────────────────────────────────
def _symbol_futures(symbol: str) -> str:
    """Ubah 'BTC' → 'BTC/USDT:USDT' (format ccxt futures)."""
    sym = symbol.upper().replace("USDT", "").replace("/", "")
    return f"{sym}/USDT:USDT"

def _round_qty(qty: float, step: float) -> float:
    """Bulatkan quantity ke step size Binance."""
    import math
    if step <= 0:
        return round(qty, 8)
    decimals = max(0, -int(math.floor(math.log10(step))))
    return round(round(qty / step) * step, decimals)

def _round_price(price: float, tick: float) -> float:
    """Bulatkan harga ke tick size."""
    import math
    if tick <= 0:
        return round(price, 8)
    decimals = max(0, -int(math.floor(math.log10(tick))))
    return round(round(price / tick) * tick, decimals)

# ── Main: Get margin from settings ────────────────────────────────────────────
def calculate_margin_usd(balance: float) -> float:
    """
    Hitung margin dalam USD berdasarkan settings:
    - margin_type = 'percentage' → margin_value % dari balance
    - margin_type = 'usd'        → margin_value USD langsung
    """
    margin_type  = cfg_get("margin_type")  or "percentage"
    margin_value = cfg_get("margin_value") or 5.0

    if margin_type == "usd":
        return float(margin_value)
    else:  # percentage
        pct = float(margin_value) / 100.0
        return round(balance * pct, 2)

# ── Core: Open Trade ──────────────────────────────────────────────────────────
def open_auto_trade(
    symbol: str,
    direction: str,       # "LONG" atau "SHORT"
    entry_price: float,   # dari signal (harga referensi, bukan order price)
    sl_price: float,
    tp1_price: float,
    tp2_price: float,
) -> dict:
    """
    Buka posisi nyata di Binance Futures:
    1. Ambil balance → hitung margin
    2. Set leverage
    3. Market entry order
    4. Stop-market SL order
    5. TP order(s) sesuai setting tp_partial
    Return: dict hasil eksekusi
    """
    leverage   = int(cfg_get("leverage")   or 5)
    tp_partial = str(cfg_get("tp_partial") or "TP1").upper()

    sym_futures = _symbol_futures(symbol)

    try:
        ex = _get_exchange()
        ex.load_markets()

        # ── 1. Ambil balance ──────────────────────────────────────────────────
        bal_info = ex.fetch_balance()
        balance  = float(bal_info.get("USDT", {}).get("free", 0))
        if balance <= 0:
            return _fail(f"Balance USDT tidak cukup ({balance})")

        margin_usd   = calculate_margin_usd(balance)
        position_usd = margin_usd * leverage  # notional value

        logger.info(
            f"[AutoTrade] {symbol} {direction} | "
            f"Balance: ${balance:.2f} | Margin: ${margin_usd:.2f} | "
            f"Leverage: {leverage}x | Notional: ${position_usd:.2f}"
        )

        # ── 2. Set leverage ───────────────────────────────────────────────────
        try:
            ex.set_leverage(leverage, sym_futures)
        except Exception as e:
            logger.warning(f"Set leverage gagal (mungkin sudah sama): {e}")

        # ── 3. Ambil market info (lot size, tick size) ────────────────────────
        market   = ex.markets.get(sym_futures, {})
        price_info = market.get("precision", {})
        amount_step = float(market.get("limits", {}).get("amount", {}).get("min", 0.001))
        tick_size   = float(market.get("precision", {}).get("price", 0.0001))

        # Quantity
        raw_qty  = position_usd / entry_price
        quantity = _round_qty(raw_qty, amount_step)
        if quantity <= 0:
            return _fail("Quantity tidak valid (terlalu kecil untuk lot size exchange)")

        # ── 4. Market entry order ─────────────────────────────────────────────
        side = "buy" if direction == "LONG" else "sell"
        entry_order = ex.create_order(
            symbol=sym_futures,
            type="market",
            side=side,
            amount=quantity,
        )
        entry_order_id = str(entry_order.get("id", ""))
        filled_price   = float(entry_order.get("average") or entry_order.get("price") or entry_price)

        logger.info(f"[AutoTrade] Entry order #{entry_order_id} filled @ {filled_price}")

        # ── 5. SL — Stop-Market (reduce-only) ────────────────────────────────
        sl_side     = "sell" if direction == "LONG" else "buy"
        sl_rounded  = _round_price(sl_price, tick_size)
        sl_order_id = ""
        notes       = ""
        
        try:
            sl_order    = ex.create_order(
                symbol=sym_futures,
                type="stop_market",
                side=sl_side,
                amount=quantity,
                params={
                    "stopPrice":  sl_rounded,
                    "reduceOnly": True,
                },
            )
            sl_order_id = str(sl_order.get("id", ""))
            logger.info(f"[AutoTrade] SL order #{sl_order_id} @ {sl_rounded}")
        except Exception as e:
            logger.error(f"[AutoTrade] SL ORDER GAGAL — posisi TANPA proteksi! {e}")
            sl_order_id = "FAILED"
            notes = "SL_FAILED"

        # ── 6. TP order(s) ────────────────────────────────────────────────────
        tp1_order_id = ""
        tp2_order_id = ""
        tp_side      = "sell" if direction == "LONG" else "buy"

        tp1_rounded = _round_price(tp1_price, tick_size)
        tp2_rounded = _round_price(tp2_price, tick_size)

        if tp_partial == "TP1":
            # Partial 50% di TP1, sisa 50% di TP2
            qty_tp1 = _round_qty(quantity * 0.5, amount_step)
            qty_tp2 = _round_qty(quantity - qty_tp1, amount_step)

            if qty_tp1 > 0:
                try:
                    o1 = ex.create_order(
                        symbol=sym_futures,
                        type="limit",
                        side=tp_side,
                        amount=qty_tp1,
                        price=tp1_rounded,
                        params={"reduceOnly": True},
                    )
                    tp1_order_id = str(o1.get("id", ""))
                    logger.info(f"[AutoTrade] TP1 order #{tp1_order_id} qty={qty_tp1} @ {tp1_rounded}")
                except Exception as e:
                    logger.error(f"[AutoTrade] TP1 ORDER GAGAL: {e}")

            if qty_tp2 > 0:
                try:
                    o2 = ex.create_order(
                        symbol=sym_futures,
                        type="limit",
                        side=tp_side,
                        amount=qty_tp2,
                        price=tp2_rounded,
                        params={"reduceOnly": True},
                    )
                    tp2_order_id = str(o2.get("id", ""))
                    logger.info(f"[AutoTrade] TP2 order #{tp2_order_id} qty={qty_tp2} @ {tp2_rounded}")
                except Exception as e:
                    logger.error(f"[AutoTrade] TP2 ORDER GAGAL: {e}")

        elif tp_partial == "TP2":
            # Partial 50% di TP2, sisa 50% tidak ada TP (manual)
            qty_tp2 = _round_qty(quantity * 0.5, amount_step)
            if qty_tp2 > 0:
                try:
                    o2 = ex.create_order(
                        symbol=sym_futures,
                        type="limit",
                        side=tp_side,
                        amount=qty_tp2,
                        price=tp2_rounded,
                        params={"reduceOnly": True},
                    )
                    tp2_order_id = str(o2.get("id", ""))
                    logger.info(f"[AutoTrade] TP2 partial order #{tp2_order_id} qty={qty_tp2} @ {tp2_rounded}")
                except Exception as e:
                    logger.error(f"[AutoTrade] TP2 partial ORDER GAGAL: {e}")

        else:  # NONE — tidak ada TP order, exit manual
            logger.info("[AutoTrade] tp_partial=NONE → tidak ada TP order dipasang")

        # ── 7. Simpan ke DB ───────────────────────────────────────────────────
        with _conn() as c:
            cur = c.execute("""
                INSERT INTO auto_trades
                (symbol, direction, entry_price, sl_price, tp1_price, tp2_price,
                 margin_usd, leverage, quantity, position_usd, tp_partial,
                 entry_order_id, sl_order_id, tp1_order_id, tp2_order_id,
                 status, opened_at, notes)
                VALUES (?,?,?,?,?,?, ?,?,?,?,?, ?,?,?,?, 'OPEN', ?, ?)
            """, (
                symbol, direction, filled_price, sl_price, tp1_price, tp2_price,
                margin_usd, leverage, quantity, position_usd, tp_partial,
                entry_order_id, sl_order_id, tp1_order_id, tp2_order_id,
                datetime.now(timezone.utc).isoformat(), notes
            ))
            trade_id = cur.lastrowid

        return {
            "ok": True,
            "trade_id": trade_id,
            "symbol": symbol,
            "direction": direction,
            "filled_price": filled_price,
            "quantity": quantity,
            "margin_usd": margin_usd,
            "leverage": leverage,
            "position_usd": position_usd,
            "tp_partial": tp_partial,
            "entry_order_id": entry_order_id,
            "sl_order_id": sl_order_id,
            "tp1_order_id": tp1_order_id,
            "tp2_order_id": tp2_order_id,
        }

    except ccxt.AuthenticationError:
        return _fail("API Key/Secret tidak valid atau tidak punya izin futures.")
    except ccxt.InsufficientFunds as e:
        return _fail(f"Saldo tidak cukup: {e}")
    except ccxt.InvalidOrder as e:
        return _fail(f"Order invalid: {e}")
    except Exception as e:
        logger.error(f"[AutoTrade] open_auto_trade error: {e}", exc_info=True)
        return _fail(str(e))


# ── Sync / Evaluasi Auto Trades ───────────────────────────────────────────────
def sync_auto_trades() -> dict:
    """
    Sinkronisasi status auto trade OPEN dengan Binance:
    1. Ambil trade OPEN dari DB
    2. Cek ukuran posisi di Binance
    3. Jika ukuran == 0 (sudah closed via TP/SL):
       - Hitung real PnL
       - Cancel sisa order TP/SL yang gantung
       - Update DB status = CLOSED_AUTO
    """
    with _conn() as c:
        rows = c.execute("SELECT * FROM auto_trades WHERE status='OPEN'").fetchall()
        if not rows:
            return {"synced": 0, "closed": 0}
        cols = [d[0] for d in c.description]
        open_trades = [dict(zip(cols, r)) for r in rows]

    try:
        ex = _get_exchange()
        ex.load_markets()
    except Exception as e:
        logger.error(f"[AutoTrade Sync] Gagal koneksi exchange: {e}")
        return {"synced": 0, "closed": 0}

    closed_count = 0
    for t in open_trades:
        sym_futures = _symbol_futures(t["symbol"])
        try:
            # fetch position
            pos = ex.fetch_position(sym_futures)
            pos_amt = float(pos.get("info", {}).get("positionAmt", 0))

            if pos_amt == 0:
                # Posisi sudah tertutup
                for oid_key in ("sl_order_id", "tp1_order_id", "tp2_order_id"):
                    oid = t.get(oid_key)
                    if oid:
                        try:
                            ex.cancel_order(oid, sym_futures)
                            logger.info(f"[AutoTrade Sync] Cancelled orphan order {oid}")
                        except Exception:
                            pass
                
                # Fetch trades untuk PnL
                real_pnl = 0.0
                real_exit = float(t["entry_price"])
                try:
                    since_ms = None
                    if t.get("opened_at"):
                        try:
                            dt = datetime.fromisoformat(t["opened_at"])
                            since_ms = int(dt.timestamp() * 1000)
                        except Exception:
                            pass
                    
                    my_trades = ex.fetch_my_trades(sym_futures, since=since_ms)
                    close_orders = [t.get("sl_order_id"), t.get("tp1_order_id"), t.get("tp2_order_id")]
                    close_orders = [o for o in close_orders if o]
                    
                    exit_trades = [mtr for mtr in my_trades if mtr.get("order") in close_orders]
                    if exit_trades:
                        real_pnl = sum(float(mtr.get("info", {}).get("realizedPnl", 0)) for mtr in exit_trades)
                        total_qty = sum(mtr.get("amount", 0) for mtr in exit_trades)
                        if total_qty > 0:
                            real_exit = sum(mtr.get("amount", 0) * float(mtr.get("price", 0)) for mtr in exit_trades) / total_qty
                        else:
                            real_exit = float(exit_trades[-1].get("price", 0))
                except Exception as e:
                    logger.warning(f"[AutoTrade Sync] PnL calc failed for {t['id']}: {e}")

                margin = float(t["margin_usd"])
                pnl_pct = (real_pnl / margin * 100) if margin else 0

                with _conn() as c:
                    c.execute("""
                        UPDATE auto_trades SET
                        status='CLOSED_AUTO', exit_price=?, pnl_usd=?, pnl_pct=?,
                        exit_reason='Hit SL/TP', closed_at=?
                        WHERE id=?
                    """, (
                        real_exit, round(real_pnl, 4), round(pnl_pct, 2),
                        datetime.now(timezone.utc).isoformat(), t["id"]
                    ))
                
                logger.info(f"[AutoTrade Sync] Trade #{t['id']} ({t['symbol']}) CLOSED via SL/TP. PnL: ${real_pnl:.2f}")
                closed_count += 1
        except Exception as e:
            logger.error(f"[AutoTrade Sync] Gagal sync {t['symbol']}: {e}")
            
    return {"synced": len(open_trades), "closed": closed_count}


# ── Close Manual ──────────────────────────────────────────────────────────────
def close_auto_trade_manual(trade_id: int, exit_price: float) -> dict:
    """
    Tutup posisi auto trade secara manual:
    1. Cancel semua open TP/SL orders
    2. Market close (reduce-only)
    3. Update DB
    """
    with _conn() as c:
        row = c.execute(
            "SELECT * FROM auto_trades WHERE id=? AND status='OPEN'", (trade_id,)
        ).fetchone()
        if not row:
            return {"ok": False, "error": f"Trade #{trade_id} tidak ditemukan atau sudah tertutup"}

        cols = [d[0] for d in c.description]
        trade = dict(zip(cols, row))

    try:
        ex = _get_exchange()
        sym_futures = _symbol_futures(trade["symbol"])

        # Cancel TP/SL yang masih open
        for oid_key in ("sl_order_id", "tp1_order_id", "tp2_order_id"):
            oid = trade.get(oid_key)
            if oid:
                try:
                    ex.cancel_order(oid, sym_futures)
                    logger.info(f"[AutoTrade] Cancelled order {oid}")
                except Exception as e:
                    logger.warning(f"[AutoTrade] Cancel {oid} gagal (mungkin sudah terisi): {e}")

        # Market close
        close_side = "sell" if trade["direction"] == "LONG" else "buy"
        qty = float(trade["quantity"])
        close_order = ex.create_order(
            symbol=sym_futures,
            type="market",
            side=close_side,
            amount=qty,
            params={"reduceOnly": True},
        )
        real_exit = float(close_order.get("average") or close_order.get("price") or exit_price)

    except Exception as e:
        logger.error(f"[AutoTrade] close_auto_trade_manual error: {e}")
        real_exit = exit_price

    # Hitung PnL
    entry  = float(trade["entry_price"])
    qty    = float(trade["quantity"])
    margin = float(trade["margin_usd"])

    if trade["direction"] == "LONG":
        pnl_usd = (real_exit - entry) * qty
    else:
        pnl_usd = (entry - real_exit) * qty

    pnl_pct = (pnl_usd / margin * 100) if margin else 0

    with _conn() as c:
        c.execute("""
            UPDATE auto_trades SET
            status='CLOSED_MANUAL', exit_price=?, pnl_usd=?, pnl_pct=?,
            exit_reason='Manual Close', closed_at=?
            WHERE id=?
        """, (
            real_exit, round(pnl_usd, 4), round(pnl_pct, 2),
            datetime.now(timezone.utc).isoformat(), trade_id
        ))

    logger.info(f"[AutoTrade] MANUAL CLOSE #{trade_id} {trade['symbol']} PnL: ${pnl_usd:.2f}")
    return {
        "ok": True,
        "trade_id": trade_id,
        "symbol": trade["symbol"],
        "pnl_usd": round(pnl_usd, 4),
        "pnl_pct": round(pnl_pct, 2),
        "exit_price": real_exit,
    }


# ── Read API ──────────────────────────────────────────────────────────────────
def get_open_auto_trades() -> list[dict]:
    with _conn() as c:
        rows = c.execute(
            "SELECT * FROM auto_trades WHERE status='OPEN' ORDER BY id DESC"
        ).fetchall()
        cols = [d[0] for d in c.description]
    return [dict(zip(cols, r)) for r in rows]

def get_closed_auto_trades(limit: int = 100) -> list[dict]:
    with _conn() as c:
        rows = c.execute(
            "SELECT * FROM auto_trades WHERE status!='OPEN' ORDER BY id DESC LIMIT ?",
            (limit,)
        ).fetchall()
        cols = [d[0] for d in c.description]
    return [dict(zip(cols, r)) for r in rows]

def get_auto_trade_stats() -> dict:
    with _conn() as c:
        rows = c.execute(
            "SELECT status, pnl_pct, pnl_usd FROM auto_trades WHERE status!='OPEN'"
        ).fetchall()
        open_count = c.execute(
            "SELECT COUNT(*) FROM auto_trades WHERE status='OPEN'"
        ).fetchone()[0]

    total  = len(rows)
    wins   = [r for r in rows if str(r[0]).startswith("WIN") or (r[2] or 0) > 0]
    losses = [r for r in rows if (r[2] or 0) <= 0 and not str(r[0]).startswith("WIN")]
    winrate       = round(len(wins) / total * 100, 1) if total else 0
    total_pnl_usd = round(sum(r[2] or 0 for r in rows), 2)
    avg_pnl_pct   = round(sum(r[1] or 0 for r in rows) / total, 2) if total else 0

    return {
        "open":          open_count,
        "total":         total,
        "wins":          len(wins),
        "losses":        len(losses),
        "winrate":       winrate,
        "total_pnl_usd": total_pnl_usd,
        "avg_pnl_pct":   avg_pnl_pct,
    }

# ── Balance check (untuk info di bot) ────────────────────────────────────────
def get_futures_balance() -> dict:
    """Ambil saldo USDT futures. Return dict {balance, margin_usd, leverage}."""
    try:
        ex = _get_exchange()
        bal    = ex.fetch_balance()
        usdt   = float(bal.get("USDT", {}).get("free", 0))
        total  = float(bal.get("USDT", {}).get("total", 0))
        margin = calculate_margin_usd(usdt)
        lev    = int(cfg_get("leverage") or 5)
        return {
            "ok":            True,
            "free_usdt":     round(usdt, 2),
            "total_usdt":    round(total, 2),
            "margin_usd":    round(margin, 2),
            "position_usd":  round(margin * lev, 2),
            "leverage":      lev,
        }
    except Exception as e:
        return {"ok": False, "error": str(e)}

# ── Internal helper ───────────────────────────────────────────────────────────
def _fail(msg: str) -> dict:
    logger.error(f"[AutoTrade] FAILED: {msg}")
    return {"ok": False, "error": msg}
