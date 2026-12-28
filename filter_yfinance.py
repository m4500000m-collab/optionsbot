def run_once() -> None:
    candidates = []
    bias_ok = 0
    sv_ok = 0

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

            exp = exps[0]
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
                candidates.append(
                    (vol, sym, exp, bias, strike, bid, ask, spread, delta, theta)
                )
        except Exception as exc:
            print(f"ERR {sym}: {exc}", flush=True)

    print(
        f"DIAG bias_ok={bias_ok} spread_vol_ok={sv_ok} theta_ok={len(candidates)}",
        flush=True,
    )

    candidates.sort(key=lambda x: x[0], reverse=True)
    top = candidates[:TOP_N]

    if not top:
        send_telegram("No matching options found.")
        return

    lines = ["Options Picks (Ask/Bid):"]
    for vol, sym, exp, side, strike, bid, ask, spread, delta, theta in top:
        strike_fmt = int(strike) if float(strike).is_integer() else strike
        bias_tag = "EMA↑" if side == "C" else "EMA↓"
        lines.append(
            f"{sym} [{bias_tag}] {exp} {side}{strike_fmt} | {ask:.2f}/{bid:.2f} | "
            f"sp:{spread:.2f} | v:{int(vol)} | d:{delta:.2f} | th:{theta:.2f}"
        )

    send_telegram("\n".join(lines))
