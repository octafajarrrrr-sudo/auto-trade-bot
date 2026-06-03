"""
Crypto Intraday Bot — Telegram Interface v8
InlineKeyboard dengan sub-menu + ConversationHandler untuk free-text input.
"""
import logging, asyncio
import aiohttp
from telegram import Update, BotCommand, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (ApplicationBuilder, ContextTypes,
                          CommandHandler, CallbackQueryHandler,
                          ConversationHandler, MessageHandler, filters)
from analysis.analyzer import CryptoBiasAnalyzer, MAX_SCORE
from core.config import TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
from core.settings import load as cfg_load, set_val, summary as cfg_summary, reset as cfg_reset, get as cfg_get
from backtest import run_backtest, format_backtest_report
from execution.paper_trader import get_open_positions, get_paper_stats, close_position_manual, open_position
from core.journal import get_full_stats
from execution.auto_trader import (
    get_futures_balance, get_open_auto_trades, get_auto_trade_stats,
    close_auto_trade_manual
)
from execution.portfolio import format_portfolio_heatmap
try:
    from execution.ob_monitor import get_watching_zones, get_ob_summary
    OB_MONITOR_ENABLED = True
except Exception:
    OB_MONITOR_ENABLED = False

logging.basicConfig(format="%(asctime)s - %(levelname)s - %(message)s", level=logging.INFO)
logger = logging.getLogger(__name__)
analyzer = CryptoBiasAnalyzer()

# ConversationHandler states
AWAIT_INPUT = 1

# ── Auth ─────────────────────────────────────────────────────────────────────
def ok(update: Update) -> bool:
    return str((update.effective_user or update.callback_query.from_user).id) == str(TELEGRAM_CHAT_ID)

async def deny(update: Update):
    msg = update.message or (update.callback_query.message if update.callback_query else None)
    if msg: await msg.reply_text("⛔ Akses ditolak.")

# ── Helpers ───────────────────────────────────────────────────────────────────
async def send_long(bot, chat_id, text, parse_mode="Markdown"):
    for i in range(0, max(len(text), 1), 4000):
        await bot.send_message(chat_id=chat_id, text=text[i:i+4000],
                               parse_mode=parse_mode)
        if len(text) > 4000: await asyncio.sleep(0.4)

async def edit_or_new(q, text, kb=None, pm="Markdown"):
    if kb and not isinstance(kb[0], list): kb = [kb]
    markup = InlineKeyboardMarkup(kb) if kb else None
    try:
        await q.edit_message_text(text, reply_markup=markup, parse_mode=pm)
    except Exception:
        await q.message.reply_text(text, reply_markup=markup, parse_mode=pm)

def back(dest): return [InlineKeyboardButton("« Kembali", callback_data=dest)]

# ══════════════════════════════════════════════════════════════════════════════
# KEYBOARD BUILDERS
# ══════════════════════════════════════════════════════════════════════════════

def kb_main():
    return [
        [InlineKeyboardButton("📊 Analisa",        callback_data="m:analyze")],
        [InlineKeyboardButton("⚡ Auto Trade",      callback_data="at:menu"),
         InlineKeyboardButton("📈 Statistik",      callback_data="m:stats")],
        [InlineKeyboardButton("🔬 Backtest",       callback_data="m:backtest"),
         InlineKeyboardButton("🟢 Status Bot",     callback_data="a:status")],
        [InlineKeyboardButton("⚙️ Settings",       callback_data="m:settings")],
    ]

def kb_analyze():
    return [
        [InlineKeyboardButton("🔎 Analisa 1 Koin",      callback_data="a:analyze_ask")],
        [InlineKeyboardButton("🚀 Top N Sinyal",  callback_data="a:scan"),
         InlineKeyboardButton("📋 Semua Sinyal", callback_data="a:scanall")],
        back("m:main"),
    ]

def kb_scan():
    cfg = cfg_load()
    return [
        [InlineKeyboardButton(f"🚀 Top {cfg['top_n_signals']} Sinyal", callback_data="a:scan"),
         InlineKeyboardButton("📋 Semua Sinyal",                        callback_data="a:scanall")],
        [InlineKeyboardButton(f"💰 MCap ≥${cfg['min_mcap_usd']/1e6:.0f}M", callback_data="s:mcap"),
         InlineKeyboardButton(f"🎯 Score ≥{cfg['min_score']}",              callback_data="s:score")],
        back("m:main"),
    ]

def kb_paper():
    return [
        [InlineKeyboardButton("👁 Open Trades",    callback_data="a:paper_list")],
        [InlineKeyboardButton("📊 Statistik",      callback_data="a:paper_stats")],
        [InlineKeyboardButton("✏️ Input Manual",  callback_data="a:paper_manual_ask"),
         InlineKeyboardButton("❌ Tutup Trade",   callback_data="a:paper_close_ask")],
        back("m:main"),
    ]

def kb_backtest():
    cfg = cfg_load()
    return [
        [InlineKeyboardButton("🔬 Run Backtest",   callback_data="a:bt_ask")],
        [InlineKeyboardButton(f"📐 TF: {cfg['tf_bias']}/{cfg['tf_entry']}",
                              callback_data="s:tf")],
        back("m:main"),
    ]

def kb_settings():
    cfg = cfg_load()
    mode_icon = "⚡" if cfg['mode'] == 'intraday' else "📈"
    return [
        [InlineKeyboardButton(f"{mode_icon} Mode: {cfg['mode'].upper()}",
                              callback_data="s:mode")],
        [InlineKeyboardButton(f"⏱ Timeframe: {cfg['tf_bias']}/{cfg['tf_structure']}/{cfg['tf_entry']}",
                              callback_data="s:tf")],
        [InlineKeyboardButton(f"💰 Min MCap: ${cfg['min_mcap_usd']/1e6:.0f}M",
                              callback_data="s:mcap")],
        [InlineKeyboardButton(f"🎯 High: ≥{cfg['min_score']}", callback_data="s:score"),
         InlineKeyboardButton(f"📊 Mod: ≥{cfg.get('mod_score', 6)}", callback_data="s:mod_score")],
        [InlineKeyboardButton(f"📤 Top N: {cfg['top_n_signals']}",
                              callback_data="s:topn"),
         InlineKeyboardButton(f"⏰ Interval: {cfg['scan_interval_h']}h",
                              callback_data="s:interval")],
        [InlineKeyboardButton(f"🔢 Max Posisi: {cfg.get('max_open_positions', 3)}",
                              callback_data="s:max_open")],
        [InlineKeyboardButton("✏️ Input Bebas",   callback_data="s:free"),
         InlineKeyboardButton("↩️ Reset Default", callback_data="a:resetset")],
        back("m:main"),
    ]

def kb_mode():
    cfg = cfg_load()
    tick = lambda m: " ✓" if cfg['mode'] == m else ""
    return [
        [InlineKeyboardButton(f"⚡ Intraday (H4/H1/M15){tick('intraday')}",
                              callback_data="sv:mode:intraday")],
        [InlineKeyboardButton(f"📈 Swing (1D/4H/1H){tick('swing')}",
                              callback_data="sv:mode:swing")],
        back("m:main"),
    ]

def kb_tf():
    return [
        [InlineKeyboardButton("⚡ H4 / H1 / M15",  callback_data="sv:tf:4h:1h:15m")],
        [InlineKeyboardButton("⚡ H4 / H1 / M5",   callback_data="sv:tf:4h:1h:5m")],
        [InlineKeyboardButton("📊 H2 / H1 / M15",  callback_data="sv:tf:2h:1h:15m")],
        [InlineKeyboardButton("📈 1D / 4H / 1H",   callback_data="sv:tf:1d:4h:1h")],
        [InlineKeyboardButton("🔭 1W / 1D / 4H",   callback_data="sv:tf:1w:1d:4h")],
        back("m:settings"),
    ]

def kb_mcap():
    cfg = cfg_load()
    cur = cfg['min_mcap_usd'] / 1e6
    mk = lambda v: f"{'✓ ' if cur==v else ''}${int(v)}M"
    return [
        [InlineKeyboardButton(mk(10),  callback_data="sv:mcap:10"),
         InlineKeyboardButton(mk(30),  callback_data="sv:mcap:30"),
         InlineKeyboardButton(mk(50),  callback_data="sv:mcap:50")],
        [InlineKeyboardButton(mk(100), callback_data="sv:mcap:100"),
         InlineKeyboardButton(mk(300), callback_data="sv:mcap:300"),
         InlineKeyboardButton(mk(500), callback_data="sv:mcap:500")],
        [InlineKeyboardButton("✏️ Input Custom", callback_data="sv:mcap:custom")],
        back("m:settings"),
    ]

def kb_score():
    cfg = cfg_load()
    cur = cfg['min_score']
    mk  = lambda v: f"{'✓' if cur==v else str(v)}"
    return [
        [InlineKeyboardButton(mk(i), callback_data=f"sv:score:{i}") for i in range(6, 11)],
        [InlineKeyboardButton(mk(i), callback_data=f"sv:score:{i}") for i in range(11, MAX_SCORE + 1)],
        [InlineKeyboardButton("✏️ Input Custom", callback_data="sv:score:custom")],
        back("m:settings"),
    ]

def kb_mod_score():
    cfg = cfg_load()
    cur = cfg.get('mod_score', 6)
    mk  = lambda v: f"{'✓' if cur==v else str(v)}"
    return [
        [InlineKeyboardButton(mk(i), callback_data=f"sv:mod_score:{i}") for i in range(3, 8)],
        [InlineKeyboardButton(mk(i), callback_data=f"sv:mod_score:{i}") for i in range(8, MAX_SCORE + 1)],
        [InlineKeyboardButton("✏️ Input Custom", callback_data="sv:mod_score:custom")],
        back("m:settings"),
    ]

def kb_topn():
    cfg = cfg_load()
    cur = cfg['top_n_signals']
    mk  = lambda v: f"{'✓' if cur==v else str(v)}"
    return [
        [InlineKeyboardButton(mk(i), callback_data=f"sv:topn:{i}") for i in range(1, 6)],
        [InlineKeyboardButton(mk(i), callback_data=f"sv:topn:{i}") for i in range(6, 11)],
        back("m:settings"),
    ]

def kb_max_open():
    cfg = cfg_load()
    cur = cfg.get("max_open_positions", 3)
    mk  = lambda v: f"{'✓' if cur==v else str(v)}"
    return [
        [InlineKeyboardButton(mk(i), callback_data=f"sv:max_open:{i}") for i in range(1, 6)],
        [InlineKeyboardButton(mk(i), callback_data=f"sv:max_open:{i}") for i in range(6, 11)],
        [InlineKeyboardButton("✏️ Input Custom", callback_data="fi:max_open")],
        back("m:settings"),
    ]

def kb_interval():
    cfg  = cfg_load()
    cur  = cfg['scan_interval_h']
    mk   = lambda v: f"{'✓ ' if cur==v else ''}{v}h"
    return [
        [InlineKeyboardButton(mk(1),  callback_data="sv:interval:1"),
         InlineKeyboardButton(mk(2),  callback_data="sv:interval:2"),
         InlineKeyboardButton(mk(4),  callback_data="sv:interval:4")],
        [InlineKeyboardButton(mk(6),  callback_data="sv:interval:6"),
         InlineKeyboardButton(mk(8),  callback_data="sv:interval:8"),
         InlineKeyboardButton(mk(12), callback_data="sv:interval:12")],
        [InlineKeyboardButton("✏️ Custom (jam)", callback_data="sv:interval:custom")],
        back("m:settings"),
    ]

def kb_free_settings():
    """Pilih parameter mana yang mau diinput bebas."""
    return [
        [InlineKeyboardButton("💰 Min MCap (juta USD)",        callback_data="fi:mcap"),
         InlineKeyboardButton(f"🎯 Min Score (1-{MAX_SCORE})", callback_data="fi:score")],
        [InlineKeyboardButton(f"📊 Mod Score (1-{MAX_SCORE})", callback_data="fi:mod_score"),
         InlineKeyboardButton("📤 Top N sinyal",               callback_data="fi:topn")],
        [InlineKeyboardButton("⏰ Interval (jam)",              callback_data="fi:interval"),
         InlineKeyboardButton("🔢 Max posisi",                  callback_data="fi:max_open")],
        [InlineKeyboardButton("⏱ Timeframe (bias/str/entry)",  callback_data="fi:tf")],
        back("m:settings"),
    ]

def kb_autotrade():
    cfg     = cfg_load()
    at_on   = cfg.get("auto_trade_enabled", False)
    m_type  = cfg.get("margin_type", "percentage")
    m_val   = cfg.get("margin_value", 5.0)
    lev     = cfg.get("leverage", 5)
    tp_p    = cfg.get("tp_partial", "TP1")
    margin_disp = f"{m_val}%" if m_type == "percentage" else f"${m_val} USD"
    toggle_lbl = "🟢 ON  → Matikan" if at_on else "🔴 OFF → Aktifkan"
    return [
        [InlineKeyboardButton(f"⚡ Auto Trade: {toggle_lbl}",              callback_data="at:toggle")],
        [InlineKeyboardButton(f"💵 Margin: {margin_disp}",                 callback_data="at:margin_value"),
         InlineKeyboardButton("📊 Tipe Margin",                             callback_data="at:margin_type")],
        [InlineKeyboardButton(f"⚙️ Leverage: {lev}x",                      callback_data="at:leverage"),
         InlineKeyboardButton(f"🎯 TP: {cfg.get('tp_partial','TP1')}",      callback_data="at:tp_partial")],
        [InlineKeyboardButton(f"🔀 Margin Mode: {cfg.get('margin_mode','cross').upper()}", callback_data="at:margin_mode"),
         InlineKeyboardButton("📊 OB Watchlist",                            callback_data="at:watchlist")],
        [InlineKeyboardButton("💰 Cek Saldo",                               callback_data="at:balance"),
         InlineKeyboardButton("📋 Live Posisi",                             callback_data="at:positions")],
        [InlineKeyboardButton("🗺 Portfolio Heat Map",                       callback_data="at:portfolio"),
         InlineKeyboardButton(f"⏰ Max Hold: {cfg.get('max_holding_hours',48)}j", callback_data="at:max_hold")],
        back("m:settings"),
    ]
def kb_leverage():
    cfg = cfg_load()
    cur = int(cfg.get("leverage", 5))
    mk  = lambda v: f"{'✓ ' if cur==v else ''}{v}x"
    return [
        [InlineKeyboardButton(mk(1),  callback_data="sv:leverage:1"),
         InlineKeyboardButton(mk(2),  callback_data="sv:leverage:2"),
         InlineKeyboardButton(mk(3),  callback_data="sv:leverage:3"),
         InlineKeyboardButton(mk(5),  callback_data="sv:leverage:5")],
        [InlineKeyboardButton(mk(7),  callback_data="sv:leverage:7"),
         InlineKeyboardButton(mk(10), callback_data="sv:leverage:10"),
         InlineKeyboardButton(mk(15), callback_data="sv:leverage:15"),
         InlineKeyboardButton(mk(20), callback_data="sv:leverage:20")],
        [InlineKeyboardButton(mk(25), callback_data="sv:leverage:25"),
         InlineKeyboardButton(mk(50), callback_data="sv:leverage:50"),
         InlineKeyboardButton(mk(75), callback_data="sv:leverage:75"),
         InlineKeyboardButton(mk(125),callback_data="sv:leverage:125")],
        [InlineKeyboardButton("✏️ Input Custom", callback_data="fi:leverage")],
        back("at:menu"),
    ]

def kb_tp_partial():
    cfg = cfg_load()
    cur = cfg.get("tp_partial", "TP1")
    def mk(v, label): return ("✓ " if cur==v else "") + label
    return [
        [InlineKeyboardButton("── 📊 Partial TP ──", callback_data="noop")],
        [InlineKeyboardButton(mk("TP1", "50%@TP1 + 50%@TP2"), callback_data="sv:tp_partial:TP1")],
        [InlineKeyboardButton(mk("TP2", "50%@TP2 (sisa manual)"), callback_data="sv:tp_partial:TP2")],
        [InlineKeyboardButton("── 🎯 Full TP ──", callback_data="noop")],
        [InlineKeyboardButton(mk("FULL_TP1", "100% di TP1"), callback_data="sv:tp_partial:FULL_TP1"),
         InlineKeyboardButton(mk("FULL_TP2", "100% di TP2"), callback_data="sv:tp_partial:FULL_TP2")],
        [InlineKeyboardButton(mk("NONE", "✋ Manual Exit"), callback_data="sv:tp_partial:NONE")],
        back("at:menu"),
    ]

def kb_margin_type():
    cfg  = cfg_load()
    cur  = cfg.get("margin_type", "percentage")
    mk   = lambda v, label: f"{'✓ ' if cur==v else ''}{label}"
    return [
        [InlineKeyboardButton(mk("percentage", "📊 Persentase (% dari Balance)"),
                              callback_data="sv:margin_type:percentage")],
        [InlineKeyboardButton(mk("usd", "💵 Nilai Tetap (USD)"),
                              callback_data="sv:margin_type:usd")],
        back("at:menu"),
    ]

# ══════════════════════════════════════════════════════════════════════════════
# COMMAND HANDLERS
# ══════════════════════════════════════════════════════════════════════════════


def kb_trade_mode():
    cfg = cfg_load()
    cur = cfg.get("trade_mode", "paper")
    mk  = lambda v, label: label + (" ✓" if cur == v else "")
    return [
        [InlineKeyboardButton(mk("paper", "📝 Paper Trade"), callback_data="sv:trade_mode:paper")],
        [InlineKeyboardButton(mk("live", "💰 Live Trade"), callback_data="sv:trade_mode:live")],
        back("at:menu"),
    ]

def kb_margin_mode():
    cfg = cfg_load()
    cur = cfg.get("margin_mode", "cross")
    mk  = lambda v, label: label + (" ✓" if cur == v else "")
    return [
        [InlineKeyboardButton(mk("cross", "🔀 Cross"), callback_data="sv:margin_mode:cross")],
        [InlineKeyboardButton(mk("isolated", "🔒 Isolated"), callback_data="sv:margin_mode:isolated")],
        back("at:menu"),
    ]

def kb_tp_settings():
    cfg = cfg_load()
    mode = cfg.get("tp_mode", "partial")
    mk = lambda v, label: label + (" ✓" if mode == v else "")
    buttons = [
        [InlineKeyboardButton(mk("partial", "📊 Partial (Persentase)"), callback_data="sv:tp_mode:partial")],
        [InlineKeyboardButton(mk("full", "🎯 Full (Semua di satu TP)"), callback_data="sv:tp_mode:full")],
    ]
    if mode == "partial":
        buttons.append([InlineKeyboardButton("✏️ Set Persentase TP", callback_data="at:tp_pct")])
    elif mode == "full":
        buttons.append([InlineKeyboardButton("🎯 Pilih Target TP", callback_data="at:tp_full")])
    buttons.append(back("at:menu"))
    return buttons

def kb_tp_pct():
    cfg = cfg_load()
    tp1 = cfg.get("tp1_pct", 30)
    tp2 = cfg.get("tp2_pct", 30)
    tp3 = cfg.get("tp3_pct", 40)
    return [
        [InlineKeyboardButton(f"TP1: {tp1}%", callback_data="fi:tp1_pct")],
        [InlineKeyboardButton(f"TP2: {tp2}%", callback_data="fi:tp2_pct")],
        [InlineKeyboardButton(f"TP3: {tp3}%", callback_data="fi:tp3_pct")],
        back("at:tp_settings"),
    ]

def kb_tp_full():
    cfg = cfg_load()
    target = cfg.get("tp_full_target", "TP1")
    mk = lambda v, label: label + (" ✓" if target == v else "")
    return [
        [InlineKeyboardButton(mk("TP1", "🎯 TP1"), callback_data="sv:tp_full_target:TP1")],
        [InlineKeyboardButton(mk("TP2", "🎯 TP2"), callback_data="sv:tp_full_target:TP2")],
        [InlineKeyboardButton(mk("TP3", "🎯 TP3"), callback_data="sv:tp_full_target:TP3")],
        back("at:tp_settings"),
    ]

async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not ok(update): return await deny(update)
    cfg = cfg_load()
    text = (f"⚡ *Crypto Intraday Bot*\n"
            f"Mode: `{cfg['mode']}` · TF: `{cfg['tf_bias']}/{cfg['tf_structure']}/{cfg['tf_entry']}`\n"
            f"Score: `≥{cfg['min_score']}/{MAX_SCORE}` · MCap: `≥${cfg['min_mcap_usd']/1e6:.0f}M`\n\n"
            f"Pilih menu:")
    await update.message.reply_text(text, parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup(kb_main()))

async def cmd_analyze(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not ok(update): return await deny(update)
    if not ctx.args:
        return await update.message.reply_text("Format: `/analyze SOL`", parse_mode="Markdown")
    sym = ctx.args[0].upper()
    await update.message.reply_text(f"🔍 Menganalisis `{sym}`...", parse_mode="Markdown")
    try:
        report = await analyzer.analyze(sym)
        await send_long(ctx.bot, update.effective_chat.id, report)
    except Exception as e:
        logger.error(f"analyze {sym}: {e}")
        await update.message.reply_text(f"❌ Error: {e}")

async def cmd_backtest(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not ok(update): return await deny(update)
    if not ctx.args:
        return await update.message.reply_text("Format: `/backtest SOL`", parse_mode="Markdown")
    sym = ctx.args[0].upper(); cfg = cfg_load()
    await update.message.reply_text(f"🔬 Backtest `{sym}`...", parse_mode="Markdown")
    try:
        r = await run_backtest(analyzer.tech, sym, cfg["tf_bias"], cfg["tf_entry"])
        await send_long(ctx.bot, update.effective_chat.id, format_backtest_report(r, sym))
    except Exception as e:
        await update.message.reply_text(f"❌ {e}")

async def cmd_setmode_trade(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not ok(update): return await deny(update)
    if not ctx.args:
        return await update.message.reply_text("Format: `/setmode_trade paper` atau `/setmode_trade live`", parse_mode="Markdown")
    
    mode = ctx.args[0].lower()
    if mode == "paper":
        set_val("trade_mode", "paper")
        # In live mode, auto_trade_enabled is usually true. In paper mode, it's irrelevant but let's be safe.
        await update.message.reply_text("✅ Trade mode set to *PAPER*.", parse_mode="Markdown")
    elif mode == "live":
        ctx.user_data["pending_live_mode"] = True
        await update.message.reply_text("⚠️ *WARNING:* Switch to LIVE trading with REAL MONEY?\nReply `CONFIRM` to proceed.", parse_mode="Markdown")
    else:
        await update.message.reply_text("❌ Mode tidak dikenal. Gunakan `live` atau `paper`.")


async def cmd_closepapr(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not ok(update): return await deny(update)
    if len(ctx.args) < 2:
        return await update.message.reply_text("Format: `/closepapr <id> <harga>`", parse_mode="Markdown")
    try:
        r = close_position_manual(int(ctx.args[0]), float(ctx.args[1]))
        if not r: return await update.message.reply_text("❌ Trade tidak ditemukan.")
        e = "✅" if r["pnl_pct"] > 0 else "❌"
        await update.message.reply_text(
            f"{e} Trade ditutup · PnL: `{r['pnl_pct']:+.2f}%` ({r['pnl_r']:+.2f}R)",
            parse_mode="Markdown")
    except ValueError:
        await update.message.reply_text("❌ Format salah. Contoh: `/closepapr 3 98000`", parse_mode="Markdown")

async def cmd_portfolio(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not ok(update): return await deny(update)
    await update.message.reply_text(format_portfolio_heatmap(), parse_mode="Markdown")

async def cmd_setfilter(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not ok(update): return await deny(update)
    if len(ctx.args) < 2:
        return await update.message.reply_text("Format: `/setfilter <type> on|off`\nTypes: vol, session, regime, liquidity, confluence", parse_mode="Markdown")
    ftype = ctx.args[0].lower()
    val = ctx.args[1].lower() == "on"
    mapping = {
        "vol": "volatility_filter_enabled", "session": "session_filter_enabled",
        "regime": "regime_filter_enabled", "liquidity": "liquidity_tier_enabled",
        "confluence": "confluence_boost_enabled"
    }
    if ftype in mapping:
        set_val(mapping[ftype], val)
        await update.message.reply_text(f"✅ Filter *{ftype}* set to {'ON' if val else 'OFF'}.", parse_mode="Markdown")
    else:
        await update.message.reply_text(f"❌ Filter type *{ftype}* not recognized.")

async def cmd_setportfolio(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not ok(update): return await deny(update)
    if len(ctx.args) < 2 or ctx.args[0].lower() != "cap":
        return await update.message.reply_text("Format: `/setportfolio cap N` (1-10)", parse_mode="Markdown")
    try:
        val = float(ctx.args[1])
        if not 1 <= val <= 10: raise ValueError
        set_val("portfolio_risk_cap_pct", val)
        await update.message.reply_text(f"✅ Portfolio risk cap set to *{val}%*.", parse_mode="Markdown")
    except ValueError:
        await update.message.reply_text("❌ Nilai harus antara 1 dan 10.")

async def cmd_setdynamic(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not ok(update): return await deny(update)
    if not ctx.args: return await update.message.reply_text("Format: `/setdynamic on|off`", parse_mode="Markdown")
    val = ctx.args[0].lower() == "on"
    set_val("dynamic_risk_enabled", val)
    await update.message.reply_text(f"✅ Dynamic risk set to *{'ON' if val else 'OFF'}*.", parse_mode="Markdown")

from core.settings import get as cfg_get, set_val as set_cfg
from core.journal import get_full_stats
from bt_engine.scheduled import run_weekly_baseline_check, send_drift_alert

# ... (rest of bot.py)

async def cmd_setpartial(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not ok(update): return await deny(update)
    if len(ctx.args) < 1: return await update.message.reply_text("Format: `/setpartial 50_50|30_30_30_10|100_TP1`", parse_mode="Markdown")
    val = ctx.args[0]
    set_cfg("tp_partial", val)
    await update.message.reply_text(f"✅ TP partial mode set to *{val}*.", parse_mode="Markdown")

async def cmd_settrail(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not ok(update): return await deny(update)
    if not ctx.args: return await update.message.reply_text("Format: `/settrail adaptive|fixed`", parse_mode="Markdown")
    val = ctx.args[0].lower() == "adaptive"
    set_cfg("adaptive_trailing_enabled", val)
    await update.message.reply_text(f"✅ Adaptive trailing set to *{'ON' if val else 'OFF'}*.", parse_mode="Markdown")

async def cmd_settimedecay(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not ok(update): return await deny(update)
    if not ctx.args: return await update.message.reply_text("Format: `/settimedecay on|off`", parse_mode="Markdown")
    val = ctx.args[0].lower() == "on"
    set_cfg("time_decay_sl_enabled", val)
    await update.message.reply_text(f"✅ Time-decay SL set to *{'ON' if val else 'OFF'}*.", parse_mode="Markdown")

async def cmd_setblacklist(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not ok(update): return await deny(update)
    if not ctx.args: return await update.message.reply_text("Format: `/setblacklist on|off`", parse_mode="Markdown")
    val = ctx.args[0].lower() == "on"
    set_cfg("catalyst_blacklist_enabled", val)
    await update.message.reply_text(f"✅ Catalyst blacklist set to *{'ON' if val else 'OFF'}*.", parse_mode="Markdown")

async def cmd_setdrift(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not ok(update): return await deny(update)
    if not ctx.args: return await update.message.reply_text("Format: `/setdrift on|off`", parse_mode="Markdown")
    val = ctx.args[0].lower() == "on"
    set_cfg("weekly_drift_check_enabled", val)
    await update.message.reply_text(f"✅ Weekly drift check set to *{'ON' if val else 'OFF'}*.", parse_mode="Markdown")

async def cmd_setbaseline(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not ok(update): return await deny(update)
    # Copy latest summary to baseline.json
    from pathlib import Path
    import shutil
    reports = Path("bt_engine/reports")
    subdirs = sorted([d for d in reports.iterdir() if d.is_dir()], key=os.path.getmtime, reverse=True)
    if not subdirs: return await update.message.reply_text("❌ No reports found.")
    
    latest_summary = subdirs[0] / "summary.json"
    if not latest_summary.exists(): return await update.message.reply_text("❌ Summary not found in latest report.")
    
    with open(latest_summary, "r") as f: summary = json.load(f)
    
    # Save as new baseline
    baseline = {
        "created_at": datetime.now(timezone.utc).isoformat()[:10],
        "metrics": summary[0]["metrics"],
        "config": summary[0]["params"]
    }
    with open("bt_engine/baseline.json", "w") as f: json.dump(baseline, f, indent=2)
    
    await update.message.reply_text("✅ Baseline updated from latest backtest.", parse_mode="Markdown")

async def cmd_backtest_quick(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not ok(update): return await deny(update)
    await update.message.reply_text("⏳ Running quick backtest drift check...")
    report = await asyncio.to_thread(run_weekly_baseline_check)
    if report:
        if report.alert_triggered:
            await send_drift_alert(report)
        else:
            await update.message.reply_text("✅ Drift check passed. No significant drift detected.", parse_mode="Markdown")
    else:
        await update.message.reply_text("❌ Drift check failed.")

async def cmd_metrics(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not ok(update): return await deny(update)
    stats = get_full_stats()
    msg = (
        f"📊 <b>Rolling Performance Metrics</b>\n\n"
        f"WR: {stats['winrate_pct']}% · PF: {stats['profit_factor']}\n"
        f"Expectancy: {stats['expectancy']}R\n"
        f"Total PnL: {stats['total_pnl_pct']}%\n"
        f"Current Streak: {stats['current_streak']}"
    )
    await update.message.reply_text(msg, parse_mode="HTML")


# ══════════════════════════════════════════════════════════════════════════════
# CONVERSATION HANDLER — Free-text input
# ══════════════════════════════════════════════════════════════════════════════

async def conv_entry(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Entry point dari callback — set context dan minta input."""
    q = update.callback_query
    await q.answer()
    if not ok(update): return ConversationHandler.END

    data = q.data  # e.g. "fi:mcap", "a:analyze_ask", "a:bt_ask"
    ctx.user_data["conv_action"] = data
    chat_id = q.message.chat_id

    prompts = {
        "a:analyze_ask":      "Ketik *simbol koin* yang ingin dianalisa:\nContoh: `SOL`",
        "a:bt_ask":           "Ketik *simbol koin* untuk backtest:\nContoh: `SOL`",
        "a:paper_manual_ask": "Ketik *simbol koin* untuk paper trade manual:\nContoh: `ETH`",
        "a:paper_close_ask":  "Ketik *ID trade* dan *harga exit*:\nContoh: `3 98000`",
        "fi:mcap":    "Ketik *minimum Market Cap* dalam juta USD:\nContoh: `75` (artinya $75M)",
        "fi:score":   f"Ketik *minimum score* (1-{MAX_SCORE}):\nContoh: `9`",
        "fi:mod_score": f"Ketik *mod score* (1-{MAX_SCORE}):\nContoh: `6`",
        "fi:topn":    "Ketik *jumlah sinyal top* yang dikirim (1-20):\nContoh: `3`",
        "fi:max_open":"Ketik *maksimal posisi terbuka* (angka):\nContoh: `3`",
        "fi:interval":"Ketik *interval auto-scan* dalam jam (1-24):\nContoh: `4`",
        "fi:tf":      "Ketik *timeframe* dalam format: `bias struktur entry`\nContoh: `4h 1h 15m`",
        "fi:leverage":     "Ketik *leverage* (1-125):\nContoh: `10`",
        "fi:margin_value": "Ketik *nilai margin*:\n• Jika tipe Persentase: contoh `5` (artinya 5% dari balance)\n• Jika tipe USD: contoh `50` (artinya $50 USD tetap)",
    }

    prompt = prompts.get(data, "Ketik nilai:")
    await q.message.reply_text(prompt, parse_mode="Markdown")
    return AWAIT_INPUT

async def conv_receive(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Terima text input dari user dan proses."""
    if not ok(update): return ConversationHandler.END
    
    # Handle CONFIRM for live mode (P1-08)
    if ctx.user_data.get("pending_live_mode") and update.message.text.strip().upper() == "CONFIRM":
        set_val("trade_mode", "live")
        set_val("auto_trade_enabled", True)
        ctx.user_data["pending_live_mode"] = False
        await update.message.reply_text("🚀 *LIVE TRADING ENABLED.* Bot will now execute real orders.", parse_mode="Markdown")
        return ConversationHandler.END

    action = ctx.user_data.get("conv_action", "")
    text   = update.message.text.strip()
    chat_id = update.effective_chat.id

    try:
        # ── Analyze ──────────────────────────────────────────────────────────
        if action == "a:analyze_ask":
            sym = text.upper().replace("/USDT","").replace("USDT","")
            msg = await update.message.reply_text(f"🔍 Menganalisis `{sym}`...", parse_mode="Markdown")
            report = await analyzer.analyze(sym)
            await send_long(ctx.bot, chat_id, report)

        # ── Backtest ─────────────────────────────────────────────────────────
        elif action == "a:bt_ask":
            sym = text.upper().replace("/USDT","").replace("USDT","")
            cfg = cfg_load()
            await update.message.reply_text(f"🔬 Backtest `{sym}` ({cfg['tf_bias']}/{cfg['tf_entry']})...", parse_mode="Markdown")
            r = await run_backtest(analyzer.tech, sym, cfg["tf_bias"], cfg["tf_entry"])
            await send_long(ctx.bot, chat_id, format_backtest_report(r, sym))

        elif action == "a:paper_manual_ask":
            sym = text.upper().replace("/USDT","").replace("USDT","")
            ticker = await analyzer.get_binance_ticker(sym)
            tech   = await analyzer.tech.full_analysis(sym)
            if not ticker or not tech:
                await update.message.reply_text(f"❌ Tidak bisa fetch data untuk {sym}")
            elif "NO TRADE" in tech["execution"]["entry_mode"]:
                await update.message.reply_text(f"⚠️ {sym}: NO TRADE saat ini (tidak ada setup valid)")
            else:
                e = tech["execution"]; tp = e["tp"]
                # Assuming USD size = 10% of $1000 = $100 as default manual
                pos_usd = 100.0
                qty = pos_usd / e["entry"]
                tid = open_position(sym, e["entry_mode"].split()[0],
                    e["entry"], e["sl"], tp["TP1"], tp["TP2"], pos_usd, qty)
                await update.message.reply_text(
                    f"✅ Paper trade `#{tid}` dibuka\n"
                    f"{sym} {e['entry_mode']} @ `{e['entry']:.5f}`\n"
                    f"SL: `{e['sl']:.5f}` TP1: `{tp['TP1']:.5f}`",
                    parse_mode="Markdown")

        # ── Paper close ───────────────────────────────────────────────────────
        elif action == "a:paper_close_ask":
            parts = text.split()
            if len(parts) < 2:
                await update.message.reply_text("❌ Format: `3 98000`", parse_mode="Markdown")
            else:
                tid = int(parts[0]); ep = float(parts[1])
                r = close_position_manual(tid, ep)
                if not r: await update.message.reply_text(f"❌ Trade #{tid} tidak ditemukan.")
                else:
                    e = "✅" if r["pnl_pct"] > 0 else "❌"
                    await update.message.reply_text(
                        f"{e} Trade `#{tid}` ditutup · PnL: `{r['pnl_pct']:+.2f}%`",
                        parse_mode="Markdown")

        # ── Free input settings ────────────────────────────────────────────
        elif action == "fi:mcap":
            val = float(text) * 1_000_000
            if val <= 0: raise ValueError
            set_val("min_mcap_usd", val)
            await update.message.reply_text(f"✅ Min MCap: `${val/1e6:.0f}M`\n\n{cfg_summary()}", parse_mode="Markdown")

        elif action == "fi:score":
            val = int(text)
            if not 1 <= val <= MAX_SCORE: raise ValueError(f"1-{MAX_SCORE}")
            set_val("min_score", val)
            await update.message.reply_text(f"✅ Min Score: `{val}/{MAX_SCORE}`\n\n{cfg_summary()}", parse_mode="Markdown")

        elif action == "fi:mod_score":
            val = int(text)
            if not 1 <= val <= MAX_SCORE: raise ValueError(f"1-{MAX_SCORE}")
            set_val("mod_score", val)
            await update.message.reply_text(f"✅ Mod Score: `{val}/{MAX_SCORE}`\n\n{cfg_summary()}", parse_mode="Markdown")

        elif action == "fi:topn":
            val = int(text)
            if not 1 <= val <= 20: raise ValueError("1-20")
            set_val("top_n_signals", val)
            await update.message.reply_text(f"✅ Top N: `{val}`\n\n{cfg_summary()}", parse_mode="Markdown")

        elif action == "fi:max_open":
            val = int(text)
            if val < 1: raise ValueError("harus >= 1")
            set_val("max_open_positions", val)
            await update.message.reply_text(f"✅ Max Posisi Terbuka: `{val}`\n\n{cfg_summary()}", parse_mode="Markdown")

        elif action == "fi:interval":
            val = int(text)
            if not 1 <= val <= 24: raise ValueError("1-24")
            set_val("scan_interval_h", val)
            await update.message.reply_text(
                f"✅ Interval: `{val}h`\n⚠️ Restart bot agar berlaku.", parse_mode="Markdown")

        elif action == "fi:tf":
            parts = text.lower().split()
            valid = {"1m","3m","5m","15m","30m","1h","2h","4h","6h","8h","12h","1d","3d","1w"}
            if len(parts) < 3 or not all(p in valid for p in parts[:3]):
                raise ValueError(f"Format: bias struktur entry (contoh: 4h 1h 15m)")
            set_val("tf_bias", parts[0]); set_val("tf_structure", parts[1]); set_val("tf_entry", parts[2])
            await update.message.reply_text(
                f"✅ TF: `{parts[0]}/{parts[1]}/{parts[2]}`\n\n{cfg_summary()}", parse_mode="Markdown")

        elif action == "fi:leverage":
            val = int(text)
            if not 1 <= val <= 125: raise ValueError("1-125")
            set_val("leverage", val)
            await update.message.reply_text(
                f"✅ Leverage: `{val}x`\n\n{cfg_summary()}", parse_mode="Markdown")

        elif action == "fi:max_hold":
            val = int(text)
            if not 0 <= val <= 168: raise ValueError("0-168 jam")
            set_val("max_holding_hours", val)
            status = f"`{val} jam`" if val > 0 else "`nonaktif`"
            await update.message.reply_text(f"OK Max Hold: {status}\n\n{cfg_summary()}", parse_mode="Markdown")

        elif action == "fi:margin_value":
            val = float(text)
            if val <= 0: raise ValueError("harus > 0")
            m_type = cfg_get("margin_type")
            if m_type == "percentage" and val > 100:
                raise ValueError("persentase maksimal 100")
            set_val("margin_value", val)
            disp = f"{val}%" if m_type == "percentage" else f"${val} USD"
            await update.message.reply_text(
                f"✅ Margin: `{disp}`\n\n{cfg_summary()}", parse_mode="Markdown")

        elif action == "fi:tp1_pct":
            val = int(text)
            if not 1 <= val <= 99: raise ValueError("1-99")
            set_val("tp1_pct", val)
            await update.message.reply_text(f"✅ TP1 Qty: `{val}%`", parse_mode="Markdown")

        elif action == "fi:tp2_pct":
            val = int(text)
            if not 1 <= val <= 99: raise ValueError("1-99")
            set_val("tp2_pct", val)
            await update.message.reply_text(f"✅ TP2 Qty: `{val}%`", parse_mode="Markdown")

        elif action == "fi:tp3_pct":
            val = int(text)
            if not 1 <= val <= 99: raise ValueError("1-99")
            set_val("tp3_pct", val)
            await update.message.reply_text(f"✅ TP3 Qty: `{val}%`", parse_mode="Markdown")

    except ValueError as e:
        await update.message.reply_text(f"❌ Input tidak valid: {e}\nCoba lagi.", parse_mode="Markdown")
        return AWAIT_INPUT
    except Exception as e:
        logger.error(f"conv_receive error ({action}): {e}")
        await update.message.reply_text(f"❌ Error: {str(e)[:200]}")

    return ConversationHandler.END

async def conv_cancel(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("❌ Dibatalkan.")
    return ConversationHandler.END

# ══════════════════════════════════════════════════════════════════════════════
# CALLBACK HANDLER
# ══════════════════════════════════════════════════════════════════════════════

CONV_TRIGGERS = {"a:analyze_ask","a:bt_ask","a:paper_manual_ask",
                 "a:paper_close_ask","fi:mcap","fi:score","fi:topn","fi:interval","fi:tf",
                 "fi:leverage","fi:margin_value","fi:max_open",
                 "fi:tp1_pct","fi:tp2_pct","fi:tp3_pct","fi:max_hold"}

async def handle_callback(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if not ok(update):
        await q.answer("⛔ Akses ditolak.", show_alert=True); return
    await q.answer()

    d       = q.data
    chat_id = q.message.chat_id
    if d == "noop": return

    # ── Navigation ───────────────────────────────────────────────────────────
    if d == "m:main":
        cfg = cfg_load()
        await edit_or_new(q,
            f"⚡ *Crypto Intraday Bot*\n"
            f"Mode: `{cfg['mode']}` · TF: `{cfg['tf_bias']}/{cfg['tf_structure']}/{cfg['tf_entry']}`\n"
            f"Score: `≥{cfg['min_score']}/{MAX_SCORE}` · MCap: `≥${cfg['min_mcap_usd']/1e6:.0f}M`\n\nPilih menu:",
            kb_main())

    elif d == "m:analyze": await edit_or_new(q, "📊 *Analisa & Scan*\nPilih aksi:", kb_analyze())
    elif d == "m:scan":    await edit_or_new(q, "🔍 *Scan Market*\nPilih aksi:", kb_scan())
    elif d == "m:paper":   await edit_or_new(q, "📝 *Paper Trade*\nPilih aksi:", kb_paper())
    elif d == "m:backtest":await edit_or_new(q, "🔬 *Backtest*\nPilih aksi:", kb_backtest())
    elif d == "m:settings":await edit_or_new(q, f"⚙️ *Settings*\n\n{cfg_summary()}", kb_settings())
    elif d == "m:stats":
        try:
            s  = get_full_stats()
            ps = get_paper_stats()
            try:
                from execution.auto_trader import get_auto_trade_stats
                at = get_auto_trade_stats()
                at_txt = (f"\n\n*Auto Trade*\nOpen:{at.get('open',0)} "
                          f"Win:{at.get('wins',0)} Loss:{at.get('losses',0)} "
                          f"WR:{at.get('winrate_pct',0)}% PnL:${at.get('total_pnl_usd',0):.2f}")
            except Exception: at_txt = ""
            await edit_or_new(q,
                f"📊 *Statistik*\n\n"
                f"*Signals*\nClosed:{s['total_closed']} Win:{s['wins']} Loss:{s['losses']}\n"
                f"WR:{s['winrate_pct']}% · PF:{s['profit_factor']} · Exp:{s['expectancy']:+.2f}%\n"
                f"Running:{s['running_positions']} · Max Streak:{s['max_streak']}\n\n"
                f"*Paper Trade*\nOpen:{ps['open']} WR:{ps['winrate']}% PnL:${ps['total_pnl_usd']}"
                + at_txt,
                back("m:main"))
        except Exception as e:
            await edit_or_new(q, f"❌ Error statistik: {str(e)[:200]}", back("m:main"))

    # ── Settings sub-menus ────────────────────────────────────────────────────
    elif d == "s:mode":     await edit_or_new(q, "⚙️ *Mode Trading*\nPilih:", kb_mode())
    elif d == "s:tf":       await edit_or_new(q, "⚙️ *Timeframe*\nPilih kombinasi:", kb_tf())
    elif d == "s:mcap":     await edit_or_new(q, f"⚙️ *Min MCap*\nSaat ini: `${cfg_get('min_mcap_usd')/1e6:.0f}M`\nPilih:", kb_mcap())
    elif d == "s:score":    await edit_or_new(q, f"⚙️ *Min Score*\nSaat ini: `{cfg_get('min_score')}/{MAX_SCORE}`\nPilih:", kb_score())
    elif d == "s:mod_score":await edit_or_new(q, f"⚙️ *Mod Score*\nSaat ini: `{cfg_get('mod_score', 6)}/{MAX_SCORE}`\nPilih:", kb_mod_score())
    elif d == "s:topn":     await edit_or_new(q, f"⚙️ *Top N*\nSaat ini: `{cfg_get('top_n_signals')}`\nPilih:", kb_topn())
    elif d == "s:max_open": await edit_or_new(q, f"⚙️ *Max Posisi Terbuka*\nSaat ini: `{cfg_get('max_open_positions', 3)}`\nPilih:", kb_max_open())
    elif d == "s:interval": await edit_or_new(q, f"⚙️ *Auto-Scan Interval*\nSaat ini: `{cfg_get('scan_interval_h')}h`\nPilih:", kb_interval())
    elif d == "s:free":     await edit_or_new(q, "✏️ *Input Bebas Settings*\nPilih parameter:", kb_free_settings())

    # ── Set values ────────────────────────────────────────────────────────────
    elif d.startswith("sv:"):
        parts = d.split(":")
        key, val = parts[1], parts[2] if len(parts) > 2 else ""

        if key == "mode":
            set_val("mode", val)
            if val == "intraday":
                for k,v in [("tf_bias","4h"),("tf_structure","1h"),("tf_entry","15m"),("tf_regime","1d")]:
                    set_val(k, v)
            else:
                for k,v in [("tf_bias","1d"),("tf_structure","4h"),("tf_entry","1h"),("tf_regime","1w")]:
                    set_val(k, v)
            await edit_or_new(q, f"✅ Mode → `{val}` + TF preset diterapkan\n\n{cfg_summary()}", back("at:menu"))

        elif key == "tf":
            b,s,e = parts[2], parts[3], parts[4]
            set_val("tf_bias",b); set_val("tf_structure",s); set_val("tf_entry",e)
            await edit_or_new(q, f"✅ TF → `{b}/{s}/{e}`\n\n{cfg_summary()}", back("at:menu"))

        elif key == "mcap":
            if val == "custom":
                ctx.user_data["conv_action"] = "fi:mcap"
                await q.message.reply_text("Ketik *min MCap* dalam juta USD (contoh: `75`):", parse_mode="Markdown")
                ctx.user_data["_in_conv"] = True
            else:
                mv = float(val) * 1_000_000; set_val("min_mcap_usd", mv)
                await edit_or_new(q, f"✅ Min MCap → `${mv/1e6:.0f}M`\n\n{cfg_summary()}", back("at:menu"))

        elif key == "score":
            if val == "custom":
                ctx.user_data["conv_action"] = "fi:score"
                await q.message.reply_text(f"Ketik *min score* (1-{MAX_SCORE}):", parse_mode="Markdown")
                ctx.user_data["_in_conv"] = True
            else:
                set_val("min_score", int(val))
                await edit_or_new(q, f"✅ Min Score → `{val}/{MAX_SCORE}`\n\n{cfg_summary()}", back("at:menu"))

        elif key == "mod_score":
            if val == "custom":
                ctx.user_data["conv_action"] = "fi:mod_score"
                await q.message.reply_text(f"Ketik *mod score* (1-{MAX_SCORE}):", parse_mode="Markdown")
                ctx.user_data["_in_conv"] = True
            else:
                set_val("mod_score", int(val))
                await edit_or_new(q, f"✅ Mod Score → `{val}/{MAX_SCORE}`\n\n{cfg_summary()}", back("at:menu"))

        elif key == "topn":
            set_val("top_n_signals", int(val))
            await edit_or_new(q, f"✅ Top N → `{val}`\n\n{cfg_summary()}", back("at:menu"))

        elif key == "max_open":
            set_val("max_open_positions", int(val))
            await edit_or_new(q, f"✅ Max Posisi Terbuka → `{val}`\n\n{cfg_summary()}", back("m:settings"))

        elif key == "interval":
            if val == "custom":
                ctx.user_data["conv_action"] = "fi:interval"
                await q.message.reply_text("Ketik *interval scan* dalam jam (1-24):", parse_mode="Markdown")
                ctx.user_data["_in_conv"] = True
            else:
                set_val("scan_interval_h", int(val))
                await edit_or_new(q, f"✅ Interval → `{val}h`\n⚠️ Restart bot agar berlaku.", back("m:settings"))

        elif key == "leverage":
            if val == "custom":
                ctx.user_data["conv_action"] = "fi:leverage"
                await q.message.reply_text("Ketik *leverage* (1-125):", parse_mode="Markdown")
                ctx.user_data["_in_conv"] = True
            else:
                lev = int(val)
                set_val("leverage", lev)
                await edit_or_new(q, f"✅ Leverage → `{lev}x`\n\n{cfg_summary()}", back("at:menu"))

        elif key == "tp_partial":
            set_val("tp_partial", val.upper())
            labels = {"TP1":"Partial 50%@TP1+50%@TP2","TP2":"Partial 50%@TP2","FULL_TP1":"Full 100%@TP1","FULL_TP2":"Full 100%@TP2","NONE":"Manual Exit"}
            lbl = labels.get(val.upper(), val.upper())
            await edit_or_new(q, f"✅ TP Mode → `{lbl}`\n\n{cfg_summary()}", back("at:menu"))

        
        elif key == "tp_mode":
            set_val("tp_mode", val)
            mode_label = "Partial" if val == "partial" else "Full"
            await edit_or_new(q, f"🎯 *TP Settings*\n\nMode: {mode_label}", kb_tp_settings())

        elif key == "tp_full_target":
            set_val("tp_full_target", val)
            msg = "🎯 *TP Settings*\n\nTarget Full: " + val
            await edit_or_new(q, msg, kb_tp_settings())

        
        elif key == "trade_mode":
            set_val("trade_mode", val)
            set_val("auto_trade_enabled", val == "live")
            label = "Paper" if val == "paper" else "Live"
            await edit_or_new(q, f"✅ Trade Mode → `{label}`\n\n{cfg_summary()}", back("at:menu"))

        elif key == "margin_mode":
            set_val("margin_mode", val)
            label = "Cross" if val == "cross" else "Isolated"
            await edit_or_new(q, f"✅ Margin Mode → `{label}`\n\n{cfg_summary()}", back("at:menu"))

        elif key == "margin_type":
            set_val("margin_type", val)
            label = "Persentase" if val == "percentage" else "Nilai Tetap (USD)"
            await edit_or_new(q, f"✅ Tipe Margin → `{label}`\n\n{cfg_summary()}", back("at:menu"))

    # ── Actions ────────────────────────────────────────────────────────────────
    elif d == "a:status":
        try:
            await analyzer.binance.fetch_ticker("BTC/USDT")
            bk = "✅"
        except Exception: bk = "❌"
        try:
            async with aiohttp.ClientSession() as sess:
                async with sess.get("https://api.coingecko.com/api/v3/ping", timeout=aiohttp.ClientTimeout(total=4)) as resp:
                    cg = "✅" if resp.status == 200 else "❌"
        except Exception: cg = "❌"
        cfg = cfg_load()
        await edit_or_new(q,
            f"🟢 *Bot Online*\nBinance: {bk} · CoinGecko: {cg}\n"
            f"Mode: `{cfg['mode']}` · TF: `{cfg['tf_bias']}/{cfg['tf_structure']}/{cfg['tf_entry']}`\n"
            f"Score ≥`{cfg['min_score']}/{MAX_SCORE}` · MCap ≥`${cfg['min_mcap_usd']/1e6:.0f}M`",
            back("m:main"))

    elif d == "a:scan":
        await q.message.reply_text("🔍 Memulai scan Futures...", parse_mode="Markdown")
        await _run_scan(ctx.bot, chat_id, full=False)

    elif d == "a:scanall":
        await q.message.reply_text("📡 Memulai full scan...", parse_mode="Markdown")
        await _run_scan(ctx.bot, chat_id, full=True)

    elif d == "a:paper_list":
        trades = get_open_positions()
        if not trades:
            await edit_or_new(q, "📝 Tidak ada paper trade terbuka.", back("m:paper"))
        else:
            lines = ["📝 *Open Paper Trades:*\n"]
            for t in trades:
                icon = "🟢" if t["direction"] == "LONG" else "🔴"
                lines.append(f"{icon} `#{t['id']}` *{t['symbol']}* {t['direction']}\n"
                             f"  Entry:`{t['entry_price']:.5f}` SL:`{t['sl_price']:.5f}` TP1:`{t['tp1_price']:.5f}` Size:`${t['position_usd']:.0f}` PnL:`${t['pnl_usd']:.2f}`")
            await edit_or_new(q, "\n".join(lines), back("m:paper"))

    elif d == "a:paper_stats":
        ps = get_paper_stats()
        await edit_or_new(q,
            f"📊 *Paper Trade Stats*\nOpen:{ps['open']} Closed:{ps['total']}\n"
            f"Win:{ps['wins']} Loss:{ps['losses']} WR:{ps['winrate']}%\n"
            f"Total PnL: ${ps['total_pnl_usd']:.2f}",
            back("m:paper"))

    elif d == "a:resetset":
        cfg_reset()
        await edit_or_new(q, f"✅ Settings direset ke default.\n\n{cfg_summary()}", back("m:settings"))

    # ── Auto Trade Settings ────────────────────────────────────────────────────
    elif d == "at:menu":
        cfg = cfg_load()
        at_on = cfg.get("auto_trade_enabled", False)
        status_text = "🟢 AKTIF" if at_on else "🔴 NON-AKTIF"
        await edit_or_new(q,
            f"⚡ *Auto Trade Settings*\n\n"
            f"Status saat ini: {status_text}\n\n"
            f"Atur margin, leverage, dan titik partial TP\n"
            f"sebelum mengaktifkan auto trade.\n\n"
            f"{cfg_summary()}",
            kb_autotrade())

    elif d == "at:toggle":
        cfg  = cfg_load()
        new_val = not cfg.get("auto_trade_enabled", False)
        set_val("auto_trade_enabled", new_val)
        label = "🟢 DIAKTIFKAN" if new_val else "🔴 DINONAKTIFKAN"
        warning = ("\n\n⚠️ *PERHATIAN:* Auto trade AKTIF.\n"
                   "Bot akan membuka order nyata di Binance Futures\n"
                   "setiap ada sinyal auto-scan yang valid.") if new_val else ""
        await edit_or_new(q,
            f"✅ Auto Trade {label}{warning}\n\n{cfg_summary()}",
            kb_autotrade())

    elif d == "at:margin_type":
        await edit_or_new(q,
            "💵 *Tipe Margin*\n\n"
            "• *Persentase* — Margin dihitung X% dari saldo bebas Futures\n"
            "• *Nilai Tetap (USD)* — Margin selalu X USD per trade\n\n"
            "Pilih tipe:",
            kb_margin_type())

    elif d == "at:margin_value":
        cfg    = cfg_load()
        m_type = cfg.get("margin_type", "percentage")
        disp   = "persentase (contoh: `5` = 5%)" if m_type == "percentage" else "USD (contoh: `50` = $50)"
        ctx.user_data["conv_action"] = "fi:margin_value"
        await q.message.reply_text(
            f"✏️ Ketik *nilai margin* dalam {disp}:", parse_mode="Markdown")
        ctx.user_data["_in_conv"] = True

    elif d == "at:leverage":
        cfg = cfg_load()
        await edit_or_new(q,
            f"⚙️ *Leverage*\nSaat ini: `{cfg.get('leverage', 5)}x`\n\n"
            f"⚠️ Leverage tinggi = risiko lebih besar.\nPilih dengan bijak:",
            kb_leverage())

    elif d == "at:tp_partial":
        await edit_or_new(q,
            "🎯 *TP Partial*\n\n"
            "• *TP1* — Tutup 50% posisi di TP1, sisa 50% di TP2\n"
            "• *TP2* — Tutup 50% posisi di TP2, sisa 50% dipegang (tanpa TP)\n"
            "• *NONE* — Tidak ada TP otomatis, exit manual\n\nPilih:",
            kb_tp_partial())

    
    elif d == "at:trade_mode":
        await edit_or_new(q, "📊 *Trade Mode*\n\nPilih mode trading:", kb_trade_mode())

    elif d == "at:margin_mode":
        await edit_or_new(q, "🔀 *Margin Mode*\n\nPilih tipe margin:", kb_margin_mode())

    elif d == "at:tp_settings":
        await edit_or_new(q, "🎯 *TP Partial*\n\n• *TP1* — Tutup 50% posisi di TP1, sisa 50% di TP2\n• *TP2* — Tutup 50% posisi di TP2, sisa tanpa TP otomatis\n• *NONE* — Tidak ada TP otomatis, exit manual\n\nPilih:", kb_tp_partial())

    elif d == "at:tp_pct":
        await edit_or_new(q, "✏️ *Set Persentase TP*\n\nAtur persentase quantity untuk setiap level TP (total 100%):", kb_tp_pct())

    elif d == "at:tp_full":
        await edit_or_new(q, "🎯 *Pilih Target TP untuk Full Mode*\n\nSeluruh quantity akan dijual di level ini:", kb_tp_full())

    elif d == "at:watchlist":
        lines = ["📋 *OB Watchlist*\n"]
        if OB_MONITOR_ENABLED:
            zones = get_watching_zones()
            if not zones:
                lines.append("_Tidak ada zona yang dipantau_\nAkan muncul setelah scan.")
            else:
                for z in zones[:10]:
                    icon = "🔴" if z["direction"]=="SHORT" else "🟢"
                    dist_info = ""
                    lines.append(
                        f"{icon} *{z['symbol']}* {z['direction']}\n"
                        f"  OB: `{z['ob_low']:.5f}` — `{z['ob_high']:.5f}`\n"
                        f"  Score:`{z['score']}` Str:`{z.get('strength',0)}` "
                        f"[{z['status']}]"
                    )
        else:
            lines.append("⚠️ OB Monitor belum aktif")
        await edit_or_new(q, "\n".join(lines),
            [[InlineKeyboardButton("🔄 Refresh", callback_data="at:watchlist")],
             [InlineKeyboardButton("« Kembali", callback_data="at:menu")]])

    elif d == "at:positions":
        trades = get_open_auto_trades()
        lines  = [f"📊 *Live Posisi* ({len(trades)} open)\n"]
        if not trades:
            lines.append("_Tidak ada posisi terbuka_")
        else:
            try:
                import ccxt
                from core.config import BINANCE_API_KEY, BINANCE_SECRET_KEY
                ex  = ccxt.binanceusdm({"apiKey":BINANCE_API_KEY,"secret":BINANCE_SECRET_KEY,"enableRateLimit":True})
                tks = ex.fetch_tickers([t["symbol"]+"/USDT:USDT" for t in trades])
            except: tks = {}
            phase_map = {0:"🔵 OB SL",1:"🟡 BE",2:"🟢 Trail"}
            for t in trades:
                ep    = float(t["entry_price"]); sl = float(t["sl_price"])
                tp1   = float(t["tp1_price"])
                price = float((tks.get(t["symbol"]+"/USDT:USDT",{})).get("last") or ep)
                pnl   = (price-ep)*float(t["quantity"]) if t["direction"]=="LONG" else (ep-price)*float(t["quantity"])
                phase = phase_map.get(t.get("trail_phase",0),"🔵 OB SL")
                sl_pct = abs(price-sl)/price*100
                lines.append(
                    f"{'🟢' if t['direction']=='LONG' else '🔴'} *{t['symbol']}* {t['direction']}\n"
                    f"  Entry:`{ep:.5f}` Now:`{price:.5f}`\n"
                    f"  SL:`{sl:.5f}`(-{sl_pct:.1f}%) TP1:`{tp1:.5f}`\n"
                    f"  PnL:`${pnl:+.3f}` {phase}"
                )
        await edit_or_new(q, "\n".join(lines),
            [[InlineKeyboardButton("🔄 Refresh", callback_data="at:positions")],
             [InlineKeyboardButton("« Kembali", callback_data="at:menu")]])

    elif d == "at:max_hold":
        ctx.user_data["conv_action"] = "fi:max_hold"
        cur_val = cfg_get("max_holding_hours") or 48
        await q.message.reply_text(f"⏰ *Max Holding Time*\n\nSaat ini: `{cur_val} jam`\n\nKetik jumlah jam (1-168) atau `0` untuk nonaktifkan:", parse_mode="Markdown")
        ctx.user_data["_in_conv"] = True

    elif d == "at:portfolio":
        await edit_or_new(q, format_portfolio_heatmap(), back("at:menu"))


    elif d == "at:balance":
        bal = get_futures_balance()
        if bal.get("ok"):
            m_type = cfg_get("margin_type")
            m_val  = cfg_get("margin_value")
            margin_disp = f"{m_val}%" if m_type == "percentage" else f"${m_val}"
            await edit_or_new(q,
                f"💰 *Saldo Binance Futures*\n\n"
                f"Bebas (Free): `${bal['free_usdt']}`\n"
                f"Total       : `${bal['total_usdt']}`\n\n"
                f"*Per Trade (est.)*\n"
                f"Margin      : `${bal['margin_usd']}` ({margin_disp})\n"
                f"Leverage    : `{bal['leverage']}x`\n"
                f"Notional    : `${bal['position_usd']}`",
                back("at:menu"))
        else:
            await edit_or_new(q,
                f"❌ Gagal ambil saldo:\n`{bal.get('error','Unknown')}`\n\n"
                f"Pastikan BINANCE_API_KEY dan BINANCE_SECRET_KEY sudah diset di .env",
                back("at:menu"))

# ══════════════════════════════════════════════════════════════════════════════
# SCAN LOGIC
# ══════════════════════════════════════════════════════════════════════════════

async def _run_scan(bot, chat_id, full=False):
    cfg       = cfg_load()
    min_mcap  = cfg["min_mcap_usd"]
    top_n     = cfg["top_n_signals"]
    min_score = cfg["min_score"]

    await bot.send_message(chat_id=chat_id,
        text=f"📋 Scan Futures USDT Perp (MCap ≥ `${min_mcap/1e6:.0f}M`)...",
        parse_mode="Markdown")

    try:
        market = await analyzer.scan_market_by_volume(min_vol=min_mcap) # reuse config value temporarily
    except Exception as e:
        await bot.send_message(chat_id=chat_id, text=f"❌ Gagal fetch market: {e}"); return

    if not market:
        await bot.send_message(chat_id=chat_id, text="❌ Tidak ada koin lolos volume filter."); return

    await bot.send_message(chat_id=chat_id,
        text=f"✅ {len(market)} koin lolos → analisis...")

    candidates = []
    _SEM = asyncio.Semaphore(8)

    async def _scan_sym(sym: str, mcap_val):
        async with _SEM:
            try:
                res = await analyzer.quick_scan(sym)
                if not res:
                    return None
                report, direction, score, ticker, tech, fund, bd = res
                if report and direction != "SKIP" and score >= min_score:
                    return (score, sym, report, direction, ticker, tech, fund, bd)
            except Exception as e:
                logger.warning(f"scan {sym}: {e}")
            return None

    tasks   = [_scan_sym(sym, mcap) for sym, mcap in market]
    results = await asyncio.gather(*tasks, return_exceptions=True)
    candidates = [r for r in results if r and not isinstance(r, Exception)]

    candidates.sort(key=lambda x: x[0], reverse=True)

    try:
        from core.journal import log_scan_run
        log_scan_run(len(market), len(candidates), [c[1] for c in candidates[:top_n]])
    except Exception:
        pass

    if not candidates:
        await bot.send_message(chat_id=chat_id, text="😴 Tidak ada sinyal yang lolos threshold."); return

    top = candidates if full else candidates[:top_n]
    await bot.send_message(chat_id=chat_id,
        text=f"🏆 *{len(candidates)} sinyal → menampilkan {'semua' if full else f'top {len(top)}'}:*",
        parse_mode="Markdown")

    for score, sym, report, direction, ticker, tech, fund, bd in top:
        if ticker and tech:
            card = analyzer.format_signal(sym, direction, score,
                f"✅ HIGH ({score}/14)", ticker, tech, bd, fund)
            await send_long(bot, chat_id, card, parse_mode=None)
        else:
            await send_long(bot, chat_id, report)

        await asyncio.sleep(1.5)

    await bot.send_message(chat_id=chat_id,
        text=f"✅ Scan selesai · {len(candidates)} sinyal.", parse_mode="Markdown")

# ══════════════════════════════════════════════════════════════════════════════
# MAIN EXPORTS
# ══════════════════════════════════════════════════════════════════════════════

# ConversationHandler — untuk semua input teks bebas
conv = ConversationHandler(
    entry_points=[CallbackQueryHandler(conv_entry,
        pattern="^(a:analyze_ask|a:bt_ask|a:paper_manual_ask|a:paper_close_ask|fi:.+|at:margin_value)$")],
    states={AWAIT_INPUT: [MessageHandler(filters.TEXT & ~filters.COMMAND, conv_receive)]},
    fallbacks=[CommandHandler("cancel", conv_cancel)],
    per_chat=True,
)

async def post_init(app):
    await app.bot.set_my_commands([
        BotCommand("start",     "Buka menu utama"),
        BotCommand("analyze",   "Analisa koin: /analyze SOL"),
        BotCommand("backtest",  "Backtest: /backtest SOL"),
        BotCommand("portfolio", "Lihat heatmap portofolio"),
        BotCommand("closepapr", "Tutup paper: /closepapr 3 98000"),
        BotCommand("setmode_trade", "Toggle Paper/Live trade"),
        BotCommand("setfilter", "Toggle quality filters"),
        BotCommand("setportfolio", "Set portfolio risk cap"),
        BotCommand("setdynamic", "Toggle dynamic risk sizing"),
        BotCommand("setkelly", "Toggle Kelly sizing"),
        BotCommand("setpartial", "Set TP partial mode"),
        BotCommand("settrail", "Toggle adaptive trailing"),
        BotCommand("settimedecay", "Toggle time-decay SL"),
        BotCommand("setblacklist", "Toggle catalyst blacklist"),
        BotCommand("setdrift", "Toggle weekly drift check"),
        BotCommand("setbaseline", "Update baseline.json"),
        BotCommand("backtest_quick", "Run manual drift check"),
        BotCommand("metrics", "Show performance metrics"),
        BotCommand("cancel",    "Batalkan input"),
    ])

if __name__ == "__main__":
    import asyncio
    from core.config import TELEGRAM_BOT_TOKEN

    app = ApplicationBuilder().token(TELEGRAM_BOT_TOKEN).post_init(post_init).build()

    # Tambahkan handler-handler yang sudah didefinisikan di atas
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("analyze", cmd_analyze))
    app.add_handler(CommandHandler("backtest", cmd_backtest))
    app.add_handler(CommandHandler("portfolio", cmd_portfolio))
    app.add_handler(CommandHandler("closepapr", cmd_closepapr))
    app.add_handler(CommandHandler("setmode_trade", cmd_setmode_trade))
    app.add_handler(CommandHandler("setfilter", cmd_setfilter))
    app.add_handler(CommandHandler("setportfolio", cmd_setportfolio))
    app.add_handler(CommandHandler("setdynamic", cmd_setdynamic))
    app.add_handler(CommandHandler("setkelly", cmd_setkelly))
    app.add_handler(CommandHandler("setpartial", cmd_setpartial))
    app.add_handler(CommandHandler("settrail", cmd_settrail))
    app.add_handler(CommandHandler("settimedecay", cmd_settimedecay))
    app.add_handler(CommandHandler("setblacklist", cmd_setblacklist))
    app.add_handler(CommandHandler("setdrift", cmd_setdrift))
    app.add_handler(CommandHandler("setbaseline", cmd_setbaseline))
    app.add_handler(CommandHandler("backtest_quick", cmd_backtest_quick))
    app.add_handler(CommandHandler("metrics", cmd_metrics))

    # ConversationHandler HARUS di atas CallbackQueryHandler tanpa pattern.
    # Handler diperiksa berurutan — jika handle_callback masuk duluan,
    # ia menangkap SEMUA callback termasuk milik conv → conv tidak pernah mulai.
    app.add_handler(conv)

    # CallbackQueryHandler untuk navigasi menu & aksi (tanpa pattern = tangkap semua sisa)
    app.add_handler(CallbackQueryHandler(handle_callback))

    # Jalankan bot (blocking)
    app.run_polling()