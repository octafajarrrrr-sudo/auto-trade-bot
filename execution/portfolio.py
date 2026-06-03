import logging
import time
from core.settings import get as cfg_get

logger = logging.getLogger(__name__)

_price_cache = {} # {symbol: (price, timestamp)}

def _get_live_price(symbol: str) -> float:
    global _price_cache
    now = time.time()
    if symbol in _price_cache:
        price, ts = _price_cache[symbol]
        if now - ts < 30:
            return price
            
    try:
        from execution.auto_trader import get_exchange
        ex = get_exchange()
        # Ensure we use futures format for price consistency
        sym_futures = f"{symbol.upper().replace('USDT','')}/USDT:USDT"
        ticker = ex.fetch_ticker(sym_futures)
        price = float(ticker.get("last") or ticker.get("close") or 0)
        if price > 0:
            _price_cache[symbol] = (price, now)
            return price
    except Exception as e:
        logger.debug(f"Heatmap live price fetch failed for {symbol}: {e}")
    return 0.0

def format_portfolio_heatmap() -> str:
    """
    Format active positions into a visual heat map using emojis.
    Returns a formatted markdown string.
    """
    is_live = cfg_get("auto_trade_enabled", False)
    
    positions = []
    if is_live:
        try:
            from execution.auto_trader import get_open_auto_trades
            positions = get_open_auto_trades()
        except Exception as e:
            logger.error(f"Error getting live positions for heatmap: {e}")
    else:
        try:
            from execution.paper_trader import get_open_positions
            positions = get_open_positions()
        except Exception as e:
            logger.error(f"Error getting paper positions for heatmap: {e}")

    if not positions:
        mode_str = "LIVE" if is_live else "PAPER"
        return f"📊 *Portfolio Heat Map* ({mode_str})\n\n_Tidak ada posisi terbuka saat ini._"

    lines = []
    total_pnl_usd = 0.0
    
    for p in positions:
        sym = p.get("symbol", "UNKNOWN")
        side = p.get("direction", "LONG")
        if "side" in p and "direction" not in p:
            side = p["side"].upper()
            
        entry = float(p.get("entry_price", 0.0))
        
        # Live price calculation for PAPER mode
        if not is_live:
            current = _get_live_price(sym)
            if current <= 0:
                current = float(p.get("current_price", entry))
            
            # Recalculate PnL for paper mode using live price
            qty = float(p.get("quantity", 0))
            if side == "LONG":
                pnl_usd = (current - entry) * qty
            else:
                pnl_usd = (entry - current) * qty
            
            # Deduct initial fee if possible (paper_trader stores it in pnl_usd at open)
            # but for heatmap we want floating PnL. 
            # Actually, paper_trader.pnl_usd contains the entry fee.
            # Let's keep it simple and just show floating PnL here.
            margin = float(p.get("position_usd", 1.0))
            pnl_pct = (pnl_usd / margin) * 100
        else:
            current = p.get("current_price", entry)
            pnl_pct = p.get("pnl_pct", 0.0)
            pnl_usd = p.get("pnl_usd", 0.0)
            
            if "unrealizedProfit" in p:
                pnl_usd = float(p["unrealizedProfit"])
                margin = float(p.get("margin_usd", 0.0) or p.get("positionAmt", 0) * entry / p.get("leverage", 1))
                if margin > 0:
                    pnl_pct = (pnl_usd / margin) * 100
                
        total_pnl_usd += pnl_usd

        # Determine emoji based on floating PnL%
        if pnl_pct > 2.0:
            emoji = "🟩"
        elif pnl_pct > 0.0:
            emoji = "🟢"
        elif pnl_pct < -2.0:
            emoji = "🟥"
        elif pnl_pct < 0.0:
            emoji = "🔴"
        else:
            emoji = "🟨"
            
        dir_icon = "📈" if side == "LONG" else "📉"
        
        line = f"{emoji} `{sym}` {dir_icon}\n"
        line += f"      Entry: `{entry:.5f}` · Cur: `{current:.5f}`\n"
        line += f"      PnL: `{pnl_pct:+.2f}%` (`${pnl_usd:+.2f}`)"
        lines.append(line)
        
    mode_str = "LIVE" if is_live else "PAPER"
    header = f"📊 *Portfolio Heat Map* ({mode_str})\n"
    header += f"Open Trades: `{len(positions)}`\n"
    
    total_emoji = "🟩" if total_pnl_usd > 0 else "🟥" if total_pnl_usd < 0 else "🟨"
    footer = f"\n{total_emoji} *Total Floating PnL:* `${total_pnl_usd:+.2f}`"
    
    return header + "\n" + "\n".join(lines) + "\n" + footer
