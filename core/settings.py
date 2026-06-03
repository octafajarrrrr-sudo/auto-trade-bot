"""
SETTINGS — Persistent bot configuration (no script editing needed)
Disimpan di settings.json, diubah via Telegram commands.
"""
import json, os, threading

SETTINGS_FILE = os.path.join(os.path.dirname(__file__), "settings.json")

DEFAULTS = {
    "min_mcap_usd":    50_000_000,
    "min_score":       13,  # Tuned from run_20260603_104613. Was 12. Top config improved WR.
    "mod_score":       8,
    "scan_interval_h": 4,
    "top_n_signals":   2,
    "tf_bias":         "4h",
    "tf_structure":    "1h",
    "tf_entry":        "15m",
    "tf_regime":       "1d",
    "max_results":     100,
    "mode":            "intraday",
    "scoring_mode":    "intraday",
    "trade_mode":      "paper",

    # ── Auto Trade ───────────────────────────────────────────────
    "auto_trade_enabled": False,
    "max_open_positions": 3,
    "max_positions_per_sector": 1,
    "correlation_threshold": 0.75,
    "margin_type":        "percentage",
    "margin_value":       5.0,
    "leverage":           5,
    "tp_partial":         "30_30_30_10",  # C2 production default: 30/30/30/10 partial exits
    "max_holding_hours":  48,
    "max_sl_pct":         0.025,  # Confirmed optimal from run_20260603_104613.
    "min_rr":             2.5,    # Was 2.0. Top config improved avg winner R-multiple.

    # ── Paper Trade ──────────────────────────────────────────────
    "paper_slippage_pct":   0.0005,
    "paper_commission_pct": 0.0004,

    # ── Phase 2 filters ──────────────────────────────────────────
    "volatility_filter_enabled": True,
    "min_atr_pct": 0.005,
    "max_atr_pct": 0.08,
    "session_filter_enabled": True,
    "regime_filter_enabled": True,
    "liquidity_tier_enabled": True,
    "trade_tier3": False,
    "confluence_boost_enabled": True,

    # ── Phase 3 position sizing ──────────────────────────────────
    "portfolio_risk_cap_pct": 3.0,
    "dynamic_risk_enabled": True,
    "kelly_sizing_enabled": False,

    # ── Phase 4 — Smart SL Refinement ────────────────────────────
    "adaptive_trailing_enabled": True,
    "time_decay_sl_enabled": True,

    # ── Phase 5 — Safety Filters ─────────────────────────────────
    "catalyst_blacklist_enabled": True,
    "catalyst_blacklist_hours": 24,
    "min_listing_days": 30,
    "min_vol_24h_usd": 5000000,
    "extreme_funding_threshold": 0.001,

    # ── Phase 5c — Weekly Drift Check ────────────────────────────
    "weekly_drift_check_enabled": True,
}

PRESETS = {
    "swing":    {"tf_bias": "1d",  "tf_structure": "4h",  "tf_entry": "1h",  "max_sl_pct": 0.08},
    "intraday": {"tf_bias": "4h",  "tf_structure": "1h",  "tf_entry": "15m", "max_sl_pct": 0.025},
    "scalp":    {"tf_bias": "1h",  "tf_structure": "15m", "tf_entry": "5m",  "max_sl_pct": 0.015},
}

# In-memory cache — hindari baca file JSON setiap panggilan get()
_cache: dict | None = None
_lock = threading.RLock()
_cache_mtime = 0

def load() -> dict:
    global _cache, _cache_mtime
    with _lock:
        current_mtime = 0
        if os.path.exists(SETTINGS_FILE):
            current_mtime = os.path.getmtime(SETTINGS_FILE)
        
        if _cache is not None and current_mtime <= _cache_mtime:
            return _cache.copy()
        
        cfg = DEFAULTS.copy()
        if os.path.exists(SETTINGS_FILE):
            try:
                with open(SETTINGS_FILE) as f:
                    saved = json.load(f)
                cfg.update(saved)
                _cache_mtime = current_mtime
            except Exception:
                pass
                
        # Apply presets based on scoring_mode
        mode = cfg.get("scoring_mode", "intraday")
        if mode in PRESETS:
            cfg.update(PRESETS[mode])
            
        _cache = cfg
        return _cache.copy()

def save(cfg: dict):
    global _cache, _cache_mtime
    with _lock:
        _cache = {**DEFAULTS, **cfg}
        with open(SETTINGS_FILE, "w") as f:
            json.dump(_cache, f, indent=2)
        if os.path.exists(SETTINGS_FILE):
            _cache_mtime = os.path.getmtime(SETTINGS_FILE)

def get(key: str):
    with _lock:
        return load().get(key, DEFAULTS.get(key))

def set_val(key: str, value):
    with _lock:
        cfg = load()
        cfg[key] = value
        save(cfg)
        return cfg

def reset():
    global _cache, _cache_mtime
    with _lock:
        _cache = DEFAULTS.copy()
        save(_cache.copy())
        return _cache.copy()

def summary() -> str:
    cfg  = load()
    at_on = cfg.get("auto_trade_enabled", False)
    at_icon = "🟢 ON" if at_on else "🔴 OFF"
    m_type  = cfg.get("margin_type", "percentage")
    m_val   = cfg.get("margin_value", 5.0)
    margin_disp = f"{m_val}%" if m_type == "percentage" else f"${float(m_val):.0f} USD"
    lev     = cfg.get("leverage", 5)
    mm      = cfg.get("margin_mode", "cross").capitalize()
    tp_p    = cfg.get("tp_partial", "TP1")
    tp_labels = {
        "TP1":      "Partial — 50%@TP1 + 50%@TP2",
        "TP2":      "Partial — 50%@TP2 (sisa manual)",
        "FULL_TP1": "Full — 100%@TP1",
        "FULL_TP2": "Full — 100%@TP2",
        "NONE":     "Manual Exit",
    }
    tp_label = tp_labels.get(tp_p, tp_p)
    mode_cap = cfg["mode"].capitalize()
    tf_line  = f"`{cfg['tf_bias']}` / `{cfg['tf_structure']}` / `{cfg['tf_entry']}`"
    return (
        f"⚙️ *Bot Settings*\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"📊 *Scan & Filter*\n"
        f"Mode       : `{mode_cap}`\n"
        f"Timeframe  : {tf_line}\n"
        f"Regime TF  : `{cfg['tf_regime']}`\n"
        f"Min MCap   : `${cfg['min_mcap_usd']/1e6:.0f}M`\n"
        f"Score      : `≥{cfg['min_score']}` trade · `≥{cfg.get('mod_score',6)}` analisa\n"
        f"Top N      : `{cfg['top_n_signals']}` sinyal · Max `{cfg['max_results']}` koin\n"
        f"Interval   : `{cfg['scan_interval_h']} jam`\n"
        f"\n"
        f"🎯 *Manajemen Posisi*\n"
        f"Max Posisi : `{cfg.get('max_open_positions', 3)}`\n"
        f"\n"
        f"⚡ *Auto Trade*  {at_icon}\n"
        f"Margin     : `{margin_disp}`  ({m_type})\n"
        f"Leverage   : `{lev}x`  |  Mode: `{mm}`\n"
        f"TP Mode    : `{tp_label}`\n"
        f"Max Hold   : `{cfg.get('max_holding_hours', 48)} jam`"
    )
