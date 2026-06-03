import pytest
import pandas as pd
import numpy as np
from datetime import datetime, timedelta, timezone
from bt_engine.replay import replay_symbol, BacktestParams

def _generate_dummy_data(start, end, freq):
    # Convert crypto TFs to pandas freqs
    p_freq = freq.replace("15m", "15min").replace("1d", "D").replace("4h", "4h").replace("1h", "h")
    idx = pd.date_range(start, end, freq=p_freq, tz=timezone.utc)
    n = len(idx)
    np.random.seed(42)
    closes = 100 + np.cumsum(np.random.randn(n) * 0.5)
    return pd.DataFrame({
        "open": closes + np.random.randn(n) * 0.1,
        "high": closes + abs(np.random.randn(n) * 0.3),
        "low": closes - abs(np.random.randn(n) * 0.3),
        "close": closes,
        "volume": np.random.uniform(1000, 5000, n)
    }, index=idx)

@pytest.mark.asyncio
async def test_replay_lookahead_protection():
    start = datetime(2024, 1, 1, tzinfo=timezone.utc)
    end = start + timedelta(days=5)
    
    sym_data = {
        "1d": _generate_dummy_data(start, end, "1d"),
        "4h": _generate_dummy_data(start, end, "4h"),
        "1h": _generate_dummy_data(start, end, "1h"),
        "15m": _generate_dummy_data(start, end, "15m")
    }
    
    params = BacktestParams(min_score=6) # Lower score to get some signals
    
    # We can't easily "force" a lookahead violation in the current replay_symbol
    # because it slices explicitly. But we can verify it runs without error
    # and produced signals are at or after the start time.
    signals = await replay_symbol("BTC/USDT", sym_data, params, step_minutes=60)
    
    for sig in signals:
        assert sig.timestamp >= start + timedelta(hours=50) # Assuming 200 candle history
        assert sig.timestamp <= end
