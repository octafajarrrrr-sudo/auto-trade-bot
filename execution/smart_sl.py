"""
SMART TRAILING STOP + PULLBACK DETECTION
==========================================
Fase 0 (INITIAL)    : SL tetap di OB
Fase 1 (BREAKEVEN)  : Profit >= 1R → SL ke entry dengan grace zone ATR
Fase 2 (TRAILING)   : Profit >= 2R → SL trail ATR dengan pullback filter
"""
import logging
import pandas as pd
import numpy as np
from datetime import datetime, timezone
from core.settings import get as cfg_get

logger = logging.getLogger(__name__)

PHASE_INITIAL=0; PHASE_BREAKEVEN=1; PHASE_TRAILING=2
ATR_TRAIL_MULT=1.8; ATR_BREAKEVEN_GRACE=0.5
PULLBACK_ATR_RATIO=0.6; CONFIRM_R_BREAKEVEN=1.0; CONFIRM_R_TRAIL=2.0

def get_ohlcv_data(ex,sym,tf="15m",limit=30):
    try: return ex.fetch_ohlcv(sym,tf,limit=limit)
    except Exception as e: logger.warning(f"[SmartSL] OHLCV: {e}"); return []

def calc_atr(ohlcv,period=14):
    if len(ohlcv)<period+1: return 0.0
    trs=[]
    for i in range(1,len(ohlcv)):
        h,l,pc=ohlcv[i][2],ohlcv[i][3],ohlcv[i-1][4]
        trs.append(max(h-l,abs(h-pc),abs(l-pc)))
    return sum(trs[-period:])/period

def get_atr(ex,sym,tf="15m",period=14):
    return calc_atr(get_ohlcv_data(ex,sym,tf,period+5),period)

def calc_rsi(closes,period=14):
    if len(closes)<period+1: return 50.0
    g,l=[],[]
    for i in range(1,len(closes)):
        d=closes[i]-closes[i-1]; g.append(max(d,0)); l.append(max(-d,0))
    ag=sum(g[-period:])/period; al=sum(l[-period:])/period
    if al==0: return 100.0
    return round(100-(100/(1+ag/al)),2)

def calculate_adx(df, period=14):
    """
    Hitung Average Directional Index (ADX) menggunakan Wilder's smoothing.
    Returns dict: {"adx", "plus_di", "minus_di"}
    """
    if len(df) < period * 2:
        return {"adx": 0.0, "plus_di": 50.0, "minus_di": 50.0}

    high = df["high"]
    low = df["low"]
    close = df["close"]

    tr1 = high - low
    tr2 = (high - close.shift(1)).abs()
    tr3 = (low - close.shift(1)).abs()
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)

    up_move = high.diff(1)
    down_move = low.shift(1) - low

    plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
    minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)

    plus_dm = pd.Series(plus_dm, index=df.index)
    minus_dm = pd.Series(minus_dm, index=df.index)

    tr_smooth = tr.ewm(span=2*period-1, adjust=False).mean()
    plus_dm_smooth = plus_dm.ewm(span=2*period-1, adjust=False).mean()
    minus_dm_smooth = minus_dm.ewm(span=2*period-1, adjust=False).mean()

    plus_di = 100 * (plus_dm_smooth / tr_smooth.replace(0, 1e-9))
    minus_di = 100 * (minus_dm_smooth / tr_smooth.replace(0, 1e-9))

    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, 1e-9)
    adx = dx.ewm(span=2*period-1, adjust=False).mean()

    return {
        "adx": float(adx.values[-1]),
        "plus_di": float(plus_di.values[-1]),
        "minus_di": float(minus_di.values[-1])
    }

def calculate_adaptive_trailing(symbol, current_sl, current_price, highest_since_entry, lowest_since_entry, ohlcv_15m, direction):
    """
    Function 4.1 — calculate_adaptive_trailing
    """
    if not cfg_get("adaptive_trailing_enabled"):
        # Fallback to fixed 1.5x ATR
        atr = calc_atr(ohlcv_15m)
        mult = 1.5
        is_long = direction == "LONG"
        if is_long:
            proposed_sl = highest_since_entry - (mult * atr)
            return max(current_sl, proposed_sl)
        else:
            proposed_sl = lowest_since_entry + (mult * atr)
            return min(current_sl, proposed_sl)

    # Convert OHLCV list to DataFrame
    df = pd.DataFrame(ohlcv_15m, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
    adx_res = calculate_adx(df)
    adx = adx_res["adx"]
    atr = calc_atr(ohlcv_15m)

    if adx > 35:
        atr_multiplier = 1.5
    elif adx < 20:
        atr_multiplier = 0.7
    else:
        atr_multiplier = 1.0

    is_long = direction == "LONG"
    if is_long:
        proposed_sl = highest_since_entry - (atr_multiplier * atr)
        new_sl = max(current_sl, proposed_sl)
    else:
        proposed_sl = lowest_since_entry + (atr_multiplier * atr)
        new_sl = min(current_sl, proposed_sl)
    
    return round(new_sl, 8)

def apply_time_decay_sl(position, current_sl, atr, current_price):
    """
    Function 4.2 — apply_time_decay_sl
    """
    if not cfg_get("time_decay_sl_enabled"):
        return current_sl, "unchanged"

    opened_at_str = position.get("opened_at")
    if not opened_at_str:
        return current_sl, "unchanged"

    opened_at = datetime.fromisoformat(opened_at_str)
    if opened_at.tzinfo is None:
        opened_at = opened_at.replace(tzinfo=timezone.utc)
    
    now = datetime.now(timezone.utc)
    holding_hours = (now - opened_at).total_seconds() / 3600
    
    max_hours = cfg_get("max_holding_hours") or 48
    if holding_hours > max_hours:
        return current_price, "force_close"

    extra_tight = 0
    if holding_hours > 24:
        extra_tight = 1.0 * atr
    elif holding_hours > 12:
        extra_tight = 0.5 * atr
    
    if extra_tight == 0:
        return current_sl, "unchanged"

    direction = position.get("direction")
    if direction == "LONG":
        new_sl = max(current_sl, current_price - extra_tight)
    else:
        new_sl = min(current_sl, current_price + extra_tight)
    
    return round(new_sl, 8), "tightened"

def detect_pullback(ohlcv,direction,extreme_price,current_price,atr):
    is_long=direction=="LONG"
    if atr<=0 or extreme_price<=0:
        return {"is_pullback":True,"pullback_atr":0,"rsi":50,"momentum":"unknown","action":"hold_sl"}
    pb=(extreme_price-current_price) if is_long else (current_price-extreme_price)
    pb_atr=pb/atr
    closes=[c[4] for c in ohlcv[-20:]] if len(ohlcv)>=5 else []
    rsi=calc_rsi(closes) if closes else 50.0
    candle_against=(ohlcv[-1][4]<ohlcv[-1][1]) if (is_long and ohlcv) else (ohlcv[-1][4]>ohlcv[-1][1]) if ohlcv else False
    rsi_rev=rsi<35 if is_long else rsi>65
    if pb_atr<=PULLBACK_ATR_RATIO:
        return {"is_pullback":True,"pullback_atr":round(pb_atr,2),"rsi":rsi,"momentum":"strong","action":"hold_sl"}
    elif pb_atr<=1.2:
        return {"is_pullback":True,"pullback_atr":round(pb_atr,2),"rsi":rsi,"momentum":"weak","action":"hold_sl"}
    else:
        action="tighten_sl" if (rsi_rev or candle_against) else "hold_sl"
        return {"is_pullback":pb_atr<=1.5,"pullback_atr":round(pb_atr,2),"rsi":rsi,
                "momentum":"reversal" if rsi_rev else "weak","action":action}

def calc_smart_sl(direction,entry,current_price,current_sl,trail_phase,
                  extreme_price,atr,initial_sl,pullback_info=None):
    is_long=direction=="LONG"
    risk=abs(entry-initial_sl)
    if risk<=0: return {"new_sl":current_sl,"new_phase":trail_phase,"reason":"risk=0"}
    profit=(current_price-entry) if is_long else (entry-current_price)
    profit_r=profit/risk
    new_sl,new_phase,reason=current_sl,trail_phase,"no_change"
    pb=pullback_info or {}
    pb_action=pb.get("action","hold_sl"); pb_atr=pb.get("pullback_atr",0); momentum=pb.get("momentum","strong")

    if trail_phase==PHASE_INITIAL and profit_r>=CONFIRM_R_BREAKEVEN:
        grace=(entry*0.0002) if pb_action=="tighten_sl" else ((atr*ATR_BREAKEVEN_GRACE) if atr>0 else entry*0.003)
        be_sl=(entry-grace) if is_long else (entry+grace)
        if (is_long and be_sl>current_sl) or (not is_long and be_sl<current_sl):
            new_sl,new_phase=round(be_sl,8),PHASE_BREAKEVEN
            reason=f"BE @ {new_sl:.6f} | {profit_r:.1f}R | pb={pb_atr:.1f}ATR"

    elif trail_phase==PHASE_BREAKEVEN and profit_r>=CONFIRM_R_TRAIL:
        # Fix: selalu naik ke trailing saat profit >= 2R, tidak perlu tunggu pullback
        if momentum=="strong" and pb_atr<=PULLBACK_ATR_RATIO:
            mult=ATR_TRAIL_MULT*1.5  # trend kuat → beri ruang napas lebih lebar
        elif pb_action=="tighten_sl":
            mult=ATR_TRAIL_MULT*1.3
        else:
            mult=ATR_TRAIL_MULT
        t=(extreme_price-atr*mult) if is_long else (extreme_price+atr*mult)
        t=max(t,current_sl) if is_long else min(t,current_sl)
        new_sl,new_phase=round(t,8),PHASE_TRAILING
        reason=f"trail start @ {new_sl:.6f} | mult={mult:.1f} | {profit_r:.1f}R"

    elif trail_phase==PHASE_TRAILING and atr>0:
        # Fix: selalu update trail jika SL bisa maju — multiplier lebar saat trend kuat
        if pb_atr<=PULLBACK_ATR_RATIO and momentum=="strong":
            mult=ATR_TRAIL_MULT*1.5  # trend kuat → jangan potong prematur
        elif pb_action=="tighten_sl":
            mult=ATR_TRAIL_MULT*1.2
        else:
            mult=ATR_TRAIL_MULT
        t=(extreme_price-atr*mult) if is_long else (extreme_price+atr*mult)
        if (is_long and t>current_sl) or (not is_long and t<current_sl):
            new_sl=round(t,8); reason=f"trail @ {new_sl:.6f} | pb={pb_atr:.1f}ATR | mult={mult:.1f}"

    return {"new_sl":new_sl,"new_phase":new_phase,"reason":reason}

def update_extreme_price(direction,current_extreme,current_price):
    return max(current_extreme,current_price) if direction=="LONG" else min(current_extreme,current_price)
