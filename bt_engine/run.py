import argparse
import asyncio
import logging
import multiprocessing
import os
import random
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Dict, Any, Tuple
import numpy as np
import pandas as pd
from tqdm import tqdm

from bt_engine.data_loader import bulk_load
from bt_engine.grid import BacktestParams, default_grid, quick_grid
from bt_engine.replay import replay_symbol
from bt_engine.simulator import simulate
from bt_engine.metrics import compute_metrics, MetricsResult
from bt_engine.walkforward import walk_forward_test
from bt_engine.montecarlo import monte_carlo_bootstrap
from bt_engine.report import RunResults, generate_report

# Configure logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

def worker_init():
    # Set seeds in each worker process
    # Seed will be set properly in worker_task
    pass

def worker_task(task: Tuple[BacktestParams, Dict[str, Dict[str, pd.DataFrame]]]) -> Tuple[str, Dict[str, Tuple[MetricsResult, List[Any], List[Any]]]]:
    params, all_symbol_data = task
    param_hash = params.param_hash()
    
    results = {}
    for symbol, symbol_data in all_symbol_data.items():
        # Run async replay in a sync worker
        signals = asyncio.run(replay_symbol(symbol, symbol_data, params))
        trades, equity_curve = simulate(signals, {symbol: symbol_data}, params)
        metrics = compute_metrics(trades, equity_curve, 10000.0)
        results[symbol] = (metrics, trades, equity_curve)
        
    return param_hash, results

async def main_async():
    parser = argparse.ArgumentParser(description="Backtest Orchestration CLI")
    parser.add_argument("--scope", type=str, choices=["quick", "standard", "exhaustive"], default="quick")
    parser.add_argument("--symbols", type=str, default="BTC/USDT,ETH/USDT,SOL/USDT")
    parser.add_argument("--period", type=str, help="YYYY-MM-DD:YYYY-MM-DD or 'last_30d'", default="last_30d")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--output", type=str, default="bt_engine/reports/")
    parser.add_argument("--seed", type=int, default=42)
    
    args = parser.parse_args()
    
    # 1. Setup
    random.seed(args.seed)
    np.random.seed(args.seed)
    
    symbols = [s.strip() for s in args.symbols.split(",")]
    
    if args.period == "last_30d":
        end_date = datetime.now(timezone.utc)
        start_date = end_date - timedelta(days=30)
    else:
        try:
            start_str, end_str = args.period.split(":")
            start_date = datetime.strptime(start_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            end_date = datetime.strptime(end_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        except Exception:
            logger.error("Invalid period format. Use YYYY-MM-DD:YYYY-MM-DD")
            return

    logger.info(f"Starting backtest orchestration: scope={args.scope}, symbols={symbols}, period={start_date.date()} to {end_date.date()}")

    # 2. Load Data
    all_symbol_data = await bulk_load(symbols, (start_date, end_date))
    
    # 3. Generate Grid
    if args.scope == "quick":
        grid = quick_grid(n=100, seed=args.seed)
    elif args.scope == "standard":
        grid = default_grid()[:500]
    else: # exhaustive
        grid = default_grid()
        
    logger.info(f"Generated grid with {len(grid)} configurations.")

    # 4. Parallel Simulation
    tasks = [(params, all_symbol_data) for params in grid]
    
    results_map = {} # hash -> symbol -> (metrics, trades, equity)
    
    logger.info(f"Running simulations with {args.workers} workers...")
    with multiprocessing.Pool(processes=args.workers, initializer=worker_init) as pool:
        # Use imap_unordered for progress bar
        for param_hash, results in tqdm(pool.imap_unordered(worker_task, tasks), total=len(tasks)):
            results_map[param_hash] = results

    # 5. Aggregate metrics across symbols
    # We'll use a weighted average by trade count or simple average
    agg_metrics = {}
    for h, symbol_res in results_map.items():
        # Combine trades from all symbols
        all_trades = []
        all_equity = [] # We can't easily combine equity curves without alignment
        # Simple aggregation for now
        total_trades = sum(r[0].total_trades for r in symbol_res.values())
        if total_trades == 0:
            # Create a zeroed MetricsResult
            agg_metrics[h] = MetricsResult(0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0)
            continue
            
        avg_wr = sum(r[0].winrate_pct * r[0].total_trades for r in symbol_res.values()) / total_trades
        avg_pf = sum(r[0].profit_factor * r[0].total_trades for r in symbol_res.values() if r[0].profit_factor != float("inf")) / total_trades # Simplified
        avg_comp = sum(r[0].composite_score * r[0].total_trades for r in symbol_res.values()) / total_trades
        
        # We need a proper MetricsResult for ranking. Let's just create a dummy one with key fields.
        agg_metrics[h] = MetricsResult(
            total_trades=total_trades,
            wins=sum(r[0].wins for r in symbol_res.values()),
            losses=sum(r[0].losses for r in symbol_res.values()),
            winrate_pct=avg_wr,
            profit_factor=avg_pf,
            sharpe_ratio=sum(r[0].sharpe_ratio for r in symbol_res.values()) / len(symbols),
            sortino_ratio=sum(r[0].sortino_ratio for r in symbol_res.values()) / len(symbols),
            max_drawdown_pct=max(r[0].max_drawdown_pct for r in symbol_res.values()),
            max_dd_duration_days=max(r[0].max_dd_duration_days for r in symbol_res.values()),
            expectancy_r=sum(r[0].expectancy_r * r[0].total_trades for r in symbol_res.values()) / total_trades,
            avg_holding_hours=sum(r[0].avg_holding_hours * r[0].total_trades for r in symbol_res.values()) / total_trades,
            median_r=0, best_r=0, worst_r=0, avg_win_r=0, avg_loss_r=0, # Not essential for ranking
            composite_score=avg_comp
        )

    # 6. Rank Configs
    sorted_hashes = sorted(agg_metrics.keys(), key=lambda h: agg_metrics[h].composite_score, reverse=True)
    top_10 = sorted_hashes[:10]
    
    # 7. Walk-Forward (top 10)
    logger.info("Running Walk-Forward tests on top 10 configs...")
    wfo_results = {}
    total_days = (end_date - start_date).days
    for h in top_10:
        # Run on the first symbol as a representative
        representative_symbol = symbols[0]
        wfo_results[h] = await walk_forward_test(all_symbol_data[representative_symbol], [grid[sorted_hashes.index(h)]], total_days)

    # 8. Monte Carlo (top 3)
    logger.info("Running Monte Carlo bootstrap on top 3 configs...")
    mc_results = {}
    for h in sorted_hashes[:3]:
        # Combine trades from all symbols for MC
        all_trades = []
        for symbol in symbols:
            all_trades.extend(results_map[h][symbol][1])
        mc_results[h] = monte_carlo_bootstrap(all_trades, n_shuffles=1000, seed=args.seed)

    # 9. Generate Report
    run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_path = Path(args.output) / f"run_{run_id}"
    
    # Prepare data for report
    per_config_trades = {h: results_map[h][symbols[0]][1] for h in top_10} # Trades for first symbol
    per_config_equity = {h: results_map[h][symbols[0]][2] for h in sorted_hashes[:5]}
    per_config_params = {h: params for h, params in zip([p.param_hash() for p in grid], grid)}
    
    run_results = RunResults(
        per_config_metrics=agg_metrics,
        per_config_trades=per_config_trades,
        per_config_equity=per_config_equity,
        per_config_params=per_config_params,
        top_n_hashes=sorted_hashes[:50], # Include top 50 in leaderboard
        walk_forward=wfo_results,
        monte_carlo=mc_results,
        metadata={
            "date": run_id,
            "scope": args.scope,
            "symbols": symbols,
            "period": args.period
        }
    )
    
    report_path = generate_report(run_results, output_path)
    
    # 10. Summary Print
    print("\n" + "="*50)
    print("BACKTEST RESULTS SUMMARY")
    print("="*50)
    print(f"{'Rank':<5} {'Hash':<10} {'Composite':<10} {'PF':<8} {'WR%':<8} {'Trades':<8}")
    for i, h in enumerate(sorted_hashes[:5]):
        m = agg_metrics[h]
        print(f"{i+1:<5} {h:<10} {m.composite_score:<10.2f} {m.profit_factor:<8.2f} {m.winrate_pct:<8.1f} {m.total_trades:<8}")
    print("="*50)
    print(f"Report generated: {report_path}")

def main():
    asyncio.run(main_async())

if __name__ == "__main__":
    main()
