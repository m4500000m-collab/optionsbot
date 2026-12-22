import datetime
import math
import os
import warnings
from pathlib import Path

import requests
import yfinance as yf
from scipy.stats import norm

warnings.filterwarnings("ignore", category=DeprecationWarning)

SYMBOLS = ["NVDA", "AAPL", "MSFT", "TSLA", "AMD"]
MAX_SPREAD = 0.08
MIN_VOLUME = 500
TOP_N = 5
CHECK_INTERVAL = 180

CACHE_FILE = Path("/tmp/sent_cache.txt")

TELEGRAM_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "@tabuk_opt_45000").strip()


def bs_delta(S, K, T, r, sigma, kind):
    if S <= 0 or K <= 0 or T <= 0 or sigma <= 0:
        return 0.0
    d1 = (math.log(S / K) + (r + 0.5 * sigma * sigma) * T) / (sigma * math.sqrt(T))
    return float(norm.cdf(d1) if kind == "call" else norm.cdf(d1) - 1.0)


def bs_theta(S, K, T, r, sigma, kind):
    if S <= 0 or K <= 0 or T <= 0 or sigma <= 0:
        return 0.0
    d1 = (math.log(S / K) + (r + 0.5 * sigma * sigma) * T) / (sigma * math.sqrt(T))
    d2 = d1 - sigma * math.sqrt(T)
    term1 = -(S * norm.pdf(d1) * sigma) / (2.0 * math.sqrt(T))
    theta_year = (
        term1 - r * K * math.exp(-r * T) * norm.cdf(d2)
        if kind == "call"
        else term1 + r * K * math.exp(-r * T) * norm.cdf(-d2)
    )
    return float(theta_year / 365.0)


def send_tg(msg):
    if not TELEGRAM_TOKEN:
        print("TG: missing TELEGRAM_BOT_TOKEN", flush=True)
        return
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
            data={
                "chat_id": TELEGRAM_CHAT_ID,
                "text": msg,
                "parse_mode": "HTML",
            },
            timeout=15,
        )
        print("TG:", r.status_code, flush=True)
    except Exception as e:
        print("TG error:", e, flush=True)


def run_once():
    seen = set(CACHE_FILE.read_text(encoding="utf-8").splitlines()) if CACHE_FILE.exists() else set()
    candidates = []

    for sym in SYMBOLS:
        print(f"Scanning {sym}...", flush=True)
        t = yf.Ticker(sym)
        spot = 0.0
        try:
            hist = t.history(period="1d")
            if hist is not None and not hist.empty:
                spot = float(hist["Close"].iloc[-1])
        except Exception:
            spot = 0.0

        beta = 1.0
        exps = list(getattr(t, "options", ()) or ())[:2]
        for exp in exps:
            try:
                days = max(1, (datetime.date.fromisoformat(str(exp)[:10]) - datetime.date.today()).days)
                T_exp = days / 365.0
            except Exception:
                T_exp = 7.0 / 365.0

            try:
                ch = t.option_chain(exp)
            except Exception:
                continue

            for kind, df in (("call", ch.calls), ("put", ch.puts)):
                if df is None or df.empty:
                    continue
                for _, r in df.iterrows():
                    bid = float(r.get("bid") or 0)
                    ask = float(r.get("ask") or 0)
                    v_raw = r.get("volume")
                    vol = 0 if (v_raw is None or math.isnan(float(v_raw))) else int(float(v_raw))
                    spread = ask - bid
                    if bid <= 0 or ask <= 0 or spread > MAX_SPREAD or vol < MIN_VOLUME:
                        continue
                    iv_raw = r.get("impliedVolatility")
                    iv = float(iv_raw) if (iv_raw is not None and not math.isnan(float(iv_raw)) and float(iv_raw) > 0) else 0.3
                    K = float(r.get("strike") or 0)
                    S_px = spot or K
                    delta = bs_delta(S_px, K, T_exp, 0.04, iv, kind)
                    _theta = bs_theta(S_px, K, T_exp, 0.04, iv, kind)
                    if abs(delta) < min(0.05, 2.0 * abs(beta) * 0.35):
                        continue
                    cid = str(r.get("contractSymbol") or f"{sym}{exp}{kind}")
                    if cid in seen:
                        continue

                    exp_short = str(exp)[5:10]
                    row = (
                        f"{sym:<4} {kind.upper()[:1]:<1}  {exp_short:<5} "
                        f"{K:<5.0f} {bid:.2f}/{ask:.2f} {vol:<4} {delta:+.2f}"
                    )
                    candidates.append((spread, -vol, cid, row))

    candidates.sort(key=lambda x: (x[0], x[1]))
    top = candidates[:TOP_N]

    if top:
        header = "SYM  T  EXP    STRK  BID/ASK   VOL  DEL"
        sep = "-" * len(header)
        table = "\n".join([header, sep] + [item[3] for item in top])
        msg = f"<b>Top {len(top)} Filtered Contracts</b>\n<pre>{table}</pre>"
        send_tg(msg)

        for _, _, cid, _ in top:
            seen.add(cid)
        CACHE_FILE.write_text("\n".join(sorted(seen)), encoding="utf-8")
    else:
        print("No picks matched.", flush=True)


if __name__ == "__main__":
    run_once()
