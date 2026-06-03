import pandas as pd
import numpy as np
from datetime import datetime, timezone
from typing import Tuple, Dict, List, Any
from core import settings as cfg

def calculate_atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """Simple ATR implementation."""
    high = df['high']
    low = df['low']
    close = df['close']
    prev_close = close.shift(1)
    
    tr1 = high - low
    tr2 = (high - prev_close).abs()
    tr3 = (low - prev_close).abs()
    
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    atr = tr.rolling(window=period).mean()
    return atr

def passes_volatility_filter(symbol: str, ohlcv_df: pd.DataFrame) -> Tuple[bool, str]:
    """Filter 2.1 — Volatility check based on ATR percentage."""
    if not cfg.get("volatility_filter_enabled"):
        return True, "Disabled"
        
    if ohlcv_df is None or len(ohlcv_df) < 15:
        return False, "Insufficient data"
        
    atr = calculate_atr(ohlcv_df, period=14)
    last_atr = atr.iloc[-1]
    last_close = ohlcv_df['close'].iloc[-1]
    
    if last_close == 0:
        return False, "Price is zero"
        
    atr_pct = last_atr / last_close
    
    min_atr = cfg.get("min_atr_pct") or 0.005
    max_atr = cfg.get("max_atr_pct") or 0.08
    
    if atr_pct < min_atr:
        return False, f"Volatility too low ({atr_pct:.4f} < {min_atr})"
    if atr_pct > max_atr:
        return False, f"Volatility too high ({atr_pct:.4f} > {max_atr})"
        
    return True, "OK"

def passes_session_filter(timestamp: datetime) -> Tuple[bool, str, float]:
    """Filter 2.2 — Funding window and session-based sizing."""
    if not cfg.get("session_filter_enabled"):
        return True, "Disabled", 1.0
        
    # Ensure timestamp is UTC
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    else:
        timestamp = timestamp.astimezone(timezone.utc)
        
    hour = timestamp.hour
    minute = timestamp.minute
    
    # Funding window check: +/- 5 minutes of 00:00, 08:00, 16:00
    if hour in [0, 8, 16] and (minute >= 55 or minute <= 5):
        return False, "Funding window", 0.0
        
    # Asia session: 00:00 - 05:59 UTC
    if 0 <= hour <= 5:
        return True, "Asia session (reduced size)", 0.5
        
    return True, "OK", 1.0

# Sector mapping
SECTOR_MAP = {
    "BTC": "Major", "ETH": "Major",
    "SOL": "Layer1", "SUI": "Layer1", "SEI": "Layer1", "INJ": "Layer1", "TIA": "Layer1",
    "PEPE": "Meme", "WIF": "Meme", "BRETT": "Meme", "BOME": "Meme", "TURBO": "Meme", "FLOKI": "Meme",
    "ONDO": "DeFi", "PENDLE": "DeFi"
}

def get_sector(symbol: str) -> str:
    base = symbol.split('/')[0].split('_')[0].upper()
    return SECTOR_MAP.get(base, "Altcoin")

def passes_regime_filter(regime: str, sector: str, direction: str, current_positions: List[Dict[str, Any]]) -> Tuple[bool, str]:
    """Filter 2.3 — Regime and sector limits."""
    if not cfg.get("regime_filter_enabled"):
        return True, "Disabled"
        
    # Count current positions in this sector
    sector_count = sum(1 for p in current_positions if get_sector(p.get('symbol', '')) == sector)
    total_count = len(current_positions)
    
    regime = regime.upper()
    direction = direction.upper()
    
    if "BULL" in regime:
        if direction == "LONG":
            if sector_count >= 2:
                return False, f"Bull regime: sector limit reached ({sector})"
        elif direction == "SHORT":
            if total_count >= 1:
                return False, "Bull regime: max 1 short total"
    elif "BEAR" in regime:
        if direction == "SHORT":
            if total_count >= 1:
                return False, "Bear regime: max 1 short total"
        elif direction == "LONG":
            return False, "Bear regime: LONG blocked"
    else: # RANGING or other
        if sector_count >= 1:
            return False, f"Ranging regime: max 1 per sector ({sector})"
            
    return True, "OK"

def apply_liquidity_tier(symbol: str, mcap: float, vol24h: float) -> Dict[str, Any]:
    """Filter 2.4 — Liquidity tier classification."""
    if not cfg.get("liquidity_tier_enabled"):
        return {"tier": 1, "risk_mult": 1.0, "max_lev": 10, "enabled": True}
        
    if mcap > 1_000_000_000 and vol24h > 50_000_000:
        return {"tier": 1, "risk_mult": 1.0, "max_lev": 10, "enabled": True}
    elif mcap > 100_000_000 and vol24h > 10_000_000:
        return {"tier": 2, "risk_mult": 0.7, "max_lev": 5, "enabled": True}
    else:
        # Tier 3 (memecoins, low cap)
        enabled = cfg.get("trade_tier3") or False
        return {"tier": 3, "risk_mult": 0.3, "max_lev": 3, "enabled": enabled}

def apply_confluence_boost(symbol: str, all_signals: List[Dict[str, Any]]) -> int:
    """Filter 2.5 — Bonus score for sector confluence."""
    if not cfg.get("confluence_boost_enabled"):
        return 0
        
    my_sector = get_sector(symbol)
    target_sig = next((s for s in all_signals if s['symbol'] == symbol), None)
    if not target_sig:
        return 0
        
    direction = target_sig.get('direction')
    count = sum(1 for s in all_signals if get_sector(s['symbol']) == my_sector and s.get('direction') == direction)
            
    if count >= 3:
        return 1
    return 0

# ── Safety Filters (Phase 5) ────────────────────────────────────────────────

def check_catalyst_blacklist(symbol: str, recent_news_titles: List[str]) -> Tuple[bool, str]:
    """Filter 5.1 — Catalyst news blacklist check."""
    if not cfg.get("catalyst_blacklist_enabled"):
        return True, "Disabled"

    import sqlite3
    from core.journal import DB_PATH
    
    # Clean symbol
    symbol = symbol.split('/')[0].upper()
    
    # 1. Check active blacklist in DB
    now = datetime.now(timezone.utc).isoformat()
    with sqlite3.connect(DB_PATH) as conn:
        row = conn.execute("SELECT reason, blacklisted_until FROM symbol_blacklist WHERE symbol=? AND blacklisted_until > ?", (symbol, now)).fetchone()
        if row:
            return False, f"Blacklisted: {row[0]} (Until {row[1]})"

    # 2. Scan news for keywords
    keywords = ["hack", "exploit", "lawsuit", "sec", "delisting", "rug", "scam", "insolvent", "bankruptcy"]
    for title in recent_news_titles:
        title_lower = title.lower()
        for kw in keywords:
            if kw in title_lower:
                # Add to DB
                hours = cfg.get("catalyst_blacklist_hours") or 24
                until = (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()
                reason = f"Keyword '{kw}' detected in news"
                with sqlite3.connect(DB_PATH) as conn:
                    conn.execute("INSERT OR REPLACE INTO symbol_blacklist (symbol, reason, blacklisted_until) VALUES (?,?,?)",
                                 (symbol, reason, until))
                return False, f"Blacklisted: {reason}"

    return True, "OK"

def check_listing_age(symbol: str, binance_client) -> Tuple[bool, str]:
    """Filter 5.2 — Check if symbol listing is too recent."""
    import time
    
    # Use cache to avoid frequent API calls
    # (Simple in-memory cache for listing age)
    if not hasattr(check_listing_age, "_cache"):
        check_listing_age._cache = {} # symbol -> (days, timestamp)

    symbol_clean = symbol.split('/')[0].upper() + "/USDT"
    now_ts = time.time()
    
    # Refresh cache weekly
    if symbol_clean in check_listing_age._cache:
        days, ts = check_listing_age._cache[symbol_clean]
        if now_ts - ts < 604800: # 7 days
            min_days = cfg.get("min_listing_days") or 30
            if days < min_days:
                return False, f"Listing too recent ({days} days old)"
            return True, "OK"

    try:
        # Fetch first kline
        # Binance klines API: start_time = 2017-01-01
        start_ms = 1483228800000 # 2017-01-01
        klines = binance_client.fetch_ohlcv(symbol_clean, timeframe='1d', since=start_ms, limit=1)
        if not klines:
            return False, "Could not determine listing date"
        
        first_ts = klines[0][0] / 1000
        days_old = int((now_ts - first_ts) / 86400)
        
        check_listing_age._cache[symbol_clean] = (days_old, now_ts)
        
        min_days = cfg.get("min_listing_days") or 30
        if days_old < min_days:
            return False, f"Listing too recent ({days_old} days old)"
    except Exception as e:
        return True, f"Age check skipped (API Error: {e})"

    return True, "OK"

def check_extreme_funding(symbol: str, current_funding_rate: float) -> Tuple[bool, str]:
    """Filter 5.3 — Check for extreme funding rates."""
    threshold = cfg.get("extreme_funding_threshold") or 0.001 # 0.1%
    if abs(current_funding_rate) > threshold:
        return False, f"Extreme funding rate: {current_funding_rate:.4%} (Threshold: {threshold:.4%})"
    return True, "OK"

def check_min_volume(symbol: str, vol24h_usd: float) -> Tuple[bool, str]:
    """Filter 5.4 — Ensure minimum liquidity."""
    min_vol = cfg.get("min_vol_24h_usd") or 5_000_000
    if vol24h_usd < min_vol:
        return False, f"24h volume below threshold (${vol24h_usd:,.0f} < ${min_vol:,.0f})"
    return True, "OK"
