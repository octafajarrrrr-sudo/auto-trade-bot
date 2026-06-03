import asyncio
import logging
import pandas as pd
from datetime import datetime, timezone, timedelta
from dataclasses import dataclass, field
from typing import List, Dict, Optional, Any
from analysis.technical import TechnicalEngine
from analysis.analyzer import CryptoBiasAnalyzer, MAX_SCORE
from bt_engine.grid import BacktestParams

logger = logging.getLogger(__name__)

@dataclass
class SignalEvent:
    timestamp: datetime
    symbol: str
    direction: str # LONG/SHORT/SKIP
    confluence_score: float
    regime: str
    htf_bias: str
    entry_price: float
    sl_price: float
    tp1: float
    tp2: float
    tp3: float
    tp4: float
    breakdown_dict: Dict[str, Any] = field(default_factory=dict)


def _mock_external_data(t: datetime, symbol: str) -> Dict[str, Any]:
    """Generate time-aware synthetic data for external APIs."""
    # Seed based on timestamp and symbol for determinism
    import random
    seed_val = int(t.timestamp()) + sum(ord(c) for c in symbol)
    random.seed(seed_val)
    
    return {
        "sentiment": random.uniform(40, 70),
        "whale": random.uniform(0, 100),
        "defi": {
            "unlock": {"skip_trade": False},
            "volume_spike": random.uniform(0.8, 1.5),
            "oi_spike": random.uniform(0.8, 1.5)
        },
        "fundamental": {
            "mcap": 1_000_000_000,
            "fdv": 1_200_000_000
        },
        "dxy_breakout": False,
        "btc_dom_change": 0.0
    }

async def replay_symbol(
    sym: str, 
    sym_data: Dict[str, pd.DataFrame], 
    params: BacktestParams, 
    step_minutes: int = 60
) -> List[SignalEvent]:
    """Iterate through historical data and generate signals."""
    signals = []
    
    # Use 15m as the base timeline if available, otherwise 1h
    timeline_tf = "15m" if "15m" in sym_data else "1h"
    df_timeline = sym_data[timeline_tf]
    
    start_time = df_timeline.index[200] # Need some history
    end_time = df_timeline.index[-1]
    
    current_time = start_time
    
    # Pre-init TechnicalEngine with a dummy exchange
    class MockExchange:
        async def fetch_ohlcv(self, symbol, tf, limit):
            # This shouldn't be called if we slice manually
            pass
    
    engine = TechnicalEngine(MockExchange())
    analyzer = CryptoBiasAnalyzer() # We'll use its scoring logic
    
    while current_time <= end_time:
        # 1. Slice data (No Look-Ahead)
        sliced_data = {}
        for tf, df in sym_data.items():
            sliced = df.loc[:current_time].tail(500)
            assert sliced.index[-1] <= current_time, f"Look-ahead detected in {tf} at {current_time}"
            sliced_data[tf] = sliced
            
        # 2. Technical Analysis on sliced data
        # We need to manually call the components of TechnicalEngine.full_analysis
        # but using our sliced data.
        try:
            # Replicating the logic from TechnicalEngine.full_analysis but with local data
            # Assuming standard TFs from A2/B1 requirements
            df_htf = sliced_data.get("4h")
            df_mtf = sliced_data.get("1h")
            df_ltf = sliced_data.get("15m")
            df_regime = sliced_data.get("1d")
            
            if df_htf is None or df_mtf is None or df_ltf is None or df_regime is None:
                current_time += timedelta(minutes=step_minutes)
                continue
                
            # Perform tech analysis
            tech_res = await engine.full_analysis_local(
                symbol=sym,
                df_htf=df_htf,
                df_mtf=df_mtf,
                df_ltf=df_ltf,
                df_regime=df_regime
            )
            
            if not tech_res or tech_res["execution"]["entry_mode"] == "NONE (NO SETUP)":
                current_time += timedelta(minutes=step_minutes)
                continue

            # 3. Mock external data
            ext_data = _mock_external_data(current_time, sym)
            
            # 4. Scoring (using analyzer logic)
            # direction = "BULLISH" if "LONG" in tech_res["execution"]["mode"] else "BEARISH"
            # We need to adapt _compute_score to work with our mock data
            
            # For now, let's simplify and use the tech score as a base
            direction = "BULLISH" if "LONG" in tech_res["execution"]["entry_mode"] else "BEARISH"
            
            # We need to pass the mock data to _compute_score
            # This requires some adjustments to analyzer.py to make it more testable/backtest-friendly
            # but for B1 we will implement a compatible scoring here or mock it.
            
            # Mocking the final confluence score for B1 reproducibility
            score, bd = analyzer._compute_score(
                direction=direction,
                tech=tech_res,
                fund=ext_data["fundamental"],
                ticker={"price": float(df_ltf["close"].values[-1]), "change": 0, "btc_change": 0},
                defi_ctx=ext_data["defi"],
                pre_sent_score=1 if ext_data["sentiment"] > 50 else 0,
                pre_whale_score=1 if ext_data["whale"] > 50 else 0,
                dxy_breakout=ext_data["dxy_breakout"],
                btc_dom_change=ext_data["btc_dom_change"]
            )
            
            if score >= params.min_score:
                exec_data = tech_res["execution"]
                tp = exec_data["tp"]
                signals.append(SignalEvent(
                    timestamp=current_time,
                    symbol=sym,
                    direction="LONG" if direction=="BULLISH" else "SHORT",
                    confluence_score=score,
                    regime=tech_res["regime"]["regime_btc"],
                    htf_bias=tech_res["htf_bias"],
                    entry_price=exec_data["entry"],
                    sl_price=exec_data["sl"],
                    tp1=tp["TP1"],
                    tp2=tp["TP2"],
                    tp3=tp["TP3"],
                    tp4=tp["TP4_MOON"],
                    breakdown_dict=bd
                ))
                
        except Exception as e:
            logger.error(f"Error replaying at {current_time}: {e}")
            
        current_time += timedelta(minutes=step_minutes)
        
    return signals

# We need to add full_analysis_local to TechnicalEngine in analysis/technical.py
# to avoid network calls during backtest.
