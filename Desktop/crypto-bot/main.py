import ccxt
import pandas as pd
import json
import os
import requests
import ta
import time
from datetime import datetime, timezone

TELEGRAM_TOKEN = "7374947003:AAH5dHYuJ5opo7jIqroOocI5LqbEPks1jaQ"
CHAT_ID = "@cryptosignal636"

SENT_SIGNALS_FILE = "sent_signals.json"
OPEN_TRADES_FILE = "open_trades.json"
CLOSED_TRADES_FILE = "closed_trades.json"
TIMEFRAMES = ["1h", "4h", "1d"]

def load_json(file):
    if os.path.exists(file):
        with open(file, "r") as f:
            return json.load(f)
    return {}

def save_json(file, data):
    with open(file, "w") as f:
        json.dump(data, f, indent=4)

def send_telegram_message(message):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    data = {"chat_id": CHAT_ID, "text": message, "parse_mode": "Markdown"}
    requests.post(url, data=data)

def already_sent(symbol_timeframe, signals):
    return signals.get(symbol_timeframe) == datetime.now(timezone.utc).strftime("%Y-%m-%d")

def mark_as_sent(symbol_timeframe, signals):
    signals[symbol_timeframe] = datetime.now(timezone.utc).strftime("%Y-%m-%d")

def archive_closed_trade(trade, result):
    closed_trades = load_json(CLOSED_TRADES_FILE)
    trade["closed_at"] = datetime.now(timezone.utc).isoformat()
    trade["result"] = result
    key = f"{trade['symbol']}|{trade['timeframe']}|{trade['date']}"
    closed_trades[key] = trade
    save_json(CLOSED_TRADES_FILE, closed_trades)

def analyze_symbol(symbol, df, timeframe):
    df['EMA20'] = df['close'].ewm(span=20).mean()
    df['EMA50'] = df['close'].ewm(span=50).mean()
    df['volume_ma'] = df['volume'].rolling(window=20).mean()
    df['RSI'] = ta.momentum.RSIIndicator(close=df['close'], window=14).rsi()
    macd = ta.trend.MACD(close=df['close'])
    df['MACD'] = macd.macd()
    df['MACD_signal'] = macd.macd_signal()

    last = df.iloc[-1]

    if last['close'] > last['EMA50'] > last['EMA20'] and \
       last['volume'] > 1.5 * last['volume_ma'] and \
       last['RSI'] > 60 and last['MACD'] > last['MACD_signal'] > 0:

        entry = round(last['close'], 4)
        stop_loss = round(entry * 0.9, 4)
        tp1 = round(entry * 1.1, 4)
        tp2 = round(entry * 1.3, 4)
        tp3 = round(entry * 2.0, 4)
        rsi = round(last['RSI'], 2)

        message = (
            f"🚀 *إشارة إيجابية (Breakout + Volume + Indicators)*\n"
            f"📉 الزوج: {symbol}\n"
            f"⏰ الفريم: {timeframe}\n"
            f"📌 *منطقة الدخول*: {entry}\n"
            f"🎯 *الأهداف*:\n"
            f"• TP1: {tp1}\n• TP2: {tp2}\n• TP3: {tp3}\n"
            f"🛡 *وقف الخسارة*: {stop_loss}\n"
            f"📊 *RSI*: {rsi}\n"
            f"📈 *MACD تقاطع إيجابي*\n"
            f"#CryptoSignal 🔍"
        )

        open_trades = load_json(OPEN_TRADES_FILE)
        trade_key = f"{symbol}|{timeframe}"
        open_trades[trade_key] = {
            "date": datetime.now(timezone.utc).isoformat(),
            "entry": entry,
            "tp1": tp1,
            "tp2": tp2,
            "tp3": tp3,
            "sl": stop_loss,
            "status": "open",
            "symbol": symbol,
            "timeframe": timeframe
        }
        save_json(OPEN_TRADES_FILE, open_trades)

        return message
    return None

def monitor_open_trades(exchange):
    open_trades = load_json(OPEN_TRADES_FILE)
    updated = False
    to_remove = []

    for key, trade in open_trades.items():
        if trade["status"] == "closed":
            continue

        symbol = trade["symbol"]
        try:
            price = exchange.fetch_ticker(symbol)["last"]

            if price <= trade["sl"]:
                send_telegram_message(
                    f"❌ *صفقة مغلقة بوقف الخسارة*\n📉 الزوج: {symbol}\n🛡 وقف الخسارة: {trade['sl']}\n🔻 السعر الحالي: {price}\n#CryptoSignal"
                )
                trade["status"] = "closed"
                archive_closed_trade(trade, "SL")
                to_remove.append(key)
                updated = True

            elif price >= trade["tp3"]:
                send_telegram_message(
                    f"🎯 *TP3 تحقق - الصفقة أُغلقت بالكامل!*\n📈 الزوج: {symbol}\n🎉 الهدف: {trade['tp3']}\n✅ السعر الحالي: {price}\n#CryptoSignal"
                )
                trade["status"] = "closed"
                archive_closed_trade(trade, "TP")
                to_remove.append(key)
                updated = True

            elif price >= trade["tp2"] and trade["status"] not in ["tp2", "tp3", "partial_tp2"]:
                send_telegram_message(
                    f"🎯 *TP2 تحقق (مفتوحة جزئيًا)*\n📈 الزوج: {symbol}\n✅ السعر الحالي: {price}\n#CryptoSignal"
                )
                trade["status"] = "partial_tp2"
                updated = True

            elif price >= trade["tp1"] and trade["status"] == "open":
                send_telegram_message(
                    f"🎯 *TP1 تحقق (مفتوحة جزئيًا)*\n📈 الزوج: {symbol}\n✅ السعر الحالي: {price}\n#CryptoSignal"
                )
                trade["status"] = "partial_tp1"
                updated = True

        except Exception as e:
            print(f"⚠️ خطأ في مراقبة {symbol}: {type(e).__name__} - {e}")

    for key in to_remove:
        del open_trades[key]

    if updated:
        save_json(OPEN_TRADES_FILE, open_trades)

def main():
    exchange = ccxt.binance({
        'enableRateLimit': True,
        'timeout': 60000,
        'options': {'defaultType': 'spot'}
    })

    try:
        markets = exchange.load_markets()
    except Exception as e:
        print(f"❌ فشل تحميل الأسواق من Binance: {e}")
        return

    tickers = exchange.fetch_tickers()

    usdt_pairs = [
        symbol for symbol, data in markets.items()
        if symbol.endswith('/USDT')
        and not any(x in symbol for x in ["UP", "DOWN", "BULL", "BEAR"])
        and data.get("active", False)
        and data.get("spot", True)
        and tickers.get(symbol, {}).get('quoteVolume', 0) > 100000
    ]

    sent_signals = load_json(SENT_SIGNALS_FILE)

    for timeframe in TIMEFRAMES:
        for symbol in usdt_pairs:
            key = f"{symbol}|{timeframe}"
            try:
                if already_sent(key, sent_signals):
                    continue

                ohlcv = exchange.fetch_ohlcv(symbol, timeframe=timeframe, limit=150)
                if not ohlcv or len(ohlcv) < 50:
                    continue

                df = pd.DataFrame(ohlcv, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
                df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms', utc=True)

                signal = analyze_symbol(symbol, df, timeframe)
                if signal:
                    send_telegram_message(signal)
                    mark_as_sent(key, sent_signals)

            except Exception as e:
                print(f"⚠️ خطأ في {symbol} ({timeframe}): {type(e).__name__} - {e}")

    save_json(SENT_SIGNALS_FILE, sent_signals)
    monitor_open_trades(exchange)

# ✅ حلقة تشغيل مستمرة 24/24
if __name__ == "__main__":
    while True:
        try:
            now = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')
            print(f"🔁 بدء فحص جديد في {now} UTC")
            # send_telegram_message(f"🔁 بدء فحص جديد في {now} UTC")  # (اختياري)
            main()
        except Exception as e:
            print(f"❌ حدث خطأ أثناء التشغيل: {type(e).__name__} - {e}")
        print("⏳ الانتظار 5 دقائق حتى الفحص القادم...\n")
        time.sleep(300)
