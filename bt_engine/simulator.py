import pandas as pd
import numpy as np
import logging
from datetime import datetime, timezone, timedelta
from dataclasses import dataclass, field
from typing import List, Dict, Optional, Tuple, Any
from bt_engine.replay import SignalEvent, BacktestParams

logger = logging.getLogger(__name__)

@dataclass
class TradeRecord:
    symbol: str
    direction: str
    entry_time: datetime
    entry_price: float
    entry_reason: str
    sl: float
    tp1: float
    tp2: float
    tp3: float
    tp4: float
    exit_time: Optional[datetime] = None
    exit_price: Optional[float] = None
    exit_reason: Optional[str] = None # SL, TP1, TP2, TP3, TP4, TIME, MANUAL
    pnl_pct: float = 0.0
    pnl_usd: float = 0.0
    r_multiple: float = 0.0
    confluence_score: float = 0.0
    regime: str = ""
    holding_hours: float = 0.0
    fees_paid: float = 0.0
    funding_paid: float = 0.0
    slippage_cost: float = 0.0
    position_size_usd: float = 0.0
    leverage: int = 1
    # For partial exits, we might need multiple records or a way to track remaining qty
    is_partial: bool = False
    parent_id: Optional[int] = None

@dataclass
class ActivePosition:
    symbol: str
    direction: str # LONG/SHORT
    entry_time: datetime
    entry_price: float
    qty: float
    notional: float
    sl: float
    tp1: float
    tp2: float
    tp3: float
    tp4: float
    confluence_score: float
    regime: str
    initial_sl: float
    sl_phase: int = 0 # 0: Initial, 1: BE, 2: Trail 1.5, 3: Tight 0.5, 4: Tight 1.0
    tp1_hit: bool = False
    tp2_hit: bool = False
    tp3_hit: bool = False
    tp4_hit: bool = False
    remaining_qty: float = 0.0
    total_fees: float = 0.0
    total_funding: float = 0.0
    total_slippage: float = 0.0
    last_funding_time: datetime = field(default_factory=lambda: datetime.min)
    highest_price: float = 0.0
    lowest_price: float = 0.0
    leverage: int = 1

EquityCurve = List[Tuple[datetime, float]]

def simulate(
    signals: List[SignalEvent], 
    all_data: Dict[str, Dict[str, pd.DataFrame]], 
    params: BacktestParams
) -> Tuple[List[TradeRecord], EquityCurve]:
    """Simulate execution of signals across a portfolio."""
    
    initial_equity = 10000.0 # Starting capital
    current_equity = initial_equity
    equity_curve = [(signals[0].timestamp - timedelta(minutes=1), initial_equity)] if signals else []
    
    trade_records = []
    active_positions: List[ActivePosition] = []
    
    # Sort signals by timestamp
    signals.sort(key=lambda x: x.timestamp)
    
    # We need a timeline of all relevant events
    # For simulation, we can iterate through 15m intervals of all symbols
    # or just use the signal timestamps and check for exits in between.
    # To be accurate with SL/TP and funding, we should step through time.
    
    if not signals:
        return [], []
        
    start_time = signals[0].timestamp
    end_time = max([df.index[-1] for sym_dict in all_data.values() for df in sym_dict.values()])
    
    current_time = start_time
    step = timedelta(minutes=15)
    
    signal_idx = 0
    
    while current_time <= end_time:
        # 1. Process Funding (every 8h: 00:00, 08:00, 16:00 UTC)
        if current_time.hour in (0, 8, 16) and current_time.minute == 0:
            for pos in active_positions:
                if (current_time - pos.entry_time).total_seconds() > 0:
                    # Mock funding rate 0.01%
                    funding_rate = 0.0001
                    funding_cost = pos.notional * funding_rate
                    pos.total_funding += funding_cost
                    current_equity -= funding_cost
        
        # 2. Check Exits for active positions
        exited_positions = []
        for pos in active_positions:
            sym_data = all_data.get(pos.symbol)
            if not sym_data or "15m" not in sym_data:
                continue
                
            df_ltf = sym_data["15m"]
            if current_time not in df_ltf.index:
                continue
                
            candle = df_ltf.loc[current_time]
            high, low, close = candle.high, candle.low, candle.close
            
            # Update extremes
            pos.highest_price = max(pos.highest_price, high)
            pos.lowest_price = min(pos.lowest_price, low)
            
            # Smart SL phase updates (Time-based)
            elapsed_hours = (current_time - pos.entry_time).total_seconds() / 3600
            if elapsed_hours >= 24 and pos.sl_phase < 4:
                pos.sl_phase = 4
                # Tighten by 1.0 ATR logic would go here if we tracked ATR in ActivePosition
            elif elapsed_hours >= 12 and pos.sl_phase < 3:
                pos.sl_phase = 3
                # Tighten by 0.5 ATR
            
            # Check SL/TP
            exit_type = None
            exit_price = 0.0
            
            if pos.direction == "LONG":
                if low <= pos.sl:
                    exit_type = "SL"
                    exit_price = pos.sl
                elif not pos.tp1_hit and high >= pos.tp1:
                    exit_type = "TP1"
                    exit_price = pos.tp1
                elif not pos.tp2_hit and high >= pos.tp2:
                    exit_type = "TP2"
                    exit_price = pos.tp2
                # Add more TP logic as needed
            else: # SHORT
                if high >= pos.sl:
                    exit_type = "SL"
                    exit_price = pos.sl
                elif not pos.tp1_hit and low <= pos.tp1:
                    exit_type = "TP1"
                    exit_price = pos.tp1
                elif not pos.tp2_hit and low <= pos.tp2:
                    exit_type = "TP2"
                    exit_price = pos.tp2
                    
            if exit_type == "SL":
                # Full Exit
                slippage = exit_price * pos.remaining_qty * 0.0010 # 0.10% SL slippage
                fee = exit_price * pos.remaining_qty * 0.0006 # Taker fee
                pnl = (exit_price - pos.entry_price) * pos.remaining_qty if pos.direction == "LONG" else (pos.entry_price - exit_price) * pos.remaining_qty
                net_pnl = pnl - fee - slippage
                
                current_equity += net_pnl
                trade_records.append(TradeRecord(
                    symbol=pos.symbol, direction=pos.direction, entry_time=pos.entry_time,
                    entry_price=pos.entry_price, entry_reason="SIGNAL", sl=pos.initial_sl,
                    tp1=pos.tp1, tp2=pos.tp2, tp3=pos.tp3, tp4=pos.tp4,
                    exit_time=current_time, exit_price=exit_price, exit_reason="SL",
                    pnl_pct=(net_pnl / (pos.notional/pos.leverage)) * 100,
                    pnl_usd=net_pnl, confluence_score=pos.confluence_score, regime=pos.regime,
                    holding_hours=elapsed_hours, fees_paid=pos.total_fees + fee,
                    funding_paid=pos.total_funding, slippage_cost=pos.total_slippage + slippage,
                    position_size_usd=pos.notional, leverage=pos.leverage
                ))
                exited_positions.append(pos)
                
            elif exit_type in ("TP1", "TP2", "TP3", "TP4"):
                # Partial Exit logic
                tp_idx = int(exit_type[2:])
                
                # Check if already hit
                if getattr(pos, f"tp{tp_idx}_hit"):
                    continue
                    
                setattr(pos, f"tp{tp_idx}_hit", True)
                
                # Determine exit ratio based on params.tp_partial
                ratio = 0.0
                if params.tp_partial == "50_50":
                    if tp_idx == 1: ratio = 0.5
                    elif tp_idx == 2: ratio = 1.0 # Remaining
                elif params.tp_partial == "100_TP1":
                    if tp_idx == 1: ratio = 1.0
                
                if ratio > 0:
                    exit_qty = pos.qty * ratio if ratio < 1.0 else pos.remaining_qty
                    slippage = exit_price * exit_qty * 0.0010
                    fee = exit_price * exit_qty * 0.0004 # Maker fee for TP
                    pnl = (exit_price - pos.entry_price) * exit_qty if pos.direction == "LONG" else (pos.entry_price - exit_price) * exit_qty
                    net_pnl = pnl - fee - slippage
                    
                    current_equity += net_pnl
                    pos.remaining_qty -= exit_qty
                    pos.total_fees += fee
                    pos.total_slippage += slippage
                    
                    # If TP1, move SL to BE (Smart SL Phase 1)
                    if tp_idx == 1 and pos.sl_phase < 1:
                        pos.sl = pos.entry_price
                        pos.sl_phase = 1
                    
                    if pos.remaining_qty <= 0:
                        trade_records.append(TradeRecord(
                            symbol=pos.symbol, direction=pos.direction, entry_time=pos.entry_time,
                            entry_price=pos.entry_price, entry_reason="SIGNAL", sl=pos.initial_sl,
                            tp1=pos.tp1, tp2=pos.tp2, tp3=pos.tp3, tp4=pos.tp4,
                            exit_time=current_time, exit_price=exit_price, exit_reason=exit_type,
                            pnl_pct=(net_pnl / (pos.notional/pos.leverage)) * 100,
                            pnl_usd=net_pnl, confluence_score=pos.confluence_score, regime=pos.regime,
                            holding_hours=elapsed_hours, fees_paid=pos.total_fees,
                            funding_paid=pos.total_funding, slippage_cost=pos.total_slippage,
                            position_size_usd=pos.notional, leverage=pos.leverage
                        ))
                        exited_positions.append(pos)

        # Remove exited positions
        active_positions = [p for p in active_positions if p not in exited_positions]
        
        # 3. Process new Signals
        while signal_idx < len(signals) and signals[signal_idx].timestamp <= current_time:
            sig = signals[signal_idx]
            signal_idx += 1
            
            # Check Portfolio Limits
            if len(active_positions) >= params.max_open_positions:
                continue
                
            # Sector limit (Mocked for now as we don't have sector info in SignalEvent)
            # symbol_sector = get_sector(sig.symbol)
            # if count_sector(active_positions, symbol_sector) >= params.max_positions_per_sector:
            #     continue
            
            # Calculate position size (1% risk per trade)
            risk_pct = params.risk_per_trade_pct / 100.0
            risk_amount = current_equity * risk_pct
            sl_dist_pct = abs(sig.entry_price - sig.sl_price) / sig.entry_price
            
            if sl_dist_pct == 0: continue
            
            notional = risk_amount / sl_dist_pct
            # Cap notional by leverage (e.g., 5x)
            notional = min(notional, current_equity * 5)
            
            qty = notional / sig.entry_price
            
            # Entry costs
            slippage = sig.entry_price * qty * 0.0005 # 0.05% market entry
            fee = sig.entry_price * qty * 0.0006 # Taker fee
            
            current_equity -= (fee + slippage)
            
            active_positions.append(ActivePosition(
                symbol=sig.symbol, direction=sig.direction, entry_time=current_time,
                entry_price=sig.entry_price, qty=qty, notional=notional,
                sl=sig.sl_price, tp1=sig.tp1, tp2=sig.tp2, tp3=sig.tp3, tp4=sig.tp4,
                confluence_score=sig.confluence_score, regime=sig.regime,
                initial_sl=sig.sl_price, remaining_qty=qty,
                total_fees=fee, total_slippage=slippage,
                highest_price=sig.entry_price, lowest_price=sig.entry_price,
                leverage=5 # Default leverage 5x
            ))
            
        equity_curve.append((current_time, current_equity))
        current_time += step
        
    return trade_records, equity_curve
