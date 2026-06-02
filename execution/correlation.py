"""
CORRELATION FILTER — Prevent portfolio concentration risk
Calculates Pearson Correlation between assets and tracks sector exposure limits.
"""

import logging
import math

logger = logging.getLogger(__name__)

# Static map of symbols to their sectors
SECTOR_MAP = {
    # Layer 1
    "BTC": "L1", "ETH": "L1", "SOL": "L1", "ADA": "L1", "AVAX": "L1",
    "DOT": "L1", "NEAR": "L1", "TON": "L1", "SUI": "L1", "APT": "L1",
    "FTM": "L1", "ALGO": "L1", "ATOM": "L1", "TRX": "L1", "LTC": "L1",
    
    # DeFi
    "UNI": "DEFI", "AAVE": "DEFI", "LINK": "DEFI", "CAKE": "DEFI", "CRV": "DEFI",
    "MKR": "DEFI", "COMP": "DEFI", "LDO": "DEFI", "JUP": "DEFI", "PENDLE": "DEFI",
    "RUNE": "DEFI", "DYDX": "DEFI", "ENA": "DEFI", "1INCH": "DEFI",
    
    # Memes
    "DOGE": "MEME", "SHIB": "MEME", "PEPE": "MEME", "WIF": "MEME", "BONK": "MEME",
    "FLOKI": "MEME", "POPCAT": "MEME", "BOME": "MEME", "MEW": "MEME",
    
    # AI / DePIN
    "RNDR": "AI_DEPIN", "FET": "AI_DEPIN", "WLD": "AI_DEPIN", "AKT": "AI_DEPIN",
    "GRT": "AI_DEPIN", "FIL": "AI_DEPIN", "AR": "AI_DEPIN", "LPT": "AI_DEPIN",
    "NEAR": "AI_DEPIN", "THETA": "AI_DEPIN", "JASMY": "AI_DEPIN",
    
    # Layer 2 / Scaling
    "OP": "L2", "ARB": "L2", "MATIC": "L2", "STRK": "L2", "METIS": "L2",
    "IMX": "L2", "MANTA": "L2", "ZRD": "L2", "ZK": "L2", "CELO": "L2",
    
    # Infrastructure / Modular / Restaking
    "TIA": "INFRA", "DYM": "INFRA", "ALT": "INFRA", "EIGEN": "INFRA",
    "PYTH": "INFRA", "ETHFI": "INFRA", "REZ": "INFRA"
}

def get_sector(symbol: str) -> str:
    """Get sector of a symbol, default to 'OTHERS'."""
    sym = symbol.upper().replace("USDT", "").replace("/", "")
    return SECTOR_MAP.get(sym, "OTHERS")

def calculate_pearson_correlation(x: list[float], y: list[float]) -> float:
    """Calculate the Pearson Correlation Coefficient between two series."""
    n = len(x)
    if n == 0 or len(y) != n:
        return 0.0
        
    mean_x = sum(x) / n
    mean_y = sum(y) / n
    
    num = 0.0
    den_x = 0.0
    den_y = 0.0
    
    for xi, yi in zip(x, y):
        dx = xi - mean_x
        dy = yi - mean_y
        num += dx * dy
        den_x += dx * dx
        den_y += dy * dy
        
    if den_x == 0.0 or den_y == 0.0:
        return 0.0
        
    return num / math.sqrt(den_x * den_y)

async def check_portfolio_correlation(
    symbol: str,
    active_positions: list[dict],
    exchange,
    max_sector_limit: int = 1,
    correlation_threshold: float = 0.75
) -> tuple[bool, str]:
    """
    Check if prospective trade symbol exceeds sector limits or correlation threshold with existing active trades.
    Returns: (approved: bool, reason: str)
    """
    cand_sym = symbol.upper().replace("USDT", "").replace("/", "")
    cand_sector = get_sector(cand_sym)
    
    # ── 1. Check Sector Limits ────────────────────────────────────────────────
    sector_counts = {}
    for pos in active_positions:
        p_sym = pos["symbol"].upper().replace("USDT", "").replace("/", "")
        if p_sym == cand_sym:
            return False, f"Position already open for {symbol}."
            
        p_sector = get_sector(p_sym)
        sector_counts[p_sector] = sector_counts.get(p_sector, 0) + 1
        
    active_in_sector = sector_counts.get(cand_sector, 0)
    if active_in_sector >= max_sector_limit:
        return False, f"Sector limit reached for {cand_sector} ({active_in_sector}/{max_sector_limit} positions open)."

    # If no active positions, we can bypass correlation check
    if not active_positions:
        return True, ""
        
    # ── 2. Check Price Correlation ────────────────────────────────────────────
    try:
        # We need to fetch 1h OHLCV for the last 24 candles for candidate and active positions
        # Standard format for CCXT is BTC/USDT or BTC/USDT:USDT
        def _get_ccxt_symbol(s: str) -> str:
            clean = s.upper().replace("USDT", "").replace("/", "").replace(":USDT", "")
            return f"{clean}/USDT"

        cand_ccxt = _get_ccxt_symbol(cand_sym)
        
        # Fetch OHLCV for candidate
        # Binance has 1h candles
        cand_candles = await exchange.fetch_ohlcv(cand_ccxt, "1h", limit=24)
        if len(cand_candles) < 12:
            logger.warning(f"[Correlation] Insufficient candle data for candidate {cand_sym}")
            return True, "" # Allow as fallback if candles can't be fetched
            
        cand_closes = [c[4] for c in cand_candles]
        
        for pos in active_positions:
            p_sym = pos["symbol"].upper().replace("USDT", "").replace("/", "")
            p_ccxt = _get_ccxt_symbol(p_sym)
            
            p_candles = await exchange.fetch_ohlcv(p_ccxt, "1h", limit=24)
            # Align length if they differ
            min_len = min(len(cand_candles), len(p_candles))
            if min_len < 12:
                continue
                
            x = cand_closes[-min_len:]
            y = [c[4] for c in p_candles[-min_len:]]
            
            corr = calculate_pearson_correlation(x, y)
            logger.info(f"[Correlation] Checked {cand_sym} vs {p_sym}: {corr:.3f}")
            
            if corr >= correlation_threshold:
                return False, f"High correlation ({corr:.2f} >= {correlation_threshold}) with active position {p_sym}."
                
    except Exception as e:
        logger.warning(f"[Correlation] Error during calculation: {e}", exc_info=True)
        # Safe fallback: don't block the trade due to exchange API error, let it pass
        return True, ""
        
    return True, ""
