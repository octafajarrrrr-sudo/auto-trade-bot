"""
Shared portfolio state module to avoid circular imports.
Used by ob_monitor.py and main.py.
"""
import logging
from typing import Optional
from sqlalchemy import text
from core.database import get_db

logger = logging.getLogger(__name__)


async def get_open_positions_count() -> int:
    """
    Get count of currently open positions from database.
    
    Returns:
        int: Number of open positions
    """
    try:
        async with get_db() as db:
            result = await db.execute(
                text("SELECT COUNT(*) FROM auto_trades WHERE status='open' OR status='ENTERING'")
            )
            count = result.scalar()
            return count if count else 0
    except Exception as e:
        logger.error(f"Error getting open positions count: {e}")
        return 0


async def get_entering_positions_count() -> int:
    """
    Get count of positions currently entering.
    
    Returns:
        int: Number of entering positions
    """
    try:
        async with get_db() as db:
            result = await db.execute(
                text("SELECT COUNT(*) FROM auto_trades WHERE status='ENTERING'")
            )
            count = result.scalar()
            return count if count else 0
    except Exception as e:
        logger.error(f"Error getting entering positions count: {e}")
        return 0


async def get_open_positions_by_symbol(symbol: str) -> int:
    """
    Get count of open positions for a specific symbol.
    
    Args:
        symbol: Trading symbol (e.g., 'BTC')
        
    Returns:
        int: Number of open positions for symbol
    """
    try:
        async with get_db() as db:
            result = await db.execute(
                text(
                    "SELECT COUNT(*) FROM auto_trades WHERE symbol=:symbol AND (status='open' OR status='ENTERING')"
                ),
                {"symbol": symbol}
            )
            count = result.scalar()
            return count if count else 0
    except Exception as e:
        logger.error(f"Error getting open positions for {symbol}: {e}")
        return 0
