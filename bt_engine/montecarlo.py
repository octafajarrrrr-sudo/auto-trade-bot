import random
import numpy as np
from dataclasses import dataclass
from typing import List, Dict, Optional
from bt_engine.simulator import TradeRecord

@dataclass
class MCResult:
    percentiles: Dict[str, Dict[int, float]]
    confidence_profitable: float
    confidence_dd_within_15pct: float

def monte_carlo_bootstrap(trades: List[TradeRecord], n_shuffles: int = 1000, seed: int = None) -> MCResult:
    if not trades:
        return MCResult(
            percentiles={
                "final_equity": {5: 0, 25: 0, 50: 0, 75: 0, 95: 0},
                "max_drawdown": {5: 0, 25: 0, 50: 0, 75: 0, 95: 0},
                "win_streak": {5: 0, 25: 0, 50: 0, 75: 0, 95: 0},
                "lose_streak": {5: 0, 25: 0, 50: 0, 75: 0, 95: 0}
            },
            confidence_profitable=0.0,
            confidence_dd_within_15pct=0.0
        )

    if seed is not None:
        random.seed(seed)
        np.random.seed(seed)

    initial_equity = 10000.0 # Standard initial equity
    pnls = [t.pnl_usd for t in trades]
    
    results = {
        "final_equity": [],
        "max_drawdown": [],
        "win_streak": [],
        "lose_streak": []
    }

    for _ in range(n_shuffles):
        shuffled_pnls = pnls.copy()
        random.shuffle(shuffled_pnls)
        
        equity = initial_equity
        equity_curve = [initial_equity]
        max_dd = 0.0
        peak = initial_equity
        
        win_streak = 0
        max_win_streak = 0
        lose_streak = 0
        max_lose_streak = 0
        
        for pnl in shuffled_pnls:
            equity += pnl
            equity_curve.append(equity)
            
            if equity > peak:
                peak = equity
            dd = (peak - equity) / peak
            if dd > max_dd:
                max_dd = dd
                
            if pnl > 0:
                win_streak += 1
                max_win_streak = max(max_win_streak, win_streak)
                lose_streak = 0
            else:
                lose_streak += 1
                max_lose_streak = max(max_lose_streak, lose_streak)
                win_streak = 0
        
        results["final_equity"].append(equity)
        results["max_drawdown"].append(max_dd * 100) # Percentage
        results["win_streak"].append(float(max_win_streak))
        results["lose_streak"].append(float(max_lose_streak))

    # Compute percentiles
    percentile_keys = [5, 25, 50, 75, 95]
    final_percentiles = {}
    for key in results:
        vals = sorted(results[key])
        final_percentiles[key] = {p: np.percentile(vals, p) for p in percentile_keys}

    confidence_profitable = (sum(1 for e in results["final_equity"] if e > initial_equity) / n_shuffles) * 100
    confidence_dd_within_15pct = (sum(1 for d in results["max_drawdown"] if d < 15.0) / n_shuffles) * 100

    return MCResult(
        percentiles=final_percentiles,
        confidence_profitable=confidence_profitable,
        confidence_dd_within_15pct=confidence_dd_within_15pct
    )
