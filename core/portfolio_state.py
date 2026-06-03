"""
PORTFOLIO STATE — Shared position tracking to avoid circular imports.
"""
import sqlite3
import os
import logging
from core.settings import get as cfg_get

logger = logging.getLogger(__name__)

def get_open_positions_count() -> int:
    """
    Returns the count of currently open positions (AutoTrade or Paper).
    """
    if cfg_get("auto_trade_enabled"):
        try:
            # Avoid top-level import to prevent potential cycles if auto_trader imports this
            from execution.auto_trader import get_open_auto_trades
            return len(get_open_auto_trades())
        except Exception as e:
            logger.error(f"Error fetching auto trade count: {e}")
            return 0
    else:
        try:
            # Path to paper trader DB - assuming relative to project root
            # In paper_trader.py it uses a connection object, we can re-implement the count here
            # to avoid importing paper_trader if possible, or do a local import.
            from execution.paper_trader import _conn as paper_conn
            with paper_conn() as conn:
                row = conn.execute("SELECT COUNT(*) FROM positions WHERE status='OPEN'").fetchone()
                return row[0] if row else 0
        except Exception as e:
            logger.error(f"Error fetching paper trade count: {e}")
            return 0
