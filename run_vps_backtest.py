import paramiko
from scp import SCPClient
from deploy_vps import HOST, USER, PASS

script = """
import ccxt
import pandas as pd
import numpy as np
from datetime import datetime, timedelta, timezone
from analysis.technical import TechnicalEngine
import asyncio

engine = TechnicalEngine(type('obj', (object,), {'info': lambda x: None}))

EQUITY = 100.0
MAX_OPEN = 2
LEVERAGE = 10
RISK_PCT = 0.02
MAX_SL_PCT = 0.03
MIN_RR = 2.0
FORWARD = 48  # 12 jam forward untuk 15m
STEP = 4      # 1 jam geser

def get_2_years_data():
    print("[1] Mengunduh 2 tahun data 15m BTC/USDT dari Binance...")
    b = ccxt.binance({'enableRateLimit': True})
    symbol = 'BTC/USDT'
    timeframe = '15m'
    
    end_time = int(datetime.now(timezone.utc).timestamp() * 1000)
    start_time = end_time - (2 * 365 * 24 * 60 * 60 * 1000)
    
    all_ohlcv = []
    current_start = start_time
    while current_start < end_time:
        try:
            ohlcv = b.fetch_ohlcv(symbol, timeframe, since=current_start, limit=1000)
            if not ohlcv:
                break
            all_ohlcv.extend(ohlcv)
            current_start = ohlcv[-1][0] + 1
        except Exception as e:
            print(f"Error fetching data: {e}")
            break
            
    df = pd.DataFrame(all_ohlcv, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
    df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms', utc=True)
    df.set_index('timestamp', inplace=True)
    
    # Hapus duplikat
    df = df[~df.index.duplicated(keep='first')]
    print(f"  Berhasil mengunduh {len(df)} candle 15m.")
    return df

def fwd_walk(df, entry, sl, tp1, tp2, tp3, is_long):
    for _, r in df.iterrows():
        h, l = float(r["high"]), float(r["low"])
        if is_long:
            if l <= sl: return "LOSS_SL", sl
            if h >= tp3: return "WIN_TP3", tp3
            if h >= tp2: return "WIN_TP2", tp2
            if h >= tp1: return "WIN_TP1", tp1
        else:
            if h >= sl: return "LOSS_SL", sl
            if l <= tp3: return "WIN_TP3", tp3
            if l <= tp2: return "WIN_TP2", tp2
            if l <= tp1: return "WIN_TP1", tp1
    return "NO_HIT", entry

def run_backtest():
    df_15m = get_2_years_data()
    if df_15m.empty: return
    
    print("\\n[2] Resampling ke 4H...")
    df_4h = df_15m.resample('4h').agg({
        'open': 'first', 'high': 'max', 'low': 'min', 'close': 'last', 'volume': 'sum'
    }).dropna().reset_index()
    df_15m = df_15m.reset_index()
    
    print(f"  Candle 4H: {len(df_4h)}")
    
    print("\\n[3] Memulai simulasi backtest (HTF Bias + LTF OB)...")
    trades = []; eq_curve = [EQUITY]; equity = EQUITY
    open_pos = []; signals = 0; skip_ob = 0; skip_rr = 0; skip_max = 0
    cooldown = 0
    
    n_15m = len(df_15m)
    for i in range(200, n_15m - FORWARD, STEP):
        if i % 10000 == 0:
            print(f"  Progress: {i}/{n_15m} (Eq: ${equity:.2f})")
            
        if cooldown > 0: cooldown -= 1; continue
            
        df_ltf = df_15m.iloc[max(0,i-200):i].copy()
        current = float(df_ltf["close"].values[-1])
        cur_time = df_ltf["timestamp"].values[-1]
        
        ltf_ts = pd.to_datetime(cur_time, utc=True)
        df_htf = df_4h[df_4h["timestamp"] <= ltf_ts].tail(200).copy()
        if len(df_htf) < 50: continue
            
        # Proses exit dari posisi yg sudah open
        df_fwd = df_15m.iloc[i:i+FORWARD].copy()
        closed = []
        for pos in open_pos:
            hit, exit_px = fwd_walk(df_fwd, pos["entry"], pos["sl"], pos["tp1"], pos["tp2"], pos["tp3"], pos["is_long"])
            if hit != "NO_HIT":
                pnl = ((exit_px - pos["entry"])/pos["entry"] if pos["is_long"] else (pos["entry"] - exit_px)/pos["entry"])
                pnl_usd = pnl * pos["pos_usd"]
                equity += pnl_usd
                pos.update({"exit": exit_px, "hit": hit, "pnl_usd": round(pnl_usd,2), "status": "WIN" if "WIN" in hit else "LOSS"})
                trades.append(pos); closed.append(pos["id"]); eq_curve.append(equity)
        open_pos = [p for p in open_pos if p["id"] not in closed]
        
        struct = engine.detect_structure(df_htf)
        ema = engine.calc_ema(df_htf)
        ew = engine.detect_elliott_wave(df_htf)
        cross = engine.detect_golden_death_cross(df_htf)
        s_str = struct["structure"]
        e_score = ema["ema_score"]
        
        bp = 3; sp = 3 # Base score (fundamentals/sentiment/regime dummy)
        
        # Structure (max 2)
        if "BULLISH" in s_str: bp += 1
        elif "BEARISH" in s_str: sp += 1
        if "BOS BULLISH" in str(struct.get("bos","")): bp += 1
        elif "BOS BEARISH" in str(struct.get("bos","")): sp += 1
        
        # EMA (max 2)
        if e_score >= 4: bp += 2
        elif e_score <= 1: sp += 2
        elif e_score >= 3: bp += 1
        elif e_score <= 2: sp += 1
            
        # Elliott Wave (max 1)
        if ew["direction"] == "BULLISH": bp += 1
        if ew["direction"] == "BEARISH": sp += 1
            
        # Cross (max 1)
        if cross["bull_bias"]: bp += 1
        if cross["bear_bias"]: sp += 1
        
        # OB HTF (max 1)
        htf_ob = engine.detect_order_blocks(df_htf)
        if htf_ob["has_bull_setup"]: bp += 1
        if htf_ob["has_bear_setup"]: sp += 1
        
        score = bp if bp > sp else sp
        if score < 6: continue  # THRESHOLD = 6
        
        signals += 1
        is_long = bp > sp
        
        # Cek LTF Order Block
        ob_res = engine.detect_order_blocks(df_ltf)
        disp = engine.detect_displacement(df_ltf)
        atr = disp.get("atr", current * 0.005)
        
        if is_long:
            ob = ob_res.get("nearest_bull")
            if not ob: skip_ob += 1; continue
            entry = ob["entry_zone_top"]
            sl = max(ob["ob_low"] - atr * 0.3, entry * (1 - MAX_SL_PCT))
        else:
            ob = ob_res.get("nearest_bear")
            if not ob: skip_ob += 1; continue
            entry = ob["entry_zone_bottom"]
            sl = min(ob["ob_high"] + atr * 0.3, entry * (1 + MAX_SL_PCT))
            
        risk = abs(entry - sl)
        if risk <= 0: risk = entry * MAX_SL_PCT; sl = entry - risk if is_long else entry + risk
        
        tp1 = entry + risk*2.0 if is_long else entry - risk*2.0
        tp2 = entry + risk*2.618 if is_long else entry - risk*2.618
        tp3 = entry + risk*3.618 if is_long else entry - risk*3.618
        
        rr = abs(tp1-entry)/risk if risk > 0 else 0
        if rr < MIN_RR: skip_rr += 1; continue
        if len(open_pos) >= MAX_OPEN: skip_max += 1; continue
            
        risk_usd = equity * RISK_PCT
        sl_d = abs(entry-sl)/entry
        pos_usd = min(risk_usd/sl_d, equity*LEVERAGE)
        
        open_pos.append({
            "id": len(trades)+len(open_pos)+1, "time": str(cur_time),
            "bias": "LONG" if is_long else "SHORT", "is_long": is_long, 
            "entry": entry, "sl": sl, "tp1": tp1, "tp2": tp2, "tp3": tp3,
            "pos_usd": pos_usd, "status": "OPEN"
        })
        cooldown = 12 # Tunggu bbrp jam stlh entry
        
    print(f"\\n{'='*50}")
    print(f" HASIL BACKTEST 2 TAHUN — BTC/USDT")
    print(f"{'='*50}")
    wins = [t for t in trades if t["status"]=="WIN"]
    losses = [t for t in trades if t["status"]=="LOSS"]
    total = len(trades)
    wr = len(wins)/total*100 if total else 0
    tot_pnl = sum(t.get("pnl_usd",0) for t in trades)
    
    print(f" Modal Awal   : ${EQUITY}")
    print(f" Modal Akhir  : ${equity:.2f} ({((equity/EQUITY)-1)*100:+.2f}%)")
    print(f" Max Open     : {MAX_OPEN}")
    print(f" Leverage     : {LEVERAGE}x")
    print(f" Risk/Trade   : {RISK_PCT*100}%")
    print(f" Total Sinyal : {signals} (Threshold >= 6)")
    print(f" Skip No OB   : {skip_ob}")
    print(f" Skip RR<2    : {skip_rr}")
    print(f" Trades Exec  : {total}")
    print(f" Win Rate     : {wr:.1f}% ({len(wins)}W / {len(losses)}L)")
    print(f" Total PnL    : ${tot_pnl:.2f}")

if __name__ == "__main__":
    run_backtest()
"""

print("Menghubungkan ke VPS...")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect(hostname=HOST, username=USER, password=PASS, timeout=15)

print("Mentransfer script backtest ke VPS...")
with SCPClient(ssh.get_transport()) as scp:
    with open("temp_vps_backtest.py", "w", encoding="utf-8") as f:
        f.write(script)
    scp.put("temp_vps_backtest.py", remote_path="/home/ubuntu/auto-trade-bot/vps_backtest.py")

print("Menjalankan script backtest di VPS (mohon tunggu, ini memakan waktu ~1-2 menit)...")
stdin, stdout, stderr = ssh.exec_command("cd /home/ubuntu/auto-trade-bot && /home/ubuntu/auto-trade-bot/venv/bin/python vps_backtest.py")

# Baca output
for line in iter(stdout.readline, ""):
    print(line, end="")

err = stderr.read().decode()
if err:
    print(f"Error: {err}")

ssh.close()
import os
os.remove("temp_vps_backtest.py")
print("Selesai!")
