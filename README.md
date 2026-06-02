# Crypto Intraday Bot
**Signal Engine Intraday** — Binance Futures · ICT/SMC · Elliott Wave · On-Chain · Sentiment

---

## Cara Kerja (Workflow & Flowchart)

Alur kerja (workflow) bot dirancang secara sistematis untuk menyaring seluruh market dan hanya mengeksekusi setup *high probability* berbasis Order Block (OB) dan konfirmasi Multi-Timeframe.

```mermaid
flowchart TD
    A[BINANCE FUTURES\nScan Seluruh USDT Perpetual] --> B(Pre-Filter)
    B -->|Volume & MCap Check| C[MULTI-TIMEFRAME ANALYSIS\nH4, H1, M15, 1D]
    
    C -->|Deteksi Trend, OB, FVG| D[UNIFIED SCORING\n14 Layer Konfirmasi]
    
    D --> E{Threshold Evaluasi}
    E -->|Score >= 9| F[HIGH CONVICTION\nSiap Eksekusi]
    E -->|Score 6-8| G[MODERATE\nSkip Auto, Cuma Info]
    E -->|Score < 6| H[NO TRADE\nDibuang]
    
    F --> I[EXECUTION ENGINE\nauto_trader.py]
    
    I --> J[Order Placement]
    J --> K(Entry: Market/Limit di Zona OB LTF)
    J --> L(SL: Di Luar Batas OB + Buffer ATR)
    J --> M(TP1: OB Berlawanan Terdekat - Min 2R)
    
    M --> N[TRADE MONITORING]
    N --> O(Lacak Posisi Aktif)
    N --> P(Bersihkan Limit Order Tertinggal jika SL/TP Kena)
```

### Penjelasan Flowchart Eksekusi:
1. **Multi-Timeframe Analysis**: Bot memetakan struktur harga (HH/LL), Order Block (OB), Fair Value Gap (FVG), dan Liquidity Sweep dari H4 (Trend), H1 (Pullback), hingga M15 (Entry).
2. **Unified Scoring**: Sinyal dievaluasi melawati 14 filter, termasuk Fundamental (DefiLlama), Sentimen Funding Rate, pergerakan Paus (Whale), hingga Golden Cross/Death Cross.
3. **Smart Execution (Dynamic TP)**: 
   - **Entry**: Bot akan menembak posisi secara presisi di area Order Block (OB) M15.
   - **Stop Loss (SL)**: Disimpan secara aman di luar batas ekor (wick) OB ditambah buffer indikator ATR.
   - **Take Profit (TP1) Dinamis**: Tidak lagi mematok RR 1:2 secara kaku. Jika Trade LONG, bot mencari **Bearish OB** (area resistance/supply) di atasnya. Jika Trade SHORT, bot mencari **Bullish OB** (area support/demand) di bawahnya. RR minimum tetap dijaga 1:2.
   - **Take Profit Lanjutan (Moonbag)**: Sisa posisi dibiarkan berjalan menggunakan rasio Fibonacci 2.618R (TP2), 3.618R (TP3), hingga 4.236R (TP4).
4. **Trade Monitoring**: Bot secara periodik melacak order (sinkronisasi posisi) di Binance, memastikan jika harga menyentuh SL atau TP, semua antrean (limit order) tersisa dibersihkan agar margin akun tidak tersangkut.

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
