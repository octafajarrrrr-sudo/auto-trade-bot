import pytest
from bt_engine.grid import BacktestParams, default_grid, quick_grid, custom_grid

def test_backtest_params_hash():
    p1 = BacktestParams(min_score=12, max_sl_pct=0.05)
    p2 = BacktestParams(min_score=12, max_sl_pct=0.05)
    p3 = BacktestParams(min_score=13, max_sl_pct=0.05)
    
    assert p1 == p2
    assert hash(p1) == hash(p2)
    assert p1.param_hash() == p2.param_hash()
    assert p1.param_hash() != p3.param_hash()
    assert len(p1.param_hash()) == 8

def test_to_from_dict():
    p1 = BacktestParams(min_score=15, tp_partial="100_TP1")
    d = p1.to_dict()
    p2 = BacktestParams.from_dict(d)
    assert p1 == p2

def test_default_grid():
    grid = default_grid()
    assert len(grid) >= 2000
    assert isinstance(grid[0], BacktestParams)
    # Check uniqueness
    hashes = [p.param_hash() for p in grid]
    assert len(set(hashes)) == len(grid)

def test_quick_grid():
    grid = quick_grid(n=100, seed=42)
    assert len(grid) == 100
    
    # Reproducibility
    grid2 = quick_grid(n=100, seed=42)
    assert grid == grid2

def test_custom_grid():
    dimensions = {
        "min_score": [10, 15],
        "max_sl_pct": [0.02, 0.04]
    }
    grid = custom_grid(dimensions)
    assert len(grid) == 4
    assert grid[0].min_score == 10
    assert grid[0].max_sl_pct == 0.02
