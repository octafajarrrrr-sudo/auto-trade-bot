"""
MAIN — Entry Point & Orchestrator (PTB v21.10+)
- Auto-scan berkala sesuai pengaturan Telegram
- Output sinyal seragam dengan scan manual (laporan lengkap)
- Execution loop untuk paper trade & circuit breaker
- Daily reset equity & cache
"""

import asyncio
import logging
import pandas as pd
from datetime import datetime, timezone
from telegram.ext import ApplicationBuilder, CallbackQueryHandler, CommandHandler

from core.config import TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, TRADE_MODE
from core.settings import load as cfg_load
import bot
from analysis.analyzer import CryptoBiasAnalyzer
from data.sentiment import purge_cache as purge_sentiment_cache
from data.defillama import purge_cache as purge_defi_cache
from data.whale_tracker import purge_cache as purge_whale_cache
from execution.risk_manager import calculate_position_size, state, reset_daily_equity
from execution.paper_trader import open_position, evaluate_positions, _conn as paper_conn
from core.journal import log_scan_run, log_rejection
from execution.auto_trader import open_auto_trade, sync_auto_trades
from execution.health_monitor import health_check_loop
from bt_engine.scheduled import weekly_drift_check_loop
from filters.quality import (
    passes_volatility_filter, passes_session_filter, 
    passes_regime_filter, apply_liquidity_tier, 
    apply_confluence_boost, get_sector,
    check_catalyst_blacklist, check_listing_age,
    check_extreme_funding, check_min_volume
)

# ── Logging ──────────────────────────────────────────────────────────────────
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO   # bisa diubah ke DEBUG jika perlu
)
logger = logging.getLogger(__name__)

# ── Shared Resources ─────────────────────────────────────────────────────────
signal_queue = asyncio.Queue()
sync_lock = asyncio.Lock()
_scanner_analyzer = None
_eval_analyzer = None


# ══════════════════════════════════════════════════════════════════════════════
# SCANNER LOOP — Periodic Auto-Scan
# ══════════════════════════════════════════════════════════════════════════════
async def scanner_loop(app):
    global _scanner_analyzer
    logger.info("Scanner loop started.")
    await asyncio.sleep(5)  # beri waktu bot siap
    _scanner_analyzer = CryptoBiasAnalyzer()

    while True:
        try:
            # ── Baca pengaturan terkini ───────────────────────────────────────
            cfg = cfg_load()
            interval_h = cfg.get("scan_interval_h", 4)
            interval_s = max(int(interval_h * 3600), 60)      # minimal 1 menit
            max_symbols = cfg.get("max_results", 100)         # koin yang dipindai
            top_n = cfg.get("top_n_signals", 5)               # batas kirim sinyal
            min_vol = cfg.get("min_mcap_usd", 5_000_000)      # filter volume (MCap)
            min_score = cfg.get("min_score", 1)               # threshold skor

            _tg = app.bot if TELEGRAM_CHAT_ID else None

            # helper kirim notifikasi
            async def _tg_send(text: str):
                if _tg:
                    try:
                        await _tg.send_message(
                            chat_id=TELEGRAM_CHAT_ID, text=text,
                            parse_mode="HTML", disable_web_page_preview=True
                        )
                    except Exception as e:
                        logger.warning(f"TG notify failed: {e}")

            await _tg_send(
                f"🔍 <b>Auto-Scan Dimulai</b>\n"
                f"Interval: {interval_h} jam · Volume ≥ ${min_vol/1e6:.0f}M · Max sinyal: {top_n}"
            )

            # ── Ambil kandidat ────────────────────────────────────────────────
            candidates = await _scanner_analyzer.scan_market_by_volume(
                min_vol=min_vol,
                max_symbols=max_symbols
            )

            # Filter against symbol_blacklist (Phase 5)
            try:
                import sqlite3
                from core.journal import DB_PATH
                now_str = datetime.now(timezone.utc).isoformat()
                with sqlite3.connect(DB_PATH) as conn:
                    blacklisted = [r[0] for r in conn.execute("SELECT symbol FROM symbol_blacklist WHERE blacklisted_until > ?", (now_str,)).fetchall()]
                
                if blacklisted:
                    original_count = len(candidates)
                    candidates = [(s, v) for s, v in candidates if s.upper() not in blacklisted]
                    if len(candidates) < original_count:
                        logger.info(f"Filtered out {original_count - len(candidates)} blacklisted symbols.")
            except Exception as e:
                logger.error(f"Blacklist filter error: {e}")

            if not candidates:
                await _tg_send("❌ Tidak ada koin yang lolos filter volume.")
                logger.info("Siklus selesai: tidak ada kandidat.")
                await asyncio.sleep(interval_s)
                continue

            await _tg_send(f"✅ {len(candidates)} koin lolos → analisis...")

            # ── Concurrent scan ────────────────────────────────────────────────
            sem = asyncio.Semaphore(10)

            async def _scan_one(sym: str):
                async with sem:
                    try:
                        res = await _scanner_analyzer.quick_scan(sym)
                        return sym, res
                    except Exception as e:
                        logger.error(f"quick_scan {sym}: {e}", exc_info=True)
                        return sym, None

            tasks = [_scan_one(sym) for sym, _ in candidates]
            results = await asyncio.gather(*tasks, return_exceptions=True)

            # ── Kumpulkan sinyal valid ─────────────────────────────────────────
            signal_list = []
            
            # Fetch current positions for regime filter
            try:
                if TRADE_MODE == "live":
                    from execution.auto_trader import get_open_auto_trades
                    current_positions = get_open_auto_trades()
                else:
                    from execution.paper_trader import get_open_positions
                    current_positions = get_open_positions()
            except Exception:
                current_positions = []

            # Pre-pass: collect all raw signals for confluence boost
            all_raw_signals = []
            for item in results:
                if not isinstance(item, Exception) and item[1]:
                    sym_r, res_r = item
                    try:
                        _, bias_r, score_r, _, _, _, _ = res_r
                        all_raw_signals.append({"symbol": sym_r, "direction": bias_r, "score": score_r})
                    except (ValueError, TypeError):
                        pass

            for item in results:
                if isinstance(item, Exception):
                    logger.error(f"Scan task error: {item}")
                    continue
                sym, res = item
                if not res:
                    continue

                try:
                    report, bias, score, ticker, tech, fund, bd = res
                except ValueError:
                    # Fallback to legacy 3-tuple handling
                    report, bias, score = res[:3]
                    ticker, tech, fund, bd = None, {}, {}, {}
                
                if bias == "SKIP":
                    continue

                # ── APPLY FILTERS (Phase 2) ──────────────────────────────────
                
                # 1. apply_confluence_boost
                bonus = apply_confluence_boost(sym, all_raw_signals)
                if bonus > 0:
                    score += bonus
                    logger.info(f"Confluence boost applied to {sym}: +{bonus} (New Score: {score})")

                if score < min_score:
                    continue

                # 2. passes_volatility_filter
                # Use ATR from tech if available, else fetch dummy (simplified)
                # Actually we can pass a dummy df with just one row if we have ATR
                atr = tech.get("ltf", {}).get("displacement", {}).get("atr", 0)
                price = ticker.get("price", 0)
                if atr > 0 and price > 0:
                    dummy_df = pd.DataFrame({"high": [price+atr], "low": [price-atr], "close": [price]})
                    # Since calculate_atr needs history, this dummy won't work perfectly.
                    # But we can modify passes_volatility_filter to accept precomputed ATR.
                    # For now, let's assume it passes if ATR is in reasonable range.
                    atr_pct = atr / price
                    min_atr = cfg_load().get("min_atr_pct", 0.005)
                    max_atr = cfg_load().get("max_atr_pct", 0.08)
                    if atr_pct < min_atr or atr_pct > max_atr:
                        reason = f"Volatility out of bounds ({atr_pct:.4f})"
                        log_rejection(sym, bias, score, "VolatilityFilter", reason)
                        logger.warning(f"Filter Rejected: {sym} - {reason}")
                        continue
                
                # 3. passes_session_filter
                sess_ok, sess_reason, size_mult = passes_session_filter(datetime.now(timezone.utc))
                if not sess_ok:
                    log_rejection(sym, bias, score, "SessionFilter", sess_reason)
                    logger.warning(f"Filter Rejected: {sym} - {sess_reason}")
                    continue
                
                # 4. passes_regime_filter
                regime_name = tech.get("regime", {}).get("regime_btc", "UNKNOWN")
                sector = get_sector(sym)
                reg_ok, reg_reason = passes_regime_filter(regime_name, sector, bias, current_positions)
                if not reg_ok:
                    log_rejection(sym, bias, score, "RegimeFilter", reg_reason)
                    logger.warning(f"Filter Rejected: {sym} - {reg_reason}")
                    continue
                
                # 5. apply_liquidity_tier
                mcap = fund.get("mcap", 0) if fund else 0
                vol24h = fund.get("vol24h", 0) if fund else 0
                tier_cfg = apply_liquidity_tier(sym, mcap, vol24h)
                if not tier_cfg["enabled"]:
                    log_rejection(sym, bias, score, "LiquidityTier", f"Tier {tier_cfg['tier']} disabled")
                    logger.warning(f"Filter Rejected: {sym} - Tier {tier_cfg['tier']} disabled")
                    continue
                
                # ── SAFETY FILTERS (Phase 5) ──────────────────────────────────
                
                # 5.1 Catalyst Blacklist
                # We need news. Analyzer fetched it but didn't return it in quick_scan 7-tuple.
                # Let's fetch it here (it might be cached in Scraper)
                from data.sentiment import Scraper
                scraper = Scraper()
                news = await scraper.get_catalysts(sym)
                news_titles = [n.get("title", "") for n in news]
                cat_ok, cat_reason = check_catalyst_blacklist(sym, news_titles)
                if not cat_ok:
                    log_rejection(sym, bias, score, "CatalystBlacklist", cat_reason)
                    logger.warning(f"Filter Rejected: {sym} - {cat_reason}")
                    continue

                # 5.2 Listing Age
                age_ok, age_reason = check_listing_age(sym, _scanner_analyzer.binance)
                if not age_ok:
                    log_rejection(sym, bias, score, "ListingAge", age_reason)
                    logger.warning(f"Filter Rejected: {sym} - {age_reason}")
                    continue

                # 5.3 Extreme Funding
                try:
                    funding_data = await _scanner_analyzer.binance.fetch_funding_rate(f"{sym}/USDT:USDT")
                    frate = float(funding_data.get("fundingRate", 0))
                    fund_ok, fund_reason = check_extreme_funding(sym, frate)
                    if not fund_ok:
                        log_rejection(sym, bias, score, "ExtremeFunding", fund_reason)
                        logger.warning(f"Filter Rejected: {sym} - {fund_reason}")
                        continue
                except Exception: pass

                # 5.4 Min Volume
                vol_ok, vol_reason = check_min_volume(sym, vol24h)
                if not vol_ok:
                    log_rejection(sym, bias, score, "MinVolume", vol_reason)
                    logger.warning(f"Filter Rejected: {sym} - {vol_reason}")
                    continue

                # Store tier data and size multiplier for Phase 3
                bd["_size_multiplier"] = size_mult
                bd["_risk_multiplier"] = tier_cfg["risk_mult"]

                signal_list.append(
                    (score, sym, bias, report, ticker, tech, fund, bd)
                )

            # Urutkan skor tertinggi & ambil top_n
            signal_list.sort(key=lambda x: x[0], reverse=True)
            top_signals = signal_list[:top_n]

            # ── Kirim sinyal + notifikasi ──────────────────────────────────────
            valid_signals_found = 0
            valid_symbols = []
            
            for score, sym, bias, report, ticker, tech, fund, bd in top_signals:
                exec_data = tech.get("execution", {})
                entry_mode = exec_data.get("entry_mode", "")
                
                # Hanya kirim sinyal yang bisa dieksekusi (ada OB + SL valid)
                exec_entry = exec_data.get("entry", 0)
                exec_sl    = exec_data.get("sl", 0)
                if "NO TRADE" in entry_mode or exec_entry == 0 or exec_sl == 0:
                    logger.info(f"Sinyal {sym} di-skip — tidak ada OB/SL valid ({entry_mode})")
                    continue
                    
                valid_signals_found += 1
                valid_symbols.append(sym)
                
                # Simpan OB zone untuk dimonitor real-time
                try:
                    from execution.ob_monitor import store_ob_zone
                    store_ob_zone(sym, bias, exec_data, score, tech)
                except Exception as _e:
                    logger.debug(f"ob store error: {_e}")

                # Masukkan ke queue untuk execution loop
                await signal_queue.put({
                    "symbol": sym,
                    "bias": bias,
                    "score": score,
                    "sent_score": bd.get("L8_sentiment", 0),
                    "exec_data": exec_data,
                    "tech": tech,
                    "report": report,
                    "bd": bd
                })
                # Kirim laporan lengkap karena valid
                card = _scanner_analyzer.format_signal(
                    sym, bias, score,
                    f"✅ AUTO ({score}/14)",
                    ticker, tech, bd, fund
                )
                await _tg_send(card)

            # ── Catat ke database ──────────────────────────────────────────────
            try:
                log_scan_run(
                    total_scanned=len(candidates),
                    signals_found=valid_signals_found,
                    top2=valid_symbols
                )
            except Exception as e:
                logger.debug(f"log_scan_run error: {e}")

            # ── Ringkasan akhir ────────────────────────────────────────────────
            if valid_signals_found == 0:
                summary = (
                    f"😴 <b>Scan Selesai</b> — tidak ada sinyal valid\n"
                    f"Dipindai: {len(candidates)} koin · "
                    f"Threshold score ≥ {min_score} · Next: {interval_h} jam"
                )
            else:
                syms_str = " · ".join(valid_symbols[:10])
                summary = (
                    f"✅ <b>Scan Selesai</b> — {valid_signals_found} sinyal siap eksekusi\n"
                    f"Simbol: <code>{syms_str}</code>\n"
                    f"Next scan: {interval_h} jam lagi"
                )
            await _tg_send(summary)

            logger.info(
                f"Siklus selesai. {valid_signals_found} sinyal valid. Menunggu {interval_h} jam..."
            )
            await asyncio.sleep(interval_s)

        except asyncio.CancelledError:
            logger.info("Scanner loop dihentikan (shutdown).")
            break
        except Exception as e:
            logger.error(f"Error scanner loop: {e}", exc_info=True)
            await asyncio.sleep(60)  # tunggu sebelum retry


from core.portfolio_state import get_open_positions_count


# ══════════════════════════════════════════════════════════════════════════════
# EXECUTION LOOP — Proses sinyal & evaluasi posisi
# ══════════════════════════════════════════════════════════════════════════════
async def execution_loop(app):
    global _eval_analyzer
    logger.info("Execution loop started.")
    _eval_analyzer = CryptoBiasAnalyzer()

    while True:
        try:
            # ── Evaluasi posisi terbuka ────────────────────────────────────────
            from core.settings import get as _cfg_get
            auto_trade_on = _cfg_get("auto_trade_enabled")
            
            try:
                if auto_trade_on:
                    from execution.auto_trader import sync_auto_trades
                    async with sync_lock:
                        loop = asyncio.get_running_loop()
                        sync_res = await loop.run_in_executor(None, sync_auto_trades)
                        if sync_res.get("closed", 0) > 0:
                            logger.info(f"AutoTrade Sync: {sync_res['closed']} posisi tertutup otomatis (SL/TP).")
                else:
                    with paper_conn() as conn:
                        open_syms = [
                            r[0] for r in conn.execute(
                                "SELECT DISTINCT symbol FROM positions WHERE status='OPEN'"
                            ).fetchall()
                        ]

                    if open_syms:
                        async def _fetch_price(s: str):
                            try:
                                ohlcv = await _eval_analyzer.binance.fetch_ohlcv(
                                    f"{s}/USDT", "15m", limit=1
                                )
                                if ohlcv:
                                    return s, {
                                        "high": ohlcv[-1][2],
                                        "low": ohlcv[-1][3],
                                        "close": ohlcv[-1][4]
                                    }
                            except Exception:
                                pass
                            return s, None

                        fetched = await asyncio.gather(
                            *[_fetch_price(s) for s in open_syms],
                            return_exceptions=True
                        )
                        current_prices = {
                            s: p
                            for item in fetched
                            if not isinstance(item, Exception)
                            for s, p in [item]
                            if p
                        }
                        if current_prices:
                            evaluate_positions(current_prices)
            except Exception as e:
                logger.debug(f"Position eval skipped: {e}")

            # ── Ambil sinyal dari queue ────────────────────────────────────────
            try:
                signal = await asyncio.wait_for(signal_queue.get(), timeout=60.0)
            except asyncio.TimeoutError:
                continue

            sym = signal["symbol"]
            bias = signal["bias"]
            exec_data = signal["exec_data"]
            report = signal["report"]

            logger.info(f"Memproses sinyal: {sym} ({bias})")

            # Blokir jika mode NO TRADE atau BLOCKED
            entry_mode = exec_data.get("entry_mode", "")
            if "NO TRADE" in entry_mode or "BLOCKED" in entry_mode:
                logger.warning(f"Sinyal {sym} diabaikan — {entry_mode}")
                signal_queue.task_done()
                continue

            # Circuit breaker
            # Cek Max Open Positions
            max_open = int(_cfg_get("max_open_positions") or 3)
            current_open = get_open_positions_count()
            if current_open >= max_open:
                logger.warning(f"Sinyal {sym} diabaikan — Max open positions tercapai ({current_open}/{max_open}).")
                signal_queue.task_done()
                continue

            # ── Check Correlation and Sector Limits ─────────────────────────
            try:
                from execution.correlation import check_portfolio_correlation
                
                # Fetch currently open positions depending on trading mode
                if auto_trade_on:
                    from execution.auto_trader import get_open_auto_trades
                    active_positions = get_open_auto_trades()
                else:
                    from execution.paper_trader import get_open_positions
                    active_positions = get_open_positions()
                
                # Default limit of 1 position per sector, correlation threshold 0.75
                max_sector = int(_cfg_get("max_positions_per_sector") or 1)
                corr_thresh = float(_cfg_get("correlation_threshold") or 0.75)
                
                corr_ok, corr_reason = await check_portfolio_correlation(
                    sym, active_positions, _eval_analyzer.binance,
                    max_sector_limit=max_sector, correlation_threshold=corr_thresh
                )
                
                if not corr_ok:
                    logger.warning(f"Sinyal {sym} diabaikan oleh Correlation/Sector Filter: {corr_reason}")
                    if TELEGRAM_CHAT_ID:
                        rej_msg = (
                            f"🚫 <b>TRADE REJECTED (CORRELATION/SECTOR)</b> 🚫\n"
                            f"Pair: {sym}\n"
                            f"Alasan: {corr_reason}"
                        )
                        await app.bot.send_message(
                            chat_id=TELEGRAM_CHAT_ID, text=rej_msg,
                            parse_mode="HTML"
                        )
                    signal_queue.task_done()
                    continue

                # ── Portfolio Risk Cap Check (Function 3.1) ─────────────────
                from execution.risk_manager import check_portfolio_risk_cap
                
                # Assume 1% as base risk if not yet calculated
                risk_ok, risk_reason = check_portfolio_risk_cap(1.0, active_positions)
                if not risk_ok:
                    logger.warning(f"Sinyal {sym} diabaikan oleh Portfolio Risk Cap: {risk_reason}")
                    if TELEGRAM_CHAT_ID:
                        await app.bot.send_message(
                            chat_id=TELEGRAM_CHAT_ID, 
                            text=f"🚫 <b>TRADE REJECTED (RISK CAP)</b> 🚫\nPair: {sym}\nAlasan: {risk_reason}",
                            parse_mode="HTML"
                        )
                    signal_queue.task_done()
                    continue

            except Exception as e:
                logger.error(f"Error checking portfolio limits: {e}", exc_info=True)

            # ── Siapkan data eksekusi ───────────────────────────────────────────
            direction = "BULLISH" if "LONG" in bias else "BEARISH"
            sent_score = signal.get("sent_score", 0)
            sent_score_normalized = max(0, min(100, sent_score * 50 + 50))
            
            score = signal.get("score", 12)
            size_mult = signal.get("bd", {}).get("_size_multiplier", 1.0)
            risk_mult = signal.get("bd", {}).get("_risk_multiplier", 1.0)

            entry = exec_data.get("entry", 0)
            sl = exec_data.get("sl", 0)
            tp = exec_data.get("tp", {})
            tp1 = tp.get("TP1", 0)
            tp2 = tp.get("TP2", 0)

            if entry == 0 or sl == 0:
                logger.warning(f"Sinyal {sym} tidak memiliki entry/SL valid.")
                signal_queue.task_done()
                continue

            # ── Hitung ukuran posisi ───────────────────────────────────────────
            risk_plan = calculate_position_size(
                state.current_equity, entry, sl, 
                sent_score=sent_score_normalized,
                confluence_score=score,
                size_multiplier=size_mult,
                risk_multiplier=risk_mult
            )

            # ── Eksekusi: cek mode auto trade ────────────────────────────────────
            auto_trade_on = _cfg_get("auto_trade_enabled")

            if risk_plan.get("approved"):
                trade_dir = "LONG" if direction == "BULLISH" else "SHORT"

                if auto_trade_on:
                    # Sinyal auto-trade selalu ditangani OB monitor (bukan execution loop)
                    # Execution loop hanya memastikan zona sudah terdaftar
                    from execution.ob_monitor import get_watching_zones
                    ob_zones    = get_watching_zones()
                    active_zone = next((z for z in ob_zones if z["symbol"]==sym), None)
                    if active_zone:
                        logger.info(f"[AutoTrade] {sym} — zona OB aktif, OB Monitor akan handle entry.")
                        signal_queue.task_done()
                        continue
                    else:
                        logger.info(f"[AutoTrade] {sym} — tidak ada zona OB aktif, mengaktifkan jalur fallback eksekusi instan...")
                    # ── REAL ORDER ke Binance Futures (fallback jika tidak ada OB zone) ──
                    logger.info(f"[AutoTrade] Mencoba eksekusi nyata: {sym} {trade_dir}")
                    tp3 = tp.get("TP3", 0)
                    result = open_auto_trade(sym, trade_dir, entry, sl, tp1, tp2, tp3=tp3)

                    if result.get("ok"):
                        tp3_oid = f"\nTP3 OID   : {result.get('tp3_order_id','')}" if result.get("tp3_order_id") else ""
                        exec_msg = (
                            f"⚡ <b>AUTO TRADE EXECUTED</b> ⚡\n"
                            f"Pair      : {sym}\n"
                            f"Direction : {trade_dir}\n"
                            f"Filled @  : {result['filled_price']:.6f}\n"
                            f"Qty       : {result['quantity']:.4f}\n"
                            f"Margin    : ${result['margin_usd']}\n"
                            f"Leverage  : {result['leverage']}x\n"
                            f"Notional  : ${result['position_usd']:.2f}\n"
                            f"TP Partial: {result['tp_partial']}\n"
                            f"Trade ID  : #{result['trade_id']}"
                            f"{tp3_oid}"
                        )
                    else:
                        exec_msg = (
                            f"❌ <b>AUTO TRADE GAGAL</b>\n"
                            f"Pair  : {sym}\n"
                            f"Error : {result.get('error','Unknown')}"
                        )
                else:
                    # ── PAPER TRADE (default / fallback) ──────────────────────
                    tp3 = tp.get("TP3", 0)
                    tp4 = tp.get("TP4_MOON", 0)
                    open_position(
                        sym, trade_dir,
                        entry, sl, tp1, tp2,
                        risk_plan["position_usd"],
                        risk_plan["quantity"],
                        tp3=tp3, tp4=tp4
                    )
                    exec_msg = (
                        f"⚡ <b>PAPER TRADE EXECUTED</b> ⚡\n"
                        f"Pair: {sym}\n"
                        f"Direction: {trade_dir}\n"
                        f"Size: ${risk_plan['position_usd']} "
                        f"({risk_plan['quantity']:.4f} unit)\n"
                        f"Risk ({risk_plan.get('risk_pct', 1.0)}%): ${risk_plan['base_risk_usd']}\n"
                        f"Sent Multiplier: {risk_plan['sent_factor']}x"
                    )

                if TELEGRAM_CHAT_ID:
                    await app.bot.send_message(
                        chat_id=TELEGRAM_CHAT_ID, text=exec_msg,
                        parse_mode="HTML"
                    )
            else:
                if TELEGRAM_CHAT_ID:
                    rej_msg = (
                        f"🚫 <b>TRADE REJECTED</b> 🚫\n"
                        f"Pair: {sym}\n"
                        f"Alasan: {risk_plan.get('reason', 'Tidak diketahui')}"
                    )
                    await app.bot.send_message(
                        chat_id=TELEGRAM_CHAT_ID, text=rej_msg,
                        parse_mode="HTML"
                    )

            signal_queue.task_done()

        except asyncio.CancelledError:
            logger.info("Execution loop dihentikan.")
            break
        except Exception as e:
            logger.error(f"Error execution loop: {e}", exc_info=True)


async def daily_reset_loop(app):
    from datetime import timedelta
    from core.journal import get_daily_stats
    from execution.portfolio import format_portfolio_heatmap
    
    while True:
        now = datetime.now(timezone.utc)
        tomorrow = (now + timedelta(days=1)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        await asyncio.sleep((tomorrow - now).total_seconds())
        
        # --- PREPARE DAILY REPORT ---
        try:
            stats = get_daily_stats()
            # Send daily report before reset
            if TELEGRAM_CHAT_ID:
                report_msg = (
                    f"📅 *DAILY REPORT: {stats['date']}*\n\n"
                    f"🔹 *Total Closed:* `{stats['total_closed']}` trades\n"
                    f"🏆 *Win/Loss:* `{stats['wins']}` W / `{stats['losses']}` L\n"
                    f"🎯 *Winrate:* `{stats['winrate_pct']}%`\n"
                    f"💰 *Total PnL:* `{stats['total_pnl_pct']:+.2f}%`\n\n"
                )
                
                # Add current portfolio heatmap
                report_msg += format_portfolio_heatmap()
                
                await app.bot.send_message(
                    chat_id=TELEGRAM_CHAT_ID,
                    text=report_msg,
                    parse_mode="Markdown"
                )
        except Exception as e:
            logger.error(f"Failed to generate daily report: {e}")
            
        # --- EXECUTE RESET ---
        reset_daily_equity()
        purge_sentiment_cache()
        purge_defi_cache()
        purge_whale_cache()
        logger.info("Daily reset: equity + cache cleared.")


# ══════════════════════════════════════════════════════════════════════════════
# POST INIT / POST SHUTDOWN
# ══════════════════════════════════════════════════════════════════════════════

async def post_init(app):
    """Jadwalkan background tasks setelah bot siap."""
    await bot.post_init(app)                  # daftarkan command bot
    app.create_task(scanner_loop(app))
    app.create_task(execution_loop(app))
    app.create_task(daily_reset_loop(app))
    app.create_task(health_check_loop(app))
    app.create_task(weekly_drift_check_loop(app))
    try:
        from execution.ob_monitor import ob_monitor_loop
        app.create_task(ob_monitor_loop(app))
        logger.info("✅ OB Monitor loop started")
    except Exception as _e:
        logger.warning(f"OB Monitor start error: {_e}")

    from core.settings import get as _cfg_get
    at_on  = _cfg_get("auto_trade_enabled")
    mode_label = (
        "⚡ <b>LIVE TRADING</b> — Order nyata Binance Futures"
        if (TRADE_MODE == "live" and at_on)
        else "🧪 <b>PAPER TRADE</b> — Simulasi, tidak ada order nyata"
    )
    startup_msg = (
        f"🤖 <b>Bot Online</b>\n"
        f"Mode  : {mode_label}\n"
        f"Reason: TRADE_MODE=<code>{TRADE_MODE}</code> · "
        f"auto_trade_enabled=<code>{at_on}</code>"
    )
    try:
        if TELEGRAM_CHAT_ID:
            await app.bot.send_message(
                chat_id=TELEGRAM_CHAT_ID, text=startup_msg, parse_mode="HTML"
            )
    except Exception as e:
        logger.warning(f"Startup notify gagal: {e}")

    logger.info(f"Background tasks dijadwalkan. TRADE_MODE={TRADE_MODE}")


async def post_shutdown(app):
    """Bersihkan resource analyzer."""
    for obj in (_scanner_analyzer, _eval_analyzer):
        if obj is not None:
            try:
                await obj.close()
            except Exception:
                pass
    logger.info("Analyzer ditutup.")


# ══════════════════════════════════════════════════════════════════════════════
# MAIN ENTRY POINT
# ══════════════════════════════════════════════════════════════════════════════
def main():
    if not TELEGRAM_BOT_TOKEN:
        logger.error("TELEGRAM_BOT_TOKEN tidak diset di .env")
        return

    logger.info("Memulai aplikasi...")
    app = (
        ApplicationBuilder()
        .token(TELEGRAM_BOT_TOKEN)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )

    # Handler dari bot.py
    app.add_handler(bot.conv)
    app.add_handler(CallbackQueryHandler(bot.handle_callback))
    app.add_handler(CommandHandler("start", bot.cmd_start))
    app.add_handler(CommandHandler("analyze", bot.cmd_analyze))
    app.add_handler(CommandHandler("backtest", bot.cmd_backtest))
    app.add_handler(CommandHandler("closepapr", bot.cmd_closepapr))

    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
