import pytest
import pandas as pd
from datetime import datetime, timedelta, timezone
from unittest.mock import patch, AsyncMock
from bt_engine.data_loader import load_symbol, validate_coverage

@pytest.mark.asyncio
async def test_load_symbol_basic():
    # Use unique symbol to avoid cache from previous runs
    import uuid
    sym = f"TEST_{uuid.uuid4().hex[:8]}/USDT"
    dummy_df = pd.DataFrame({
        "open": [100.0], "high": [101.0], "low": [99.0], "close": [100.5], "volume": [1000.0]
    }, index=pd.to_datetime([datetime(2024, 1, 1, tzinfo=timezone.utc)]))
    
    with patch("bt_engine.data_loader._fetch_from_binance", new_callable=AsyncMock) as mock_fetch:
        mock_fetch.return_value = dummy_df
        
        start = datetime(2024, 1, 1, tzinfo=timezone.utc)
        end = datetime(2024, 1, 2, tzinfo=timezone.utc)
        tfs = ["1d"]
        
        # First call - should fetch
        data = await load_symbol(sym, start, end, tfs)
        assert "1d" in data
        assert mock_fetch.called

def test_validate_coverage_ok():
    idx = pd.date_range("2024-01-01", periods=10, freq="D", tz=timezone.utc)
    df = pd.DataFrame({"close": [100.0]*10}, index=idx)
    data = {"1d": df}
    report = validate_coverage(data, ["1d"])
    assert report.is_valid

def test_validate_coverage_gap():
    # Create a gap by skipping some days
    idx = pd.to_datetime(["2024-01-01", "2024-01-05"]).tz_localize(timezone.utc)
    df = pd.DataFrame({"close": [100.0, 105.0]}, index=idx)
    data = {"1d": df}
    # Expected rows from Jan 1 to Jan 5 is 5. We have 2. Gap = (5-2)/5 = 60%
    with pytest.raises(ValueError):
        validate_coverage(data, ["1d"])
