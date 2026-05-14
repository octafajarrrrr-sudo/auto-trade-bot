# Crypto Intraday Bot
**Signal Engine Intraday** — Binance Futures · ICT/SMC · Elliott Wave · On-Chain · Sentiment

---

## Cara Kerja (Workflow)

```
BINANCE FUTURES
(fapi.binance.com)
  │ Scan semua USDT Perpetual
  │ Filter by volume → validasi MCap (CMC/CoinGecko)
  ▼
MULTI-TIMEFRAME ANALYSIS
  H4  → Trend bias (structure, EMA 20/50/200, Elliott, Wyckoff)
  H1  → Zone & pullback (structure, FVG, liquidity)
  M15 → Entry trigger (OB Strength, FVG, sweep)
  1D  → Regime context (BTC weekly EMA200)
  ▼
UNIFIED SCORING (14 poin direktional)
  L1 Regime   (0-2)  BTC weekly EMA trend
  L2 Structure (0-3) H4 BOS/CHoCH/HH+HL
  L3 EMA       (0-2) Alignment EMA20/50/200
  L4 Elliott   (0-1) Posisi dalam impulse wave
  L5 LTF       (0-1) H1+M15 konfirmasi searah
  L6 Fund      (0-1) FDV ratio, volume, RS vs BTC
  L7 DeFi      (0-1) DefiLlama TVL, unlock, hacks
  L8 Sentiment (0-1) Funding rate, LSR, taker, CMC
  L9 Whale     (0-1) Transaksi paus, inflow/outflow
  L10 GC/DC    (0-1) Golden Cross / Death Cross Bias
  ▼
THRESHOLD
  >= 9  → HIGH CONVICTION → Eksekusi Otomatis & Signal Telegram
   6-8  → MODERATE → hanya via /analyze
  < 6   → NO TRADE → dibuang
  ▼
EXECUTION
  Entry : Limit Order Presisi di Tepi Order Block (OB) LTF
  SL    : max(ATR×1.5, 3% dari entry) atau batas luar OB
  TP1   : +2R    | TP2 : +2.618R
  TP3   : +3.618R| TP4 : +4.236R
  ▼
TELEGRAM      JOURNAL (SQLite)      DASHBOARD (Flask)
  Kirim card    Log sinyal            Live monitoring
  Paper trade   Track status          Auto price check
  Auto-scan     Winrate stats         PnL realtime
```

---

## Setup

### 1. Install
```bash
git clone <repo-url> && cd crypto_bias_bot
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
```

### 2. Isi API Keys di `core/config.py`
```python
BINANCE_API_KEY    = "..."  # Market data + rate limit upgrade + Auto Trade
BINANCE_SECRET_KEY = "..."  # Pasangan API key
CMC_API_KEY        = "..."  # Fundamental + global metrics + trending
TELEGRAM_BOT_TOKEN = "..."  # Dari @BotFather
TELEGRAM_CHAT_ID   = "..."  # ID kamu (dari @userinfobot)
```

### 3. Deploy VPS
```bash
chmod +x deploy.sh && sudo bash deploy.sh
# Cek logs: journalctl -u cryptobot -f
```

### 4. Dashboard (terminal terpisah)
```bash
python dashboard.py
# Akses: http://IP_VPS:8080
# Buka port: ufw allow 8080
```

---

## Perintah Telegram

### Analisa & Scanning
| Command | Fungsi |
|---------|--------|
| `/analyze SOL` | Full 14-layer report 1 koin |
| `/scan` | Scan futures market → TOP N sinyal terkuat |
| `/scanall` | Scan → tampilkan semua yang lolos threshold |

### Auto Trading & Paper Trade
| Command | Fungsi |
|---------|--------|
| `/paper` | Lihat semua open paper trades |
| `/paperstats` | Winrate & statistik paper trade |
| `/closepapr 3 98000` | Tutup paper trade #3 di harga 98000 |
| `/auto` | Lihat semua posisi Auto Trade yang sedang aktif |

### Settings (tidak perlu buka script)
| Command | Fungsi | Default |
|---------|--------|---------|
| `/settings` | Tampilkan semua setting | — |
| `/setmcap 100` | Min MCap $100 juta | $50M |
| `/setscore 9` | Min confluence score | 9/14 |
| `/setmod 6` | Moderate confluence score | 6/14 |
| `/settf 4h 1h 15m` | Timeframe bias/struktur/entry | 4h/1h/15m |
| `/setmode intraday` | Mode preset (auto-set TF) | intraday |
| `/setinterval 4` | Interval auto-scan (jam) | 4 |

---

## File Structure Terbaru
Kode telah disusun ulang berdasarkan domain agar lebih rapi:
```
crypto_bias_bot/
├── main.py          — Entry point bot: integrasi analyzer, bot, & auto-trade
├── dashboard.py     — Flask server web (Monitoring UI)
├── bot.py           — Setup command Telegram
│
├── core/            — Inti Konfigurasi & Penyimpanan
│   ├── config.py    (API Keys & konstanta)
│   ├── settings.py  (Load/Save setting dinamis via JSON)
│   └── journal.py   (Operasi Database SQLite)
│
├── analysis/        — Logika Teknikal & Scoring
│   ├── analyzer.py  (14-point scoring engine)
│   └── technical.py (ICT/SMC, OB detection, EMA, Elliott Wave)
│
├── data/            — API Data Tambahan
│   ├── defillama.py (TVL, unlocks, hacks)
│   ├── sentiment.py (Funding, LSR, Open Interest)
│   └── whale.py     (Tracking transaksi paus Binance)
│
├── execution/       — Modul Perdagangan
│   ├── auto_trader.py (Eksekusi Live Binance Futures)
│   ├── paper_trader.py(Simulasi / Demo Trade)
│   └── risk_manager.py(Penghitung ukuran lot/posisi)
│
├── templates/       — HTML untuk Web Dashboard
└── tests/           — Script pengujian & backtest
```
