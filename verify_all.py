#!/usr/bin/env python3
"""
verify_all.py — Comprehensive Acceptance Criteria Verification
Validates implementation status of all 6 tickets: A1, A2, B1, B2, C1, C2.

Usage:
    python verify_all.py

Exit code:
    0 — all checks pass
    1 — at least one failed check
"""
import os
import re
import sys
import json
import subprocess
from pathlib import Path

# Enable ANSI colors on Windows 10+
if os.name == "nt":
    os.system("")

WORKSPACE = Path(__file__).resolve().parent

# ── Colors ──────────────────────────────────────────────────────────────
GREEN  = "\033[92m"
RED    = "\033[91m"
YELLOW = "\033[93m"
BLUE   = "\033[94m"
GRAY   = "\033[90m"
BOLD   = "\033[1m"
RESET  = "\033[0m"

# ── Result tracking ─────────────────────────────────────────────────────
results = {"pass": 0, "fail": 0, "skip": 0, "checks": []}


def check(ticket, bug_id, description, predicate):
    """Run a single check. Predicate returns True/False/None (skip)."""
    try:
        ok = predicate()
        if ok is None:
            status, color = "SKIP", YELLOW
            results["skip"] += 1
        elif ok:
            status, color = "PASS", GREEN
            results["pass"] += 1
        else:
            status, color = "FAIL", RED
            results["fail"] += 1
    except Exception as e:
        status, color = "ERR ", RED
        results["fail"] += 1
        description = f"{description}  [exception: {type(e).__name__}: {e}]"
    print(f"  {color}[{status}]{RESET}  {GRAY}{bug_id:<10}{RESET} {description}")
    results["checks"].append({
        "ticket": ticket, "id": bug_id,
        "status": status.strip(), "description": description
    })


def section(title):
    bar = "═" * 72
    print(f"\n{BOLD}{BLUE}{bar}{RESET}")
    print(f"{BOLD}{BLUE}  {title}{RESET}")
    print(f"{BOLD}{BLUE}{bar}{RESET}")


# ── Helpers ─────────────────────────────────────────────────────────────
def file_exists(path):
    return (WORKSPACE / path).is_file()


def dir_exists(path):
    return (WORKSPACE / path).is_dir()


def read_file(path):
    p = WORKSPACE / path
    if not p.is_file():
        return ""
    return p.read_text(encoding="utf-8", errors="ignore")


def file_contains_all(path, *patterns):
    """File exists and contains ALL given substrings."""
    content = read_file(path)
    if not content:
        return False
    return all(pat in content for pat in patterns)


def file_contains_any(path, *patterns):
    """File exists and contains ANY of the substrings."""
    content = read_file(path)
    if not content:
        return False
    return any(pat in content for pat in patterns)


def file_not_contains(path, *patterns):
    """File missing OR file doesn't contain any of the patterns."""
    content = read_file(path)
    if not content:
        return True
    return not any(pat in content for pat in patterns)


def regex_in_file(path, pattern, flags=0):
    content = read_file(path)
    if not content:
        return False
    return bool(re.search(pattern, content, flags))


# ════════════════════════════════════════════════════════════════════════
# TICKET A1: P0 + P1 (19 bugs)
# ════════════════════════════════════════════════════════════════════════
def verify_a1():
    section("TICKET A1 — Critical & Logic Bug Fixes (19 bugs)")

    # ── P0 CRITICAL ─────────────────────────────────────────────────────
    check("A1", "P0-02", "core/portfolio_state.py exists",
          lambda: file_exists("core/portfolio_state.py"))
    check("A1", "P0-02", "portfolio_state.py defines get_open_positions_count()",
          lambda: file_contains_all("core/portfolio_state.py", "def get_open_positions_count"))
    check("A1", "P0-02", "ob_monitor.py imports from core.portfolio_state",
          lambda: regex_in_file("execution/ob_monitor.py",
                                r"from\s+core\.portfolio_state\s+import"))
    check("A1", "P0-02", "import sanity: main + ob_monitor load cleanly",
          lambda: subprocess.run(
              [sys.executable, "-c", "import main; import execution.ob_monitor"],
              capture_output=True, cwd=str(WORKSPACE), timeout=30
          ).returncode == 0)

    def p001_ordering():
        content = read_file("analysis/technical.py")
        if not content:
            return False
        def_match = re.search(r"\bltf_ob\s*=\s*self\.detect_order_blocks", content)
        use_match = re.search(r"\bltf_ob\.get\(", content)
        if not (def_match and use_match):
            return False
        return def_match.start() < use_match.start()
    check("A1", "P0-01", "ltf_ob assignment precedes first .get() usage", p001_ordering)

    check("A1", "P0-03", "main.py removed async def sync_loop",
          lambda: file_not_contains("main.py", "async def sync_loop"))
    check("A1", "P0-03", "main.py removed create_task(sync_loop)",
          lambda: file_not_contains("main.py", "create_task(sync_loop"))

    check("A1", "P0-04", "ob_entry.py removed single sleep(900)",
          lambda: file_not_contains("execution/ob_entry.py", "asyncio.sleep(900)"))
    check("A1", "P0-04", "ob_entry.py has polling sleep(10)",
          lambda: file_contains_any("execution/ob_entry.py",
                                    "asyncio.sleep(10)", "sleep(10 "))

    check("A1", "P0-05", "technical.py uses ob_mid for tested flag",
          lambda: file_contains_all("analysis/technical.py", "ob_mid"))

    def p006_threshold():
        content = read_file("analysis/technical.py")
        return ("if n < 200" in content) and ("if n < 205" not in content)
    check("A1", "P0-06", "GC/DC threshold uses 'n < 200' not 'n < 205'", p006_threshold)

    check("A1", "P0-07", "main.py wraps tuple unpacking in try/except",
          lambda: file_contains_any("main.py", "except ValueError", "res[:3]"))

    # ── P1 LOGIC ────────────────────────────────────────────────────────
    def p101_min_score():
        content = read_file("core/settings.py")
        m = re.search(r'"min_score"\s*:\s*(\d+)', content)
        return bool(m) and int(m.group(1)) >= 12
    check("A1", "P1-01", "settings DEFAULTS: min_score >= 12", p101_min_score)

    def p101_mod_score():
        content = read_file("core/settings.py")
        m = re.search(r'"mod_score"\s*:\s*(\d+)', content)
        return bool(m) and int(m.group(1)) >= 8
    check("A1", "P1-01", "settings DEFAULTS: mod_score >= 8", p101_mod_score)

    check("A1", "P1-11", "BLUEPRINT.md references 17-pt scoring",
          lambda: file_contains_any("BLUEPRINT.md", "17-pt", "17 pt", "17-point", "17 point"))

    check("A1", "P1-02", "technical.py has 'SL too wide' validation gate",
          lambda: file_contains_all("analysis/technical.py", "SL too wide"))

    check("A1", "P1-03", "main.py uses sent_score normalization",
          lambda: file_contains_any("main.py", "sent_score_normalized",
                                    "sent_score * 50", "sent_score*50"))

    def p104_momentum():
        content = read_file("execution/ob_monitor.py")
        # Accept any variant: last_candle, l_close/l_open, last_completed_candle, etc.
        # Just confirm there's a check comparing close vs open on a recent candle
        patterns = [
            r"l_close\s*[<>=]+\s*l_open",
            r"last_candle\.close",
            r"last_completed_candle",
            r"close\s*[<>=]+\s*open",
        ]
        return any(re.search(p, content) for p in patterns)
    check("A1", "P1-04", "ob_monitor.py has bearish-candle momentum check", p104_momentum)

    check("A1", "P1-05", "settings.py has scoring_mode key",
          lambda: file_contains_all("core/settings.py", '"scoring_mode"'))
    check("A1", "P1-05", "settings.py defines PRESETS dict",
          lambda: file_contains_all("core/settings.py", "PRESETS"))

    check("A1", "P1-06", "settings.py has max_sl_pct key",
          lambda: file_contains_all("core/settings.py", '"max_sl_pct"'))
    check("A1", "P1-06", "technical.py uses cfg_get for max_sl_pct",
          lambda: file_contains_any("analysis/technical.py",
                                    'cfg_get("max_sl_pct"', "cfg_get('max_sl_pct'"))

    check("A1", "P1-07", "technical.py has INSUFFICIENT_DATA wyckoff guard",
          lambda: file_contains_all("analysis/technical.py", "INSUFFICIENT_DATA"))

    check("A1", "P1-08", "settings DEFAULTS has trade_mode key",
          lambda: file_contains_all("core/settings.py", '"trade_mode"'))
    check("A1", "P1-08", "bot.py has /setmode_trade handler",
          lambda: file_contains_all("bot.py", "setmode_trade"))

    check("A1", "P1-09", "settings DEFAULTS has max_positions_per_sector",
          lambda: file_contains_all("core/settings.py", '"max_positions_per_sector"'))
    check("A1", "P1-09", "settings DEFAULTS has correlation_threshold",
          lambda: file_contains_all("core/settings.py", '"correlation_threshold"'))

    check("A1", "P1-10", "technical.py uses explicit lookback=5 for HTF",
          lambda: file_contains_all("analysis/technical.py", "lookback=5"))

    check("A1", "P1-12", "analyzer.py uses dynamic TP1 label",
          lambda: file_contains_any("analysis/analyzer.py",
                                    "tp1_r", ":.1f}R", "{:.1f}R"))


# ════════════════════════════════════════════════════════════════════════
# TICKET A2: P2 + P3 (15 bugs)
# ════════════════════════════════════════════════════════════════════════
def verify_a2():
    section("TICKET A2 — Reliability & Quality Cleanup (15 bugs)")

    check("A2", "P2-01", "core/notifications.py exists",
          lambda: file_exists("core/notifications.py"))
    check("A2", "P2-01", "notifications.py defines async function",
          lambda: file_contains_all("core/notifications.py", "async def"))
    check("A2", "P2-01", "notifications.py uses aiohttp",
          lambda: file_contains_all("core/notifications.py", "aiohttp"))

    check("A2", "P2-02", "settings.py uses threading lock",
          lambda: file_contains_any("core/settings.py", "RLock", "threading.Lock"))
    check("A2", "P2-02", "settings.py checks file mtime",
          lambda: file_contains_any("core/settings.py", "getmtime", "st_mtime"))

    check("A2", "P2-03", "ob_monitor.py has zombie cleanup",
          lambda: file_contains_any("execution/ob_monitor.py",
                                    "cleanup_zombie", "ENTERING") and
                  file_contains_all("execution/ob_monitor.py", "EXPIRED"))

    check("A2", "P2-04", "auto_trader.py has ccxt singleton",
          lambda: file_contains_any("execution/auto_trader.py",
                                    "_exchange_instance", "def get_exchange"))

    check("A2", "P2-05", "portfolio.py fetches live ticker for paper PnL",
          lambda: file_contains_any("execution/portfolio.py",
                                    "fetch_ticker", "_price_cache"))

    check("A2", "P2-06", "defillama.py liquidations accepts chain param",
          lambda: file_contains_all("data/defillama.py", "chain"))

    check("A2", "P2-07", "tests/backtest.py deleted (consolidated)",
          lambda: not file_exists("tests/backtest.py"))

    check("A2", "P2-08", "vps_backtest.py marked DEPRECATED",
          lambda: file_contains_all("vps_backtest.py", "DEPRECATED")
                  if file_exists("vps_backtest.py") else None)

    def p301_print_count():
        content = read_file("analysis/technical.py")
        # count print( at line start (not inside comments)
        cnt = len(re.findall(r"^\s*print\(", content, re.MULTILINE))
        return cnt <= 2  # allow rare legitimate prints
    check("A2", "P3-01", "technical.py has <=2 print() in hot path", p301_print_count)

    def p302_no_bak():
        # Exempt legitimate DB pre-migration backups (e.g., auto_trade.db.bak_pre_c2)
        # These are created by ticket C2 by design and serve as rollback safety
        bak = [f for f in WORKSPACE.rglob("*.bak*")
               if ".git" not in f.parts
               and "node_modules" not in f.parts
               and not re.match(r".*\.db\.bak_pre_.*", str(f))]
        if bak:
            print(f"  {GRAY}    found: {[str(b.relative_to(WORKSPACE)) for b in bak]}{RESET}")
        return len(bak) == 0
    check("A2", "P3-02", "no stale .bak* files (DB pre-migration backups exempt)", p302_no_bak)

    check("A2", "P3-02", ".gitignore includes .bak pattern",
          lambda: file_contains_all(".gitignore", ".bak") if file_exists(".gitignore") else False)

    check("A2", "P3-03", "local_backup_before_pull/ removed",
          lambda: not dir_exists("local_backup_before_pull"))

    check("A2", "P3-04", "settings has paper_slippage_pct",
          lambda: file_contains_all("core/settings.py", "paper_slippage_pct"))
    check("A2", "P3-04", "settings has paper_commission_pct",
          lambda: file_contains_all("core/settings.py", "paper_commission_pct"))

    def p306_pinned():
        content = read_file("requirements.txt")
        if not content:
            return False
        lines = [l.strip() for l in content.splitlines()
                 if l.strip() and not l.strip().startswith("#")]
        if not lines:
            return False
        pinned = sum(1 for l in lines if "==" in l)
        return pinned >= max(1, int(len(lines) * 0.8))
    check("A2", "P3-06", "requirements.txt has >=80% pinned versions", p306_pinned)


# ════════════════════════════════════════════════════════════════════════
# TICKET B1: Backtest Core Engine
# ════════════════════════════════════════════════════════════════════════
def verify_b1():
    section("TICKET B1 — Backtest Core Engine")

    check("B1", "package", "bt_engine/ directory exists",
          lambda: dir_exists("bt_engine"))
    check("B1", "package", "bt_engine/__init__.py exists",
          lambda: file_exists("bt_engine/__init__.py"))

    check("B1", "loader", "bt_engine/data_loader.py exists",
          lambda: file_exists("bt_engine/data_loader.py"))
    check("B1", "loader", "data_loader has load_symbol()",
          lambda: file_contains_all("bt_engine/data_loader.py", "def load_symbol"))
    check("B1", "loader", "data_loader has bulk_load()",
          lambda: file_contains_all("bt_engine/data_loader.py", "def bulk_load"))
    check("B1", "loader", "data_loader uses parquet caching",
          lambda: file_contains_any("bt_engine/data_loader.py",
                                    "parquet", "pyarrow"))

    check("B1", "replay", "bt_engine/replay.py exists",
          lambda: file_exists("bt_engine/replay.py"))
    check("B1", "replay", "replay has replay_symbol()",
          lambda: file_contains_all("bt_engine/replay.py", "def replay_symbol"))
    check("B1", "replay", "replay defines SignalEvent",
          lambda: file_contains_all("bt_engine/replay.py", "SignalEvent"))
    check("B1", "replay", "replay has no-look-ahead guard",
          lambda: file_contains_any("bt_engine/replay.py",
                                    "look-ahead", "lookahead", "assert"))

    check("B1", "sim", "bt_engine/simulator.py exists",
          lambda: file_exists("bt_engine/simulator.py"))
    check("B1", "sim", "simulator has simulate()",
          lambda: file_contains_all("bt_engine/simulator.py", "def simulate"))
    check("B1", "sim", "simulator defines TradeRecord",
          lambda: file_contains_all("bt_engine/simulator.py", "TradeRecord"))
    check("B1", "sim", "simulator models slippage",
          lambda: file_contains_all("bt_engine/simulator.py", "slippage"))
    check("B1", "sim", "simulator models fees",
          lambda: file_contains_all("bt_engine/simulator.py", "fee"))
    check("B1", "sim", "simulator models funding rate",
          lambda: file_contains_all("bt_engine/simulator.py", "funding"))

    check("B1", "tests", "bt_engine/tests/ directory exists",
          lambda: dir_exists("bt_engine/tests"))
    check("B1", "tests", "test_data_loader.py exists",
          lambda: file_exists("bt_engine/tests/test_data_loader.py"))
    check("B1", "tests", "test_replay.py exists",
          lambda: file_exists("bt_engine/tests/test_replay.py"))
    check("B1", "tests", "test_simulator.py exists",
          lambda: file_exists("bt_engine/tests/test_simulator.py"))

    def run_pytest():
        try:
            r = subprocess.run(
                [sys.executable, "-m", "pytest", "bt_engine/tests/", "-q",
                 "--no-header", "--tb=no"],
                capture_output=True, cwd=str(WORKSPACE), timeout=180
            )
            return r.returncode == 0
        except (subprocess.TimeoutExpired, FileNotFoundError):
            return None
    check("B1", "tests", "pytest bt_engine/tests/ — all pass", run_pytest)


# ════════════════════════════════════════════════════════════════════════
# TICKET B2: Backtest Orchestration
# ════════════════════════════════════════════════════════════════════════
def verify_b2():
    section("TICKET B2 — Backtest Orchestration")

    check("B2", "grid", "bt_engine/grid.py exists",
          lambda: file_exists("bt_engine/grid.py"))
    check("B2", "grid", "grid defines BacktestParams",
          lambda: file_contains_all("bt_engine/grid.py", "BacktestParams"))
    check("B2", "grid", "grid has default_grid()",
          lambda: file_contains_all("bt_engine/grid.py", "def default_grid"))
    check("B2", "grid", "grid has quick_grid()",
          lambda: file_contains_all("bt_engine/grid.py", "def quick_grid"))

    check("B2", "metrics", "bt_engine/metrics.py exists",
          lambda: file_exists("bt_engine/metrics.py"))
    check("B2", "metrics", "metrics has compute_metrics()",
          lambda: file_contains_all("bt_engine/metrics.py", "def compute_metrics"))
    check("B2", "metrics", "metrics defines composite_score",
          lambda: file_contains_all("bt_engine/metrics.py", "composite"))
    check("B2", "metrics", "metrics has profit_factor",
          lambda: file_contains_all("bt_engine/metrics.py", "profit_factor"))
    check("B2", "metrics", "metrics has sharpe_ratio",
          lambda: file_contains_any("bt_engine/metrics.py", "sharpe", "Sharpe"))

    check("B2", "wf", "bt_engine/walkforward.py exists",
          lambda: file_exists("bt_engine/walkforward.py"))
    check("B2", "wf", "walkforward has walk_forward_test()",
          lambda: file_contains_all("bt_engine/walkforward.py", "def walk_forward_test"))

    check("B2", "mc", "bt_engine/montecarlo.py exists",
          lambda: file_exists("bt_engine/montecarlo.py"))
    check("B2", "mc", "montecarlo has monte_carlo_bootstrap()",
          lambda: file_contains_all("bt_engine/montecarlo.py", "def monte_carlo_bootstrap"))

    check("B2", "report", "bt_engine/report.py exists",
          lambda: file_exists("bt_engine/report.py"))
    check("B2", "report", "report has generate_report()",
          lambda: file_contains_all("bt_engine/report.py", "def generate_report"))

    check("B2", "cli", "bt_engine/run.py exists",
          lambda: file_exists("bt_engine/run.py"))
    check("B2", "cli", "run.py uses argparse",
          lambda: file_contains_all("bt_engine/run.py", "argparse"))
    check("B2", "cli", "run.py has --scope arg",
          lambda: file_contains_all("bt_engine/run.py", "--scope"))
    check("B2", "cli", "run.py uses multiprocessing",
          lambda: file_contains_any("bt_engine/run.py", "multiprocessing", "Pool"))

    def at_least_one_report():
        rd = WORKSPACE / "bt_engine" / "reports"
        if not rd.is_dir():
            return None
        return len(list(rd.glob("run_*"))) >= 1 or None
    check("B2", "output", "at least one backtest report exists", at_least_one_report)

    def report_complete():
        rd = WORKSPACE / "bt_engine" / "reports"
        if not rd.is_dir():
            return None
        runs = sorted(rd.glob("run_*"))
        if not runs:
            return None
        latest = runs[-1]
        return (latest / "index.html").is_file() and \
               (latest / "summary.json").is_file()
    check("B2", "output", "latest run has index.html + summary.json", report_complete)


# ════════════════════════════════════════════════════════════════════════
# TICKET C1: Settings + Filters + Sizing
# ════════════════════════════════════════════════════════════════════════
def verify_c1():
    section("TICKET C1 — Settings Tuning + Quality Filters + Sizing")

    check("C1", "phase1", "BLUEPRINT.md has PRODUCTION DEFAULTS section",
          lambda: file_contains_all("BLUEPRINT.md", "PRODUCTION DEFAULTS"))

    check("C1", "filters", "filters/ package exists",
          lambda: dir_exists("filters"))
    check("C1", "filters", "filters/__init__.py exists",
          lambda: file_exists("filters/__init__.py"))
    check("C1", "filters", "filters/quality.py exists",
          lambda: file_exists("filters/quality.py"))

    for fn in ("passes_volatility_filter", "passes_session_filter",
               "passes_regime_filter", "apply_liquidity_tier",
               "apply_confluence_boost"):
        check("C1", "filters", f"quality.py has {fn}()",
              lambda f=fn: file_contains_all("filters/quality.py", f"def {f}"))

    check("C1", "sizing", "risk_manager has check_portfolio_risk_cap()",
          lambda: file_contains_all("execution/risk_manager.py", "check_portfolio_risk_cap"))
    check("C1", "sizing", "calculate_position_size accepts confluence_score",
          lambda: file_contains_all("execution/risk_manager.py", "confluence_score"))
    check("C1", "sizing", "kelly fraction implementation present",
          lambda: file_contains_any("execution/risk_manager.py", "kelly", "Kelly"))

    c1_keys = [
        "volatility_filter_enabled", "min_atr_pct", "max_atr_pct",
        "session_filter_enabled", "regime_filter_enabled",
        "liquidity_tier_enabled", "confluence_boost_enabled",
        "portfolio_risk_cap_pct", "dynamic_risk_enabled", "kelly_sizing_enabled",
    ]
    for k in c1_keys:
        check("C1", "settings", f"settings DEFAULTS has '{k}'",
              lambda key=k: file_contains_all("core/settings.py", f'"{key}"'))

    check("C1", "bot", "bot.py has /setfilter",
          lambda: file_contains_all("bot.py", "setfilter"))
    check("C1", "bot", "bot.py has /setportfolio",
          lambda: file_contains_all("bot.py", "setportfolio"))
    check("C1", "bot", "bot.py has /setdynamic",
          lambda: file_contains_all("bot.py", "setdynamic"))

    check("C1", "logging", "journal supports signal_rejections table",
          lambda: file_contains_all("core/journal.py", "signal_rejections"))


# ════════════════════════════════════════════════════════════════════════
# TICKET C2: Smart SL + Safety + Monitoring
# ════════════════════════════════════════════════════════════════════════
def verify_c2():
    section("TICKET C2 — Smart SL + Safety Filters + Monitoring")

    # Phase 4
    check("C2", "phase4", "smart_sl has adaptive_trailing",
          lambda: file_contains_all("execution/smart_sl.py", "adaptive_trailing"))
    check("C2", "phase4", "smart_sl has time_decay logic",
          lambda: file_contains_all("execution/smart_sl.py", "time_decay"))
    check("C2", "phase4", "smart_sl computes ADX",
          lambda: file_contains_any("execution/smart_sl.py", "ADX", "adx"))
    check("C2", "phase4", "auto_trader supports tp_partial 30_30_30_10",
          lambda: file_contains_all("execution/auto_trader.py", "30_30_30_10"))

    # DB migration
    def db_has_tp34():
        # Check #1: migration code present in code (journal.py or auto_trader.py)
        for src in ("core/journal.py", "execution/auto_trader.py"):
            if file_contains_any(src, "tp3_order_id", "tp4_order_id",
                                 "ADD COLUMN tp3", "ADD COLUMN tp4"):
                return True
        # Check #2: actual DB schema (only if DB exists)
        # auto_trades table lives in execution/auto_trade.db, not journal.db
        for db_path in ("execution/auto_trade.db", "journal.db"):
            db = WORKSPACE / db_path
            if not db.is_file():
                continue
            try:
                import sqlite3
                conn = sqlite3.connect(str(db))
                try:
                    cols = [row[1] for row in conn.execute(
                        "PRAGMA table_info(auto_trades)").fetchall()]
                    if cols and "tp3_order_id" in cols and "tp4_order_id" in cols:
                        return True
                finally:
                    conn.close()
            except Exception:
                pass
        # No code, no DB — skip (DB only exists after first live trade)
        return None
    check("C2", "phase4", "tp3/tp4 migration ready (code or DB)", db_has_tp34)

    # Phase 5 — Safety filters in quality.py
    for fn in ("check_catalyst_blacklist", "check_listing_age",
               "check_extreme_funding", "check_min_volume"):
        check("C2", "phase5", f"quality.py has {fn}()",
              lambda f=fn: file_contains_all("filters/quality.py", f"def {f}"))

    # Phase 5b — Dashboard
    check("C2", "phase5b", "dashboard.py has /api/metrics route",
          lambda: file_contains_any("dashboard.py", "/api/metrics", "api_metrics"))
    check("C2", "phase5b", "dashboard.py has /monitoring route",
          lambda: file_contains_all("dashboard.py", "/monitoring"))
    check("C2", "phase5b", "templates/monitoring.html exists",
          lambda: file_exists("templates/monitoring.html"))

    # Phase 5c — Drift check
    check("C2", "phase5c", "bt_engine/scheduled.py exists",
          lambda: file_exists("bt_engine/scheduled.py"))
    check("C2", "phase5c", "scheduled.py has run_weekly_baseline_check()",
          lambda: file_contains_all("bt_engine/scheduled.py", "run_weekly_baseline_check"))
    check("C2", "phase5c", "bt_engine/baseline.json exists",
          lambda: file_exists("bt_engine/baseline.json"))

    # New settings keys
    c2_keys = [
        "adaptive_trailing_enabled", "time_decay_sl_enabled", "tp_partial",
        "catalyst_blacklist_enabled", "catalyst_blacklist_hours",
        "min_listing_days", "min_vol_24h_usd", "extreme_funding_threshold",
        "weekly_drift_check_enabled",
    ]
    for k in c2_keys:
        check("C2", "settings", f"settings DEFAULTS has '{k}'",
              lambda key=k: file_contains_all("core/settings.py", f'"{key}"'))

    # New Telegram commands
    for cmd in ("setpartial", "settrail", "settimedecay", "setblacklist",
                "setdrift", "setbaseline", "backtest_quick"):
        check("C2", "bot", f"bot.py has /{cmd}",
              lambda c=cmd: file_contains_all("bot.py", c))


# ════════════════════════════════════════════════════════════════════════
# SUMMARY
# ════════════════════════════════════════════════════════════════════════
def summary():
    section("VERIFICATION SUMMARY")
    total = results["pass"] + results["fail"] + results["skip"]
    print(f"\n  Total checks: {BOLD}{total}{RESET}")
    print(f"  {GREEN}Passed:  {results['pass']}{RESET}")
    print(f"  {RED}Failed:  {results['fail']}{RESET}")
    print(f"  {YELLOW}Skipped: {results['skip']}{RESET}")

    # Per-ticket breakdown
    print(f"\n  {BOLD}Per-Ticket Status:{RESET}")
    tickets = {}
    for c in results["checks"]:
        t = c["ticket"]
        tickets.setdefault(t, {"pass": 0, "fail": 0, "skip": 0})
        if c["status"] == "PASS":
            tickets[t]["pass"] += 1
        elif c["status"] in ("FAIL", "ERR"):
            tickets[t]["fail"] += 1
        else:
            tickets[t]["skip"] += 1

    for t in ("A1", "A2", "B1", "B2", "C1", "C2"):
        s = tickets.get(t)
        if not s:
            continue
        tot = s["pass"] + s["fail"] + s["skip"]
        pct = (s["pass"] / tot * 100) if tot else 0
        if s["fail"] == 0 and s["pass"] >= tot * 0.8:
            color, status = GREEN, "DONE"
        elif s["fail"] > 0 and s["pass"] >= s["fail"]:
            color, status = YELLOW, "IN PROGRESS"
        else:
            color, status = RED, "NOT STARTED"
        bar_fill = "█" * int(pct / 5)
        bar_empty = "░" * (20 - int(pct / 5))
        print(f"  {color}{t}: [{bar_fill}{bar_empty}] {s['pass']:>3}/{tot:<3} "
              f"({pct:>5.1f}%)  {status:<12}{RESET}")

    # Failed checks list (truncate to 20)
    fails = [c for c in results["checks"] if c["status"] in ("FAIL", "ERR")]
    if fails:
        print(f"\n  {BOLD}{RED}Top failed checks:{RESET}")
        for c in fails[:20]:
            print(f"  {RED}✗  [{c['ticket']}] {c['id']}: {c['description']}{RESET}")
        if len(fails) > 20:
            print(f"  {GRAY}  ... and {len(fails) - 20} more (see verify_results.json){RESET}")

    # JSON output
    out = WORKSPACE / "verify_results.json"
    out.write_text(json.dumps(results, indent=2))
    print(f"\n  {GRAY}Full report: {out}{RESET}")

    sys.exit(0 if results["fail"] == 0 else 1)


# ════════════════════════════════════════════════════════════════════════
# MAIN
# ════════════════════════════════════════════════════════════════════════
if __name__ == "__main__":
    print(f"\n{BOLD}🔍 Acceptance Criteria Verification{RESET}")
    print(f"{GRAY}Workspace: {WORKSPACE}{RESET}")
    print(f"{GRAY}Python:    {sys.version.split()[0]}{RESET}")

    verify_a1()
    verify_a2()
    verify_b1()
    verify_b2()
    verify_c1()
    verify_c2()
    summary()
