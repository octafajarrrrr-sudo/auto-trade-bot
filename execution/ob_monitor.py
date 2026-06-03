"""OB MONITOR — Real-time Order Block Price Watch"""
import asyncio, logging, json, sqlite3, os
from datetime import datetime, timezone, timedelta
logger = logging.getLogger(__name__)

DB_PATH = os.path.join(os.path.dirname(__file__), "ob_zones.db")
APPROACH_PCT      = 0.003
LIMIT_TTL         = 900
SL_COOLDOWN_HOURS = 2
_entering_symbols: set = set()

def init_ob_db():
    with sqlite3.connect(DB_PATH) as c:
        c.execute("""CREATE TABLE IF NOT EXISTS ob_zones (
            id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT NOT NULL,
            direction TEXT NOT NULL, ob_high REAL NOT NULL, ob_low REAL NOT NULL,
            strength INTEGER DEFAULT 1, bias TEXT, score INTEGER DEFAULT 0,
            exec_data TEXT, status TEXT DEFAULT 'WATCHING',
            limit_order_id TEXT, limit_price REAL,
            created_at TEXT, triggered_at TEXT)""")
        c.execute("CREATE INDEX IF NOT EXISTS idx_ob_sym ON ob_zones(symbol,status)")
init_ob_db()

def store_ob_zone(symbol,bias,exec_data,score,tech):
    ltf_ob=tech.get("ltf",{}).get("ob",{})
    direction="LONG" if "LONG" in bias or bias=="BULLISH" else "SHORT"
    ob=None
    if direction=="LONG" and ltf_ob.get("has_bull_setup") and ltf_ob.get("nearest_bull"):
        ob=ltf_ob["nearest_bull"]
    elif direction=="SHORT" and ltf_ob.get("has_bear_setup") and ltf_ob.get("nearest_bear"):
        ob=ltf_ob["nearest_bear"]
    if not ob: return
    oh,ol=ob.get("ob_high",0),ob.get("ob_low",0)
    if oh<=0 or ol<=0: return
    with sqlite3.connect(DB_PATH) as c:
        c.execute("UPDATE ob_zones SET status='EXPIRED' WHERE symbol=? AND direction=? AND status='WATCHING'",(symbol,direction))
        c.execute("INSERT INTO ob_zones (symbol,direction,ob_high,ob_low,strength,bias,score,exec_data,created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (symbol,direction,oh,ol,ob.get("strength",1),bias,score,json.dumps(exec_data),datetime.now(timezone.utc).isoformat()))
    logger.info(f"[OBMonitor] Stored: {symbol} {direction} OB={ol:.6f}-{oh:.6f}")

def get_watching_zones():
    with sqlite3.connect(DB_PATH) as c:
        c.row_factory=sqlite3.Row
        return [dict(r) for r in c.execute("SELECT * FROM ob_zones WHERE status='WATCHING' ORDER BY score DESC,strength DESC").fetchall()]

def mark_zone(zone_id,status,limit_id=None,limit_price=None):
    with sqlite3.connect(DB_PATH) as c:
        if limit_id:
            c.execute("UPDATE ob_zones SET status=?,limit_order_id=?,limit_price=?,triggered_at=? WHERE id=?",
                (status,limit_id,limit_price,datetime.now(timezone.utc).isoformat(),zone_id))
        else:
            c.execute("UPDATE ob_zones SET status=?,triggered_at=? WHERE id=?",(status,datetime.now(timezone.utc).isoformat(),zone_id))

def expire_old_zones(max_hours=4):
    cutoff=(datetime.now(timezone.utc)-timedelta(hours=max_hours)).isoformat()
    with sqlite3.connect(DB_PATH) as c:
        n=c.execute("UPDATE ob_zones SET status='EXPIRED' WHERE status='WATCHING' AND created_at<?",(cutoff,)).rowcount
    if n>0: logger.info(f"[OBMonitor] Expired {n} zones")

def check_ob_entry(price,zone):
    oh,ol,d=zone["ob_high"],zone["ob_low"],zone["direction"]
    if ol<=price<=oh: return "market"
    if d=="SHORT":
        dist=(ol-price)/price
        if 0<dist<=APPROACH_PCT: return "limit"
    else:
        dist=(price-oh)/price
        if 0<dist<=APPROACH_PCT: return "limit"
    return "wait"

def calc_ob_sl(zone,atr):
    oh,ol=zone["ob_high"],zone["ob_low"]
    mid=(oh+ol)/2
    buf=max(mid*0.005, atr*0.5 if atr>0 else 0)
    return round(ol-buf,8) if zone["direction"]=="LONG" else round(oh+buf,8)


def get_ob_summary() -> dict:
    with sqlite3.connect(DB_PATH) as c:
        watching = c.execute("SELECT COUNT(*) FROM ob_zones WHERE status='WATCHING'").fetchone()[0]
        pending  = c.execute("SELECT COUNT(*) FROM ob_zones WHERE status='LIMIT_PENDING'").fetchone()[0]
        entered  = c.execute("SELECT COUNT(*) FROM ob_zones WHERE status='ENTERED'").fetchone()[0]
    return {"watching": watching, "pending": pending, "entered": entered}


def is_price_extended(price: float, zone: dict, atr: float) -> bool:
    ob_high, ob_low = zone["ob_high"], zone["ob_low"]
    direction = zone["direction"]
    if direction == "SHORT":
        dist = (ob_low - price) / price if price < ob_low else 0
    else:
        dist = (price - ob_high) / price if price > ob_high else 0
    atr_dist = dist * price / atr if atr > 0 else 0
    return atr_dist > 2.0


def check_retest_confirmation(ohlcv: list, direction: str) -> dict:
    if not ohlcv or len(ohlcv) < 3:
        return {"confirmed": False, "reason": "insufficient data"}
    last = ohlcv[-1]
    o, h, l, c = last[1], last[2], last[3], last[4]
    body    = abs(c - o)
    up_wick = h - max(o, c)
    dn_wick = min(o, c) - l
    if direction == "SHORT":
        rejection = up_wick >= body * 1.5 and (c <= o or body < (h - l) * 0.3)
        if rejection:
            return {"confirmed": True, "reason": f"rejection wick={up_wick:.6f}"}
        return {"confirmed": False, "reason": f"no rejection wick={up_wick:.5f}"}
    else:
        bounce = dn_wick >= body * 1.5 and (c >= o or body < (h - l) * 0.3)
        if bounce:
            return {"confirmed": True, "reason": f"bounce wick={dn_wick:.6f}"}
        return {"confirmed": False, "reason": f"no bounce wick={dn_wick:.5f}"}

def set_sl_cooldown(symbol: str):
    """Panggil setelah SL kena — blokir re-entry simbol ini selama SL_COOLDOWN_HOURS."""
    try:
        with sqlite3.connect(DB_PATH) as c:
            c.execute("CREATE TABLE IF NOT EXISTS sl_cooldown (symbol TEXT PRIMARY KEY, hit_at TEXT)")
            c.execute("INSERT OR REPLACE INTO sl_cooldown VALUES (?,?)",
                      (symbol, datetime.now(timezone.utc).isoformat()))
        logger.info(f"[OBMonitor] SL cooldown: {symbol} diblokir {SL_COOLDOWN_HOURS}j")
    except Exception as e:
        logger.warning(f"[OBMonitor] set_sl_cooldown error: {e}")

def is_in_cooldown(symbol: str) -> bool:
    """True jika simbol baru kena SL dalam SL_COOLDOWN_HOURS jam terakhir."""
    import os as _os
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=SL_COOLDOWN_HOURS)).isoformat()
    # Cek auto_trade.db (deteksi otomatis dari history SL)
    try:
        at_db = _os.path.join(_os.path.dirname(__file__), "auto_trade.db")
        if _os.path.exists(at_db):
            with sqlite3.connect(at_db) as conn:
                row = conn.execute(
                    "SELECT 1 FROM auto_trades WHERE symbol=? AND exit_reason LIKE '%SL%' AND closed_at > ? LIMIT 1",
                    (symbol, cutoff)
                ).fetchone()
            if row: return True
    except Exception:
        pass
    # Cek tabel sl_cooldown (set manual via set_sl_cooldown)
    try:
        with sqlite3.connect(DB_PATH) as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS sl_cooldown (symbol TEXT PRIMARY KEY, hit_at TEXT)")
            row = conn.execute(
                "SELECT 1 FROM sl_cooldown WHERE symbol=? AND hit_at > ?", (symbol, cutoff)
            ).fetchone()
        return row is not None
    except Exception:
        return False

def cleanup_zombie_zones():
    """Set status 'ENTERING' yang macet kembali ke 'EXPIRED'."""
    try:
        with sqlite3.connect(DB_PATH) as c:
            n = c.execute("UPDATE ob_zones SET status='EXPIRED' WHERE status='ENTERING'").rowcount
            if n > 0:
                logger.info(f"[OBMonitor] Cleaned up {n} zombie ENTERING zones")
    except Exception as e:
        logger.warning(f"[OBMonitor] cleanup_zombie_zones error: {e}")

async def ob_monitor_loop(app):
    import ccxt
    from core.config import BINANCE_API_KEY, BINANCE_SECRET_KEY
    from execution.ob_entry import execute_ob_entry
    from core.settings import get as cfg_get
    logger.info("[OBMonitor] Loop started")
    
    # Clean up any stuck ENTERING status from previous run
    cleanup_zombie_zones()
    
    await asyncio.sleep(15)

    # Bug fix: inisialisasi exchange SEKALI di luar loop
    ex = ccxt.binanceusdm({"apiKey": BINANCE_API_KEY, "secret": BINANCE_SECRET_KEY, "enableRateLimit": True})

    while True:
        try:
            expire_old_zones()
            zones = get_watching_zones()
            if not zones:
                await asyncio.sleep(30); continue

            # Fix: cek max posisi sebelum proses apapun
            from core.portfolio_state import get_open_positions_count
            max_open    = int(cfg_get("max_open_positions") or 3)
            current_open = get_open_positions_count()
            if current_open >= max_open:
                logger.info(f"[OBMonitor] Max posisi ({current_open}/{max_open}), skip iterasi ini")
                await asyncio.sleep(30); continue

            syms = list({z["symbol"] for z in zones})
            try:
                tickers = ex.fetch_tickers([s + "/USDT:USDT" for s in syms])
            except Exception as e:
                logger.warning(f"[OBMonitor] tickers error: {e}"); await asyncio.sleep(30); continue

            for zone in zones:
                if current_open >= max_open:
                    break

                symbol = zone["symbol"]
                sf     = symbol + "/USDT:USDT"
                price  = float((tickers.get(sf, {})).get("last") or (tickers.get(sf, {})).get("close") or 0)
                if price <= 0: continue

                # Fix: deduplication — skip jika simbol sedang dalam proses entry
                if symbol in _entering_symbols:
                    continue

                # Tambahan: SL cooldown — skip jika baru kena SL
                if is_in_cooldown(symbol):
                    logger.info(f"[OBMonitor] {symbol} dalam cooldown SL, skip")
                    continue

                action = check_ob_entry(price, zone)
                if action not in ("market", "limit"):
                    continue

                # Ambil OHLCV untuk validasi lanjutan (extended + retest + volume)
                try:
                    ohlcv = ex.fetch_ohlcv(sf, "15m", limit=21)
                    trs   = [max(ohlcv[i][2]-ohlcv[i][3],
                                 abs(ohlcv[i][2]-ohlcv[i-1][4]),
                                 abs(ohlcv[i][3]-ohlcv[i-1][4])) for i in range(1, len(ohlcv))]
                    atr   = sum(trs[-14:]) / 14 if len(trs) >= 14 else 0.0
                except Exception as e:
                    logger.warning(f"[OBMonitor] OHLCV error {symbol}: {e}")
                    ohlcv = []; atr = 0.0

                # Bug fix: cek harga sudah terlalu jauh dari OB
                if action == "market" and atr > 0 and is_price_extended(price, zone, atr):
                    logger.info(f"[OBMonitor] {symbol} harga extended dari OB, expire zone")
                    mark_zone(zone["id"], "EXPIRED"); continue

                # Bug fix: konfirmasi retest candle sebelum market entry
                if action == "market" and ohlcv:
                    retest = check_retest_confirmation(ohlcv, zone["direction"])
                    if not retest["confirmed"]:
                        logger.info(f"[OBMonitor] {symbol} belum konfirmasi retest: {retest['reason']}")
                        continue

                # Tambahan: volume confirmation (min 80% rata-rata 20 candle)
                if ohlcv and len(ohlcv) >= 20:
                    avg_vol = sum(candle[5] for candle in ohlcv[-20:-1]) / 19
                    cur_vol = ohlcv[-1][5]
                    if avg_vol > 0 and cur_vol < avg_vol * 0.8:
                        logger.info(f"[OBMonitor] {symbol} volume rendah ({cur_vol:.0f} < avg {avg_vol*0.8:.0f}), skip")
                        continue

                # P1-04: LONG Limit Momentum Check
                if action == "limit" and zone["direction"] == "LONG" and ohlcv and len(ohlcv) >= 2:
                    last_completed_candle = ohlcv[-2]
                    l_open, l_close = last_completed_candle[1], last_completed_candle[4]
                    if l_close >= l_open:
                        logger.info(f"[OBMonitor] {symbol} skip LONG limit: last 15m candle not bearish")
                        continue

                # Tambahan: funding rate filter
                try:
                    funding = ex.fetch_funding_rate(sf)
                    rate    = float(funding.get("fundingRate", 0))
                    if zone["direction"] == "LONG" and rate > 0.0005:
                        logger.info(f"[OBMonitor] {symbol} funding tinggi ({rate:.4%}), skip LONG")
                        continue
                    elif zone["direction"] == "SHORT" and rate < -0.0005:
                        logger.info(f"[OBMonitor] {symbol} funding negatif ({rate:.4%}), skip SHORT")
                        continue
                except Exception as e:
                    logger.debug(f"[OBMonitor] funding rate check gagal: {e}")

                logger.info(f"[OBMonitor] 🎯 {symbol} {zone['direction']} price={price:.6f} → {action.upper()}")
                mark_zone(zone["id"], "ENTERING")
                _entering_symbols.add(symbol)
                current_open += 1

                async def _entry_task(z=zone, p=price, a=action):
                    try:
                        await execute_ob_entry(ex, z, p, a, app)
                    finally:
                        _entering_symbols.discard(z["symbol"])

                asyncio.create_task(_entry_task())

        except asyncio.CancelledError:
            logger.info("[OBMonitor] stopped"); break
        except Exception as e:
            logger.error(f"[OBMonitor] Error: {e}")
        await asyncio.sleep(30)
