import datetime
import math
import os
import urllib.parse
import urllib.request
import yfinance as yf

TICKERS = ["AAPL", "NVDA", "MSFT", "TSLA", "AMD", "META"]
MIN_SPREAD = 0.01
MAX_SPREAD = 0.08
MIN_VOLUME = 500
TOP_N = 8

RISK_FREE_RATE = 0.045
DEFAULT_IV = 0.35


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _norm_pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


def _years_to_expiry(exp_str: str) -> float:
    try:
        exp_date = datetime.date.fromisoformat(exp_str[:10])
        today = datetime.datetime.now(datetime.timezone.utc).date()
        days = max((exp_date - today).days, 1)
        return days / 365.0
    except Exception:
        return 7.0 / 365.0


def approx_greeks(
    side: str,
    spot: float,
    strike: float,
    exp_str: str,
    iv: float | None = None,
    r: float = RISK_FREE_RATE,
) -> tuple[float, float]:
    if spot <= 0 or strike <= 0:
        return (0.0, 0.0)

    vol = iv if (iv and 0.05 <= iv <= 5.0) else DEFAULT_IV
    t = _years_to_expiry(exp_str)
    sqrt_t = math.sqrt(t)

    d1 = (math.log(spot / strike) + (r + 0.5 * vol * vol) * t) / (vol * sqrt_t)
    d2 = d1 - vol * sqrt_t
    pdf_d1 = _norm_pdf(d1)

    if side == "C":
        delta = _norm_cdf(d1)
        theta_annual = (
            -(spot * pdf_d1 * vol) / (2.0 * sqrt_t)
            - r * strike * math.exp(-r * t) * _norm_cdf(d2)
        )
    else:
        delta = _norm_cdf(d1) - 1.0
        theta_annual = (
            -(spot * pdf_d1 * vol) / (2.0 * sqrt_t)
            + r * strike * math.exp(-r * t) * _norm_cdf(-d2)
        )

    theta_daily = theta_annual / 365.0
    return (delta, theta_daily)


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


def run_once() -> None:
    candidates = []
    for sym in TICKERS:
        try:
            tk = yf.Ticker(sym)
            exps = tk.options
            if not exps:
                continue

            spot = 0.0
            try:
                hist = tk.history(period="1d")
                if hist is not None and not hist.empty:
                    spot = float(hist["Close"].iloc[-1])
            except Exception:
                spot = 0.0

            exp = exps[0]
            chain = tk.option_chain(exp)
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
                    if spread < MIN_SPREAD or spread > MAX_SPREAD or vol < MIN_VOLUME:
                        continue

                    iv_raw = r.get("impliedVolatility")
                    iv = (
                        float(iv_raw)
                        if iv_raw is not None and math.isfinite(float(iv_raw)) and float(iv_raw) > 0
                        else None
                    )
                    delta, theta = approx_greeks(side, spot, strike, exp, iv=iv)
                    if abs(theta) >= abs(delta) * 0.5:
                        continue
                    candidates.append(
                        (vol, sym, exp, side, strike, bid, ask, spread, delta, theta)
                    )
        except Exception as exc:
            print(f"ERR {sym}: {exc}", flush=True)

    candidates.sort(key=lambda x: x[0], reverse=True)
    top = candidates[:TOP_N]

    if not top:
        send_telegram("No matching options found.")
        return

    lines = ["Options Picks (Ask/Bid):"]
    for vol, sym, exp, side, strike, bid, ask, spread, delta, theta in top:
        strike_fmt = int(strike) if float(strike).is_integer() else strike
        lines.append(
            f"{sym} {exp} {side}{strike_fmt} | {ask:.2f}/{bid:.2f} | "
            f"sp:{spread:.2f} | v:{int(vol)} | d:{delta:.2f} | th:{theta:.2f}"
        )

    send_telegram("\n".join(lines))


if __name__ == "__main__":
    run_once()
