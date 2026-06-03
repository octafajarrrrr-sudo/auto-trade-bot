import pytest
import pandas as pd
import numpy as np
from datetime import datetime, timedelta, timezone
from unittest.mock import patch, MagicMock, AsyncMock
from bt_engine.walkforward import walk_forward_test, WFOResult, WFOWindow
from bt_engine.grid import BacktestParams
from bt_engine.metrics import MetricsResult

@pytest.fixture
def mock_symbol_data():
    idx = pd.date_range("2024-01-01", periods=300, freq="D", tz=timezone.utc)
    df = pd.DataFrame({
        "open": [100.0]*300,
        "high": [110.0]*300,
        "low": [90.0]*300,
        "close": [105.0]*300
    }, index=idx)
    return {"15m": df, "1h": df, "4h": df, "1d": df}

@pytest.mark.asyncio
@patch("bt_engine.walkforward.run_single_backtest")
async def test_walk_forward_basic(mock_run, mock_symbol_data):
    # Mock return values for run_single_backtest
    # MetricsResult(total_trades, wins, losses, winrate_pct, profit_factor, sharpe_ratio, sortino_ratio, max_drawdown_pct, max_dd_duration_days, expectancy_r, avg_holding_hours, median_r, best_r, worst_r, avg_win_r, avg_loss_r, composite_score)
    
    # Profitable IS and OOS
    good_metrics = MetricsResult(
        10, 6, 4, 60.0, 3.0, 2.0, 2.5, 5.0, 2.0, 0.8, 1.0, 0.5, 2.0, -1.0, 2.0, -1.0, 2.0
    )
    mock_run.return_value = (good_metrics, [])
    
    params = [BacktestParams(min_score=12)]
    res = await walk_forward_test(mock_symbol_data, params, 300)
    
    assert isinstance(res, WFOResult)
    assert len(res.windows) > 0
    assert res.degradation_flag == False
    assert res.avg_oos_winrate == 60.0

@pytest.mark.asyncio
@patch("bt_engine.walkforward.run_single_backtest")
async def test_walk_forward_degradation(mock_run, mock_symbol_data):
    # Mock IS as good, OOS as bad
    is_metrics = MetricsResult(
        10, 8, 2, 80.0, 5.0, 3.0, 3.5, 2.0, 1.0, 1.5, 1.0, 1.0, 3.0, -1.0, 2.0, -1.0, 3.0
    )
    oos_metrics = MetricsResult(
        10, 3, 7, 30.0, 0.5, -1.0, -1.0, 20.0, 10.0, -0.2, 1.0, -0.5, 1.0, -1.0, 1.0, -1.0, 0.1
    )
    
    # run_single_backtest is called once for IS and once for OOS per window
    # We'll make it alternate or check the data passed to it.
    # A simpler way is to use side_effect
    async def side_effect(data, params):
        # Check if it's IS or OOS based on data length or dates
        # IS data is 180 days, OOS is 60 days
        if len(data["15m"]) > 100: # IS
            return (is_metrics, [])
        else:
            return (oos_metrics, [])
            
    mock_run.side_effect = side_effect
    
    params = [BacktestParams(min_score=12)]
    res = await walk_forward_test(mock_symbol_data, params, 300)
    
    assert res.degradation_flag == True
    assert res.avg_oos_winrate == 30.0
    assert res.avg_oos_winrate < 80.0 * 0.7
