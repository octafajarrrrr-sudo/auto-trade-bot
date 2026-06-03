import numpy as np
import pandas as pd
from dataclasses import dataclass
from typing import List, Optional, Tuple
from datetime import datetime, timedelta
from bt_engine.simulator import TradeRecord, EquityCurve

@dataclass
class MetricsResult:
    total_trades: int
    wins: int
    losses: int
    winrate_pct: float
    profit_factor: float
    sharpe_ratio: float
    sortino_ratio: float
    max_drawdown_pct: float
    max_dd_duration_days: float
    expectancy_r: float
    avg_holding_hours: float
    median_r: float
    best_r: float
    worst_r: float
    avg_win_r: float
    avg_loss_r: float
    composite_score: float

def compute_metrics(trades: List[TradeRecord], equity_curve: EquityCurve, initial_equity: float) -> MetricsResult:
    if not trades or not equity_curve:
        return MetricsResult(
            total_trades=0, wins=0, losses=0, winrate_pct=0.0, profit_factor=0.0,
            sharpe_ratio=0.0, sortino_ratio=0.0, max_drawdown_pct=0.0,
            max_dd_duration_days=0.0, expectancy_r=0.0, avg_holding_hours=0.0,
            median_r=0.0, best_r=0.0, worst_r=0.0, avg_win_r=0.0, avg_loss_r=0.0,
            composite_score=0.0
        )

    # Trade-based metrics
    total_trades = len(trades)
    wins_list = [t for t in trades if t.pnl_usd > 0]
    losses_list = [t for t in trades if t.pnl_usd <= 0]
    wins = len(wins_list)
    losses = len(losses_list)
    winrate_pct = (wins / total_trades) * 100 if total_trades > 0 else 0.0

    gross_profit = sum(t.pnl_usd for t in wins_list)
    gross_loss = abs(sum(t.pnl_usd for t in losses_list))
    
    if gross_loss == 0:
        profit_factor = float("inf") if gross_profit > 0 else 1.0
    else:
        profit_factor = gross_profit / gross_loss

    r_multiples = [t.r_multiple for t in trades]
    expectancy_r = np.mean(r_multiples) if r_multiples else 0.0
    median_r = np.median(r_multiples) if r_multiples else 0.0
    best_r = max(r_multiples) if r_multiples else 0.0
    worst_r = min(r_multiples) if r_multiples else 0.0
    
    avg_win_r = np.mean([t.r_multiple for t in wins_list]) if wins_list else 0.0
    avg_loss_r = np.mean([t.r_multiple for t in losses_list]) if losses_list else 0.0
    avg_holding_hours = np.mean([t.holding_hours for t in trades]) if trades else 0.0

    # Equity-based metrics
    timestamps, equity_values = zip(*equity_curve)
    df_equity = pd.DataFrame({"equity": equity_values}, index=timestamps)
    
    # Daily returns for Sharpe/Sortino
    df_daily = df_equity.resample("D").last().ffill()
    returns = df_daily["equity"].pct_change().dropna()
    
    if len(returns) > 1:
        # Annualized Sharpe (assuming daily data, 365 days)
        std = returns.std()
        sharpe_ratio = (returns.mean() / std) * np.sqrt(365) if std > 0 else 0.0
        
        # Annualized Sortino (downside-only)
        downside_returns = returns[returns < 0]
        downside_std = downside_returns.std()
        sortino_ratio = (returns.mean() / downside_std) * np.sqrt(365) if downside_std > 0 else 0.0
    else:
        sharpe_ratio = 0.0
        sortino_ratio = 0.0

    # Max Drawdown
    rolling_max = df_equity["equity"].cummax()
    drawdown = (df_equity["equity"] - rolling_max) / rolling_max
    max_drawdown_pct = abs(drawdown.min()) * 100

    # Max DD Duration
    is_underwater = drawdown < 0
    dd_duration = []
    current_duration = 0
    # Simplified duration calculation: count consecutive underwater periods
    # For more accuracy, we could use timestamps
    # Let's do it properly with timestamps
    peak_time = df_equity.index[0]
    max_duration = timedelta(0)
    for t, dd in drawdown.items():
        if dd >= 0:
            peak_time = t
        else:
            duration = t - peak_time
            if duration > max_duration:
                max_duration = duration
    max_dd_duration_days = max_duration.total_seconds() / 86400

    # Composite Score
    # composite = (PF * 0.30) + (Sharpe * 0.25) + (Expectancy * 0.20) + ((1 - DD/0.20) * 0.15) + (min(trades/100, 1) * 0.10)
    pf_capped = min(profit_factor, 5.0) if profit_factor != float("inf") else 5.0
    sharpe_score = max(0, sharpe_ratio) # Don't penalize too much for negative Sharpe in composite? 
    # Actually ticket doesn't say capped, but let's be sensible.
    
    dd_score = max(0, 1 - (max_drawdown_pct / 100.0) / 0.20)
    
    composite_score = (
        (pf_capped * 0.30) + 
        (sharpe_ratio * 0.25) + 
        (expectancy_r * 0.20) + 
        (dd_score * 0.15) + 
        (min(total_trades / 100.0, 1.0) * 0.10)
    )

    return MetricsResult(
        total_trades=total_trades,
        wins=wins,
        losses=losses,
        winrate_pct=winrate_pct,
        profit_factor=profit_factor,
        sharpe_ratio=sharpe_ratio,
        sortino_ratio=sortino_ratio,
        max_drawdown_pct=max_drawdown_pct,
        max_dd_duration_days=max_dd_duration_days,
        expectancy_r=expectancy_r,
        avg_holding_hours=avg_holding_hours,
        median_r=median_r,
        best_r=best_r,
        worst_r=worst_r,
        avg_win_r=avg_win_r,
        avg_loss_r=avg_loss_r,
        composite_score=composite_score
    )
