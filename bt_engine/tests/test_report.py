import pytest
import shutil
from pathlib import Path
from datetime import datetime
from bt_engine.report import RunResults, generate_report
from bt_engine.metrics import MetricsResult
from bt_engine.grid import BacktestParams

def test_generate_report(tmp_path):
    h = "abc12345"
    metrics = MetricsResult(
        total_trades=10, wins=6, losses=4, winrate_pct=60.0,
        profit_factor=3.0, sharpe_ratio=2.0, sortino_ratio=2.5,
        max_drawdown_pct=5.0, max_dd_duration_days=2.0, expectancy_r=0.8,
        avg_holding_hours=1.0, median_r=0.5, best_r=2.0, worst_r=-1.0,
        avg_win_r=2.0, avg_loss_r=-1.0, composite_score=2.0
    )
    params = BacktestParams(min_score=12)
    
    run_results = RunResults(
        per_config_metrics={h: metrics},
        per_config_trades={h: []},
        per_config_equity={h: [(datetime.now(), 10000.0), (datetime.now(), 10100.0)]},
        per_config_params={h: params},
        top_n_hashes=[h],
        walk_forward={},
        monte_carlo={},
        metadata={"date": "2024-01-01", "scope": "quick", "symbols": ["BTC"]}
    )
    
    report_dir = tmp_path / "reports"
    index_path = generate_report(run_results, report_dir)
    
    assert index_path.exists()
    assert (report_dir / "summary.json").exists()
    assert (report_dir / "leaderboard.csv").exists()
    assert (report_dir / "sensitivity_heatmap.png").exists()
    assert (report_dir / f"equity_{h}.png").exists()
