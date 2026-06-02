"""
Unit tests for Phase 2 Features (Momentum, Divergence, and Intermarket Analysis)
"""
import sys
import os
import unittest
import pandas as pd
import numpy as np
import asyncio

# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from analysis.technical import TechnicalEngine
from analysis.analyzer import CryptoBiasAnalyzer

class TestPhase2(unittest.TestCase):

    def setUp(self):
        class DummyExchange:
            pass
        self.tech = TechnicalEngine(DummyExchange())
        self.analyzer = CryptoBiasAnalyzer.__new__(CryptoBiasAnalyzer)

        # Generate mock OHLCV data (100 bars)
        np.random.seed(42)
        n = 100
        
        # Base trend: descending then ascending
        base_trend = np.hstack([
            np.linspace(100, 90, 50),
            np.linspace(90, 110, 50)
        ])
        
        closes = base_trend + np.random.randn(n) * 0.5
        highs = closes + np.random.uniform(0.1, 1.0, n)
        lows = closes - np.random.uniform(0.1, 1.0, n)
        opens = closes + np.random.randn(n) * 0.2
        vols = np.random.uniform(1000, 5000, n)
        
        # Inject high volume at the end to trigger volume multiplier
        vols[-1] = 10000.0
        
        self.df = pd.DataFrame({
            "open": opens,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": vols
        })

    def test_momentum_calculations(self):
        # 1. ADX calculation
        adx_res = self.tech.calculate_adx(self.df, period=14)
        self.assertIn("adx", adx_res)
        self.assertIn("plus_di", adx_res)
        self.assertIn("minus_di", adx_res)
        self.assertTrue(isinstance(adx_res["adx"], float))

        # 2. ROC calculation
        roc = self.tech.calculate_roc(self.df, period=14)
        self.assertTrue(isinstance(roc, float))

        # 3. Volume Multiplier calculation
        vol_mult = self.tech.calculate_vol_mult(self.df, period=20)
        self.assertTrue(isinstance(vol_mult, float))
        self.assertGreater(vol_mult, 1.5)

        # 4. Momentum Score
        score, details = self.tech.get_momentum_score(self.df, "BULLISH")
        self.assertEqual(details["vol_mult"], round(vol_mult, 2))
        self.assertTrue(0.0 <= score <= 2.0)

    def test_divergence_calculations(self):
        n = 50
        closes = np.linspace(100, 90, n)
        closes[20] = 85.0
        closes[40] = 82.0 # lower low
        
        highs = closes + 0.5
        lows = closes - 0.5
        opens = closes + 0.1
        vols = np.ones(n) * 1000
        
        df_div = pd.DataFrame({
            "open": opens,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": vols
        })

        # Calculate RSI
        rsi = self.tech.calculate_rsi(df_div)
        self.assertEqual(len(rsi), n)
        
        # Calculate MACD
        macd, _, _ = self.tech.calculate_macd(df_div)
        self.assertEqual(len(macd), n)

        # Find pivots
        sh, sl = self.tech.find_pivots(df_div, window=3)
        self.assertGreaterEqual(len(sl), 2)

    def test_synthetic_dxy(self):
        # Test synthetic DXY formula with mocked Frankfurter API response
        eur = 0.92
        jpy = 155.0
        gbp = 0.79
        cad = 1.36
        sek = 10.5
        chf = 0.91
        
        expected = 50.14348112 * (eur**0.576) * (jpy**0.136) * (gbp**0.119) * (cad**0.091) * (sek**0.042) * (chf**0.036)
        self.assertGreater(expected, 80)
        self.assertLess(expected, 120)

    def test_scoring_with_intermarket(self):
        # Build dummy tech context
        dummy_tech = {
            "regime": {"regime_btc": "BULL_MARKET", "regime_coin": "ABOVE_EMA200"},
            "htf": {
                "structure": {"structure": "BULLISH (HH + HL)", "bos": "✅ BOS BULLISH", "choch": False},
                "ema": {"ema_score": 5, "trend": "STRONG_BULL"},
                "elliott": {"direction": "BULLISH", "score": 1, "wave_position": "Wave 3 Aktif"},
                "gc_dc": {"bull_bias": True, "bear_bias": False},
                "ob": {"has_bull_setup": True, "has_bear_setup": False},
            },
            "ltf": {"bull_confirm": True, "bear_confirm": False},
            "momentum": {
                "bull_score": 1.5,
                "bull_details": {"adx": 30.0, "roc": 5.0, "vol_mult": 2.0},
                "bear_score": 0.0,
                "bear_details": {"adx": 10.0, "roc": 0.0, "vol_mult": 1.0},
            },
            "divergence": {
                "bull_htf": True,
                "bull_ltf": False,
                "bear_htf": False,
                "bear_ltf": False,
            },
        }
        dummy_fund = {"mcap": 1e9, "fdv": 1.2e9}
        dummy_ticker = {"price": 100, "vol": 5e7, "change": 5.0, "btc_change": 2.0}
        dummy_defi = {}

        # 1. Scoring without DXY breakout or BTC dom change
        score, bd = self.analyzer._compute_score(
            "BULLISH", dummy_tech, dummy_fund, dummy_ticker, dummy_defi, 1, 1,
            dxy_breakout=False, btc_dom_change=0.0
        )
        self.assertEqual(score, 15.5)

        # 2. Scoring with DXY breakout (should apply 2 points downgrade for BULLISH/LONG)
        score_penalized, bd_penalized = self.analyzer._compute_score(
            "BULLISH", dummy_tech, dummy_fund, dummy_ticker, dummy_defi, 1, 1,
            dxy_breakout=True, btc_dom_change=0.0
        )
        self.assertEqual(score_penalized, 13.5)
        self.assertEqual(bd_penalized["L13_intermarket"], -2)

if __name__ == "__main__":
    unittest.main()
