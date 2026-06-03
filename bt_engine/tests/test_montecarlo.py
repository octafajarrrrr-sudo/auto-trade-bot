import pytest
from bt_engine.montecarlo import monte_carlo_bootstrap, MCResult
from bt_engine.simulator import TradeRecord
from datetime import datetime

def test_monte_carlo_reproducibility():
    trades = [
        TradeRecord(
            symbol="BTC/USDT", direction="LONG", entry_time=datetime.now(),
            entry_price=100.0, entry_reason="SIGNAL", sl=95.0,
            tp1=110.0, tp2=120.0, tp3=130.0, tp4=140.0,
            exit_time=datetime.now(), exit_price=110.0, exit_reason="TP1",
            pnl_pct=10.0, pnl_usd=100.0, r_multiple=2.0, confluence_score=15.0,
            holding_hours=1.0, position_size_usd=1000.0
        ) for _ in range(10)
    ]
    
    res1 = monte_carlo_bootstrap(trades, n_shuffles=100, seed=42)
    res2 = monte_carlo_bootstrap(trades, n_shuffles=100, seed=42)
    
    assert res1.percentiles == res2.percentiles
    assert res1.confidence_profitable == res2.confidence_profitable

def test_monte_carlo_percentiles():
    trades = [
        TradeRecord(
            symbol="BTC/USDT", direction="LONG", entry_time=datetime.now(),
            entry_price=100.0, entry_reason="SIGNAL", sl=95.0,
            tp1=110.0, tp2=120.0, tp3=130.0, tp4=140.0,
            exit_time=datetime.now(), exit_price=110.0, exit_reason="TP1",
            pnl_pct=10.0, pnl_usd=100.0, r_multiple=2.0, confluence_score=15.0,
            holding_hours=1.0, position_size_usd=1000.0
        ) for _ in range(50)
    ]
    
    res = monte_carlo_bootstrap(trades, n_shuffles=1000, seed=42)
    
    for key in res.percentiles:
        p = res.percentiles[key]
        assert p[5] <= p[25] <= p[50] <= p[75] <= p[95]

def test_monte_carlo_empty():
    res = monte_carlo_bootstrap([], n_shuffles=10, seed=42)
    assert res.confidence_profitable == 0.0
    assert res.percentiles["final_equity"][50] == 0.0
