import datetime
import json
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

# الفلاتر والإعدادات
MIN_DELTA = 0.70            # يفضّل عقود ITM (دلتا 0.70 فأعلى)
MIN_DTE_DAYS = 2            # يتخطى عقود 0DTE/1DTE ويأخذ أول انتهاء بعد يومين
CONTRACT_MULTIPLIER = 100   # مضاعف عقد الأوبشن الأمريكي (100 سهم)
DEDUP_FILE = "last_sent.json"
DEDUP_PRICE_CHANGE = 0.10   # يعيد إرسال العقد فقط إذا تغيّر سعره >= 10%

RISK_FREE_RATE = 0.045
DEFAULT_IV = 0.35

FAST_EMA = 9
SLOW_EMA = 21
RSI_PERIOD = 14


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


def pick_expiry(exps: list[str] | tuple[str, ...]) -> str:
    today = datetime.datetime.now(datetime.timezone.utc).date()
    for exp_str in exps:
        try:
            exp_date = datetime.date.fromisoformat(exp_str[:10])
            if (exp_date - today).days >= MIN_DTE_DAYS:
                return exp_str
        except Exception:
            continue
    return exps[0]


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


def _ema(values: list[float], period: int) -> float:
    if not values:
        return 0.0
    k = 2.0 / (period + 1.0)
    ema_val = values[0]
    for v in values[1:]:
        ema_val = v * k + ema_val * (1.0 - k)
    return ema_val


def _rsi(closes: list[float], period: int = RSI_PERIOD) -> float:
    if len(closes) <= period:
        return 50.0
    gains = 0.0
    losses = 0.0
    for i in range(len(closes) - period, len(closes)):
        diff = closes[i] - closes[i - 1]
        if diff > 0:
            gains += diff
        else:
            losses += -diff
    avg_gain = gains / period
    avg_loss = losses / period
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


def _bias_from_history(hist) -> tuple[str | None, float]:
    if hist is None or hist.empty or "Close" not in hist:
        return (None, 0.0)
    closes = [float(x) for x in hist["Close"].dropna().tolist()]
    if len(closes) < SLOW_EMA + 2:
        return (None, closes[-1] if closes else 0.0)

    spot = closes[-1]
    ema_fast = _ema(closes, FAST_EMA)
    ema_slow = _ema(closes, SLOW_EMA)
    rsi_val = _rsi(closes, RSI_PERIOD)

    if ema_fast > ema_slow and spot >= ema_fast and rsi_val >= 52.0:
        return ("C", spot)
    if ema_fast < ema_slow and spot <= ema_fast and rsi_val <= 48.0:
        return ("P", spot)
    return (None, spot)


def detect_bias(tk: yf.Ticker) -> tuple[str | None, float]:
    try:
        hist_15m = tk.history(period="5d", interval="15m")
        bias_15m, spot_15m = _bias_from_history(hist_15m)
        if bias_15m is None:
            return (None, spot_15m)

        # تأكيد الاتجاه على فاصل الساعة
        hist_1h = tk.history(period="1mo", interval="1h")
        bias_1h, _ = _bias_from_history(hist_1h)
        if bias_1h is not None and bias_1h != bias_15m:
            return (None, spot_15m)

        return (bias_15m, spot_15m)
    except Exception:
        return (None, 0.0)


def load_last_sent() -> dict[str, float]:
    try:
        if os.path.exists(DEDUP_FILE):
            with open(DEDUP_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return {str(k): float(v) for k, v in data.items()}
    except Exception:
        pass
    return {}


def save_last_sent(state: dict[str, float]) -> None:
    try:
        with open(DEDUP_FILE, "w", encoding="utf-8") as f:
            json.dump(state, f)
    except Exception:
        pass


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
    print("START", flush=True)
    last_sent = load_last_sent()
    new_state = dict(last_sent)

    candidates = []
    bias_ok = 0
    sv_ok = 0
    theta_ok = 0
    delta_ok = 0
    dedup_skipped = 0

    for sym in TICKERS:
        try:
            tk = yf.Ticker(sym)
            exps = tk.options
            if not exps:
                continue

            bias, spot = detect_bias(tk)
            if bias is None:
                continue
            bias_ok += 1

            exp = pick_expiry(exps)
            chain = tk.option_chain(exp)
            df = chain.calls if bias == "C" else chain.puts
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
                sv_ok += 1

                iv_raw = r.get("impliedVolatility")
                iv = (
                    float(iv_raw)
                    if iv_raw is not None and math.isfinite(float(iv_raw)) and float(iv_raw) > 0
                    else None
                )
                delta, theta = approx_greeks(bias, spot, strike, exp, iv=iv)
                if abs(theta) >= abs(delta) * 0.5:
                    continue
                theta_ok += 1

                if abs(delta) < MIN_DELTA:
                    continue
                delta_ok += 1

                strike_fmt = int(strike) if float(strike).is_integer() else strike
                key = f"{sym}{exp}{bias}{strike_fmt}"
                prev_ask = last_sent.get(key)
                if prev_ask and abs(ask - prev_ask) / prev_ask < DEDUP_PRICE_CHANGE:
                    dedup_skipped += 1
                    continue

                contract_value = ask * CONTRACT_MULTIPLIER
                candidates.append(
                    (
                        vol,
                        sym,
                        exp,
                        bias,
                        strike,
                        bid,
                        ask,
                        contract_value,
                        spread,
                        delta,
                        theta,
                        key,
                    )
                )
        except Exception as exc:
            print(f"ERR {sym}: {exc}", flush=True)

    print(
        f"DIAG bias_ok={bias_ok} spread_vol_ok={sv_ok} "
        f"theta_ok={theta_ok} delta_ok={delta_ok} "
        f"dedup_skipped={dedup_skipped} new_ok={len(candidates)}",
        flush=True,
    )

    candidates.sort(key=lambda x: x[0], reverse=True)
    top = candidates[:TOP_N]

    if not top:
        send_telegram("No matching options found.")
        return

    lines = ["Options Picks (ITM | Ask/Bid | Value):"]
    for (
        vol,
        sym,
        exp,
        side,
        strike,
        bid,
        ask,
        contract_value,
        spread,
        delta,
        theta,
        key,
    ) in top:
        strike_fmt = int(strike) if float(strike).is_integer() else strike
        bias_tag = "EMA↑" if side == "C" else "EMA↓"
        new_state[key] = ask
        lines.append(
            f"{sym} [{bias_tag}] {exp} {side}{strike_fmt} | {ask:.2f}/{bid:.2f} | "
            f"val:${contract_value:.2f} | sp:{spread:.2f} | v:{int(vol)} | "
            f"d:{delta:.2f} | th:{theta:.2f}"
        )

    save_last_sent(new_state)
    send_telegram("\n".join(lines))


if __name__ == "__main__":
    run_once()
