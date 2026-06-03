import pytest
from datetime import datetime, timedelta, timezone
from bt_engine.metrics import compute_metrics, MetricsResult
from bt_engine.simulator import TradeRecord

def test_metrics_empty():
    res = compute_metrics([], [], 10000.0)
    assert res.total_trades == 0
    assert res.composite_score == 0.0

def test_metrics_all_wins():
    trades = [
        TradeRecord(
            symbol="BTC/USDT", direction="LONG", entry_time=datetime.now(),
            entry_price=100.0, entry_reason="SIGNAL", sl=95.0,
            tp1=110.0, tp2=120.0, tp3=130.0, tp4=140.0,
            exit_time=datetime.now(), exit_price=110.0, exit_reason="TP1",
            pnl_pct=10.0, pnl_usd=100.0, r_multiple=2.0, confluence_score=15.0,
            holding_hours=1.0, position_size_usd=1000.0
        )
    ]
    equity_curve = [
        (datetime.now() - timedelta(hours=1), 10000.0),
        (datetime.now(), 10100.0)
    ]
    res = compute_metrics(trades, equity_curve, 10000.0)
    assert res.total_trades == 1
    assert res.profit_factor == float("inf")
    assert res.winrate_pct == 100.0

def test_metrics_scenario():
    # 10 trades, 6 wins of +2R, 4 losses of -1R -> WR=60%, PF=3.0, expectancy=+0.8R
    trades = []
    base_time = datetime(2024, 1, 1, tzinfo=timezone.utc)
    for i in range(6):
        trades.append(TradeRecord(
            symbol="BTC/USDT", direction="LONG", entry_time=base_time + timedelta(days=i),
            entry_price=100.0, entry_reason="SIGNAL", sl=95.0,
            tp1=110.0, tp2=120.0, tp3=130.0, tp4=140.0,
            exit_time=base_time + timedelta(days=i, hours=1), exit_price=110.0, exit_reason="TP1",
            pnl_pct=2.0, pnl_usd=200.0, r_multiple=2.0, confluence_score=15.0,
            holding_hours=1.0, position_size_usd=10000.0
        ))
    for i in range(4):
        trades.append(TradeRecord(
            symbol="BTC/USDT", direction="LONG", entry_time=base_time + timedelta(days=i+6),
            entry_price=100.0, entry_reason="SIGNAL", sl=95.0,
            tp1=110.0, tp2=120.0, tp3=130.0, tp4=140.0,
            exit_time=base_time + timedelta(days=i+6, hours=1), exit_price=95.0, exit_reason="SL",
            pnl_pct=-1.0, pnl_usd=-100.0, r_multiple=-1.0, confluence_score=15.0,
            holding_hours=1.0, position_size_usd=10000.0
        ))
    
    equity_curve = [(base_time, 10000.0)]
    current_equity = 10000.0
    for i, t in enumerate(trades):
        current_equity += t.pnl_usd
        equity_curve.append((t.exit_time, current_equity))
        
    res = compute_metrics(trades, equity_curve, 10000.0)
    assert res.total_trades == 10
    assert res.wins == 6
    assert res.losses == 4
    assert res.winrate_pct == 60.0
    assert res.profit_factor == (6*200) / (4*100) # 3.0
    assert pytest.approx(res.expectancy_r) == (6*2.0 + 4*-1.0) / 10 # 0.8
    assert res.composite_score > 0
