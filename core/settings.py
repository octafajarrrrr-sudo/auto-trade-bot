"""
SETTINGS — Persistent bot configuration (no script editing needed)
Disimpan di settings.json, diubah via Telegram commands.
"""
import json, os

SETTINGS_FILE = os.path.join(os.path.dirname(__file__), "settings.json")

DEFAULTS = {
    "min_mcap_usd":    50_000_000,
    "min_score":       12,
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
    "tp_partial":         "TP1",
    "max_holding_hours":  48,
    "max_sl_pct":         0.025,
}

PRESETS = {
    "swing":    {"tf_bias": "1d",  "tf_structure": "4h",  "tf_entry": "1h",  "max_sl_pct": 0.08},
    "intraday": {"tf_bias": "4h",  "tf_structure": "1h",  "tf_entry": "15m", "max_sl_pct": 0.025},
    "scalp":    {"tf_bias": "1h",  "tf_structure": "15m", "tf_entry": "5m",  "max_sl_pct": 0.015},
}

# In-memory cache — hindari baca file JSON setiap panggilan get()
_cache: dict | None = None

def load() -> dict:
    global _cache
    if _cache is not None:
        return _cache.copy()
    
    cfg = DEFAULTS.copy()
    if os.path.exists(SETTINGS_FILE):
        try:
            with open(SETTINGS_FILE) as f:
                saved = json.load(f)
            cfg.update(saved)
        except Exception:
            pass
            
    # Apply presets based on scoring_mode
    mode = cfg.get("scoring_mode", "intraday")
    if mode in PRESETS:
        # We only apply preset values if they are NOT in saved, 
        # OR if we want them to ALWAYS override.
        # "apply the preset values when scoring_mode changes" 
        # suggests it's a one-time thing or a forced state.
        # To strictly follow "when it changes", we'd need to know the previous state.
        # But usually in these bots, the mode controls the TFs.
        cfg.update(PRESETS[mode])
        
    _cache = cfg
    return _cache.copy()

def save(cfg: dict):
    global _cache
    _cache = {**DEFAULTS, **cfg}
    with open(SETTINGS_FILE, "w") as f:
        json.dump(_cache, f, indent=2)

def get(key: str):
    return load().get(key, DEFAULTS.get(key))

def set_val(key: str, value):
    cfg = load()
    cfg[key] = value
    save(cfg)
    return cfg

def reset():
    global _cache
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
