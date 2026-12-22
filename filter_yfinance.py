import time, math, requests, pathlib, yfinance as yf
from scipy.stats import norm
TELEGRAM_TOKEN = "9207952644:AAFUs_s44y20jSeC6g63ZsTY0QYMc7_W73k"
TELEGRAM_CHAT_ID = "@tabuk_opt_45000"
SYMBOLS = ["NVDA", "AAPL", "MSFT", "TSLA", "AMD"]
MAX_SPREAD = 0.08
MIN_VOLUME = 500
TOP_N = 5
CHECK_INTERVAL = 180
CACHE_FILE = pathlib.Path(r"C:\Users\m4500\OneDrive\Desktop\optionsBot\sent_cache.txt")
def bs_delta(S, K, T, r, sigma, kind):
    if S<=0 or K<=0 or T<=0 or sigma<=0: return 0.0
    d1 = (math.log(S/K)+(r+0.5*sigma*sigma)*T)/(sigma*math.sqrt(T))
    return float(norm.cdf(d1) if kind=="call" else norm.cdf(d1)-1.0)
def bs_theta(S, K, T, r, sigma, kind):
    if S <= 0 or K <= 0 or T <= 0 or sigma <= 0: return 0.0
    d1 = (math.log(S / K) + (r + 0.5 * sigma * sigma) * T) / (sigma * math.sqrt(T))
    d2 = d1 - sigma * math.sqrt(T)
    term1 = -(S * norm.pdf(d1) * sigma) / (2.0 * math.sqrt(T))
    theta_year = term1 - r * K * math.exp(-r * T) * norm.cdf(d2) if kind == "call" else term1 + r * K * math.exp(-r * T) * norm.cdf(-d2)
    return float(theta_year / 365.0)

def send_tg(msg):
    r = requests.post(f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage", data={"chat_id": TELEGRAM_CHAT_ID, "text": msg}, timeout=15)
    print("TG:", r.status_code)
def run_once():
    seen = set(CACHE_FILE.read_text(encoding="utf-8").splitlines()) if CACHE_FILE.exists() else set()
    picks = []
    for sym in SYMBOLS:
        t = yf.Ticker(sym)
        info = getattr(t, "fast_info", None)
        spot = float(getattr(info, "last_price", 0) or 0)
        beta = 1.0
        try:
            beta = float((t.info or {}).get("beta") or 1.0)
        except Exception: pass
        exps = list(getattr(t, "options", ()) or ())[:2]
        for exp in exps:
            try:
                days = max(1, (datetime.date.fromisoformat(str(exp)[:10]) - datetime.date.today()).days)
                T_exp = days / 365.0
            except Exception:
                T_exp = 7.0 / 365.0
            ch = t.option_chain(exp)
            for kind, df in (("call", ch.calls), ("put", ch.puts)):
                if df is None or df.empty: continue
                for _, r in df.iterrows():
                    bid = float(r.get("bid") or 0); ask = float(r.get("ask") or 0); v_raw = r.get("volume"); vol = 0 if (v_raw is None or v_raw != v_raw) else int(float(v_raw))
                    spread = ask - bid
                    if bid<=0 or ask<=0 or spread<0 or spread>MAX_SPREAD or vol<MIN_VOLUME: continue
                    iv = float(r.get("impliedVolatility") or 0.3)
                    K = float(r.get("strike") or 0)
                    S_px = spot or K
                    delta = bs_delta(S_px, K, T_exp, 0.04, iv, kind)
                    theta = bs_theta(S_px, K, T_exp, 0.04, iv, kind)
                    if abs(delta) < min(0.95, 2.0 * abs(beta) * 0.35): continue
                    cid = str(r.get("contractSymbol") or f"{sym}{exp}{K}{kind}")
                    if cid in seen: continue
                    line = f"{sym} {kind.upper()} | Exp={exp} | Strike={K} | Bid={bid:.2f} Ask={ask:.2f} (sp={spread:.2f}) | Vol={vol} | d={delta:.2f} | th={theta:.2f} | {cid}"
                    picks.append((spread, -vol, line, cid))
    picks.sort()
    top = picks[:TOP_N]
    if top:
        msg = f"Top {len(top)} filtered contracts:\n" + "\n".join(x[2] for x in top)
        send_tg(msg)
        seen.update(x[3] for x in top)
        CACHE_FILE.write_text("\n".join(sorted(seen))+"\n", encoding="utf-8")
    else:
        print("No matching contracts this round")
if __name__ == "__main__":
    print("Filter started...")
    while True:
        try: run_once()
        except Exception as ex: print("ERR:", ex)
        time.sleep(CHECK_INTERVAL)
