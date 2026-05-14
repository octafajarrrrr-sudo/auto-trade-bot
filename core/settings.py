"""
SETTINGS — Persistent bot configuration (no script editing needed)
Disimpan di settings.json, diubah via Telegram commands.
"""
import json, os

SETTINGS_FILE = os.path.join(os.path.dirname(__file__), "settings.json")

DEFAULTS = {
    "min_mcap_usd":    50_000_000,
    "min_score":       9,
    "mod_score":       6,
    "scan_interval_h": 4,
    "top_n_signals":   2,
    "tf_bias":         "4h",
    "tf_structure":    "1h",
    "tf_entry":        "15m",
    "tf_regime":       "1d",
    "max_results":     100,
    "mode":            "intraday",

    # ── Auto Trade ───────────────────────────────────────────────
    "auto_trade_enabled": False,
    "max_open_positions": 3,
    "margin_type":        "percentage",
    "margin_value":       5.0,
    "leverage":           5,
    "tp_partial":         "TP1",
}

# In-memory cache — hindari baca file JSON setiap panggilan get()
_cache: dict | None = None

def load() -> dict:
    global _cache
    if _cache is not None:
        return _cache.copy()
    if os.path.exists(SETTINGS_FILE):
        try:
            with open(SETTINGS_FILE) as f:
                saved = json.load(f)
            _cache = {**DEFAULTS, **saved}
            return _cache.copy()
        except Exception:
            pass
    _cache = DEFAULTS.copy()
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
    cfg     = load()
    at_on   = cfg.get("auto_trade_enabled", False)
    at_icon = "🟢 ON" if at_on else "🔴 OFF"
    m_type  = cfg.get("margin_type", "percentage")
    m_val   = cfg.get("margin_value", 5.0)
    margin_disp = f"{m_val}%" if m_type == "percentage" else f"${m_val} USD"
    tp_p    = cfg.get("tp_partial", "TP1")
    lev     = cfg.get("leverage", 5)
    _MAX_SCORE = 14
    return (
        f"⚙️ *Bot Settings*\n\n"
        f"Mode         : `{cfg['mode']}`\n"
        f"Min MCap     : `${cfg['min_mcap_usd']/1e6:.0f}M`\n"
        f"High Score   : `≥{cfg['min_score']}` (trade eligible)\n"
        f"Mod Score    : `≥{cfg.get('mod_score', 6)}` (hanya /analyze)\n"
        f"Top N Sinyal : `{cfg['top_n_signals']}`\n"
        f"Max Posisi Terbuka: `{cfg.get('max_open_positions', 3)}`\n"
        f"Auto-Scan    : `setiap {cfg['scan_interval_h']} jam`\n"
        f"Timeframes   :\n"
        f"  Regime  → `{cfg['tf_regime']}`\n"
        f"  Bias    → `{cfg['tf_bias']}`\n"
        f"  Struktur→ `{cfg['tf_structure']}`\n"
        f"  Entry   → `{cfg['tf_entry']}`\n"
        f"Max Koin/Scan: `{cfg['max_results']}`\n\n"
        f"⚡ *Auto Trade*\n"
        f"Status       : {at_icon}\n"
        f"Margin       : `{margin_disp}` ({m_type})\n"
        f"Leverage     : `{lev}x`\n"
        f"TP Partial   : `{tp_p}`"
    )
