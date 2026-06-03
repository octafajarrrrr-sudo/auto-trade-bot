import os
import asyncio
import logging
import pandas as pd
from datetime import datetime, timezone, timedelta
from dataclasses import dataclass
from typing import List, Dict, Optional, Tuple
import ccxt.async_support as ccxt

logger = logging.getLogger(__name__)

CACHE_DIR = os.path.join(os.path.dirname(__file__), "cache")
if not os.path.exists(CACHE_DIR):
    os.makedirs(CACHE_DIR)

@dataclass
class ValidationReport:
    symbol: str
    is_valid: bool
    gap_percentage: float
    message: str
    expected_rows: Dict[str, int]
    actual_rows: Dict[str, int]

def _get_cache_path(symbol: str, tf: str, start: datetime, end: datetime) -> str:
    start_str = start.strftime("%Y%m%d")
    end_str = end.strftime("%Y%m%d")
    filename = f"{symbol.replace('/', '_')}_{tf}_{start_str}_{end_str}.parquet"
    return os.path.join(CACHE_DIR, filename)

async def _fetch_from_binance(symbol: str, tf: str, start: datetime, end: datetime) -> pd.DataFrame:
    """Fetch OHLCV data from Binance with pagination."""
    exchange = ccxt.binance({"enableRateLimit": True})
    all_ohlcv = []
    
    current_ms = int(start.timestamp() * 1000)
    end_ms = int(end.timestamp() * 1000)
    
    limit = 1000
    while current_ms < end_ms:
        try:
            ohlcv = await exchange.fetch_ohlcv(symbol, tf, since=current_ms, limit=limit)
            if not ohlcv:
                break
            all_ohlcv.extend(ohlcv)
            # Filter out candles beyond end date just in case
            if ohlcv[-1][0] >= end_ms:
                break
            current_ms = ohlcv[-1][0] + 1
            await asyncio.sleep(exchange.rateLimit / 1000) # Respect rate limit
        except Exception as e:
            logger.error(f"Error fetching {symbol} {tf} from Binance: {e}")
            break
    
    await exchange.close()
    
    if not all_ohlcv:
        return pd.DataFrame()
        
    df = pd.DataFrame(all_ohlcv, columns=["timestamp", "open", "high", "low", "close", "volume"])
    df["timestamp"] = pd.to_datetime(df["timestamp"], unit="ms", utc=True)
    df = df[df["timestamp"] <= end.replace(tzinfo=timezone.utc)]
    df.set_index("timestamp", inplace=True)
    df = df[~df.index.duplicated(keep="first")]
    return df

async def load_symbol(sym: str, start: datetime, end: datetime, tfs: List[str]) -> Dict[str, pd.DataFrame]:
    """Load OHLCV data for multiple timeframes with Parquet caching."""
    result = {}
    
    # Ensure start/end are UTC
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    if end.tzinfo is None:
        end = end.replace(tzinfo=timezone.utc)

    for tf in tfs:
        cache_path = _get_cache_path(sym, tf, start, end)
        
        if os.path.exists(cache_path):
            try:
                df = pd.read_parquet(cache_path)
                result[tf] = df
                logger.info(f"Cache hit for {sym} {tf}")
                continue
            except Exception as e:
                logger.warning(f"Failed to read cache {cache_path}: {e}")
        
        # Cache miss
        logger.info(f"Cache miss for {sym} {tf}, fetching from Binance...")
        df = await _fetch_from_binance(sym, tf, start, end)
        
        if not df.empty:
            df.to_parquet(cache_path)
            result[tf] = df
        else:
            logger.error(f"Failed to fetch data for {sym} {tf}")
            
    return result

async def bulk_load(symbols: List[str], period: Tuple[datetime, datetime], tfs: List[str] = None) -> Dict[str, Dict[str, pd.DataFrame]]:
    """Load multiple symbols concurrently."""
    if tfs is None:
        tfs = ["1w", "1d", "4h", "1h", "15m"]
    
    start, end = period
    tasks = [load_symbol(sym, start, end, tfs) for sym in symbols]
    results = await asyncio.gather(*tasks)
    
    return dict(zip(symbols, results))

def validate_coverage(data: Dict[str, pd.DataFrame], expected_tfs: List[str]) -> ValidationReport:
    """Detect gaps in the loaded data."""
    if not data:
        return ValidationReport("", False, 100.0, "No data provided", {}, {})
    
    symbol = "UNKNOWN" # Symbol name not easily available in data dict
    total_gap_pct = 0.0
    messages = []
    expected_rows = {}
    actual_rows = {}
    
    tf_to_minutes = {
        "15m": 15,
        "1h": 60,
        "4h": 240,
        "1d": 1440,
        "1w": 10080
    }

    for tf in expected_tfs:
        if tf not in data:
            messages.append(f"Missing timeframe {tf}")
            continue
        
        df = data[tf]
        if df.empty:
            messages.append(f"Empty dataframe for {tf}")
            continue
            
        start, end = df.index[0], df.index[-1]
        duration_mins = (end - start).total_seconds() / 60
        expected = int(duration_mins / tf_to_minutes.get(tf, 1)) + 1
        actual = len(df)
        
        expected_rows[tf] = expected
        actual_rows[tf] = actual
        
        gap_pct = max(0, (expected - actual) / expected * 100) if expected > 0 else 0
        total_gap_pct = max(total_gap_pct, gap_pct)
        
        if gap_pct > 5:
            messages.append(f"TF {tf} has critical gaps ({gap_pct:.2f}%)")
        elif gap_pct > 2:
            messages.append(f"TF {tf} has minor gaps ({gap_pct:.2f}%)")

    is_valid = total_gap_pct <= 5
    if not is_valid:
        raise ValueError(f"Data coverage validation failed: {'; '.join(messages)}")
        
    return ValidationReport(
        symbol=symbol,
        is_valid=is_valid,
        gap_percentage=total_gap_pct,
        message="; ".join(messages) if messages else "OK",
        expected_rows=expected_rows,
        actual_rows=actual_rows
    )
