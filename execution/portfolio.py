import logging
from core.settings import get as cfg_get

logger = logging.getLogger(__name__)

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
    total_pnl_pct = 0.0
    
    for p in positions:
        sym = p.get("symbol", "UNKNOWN")
        side = p.get("direction", "LONG")
        # In auto_trader, it might use 'side', in paper_trader it's 'direction'
        if "side" in p and "direction" not in p:
            side = p["side"].upper()
            
        entry = p.get("entry_price", 0.0)
        current = p.get("current_price", entry)
        
        # In live mode, pnl is sometimes pre-calculated as 'unrealizedProfit'
        # In paper mode, it's 'pnl_pct' and 'pnl_usd'
        pnl_pct = p.get("pnl_pct", 0.0)
        pnl_usd = p.get("pnl_usd", 0.0)
        
        # If live, we might need to rely on 'unrealizedProfit' and 'margin_usd'
        if is_live and "unrealizedProfit" in p:
            pnl_usd = float(p["unrealizedProfit"])
            margin = float(p.get("margin_usd", 0.0) or p.get("positionAmt", 0) * entry / p.get("leverage", 1))
            if margin > 0:
                pnl_pct = (pnl_usd / margin) * 100
                
        total_pnl_usd += pnl_usd
        total_pnl_pct += pnl_pct

        # Determine emoji based on floating PnL%
        if pnl_pct > 1.0:
            emoji = "🟩"
        elif pnl_pct > 0.0:
            emoji = "🟢"
        elif pnl_pct < -1.0:
            emoji = "🟥"
        elif pnl_pct < 0.0:
            emoji = "🔴"
        else:
            emoji = "🟨"
            
        dir_icon = "📈" if side == "LONG" else "📉"
        
        line = f"{emoji} `{sym}` {dir_icon}\n"
        line += f"      Entry: `{entry:.4g}` · Cur: `{current:.4g}`\n"
        line += f"      PnL: `{pnl_pct:+.2f}%` (`${pnl_usd:+.2f}`)"
        lines.append(line)
        
    mode_str = "LIVE" if is_live else "PAPER"
    header = f"📊 *Portfolio Heat Map* ({mode_str})\n"
    header += f"Open Trades: `{len(positions)}`\n"
    
    total_emoji = "🟩" if total_pnl_usd > 0 else "🟥" if total_pnl_usd < 0 else "🟨"
    footer = f"\n{total_emoji} *Total Floating PnL:* `${total_pnl_usd:+.2f}`"
    
    return header + "\n" + "\n".join(lines) + "\n" + footer
