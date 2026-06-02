import pytest
import asyncio
from unittest.mock import patch, MagicMock

@pytest.mark.asyncio
async def test_binance_latency():
    from execution.health_monitor import check_binance_latency
    
    # Mocking successful ping
    class MockResponse:
        status = 200
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        
    class MockSession:
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        def get(self, url, timeout=None):
            return MockResponse()

    with patch('aiohttp.ClientSession', return_value=MockSession()):
        ok, latency = await check_binance_latency(None)
        assert ok is True
        assert latency >= 0

def test_system_resources():
    from execution.health_monitor import check_system_resources
    
    with patch('psutil.cpu_percent', return_value=50.0):
        with patch('psutil.virtual_memory') as mock_vm:
            mock_vm.return_value.percent = 60.0
            
            ok, msg = check_system_resources()
            assert ok is True
            assert "CPU: 50.0%" in msg
            assert "RAM: 60.0%" in msg

def test_daily_stats(tmp_path):
    # Setup temporary database for testing
    import sqlite3
    import core.journal as journal
    
    # Override DB path for testing
    journal.DB_PATH = str(tmp_path / "test_journal.db")
    journal.init_db()
    
    from datetime import datetime, timezone
    today_prefix = datetime.now(timezone.utc).isoformat()[:10]
    
    # Insert mock data
    with journal._conn() as c:
        c.execute("""
            INSERT INTO signals (ts, symbol, bias, entry, sl, tp1, tp2, tp3, sl_pct, rr, confidence, status, exit_ts, pnl_pct)
            VALUES (?, 'BTC/USDT', 'LONG', 100, 90, 110, 120, 130, 10, '1:2', 'HIGH', 'WIN_TP1', ?, 10.0)
        """, (datetime.now().isoformat(), today_prefix + "T12:00:00Z"))
        
        c.execute("""
            INSERT INTO signals (ts, symbol, bias, entry, sl, tp1, tp2, tp3, sl_pct, rr, confidence, status, exit_ts, pnl_pct)
            VALUES (?, 'ETH/USDT', 'SHORT', 100, 110, 90, 80, 70, 10, '1:2', 'HIGH', 'LOSS', ?, -10.0)
        """, (datetime.now().isoformat(), today_prefix + "T13:00:00Z"))

    stats = journal.get_daily_stats()
    
    assert stats["total_closed"] == 2
    assert stats["wins"] == 1
    assert stats["losses"] == 1
    assert stats["winrate_pct"] == 50.0
    assert stats["total_pnl_pct"] == 0.0 # 10.0 - 10.0
    assert stats["date"] == today_prefix
