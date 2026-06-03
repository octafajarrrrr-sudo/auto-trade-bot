import logging
import asyncio
import pandas as pd
import numpy as np
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import List, Dict, Optional, Tuple
from bt_engine.grid import BacktestParams
from bt_engine.replay import replay_symbol
from bt_engine.simulator import simulate
from bt_engine.metrics import compute_metrics, MetricsResult

logger = logging.getLogger(__name__)

@dataclass
class WFOWindow:
    start_date: datetime
    end_date_is: datetime
    end_date_oos: datetime
    is_metrics: MetricsResult
    oos_metrics: MetricsResult
    best_params: BacktestParams

@dataclass
class WFOResult:
    windows: List[WFOWindow]
    avg_oos_winrate: float
    avg_oos_pf: float
    avg_oos_composite: float
    degradation_flag: bool
    stability_score: float

async def run_single_backtest(symbol_data: Dict[str, pd.DataFrame], params: BacktestParams) -> Tuple[MetricsResult, List[any]]:
    """Helper to run a full backtest for a single config and symbol."""
    # Assuming symbol_data is a dict of TFs for ONE symbol
    symbol = "UNKNOWN" # We don't have the symbol name here easily, but simulator needs it
    # Actually, symbol_data is Dict[str, pd.DataFrame] which are TFs.
    # The simulator expects all_data: Dict[str, Dict[str, pd.DataFrame]]
    
    # We'll just use a dummy symbol name for the simulator
    dummy_symbol = "WFO_SYM"
    all_data = {dummy_symbol: symbol_data}
    
    signals = await replay_symbol(dummy_symbol, symbol_data, params)
    trades, equity_curve = simulate(signals, all_data, params)
    metrics = compute_metrics(trades, equity_curve, 10000.0)
    return metrics, trades

async def walk_forward_test(symbol_data: Dict[str, pd.DataFrame], param_set: List[BacktestParams], total_period_days: int) -> WFOResult:
    # Use 15m as base timeline for dates
    timeline_tf = "15m" if "15m" in symbol_data else "1h"
    df = symbol_data[timeline_tf]
    start_time = df.index[0]
    end_time = df.index[-1]
    
    is_days = 180
    oos_days = 60
    step_days = 30
    
    windows = []
    current_start = start_time
    
    while True:
        is_end = current_start + timedelta(days=is_days)
        oos_end = is_end + timedelta(days=oos_days)
        
        if oos_end > end_time:
            break
            
        # Slice data for IS and OOS
        is_data = {tf: df.loc[current_start:is_end] for tf, df in symbol_data.items()}
        oos_data = {tf: df.loc[is_end:oos_end] for tf, df in symbol_data.items()}
        
        # Optimize on IS
        best_params = None
        best_score = -float("inf")
        best_is_metrics = None
        
        for params in param_set:
            metrics, _ = await run_single_backtest(is_data, params)
            if metrics.composite_score > best_score:
                best_score = metrics.composite_score
                best_params = params
                best_is_metrics = metrics
        
        if best_params:
            # Evaluate on OOS
            oos_metrics, _ = await run_single_backtest(oos_data, best_params)
            
            windows.append(WFOWindow(
                start_date=current_start,
                end_date_is=is_end,
                end_date_oos=oos_end,
                is_metrics=best_is_metrics,
                oos_metrics=oos_metrics,
                best_params=best_params
            ))
            
        current_start += timedelta(days=step_days)

    if not windows:
        return WFOResult([], 0.0, 0.0, 0.0, False, 0.0)

    avg_is_winrate = np.mean([w.is_metrics.winrate_pct for w in windows])
    avg_is_pf = np.mean([w.is_metrics.profit_factor for w in windows if w.is_metrics.profit_factor != float("inf")])
    
    avg_oos_winrate = np.mean([w.oos_metrics.winrate_pct for w in windows])
    avg_oos_pf = np.mean([w.oos_metrics.profit_factor for w in windows if w.oos_metrics.profit_factor != float("inf")])
    avg_oos_composite = np.mean([w.oos_metrics.composite_score for w in windows])
    
    # Degradation flag: avg_oos_winrate < avg_is_winrate * 0.7 OR avg_oos_pf < avg_is_pf * 0.6
    degradation_flag = (avg_oos_winrate < avg_is_winrate * 0.7) or (avg_oos_pf < avg_is_pf * 0.6)
    
    # Stability score: standard deviation of OOS composite across windows
    stability_score = np.std([w.oos_metrics.composite_score for w in windows])
    
    return WFOResult(
        windows=windows,
        avg_oos_winrate=avg_oos_winrate,
        avg_oos_pf=avg_oos_pf,
        avg_oos_composite=avg_oos_composite,
        degradation_flag=degradation_flag,
        stability_score=stability_score
    )
