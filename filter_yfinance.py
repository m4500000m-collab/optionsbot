import os
import urllib.parse
import urllib.request
import yfinance as yf

TICKERS = ["SPY", "QQQ", "AAPL", "NVDA", "MSFT", "TSLA", "AMD", "META"]
MAX_SPREAD = 0.08
MIN_VOLUME = 500
TOP_N = 8


def send_telegram(text: str) -> None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        print("TG: missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID", flush=True)
        return
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = urllib.parse.urlencode({"chat_id": chat_id, "text": text}).encode("utf-8")
    req = urllib.request.Request(url, data=payload, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            print(f"TG: {resp.status}", flush=True)
    except urllib.error.HTTPError as err:
        body = err.read().decode("utf-8", errors="replace")
        print(f"TG error: {err} | {body}", flush=True)
    except Exception as exc:
        print(f"TG error: {exc}", flush=True)
        print(f"TG error: {err} | {body}", flush=True)
    except Exception as exc:
        print(f"TG error: {exc}", flush=True)
    print(f"TG error: {err} | {body}", flush=True)
except Exception as exc:
    print(f"TG error: {exc}", flush=True)

def run_once() -> None:
    candidates = []
    for sym in TICKERS:
        try:
            tk = yf.Ticker(sym)
            exps = tk.options
            if not exps:
                continue
            chain = tk.option_chain(exps[0])
            for side, df in (("C", chain.calls), ("P", chain.puts)):
                if df is None or df.empty:
                    continue
                for _, r in df.iterrows():
                    bid = float(r.get("bid") or 0.0)
                    ask = float(r.get("ask") or 0.0)
                    vol = float(r.get("volume") or 0.0)
                    strike = float(r.get("strike") or 0.0)
                    if bid <= 0 or ask <= 0 or ask < bid:
                        continue
                    spread = ask - bid
                    if spread > MAX_SPREAD or vol < MIN_VOLUME:
                        continue
                    candidates.append((vol, sym, exps[0], side, strike, bid, ask, spread))
        except Exception as exc:
            print(f"ERR {sym}: {exc}", flush=True)

    candidates.sort(key=lambda x: x[0], reverse=True)
    top = candidates[:TOP_N]
    if not top:
        print("No picks matched.", flush=True)
        return

    lines = ["Options Picks (Ask/Bid):"]
    for vol, sym, exp, side, strike, bid, ask, spread in top:
        lines.append(f"{sym} {exp} {side}{strike:.0f} | {ask:.2f}/{bid:.2f} | sp:{spread:.2f} | v:{int(vol)}")

    msg = "\n".join(lines)
    print(f"Picks: {len(top)}", flush=True)
    send_telegram(msg)


if __name__ == "__main__":
    run_once()
