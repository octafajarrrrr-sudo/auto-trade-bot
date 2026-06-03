import os
import json
import csv
import base64
import io
import pandas as pd
import matplotlib.pyplot as plt
import seaborn as sns
from pathlib import Path
from dataclasses import dataclass, asdict
from typing import List, Dict, Any, Optional
from datetime import datetime
from bt_engine.grid import BacktestParams
from bt_engine.metrics import MetricsResult
from bt_engine.walkforward import WFOResult
from bt_engine.montecarlo import MCResult
from bt_engine.simulator import TradeRecord, EquityCurve

@dataclass
class RunResults:
    per_config_metrics: Dict[str, MetricsResult] # hash -> metrics
    per_config_trades: Dict[str, List[TradeRecord]] # hash -> trades (top 10)
    per_config_equity: Dict[str, EquityCurve] # hash -> equity (top 5)
    per_config_params: Dict[str, BacktestParams] # hash -> params
    top_n_hashes: List[str]
    walk_forward: Dict[str, WFOResult] # hash -> WFOResult (top 10)
    monte_carlo: Dict[str, MCResult] # hash -> MCResult (top 3)
    metadata: Dict[str, Any]

def generate_report(run_results: RunResults, output_dir: Path) -> Path:
    if not output_dir.exists():
        output_dir.mkdir(parents=True)

    # 1. summary.json
    summary_data = []
    for h in run_results.top_n_hashes:
        summary_data.append({
            "hash": h,
            "params": run_results.per_config_params[h].to_dict(),
            "metrics": asdict(run_results.per_config_metrics[h])
        })
    with open(output_dir / "summary.json", "w") as f:
        json.dump(summary_data, f, indent=4)

    # 2. leaderboard.csv
    with open(output_dir / "leaderboard.csv", "w", newline="") as f:
        writer = csv.writer(f)
        # Header
        sample_metrics = asdict(run_results.per_config_metrics[run_results.top_n_hashes[0]])
        header = ["rank", "hash"] + list(sample_metrics.keys())
        writer.writerow(header)
        for i, h in enumerate(run_results.per_config_metrics.keys()): # All configs
            metrics = asdict(run_results.per_config_metrics[h])
            row = [i+1, h] + [metrics[k] for k in sample_metrics.keys()]
            writer.writerow(row)

    # 3. walkforward.json
    wfo_data = {h: asdict(res) for h, res in run_results.walk_forward.items()}
    with open(output_dir / "walkforward.json", "w") as f:
        json.dump(wfo_data, f, indent=4, default=str)

    # 4. montecarlo.json
    mc_data = {h: asdict(res) for h, res in run_results.monte_carlo.items()}
    with open(output_dir / "montecarlo.json", "w") as f:
        json.dump(mc_data, f, indent=4)

    # 5. trades_{hash}.csv (top 10)
    for h in run_results.top_n_hashes[:10]:
        trades = run_results.per_config_trades.get(h, [])
        if not trades: continue
        with open(output_dir / f"trades_{h}.csv", "w", newline="") as f:
            if trades:
                writer = csv.DictWriter(f, fieldnames=asdict(trades[0]).keys())
                writer.writeheader()
                for t in trades:
                    writer.writerow(asdict(t))

    # 6. equity_{hash}.png (top 5)
    for h in run_results.top_n_hashes[:5]:
        _generate_equity_chart(h, run_results, output_dir)

    # 7. sensitivity_heatmap.png
    _generate_sensitivity_heatmap(run_results, output_dir)

    # 8. index.html
    _generate_index_html(run_results, output_dir)

    return output_dir / "index.html"

def _generate_equity_chart(h: str, run_results: RunResults, output_dir: Path):
    equity_curve = run_results.per_config_equity.get(h, [])
    trades = run_results.per_config_trades.get(h, [])
    if not equity_curve: return

    times, values = zip(*equity_curve)
    df_equity = pd.DataFrame({"equity": values}, index=times)
    
    fig, axes = plt.subplots(2, 2, figsize=(15, 10))
    fig.suptitle(f"Backtest Results for Config {h}", fontsize=16)

    # 1. Equity Curve
    axes[0, 0].plot(df_equity.index, df_equity["equity"], label="Equity")
    axes[0, 0].set_title("Equity Curve")
    axes[0, 0].grid(True)
    axes[0, 0].legend()

    # 2. Drawdown
    rolling_max = df_equity["equity"].cummax()
    drawdown = (df_equity["equity"] - rolling_max) / rolling_max * 100
    axes[0, 1].fill_between(df_equity.index, drawdown, 0, color="red", alpha=0.3)
    axes[0, 1].set_title("Drawdown (%)")
    axes[0, 1].grid(True)

    # 3. Monthly Returns
    df_monthly = df_equity["equity"].resample("ME").last().pct_change() * 100
    df_monthly.index = df_monthly.index.strftime("%Y-%m")
    df_monthly.plot(kind="bar", ax=axes[1, 0], color="skyblue")
    axes[1, 0].set_title("Monthly Returns (%)")
    axes[1, 0].grid(axis="y")

    # 4. R-Multiple Distribution
    r_multiples = [t.r_multiple for t in trades]
    if r_multiples:
        axes[1, 1].hist(r_multiples, bins=20, color="green", alpha=0.6)
        axes[1, 1].axvline(x=0, color="black", linestyle="--")
        axes[1, 1].set_title("Trade R-Multiple Distribution")
        axes[1, 1].set_xlabel("R-Multiple")
    
    plt.tight_layout(rect=[0, 0.03, 1, 0.95])
    plt.savefig(output_dir / f"equity_{h}.png")
    plt.close()

def _generate_sensitivity_heatmap(run_results: RunResults, output_dir: Path):
    data = []
    param_keys = ["min_score", "max_sl_pct", "min_rr", "tp_partial", "trailing_atr_mult", "regime_filter"]
    
    for h, metrics in run_results.per_config_metrics.items():
        params = run_results.per_config_params[h]
        row = {k: getattr(params, k) for k in param_keys}
        row["composite_score"] = metrics.composite_score
        data.append(row)
        
    df = pd.DataFrame(data)
    if df.empty: return

    # We want a heatmap of Param vs Value vs Avg Score
    # This is tricky for multiple params. 
    # Let's do a series of small heatmaps or a melt/pivot.
    melted = df.melt(id_vars=["composite_score"], value_vars=param_keys)
    pivot = melted.groupby(["variable", "value"])["composite_score"].mean().unstack()
    
    plt.figure(figsize=(12, 8))
    sns.heatmap(pivot, annot=True, cmap="YlGnBu", fmt=".2f")
    plt.title("Parameter Sensitivity (Avg Composite Score)")
    plt.tight_layout()
    plt.savefig(output_dir / "sensitivity_heatmap.png")
    plt.close()

def _generate_index_html(run_results: RunResults, output_dir: Path):
    # Base64 encode images for embedding
    encoded_images = {}
    for h in run_results.top_n_hashes[:5]:
        img_path = output_dir / f"equity_{h}.png"
        if img_path.exists():
            with open(img_path, "rb") as f:
                encoded_images[h] = base64.b64encode(f.read()).decode()
    
    heatmap_path = output_dir / "sensitivity_heatmap.png"
    encoded_heatmap = ""
    if heatmap_path.exists():
        with open(heatmap_path, "rb") as f:
            encoded_heatmap = base64.b64encode(f.read()).decode()

    # Leaderboard Table Rows
    rows_html = ""
    for i, h in enumerate(run_results.top_n_hashes):
        m = run_results.per_config_metrics[h]
        rows_html += f"""
        <tr>
            <td>{i+1}</td>
            <td>{h}</td>
            <td>{m.composite_score:.2f}</td>
            <td>{m.profit_factor:.2f}</td>
            <td>{m.winrate_pct:.1f}%</td>
            <td>{m.expectancy_r:.2f}R</td>
            <td>{m.max_drawdown_pct:.1f}%</td>
            <td>{m.total_trades}</td>
        </tr>
        """

    # Equity Curves Section
    equity_html = ""
    for h in run_results.top_n_hashes[:5]:
        if h in encoded_images:
            equity_html += f"""
            <div class="chart-container">
                <h3>Config {h}</h3>
                <img src="data:image/png;base64,{encoded_images[h]}" style="width:100%">
            </div>
            """

    # WFO Summary
    wfo_html = ""
    for h in run_results.top_n_hashes[:3]: # Just top 3 for WFO display
        if h in run_results.walk_forward:
            w = run_results.walk_forward[h]
            wfo_html += f"""
            <div class="wfo-container">
                <h3>Walk-Forward: {h}</h3>
                <p>Avg OOS Composite: {w.avg_oos_composite:.2f} | Stability: {w.stability_score:.2f}</p>
                <p>Degradation Flag: <span style="color: {'red' if w.degradation_flag else 'green'}">{w.degradation_flag}</span></p>
                <table border="1">
                    <tr><th>Window</th><th>IS Composite</th><th>OOS Composite</th></tr>
            """
            for i, win in enumerate(w.windows):
                wfo_html += f"<tr><td>{i+1}</td><td>{win.is_metrics.composite_score:.2f}</td><td>{win.oos_metrics.composite_score:.2f}</td></tr>"
            wfo_html += "</table></div>"

    html_content = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <title>Backtest Report - {run_results.metadata.get('date', '')}</title>
        <style>
            body {{ font-family: sans-serif; margin: 20px; background: #f4f4f4; }}
            .container {{ background: white; padding: 20px; border-radius: 8px; box-shadow: 0 2px 5px rgba(0,0,0,0.1); }}
            h1, h2 {{ color: #333; }}
            table {{ border-collapse: collapse; width: 100%; margin-bottom: 20px; }}
            th, td {{ padding: 10px; border: 1px solid #ddd; text-align: left; }}
            th {{ background: #f8f8f8; cursor: pointer; }}
            .chart-container {{ margin-bottom: 40px; }}
            .wfo-container {{ margin-bottom: 20px; }}
        </style>
    </head>
    <body>
        <div class="container">
            <h1>Backtest Orchestration Report</h1>
            <p><strong>Run Date:</strong> {run_results.metadata.get('date', '')}</p>
            <p><strong>Scope:</strong> {run_results.metadata.get('scope', '')}</p>
            <p><strong>Symbols:</strong> {', '.join(run_results.metadata.get('symbols', []))}</p>

            <h2>Leaderboard</h2>
            <table id="leaderboard">
                <thead>
                    <tr>
                        <th>Rank</th><th>Hash</th><th>Composite</th><th>PF</th><th>WR%</th><th>Exp</th><th>Max DD</th><th>Trades</th>
                    </tr>
                </thead>
                <tbody>
                    {rows_html}
                </tbody>
            </table>

            <h2>Sensitivity Heatmap</h2>
            <img src="data:image/png;base64,{encoded_heatmap}" style="width:100%">

            <h2>Top 5 Equity Curves</h2>
            {equity_html}

            <h2>Walk-Forward Analysis (Top 3)</h2>
            {wfo_html}
        </div>

        <script>
            // Basic sortable table (Vanilla JS)
            document.querySelectorAll('th').forEach(th => th.addEventListener('click', (() => {{
                const table = th.closest('table');
                Array.from(table.querySelectorAll('tr:nth-child(n+2)'))
                    .sort(comparer(Array.from(th.parentNode.children).indexOf(th), this.asc = !this.asc))
                    .forEach(tr => table.appendChild(tr));
            }})));
            const getCellValue = (tr, idx) => tr.children[idx].innerText || tr.children[idx].textContent;
            const comparer = (idx, asc) => (a, b) => ((v1, v2) => 
                v1 !== '' && v2 !== '' && !isNaN(v1) && !isNaN(v2) ? v1 - v2 : v1.toString().localeCompare(v2)
                )(getCellValue(asc ? a : b, idx), getCellValue(asc ? b : a, idx));
        </script>
    </body>
    </html>
    """
    with open(output_dir / "index.html", "w") as f:
        f.write(html_content)
