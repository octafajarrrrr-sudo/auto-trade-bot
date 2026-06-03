import os
import json
import subprocess
import logging
import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from dataclasses import dataclass
from typing import Optional
from core.notifications import send_telegram_async

logger = logging.getLogger(__name__)

@dataclass
class DriftReport:
    alert_triggered: bool
    wr_delta: float
    pf_delta: float
    dd_delta: float
    current_metrics: dict
    baseline_metrics: dict

def run_weekly_baseline_check() -> Optional[DriftReport]:
    """Function — run_weekly_baseline_check"""
    try:
        # Step 1: Run quick backtest
        output_base = Path("bt_engine/reports/drift_check")
        if not output_base.exists(): output_base.mkdir(parents=True)
        
        # Execute run.py
        cmd = [
            "python", "-m", "bt_engine.run",
            "--scope", "quick",
            "--period", "last_30d",
            "--output", str(output_base),
            "--workers", "4"
        ]
        logger.info(f"Running drift check backtest: {' '.join(cmd)}")
        subprocess.run(cmd, check=True, capture_output=True)

        # Step 2: Parse summary.json
        subdirs = sorted([d for d in output_base.iterdir() if d.is_dir()], key=os.path.getmtime, reverse=True)
        if not subdirs: return None
        
        latest_report = subdirs[0] / "summary.json"
        with open(latest_report, "r") as f:
            summary = json.load(f)
            
        if not summary: return None
        current = summary[0]["metrics"]

        # Step 3: Load baseline
        baseline_path = Path("bt_engine/baseline.json")
        if not baseline_path.exists(): return None
            
        with open(baseline_path, "r") as f:
            baseline_data = json.load(f)
            baseline = baseline_data["metrics"]

        # Step 4: Compare
        wr_delta = current["winrate_pct"] - baseline["winrate_pct"]
        pf_delta = current["profit_factor"] - baseline["profit_factor"]
        dd_delta = current["max_drawdown_pct"] - baseline["max_drawdown_pct"]

        # Step 5: Thresholds
        alert = False
        if wr_delta < -10: alert = True
        if pf_delta < -0.5: alert = True
        if dd_delta > 5: alert = True

        return DriftReport(
            alert_triggered=alert,
            wr_delta=round(wr_delta, 2),
            pf_delta=round(pf_delta, 2),
            dd_delta=round(dd_delta, 2),
            current_metrics=current,
            baseline_metrics=baseline
        )

    except Exception as e:
        logger.error(f"Error in run_weekly_baseline_check: {e}")
        return None

async def send_drift_alert(report: DriftReport):
    """Function — send_drift_alert"""
    def arrow(val, inv=False):
        if val == 0: return "➡️"
        if inv: return "🔼" if val > 0 else "🔽"
        return "🔼" if val > 0 else "🔽"

    msg = (
        f"🚨 <b>WEEKLY DRIFT ALERT</b> 🚨\n\n"
        f"<b>Baseline Metrics:</b>\n"
        f"WR: {report.baseline_metrics['winrate_pct']:.1f}% | PF: {report.baseline_metrics['profit_factor']:.2f} | DD: {report.baseline_metrics['max_drawdown_pct']:.1f}%\n\n"
        f"<b>Current (30d):</b>\n"
        f"WR: {report.current_metrics['winrate_pct']:.1f}% | PF: {report.current_metrics['profit_factor']:.2f} | DD: {report.current_metrics['max_drawdown_pct']:.1f}%\n\n"
        f"<b>Drift Detected:</b>\n"
        f"WR: {arrow(report.wr_delta)} {report.wr_delta:+.1f}% (thresh: 10%)\n"
        f"PF: {arrow(report.pf_delta)} {report.pf_delta:+.2f} (thresh: 0.5)\n"
        f"DD: {arrow(report.dd_delta, True)} {report.dd_delta:+.1f}% (thresh: 5%)\n\n"
        f"💡 <i>Suggested action: Re-run full backtest, re-tune settings.</i>\n"
        f"Command: /backtest_quick"
    )
    
    await send_telegram_async(msg)

async def weekly_drift_check_loop(app):
    """Loop: compute seconds until next Sunday 02:00 UTC."""
    from core.settings import get as cfg_get
    
    while True:
        if not cfg_get("weekly_drift_check_enabled"):
            await asyncio.sleep(3600)
            continue
            
        now = datetime.now(timezone.utc)
        days_ahead = 6 - now.weekday()
        if days_ahead <= 0 and now.hour >= 2:
            days_ahead += 7
            
        target = (now + timedelta(days=days_ahead)).replace(hour=2, minute=0, second=0, microsecond=0)
        wait_seconds = (target - now).total_seconds()
        
        logger.info(f"Drift check scheduled for {target} (in {wait_seconds/3600:.1f} hours)")
        await asyncio.sleep(wait_seconds)
        
        report = await asyncio.to_thread(run_weekly_baseline_check)
        if report and report.alert_triggered:
            await send_drift_alert(report)
        
        await asyncio.sleep(3600)
