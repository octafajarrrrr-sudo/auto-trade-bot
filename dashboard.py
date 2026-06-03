import os
import sqlite3
import time
from flask import Flask, jsonify, render_template
from dotenv import load_dotenv

load_dotenv('/home/ubuntu/auto-trade-bot/.env')
app = Flask(__name__)

def _get_binance_data():
    import ccxt
    try:
        exchange = ccxt.binance({
            'apiKey': os.getenv('BINANCE_API_KEY'),
            'secret': os.getenv('BINANCE_SECRET_KEY'),
            'options': {'defaultType': 'future'},
            'enableRateLimit': True,
        })
        
        balance = exchange.fetch_balance()
        free_usdt = balance.get('USDT', {}).get('free', 0)

        raw = exchange.fetch_positions()
        positions = []
        for p in raw:
            contracts = float(p.get('contracts', 0) or 0)
            if contracts == 0: continue
            symbol = p['symbol'].replace('/USDT', '')
            direction = 'LONG' if p['side'] == 'long' else 'SHORT'
            entry = float(p.get('entryPrice', 0) or 0)
            mark = float(p.get('markPrice', 0) or 0)
            sl = float(p.get('stopLossPrice', 0) or 0)
            raw_lev = p.get('leverage') or p.get('info', {}).get('leverage')
            if raw_lev:
                lev = int(raw_lev)
            else:
                size = abs(float(p.get('positionAmt', p.get('size', p.get('contracts', 0)))))
                mark = float(p.get('markPrice', p.get('mark', p.get('mark_price', 0))))
                margin = float(p.get('isolatedWallet', p.get('margin', p.get('initialMargin', 1))))
                lev = round((size * mark) / margin) if margin > 0 else 1
            margin = float(p.get('initialMargin', 0) or 0)
            qty = contracts
            
            pnl_usd = (mark - entry) * qty if direction == 'LONG' else (entry - mark) * qty
            pnl_pct = ((mark - entry) / entry * 100 if direction == 'LONG' else (entry - mark) / entry * 100) if entry else 0
            
            positions.append({
                "symbol": symbol, "direction": direction, "entry": entry,
                "mark": mark, "sl": sl, "leverage": lev, "margin": margin,
                "quantity": qty, "pnl_usd": pnl_usd, "pnl_pct": pnl_pct,
            })
        return positions, free_usdt, balance.get('USDT', {}).get('total', 0)
    except Exception as e:
        print(f"Error fetching Binance data: {e}")
        return [], 0, 0

@app.route('/')
def index():
    # Inject monitoring link into the institutional HTML
    modified_html = HTML.replace(
        'Dashboard</h3>',
        'Dashboard <a href="/monitoring" style="font-size:12px; margin-left:15px; color:#58a6ff; text-decoration:none;">[Monitoring]</a></h3>'
    )
    return modified_html

@app.route('/monitoring')
def monitoring():
    return render_template('monitoring.html')

@app.route('/api/metrics')
def api_metrics():
    import sqlite3
    from datetime import datetime, timedelta, timezone
    
    # Paths
    JOURNAL_DB = os.path.join(os.path.dirname(__file__), 'core', 'journal.db')
    
    def compute_stats(rows):
        if not rows: return {"winrate_pct":0, "profit_factor":0, "expectancy_r":0, "max_drawdown_pct":0, "total_trades":0}
        all_closed = len(rows)
        wins = [r for r in rows if (r['pnl_pct'] or 0) > 0]
        losses = [r for r in rows if (r['pnl_pct'] or 0) <= 0]
        wr = (len(wins)/all_closed*100)
        
        gross_profit = sum((r['pnl_pct'] or 0) for r in wins)
        gross_loss = abs(sum((r['pnl_pct'] or 0) for r in losses))
        pf = gross_profit / gross_loss if gross_loss > 0 else gross_profit
        
        # Expectancy in %
        avg_pnl = sum((r['pnl_pct'] or 0) for r in rows) / all_closed
        
        # Max Drawdown
        cum_pnl = 0
        peak = 0
        max_dd = 0
        for r in rows:
            cum_pnl += (r['pnl_pct'] or 0)
            if cum_pnl > peak: peak = cum_pnl
            dd = peak - cum_pnl
            if dd > max_dd: max_dd = dd
            
        return {
            "winrate_pct": round(wr, 1),
            "profit_factor": round(pf, 2),
            "expectancy_r": round(avg_pnl, 2),
            "max_drawdown_pct": round(max_dd, 2),
            "total_trades": all_closed
        }

    res = {}
    try:
        conn = sqlite3.connect(JOURNAL_DB)
        conn.row_factory = sqlite3.Row
        
        now = datetime.now(timezone.utc)
        
        def get_rows(days=None):
            if days:
                cutoff = (now - timedelta(days=days)).isoformat()
                return conn.execute("SELECT pnl_pct FROM signals WHERE exit_ts > ? AND status NOT IN ('RUNNING','CANCELLED')", (cutoff,)).fetchall()
            return conn.execute("SELECT pnl_pct FROM signals WHERE status NOT IN ('RUNNING','CANCELLED')").fetchall()

        res["period_7d"] = compute_stats(get_rows(7))
        res["period_30d"] = compute_stats(get_rows(30))
        res["period_all_time"] = compute_stats(get_rows())
        
        sym_rows = conn.execute("""
            SELECT symbol, COUNT(*) as trades, 
                   SUM(CASE WHEN pnl_pct > 0 THEN 1 ELSE 0 END) as wins,
                   SUM(IFNULL(pnl_pct, 0)) as net_pnl
            FROM signals WHERE status NOT IN ('RUNNING','CANCELLED')
            GROUP BY symbol ORDER BY net_pnl DESC LIMIT 10
        """).fetchall()
        res["per_symbol"] = [
            {"symbol": r[0], "trades": r[1], "wr": (r[2]/r[1]*100) if r[1]>0 else 0, "net_r": r[3]}
            for r in sym_rows
        ]
        
        cutoff_7d = (now - timedelta(days=7)).isoformat()
        rej_rows = conn.execute("SELECT filter_name, COUNT(*) FROM signal_rejections WHERE ts > ? GROUP BY filter_name", (cutoff_7d,)).fetchall()
        res["filter_rejections_7d"] = {r[0]: r[1] for r in rej_rows}
        
        eq_rows = conn.execute("SELECT ts, pnl_pct FROM signals WHERE status NOT IN ('RUNNING','CANCELLED') ORDER BY ts ASC").fetchall()
        cum = 0
        res["equity_curve"] = []
        for r in eq_rows:
            cum += (r[1] or 0)
            res["equity_curve"].append({"ts": r[0], "cumulative": round(cum, 2)})
            
        conn.close()
    except Exception as e:
        print(f"Metrics Error: {e}")

    pos, _, _ = _get_binance_data()
    res["open_positions"] = []
    for p in pos:
        res["open_positions"].append({
            "symbol": p["symbol"], "direction": p["direction"],
            "entry": p["entry"], "current": p["mark"],
            "pnl_pct": p["pnl_pct"], "age_hours": 0
        })
        
    return jsonify(res)

@app.route('/api/data')
def api_data():
    positions, balance_free, final_balance = _get_binance_data()
    total_pnl = sum(p['pnl_usd'] for p in positions)

    history = []
    curve = []
    try:
        AUTO_DB = os.path.join(os.path.dirname(__file__), 'execution', 'auto_trade.db')
        conn = sqlite3.connect(AUTO_DB)
        conn.row_factory = sqlite3.Row
        
        try:
            cur = conn.execute("SELECT * FROM auto_trades WHERE status != 'OPEN' ORDER BY closed_at DESC LIMIT 100")
            cols = [d[0] for d in cur.description]
            history = [dict(zip(cols,r)) for r in cur.fetchall()]
        except Exception: history = []
            
        try:
            c_rows = conn.execute("""
                SELECT closed_at, pnl_usd FROM auto_trades
                WHERE status != 'OPEN' AND pnl_usd IS NOT NULL
                ORDER BY closed_at ASC LIMIT 500
            """).fetchall()
            total_closed_pnl = sum((r[1] or 0) for r in c_rows)
            starting_balance = round(final_balance - total_closed_pnl, 4)
            cum_pnl = 0
            raw_curve = []
            for r in c_rows:
                cum_pnl = round(cum_pnl + (r[1] or 0), 4)
                raw_curve.append({"timestamp": r[0], "pnl_usd": round(r[1] or 0, 4), "equity": round(starting_balance + cum_pnl, 4)})
            
            curve = raw_curve
        except Exception: curve = []
        conn.close()
    except Exception: pass

    win_rate = 0; profit_factor = 0
    if history:
        wins = [h for h in history if (h.get('pnl_usd') or 0) > 0]
        losses = [h for h in history if (h.get('pnl_usd') or 0) <= 0]
        win_rate = (len(wins) / len(history)) * 100
        gross_profit = sum(float(h['pnl_usd'] or 0) for h in wins)
        gross_loss = abs(sum(float(h['pnl_usd'] or 0) for h in losses))
        profit_factor = gross_profit / gross_loss if gross_loss > 0 else gross_profit

    return jsonify({
        "positions": positions, "total_margin": final_balance, "total_pnl": total_pnl,
        "balance_free": balance_free, "history": history, "curve": curve,
        "kpi": {"wr": round(win_rate, 1), "pf": round(profit_factor, 2)},
        "time": time.strftime("%d %b %Y, %H:%M:%S WIB", time.gmtime(time.time() + 7*3600)),
    })


# ── UI ───────────────────────────────────────────────────────────────────────
HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <title>Dashboard</title>
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.min.css" rel="stylesheet">
    <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap" rel="stylesheet">
    <script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.0/dist/chart.umd.min.js"></script>
    <style>
        /* --- INSTITUTIONAL DARK MODE --- */
        :root {
            --bg-body: #0d1117;
            --bg-card: #161b22;
            --border-color: #30363d;
            --text-main: #c9d1d9;
            --text-muted: #8b949e;
            --color-long: #3fb950;
            --color-short: #f85149;
            --bg-long: rgba(35, 134, 54, 0.15);
            --bg-short: rgba(218, 54, 51, 0.15);
        }
        body { background: var(--bg-body) !important; color: var(--text-main) !important; font-family: 'Inter', sans-serif; -webkit-font-smoothing: antialiased; margin: 0; }
        h3, h5 { font-weight: 600; letter-spacing: -0.5px; color: var(--text-main); }
        .card { background: var(--bg-card) !important; border: 1px solid var(--border-color) !important; border-radius: 12px; box-shadow: 0 4px 6px rgba(0,0,0,0.3); }
        .summary-label { color: var(--text-muted); font-size: 0.85rem; font-weight: 500; text-transform: uppercase; letter-spacing: 0.5px;}
        .summary-value { font-size: 1.75rem; font-weight: 700; margin-top: 4px; color: var(--text-main); }
        
        /* Table Override (Membunuh warna putih) */
        .table-responsive { background-color: transparent !important; }
        table, .table { color: var(--text-main) !important; margin-bottom: 0; font-size: 0.9rem; background-color: transparent !important; }
        .table th, .table thead th { border-bottom: 1px solid var(--border-color) !important; background-color: #0d1117 !important; color: var(--text-muted) !important; font-weight: 500; padding: 12px 16px; border-top: none; }
        .table td, .table tbody td { border-bottom: 1px solid var(--border-color) !important; background-color: var(--bg-card) !important; color: var(--text-main) !important; vertical-align: middle; padding: 12px 16px; }
        .table tbody tr:hover td { background-color: #1f242c !important; }
        .table tbody tr:last-child td { border-bottom: none !important; }
        
        .badge-long { background: var(--bg-long); color: var(--color-long); border: 1px solid rgba(63, 185, 80, 0.3); font-weight: 600; padding: 5px 8px;}
        .badge-short { background: var(--bg-short); color: var(--color-short); border: 1px solid rgba(248, 81, 73, 0.3); font-weight: 600; padding: 5px 8px;}
        .pnl-positive { color: var(--color-long) !important; font-weight: 600;}
        .pnl-negative { color: var(--color-short) !important; font-weight: 600;}
        .refresh { font-size: 0.85rem; color: var(--text-muted); }
        .curve-container { height: 280px; width: 100%; }
        .text-numeric { font-variant-numeric: tabular-nums; }
    </style>
</head>
<body>
    <div class="tradingview-widget-container" style="position: sticky; top: 0; z-index: 1050; background: #0d1117; width: 100%; border-bottom: 1px solid #30363d;">
      <div class="tradingview-widget-container__widget"></div>
      <script type="text/javascript" src="https://s3.tradingview.com/external-embedding/embed-widget-ticker-tape.js" async>
      { "symbols": [ {"proName": "BINANCE:BTCUSDT", "title": "BTC"}, {"proName": "BINANCE:ETHUSDT", "title": "ETH"}, {"proName": "BINANCE:TONUSDT", "title": "TON"}, {"proName": "BINANCE:SOLUSDT", "title": "SOL"}, {"proName": "BINANCE:DOGEUSDT", "title": "DOGE"} ], "showSymbolLogo": true, "colorTheme": "dark", "isTransparent": true, "displayMode": "adaptive", "locale": "id" }
      </script>
    </div>

    <div class="container-fluid p-4 max-w-7xl mx-auto" style="max-width: 1400px;">
        <div class="d-flex justify-content-between align-items-center mb-4">
            <h3 class="mb-0">
                <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="me-2" style="color: #58a6ff;"><polyline points="22 12 18 12 15 21 9 3 6 12 2 12"></polyline></svg>
                Dashboard
            </h3>
            <span class="refresh" id="refresh-time">Syncing data...</span>
        </div>

                <div class="row g-3 mb-4" id="summary">
            <div class="col-6 col-md-3">
                <div class="card p-3 h-100 text-center d-flex flex-column justify-content-center" style="background-color: #161b22; border: 1px solid #30363d; border-radius: 8px; box-shadow: 0 4px 6px rgba(0,0,0,0.1);">
                    <div class="text-uppercase mb-2" style="color: #8b949e; font-size: 0.75rem; font-weight: 600; letter-spacing: 1px;">Win Rate</div>
                    <div class="text-info fw-bold" id="kpi-wr" style="font-size: 1.4rem;">0%</div>
                </div>
            </div>
            <div class="col-6 col-md-3">
                <div class="card p-3 h-100 text-center d-flex flex-column justify-content-center" style="background-color: #161b22; border: 1px solid #30363d; border-radius: 8px; box-shadow: 0 4px 6px rgba(0,0,0,0.1);">
                    <div class="text-uppercase mb-2" style="color: #8b949e; font-size: 0.75rem; font-weight: 600; letter-spacing: 1px;">Positions</div>
                    <div class="text-white fw-bold" id="pos-count" style="font-size: 1.4rem;">0</div>
                </div>
            </div>
            <div class="col-6 col-md-3">
                <div class="card p-3 h-100 text-center d-flex flex-column justify-content-center" style="background-color: #161b22; border: 1px solid #30363d; border-radius: 8px; box-shadow: 0 4px 6px rgba(0,0,0,0.1);">
                    <div class="text-uppercase mb-2" style="color: #8b949e; font-size: 0.75rem; font-weight: 600; letter-spacing: 1px;">Account Margin</div>
                    <div class="text-white fw-bold text-nowrap" id="total-margin" style="font-size: 1.4rem;">$0.00</div>
                </div>
            </div>
            <div class="col-6 col-md-3">
                <div class="card p-3 h-100 text-center d-flex flex-column justify-content-center" style="background-color: #161b22; border: 1px solid #30363d; border-radius: 8px; box-shadow: 0 4px 6px rgba(0,0,0,0.1);">
                    <div class="text-uppercase mb-2" style="color: #8b949e; font-size: 0.75rem; font-weight: 600; letter-spacing: 1px;">Unrealized PnL</div>
                    <div class="fw-bold text-nowrap" id="total-pnl" style="font-size: 1.4rem;">$0.00</div>
                </div>
            </div>
        </div>

        <div class="d-flex justify-content-between align-items-center mb-3">
            <h5 class="mb-0">Equity Curve</h5>
            <div class="btn-group btn-group-sm" role="group" id="tf-btns">
                <button class="btn border-secondary text-secondary" onclick="window.tfFilter='1D'; updateBtn(this); fetchData();">1D</button>
                <button class="btn border-secondary text-secondary" onclick="window.tfFilter='7D'; updateBtn(this); fetchData();">7D</button>
                <button class="btn border-secondary text-secondary" onclick="window.tfFilter='1M'; updateBtn(this); fetchData();">1M</button>
                <button class="btn border-secondary text-secondary" onclick="window.tfFilter='1Y'; updateBtn(this); fetchData();">1Y</button>
                <button class="btn border-secondary text-info active" onclick="window.tfFilter='ALL'; updateBtn(this); fetchData();">All</button>
            </div>
        </div>
            <div class="curve-container"><canvas id="equityChart"></canvas></div>
        </div>

        <div class="card p-0 mb-4 overflow-hidden">
            <div class="p-4 border-bottom" style="border-color: var(--border-color) !important;">
                <h5 class="mb-0">Active Positions</h5>
            </div>
            <div class="table-responsive">
                <table class="table mb-0" id="positions-table">
                    <thead>
                        <tr>
                            <th>Symbol</th><th>Side</th><th class="text-end">Leverage</th><th class="text-end">Size</th>
                            <th class="text-end">Entry Price</th><th class="text-end">Mark Price</th><th class="text-end">Liq / SL</th>
                            <th class="text-end">Margin</th><th class="text-end">PnL (USD)</th><th class="text-end">ROE %</th>
                        </tr>
                    </thead>
                    <tbody></tbody>
                </table>
            </div>
        </div>

        <div class="card p-0 mb-4 overflow-hidden">
            <div class="p-4 border-bottom" style="border-color: var(--border-color) !important;">
                <h5 class="mb-0">Trade History</h5>
            </div>
            <div class="table-responsive" style="max-height:400px;overflow-y:auto;">
                <table class="table mb-0" id="history-table" style="font-size:0.85rem;">
                    <thead style="position:sticky;top:0;background:#161b22;z-index:1;">
                        <tr>
                            <th>ID</th><th>Time (WIB)</th><th>Symbol</th><th>Side</th><th class="text-end">Size</th>
                            <th class="text-end">Entry</th><th class="text-end">Exit</th><th class="text-end">PnL</th><th class="text-end">Status</th>
                        </tr>
                    </thead>
                    <tbody></tbody>
                </table>
            </div>
        </div>
        
        <div class="card p-0 overflow-hidden" style="border-radius: 8px;">
            <div class="p-3 border-bottom" style="background-color: #0d1117; border-color: var(--border-color) !important;">
                <h5 class="mb-0" style="color: #58a6ff; font-size: 1rem;">📡 Real-Time Crypto News</h5>
            </div>
            <div class="tradingview-widget-container" style="height: 400px;">
                <div class="tradingview-widget-container__widget"></div>
                <script type="text/javascript" src="https://s3.tradingview.com/external-embedding/embed-widget-timeline.js" async>
                { "feedMode": "all_symbols", "isTransparent": true, "displayMode": "regular", "width": "100%", "height": "400", "colorTheme": "dark", "locale": "id" }
                </script>
            </div>
        </div>
        
    </div>

<script>
const fmtUSD = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' });
const fmtNum = new Intl.NumberFormat('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 5 });
let equityChart;

function fmtTs(ts) {
    if (!ts) return '';
    const d = new Date(ts);
    return d.toLocaleDateString('en-US',{month:'short',day:'2-digit'}) + ' ' +
           d.toLocaleTimeString('en-US',{hour12:false,hour:'2-digit',minute:'2-digit'});
}

function groupCurve(points, intervalMs) {
    const buckets = new Map();
    points.forEach(p => {
        const t = new Date(p.timestamp).getTime();
        const key = Math.floor(t / intervalMs) * intervalMs;
        buckets.set(key, p.equity); 
    });
    return Array.from(buckets.entries())
        .sort((a,b) => a[0]-b[0])
        .map(([ts, equity]) => ({ timestamp: new Date(ts).toISOString(), equity }));
}

function fmtLabel(ts, tf) {
    const d = new Date(new Date(ts).getTime() + 7*3600*1000); 
    const pad = n => String(n).padStart(2,'0');
    const mon = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
    const hhmm = pad(d.getUTCHours())+':'+pad(d.getUTCMinutes());
    const ddmon = mon[d.getUTCMonth()]+' '+pad(d.getUTCDate());
    if (tf==='1D') return pad(d.getUTCHours())+':00';          
    if (tf==='7D') return ddmon+' '+pad(d.getUTCHours())+'h';  
    if (tf==='1M') return ddmon;                                
    if (tf==='1Y') return ddmon;                                
    return ddmon;
}

function buildChart(rawCurve) {
    if (!rawCurve || !rawCurve.length) return;
    const nowTime = Date.now();
    const tf = window.tfFilter || 'ALL';

    const msMap = {'1D':864e5,'7D':7*864e5,'1M':30*864e5,'1Y':365*864e5};
    let filtered;
    if (tf === 'ALL') {
        filtered = rawCurve;
    } else {
        const cutoff = nowTime - (msMap[tf] || Infinity);
        filtered = rawCurve.filter(p => {
            const t = new Date(p.timestamp).getTime();
            return !isNaN(t) && t >= cutoff;
        });
    }
    if (!filtered.length) {
        const ctx2 = document.getElementById('equityChart').getContext('2d');
        const W = ctx2.canvas.offsetWidth || 500;
        if (equityChart) equityChart.destroy();
        ctx2.fillStyle='#555'; ctx2.font='13px Inter'; ctx2.textAlign='center';
        ctx2.fillText('No data for this period', W/2, 130);
        return;
    }

    const intervalMap = {
        '1D':  null,             
        '7D':  8*3600*1000,      
        '1M':  24*3600*1000,     
        '1Y':  7*24*3600*1000,   
        'ALL': 24*3600*1000,     
    };
    const interval = intervalMap[tf];
    const grouped = interval ? groupCurve(filtered, interval) : filtered;
    if (!grouped.length) return;

    const labels = grouped.map(p => fmtLabel(p.timestamp, tf));
    const eqData = grouped.map(p => p.equity);
    const isUp = eqData[eqData.length-1] >= eqData[0];
    const lineColor = isUp ? '#3fb950' : '#f85149';

    const ctx = document.getElementById('equityChart').getContext('2d');
    const grad = ctx.createLinearGradient(0,0,0,280);
    const rgb = isUp ? '63,185,80' : '248,81,73';
    grad.addColorStop(0,   `rgba(${rgb},0.18)`);
    grad.addColorStop(0.5, `rgba(${rgb},0.06)`);
    grad.addColorStop(1,   `rgba(${rgb},0.0)`);
    if (equityChart) equityChart.destroy();

    equityChart = new Chart(ctx, {
        type: 'line',
        data: { labels, datasets: [{
            label: 'Equity (USDT)',
            data: eqData,
            borderColor: lineColor,
            backgroundColor: grad,
            borderWidth: 1.5,
            fill: true,
            tension: 0.42,
            pointRadius: 0,
            pointHoverRadius: 4,
            pointHoverBackgroundColor: lineColor,
            pointHoverBorderColor: '#fff',
            pointHoverBorderWidth: 2,
        }]},
        options: {
            responsive: true,
            maintainAspectRatio: false,
            animation: { duration: 400, easing: 'easeInOutQuart' },
            interaction: { mode: 'index', intersect: false },
            plugins:{
                legend: { display: false },
                tooltip: {
                    backgroundColor: 'rgba(13,17,23,0.92)',
                    titleColor: '#8b949e',
                    bodyColor: lineColor,
                    borderColor: 'rgba(255,255,255,0.08)',
                    borderWidth: 1,
                    padding: 10,
                    cornerRadius: 8,
                    displayColors: false,
                    callbacks: {
                        title: items => items[0].label + ' WIB',
                        label: c => 'Equity  ' + fmtUSD.format(c.raw),
                        afterLabel: c => {
                            const idx = c.dataIndex;
                            if(idx===0) return '';
                            const diff = eqData[idx] - eqData[idx-1];
                            return (diff>=0?'▲ +':'▼ ') + fmtUSD.format(diff);
                        }
                    }
                }
            },
            scales:{
                x:{
                    display: true,
                    ticks:{
                        color: '#555',
                        maxTicksLimit: tf==='1D' ? 12 : tf==='7D' ? 7 : tf==='1M' ? 10 : 12,
                        maxRotation: 0,
                        font: { size: 10 }
                    },
                    grid: { display: false },
                    border: { display: false }
                },
                y:{
                    ticks:{color:'#8b949e', callback:v=>fmtUSD.format(v)},
                    grid:{color:'#30363d'},
                    border:{display:false}
                }
            }
        }
    });
}

async function fetchData() {
    try {
        const resp = await fetch('/api/data');
        const data = await resp.json(); window._appData = data;
        const { positions, total_margin, total_pnl, balance_free, history, curve, time } = data;

        document.getElementById('pos-count').innerText = positions.length;
        const wrEl = document.getElementById('kpi-wr');
        const wr = data.kpi.wr || 0;
        wrEl.innerText = wr + '%';
        wrEl.style.color = wr >= 50 ? '#3fb950' : '#f85149';
        document.getElementById('total-margin').innerText = fmtUSD.format(total_margin);
        
        const pnlEl = document.getElementById('total-pnl');
        pnlEl.innerText = (total_pnl > 0 ? '+' : '') + fmtUSD.format(total_pnl);
        pnlEl.className = `summary-value text-numeric ${total_pnl >= 0 ? 'pnl-positive' : 'pnl-negative'}`;

        const tbody = document.querySelector('#positions-table tbody');
        tbody.innerHTML = '';
        if (positions.length === 0) {
            tbody.innerHTML = '<tr><td colspan="10" class="text-center text-muted py-4">No active positions</td></tr>';
        } else {
            positions.forEach(p => {
                const sideClass = p.direction === 'LONG' ? 'badge-long' : 'badge-short';
                const pnlClass = p.pnl_usd >= 0 ? 'pnl-positive' : 'pnl-negative';
                const pnlSign = p.pnl_usd > 0 ? '+' : '';
                tbody.innerHTML += `<tr>
                    <td><strong>${p.symbol}</strong></td>
                    <td><span class="badge ${sideClass}">${p.direction}</span></td>
                    <td class="text-end text-numeric">${p.leverage}x</td>
                    <td class="text-end text-numeric">${fmtNum.format(p.quantity)}</td>
                    <td class="text-end text-numeric">${fmtNum.format(p.entry)}</td>
                    <td class="text-end text-numeric">${p.mark ? fmtNum.format(p.mark) : '--'}</td>
                    <td class="text-end text-numeric">${fmtNum.format(p.sl)}</td>
                    <td class="text-end text-numeric">${fmtUSD.format(p.margin)}</td>
                    <td class="text-end text-numeric ${pnlClass}">${pnlSign}${fmtUSD.format(p.pnl_usd)}</td>
                    <td class="text-end text-numeric ${pnlClass}">${pnlSign}${p.pnl_pct.toFixed(2)}%</td>
                </tr>`;
            });
        }

        const histBody = document.querySelector('#history-table tbody');
        histBody.innerHTML = '';
        if (history.length === 0) {
            histBody.innerHTML = '<tr><td colspan="9" class="text-center text-muted py-4">No closed trades</td></tr>';
        } else {
            history.forEach((h, idx) => {
                const sideClass = h.direction === 'LONG' ? 'badge-long' : 'badge-short';
                const pnlClass = h.pnl_usd >= 0 ? 'pnl-positive' : 'pnl-negative';
                const pnlSign = h.pnl_usd > 0 ? '+' : '';
                const closedTime = (() => {
                  if(!h.closed_at) return '--';
                  const d = new Date(new Date(h.closed_at).getTime() + 7*3600*1000);
                  const mo = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'][d.getUTCMonth()];
                  return `${mo} ${String(d.getUTCDate()).padStart(2,'0')} ${String(d.getUTCHours()).padStart(2,'0')}:${String(d.getUTCMinutes()).padStart(2,'0')}`;
                })();
                const rowNum = history.length - idx;
                histBody.innerHTML += `<tr>
                    <td class="text-muted">#${rowNum}</td>
                    <td>${closedTime}</td>
                    <td><strong>${h.symbol}</strong></td>
                    <td><span class="badge ${sideClass}">${h.direction}</span></td>
                    <td class="text-end text-numeric">${fmtNum.format(h.quantity)}</td>
                    <td class="text-end text-numeric">${h.entry_price != null ? fmtNum.format(h.entry_price) : '—'}</td>
                    <td class="text-end text-numeric">${h.exit_price != null ? fmtNum.format(h.exit_price) : '—'}</td>
                    <td class="text-end text-numeric ${pnlClass}">${pnlSign}${fmtUSD.format(h.pnl_usd)}</td>
                    <td class="text-end"><span class="badge bg-secondary opacity-75">${h.status}</span></td>
                </tr>`;
            });
        }

        window._curve = curve;
        buildChart(curve);
        document.getElementById('refresh-time').innerHTML = `<span style="display:inline-block; width:8px; height:8px; background:#3fb950; border-radius:50%; margin-right:6px; box-shadow: 0 0 8px #3fb950;"></span> Live · Last sync: ${time}`;
    } catch (err) {
        console.error(err);
        document.getElementById('refresh-time').innerHTML = `<span style="color:#f85149;">Disconnected</span>`;
    }
}

function updateBtn(btn) {
    document.querySelectorAll('#tf-btns button').forEach(b => {
        b.classList.remove('text-info', 'active');
        b.classList.add('text-secondary');
    });
    btn.classList.remove('text-secondary');
    btn.classList.add('text-info', 'active');
    if (window._curve) buildChart(window._curve);
}

fetchData();
setInterval(fetchData, 10000);
</script>
</body>
</html>"""

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=8080)
