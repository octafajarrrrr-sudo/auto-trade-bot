"""OB ENTRY — Eksekusi MARKET/LIMIT saat harga masuk OB"""
import asyncio, logging, json
from datetime import datetime, timezone
logger = logging.getLogger(__name__)
LIMIT_TTL=900

async def execute_ob_entry(ex,zone,current_price,mode,app):
    from execution.ob_monitor import mark_zone,calc_ob_sl
    from execution.auto_trader import open_auto_trade, calculate_margin_usd
    from core.settings import get as cfg_get
    symbol,direction=zone["symbol"],zone["direction"]
    exec_data=json.loads(zone.get("exec_data") or "{}")
    if not cfg_get("auto_trade_enabled"):
        mark_zone(zone["id"],"CANCELLED"); return
    try:
        sym_fut=symbol+"/USDT:USDT"
        ohlcv=ex.fetch_ohlcv(sym_fut,"15m",limit=20)
        trs=[max(ohlcv[i][2]-ohlcv[i][3],abs(ohlcv[i][2]-ohlcv[i-1][4]),abs(ohlcv[i][3]-ohlcv[i-1][4])) for i in range(1,len(ohlcv))]
        atr=sum(trs[-14:])/14 if len(trs)>=14 else 0.0
    except: atr=0.0
    sl_price=calc_ob_sl(zone,atr)
    tp_data=exec_data.get("tp",{})
    tp1=tp_data.get("TP1",0); tp2=tp_data.get("TP2",0); tp3=tp_data.get("TP3",0)
    # Fallback: gunakan tp2 atau tp1*1.02 jika tp2 kosong
    tp2_eff = tp2 if tp2 > 0 else (tp1 * 1.02 if direction=="LONG" else tp1 * 0.98)
    if tp1==0 or sl_price==0:
        logger.warning(f"[OBEntry] {symbol} TP1/SL invalid"); mark_zone(zone["id"],"CANCELLED"); return
    # Validasi SL tidak melewati MAX_SL_PCT
    sl_pct = abs(current_price - sl_price) / current_price
    if sl_pct > 0.05:
        logger.warning(f"[OBEntry] {symbol} SL terlalu jauh ({sl_pct:.1%}), skip")
        mark_zone(zone["id"],"CANCELLED"); return
    if mode=="market":
        logger.info(f"[OBEntry] MARKET {symbol} {direction} @ {current_price:.6f} SL={sl_price:.6f}")
        result=open_auto_trade(symbol,direction,current_price,sl_price,tp1,tp2_eff,tp3=tp3)
        if result.get("ok"):
            mark_zone(zone["id"],"ENTERED")
            _notify(app,symbol,direction,"MARKET",current_price,sl_price,tp1,result)
        else:
            mark_zone(zone["id"],"CANCELLED")
            logger.error(f"[OBEntry] Market gagal: {result.get('error')}")
    elif mode=="limit":
        lp=zone["ob_high"] if direction=="LONG" else zone["ob_low"]
        sym_fut=symbol+"/USDT:USDT"
        try:
            bal=ex.fetch_balance()
            balance=float(bal.get("USDT",{}).get("free",0))  # gunakan free bukan total
            if balance <= 0: raise ValueError("Saldo USDT tidak cukup")
            margin_usd=calculate_margin_usd(balance)
            leverage=int(cfg_get("leverage") or 10)
            # Hitung qty dengan lot size dari market info
            try:
                market = ex.load_markets().get(sym_fut, {})
                step = float(market.get("limits",{}).get("amount",{}).get("min",0.001))
                import math
                decimals = max(0, -int(math.floor(math.log10(step)))) if step > 0 else 3
                qty = round(round((margin_usd*leverage/lp) / step) * step, decimals)
            except Exception:
                qty = round(margin_usd*leverage/lp, 3)
            if qty <= 0: raise ValueError("Qty tidak valid")
            lo=ex.create_limit_order(sym_fut,"buy" if direction=="LONG" else "sell",qty,lp)
            lid=str(lo.get("id",""))
            mark_zone(zone["id"],"LIMIT_PENDING",lid,lp)
            # Pass semua info untuk SL/TP setelah fill
            asyncio.create_task(_auto_cancel(ex,sym_fut,lid,zone["id"],
                                             symbol,direction,sl_price,tp1,tp2_eff,tp3=tp3))
        except Exception as e:
            logger.error(f"[OBEntry] Limit error: {e}"); mark_zone(zone["id"],"CANCELLED")

async def _auto_cancel(ex,sym_fut,order_id,zone_id,
                        symbol=None,direction=None,sl_price=0,tp1=0,tp2=0,tp3=0):
    from execution.ob_monitor import mark_zone
    from execution.auto_trader import open_auto_trade
    
    # P0-04: Polling loop to detect fill instantly
    filled = False
    for _ in range(90):  # 90 * 10s = 900s (15 minutes)
        await asyncio.sleep(10)
        try:
            o = ex.fetch_order(order_id, sym_fut)
            status = o.get("status")
            
            if status in ("closed", "filled"):
                mark_zone(zone_id, "ENTERED")
                # Daftarkan trade dan pasang SL/TP setelah limit fill
                if symbol and direction and sl_price > 0 and tp1 > 0:
                    fill_price = float(o.get("average") or o.get("price") or 0)
                    if fill_price > 0:
                        result = open_auto_trade(symbol, direction, fill_price, sl_price, tp1, tp2, tp3=tp3)
                        if result.get("ok"):
                            logger.info(f"[OBEntry] Limit fill detected & registered: {symbol} #{result['trade_id']}")
                        else:
                            logger.error(f"[OBEntry] Gagal register limit fill: {result.get('error')}")
                filled = True
                break
            elif status == "canceled":
                mark_zone(zone_id, "CANCELLED")
                return
        except Exception as e:
            logger.warning(f"[OBEntry] Polling error: {e}")
            
    if not filled:
        try:
            ex.cancel_order(order_id, sym_fut)
            mark_zone(zone_id, "CANCELLED")
            logger.info(f"[OBEntry] Limit #{order_id} cancelled (timeout)")
        except Exception as e:
            logger.warning(f"[OBEntry] _auto_cancel timeout error: {e}")

def _notify(app,symbol,direction,order_type,entry,sl,tp1,result):
    try:
        from core.config import TELEGRAM_CHAT_ID
        sl_pct=abs(entry-sl)/entry*100
        msg=(f"🎯 <b>OB ENTRY</b>\n{'─'*28}\n"
             f"Pair: <code>{symbol}/USDT</code>\n"
             f"Side: {'🟢 LONG' if direction=='LONG' else '🔴 SHORT'} | {order_type}\n"
             f"Entry: <code>{entry:.6f}</code>\n"
             f"SL (OB): <code>{sl:.6f}</code> ({sl_pct:.2f}%)\n"
             f"TP1: <code>{tp1:.6f}</code>\n"
             f"Margin: ${result.get('margin_usd','?')} | Lev: {result.get('leverage','?')}x\n"
             f"⚡ Smart SL: Breakeven @ 1R → Trail @ 2R")
        asyncio.create_task(app.bot.send_message(chat_id=TELEGRAM_CHAT_ID,text=msg,parse_mode="HTML"))
    except Exception as e: logger.warning(f"[OBEntry] notify error: {e}")
