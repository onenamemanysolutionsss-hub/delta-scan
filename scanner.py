import requests, json, os, html, base64, time; TELEGRAM_BOT_TOKEN = os.environ.get('TELEGRAM_BOT_TOKEN', '').strip(); TELEGRAM_CHAT_ID = os.environ.get('TELEGRAM_CHAT_ID', '').strip(); TELEGRAM_STATE_FILE = 'telegram_sent_signals.json'
if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
    raise SystemExit('GitHub Secrets mein TELEGRAM_BOT_TOKEN aur TELEGRAM_CHAT_ID daalein.')

def _valid_shot(b64):
    """True sirf tab jab base64 sahi ho aur andar PNG image ho."""
    try:
        return base64.b64decode(b64, validate=True).startswith(b'\x89PNG\r\n\x1a\n')
    except (ValueError, TypeError):
        return False

def _load_telegram_state():
    """State: {signal key: {'text_sent', 'photo_sent', pending message/photo}}."""
    try:
        with open(TELEGRAM_STATE_FILE, 'r', encoding='utf-8') as f:
            data = json.load(f)
        if isinstance(data, list):  # purana format: sirf text bhejne ka record; photo ka saboot nahi
            # caption '' taaki purana code (rollback) bhi entry rakhe aur text dobara na bheje
            return {str(k): {'text_sent': True, 'photo_sent': False, 'photo_unknown': True, 'caption': ''} for k in data}
        if not isinstance(data, dict):
            raise ValueError('state dict nahi hai')
    except FileNotFoundError:
        return {}
    except ValueError as exc:  # JSONDecodeError aur UnicodeDecodeError dono
        print(f'Telegram state kharab hai, nayi state se shuru ({type(exc).__name__}). Purane alert dobara aa sakte hain.')
        os.replace(TELEGRAM_STATE_FILE, TELEGRAM_STATE_FILE + '.corrupt')
        return {}
    state = {}
    for key, e in data.items():
        if isinstance(e, dict) and (e.get('photo_sent') or (isinstance(e.get('caption'), str) and (e.get('text_sent') or isinstance(e.get('msg'), str)))):
            state[key] = {**e, 'text_sent': bool(e.get('text_sent')), 'photo_sent': bool(e.get('photo_sent'))}
        else:
            print(f'Telegram state: kharab entry hata di: {key}')
    return state

def _save_telegram_state(state):
    tmp = TELEGRAM_STATE_FILE + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(state, f, ensure_ascii=False)
    os.replace(tmp, TELEGRAM_STATE_FILE)

def _read_shot(path):
    """Screenshot ko base64 mein lao; file missing ya khali ho to ''."""
    try:
        with open(path, 'rb') as f:
            shot = base64.b64encode(f.read()).decode('ascii')
        return shot if _valid_shot(shot) else ''
    except OSError:
        return ''

def _telegram_post(method, **kwargs):
    """Returns (ok, retry_after_seconds). Token kabhi print nahi hota."""
    try:
        response = requests.post(f'https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/{method}', **kwargs)
        result = response.json()
        if response.ok and result.get('ok'):
            return True, 0
        print(f"Telegram {method} error: {result.get('error_code')} {result.get('description')}")
        return False, int((result.get('parameters') or {}).get('retry_after', 0))
    except Exception as exc:
        print(f'Telegram {method} failed: {type(exc).__name__}')
        return False, 0

# Telegram slow ho to scan step (8 min) na toote: ek run mein screenshot par 90s, text par alag 30s,
# aur run shuru hone ke 390s baad naya send nahi. Text ka alag time, taaki screenshot use na kha jayein.
TELEGRAM_BUDGET = {'text': 30, 'photo': 90}
TELEGRAM_CLOCK = {'text': 0.0, 'photo': 0.0, 'stop_at': None}

def telegram_new_run():
    TELEGRAM_CLOCK.update(text=0.0, photo=0.0, stop_at=time.monotonic() + 390)

def _telegram_left(kind):
    left = TELEGRAM_BUDGET[kind] - TELEGRAM_CLOCK[kind]
    if TELEGRAM_CLOCK['stop_at'] is not None:
        left = min(left, TELEGRAM_CLOCK['stop_at'] - time.monotonic())
    return left

def _timed(kind, func, *args, **kwargs):
    start = time.monotonic()
    try:
        return func(*args, **kwargs)
    finally:
        TELEGRAM_CLOCK[kind] += time.monotonic() - start

def send_telegram_alerts(signal_df):
    """Text aur screenshot alag track hote hain; screenshot fail ho to agle scan mein sirf wahi dobara."""
    state = _load_telegram_state()
    rows = [] if signal_df is None or signal_df.empty else [row for _, row in signal_df.iterrows()]
    for row in rows:
        key = '|'.join((str(row.get(k, '')) for k in ['Coin', 'Signal Type', 'Side', 'Rejection IST']))
        entry = state.get(key)
        if entry is None:
            coin = html.escape(str(row.get('Coin', '-')))
            entry = state[key] = {'text_sent': False, 'photo_sent': False, 'msg': f"DELTA SCANNER SIGNAL\nType: {html.escape(str(row.get('Signal Type', '-')))}\nCoin: <code>{coin}</code>\nSide: {html.escape(str(row.get('Side', '-')))}\nStructure: {html.escape(str(row.get('Structure', '-')))}\nMatch: {html.escape(str(row.get('Match%', '-')))}%\nLevel: {html.escape(str(row.get('Level', '-')))}\nRejection: {html.escape(str(row.get('Rejection IST', '-')))}\nSignal: {html.escape(str(row.get('Signal IST', '-')))}\nScanner alert only — no order placed.", 'caption': f"<code>{coin}</code> | {html.escape(str(row.get('Signal Type', '-')))} | {html.escape(str(row.get('Structure', '-')))} | {html.escape(str(row.get('Side', '-')))}"}
        if not entry['photo_sent'] and not entry.get('photo_unknown'):
            entry['photo'] = _read_shot(str(row.get('Image', ''))) or entry.get('photo', '')
    done = 0
    # pehle saare naye text, taaki atke hue screenshot naye signal ko na rokein
    for key, entry in state.items():
        if entry['photo_sent'] or entry.get('photo_unknown') or entry['text_sent'] or _telegram_left('text') <= 0:
            continue
        ok, _ = _timed('text', _telegram_post, 'sendMessage', data={'chat_id': TELEGRAM_CHAT_ID, 'text': entry['msg'], 'parse_mode': 'HTML'}, timeout=20)
        if ok:
            entry['text_sent'] = True
            _save_telegram_state(state)
    # phir screenshot: jo kam baar fail hue wo pehle, taaki ek atka screenshot baaki ko hamesha na roke
    for key, entry in sorted(state.items(), key=lambda kv: kv[1].get('tries', 0)):
        if entry['photo_sent'] or entry.get('photo_unknown') or not entry['text_sent']:
            continue
        if not _valid_shot(entry.get('photo')):
            entry.pop('photo', None)
            print(f'Telegram: screenshot missing/khali/kharab, pending: {key}')
            continue
        for attempt in range(1, 4):
            if _telegram_left('photo') <= 0:
                break
            ok, retry_after = _timed('photo', _telegram_post, 'sendPhoto', data={'chat_id': TELEGRAM_CHAT_ID, 'caption': entry['caption'], 'parse_mode': 'HTML'}, files={'photo': ('chart.png', base64.b64decode(entry['photo']), 'image/png')}, timeout=60)
            if ok:
                state[key] = {'text_sent': True, 'photo_sent': True}
                _save_telegram_state(state)
                done += 1
                break
            entry['tries'] = entry.get('tries', 0) + 1
            if attempt < 3:
                wait = min(retry_after or 2 * attempt, 30)
                if wait >= _telegram_left('photo'):
                    break
                _timed('photo', time.sleep, wait)
    _save_telegram_state(state)
    pending = sum(1 for e in state.values() if not e['photo_sent'] and not e.get('photo_unknown'))
    unknown = sum(1 for e in state.values() if e.get('photo_unknown'))
    if unknown:
        print(f'Telegram: {unknown} purane record ka screenshot status unknown (dobara nahi bheja jayega).')
    print(f'Telegram: {done} signal(s) fully delivered; {pending} pending; duplicates skipped.')
    if pending and (_telegram_left('photo') <= 0 or _telegram_left('text') <= 0):
        print(f"Telegram: time limit (text {TELEGRAM_CLOCK['text']:.0f}s, screenshot {TELEGRAM_CLOCK['photo']:.0f}s), baaki agle run mein jayenge.")

def show_copy_tokens(signal_df):
    """Signal wale tokens: tap karte hi copy."""
    from IPython.display import display, HTML
    if signal_df is None or signal_df.empty:
        return
    coins = list(dict.fromkeys(str(c) for c in signal_df['Coin']))
    js = "var t=this.dataset.c,b=this;function ok(){b.textContent='Copied ✓';setTimeout(function(){b.textContent=b.dataset.l},1000)}function old(){var a=document.createElement('textarea');a.value=t;document.body.appendChild(a);a.select();if(document.execCommand('copy'))ok();a.remove()}if(navigator.clipboard){navigator.clipboard.writeText(t).then(ok,old)}else{old()}"
    def btn(text, label):
        return f'<button data-c="{html.escape(text)}" data-l="{html.escape(label)}" onclick="{html.escape(js)}" style="margin:4px;padding:10px 14px;font:15px system-ui;border-radius:8px">{html.escape(label)}</button>'
    display(HTML('<div>' + ''.join(btn(c, c) for c in coins) + btn(', '.join(coins), 'Sab copy karo') + '</div>'))
    print('\n'.join(coins))

def run_scan_once():
    import os, time, shutil, requests, numpy as np, pandas as pd; import matplotlib.pyplot as plt; from concurrent.futures import ThreadPoolExecutor, as_completed; from IPython.display import display, HTML, Image; BASE = 'https://api.india.delta.exchange'; SEC_1H = 3600; DAYS = 60; LAST_HOURS = 3; TODAY_ONLY = True; TOP_N = 250; SYMBOLS = []; WORKERS = 6; MATCH_MIN = 90; NEAR_MIN = 80; MAX_SHOW = 40; PIVOT = 3; MIN_IMPULSE_ATR = 3.0; WAVE1_MAX = 60; MIN_CANDLES_AFTER_BREAK = 5; WAVE2_MAX = 48; ZONE_ATR = 0.3; FAIL_ATR = 0.5; CONFIRM_WAIT = 1; REQUIRE_CONFIRMATION = True; REF_RETRACE = 0.41; REF_D2_D1 = 0.5; REF_DEPTH_ATR = 7.0; REF_D1 = 35; W_SCORE = {'retest': 0.3, 'retrace': 0.25, 'time': 0.2, 'force': 0.15, 'd1': 0.1}; IST = 'Asia/Kolkata'; USE_RSI = True; RSI_PERIOD = 14; RSI_LONG_MIN = 60; RSI_SHORT_MAX = 40

    def rsi_wilder(close, n=14):
        d = close.astype(float).diff(); up = d.clip(lower=0).ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean(); dn = (-d.clip(upper=0)).ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean(); rs = up / dn.replace(0, np.nan); out = 100 - 100 / (1 + rs); return out.where(dn != 0, 100.0)

    def rsi_pass(v, s):
        if not USE_RSI:
            return True
        if not np.isfinite(v):
            return False
        return v >= RSI_LONG_MIN if s == 1 else v <= RSI_SHORT_MAX
    import threading; FUNNEL = {}; FUNNEL_SEEN = set(); FUNNEL_LOCK = threading.Lock(); FUNNEL_LOCAL = threading.local(); FUNNEL_CUT = [0]

    def gate(kind, s, h, c_i, rej_i, ma100_c, rsi_c):
        """MA100 + RSI filter. True = setup aage chalega. Har step ginta bhi jata hai."""
        side = 'LONG' if s == 1 else 'SHORT'; close_c = float(h['close'].iloc[c_i]); ma_ok = bool(np.isfinite(ma100_c)) and (close_c > ma100_c if s == 1 else close_c < ma100_c); rsi_ok = rsi_pass(float(rsi_c), s)
        if getattr(FUNNEL_LOCAL, 'record', True) and h['time'].iloc[c_i] + SEC_1H >= FUNNEL_CUT[0]:
            key = (h.attrs.get('sym', ''), kind, side, int(rej_i))
            with FUNNEL_LOCK:
                if key not in FUNNEL_SEEN:
                    FUNNEL_SEEN.add(key); d = FUNNEL.setdefault((kind, side), {'found': 0, 'ma100': 0, 'rsi': 0, 'ok': 0}); d['found'] += 1
                    if not ma_ok:
                        d['ma100'] += 1
                    elif not rsi_ok:
                        d['rsi'] += 1
                    else:
                        d['ok'] += 1
        return ma_ok and rsi_ok
    OUT_MAIN, OUT_NEAR = ('structure_charts', 'structure_near')
    for d_ in (OUT_MAIN, OUT_NEAR):
        shutil.rmtree(d_, ignore_errors=True); os.makedirs(d_)

    # 8-min step limit ke andar rehne ke liye: 300s ke baad retry nahi, 360s ke baad naya coin / 5M search nahi
    telegram_new_run()
    T0 = time.time(); RETRY_UNTIL, STOP_AT = (T0 + 300, T0 + 360); RETRY_WAITS = (2, 4, 8); PARTIAL = {}

    def api_get(path, params):
        """429 / 5xx / connection error / timeout par retry (2, 4, 8s ya Retry-After). Baaki 4xx par retry nahi."""
        for attempt in range(len(RETRY_WAITS) + 1):
            r, error, header = (None, None, None)
            try:
                r = requests.get(BASE + path, params=params, timeout=20)
            except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as e:
                error = e
            if r is not None:
                if r.status_code != 429 and r.status_code < 500:
                    break
                header = (getattr(r, 'headers', None) or {}).get('Retry-After')
            if attempt == len(RETRY_WAITS):
                break
            wait = RETRY_WAITS[attempt]
            try:
                wait = max(wait, float(header))
            except (TypeError, ValueError):
                pass
            if time.time() + wait >= RETRY_UNTIL:
                break
            time.sleep(wait)
        if error is not None:
            raise error
        r.raise_for_status(); data = r.json()
        if data.get('success') is False:
            raise RuntimeError(f"Delta success=false: {str(data.get('error'))[:200]}")
        return data.get('result') or []

    def history_1h(symbol, start, end):
        rows, t = ([], start)
        while t < end:
            t2 = min(t + 1800 * SEC_1H, end); rows += api_get('/v2/history/candles', {'symbol': symbol, 'resolution': '1h', 'start': t, 'end': t2}); t = t2
        if not rows:
            return None
        df = pd.DataFrame(rows)
        if 'volume' not in df.columns:
            df['volume'] = np.nan
        df = df[['time', 'open', 'high', 'low', 'close', 'volume']].apply(pd.to_numeric, errors='coerce'); df = df.dropna(subset=['time', 'open', 'high', 'low', 'close']).drop_duplicates('time').sort_values('time'); return df[df['time'] + SEC_1H <= int(time.time())].reset_index(drop=True)

    def get_symbols():
        if SYMBOLS:
            return list(dict.fromkeys(SYMBOLS))
        rows = api_get('/v2/tickers', {'contract_types': 'perpetual_futures'}); rows = sorted(rows, key=lambda x: float(x.get('turnover_usd') or 0), reverse=True); return [x['symbol'] for i, x in enumerate(rows) if x.get('symbol') and (i < TOP_N or 'xStock' in (x.get('tags') or []))]  # US stock tokens: volume kam ho to bhi scan

    def ist(ts, fmt='%d-%b %H:%M'):
        return pd.to_datetime(int(ts), unit='s', utc=True).tz_convert(IST).strftime(fmt)

    def fp(x):
        return f'{float(x):.6g}'

    def bearish_patterns(o, h, l, c):
        """SHORT jaisa pattern. rejection = shooting star / bearish engulfing, confirmation = mazboot laal / bearish engulfing."""
        rng = np.maximum(h - l, 1e-12); body = np.abs(c - o); up_wick, lo_wick = (h - np.maximum(o, c), np.minimum(o, c) - l); po, pc = (np.r_[np.nan, o[:-1]], np.r_[np.nan, c[:-1]]); red = c < o; star = (up_wick >= 2 * body) & (up_wick >= 0.5 * rng) & (lo_wick <= 0.3 * rng); engulf = red & (pc > po) & (c <= po) & (o >= pc); strong = red & (body >= 0.6 * rng); return (star | engulf, strong | engulf)

    def closeness(x, ref, width):
        return float(max(0.0, 1.0 - abs(x - ref) / width))

    def detect(h, s, require_confirmation=None):
        """s = -1: SHORT (support tootta). s = +1: LONG (resistance tootta) = price ulta karke wahi logic."""
        require_confirmation = REQUIRE_CONFIRMATION if require_confirmation is None else bool(require_confirmation)
        if s == 1:
            o, hi, lo, c = (-h['open'].to_numpy(), -h['low'].to_numpy(), -h['high'].to_numpy(), -h['close'].to_numpy())
        else:
            o, hi, lo, c = (h[k].to_numpy() for k in ['open', 'high', 'low', 'close'])
        n = len(h); atr = pd.Series(hi - lo).rolling(14).mean().to_numpy(); rej_ok, conf_ok = bearish_patterns(o, hi, lo, c); found, level, lvl_idx = ([], None, None)
        for i in range(1, n):
            p = i - 1 - PIVOT
            if p >= PIVOT and p + PIVOT < n and (lo[p] == lo[p - PIVOT:p + PIVOT + 1].min()):
                level, lvl_idx = (lo[p], p)
            if level is None or not np.isfinite(atr[i]) or atr[i] <= 0:
                continue
            if not (c[i] < level and c[i - 1] >= level):
                continue
            lv, brk = (level, i); level = None; end1 = min(n - 1, brk + WAVE1_MAX); L = brk
            for k in range(brk, end1 + 1):
                if c[k] > lv + FAIL_ATR * atr[brk]:
                    end1 = k - 1; break
                if lo[k] < lo[L]:
                    L = k
            if end1 < brk or lv - lo[L] < MIN_IMPULSE_ATR * atr[brk]:
                continue
            r_i = None
            for k in range(max(L + 1, brk + MIN_CANDLES_AFTER_BREAK), min(n, L + 1 + WAVE2_MAX)):
                if c[k] > lv + FAIL_ATR * atr[brk]:
                    break
                touch = hi[k] >= lv - ZONE_ATR * atr[brk] and hi[k] <= lv + FAIL_ATR * atr[brk]
                if touch and rej_ok[k] and (c[k] < lv):
                    r_i = k; break
            if r_i is None:
                continue
            c_i = None if require_confirmation else r_i
            for k in range(r_i + 1, min(n, r_i + 1 + CONFIRM_WAIT)) if require_confirmation else ():
                if c[k] > lv + FAIL_ATR * atr[brk]:
                    break
                if c[k] < lo[r_i]:
                    c_i = k; break
            if c_i is None:
                continue
            ma100_series = h['close'].rolling(100).mean().to_numpy(); rsi_1h = rsi_wilder(h['close'], RSI_PERIOD).to_numpy()
            if not gate('WAVE', s, h, c_i, r_i, ma100_series[c_i], rsi_1h[c_i]):
                continue
            a0 = max(0, brk - WAVE1_MAX); pk = a0 + int(np.argmax(hi[a0:brk + 1])); H1 = hi[pk] - lo[L]; D1, D2 = (max(1, L - pk), max(1, r_i - L)); retrace = (lv - lo[L]) / H1 if H1 > 0 else 0; dist_atr = (hi[r_i] - lv) / atr[brk]; parts = {'retest': float(1.0 if abs(dist_atr) <= 0.15 else max(0.0, 1.0 - (abs(dist_atr) - 0.15) / 0.45)), 'retrace': closeness(retrace, REF_RETRACE, 0.4), 'time': closeness(D2 / D1, REF_D2_D1, 0.6), 'force': float(min(1.0, (lv - lo[L]) / atr[brk] / REF_DEPTH_ATR)), 'd1': closeness(D1, REF_D1, REF_D1)}; score = 100 * sum((W_SCORE[k] * v for k, v in parts.items())); found.append({'s': s, 'level_i': lvl_idx, 'break_i': brk, 'peak_i': pk, 'low_i': L, 'rej_i': r_i, 'conf_i': c_i, 'level': -lv if s == 1 else lv, 'score': score, 'parts': parts, 'retrace': retrace, 'd2_d1': D2 / D1, 'depth_atr': (lv - lo[L]) / atr[brk], 'dist_atr': dist_atr})
        return found

    def fetch_5m(sym, h, f):
        """Signal ke aas-paas ka 5M data (rejection se 10 ghante pehle se confirmation ke 6 ghante baad tak)."""
        t_rej, t_conf = (int(h['time'].iloc[f['rej_i']]), int(h['time'].iloc[f['conf_i']])); t0, t1 = (t_rej - 10 * 3600, min(int(time.time()), t_conf + 7 * 3600)); rows = api_get('/v2/history/candles', {'symbol': sym, 'resolution': '5m', 'start': t0 - 30 * 300, 'end': t1})
        if not rows:
            return None
        m = pd.DataFrame(rows)[['time', 'open', 'high', 'low', 'close']].apply(pd.to_numeric, errors='coerce'); m = m.dropna().drop_duplicates('time').sort_values('time').reset_index(drop=True); m['ma21'] = m['close'].rolling(21).mean(); return m[m['time'] >= t0].reset_index(drop=True)

    def first_5m_signal(sym, s, rej_close, now):
        """1H rejection ke baad ke 1 ghante mein 5M ka APNA structure: pehli rejection candle. Return (5M data, setup) ya (None, None)."""
        window_end = rej_close + SEC_1H; end = min(int(now), window_end)
        rows = api_get('/v2/history/candles', {'symbol': sym, 'resolution': '5m', 'start': rej_close - 1500 * 300, 'end': end})
        if not rows:
            return (None, None)
        m = pd.DataFrame(rows)
        if 'volume' not in m.columns:
            m['volume'] = np.nan
        m = m[['time', 'open', 'high', 'low', 'close', 'volume']].apply(pd.to_numeric, errors='coerce').dropna(subset=['time', 'open', 'high', 'low', 'close']).drop_duplicates('time').sort_values('time')
        m = m[m['time'] + 300 <= end].reset_index(drop=True)
        if len(m) < 150:
            return (None, None)
        m.attrs['sym'] = sym
        old = getattr(FUNNEL_LOCAL, 'record', True); FUNNEL_LOCAL.record = False
        try:
            found = detect_all_structures(m, s, False)
        finally:
            FUNNEL_LOCAL.record = old
        hits = []
        for g in found:
            g.setdefault('kind', 'WAVE')
            if g['score'] >= NEAR_MIN and rej_close <= int(m['time'].iloc[g['rej_i']]) < window_end:
                hits.append(g)
        if not hits:
            return (None, None)
        return (m, min(hits, key=lambda g: (g['rej_i'], -g['score'])))

    def flat_marks(ax, d):
        """open=high=low=close wali candle ki height 0 hoti hai aur dikhti nahi; use usi bhav par chhoti grey dash se dikhao. Sirf drawing."""
        x = d[(d.open == d.close) & (d.high == d.low)]
        ax.hlines(x.close, x.index - 0.35, x.index + 0.35, colors='#6b7280', linewidth=1.2)

    def plot_ma100(ax, x, line, d, label, **kw):
        """MA100 candles se bahut door ho to utna hissa na banao, warna candles dab jati hain. Sirf drawing."""
        lo, hi = float(d.low.min()), float(d.high.max()); pad = 0.6 * (hi - lo)
        shown = line.where((line >= lo - pad) & (line <= hi + pad))
        if shown.isna().all() and line.notna().any():
            label += f' {fp(line.dropna().iloc[-1])} (chart ke bahar)'
        ax.plot(x, shown.to_numpy(), label=label, **kw)

    def draw_5m_confirmation(sym, h, f, num, m5, path):
        """Upar 1H rejection, neeche 5M ka apna level aur 5M rejection candle."""
        s = f['s']; side = 'LONG' if s == 1 else 'SHORT'; r = int(f['rej_i']); g = f['setup_5m']; j = int(g['rej_i']); level = float(g['level'])
        v0 = max(0, r - 40); v = h.iloc[v0:r + 4].reset_index(drop=True); a = max(0, j - 90); mv = m5.iloc[a:j + 6].reset_index(drop=True)
        fig, (ax, ax5) = plt.subplots(2, 1, figsize=(12, 10.5), gridspec_kw={'height_ratios': [1, 1.25]})
        for axis, d in ((ax, v), (ax5, mv)):
            col = np.where(d.close >= d.open, '#14956b', '#d33f49'); axis.vlines(d.index, d.low, d.high, colors=col, linewidth=1); axis.bar(d.index, (d.close - d.open).abs(), bottom=d[['open', 'close']].min(axis=1), color=col, width=0.7); flat_marks(axis, d); axis.grid(alpha=0.15)
        plot_ma100(ax, v.index, h['close'].rolling(100).mean().iloc[v0:r + 4], v, '1H MA100', color='#8b5cf6'); ax.axvline(r - v0, color='#e0861a', linewidth=12, alpha=0.2, zorder=0, label='1H REJECTION'); ax.legend(loc='upper left', fontsize=8); ax.set_title(f'{sym} 1H | {side} | rejection candle', fontsize=11, fontweight='bold')
        ax5.axhline(level, color='black', linestyle='--', linewidth=1.6, label=f"5M {g['kind']} level {fp(level)}"); ax5.plot(mv.index, m5['close'].rolling(100).mean().iloc[a:j + 6].to_numpy(), color='#8b5cf6', label='5M MA100')
        if 'ma_n' in g:
            ax5.plot(mv.index, m5['close'].rolling(g['ma_n']).mean().iloc[a:j + 6].to_numpy(), color='#d97706', label=f"5M MA{g['ma_n']}")
        ax5.axvline(j - a, color='#2a6fdb', linewidth=8, alpha=0.25, zorder=0, label='5M REJECTION = SIGNAL')
        ticks = range(0, len(mv), 12); ax5.set_xticks(ticks); ax5.set_xticklabels([ist(mv['time'].iloc[i]) for i in ticks], rotation=25, fontsize=8); ax5.legend(loc='upper left', fontsize=8); ax5.set_title(f"{sym} 5M | {side} | {g['kind']} | {g['score']:.0f}%", fontsize=11, fontweight='bold')
        fig.suptitle(f"5M SIGNAL #{num} | {sym} | {side} | {ist(f['signal_time'])} IST", fontsize=13, fontweight='bold'); fig.tight_layout(rect=[0, 0, 1, 0.95]); fig.savefig(path, dpi=110); plt.close(fig); return os.path.getsize(path) > 0

    def draw(sym, h, f, num, m5):
        s = f['s']; a = max(0, f['peak_i'] - 25); b = min(len(h), f['conf_i'] + 16); v = h.iloc[a:b].reset_index(drop=True); col = np.where(v.close >= v.open, '#14956b', '#d33f49'); fig, (ax, ax5) = plt.subplots(2, 1, figsize=(11, 11.5), gridspec_kw={'height_ratios': [1.15, 1]}); ax.vlines(v.index, v.low, v.high, colors=col, linewidth=1); ax.bar(v.index, (v.close - v.open).abs(), bottom=v[['open', 'close']].min(axis=1), color=col, width=0.7); flat_marks(ax, v); lvl = f['level']; x0 = max(0, f['level_i'] - a); ax.hlines(lvl, x0, len(v) + 3, colors='black', linewidth=2); ax.text(len(v) + 3.2, lvl, f' Level {fp(lvl)}', va='center', fontsize=9, fontweight='bold'); ma100_view = h['close'].rolling(100).mean().iloc[a:b].reset_index(drop=True); plot_ma100(ax, v.index, ma100_view, v, '1H MA100 (structure filter)', color='#8b5cf6', linewidth=1.5); ax.legend(loc='upper left', fontsize=8)

        def lab(txt, i, y, dy, color='#2e9e1f'):
            ax.annotate(txt, (i, y), xytext=(0, dy), textcoords='offset points', ha='center', color='white', fontsize=15, fontweight='bold', bbox=dict(boxstyle='round,pad=0.35', fc=color, ec='none'), arrowprops=dict(arrowstyle='->', color=color))
        pk, br, lw, rj, cf = (f[k] - a for k in ['peak_i', 'break_i', 'low_i', 'rej_i', 'conf_i']); up = 1 if s == -1 else -1; top_or_bot = lambda i, w: v.high[i] if w else v.low[i]; mid1 = (pk + lw) // 2; ax.plot([pk, lw], [top_or_bot(pk, s == -1), top_or_bot(lw, s == 1)], color='#1f8a9e', linewidth=1.6, linestyle='-'); ax.plot([lw, rj], [top_or_bot(lw, s == 1), top_or_bot(rj, s == -1)], color='#1f8a9e', linewidth=1.6); lab('1', mid1, (v.high[mid1] + v.low[mid1]) / 2, 45 * up); mid2 = (lw + rj) // 2; lab('2', mid2, (v.high[mid2] + v.low[mid2]) / 2, -45 * up); ax.annotate('1H REJ', (rj, top_or_bot(rj, s == -1)), xytext=(0, 38 * up), textcoords='offset points', ha='center', fontweight='bold', color='white', bbox=dict(boxstyle='round', fc='#e0861a'), arrowprops=dict(arrowstyle='->'))
        if REQUIRE_CONFIRMATION:
            ax.annotate('1H CONF', (cf, top_or_bot(cf, s == 1)), xytext=(18, -48 * up), textcoords='offset points', ha='center', fontweight='bold', color='white', bbox=dict(boxstyle='round', fc='#2a6fdb'), arrowprops=dict(arrowstyle='->'))
        lo_y, hi_y = (float(v.low.min()), float(v.high.max())); y0 = float(v.close[cf]); y1 = y0 - up * 0.22 * (hi_y - lo_y); ax.annotate('', xy=(cf + 9, y1), xytext=(cf + 0.5, y0), arrowprops=dict(arrowstyle='-|>', color='#1f8a9e', linewidth=2.2)); ax.text(cf + 10.5, y1, '3', ha='center', va='center', color='white', fontsize=15, fontweight='bold', bbox=dict(boxstyle='round,pad=0.35', fc='#2e9e1f', ec='none')); side = 'LONG' if s == 1 else 'SHORT'; ax.set_title(f"{sym} 1H | {side} | LEVEL BREAK + RETEST STRUCTURE\nWAVE1 {f['depth_atr']:.1f} ATR | RETEST {f['dist_atr']:+.2f} ATR | RETRACE {f['retrace'] * 100:.0f}% | MA100 PASS | RSI {rsi_wilder(h['close'], RSI_PERIOD).iloc[f['conf_i']]:.0f} PASS | {('REJECTION + CONFIRMATION' if REQUIRE_CONFIRMATION else 'REJECTION')}".replace('\\n', '\n'), fontsize=11, fontweight='bold'); ax.set_xticks(range(0, len(v), 12)); ax.set_xticklabels([ist(v['time'].iloc[i], '%d-%b %H:%M') for i in range(0, len(v), 12)], rotation=30, fontsize=8); ax.grid(alpha=0.15); ax.set_xlim(-1, len(v) + 14)
        if m5 is None or len(m5) < 20:
            ax5.text(0.5, 0.5, '5M data nahi mila', ha='center', va='center', transform=ax5.transAxes)
        else:
            mv = m5.reset_index(drop=True); c5 = np.where(mv.close >= mv.open, 'green', 'red'); ax5.vlines(mv.index, mv.low, mv.high, colors=c5, linewidth=0.9); ax5.bar(mv.index, (mv.close - mv.open).abs(), bottom=mv[['open', 'close']].min(axis=1), color=c5, width=0.7); flat_marks(ax5, mv); ax5.plot(mv['ma21'], color='#2a6fdb', linewidth=1.3, label='5M MA21'); ax5.axhline(lvl, color='black', linewidth=1.8, label=f'1H level {fp(lvl)}'); times = mv['time'].to_numpy()

            def span(i1h, color, name, dx):
                t0_ = int(h['time'].iloc[i1h]); i0 = int(np.searchsorted(times, t0_)); i1 = int(np.searchsorted(times, t0_ + SEC_1H))
                if i1 <= i0:
                    return
                ax5.axvspan(i0 - 0.5, i1 - 0.5, color=color, alpha=0.13); seg = mv.iloc[i0:i1]; yy = seg.high.max() if s == -1 else seg.low.min(); ax5.annotate(name, ((i0 + i1) / 2, yy), xytext=(dx, 34 * up), textcoords='offset points', ha='center', fontsize=9, fontweight='bold', color='white', bbox=dict(boxstyle='round', fc=color), arrowprops=dict(arrowstyle='->'))
            span(f['rej_i'], '#e0861a', '1H REJECTION', -45)
            if REQUIRE_CONFIRMATION:
                span(f['conf_i'], '#2a6fdb', '1H CONFIRMATION', 55)
            ax5.margins(y=0.3); ax5.set_title(f"{sym} 5M | {side} | 1H {('rejection + confirmation' if REQUIRE_CONFIRMATION else 'rejection')} ka 5M", fontsize=11, fontweight='bold', pad=10); ax5.set_xticks(range(0, len(mv), 24)); ax5.set_xticklabels([ist(mv['time'].iloc[i], '%d-%b %H:%M') for i in range(0, len(mv), 24)], rotation=30, fontsize=8); ax5.legend(loc='upper left', fontsize=8); ax5.grid(alpha=0.15)
        fig.suptitle(f"MATCH #{num} | {sym} | {side} | {f['score']:.0f}% | signal {ist(h['time'].iloc[f['conf_i']] + SEC_1H)} IST\n{sym} 1H + 5M COMBINED".replace('\\n', '\n'), fontsize=13, fontweight='bold'); fig.tight_layout(rect=[0, 0, 1, 0.945]); return fig
    CSS = '<style>.ss{font:15px/1.4 system-ui,Arial,sans-serif;background:#0b1220;color:#e6edf7;padding:14px;border-radius:16px;max-width:560px}\n    .ss h1{font-size:19px;margin:0 0 4px}.ss small{color:#8a99b3}.ss .g{display:grid;grid-template-columns:1fr 1fr;gap:9px;margin-top:12px}\n    .ss .t{background:#121b2e;border:1px solid #1f2b45;border-radius:14px;padding:10px 13px}.ss .t span{display:block;color:#8a99b3;font-size:11px;text-transform:uppercase}\n    .ss .t b{font-size:22px}.ss .ok{color:#2de0a8}</style>'; TREND_MIN_PIVOTS = 4; TREND_MIN_GAP = 8; TREND_WICK_ATR = 0.5; TREND_TOUCH_ATR = 0.3; TREND_PAIRS = 10; TREND_MIN_SPAN = 20; TREND_MAX_SPAN = 400; REF_TOUCHES = 6; W_TREND = {'touches': 0.3, 'retest': 0.25, 'trend': 0.25, 'wick': 0.2}; MA_LIST = (11, 21, 50); MA_MIN_PRE = 1; MA_MIN_GAP = 6; MA_HOLD_ATR = 1.5; MA_APPROACH_ATR = 1.5; MA_SLOPE_BARS = 10; MA_LOOKBACK = 200; MA_WICK_ATR = 1.0; RT_MIN_TOUCHES = 2; RT_TOUCH_ATR = 0.3; RT_MIN_GAP = 8; RT_BREAK_ATR = 1.0; RT_MIN_BARS = 3; RT_MAX_BARS = 60; RT_MA_ATR = 0.5; RT_LOOKBACK = 300; W_RT = {'touches': 0.15, 'break': 0.15, 'confluence': 0.3, 'retest': 0.25, 'wick': 0.15}; PB_MIN_PRE = 2; PB_MIN_GAP = 8; PB_PAIRS = 10; PB_HOLD_ATR = 1.5; PB_APPROACH_ATR = 1.5; PB_MIN_DROP = 1.0; W_PB = {'touches': 0.25, 'retest': 0.25, 'trend': 0.2, 'wick': 0.2, 'inner': 0.1}

    def detect_trend(h, s, require_confirmation=None):
        """s = -1: SHORT (girti trendline, lower highs). s = +1: LONG (chadhti trendline) = price ulta karke wahi logic."""
        require_confirmation = REQUIRE_CONFIRMATION if require_confirmation is None else bool(require_confirmation); sgn = -1 if s == 1 else 1
        if s == 1:
            o, hi, lo, c = (-h['open'].to_numpy(), -h['low'].to_numpy(), -h['high'].to_numpy(), -h['close'].to_numpy())
        else:
            o, hi, lo, c = (h[k].to_numpy() for k in ['open', 'high', 'low', 'close'])
        n = len(h); atr = pd.Series(hi - lo).rolling(14).mean().to_numpy(); ma100 = h['close'].rolling(100).mean().to_numpy(); rsi_1h = rsi_wilder(h['close'], RSI_PERIOD).to_numpy(); rng = np.maximum(hi - lo, 1e-12); rej_ok, conf_ok = bearish_patterns(o, hi, lo, c); piv = [p for p in range(PIVOT, n - PIVOT) if hi[p] == hi[p - PIVOT:p + PIVOT + 1].max()]; best = {}
        for r in range(110, n):
            if not rej_ok[r] or not np.isfinite(atr[r]) or atr[r] <= 0:
                continue
            P = [p for p in piv if p + PIVOT < r][-TREND_PAIRS:]; cand = None
            for ii in range(len(P)):
                for jj in range(ii + 1, len(P)):
                    pi, pj = (P[ii], P[jj])
                    if not hi[pj] < hi[pi]:
                        continue
                    slope = (hi[pj] - hi[pi]) / (pj - pi)
                    if not TREND_MIN_SPAN <= r - pi <= TREND_MAX_SPAN:
                        continue
                    ln = hi[pi] + slope * (r - pi)
                    if not (hi[r] >= ln - ZONE_ATR * atr[r] and hi[r] <= ln + FAIL_ATR * atr[r] and (c[r] < ln)):
                        continue
                    xs = np.arange(pi, r); vals = hi[pi] + slope * (xs - pi)
                    if np.any(c[xs] > vals + FAIL_ATR * atr[xs]) or np.any(hi[xs] > vals + TREND_WICK_ATR * atr[xs]):
                        continue
                    if any((hi[p] > hi[pi] + slope * (p - pi) + FAIL_ATR * atr[p] for p in P if p > pi)):
                        continue
                    touches = [p for p in P if p >= pi and abs(hi[p] - (hi[pi] + slope * (p - pi))) <= TREND_TOUCH_ATR * atr[p]]; gaps = np.diff(touches + [r])
                    if len(touches) < TREND_MIN_PIVOTS or (gaps < TREND_MIN_GAP).any():
                        continue
                    key = (len(touches), r - pi)
                    if cand is None or key > cand[0]:
                        cand = (key, pi, slope, touches, ln)
            if cand is None:
                continue
            _, pi, slope, touches, ln = cand; c_i = None if require_confirmation else r
            for k in range(r + 1, min(n, r + 1 + CONFIRM_WAIT)) if require_confirmation else ():
                if c[k] > hi[pi] + slope * (k - pi) + FAIL_ATR * atr[r]:
                    break
                if c[k] < lo[r]:
                    c_i = k; break
            if c_i is None:
                continue
            if not gate('TRENDLINE', s, h, c_i, r, ma100[c_i], rsi_1h[c_i]):
                continue
            dist_atr = (hi[r] - ln) / atr[r]; bounds = touches + [r]; seg = [lo[bounds[m]:bounds[m + 1] + 1].min() for m in range(len(bounds) - 1)]; pairs = [seg[m + 1] < seg[m] for m in range(len(seg) - 1)]; up_wick = hi[r] - max(o[r], c[r]); parts = {'touches': float(min(1.0, (len(touches) + 1) / REF_TOUCHES)), 'retest': float(1.0 if abs(dist_atr) <= 0.15 else max(0.0, 1.0 - (abs(dist_atr) - 0.15) / 0.45)), 'trend': float(np.mean(pairs)) if pairs else 0.5, 'wick': float(min(1.0, up_wick / rng[r] / 0.6))}; score = 100 * sum((W_TREND[k] * v for k, v in parts.items())); f = {'kind': 'TRENDLINE', 's': s, 'peak_i': pi, 'rej_i': r, 'conf_i': c_i, 'touches': touches, 'base': sgn * hi[pi], 'slope': sgn * slope, 'level': sgn * ln, 'score': score, 'parts': parts, 'dist_atr': dist_atr, 'n_touch': len(touches) + 1}
            if c_i not in best or score > best[c_i]['score']:
                best[c_i] = f
        return list(best.values())
    LEVEL_MIN_TOUCHES = 2; LEVEL_TOUCH_ATR = 0.3; LEVEL_MIN_GAP = 8; LEVEL_HOLD_ATR = 3.0; LEVEL_APPROACH_ATR = 1.5; LEVEL_LOOKBACK = 300; LEVEL_WICK_ATR = 1.0

    def detect_level(h, s, require_confirmation=None):
        """s = -1: SHORT (resistance par rejection). s = +1: LONG (support par rejection) = price ulta karke wahi logic."""
        require_confirmation = REQUIRE_CONFIRMATION if require_confirmation is None else bool(require_confirmation); sgn = -1 if s == 1 else 1
        if s == 1:
            o, hi, lo, c = (-h['open'].to_numpy(), -h['low'].to_numpy(), -h['high'].to_numpy(), -h['close'].to_numpy())
        else:
            o, hi, lo, c = (h[k].to_numpy() for k in ['open', 'high', 'low', 'close'])
        n = len(h); atr = pd.Series(hi - lo).rolling(14).mean().to_numpy(); ma100 = h['close'].rolling(100).mean().to_numpy(); rsi_1h = rsi_wilder(h['close'], RSI_PERIOD).to_numpy(); rng = np.maximum(hi - lo, 1e-12); rej_ok, conf_ok = bearish_patterns(o, hi, lo, c); piv = [p for p in range(PIVOT, n - PIVOT) if hi[p] == hi[p - PIVOT:p + PIVOT + 1].max()]; best = {}
        for r in range(110, n):
            if not rej_ok[r] or not np.isfinite(atr[r]) or atr[r] <= 0:
                continue
            P = [p for p in piv if p + PIVOT < r and r - p <= LEVEL_LOOKBACK]; cand = None
            for pj in P:
                lv0 = hi[pj]; near = [p for p in P if abs(hi[p] - lv0) <= LEVEL_TOUCH_ATR * atr[p]]; touches = []
                for p in near:
                    if not touches or p - touches[-1] >= LEVEL_MIN_GAP:
                        touches.append(p)
                if len(touches) < LEVEL_MIN_TOUCHES:
                    continue
                lv = float(np.mean([hi[p] for p in touches]))
                if not (hi[r] >= lv - ZONE_ATR * atr[r] and hi[r] <= lv + FAIL_ATR * atr[r] and (c[r] < lv)):
                    continue
                first = touches[0]; seg = slice(first, r)
                if np.any(c[seg] > lv + FAIL_ATR * atr[seg]) or np.any(hi[seg] > lv + LEVEL_WICK_ATR * atr[seg]):
                    continue
                held = all((lo[p + 1:p + 16].min() <= hi[p] - LEVEL_HOLD_ATR * atr[p] for p in touches if p + 16 < r)); approach = lo[max(0, r - 12):r].min() <= lv - LEVEL_APPROACH_ATR * atr[r]
                if not (held and approach):
                    continue
                key = (len(touches), first)
                if cand is None or key > cand[0]:
                    cand = (key, touches, lv)
            if cand is None:
                continue
            _, touches, lv = cand; c_i = None if require_confirmation else r
            for k in range(r + 1, min(n, r + 1 + CONFIRM_WAIT)) if require_confirmation else ():
                if c[k] > lv + FAIL_ATR * atr[r]:
                    break
                if c[k] < lo[r]:
                    c_i = k; break
            if c_i is None:
                continue
            if not gate('LEVEL', s, h, c_i, r, ma100[c_i], rsi_1h[c_i]):
                continue
            dist_atr = (hi[r] - lv) / atr[r]; spread = (max((hi[p] for p in touches)) - min((hi[p] for p in touches))) / atr[r]; up_wick = hi[r] - max(o[r], c[r]); total = len(touches) + 1; parts = {'touches': float(min(1.0, 0.85 + 0.075 * (total - 3))), 'retest': float(1.0 if abs(dist_atr) <= 0.1 else max(0.0, 1.0 - (abs(dist_atr) - 0.1) / 0.4)), 'tight': float(1.0 if spread <= 0.1 else max(0.0, 1.0 - (spread - 0.1) / 0.2)), 'wick': float(min(1.0, up_wick / rng[r] / 0.6))}; score = 100 * sum((0.25 * v for v in parts.values())); f = {'kind': 'LEVEL', 's': s, 'peak_i': touches[0], 'rej_i': r, 'conf_i': c_i, 'touches': touches, 'base': sgn * lv, 'slope': 0.0, 'level': sgn * lv, 'score': score, 'parts': parts, 'dist_atr': dist_atr, 'n_touch': total}
            if c_i not in best or score > best[c_i]['score']:
                best[c_i] = f
        return list(best.values())

    def detect_ma(h, s, n_ma, require_confirmation=None):
        """MA bounce. s = -1: SHORT (girti MA par rejection). s = +1: LONG (chadhti MA par rejection) = price ulta karke wahi logic."""
        require_confirmation = REQUIRE_CONFIRMATION if require_confirmation is None else bool(require_confirmation); sgn = -1 if s == 1 else 1
        if s == 1:
            o, hi, lo, c = (-h['open'].to_numpy(), -h['low'].to_numpy(), -h['high'].to_numpy(), -h['close'].to_numpy())
        else:
            o, hi, lo, c = (h[k].to_numpy() for k in ['open', 'high', 'low', 'close'])
        n = len(h); kind = f'MA{n_ma}'; atr = pd.Series(hi - lo).rolling(14).mean().to_numpy(); ma_real = h['close'].rolling(n_ma).mean().to_numpy(); L = -ma_real if s == 1 else ma_real; ma100 = h['close'].rolling(100).mean().to_numpy(); rsi_1h = rsi_wilder(h['close'], RSI_PERIOD).to_numpy(); rng = np.maximum(hi - lo, 1e-12); rej_ok, conf_ok = bearish_patterns(o, hi, lo, c)
        with np.errstate(invalid='ignore'):
            broke = (c > L + FAIL_ATR * atr) | (hi > L + MA_WICK_ATR * atr); zone = (hi >= L - ZONE_ATR * atr) & (hi <= L + FAIL_ATR * atr) & (c < L)
        broke = np.nan_to_num(broke, nan=False).astype(bool); zone = np.nan_to_num(zone, nan=False).astype(bool); best = {}
        for r in range(max(110, n_ma + MA_SLOPE_BARS + 2), n):
            if not rej_ok[r] or not zone[r] or (not np.isfinite(atr[r])) or (atr[r] <= 0):
                continue
            if not L[r] < L[r - MA_SLOPE_BARS]:
                continue
            prev_break = np.flatnonzero(broke[max(0, r - MA_LOOKBACK):r]); start = max(n_ma, r - MA_LOOKBACK) + (int(prev_break[-1]) + 1 if len(prev_break) else 0); cand = []
            for i in range(start, r - MA_MIN_GAP + 1):
                if not zone[i] or not np.isfinite(atr[i]):
                    continue
                if i + 16 < r and lo[i + 1:i + 16].min() > hi[i] - MA_HOLD_ATR * atr[i]:
                    continue
                cand.append(i)
            touches = []
            for i in cand:
                if not touches or i - touches[-1] >= MA_MIN_GAP:
                    touches.append(i)
            if len(touches) < MA_MIN_PRE:
                continue
            if lo[max(0, r - 12):r].min() > L[r] - MA_APPROACH_ATR * atr[r]:
                continue
            c_i = None if require_confirmation else r
            for k in range(r + 1, min(n, r + 1 + CONFIRM_WAIT)) if require_confirmation else ():
                if c[k] > L[r] + FAIL_ATR * atr[r]:
                    break
                if c[k] < lo[r]:
                    c_i = k; break
            if c_i is None:
                continue
            if not gate(kind, s, h, c_i, r, ma100[c_i], rsi_1h[c_i]):
                continue
            dist_atr = (hi[r] - L[r]) / atr[r]; up_wick = hi[r] - max(o[r], c[r]); slope_atr = (L[r - MA_SLOPE_BARS] - L[r]) / atr[r]; total = len(touches) + 1; parts = {'touches': float(min(1.0, 0.6 + 0.1 * (total - 2))), 'retest': float(1.0 if abs(dist_atr) <= 0.1 else max(0.0, 1.0 - (abs(dist_atr) - 0.1) / 0.4)), 'trend': float(min(1.0, max(0.0, slope_atr / 1.0))), 'wick': float(min(1.0, up_wick / rng[r] / 0.6))}; score = 100 * sum((W_TREND[k_] * v_ for k_, v_ in parts.items())); f = {'kind': kind, 's': s, 'ma_n': n_ma, 'peak_i': touches[0], 'rej_i': r, 'conf_i': c_i, 'touches': touches, 'level': sgn * L[r], 'score': score, 'parts': parts, 'dist_atr': dist_atr, 'n_touch': total}
            if c_i not in best or score > best[c_i]['score']:
                best[c_i] = f
        return list(best.values())

    def detect_retest(h, s, n_ma, require_confirmation=None):
        """A: toota level + MA confluence. s = -1: SHORT (support toota, retest neeche se). s = +1: LONG = price ulta karke wahi logic."""
        require_confirmation = REQUIRE_CONFIRMATION if require_confirmation is None else bool(require_confirmation); sgn = -1 if s == 1 else 1
        if s == 1:
            o, hi, lo, c = (-h['open'].to_numpy(), -h['low'].to_numpy(), -h['high'].to_numpy(), -h['close'].to_numpy())
        else:
            o, hi, lo, c = (h[k].to_numpy() for k in ['open', 'high', 'low', 'close'])
        n = len(h); kind = f'RETEST_MA{n_ma}'; atr = pd.Series(hi - lo).rolling(14).mean().to_numpy(); ma_real = h['close'].rolling(n_ma).mean().to_numpy(); L = -ma_real if s == 1 else ma_real; ma100 = h['close'].rolling(100).mean().to_numpy(); rsi_1h = rsi_wilder(h['close'], RSI_PERIOD).to_numpy(); rng = np.maximum(hi - lo, 1e-12); rej_ok, conf_ok = bearish_patterns(o, hi, lo, c); piv_lo = [p for p in range(PIVOT, n - PIVOT) if lo[p] == lo[p - PIVOT:p + PIVOT + 1].min()]; best = {}
        for r in range(max(110, n_ma + MA_SLOPE_BARS + 2), n):
            if not rej_ok[r] or not np.isfinite(atr[r]) or atr[r] <= 0 or (not np.isfinite(L[r])):
                continue
            if not L[r] < L[r - MA_SLOPE_BARS]:
                continue
            cands = [p for p in piv_lo if p + PIVOT < r - RT_MIN_BARS and r - p <= RT_LOOKBACK]
            for pj in reversed(cands[-30:]):
                if not np.isfinite(atr[pj]):
                    continue
                near = [q for q in cands if q <= pj and abs(lo[q] - lo[pj]) <= RT_TOUCH_ATR * atr[pj]]; tt = []
                for q in near:
                    if not tt or q - tt[-1] >= RT_MIN_GAP:
                        tt.append(q)
                if not tt or tt[-1] != pj or len(tt) < RT_MIN_TOUCHES:
                    continue
                lv = float(np.median([lo[q] for q in tt])); idx = np.flatnonzero(c[pj + 1:r] < lv - RT_BREAK_ATR * atr[pj + 1:r])
                if len(idx) == 0:
                    continue
                b = pj + 1 + int(idx[0])
                if not RT_MIN_BARS <= r - b <= RT_MAX_BARS:
                    continue
                if np.any(c[tt[0]:b] < lv - FAIL_ATR * atr[tt[0]:b]):
                    continue
                if np.any(c[b + 1:r] > lv + FAIL_ATR * atr[b + 1:r]):
                    continue
                if not (hi[r] >= lv - ZONE_ATR * atr[r] and hi[r] <= lv + FAIL_ATR * atr[r] and (c[r] < lv)):
                    continue
                conf_dist = abs(L[r] - lv) / atr[r]
                if conf_dist > RT_MA_ATR:
                    continue
                c_i = None if require_confirmation else r
                for k in range(r + 1, min(n, r + 1 + CONFIRM_WAIT)) if require_confirmation else ():
                    if c[k] > lv + FAIL_ATR * atr[r]:
                        break
                    if c[k] < lo[r]:
                        c_i = k; break
                if c_i is None:
                    continue
                if not gate(kind, s, h, c_i, r, ma100[c_i], rsi_1h[c_i]):
                    continue
                dist_atr = (hi[r] - lv) / atr[r]; up_wick = hi[r] - max(o[r], c[r]); brk_depth = (lv - c[b]) / atr[b]; parts = {'touches': float(min(1.0, 0.7 + 0.15 * (len(tt) - 2))), 'break': float(min(1.0, 0.6 + 0.4 * max(0.0, brk_depth - RT_BREAK_ATR) / 1.5)), 'confluence': float(1.0 if conf_dist <= 0.1 else max(0.0, 1.0 - (conf_dist - 0.1) / 0.4)), 'retest': float(1.0 if abs(dist_atr) <= 0.1 else max(0.0, 1.0 - (abs(dist_atr) - 0.1) / 0.4)), 'wick': float(min(1.0, up_wick / rng[r] / 0.6))}; score = 100 * sum((W_RT[k_] * v_ for k_, v_ in parts.items())); f = {'kind': kind, 's': s, 'ma_n': n_ma, 'peak_i': tt[0], 'brk_i': b, 'rej_i': r, 'conf_i': c_i, 'touches': tt, 'base': sgn * lv, 'slope': 0.0, 'level': sgn * lv, 'score': score, 'parts': parts, 'dist_atr': dist_atr, 'n_touch': len(tt) + 1}
                if c_i not in best or score > best[c_i]['score']:
                    best[c_i] = f
        return list(best.values())

    def detect_trendpb(h, s, require_confirmation=None):
        """B: trend ke saath trendline pullback. s = -1: SHORT (girti line, lower highs). s = +1: LONG = price ulta karke wahi logic."""
        require_confirmation = REQUIRE_CONFIRMATION if require_confirmation is None else bool(require_confirmation); sgn = -1 if s == 1 else 1
        if s == 1:
            o, hi, lo, c = (-h['open'].to_numpy(), -h['low'].to_numpy(), -h['high'].to_numpy(), -h['close'].to_numpy())
        else:
            o, hi, lo, c = (h[k].to_numpy() for k in ['open', 'high', 'low', 'close'])
        n = len(h); kind = 'TREND_PB'; atr = pd.Series(hi - lo).rolling(14).mean().to_numpy(); ma100 = h['close'].rolling(100).mean().to_numpy(); rsi_1h = rsi_wilder(h['close'], RSI_PERIOD).to_numpy(); rng = np.maximum(hi - lo, 1e-12); rej_ok, conf_ok = bearish_patterns(o, hi, lo, c); piv = [p for p in range(PIVOT, n - PIVOT) if hi[p] == hi[p - PIVOT:p + PIVOT + 1].max()]; best = {}
        for r in range(110, n):
            if not rej_ok[r] or not np.isfinite(atr[r]) or atr[r] <= 0:
                continue
            if lo[max(0, r - 12):r].min() > hi[r] - PB_APPROACH_ATR * atr[r]:
                continue
            P = [p for p in piv if p + PIVOT < r][-PB_PAIRS:]
            for ii in range(len(P)):
                for jj in range(ii + 1, len(P)):
                    pi, pj = (P[ii], P[jj])
                    if not hi[pj] < hi[pi] or pj - pi < PB_MIN_GAP or r - pj < PB_MIN_GAP:
                        continue
                    if not TREND_MIN_SPAN <= r - pi <= TREND_MAX_SPAN:
                        continue
                    slope = (hi[pj] - hi[pi]) / (pj - pi); ln = hi[pi] + slope * (r - pi)
                    if (hi[pi] - ln) / atr[r] < PB_MIN_DROP:
                        continue
                    if not (hi[r] >= ln - ZONE_ATR * atr[r] and hi[r] <= ln + FAIL_ATR * atr[r] and (c[r] < ln)):
                        continue
                    xs = np.arange(pj + 1, r); vals = hi[pi] + slope * (xs - pi)
                    if len(xs) and (np.any(c[xs] > vals + FAIL_ATR * atr[xs]) or np.any(hi[xs] > vals + TREND_WICK_ATR * atr[xs])):
                        continue
                    if pj + 16 < r and lo[pj + 1:pj + 16].min() > hi[pj] - PB_HOLD_ATR * atr[pj]:
                        continue
                    extra = [q for q in P if q not in (pi, pj) and abs(hi[q] - (hi[pi] + slope * (q - pi))) <= TREND_TOUCH_ATR * atr[q] and (q > pi)]; touches = sorted({pi, pj, *extra})
                    if len(touches) < PB_MIN_PRE:
                        continue
                    c_i = None if require_confirmation else r
                    for k in range(r + 1, min(n, r + 1 + CONFIRM_WAIT)) if require_confirmation else ():
                        if c[k] > ln + FAIL_ATR * atr[r]:
                            break
                        if c[k] < lo[r]:
                            c_i = k; break
                    if c_i is None:
                        continue
                    if not gate(kind, s, h, c_i, r, ma100[c_i], rsi_1h[c_i]):
                        continue
                    xb = np.arange(pi + 1, pj); inner = bool(len(xb) and np.any(c[xb] > hi[pi] + slope * (xb - pi) + 0.3 * atr[xb])); dist_atr = (hi[r] - ln) / atr[r]; up_wick = hi[r] - max(o[r], c[r]); total = len(touches) + 1; parts = {'touches': float(min(1.0, 0.6 + 0.1 * (total - 3))), 'retest': float(1.0 if abs(dist_atr) <= 0.1 else max(0.0, 1.0 - (abs(dist_atr) - 0.1) / 0.4)), 'trend': float(min(1.0, (hi[pi] - ln) / atr[r] / 3.0)), 'wick': float(min(1.0, up_wick / rng[r] / 0.6)), 'inner': float(1.0 if inner else 0.5)}; score = 100 * sum((W_PB[k_] * v_ for k_, v_ in parts.items())); f = {'kind': kind, 's': s, 'peak_i': pi, 'rej_i': r, 'conf_i': c_i, 'touches': touches, 'base': sgn * hi[pi], 'slope': sgn * slope, 'level': sgn * ln, 'score': score, 'parts': parts, 'dist_atr': dist_atr, 'n_touch': total, 'inner': inner}
                    if c_i not in best or score > best[c_i]['score']:
                        best[c_i] = f
        return list(best.values())

    def draw_trend(sym, h, f, num, m5):
        s = f['s']; side = 'LONG' if s == 1 else 'SHORT'; up = 1 if s == -1 else -1; pi = f['peak_i']; a = max(0, pi - 15); b = min(len(h), f['conf_i'] + 16); v = h.iloc[a:b].reset_index(drop=True); col = np.where(v.close >= v.open, '#14956b', '#d33f49'); fig, (ax, ax5) = plt.subplots(2, 1, figsize=(11, 11.5), gridspec_kw={'height_ratios': [1.15, 1]}); ax.vlines(v.index, v.low, v.high, colors=col, linewidth=1); ax.bar(v.index, (v.close - v.open).abs(), bottom=v[['open', 'close']].min(axis=1), color=col, width=0.7); flat_marks(ax, v); ma100_view = h['close'].rolling(100).mean().iloc[a:b].reset_index(drop=True); plot_ma100(ax, v.index, ma100_view, v, '1H MA100 (structure filter)', color='#8b5cf6', linewidth=1.5); xs = np.arange(pi - a, f['conf_i'] - a + 10); is_ret = f['kind'].startswith('RETEST'); is_lvl = f['kind'] == 'LEVEL' or is_ret; is_ma = f['kind'].startswith('MA'); line_name = f"LEVEL + MA{f['ma_n']} RETEST" if is_ret else f['kind'] + ' BOUNCE' if is_ma else 'HORIZONTAL LEVEL' if is_lvl else 'TRENDLINE PULLBACK' if f['kind'] == 'TREND_PB' else 'TRENDLINE'
        if is_ma or is_ret:
            ma_line = h['close'].rolling(f['ma_n']).mean(); ax.plot(v.index, ma_line.iloc[a:b].reset_index(drop=True), color='black' if is_ma else '#d97706', linewidth=2.2 if is_ma else 1.8, label=f"1H MA{f['ma_n']}" + (f" | {f['n_touch']} touches" if is_ma else ''))
        if not is_ma:
            ax.plot(xs, f['base'] + f['slope'] * (xs + a - pi), color='black', linewidth=2.2, label=f"1H horizontal level | {f['n_touch']} touches" if is_lvl else f"1H {('descending' if s == -1 else 'ascending')} trendline | {f['n_touch']} touches")
        ext = h['high'] if s == -1 else h['low']; tch = (h['low'] if s == -1 else h['high']) if is_ret else ext; tup = -up if is_ret else up
        for m, p in enumerate(f['touches'], 1):
            yy = float(tch.iloc[p]); ax.scatter([p - a], [yy], s=70, color='#bcd7ff', edgecolor='#2a6fdb', zorder=6); ax.annotate(f'T{m}', (p - a, yy), xytext=(0, 26 * tup), textcoords='offset points', ha='center', color='white', fontsize=10, fontweight='bold', bbox=dict(boxstyle='round', fc='#2e9e1f', ec='none'), arrowprops=dict(arrowstyle='->', color='#2e9e1f'))
        rj, cf = (f['rej_i'] - a, f['conf_i'] - a)
        if is_ret:
            bi = f['brk_i'] - a
            if 0 <= bi < len(v):
                by = float(v.low[bi] if s == -1 else v.high[bi]); ax.annotate('BREAK', (bi, by), xytext=(0, -38 * up), textcoords='offset points', ha='center', fontweight='bold', color='white', bbox=dict(boxstyle='round', fc='#7c3aed'), arrowprops=dict(arrowstyle='->'))
        ax.annotate(f"T{f['n_touch']} 1H REJ", (rj, float(ext.iloc[f['rej_i']])), xytext=(0, 55 * up), textcoords='offset points', ha='center', fontweight='bold', color='white', bbox=dict(boxstyle='round', fc='#e0861a'), arrowprops=dict(arrowstyle='->'))
        if REQUIRE_CONFIRMATION:
            ax.annotate('1H CONF', (cf, float(v.low[cf] if s == -1 else v.high[cf])), xytext=(-45, -48 * up), textcoords='offset points', ha='center', fontweight='bold', color='white', bbox=dict(boxstyle='round', fc='#2a6fdb'), arrowprops=dict(arrowstyle='->'))
        lo_y, hi_y = (float(v.low.min()), float(v.high.max())); y0 = float(v.close[cf]); y1 = y0 - up * 0.22 * (hi_y - lo_y); ax.annotate('', xy=(cf + 9, y1), xytext=(cf + 0.5, y0), arrowprops=dict(arrowstyle='-|>', color='#1f8a9e', linewidth=2.2)); ax.text(cf + 10.5, y1, '3', ha='center', va='center', color='white', fontsize=15, fontweight='bold', bbox=dict(boxstyle='round,pad=0.35', fc='#2e9e1f', ec='none')); ax.legend(loc='upper left' if is_ret else 'lower left' if s == -1 else 'upper left', fontsize=8); ax.margins(y=0.16); y_lo, y_hi = ax.get_ylim(); rej_y = float(ext.iloc[f['rej_i']])
        if s == -1:
            y_hi = max(y_hi, y_lo + (rej_y - y_lo) / 0.68)
        else:
            y_lo = min(y_lo, y_hi - (y_hi - rej_y) / 0.68)
        conf_y = float(v.low[cf] if s == -1 else v.high[cf])
        if s == -1:
            y_lo = min(y_lo, (conf_y - 0.24 * y_hi) / 0.76)
        else:
            y_hi = max(y_hi, (conf_y - 0.24 * y_lo) / 0.76)
        if is_ret:
            rg_ = y_hi - y_lo
            if s == -1:
                y_lo -= 0.14 * rg_
            else:
                y_hi += 0.14 * rg_
        ax.set_ylim(y_lo, y_hi); ax.set_title(f"{sym} 1H | {side} | {line_name} STRUCTURE\n{f['n_touch']} TOUCHES | RETEST {f['dist_atr']:+.2f} ATR | MA100 PASS | RSI {rsi_wilder(h['close'], RSI_PERIOD).iloc[f['conf_i']]:.0f} PASS | {('REJECTION + CONFIRMATION' if REQUIRE_CONFIRMATION else 'REJECTION')}", fontsize=11, fontweight='bold'); ax.set_xticks(range(0, len(v), 24)); ax.set_xticklabels([ist(v['time'].iloc[i], '%d-%b %H:%M') for i in range(0, len(v), 24)], rotation=30, fontsize=8); ax.grid(alpha=0.15); ax.set_xlim(-1, len(v) + 14)
        if m5 is None or len(m5) < 20:
            ax5.text(0.5, 0.5, '5M data nahi mila', ha='center', va='center', transform=ax5.transAxes)
        else:
            mv = m5.reset_index(drop=True); c5 = np.where(mv.close >= mv.open, 'green', 'red'); ax5.vlines(mv.index, mv.low, mv.high, colors=c5, linewidth=0.9); ax5.bar(mv.index, (mv.close - mv.open).abs(), bottom=mv[['open', 'close']].min(axis=1), color=c5, width=0.7); flat_marks(ax5, mv); ax5.plot(mv['ma21'], color='#2a6fdb', linewidth=1.3, label='5M MA21'); times = mv['time'].to_numpy(); t_pi = int(h['time'].iloc[pi]); hx = pi + (times - t_pi) / SEC_1H
            if is_ma or is_ret:
                idx_ = np.clip(np.searchsorted(h['time'].to_numpy(), times, side='right') - 2, 0, len(h) - 1); ax5.plot(mv.index, h['close'].rolling(f['ma_n']).mean().to_numpy()[idx_], color='black' if is_ma else '#d97706', linewidth=1.8, label=f"1H MA{f['ma_n']}")
            if not is_ma:
                ax5.plot(mv.index, f['base'] + f['slope'] * (hx - pi), color='black', linewidth=1.8, label='1H horizontal level' if is_lvl else '1H trendline')

            def span(i1h, color, name, dx):
                t0_ = int(h['time'].iloc[i1h]); i0 = int(np.searchsorted(times, t0_)); i1 = int(np.searchsorted(times, t0_ + SEC_1H))
                if i1 <= i0:
                    return
                ax5.axvspan(i0 - 0.5, i1 - 0.5, color=color, alpha=0.13); seg_ = mv.iloc[i0:i1]; yy = seg_.high.max() if s == -1 else seg_.low.min(); ax5.annotate(name, ((i0 + i1) / 2, yy), xytext=(dx, 34 * up), textcoords='offset points', ha='center', fontsize=9, fontweight='bold', color='white', bbox=dict(boxstyle='round', fc=color), arrowprops=dict(arrowstyle='->'))
            span(f['rej_i'], '#e0861a', '1H REJECTION', -45)
            if REQUIRE_CONFIRMATION:
                span(f['conf_i'], '#2a6fdb', '1H CONFIRMATION', 55)
            ax5.margins(y=0.3); ax5.set_title(f"{sym} 5M | {side} | 1H {('rejection + confirmation' if REQUIRE_CONFIRMATION else 'rejection')} ka 5M", fontsize=11, fontweight='bold', pad=10); ax5.set_xticks(range(0, len(mv), 24)); ax5.set_xticklabels([ist(mv['time'].iloc[i], '%d-%b %H:%M') for i in range(0, len(mv), 24)], rotation=30, fontsize=8); ax5.legend(loc='upper left', fontsize=8); ax5.grid(alpha=0.15)
        fig.suptitle(f"MATCH #{num} | {sym} | {side} | {line_name} | {f['score']:.0f}% | signal {ist(h['time'].iloc[f['conf_i']] + SEC_1H)} IST\n{sym} 1H + 5M COMBINED", fontsize=13, fontweight='bold'); fig.tight_layout(rect=[0, 0, 1, 0.945]); return fig
    LAST_ERROR = ['']

    def summary(done, total, main, near, missing, errors, finished=False):
        st = 'COMPLETE' if finished else f'SCANNING {done}/{total}'; return HTML(f"{CSS}<div class='ss'><h1>1H Structure Scanner &middot; 10 STRUCTURE (WAVE, TRENDLINE, LEVEL, MA11/21/50, RETEST MA11/21/50, TREND PB) &nbsp;<small>{st}</small></h1>\n    <small>{(f'Pichle {LAST_HOURS} ghante' if LAST_HOURS else 'Sirf aaj (IST)' if TODAY_ONLY else f'Pichle {DAYS} din')} &middot; <b>{ist(scan_start(now))} se {ist(now)} IST</b> &middot; {total} coin &middot; sirf pattern, koi SL/target nahi</small>\n    <div class='g'><div class='t'><span>Match {MATCH_MIN}%+</span><b class='ok'>{main}</b></div>\n    <div class='t'><span>Kareeb {NEAR_MIN}-{MATCH_MIN}%</span><b>{near}</b></div>\n    <div class='t'><span>Coin done</span><b>{done}/{total}</b></div>\n    <div class='t'><span>Missing / errors</span><b>{missing} / {errors}</b></div></div>\n    <small style='color:#ff7a88;display:block;margin-top:8px'>{LAST_ERROR[0][:140]}</small></div>")

    def scan_start(now):
        if LAST_HOURS and LAST_HOURS > 0:
            return int(now - LAST_HOURS * 3600)
        if TODAY_ONLY:
            d_ = pd.to_datetime(int(now), unit='s', utc=True).tz_convert(IST).normalize(); return int(d_.timestamp())
        return now - DAYS * 86400

    def detect_all_structures(h, s, require_confirmation):
        return detect(h, s, require_confirmation=require_confirmation) + detect_trend(h, s, require_confirmation=require_confirmation) + detect_level(h, s, require_confirmation=require_confirmation) + [x for n_ma in MA_LIST for x in detect_ma(h, s, n_ma, require_confirmation=require_confirmation)] + [x for n_ma in MA_LIST for x in detect_retest(h, s, n_ma, require_confirmation=require_confirmation)] + detect_trendpb(h, s, require_confirmation=require_confirmation)

    def scan_symbol(sym, now):
        if time.time() >= STOP_AT:
            raise TimeoutError('scan time limit, coin scan nahi hua')
        h = history_1h(sym, now - (DAYS * 24 + 120) * SEC_1H, now)
        if h is None:
            raise RuntimeError('khali candle response')
        if len(h) < 150:
            return (sym, None, None)
        h.attrs['sym'] = sym; cut = scan_start(now); res = []; m5_cache = {}
        for s in (-1, 1):
            h1_results = detect_all_structures(h, s, True)
            for f in h1_results:
                f.setdefault('kind', 'WAVE'); f['signal_type'] = '1H'; f['signal_time'] = int(h['time'].iloc[f['conf_i']]) + SEC_1H
                if f['signal_time'] >= cut and f['score'] >= NEAR_MIN:
                    res.append(f)
            old_record = getattr(FUNNEL_LOCAL, 'record', True); FUNNEL_LOCAL.record = False
            try:
                rejections = detect_all_structures(h, s, False)
            finally:
                FUNNEL_LOCAL.record = old_record
            for f5 in rejections:
                f5.setdefault('kind', 'WAVE')
                if f5['score'] < NEAR_MIN:
                    continue
                rej_close = int(h['time'].iloc[f5['rej_i']]) + SEC_1H
                if rej_close + 300 > int(now) or rej_close + SEC_1H < cut:
                    continue
                key = (s, int(f5['rej_i']))
                if key in m5_cache:
                    continue
                try:
                    if time.time() >= STOP_AT:
                        raise TimeoutError('scan time limit')
                    m5, g = m5_cache[key] = first_5m_signal(sym, s, rej_close, now)
                except Exception as e:
                    PARTIAL[sym] = f'5M search fail: {e!r}'; m5_cache[key] = (None, None)
                    continue
                if g is None:
                    continue
                sig = {k: v for k, v in f5.items() if k not in ('retrace', 'd2_d1', 'depth_atr', 'ma_n', 'n_touch')}
                sig.update({k: g[k] for k in ('kind', 'score', 'level', 'parts', 'dist_atr', 'n_touch', 'retrace', 'd2_d1', 'depth_atr') if k in g})
                sig.update(signal_type='5M', signal_time=int(m5['time'].iloc[g['rej_i']]) + 300, conf_i=f5['rej_i'], setup_5m=g, _m5=m5)
                if sig['signal_time'] >= cut:
                    res.append(sig)
        return (sym, h, res)
    MAX_SHOW_PER = 6; STRUCT_ORDER = ['WAVE', 'TRENDLINE', 'LEVEL', 'MA11', 'MA21', 'MA50', 'RETEST_MA11', 'RETEST_MA21', 'RETEST_MA50', 'TREND_PB']; SR_ZONE_ATR = 0.3; SR_MIN_TOUCH = 3; SR_NEAR_ATR = 1.0; SR_SHOW = 3

    def sr_levels(h, upto, atr):
        lo_ = max(0, upto - 1440); hh = h['high'].to_numpy()[lo_:upto + 1]; ll = h['low'].to_numpy()[lo_:upto + 1]; pv = []
        for i in range(3, len(hh) - 3):
            if hh[i] >= hh[i - 3:i + 4].max():
                pv.append(float(hh[i]))
            if ll[i] <= ll[i - 3:i + 4].min():
                pv.append(float(ll[i]))
        pv.sort(); groups = []
        for p in pv:
            if groups and abs(p - float(np.mean(groups[-1]))) <= SR_ZONE_ATR * atr:
                groups[-1].append(p)
            else:
                groups.append([p])
        lv = [{'p': float(np.mean(g)), 'name': f'S/R x{len(g)}'} for g in groups if len(g) >= SR_MIN_TOUCH]; day = pd.to_datetime(h['time'].iloc[:upto + 1], unit='s', utc=True).dt.tz_convert(IST).dt.normalize().reset_index(drop=True); prev = day[day < day.iloc[-1]]
        if len(prev):
            m_ = (day == prev.iloc[-1]).to_numpy(); lv.append({'p': float(h['high'].iloc[:upto + 1].to_numpy()[m_].max()), 'name': 'PDH'}); lv.append({'p': float(h['low'].iloc[:upto + 1].to_numpy()[m_].min()), 'name': 'PDL'})
        return lv

    def extra_info(h, f):
        if '_info' in f:
            return f['_info']
        c = f['conf_i']; atr = float((h['high'] - h['low']).rolling(14).mean().iloc[c]); close = float(h['close'].iloc[c]); pin_mode = f['conf_i'] == f['rej_i']; size_ = float(h['high'].iloc[c]) - float(h['low'].iloc[c]) if pin_mode else abs(close - float(h['open'].iloc[c])); body_atr = size_ / atr if atr > 0 else 0.0; vr = float('nan')
        if 'volume' in h.columns and c >= 20:
            base = float(h['volume'].iloc[c - 20:c].mean()); cur = float(h['volume'].iloc[c])
            if np.isfinite(base) and np.isfinite(cur) and (base > 0):
                vr = cur / base
        bp = 2 if body_atr >= 1.0 else 1 if body_atr >= 0.5 else 0
        if np.isfinite(vr):
            tot = bp + (2 if vr >= 1.2 else 1 if vr >= 0.8 else 0); grade = 'STRONG' if tot >= 3 else 'NORMAL' if tot == 2 else 'WEAK'
        else:
            grade = 'STRONG' if bp == 2 else 'NORMAL' if bp == 1 else 'WEAK'
        lv = sr_levels(h, c, atr) if atr > 0 else []; lv.sort(key=lambda x: abs(x['p'] - close)); near = lv[:SR_SHOW]; warn = ''; s = f['s']
        if atr > 0:
            if s == -1:
                c_ = [x for x in lv if x['p'] < close and close - x['p'] <= SR_NEAR_ATR * atr]
                if c_:
                    warn = f"Support paas hai ({(close - c_[0]['p']) / atr:.1f} ATR)"
            else:
                c_ = [x for x in lv if x['p'] > close and x['p'] - close <= SR_NEAR_ATR * atr]
                if c_:
                    warn = f"Resistance paas hai ({(c_[0]['p'] - close) / atr:.1f} ATR)"
        nearest = f"{near[0]['name']} {abs(near[0]['p'] - close) / atr:.1f} ATR" if near and atr > 0 else ''; f['_info'] = {'size_name': 'range' if pin_mode else 'body', 'grade': grade, 'body_atr': body_atr, 'vol_x': vr, 'near': near, 'warn': warn, 'nearest': nearest}; return f['_info']

    def decorate(fig, h, f):
        info = extra_info(h, f); ax1, ax5 = (fig.axes[0], fig.axes[1])
        for ax in (ax1, ax5):
            yl = ax.get_ylim(); xl = ax.get_xlim()
            for lv in info['near']:
                ax.axhline(lv['p'], color='#6b7280', linestyle=(0, (6, 4)), linewidth=1.1, alpha=0.9, zorder=1)
                if yl[0] <= lv['p'] <= yl[1]:
                    ax.text(0.995, lv['p'], f"{lv['name']} {fp(lv['p'])}", transform=ax.get_yaxis_transform(), fontsize=7.5, color='#374151', ha='right', va='bottom')
            ax.set_ylim(yl); ax.set_xlim(xl)
        vtxt = f" | vol x{info['vol_x']:.1f}" if np.isfinite(info['vol_x']) else ''; txt = f"Momentum: {info['grade']} | {info['size_name']} {info['body_atr']:.1f} ATR{vtxt}"
        if info['nearest']:
            txt += f"\nPaas ka level: {info['nearest']}"
        if info['warn']:
            txt += f"\nWARNING: {info['warn']}"
        ax1.text(0.99, 0.02, txt, transform=ax1.transAxes, fontsize=8.5, ha='right', va='bottom', zorder=10, color='#b91c1c' if info['warn'] else '#111827', bbox=dict(boxstyle='round,pad=0.35', facecolor='white', edgecolor='#d1d5db', alpha=0.9))

    def draw_any(sym, h, f, num, m5):
        if f['kind'] in ('TRENDLINE', 'LEVEL', 'TREND_PB') or f['kind'].startswith(('MA', 'RETEST')):
            fig = draw_trend(sym, h, f, num, m5)
        else:
            fig = draw(sym, h, f, num, m5)
        try:
            decorate(fig, h, f)
        except Exception as e:
            LAST_ERROR[0] = f'S/R {sym}: {e!r}'
        return fig

    def fetch_5m_retry(sym, h, f, tries=3):
        for i in range(tries):
            try:
                m = fetch_5m(sym, h, f)
                if m is not None and len(m) >= 20:
                    return m
            except Exception as e:
                LAST_ERROR[0] = f'5M {sym}: {e!r}'
            time.sleep(1.0 + i)
        return None

    def draw_basic(sym, h, f, num, m5):
        """Aakhri bachaav: saada 1H + 5M chart (rejection aur confirmation ke nishaan ke saath)."""
        s = f['s']; side = 'LONG' if s == 1 else 'SHORT'; a = max(0, f['peak_i'] - 15); b = min(len(h), f['conf_i'] + 16); v = h.iloc[a:b].reset_index(drop=True); fig, (ax, ax5) = plt.subplots(2, 1, figsize=(11, 11.5)); col = np.where(v.close >= v.open, '#14956b', '#d33f49'); ax.vlines(v.index, v.low, v.high, colors=col, linewidth=1); ax.bar(v.index, (v.close - v.open).abs(), bottom=v[['open', 'close']].min(axis=1), color=col, width=0.7); flat_marks(ax, v); plot_ma100(ax, v.index, h['close'].rolling(100).mean().iloc[a:b].reset_index(drop=True), v, '1H MA100', color='#8b5cf6', linewidth=1.4); ax.axvline(f['rej_i'] - a, color='#e0861a', linewidth=12, alpha=0.2, zorder=0, label='1H REJECTION')
        if REQUIRE_CONFIRMATION:
            ax.axvline(f['conf_i'] - a, color='#2a6fdb', linewidth=12, alpha=0.2, zorder=0, label='1H CONFIRMATION')
        ax.legend(loc='upper left', fontsize=8); ax.set_title(f"{sym} 1H | {side} | {f['kind']}", fontsize=11, fontweight='bold'); ax.grid(alpha=0.15)
        if m5 is None or len(m5) < 20:
            ax5.text(0.5, 0.5, '5M data nahi mila', ha='center', va='center', transform=ax5.transAxes)
        else:
            mv = m5.reset_index(drop=True); c5 = np.where(mv.close >= mv.open, 'green', 'red'); ax5.vlines(mv.index, mv.low, mv.high, colors=c5, linewidth=0.9); ax5.bar(mv.index, (mv.close - mv.open).abs(), bottom=mv[['open', 'close']].min(axis=1), color=c5, width=0.7); flat_marks(ax5, mv); times = mv['time'].to_numpy()
            for i1h, colr in ((f['rej_i'], '#e0861a'),) + (((f['conf_i'], '#2a6fdb'),) if REQUIRE_CONFIRMATION else ()):
                t0_ = int(h['time'].iloc[i1h]); i0 = int(np.searchsorted(times, t0_)); i1 = int(np.searchsorted(times, t0_ + SEC_1H))
                if i1 > i0:
                    ax5.axvspan(i0 - 0.5, i1 - 0.5, color=colr, alpha=0.15)
            ax5.set_title(f"{sym} 5M | {side} | 1H rejection (narangi){(' + confirmation (neeli)' if REQUIRE_CONFIRMATION else '')}", fontsize=11, fontweight='bold')
        ax5.grid(alpha=0.15); fig.suptitle(f"MATCH #{num} | {sym} | {side} | {f['kind']} | {f['score']:.0f}% | signal {ist(h['time'].iloc[f['conf_i']] + SEC_1H)} IST\n{sym} 1H + 5M COMBINED", fontsize=13, fontweight='bold'); fig.tight_layout(rect=[0, 0, 1, 0.945]); return fig

    def save_shot(sym, h, f, num, path):
        """Har result ka PNG zaroor banata hai. Return (ban gaya?, kaisa)."""
        m5 = fetch_5m_retry(sym, h, f)
        for attempt in (1, 2):
            fig = None
            try:
                fig = draw_any(sym, h, f, num, m5); fig.savefig(path, dpi=110)
                if os.path.getsize(path) > 0:
                    return (True, 'full 1H+5M' if m5 is not None else 'full (5M data nahi mila)')
            except Exception as e:
                LAST_ERROR[0] = f'chart {sym}: {e!r}'
            finally:
                if fig is not None:
                    plt.close(fig)
            if attempt == 1 and m5 is None:
                m5 = fetch_5m_retry(sym, h, f, tries=2)
        fig = None
        try:
            fig = draw_basic(sym, h, f, num, m5); fig.savefig(path, dpi=110)
            if os.path.getsize(path) > 0:
                return (True, 'basic 1H+5M')
        except Exception as e:
            LAST_ERROR[0] = f'basic chart {sym}: {e!r}'
        finally:
            if fig is not None:
                plt.close(fig)
        return (False, 'FAIL')
    try:
        symbols = get_symbols()
    except Exception as e:
        display(HTML(f"<b style='color:#d33f49;font:16px system-ui'>Delta API se coin list nahi mili: {e!r}<br>Internet check kijiye aur thodi der baad dobara Run kijiye.</b>"))
        print(f'SCAN STATUS: FAILED | coin list unavailable: {e!r}')
        raise SystemExit(1)
    failed, skipped, sig_failed, scanned = ({}, [], [], 0)
    now = int(time.time()); FUNNEL_CUT[0] = scan_start(now); board = display(summary(0, len(symbols), 0, 0, 0, 0), display_id=True) or type('Board', (), {'update': lambda self, *_: None})(); rows, main_n, near_n, missing, errors, shown, seq_n, shown_by = ([], 0, 0, 0, 0, 0, 0, {})
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futs = {pool.submit(scan_symbol, s, now): s for s in symbols}
        for k, fu in enumerate(as_completed(futs), 1):
            try:
                sym, h, res = fu.result()
            except Exception as e:
                errors += 1
                failed[futs[fu]] = repr(e)
                LAST_ERROR[0] = f'{futs[fu]}: {e!r}'
                board.update(summary(k, len(symbols), main_n, near_n, missing, errors))
                continue
            if res is None:
                missing += 1; skipped.append(sym)
            else:
                scanned += 1
                for f in res:
                    try:
                        is_main = f['score'] >= MATCH_MIN; folder = OUT_MAIN if is_main else OUT_NEAR; side = 'LONG' if f['s'] == 1 else 'SHORT'; signal_type = f.get('signal_type', '1H'); signal_ts = int(f.get('signal_time', int(h['time'].iloc[f['conf_i']]) + SEC_1H)); stamp = ist(signal_ts, '%d%b_%H%M'); tag = {'TRENDLINE': 'TL', 'LEVEL': 'LVL'}.get(f['kind'], f['kind'] if f['kind'] != 'WAVE' and f['kind'] in STRUCT_ORDER else 'WAVE'); seq_n += 1; os.makedirs(os.path.join(folder, f['kind']), exist_ok=True)
                        if signal_type == '5M':
                            path = os.path.join(folder, '5M_CONFIRM', f['kind'], f"{seq_n:04d}_{int(f['score'])}_{sym}_{side}_{tag}_{stamp}_5M.png"); os.makedirs(os.path.dirname(path), exist_ok=True)
                            try:
                                saved = draw_5m_confirmation(sym, h, f, (main_n if is_main else near_n) + 1, f['_m5'], path); how = 'separate 1H+5M confirmation screenshot' if saved else 'FAIL'
                            except Exception as e:
                                LAST_ERROR[0] = f'5M confirmation chart {sym}: {e!r}'
                                saved, how = (False, 'FAIL')
                        else:
                            path = os.path.join(folder, f['kind'], f"{seq_n:04d}_{int(f['score'])}_{sym}_{side}_{tag}_{stamp}.png"); saved, how = save_shot(sym, h, f, (main_n if is_main else near_n) + 1, path)
                        if saved and is_main and (shown_by.get(f['kind'], 0) < MAX_SHOW_PER):
                            shown_by[f['kind']] = shown_by.get(f['kind'], 0) + 1; display(HTML(f"<b style='font:16px system-ui'>{sym} &middot; {side} &middot; {f['kind']} &middot; Match {f['score']:.0f}%</b>")); display(Image(filename=path))
                        if not saved:
                            errors += 1
                        if is_main:
                            main_n += 1
                        else:
                            near_n += 1
                        info = extra_info(h, f); rows.append({'Signal Type': signal_type, 'Match%': round(f['score'], 1), 'Structure': f['kind'], 'Folder': folder, 'Coin': sym, 'Side': side, 'Level': fp(f['level']), 'Rejection IST': ist(h['time'].iloc[f['rej_i']] + SEC_1H), 'Signal IST': ist(signal_ts), 'RSI': round(float(rsi_wilder(h['close'], RSI_PERIOD).iloc[f['conf_i']]), 1), 'Retest ATR': round(f['dist_atr'], 2), 'Retrace%': round(f['retrace'] * 100) if 'retrace' in f else '', 'Wave2/Wave1': round(f['d2_d1'], 2) if 'd2_d1' in f else '', 'Depth ATR': round(f['depth_atr'], 1) if 'depth_atr' in f else '', 'Touches': f.get('n_touch', ''), 'Momentum': info['grade'], 'Body ATR': round(info['body_atr'], 2), 'Vol x': round(info['vol_x'], 2) if np.isfinite(info['vol_x']) else '', 'Paas ka level': info['nearest'], 'Warning': info['warn'], 'Shot': how, 'Image': path if saved else '', **{f's_{kk}': round(vv, 2) for kk, vv in f['parts'].items()}})
                        send_telegram_alerts(pd.DataFrame(rows[-1:]))
                    except Exception as e:
                        errors += 1
                        sig_failed.append(f"{sym} {f.get('signal_type', '1H')} {f.get('kind', '?')}: {e!r}")
                        LAST_ERROR[0] = f'signal {sym}: {e!r}'
            board.update(summary(k, len(symbols), main_n, near_n, missing, errors))
    board.update(summary(len(symbols), len(symbols), main_n, near_n, missing, errors, finished=True)); out = pd.DataFrame(rows).sort_values('Match%', ascending=False) if rows else pd.DataFrame(); out.to_csv('structure_matches.csv', index=False); send_telegram_alerts(out); show_copy_tokens(out)
    if len(out) and 'Warning' in out.columns:
        print('Momentum: ' + ', '.join((f'{k_} {v_}' for k_, v_ in out['Momentum'].value_counts().items())) + f" | S/R warning wale signal: {int((out['Warning'] != '').sum())} / {len(out)}")
    fun_rows = []
    for (kind_, side_), d_ in sorted(FUNNEL.items()):
        sub_ = out[(out['Structure'] == kind_) & (out['Side'] == side_)] if len(out) else out; main_ = int((sub_['Match%'] >= MATCH_MIN).sum()) if len(out) else 0; near_ = int(((sub_['Match%'] >= NEAR_MIN) & (sub_['Match%'] < MATCH_MIN)).sum()) if len(out) else 0; fun_rows.append({'Structure': kind_, 'Side': side_, '1 Mile (rej+conf)': d_['found'], '2 MA100 se hate': d_['ma100'], '3 RSI se hate': d_['rsi'], '4 Bache': d_['ok'], '5 Score<%d hate' % NEAR_MIN: max(d_['ok'] - main_ - near_, 0), 'Kareeb': near_, 'Match': main_})
    fun_df = pd.DataFrame(fun_rows)
    if fun_df.empty:
        fun_df = pd.DataFrame([{'Structure': '-', 'Side': '-', '1 Mile (rej+conf)': 0}])
    fun_df.to_csv('funnel.csv', index=False); import zipfile; ZIP_NAME = 'DELTA_1H_ALL_SCAN_SCREENSHOTS.zip'; verify_ok = True
    if rows:
        with zipfile.ZipFile(ZIP_NAME, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
            for r_ in rows:
                if r_['Image'] and os.path.exists(r_['Image']):
                    zf.write(r_['Image'], arcname=r_['Image'])
        with zipfile.ZipFile(ZIP_NAME) as zf:
            zip_names = set(zf.namelist())
        non_png = [n_ for n_ in zip_names if not n_.lower().endswith('.png')]; no_shot = [f"{r_['Coin']} {r_['Side']} {r_['Structure']} {r_['Signal IST']}" for r_ in rows if not r_['Image'] or r_['Image'] not in zip_names]; uniq = len({r_['Image'] for r_ in rows if r_['Image']}); n_main_z = sum((1 for n_ in zip_names if n_.startswith(OUT_MAIN))); n_near_z = sum((1 for n_ in zip_names if n_.startswith(OUT_NEAR))); n_1h_z = sum((1 for n_ in zip_names if '5M_CONFIRM' not in n_)); n_5m_z = sum((1 for n_ in zip_names if '5M_CONFIRM' in n_)); verify_ok = not no_shot and (not non_png) and (uniq == len(rows) == len(zip_names)); colr = '#1f8a4c' if verify_ok else '#d33f49'; msg = f'VERIFIED: {len(rows)} results = {len(zip_names)} screenshots (1H {n_1h_z} + 5M {n_5m_z}), MAIN {n_main_z} + NEAR {n_near_z}, sirf PNG' if verify_ok else f"ADHURA: {len(rows)} results, ZIP mein {len(zip_names)} screenshot. Nahi bane: {'; '.join(no_shot[:10])}"; display(HTML(f"<div style='font:15px system-ui;padding:10px;border-radius:8px;background:{colr};color:white;margin:8px 0'><b>{msg}</b></div>")); print(f'ZIP ready: {ZIP_NAME} | size: {os.path.getsize(ZIP_NAME):,} bytes')
        try:
            from google.colab import files as colab_files; print(f'ZIP saved in Colab files: {ZIP_NAME} (automatic repeat: browser download skipped)')
        except Exception:
            print('Colab auto-download unavailable: ZIP current working folder mein save hai (left ke folder icon se download karein).')
    else:
        print('0 results = 0 screenshots, isliye ZIP nahi bana.')
    if out.empty:
        print(f'\nKoi structure {NEAR_MIN}% se upar nahi mila. NEAR_MIN ko 70 karke dobara chalaiye.')
    else:
        print(f'\n{main_n} chart {MATCH_MIN}%+ (structure_charts), {near_n} kareeb (structure_near). List: structure_matches.csv'); display(out.drop(columns=[c for c in out.columns if c.startswith('s_') or c == 'Image']).head(30))
    print('\n=== GINTI: har step par kitne setup bache (%s) ===' % ('pichle %s ghante' % LAST_HOURS if LAST_HOURS else 'sirf aaj, IST' if TODAY_ONLY else 'pichle %d din' % DAYS)); display(fun_df); print('Signals: 1H = existing second 1H candle confirmation; 5M = 1H rejection ke baad 1 ghante mein 5M ke apne structure ki pehli rejection candle. Dono alag results/screenshots.'); print('1 = structure + rejection + 1H confirmation mile (existing funnel) | 2 = MA100 ne hataya | 3 = RSI ne hataya | 4 = dono ke baad bache | 5 = score kam hone se hate')
    if len(fun_df) and '3 RSI se hate' in fun_df:
        print('RSI ne kul %d setup hataye, MA100 ne %d.' % (fun_df['3 RSI se hate'].sum(), fun_df['2 MA100 se hate'].sum()))
    st_rows = []
    for k_ in STRUCT_ORDER:
        sub_ = out[out['Structure'] == k_] if len(out) else out

        def cn_(side_, main_):
            if not len(sub_):
                return 0
            m_ = sub_['Match%'] >= MATCH_MIN; return int(((sub_['Side'] == side_) & (m_ if main_ else ~m_)).sum())
        st_rows.append({'Structure': k_, 'LONG Match': cn_('LONG', True), 'LONG Kareeb': cn_('LONG', False), 'SHORT Match': cn_('SHORT', True), 'SHORT Kareeb': cn_('SHORT', False), 'Total screenshot': int(len(sub_))})
    st_df = pd.DataFrame(st_rows); st_df.loc[len(st_df)] = {'Structure': 'TOTAL', **{c_: int(st_df[c_].sum()) for c_ in st_df.columns if c_ != 'Structure'}}; st_df.to_csv('structure_results.csv', index=False); print('\n=== HAR STRUCTURE KA RESULT (Match = %d%%+, Kareeb = %d-%d%%) ===' % (MATCH_MIN, NEAR_MIN, MATCH_MIN)); display(st_df); print('ZIP mein har structure ka alag folder hai, jaise structure_charts/WAVE/ aur structure_near/MA21/.')
    if len(out):
        for k_ in STRUCT_ORDER:
            sub_ = out[out['Structure'] == k_]
            if len(sub_) and (not (sub_['Match%'] >= MATCH_MIN).any()):
                display(HTML(f"<b style='font:15px system-ui'>{k_}: MAIN nahi mila, sabse achhe KAREEB chart</b>"))
                for p_ in sub_.sort_values('Match%', ascending=False)['Image'].head(2):
                    if p_ and os.path.exists(p_):
                        display(Image(filename=p_))
    for sym_, why_ in sorted(failed.items()):
        print(f'FAILED coin {sym_}: {why_}')
    for sym_, why_ in sorted(PARTIAL.items()):
        print(f'PARTIAL coin {sym_}: {why_}')
    for why_ in sig_failed:
        print(f'FAILED signal {why_}')
    if skipped:
        print('SKIPPED (150 se kam candles): ' + ', '.join(sorted(skipped)))
    status = 'FAILED' if not scanned else 'DEGRADED' if failed or PARTIAL or sig_failed else 'HEALTHY'
    print(f'SCAN STATUS: {status} | total {len(symbols)} | scanned {scanned} | skipped {len(skipped)} | failed {len(failed)} | partial {len(PARTIAL)} | failed signals {len(sig_failed)}')
    if status == 'FAILED':
        raise SystemExit(1)

if __name__ == '__main__':
    run_scan_once()
