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

def _migrate_db():
    """Tambah kolom baru tanpa merusak data lama."""
    new_cols = [
        ("trail_phase",   "INTEGER DEFAULT 0"),
        ("extreme_price", "REAL    DEFAULT 0"),
        ("initial_sl",    "REAL    DEFAULT 0"),
    ]
    with _conn() as c:
        for col, defn in new_cols:
            try:
                c.execute(f"ALTER TABLE auto_trades ADD COLUMN {col} {defn}")
                logger.info(f"[AutoTrade] DB migrated: tambah kolom {col}")
            except Exception:
                pass  # Kolom sudah ada

_migrate_db()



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

        # ── 2. Set leverage + margin mode ────────────────────────────────────
        try:
            ex.set_leverage(leverage, sym_futures)
        except Exception as e:
            logger.warning(f"Set leverage gagal (mungkin sudah sama): {e}")
        try:
            margin_mode_val = (cfg_get("margin_mode") or "cross").upper()
            ex.set_margin_mode(margin_mode_val, sym_futures)
            logger.info(f"[AutoTrade] Margin mode → {margin_mode_val}")
        except Exception as e:
            logger.warning(f"Set margin mode gagal (mungkin sudah sama): {e}")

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

        elif tp_partial in ("FULL_TP1", "FULL_TP2"):
            # Full: 100% quantity di satu level TP
            tp_price = tp1_rounded if tp_partial == "FULL_TP1" else tp2_rounded
            try:
                o = ex.create_order(sym_futures, "limit", tp_side, quantity, tp_price,
                                    params={"reduceOnly": True})
                oid = str(o.get("id", ""))
                if tp_partial == "FULL_TP1": tp1_order_id = oid
                else: tp2_order_id = oid
                logger.info(f"[AutoTrade] {tp_partial} order #{oid} qty={quantity} @ {tp_price}")
            except Exception as e:
                logger.error(f"[AutoTrade] {tp_partial} ORDER GAGAL: {e}")
        else:  # NONE
            logger.info("[AutoTrade] tp_partial=NONE → tidak ada TP order dipasang")

        # ── 7. Simpan ke DB ───────────────────────────────────────────────────
        with _conn() as c:
            cur = c.execute("""
                INSERT INTO auto_trades
                (symbol, direction, entry_price, sl_price, tp1_price, tp2_price,
                 margin_usd, leverage, quantity, position_usd, tp_partial,
                 entry_order_id, sl_order_id, tp1_order_id, tp2_order_id,
                 status, opened_at, notes, initial_sl, trail_phase)
                VALUES (?,?,?,?,?,?, ?,?,?,?,?, ?,?,?,?, 'OPEN', ?, ?, ?, ?)
            """, (
                symbol, direction, filled_price, sl_price, tp1_price, tp2_price,
                margin_usd, leverage, quantity, position_usd, tp_partial,
                entry_order_id, sl_order_id, tp1_order_id, tp2_order_id,
                datetime.now(timezone.utc).isoformat(), notes, sl_price, 0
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
    Sinkronisasi + Smart SL update untuk semua OPEN trade:
    1. Fetch posisi dari Binance
    2. Jika posisi tertutup → hitung PnL, catat alasan SL/TP, SL cooldown
    3. Jika posisi masih open → update Smart SL trailing
    """
    import math
    from execution.smart_sl import calc_smart_sl, update_extreme_price, detect_pullback, get_atr

    with _conn() as c:
        cur  = c.execute("SELECT * FROM auto_trades WHERE status='OPEN'")
        rows = cur.fetchall()
        if not rows:
            return {"synced": 0, "closed": 0}
        cols = [d[0] for d in cur.description]
        open_trades = [dict(zip(cols, r)) for r in rows]

    try:
        ex = _get_exchange()
        ex.load_markets()
        all_positions = ex.fetch_positions()
        pos_map = {}
        for p in all_positions:
            sym = p.get("symbol", "")
            amt = abs(float(p.get("info", {}).get("positionAmt", p.get("contracts", 0)) or 0))
            pos_map[sym] = amt

        # Ambil daftar seluruh order yang aktif di bursa secara global untuk deteksi individual
        open_orders = ex.fetch_open_orders()
        open_order_ids = {str(o.get("id")) for o in open_orders}
    except Exception as e:
        logger.error(f"[Sync] Gagal koneksi exchange: {e}")
        return {"synced": 0, "closed": 0}

    closed_count = 0
    for t in open_trades:
        sym_futures = _symbol_futures(t["symbol"])
        try:
            pos_amt = pos_map.get(sym_futures, 0)

            # ── Cek status penutupan trade secara spesifik ────────────────────
            is_closed = False
            exit_reason = None

            if pos_amt == 0:
                is_closed = True
                exit_reason = "SL"  # Default fallback jika pos_amt = 0
            else:
                sl_id = t.get("sl_order_id")
                tp1_id = t.get("tp1_order_id")
                tp2_id = t.get("tp2_order_id")
                tp_partial = str(t.get("tp_partial") or "NONE").upper()

                # 1. Cek apakah SL order telah dieksekusi (tidak ada di open_order_ids)
                if sl_id and str(sl_id) != "FAILED" and str(sl_id) not in open_order_ids:
                    try:
                        order_info = ex.fetch_order(sl_id, sym_futures)
                        if order_info.get("status") in ("closed", "filled"):
                            is_closed = True
                            exit_reason = "SL"
                    except Exception as e:
                        logger.warning(f"[Sync] Gagal fetch SL order {sl_id}: {e}")

                # 2. Cek apakah TP orders telah dieksekusi
                if not is_closed:
                    if tp_partial in ("FULL_TP1", "TP1") and tp1_id and str(tp1_id) not in open_order_ids:
                        try:
                            order_info = ex.fetch_order(tp1_id, sym_futures)
                            if order_info.get("status") in ("closed", "filled"):
                                if tp_partial == "FULL_TP1":
                                    is_closed = True
                                    exit_reason = "TP"
                                elif tp_partial == "TP1":
                                    # Break-Even Auto Move!
                                    # Cek jika trail_phase < 1 (belum dipindah ke break-even)
                                    current_phase = int(t.get("trail_phase") or 0)
                                    if current_phase < 1:
                                        logger.info(f"[AutoTrade] TP1 filled for #{t['id']} {t['symbol']}. Moving SL to break-even.")
                                        
                                        # 1. Cancel old SL order
                                        old_sl_id = t.get("sl_order_id")
                                        if old_sl_id and str(old_sl_id) != "FAILED":
                                            try:
                                                ex.cancel_order(old_sl_id, sym_futures)
                                                logger.info(f"[AutoTrade] Cancelled old SL {old_sl_id}")
                                            except Exception as ce:
                                                logger.warning(f"[AutoTrade] Gagal batalkan SL lama {old_sl_id}: {ce}")
                                        
                                        # 2. Hitung harga Break-Even (entry_price) dan rounded
                                        market = ex.markets.get(sym_futures, {})
                                        tick = float(market.get("precision", {}).get("price", 0.0001))
                                        dec = max(0, -int(math.floor(math.log10(tick)))) if tick > 0 else 4
                                        entry_rounded = round(round(float(t["entry_price"]) / tick) * tick, dec)
                                        
                                        # Hitung remaining quantity (50% dari original)
                                        amount_step = float(market.get("limits", {}).get("amount", {}).get("min", 0.001))
                                        qty_tp1 = _round_qty(float(t["quantity"]) * 0.5, amount_step)
                                        remaining_qty = _round_qty(float(t["quantity"]) - qty_tp1, amount_step)
                                        
                                        # Pasang order Stop Loss baru di entry price
                                        sl_side = "sell" if t["direction"] == "LONG" else "buy"
                                        try:
                                            new_sl_order = ex.create_order(
                                                symbol=sym_futures,
                                                type="stop_market",
                                                side=sl_side,
                                                amount=remaining_qty,
                                                params={"stopPrice": entry_rounded, "reduceOnly": True}
                                            )
                                            new_sl_id = str(new_sl_order.get("id", ""))
                                            
                                            # Update DB
                                            with _conn() as conn:
                                                conn.execute("""
                                                    UPDATE auto_trades SET
                                                    sl_price=?, sl_order_id=?, trail_phase=1
                                                    WHERE id=?
                                                """, (entry_rounded, new_sl_id, t["id"]))
                                            
                                            # Update local variables for sync iteration
                                            t["sl_price"] = entry_rounded
                                            t["sl_order_id"] = new_sl_id
                                            t["trail_phase"] = 1
                                            
                                            # Kirim notifikasi Telegram
                                            notify_msg = (
                                                f"📈 <b>BREAK-EVEN ACTIVATED (REAL)</b> 📈\n"
                                                f"Pair      : <code>{t['symbol']}</code>\n"
                                                f"Reason    : TP1 Hit (${float(t['tp1_price']):.5f})\n"
                                                f"SL Moved  : ${entry_rounded:.5f} (Entry)"
                                            )
                                            
                                            from core.config import TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
                                            if TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID:
                                                import requests
                                                try:
                                                    requests.post(
                                                        f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage",
                                                        json={
                                                            "chat_id": TELEGRAM_CHAT_ID,
                                                            "text": notify_msg,
                                                            "parse_mode": "HTML"
                                                        },
                                                        timeout=5
                                                    )
                                                except Exception as tg_err:
                                                    logger.warning(f"Telegram notify break-even failed: {tg_err}")
                                                    
                                        except Exception as se:
                                            logger.error(f"[AutoTrade] Gagal menempatkan SL Break-Even baru: {se}")
                        except Exception as e:
                            logger.warning(f"[Sync] Gagal fetch TP1 order {tp1_id}: {e}")

                    if tp_partial in ("FULL_TP2", "TP1") and tp2_id and str(tp2_id) not in open_order_ids:
                        try:
                            order_info = ex.fetch_order(tp2_id, sym_futures)
                            if order_info.get("status") in ("closed", "filled"):
                                is_closed = True
                                exit_reason = "TP"
                        except Exception as e:
                            logger.warning(f"[Sync] Gagal fetch TP2 order {tp2_id}: {e}")

            # ── Proses jika posisi atau trade spesifik ini terdeteksi tutup ───
            if is_closed:
                # Cancel order SL/TP lain milik trade ini yang masih aktif di bursa
                for oid_key in ("sl_order_id", "tp1_order_id", "tp2_order_id"):
                    oid = t.get(oid_key)
                    if oid and str(oid) != "FAILED" and str(oid) in open_order_ids:
                        try:
                            ex.cancel_order(oid, sym_futures)
                            logger.info(f"[Sync] Cancelled remaining order {oid} for closed trade #{t['id']}")
                        except Exception as e:
                            logger.warning(f"[Sync] Gagal membatalkan order sisa {oid}: {e}")

                real_pnl = 0.0; real_exit = float(t["entry_price"])
                if not exit_reason:
                    exit_reason = "SL"
                
                try:
                    since_ms = None
                    if t.get("opened_at"):
                        try:
                            dt = datetime.fromisoformat(t["opened_at"])
                            since_ms = int(dt.timestamp() * 1000)
                        except Exception:
                            pass
                    my_trades  = ex.fetch_my_trades(sym_futures, since=since_ms)
                    close_oids = {str(o) for o in [t.get("sl_order_id"), t.get("tp1_order_id"), t.get("tp2_order_id")] if o}
                    tp_oids    = {str(o) for o in [t.get("tp1_order_id"), t.get("tp2_order_id")] if o}
                    exit_trades = [m for m in my_trades if str(m.get("order")) in close_oids]
                    if exit_trades:
                        real_pnl   = sum(float(m.get("info", {}).get("realizedPnl", 0)) for m in exit_trades)
                        total_qty  = sum(m.get("amount", 0) for m in exit_trades)
                        real_exit  = (sum(m.get("amount", 0) * float(m.get("price", 0)) for m in exit_trades) / total_qty
                                      if total_qty > 0 else float(exit_trades[-1].get("price", 0)))
                        filled_oids = {str(m.get("order")) for m in exit_trades}
                        exit_reason = "TP" if filled_oids & tp_oids else "SL"
                except Exception as e:
                    logger.warning(f"[Sync] PnL calc gagal #{t['id']}: {e}")

                margin  = float(t["margin_usd"])
                pnl_pct = (real_pnl / margin * 100) if margin else 0
                with _conn() as c:
                    c.execute("""UPDATE auto_trades SET
                        status='CLOSED_AUTO', exit_price=?, pnl_usd=?, pnl_pct=?,
                        exit_reason=?, closed_at=? WHERE id=?""",
                        (real_exit, round(real_pnl, 4), round(pnl_pct, 2),
                         exit_reason, datetime.now(timezone.utc).isoformat(), t["id"]))

                if exit_reason == "SL":
                    try:
                        from execution.ob_monitor import set_sl_cooldown
                        set_sl_cooldown(t["symbol"])
                    except Exception:
                        pass

                icon = "✅" if real_pnl >= 0 else "❌"
                logger.info(f"[Sync] {icon} #{t['id']} {t['symbol']} CLOSED ({exit_reason}) PnL:${real_pnl:.2f} ({pnl_pct:.1f}%)")
                closed_count += 1


            # ── Posisi masih open ────────────────────────────────────────────
            else:
                try:
                    from core.settings import get as _s
                    max_hours = float(_s("max_holding_hours") or 48)
                    if max_hours > 0 and t.get("opened_at"):
                        from datetime import timezone as _tz
                        opened_dt = datetime.fromisoformat(t["opened_at"])
                        elapsed = (datetime.now(timezone.utc) - opened_dt).total_seconds() / 3600
                        if elapsed >= max_hours:
                            logger.info(f"[Sync] MAXHOLD {t['symbol']} {elapsed:.1f}h >= {max_hours}h")
                            for ok in ("sl_order_id","tp1_order_id","tp2_order_id"):
                                oid = t.get(ok)
                                if oid and str(oid) != "FAILED":
                                    try: ex.cancel_order(oid, sym_futures)
                                    except Exception: pass
                            cs = "sell" if t["direction"]=="LONG" else "buy"
                            co = ex.create_order(sym_futures,"market",cs,float(t["quantity"]),params={"reduceOnly":True})
                            rx = float(co.get("average") or co.get("price") or 0)
                            ep = float(t["entry_price"]); qty = float(t["quantity"]); mg = float(t["margin_usd"])
                            pnl = ((rx-ep)*qty if t["direction"]=="LONG" else (ep-rx)*qty)
                            pp  = (pnl/mg*100) if mg else 0
                            with _conn() as cn:
                                cn.execute("UPDATE auto_trades SET status=?,exit_price=?,pnl_usd=?,pnl_pct=?,exit_reason=?,closed_at=? WHERE id=?",
                                    ("CLOSED_AUTO",rx,round(pnl,4),round(pp,2),"MAX_HOLDING_TIME",datetime.now(timezone.utc).isoformat(),t["id"]))
                            
                            # Kirim notifikasi Telegram
                            icon = "⏳" if pnl >= 0 else "🚨"
                            notify_msg = (
                                f"{icon} <b>REAL TRADE CLOSED (MAX HOLD)</b> {icon}\n"
                                f"Pair      : <code>{t['symbol']}</code>\n"
                                f"Elapsed   : {elapsed:.1f} hours\n"
                                f"Limit     : {max_hours:.1f} hours\n"
                                f"Exit Price: ${rx:.5f}\n"
                                f"PnL       : <b>${pnl:.2f} ({pp:.2f}%)</b>"
                            )
                            from core.config import TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
                            if TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID:
                                import requests
                                try:
                                    requests.post(
                                        f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage",
                                        json={
                                            "chat_id": TELEGRAM_CHAT_ID,
                                            "text": notify_msg,
                                            "parse_mode": "HTML"
                                        },
                                        timeout=5
                                    )
                                except Exception as tg_err:
                                    logger.warning(f"Telegram notify max hold failed: {tg_err}")
                                    
                            logger.info(f"[Sync] #{t['id']} {t['symbol']} MAX_HOLD PnL:${pnl:.2f}")
                            closed_count += 1
                            continue
                except Exception as e:
                    logger.debug(f"[Sync] maxhold err: {e}")
                # ── Update Smart SL ───────────────────────────────────────────
                try:
                    ticker        = ex.fetch_ticker(sym_futures)
                    current_price = float(ticker.get("last", 0))
                    if current_price <= 0:
                        continue

                    atr           = get_atr(ex, sym_futures, "15m", 14)
                    ohlcv         = ex.fetch_ohlcv(sym_futures, "15m", limit=20)
                    direction     = t["direction"]
                    current_sl    = float(t["sl_price"])
                    initial_sl    = float(t.get("initial_sl") or t["sl_price"])
                    trail_phase   = int(t.get("trail_phase") or 0)
                    extreme_price = float(t.get("extreme_price") or t.get("entry_price") or current_price)

                    extreme_price = update_extreme_price(direction, extreme_price, current_price)
                    pb_info       = detect_pullback(ohlcv, direction, extreme_price, current_price, atr)
                    result        = calc_smart_sl(direction, float(t["entry_price"]),
                                                  current_price, current_sl, trail_phase,
                                                  extreme_price, atr, initial_sl, pb_info)
                    new_sl    = result["new_sl"]
                    new_phase = result["new_phase"]

                    if new_sl != current_sl and new_sl > 0:
                        old_sl_id = t.get("sl_order_id")
                        if old_sl_id and str(old_sl_id) != "FAILED":
                            try:
                                ex.cancel_order(old_sl_id, sym_futures)
                            except Exception:
                                pass

                        sl_side  = "sell" if direction == "LONG" else "buy"
                        market   = ex.markets.get(sym_futures, {})
                        tick     = float(market.get("precision", {}).get("price", 0.0001))
                        dec      = max(0, -int(math.floor(math.log10(tick)))) if tick > 0 else 4
                        sl_round = round(round(new_sl / tick) * tick, dec)

                        new_sl_order = ex.create_order(sym_futures, "stop_market", sl_side,
                            float(t["quantity"]),
                            params={"stopPrice": sl_round, "reduceOnly": True})
                        new_sl_id = str(new_sl_order.get("id", ""))
                        with _conn() as c:
                            c.execute("""UPDATE auto_trades SET
                                sl_price=?, sl_order_id=?, trail_phase=?, extreme_price=?
                                WHERE id=?""",
                                (new_sl, new_sl_id, new_phase, extreme_price, t["id"]))
                        logger.info(f"[Sync] 📈 SmartSL {t['symbol']}: {current_sl:.5f}→{new_sl:.5f} "
                                    f"p:{trail_phase}→{new_phase} | {result['reason']}")
                    else:
                        if new_phase != trail_phase or abs(extreme_price - float(t.get("extreme_price") or 0)) > 0.0001:
                            with _conn() as c:
                                c.execute("UPDATE auto_trades SET trail_phase=?, extreme_price=? WHERE id=?",
                                          (new_phase, extreme_price, t["id"]))
                except Exception as e:
                    logger.debug(f"[Sync] SmartSL skip {t['symbol']}: {e}")

        except Exception as e:
            logger.error(f"[Sync] Error {t['symbol']}: {e}")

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
    with _conn() as conn:
        cur  = conn.execute("SELECT * FROM auto_trades WHERE status='OPEN' ORDER BY id DESC")
        rows = cur.fetchall()
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in rows]

def get_closed_auto_trades(limit: int = 100) -> list[dict]:
    with _conn() as conn:
        cur  = conn.execute("SELECT * FROM auto_trades WHERE status!='OPEN' ORDER BY id DESC LIMIT ?", (limit,))
        rows = cur.fetchall()
        cols = [d[0] for d in cur.description]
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
