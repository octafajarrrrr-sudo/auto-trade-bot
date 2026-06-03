import hashlib
import json
import random
from dataclasses import dataclass, asdict, field
from typing import List, Dict, Any, Optional
import itertools

@dataclass(frozen=True)
class BacktestParams:
    min_score: int = 12
    max_sl_pct: float = 0.05
    min_rr: float = 1.5
    tp_partial: str = "50_50" # "50_50", "30_30_30_10", "100_TP1"
    trailing_atr_mult: float = 2.0
    regime_filter: bool = True
    volatility_filter: bool = True
    session_filter: bool = False
    max_open_positions: int = 3
    max_positions_per_sector: int = 1
    correlation_threshold: float = 0.75
    portfolio_risk_cap_pct: float = 3.0
    
    # Fields from original replay.py that might still be needed
    mod_score: int = 8
    trade_mode: str = "paper"
    auto_trade_enabled: bool = True
    max_holding_hours: int = 48
    risk_per_trade_pct: float = 1.0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'BacktestParams':
        return cls(**data)

    def param_hash(self) -> str:
        """Returns a stable 8-character hex string for use in filenames."""
        # Use a sorted dict for consistent hashing
        d = self.to_dict()
        s = json.dumps(d, sort_keys=True)
        return hashlib.sha256(s.encode()).hexdigest()[:8]

def default_grid() -> List[BacktestParams]:
    """Returns about 2160 BacktestParams."""
    dimensions = {
        "min_score": [10, 11, 12, 13, 14, 15],
        "max_sl_pct": [0.015, 0.02, 0.025, 0.03, 0.035],
        "min_rr": [1.5, 2.0, 2.5, 3.0],
        "tp_partial": ["50_50", "30_30_30_10", "100_TP1"],
        "trailing_atr_mult": [1.0, 1.5, 2.0],
        "regime_filter": [True, False]
    }
    
    keys = list(dimensions.keys())
    values = list(dimensions.values())
    grid = []
    for combo in itertools.product(*values):
        params_dict = dict(zip(keys, combo))
        grid.append(BacktestParams(**params_dict))
    return grid

def quick_grid(n: int = 100, seed: int = 42) -> List[BacktestParams]:
    """Returns about 100 representative BacktestParams using random sampling (LHS simplified)."""
    random.seed(seed)
    
    dimensions = {
        "min_score": [10, 11, 12, 13, 14, 15],
        "max_sl_pct": [0.015, 0.02, 0.025, 0.03, 0.035],
        "min_rr": [1.5, 2.0, 2.5, 3.0],
        "tp_partial": ["50_50", "30_30_30_10", "100_TP1"],
        "trailing_atr_mult": [1.0, 1.5, 2.0],
        "regime_filter": [True, False]
    }
    
    # Try to use scipy for proper LHS if available
    try:
        from scipy.stats import qmc
        sampler = qmc.LatinHypercube(d=len(dimensions), seed=seed)
        sample = sampler.random(n=n)
        
        grid = []
        for row in sample:
            params_dict = {}
            for i, (key, vals) in enumerate(dimensions.items()):
                idx = int(row[i] * len(vals))
                params_dict[key] = vals[min(idx, len(vals)-1)]
            grid.append(BacktestParams(**params_dict))
        return grid
    except ImportError:
        # Fallback to random sampling if scipy is not installed
        all_possible = default_grid()
        if len(all_possible) <= n:
            return all_possible
        return random.sample(all_possible, n)

def custom_grid(dimensions: Dict[str, List[Any]]) -> List[BacktestParams]:
    """Returns user-defined cartesian product from supplied dimensions dict."""
    keys = list(dimensions.keys())
    values = list(dimensions.values())
    grid = []
    for combo in itertools.product(*values):
        params_dict = dict(zip(keys, combo))
        # Handle defaults for missing fields
        grid.append(BacktestParams(**params_dict))
    return grid
