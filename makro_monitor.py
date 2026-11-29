#!/usr/bin/env python3
"""Monitor makro USA -> NQ100 i złoto.
Dane: FRED API (darmowy klucz). Opcjonalnie: yfinance (ceny NQ/złoto), Telegram (alerty).
Uruchomienie:  python makro_monitor.py        (pętla, odświeża co interval_minutes)
               python makro_monitor.py --once (jednorazowo)
Wynik: dashboard.html obok skryptu (sam odświeża się w przeglądarce).
"""
import os, re, sys, csv, importlib.util, webbrowser, json, time, calendar, threading, subprocess, html, urllib.request, urllib.parse
from datetime import datetime, date, timedelta, time as dtime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from zoneinfo import ZoneInfo

BASE = os.path.dirname(os.path.abspath(__file__))
CFG_PATH, STATE_PATH, OUT_PATH = (os.path.join(BASE, f) for f in ("config.json", "state.json", "dashboard.html"))
FC_PATH, JOURNAL_PATH = os.path.join(BASE, "forecasts.json"), os.path.join(BASE, "journal.csv")
LOG_PATH = os.path.join(BASE, "monitor.log")
CFG, LAST = {"port": 8765}, {"rows": [], "px": [], "errors": []}
MEGA = ["NVDA", "MSFT", "AAPL", "AMZN", "META", "GOOGL"]
PAST, RAW, PXV, SP, LEV = {}, {}, {}, {}, {}
LEVT, SRC = {"t": None}, {}
HAS_YF = importlib.util.find_spec("yfinance") is not None
PXT, FMPC = {"t": None}, {"ts": 0, "ev": [], "err": ""}

NOTES_PATH = os.path.join(BASE, "notes.json")
HIGH = {"CPI", "Core CPI", "NFP", "Stopa bezrobocia", "Core PCE", "FOMC (decyzja)"} | {f"{x} (wyniki)" for x in MEGA}
OFFS = (0, 5, 15, 60)
NY, WAW = ZoneInfo("America/New_York"), ZoneInfo("Europe/Warsaw")

# nazwa, series_id, tryb (pct=zmiana % m/m, diff=różnica, level=poziom), znak (+1: wyżej = jastrzębio, -1: wyżej = gołębio),
# skala, jednostka, release_id FRED, godzina publikacji (ET), dzienny?
IND = [
    ("CPI",              "CPIAUCSL",        "pct",   1, 1,    "% m/m",  10,  dtime(8, 30),  False),
    ("Core CPI",         "CPILFESL",        "pct",   1, 1,    "% m/m",  10,  dtime(8, 30),  False),
    ("NFP",              "PAYEMS",          "diff",  1, 1,    "tys.",   50,  dtime(8, 30),  False),
    ("Stopa bezrobocia", "UNRATE",          "level", -1, 1,   "%",      50,  dtime(8, 30),  False),
    ("Core PCE",         "PCEPILFE",        "pct",   1, 1,    "% m/m",  54,  dtime(8, 30),  False),
    ("PPI",              "PPIFIS",          "pct",   1, 1,    "% m/m",  46,  dtime(8, 30),  False),
    ("Sprzedaż detal.",  "RSAFS",           "pct",   1, 1,    "% m/m",  9,   dtime(8, 30),  False),
    ("Wnioski o zasiłek","ICSA",            "level", -1, 1000, "tys.",  180, dtime(8, 30),  False),
    ("PKB (ann.)",       "A191RL1Q225SBEA", "level", 1, 1,    "%",      53,  dtime(8, 30),  False),
    ("JOLTS",            "JTSJOL",          "level", 1, 1,    "tys.",   192, dtime(10, 0),  False),
    ("Rentowność 10Y",   "DGS10",           "level", 1, 1,    "%",      None, None,         True),
    ("Real yield 10Y",   "DFII10",          "level", 1, 1,    "%",      None, None,         True),
    ("Indeks USD (szeroki)", "DTWEXBGS",    "level", 1, 1,    "pkt",    None, None,         True),
    ("Rentowność 2Y",    "DGS2",            "level", 1, 1,    "%",      None, None,         True),
    ("Spread 10Y–2Y",    "T10Y2Y",          "level", 0, 1,    "pp",     None, None,         True),
    ("VIX",              "VIXCLS",          "level", 0, 1,    "pkt",    None, None,         True),
    ("Ropa WTI",         "DCOILWTICO",      "level", 0, 1,    "$/bbl",  None, None,         True),
    ("Inflacja oczek. 10Y", "T10YIE",       "level", 0, 1,    "%",      None, None,         True),
    ("VXN (zmienność NQ)",  "VXNCLS",   "level", 0, 1,    "pkt",    None, None,         True),
    ("GVZ (zmienność złota)", "GVZCLS",  "level", 0, 1,    "pkt",    None, None,         True),
    ("OVX (zmienność ropy)", "OVXCLS",   "level", 0, 1,    "pkt",    None, None,         True),
]
FOMC = ["2026-01-28", "2026-03-18", "2026-04-29", "2026-06-17", "2026-07-29", "2026-09-16", "2026-10-28", "2026-12-09",
        "2027-01-27", "2027-03-17", "2027-04-28", "2027-06-09", "2027-07-28", "2027-09-15", "2027-10-27", "2027-12-08", "2028-01-26"]
MONTHS = ["", "Styczeń", "Luty", "Marzec", "Kwiecień", "Maj", "Czerwiec", "Lipiec", "Sierpień", "Wrzesień", "Październik", "Listopad", "Grudzień"]
PRICES = {"NQ=F": "NQ100 (futures)", "GC=F": "Złoto (futures)"}
EXTRA = {"SI=F": "Srebro (futures)", "CL=F": "Ropa WTI (futures)", "NG=F": "Gaz ziemny (futures)"}
ALLPX = {**PRICES, **EXTRA}
DEC = {"NQ=F": 1, "GC=F": 1, "SI=F": 2, "CL=F": 2, "NG=F": 3}
DECL = {lab: DEC[sym] for sym, lab in ALLPX.items()}
AK = {"NQ=F": "nq", "GC=F": "au", "SI=F": "ag", "CL=F": "cl", "NG=F": "ng"}
AKL = {lab: AK[sym] for sym, lab in ALLPX.items()}
SIDA = {"VXNCLS": "nq", "GVZCLS": "au ag", "OVXCLS": "cl", "DCOILWTICO": "cl"}
ACC = {"NQ100 (futures)": "#3b82f6", "Złoto (futures)": "#f59e0b", "Srebro (futures)": "#94a3b8",
       "Ropa WTI (futures)": "#a16207", "Gaz ziemny (futures)": "#06b6d4"}


def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def config():
    c = {"fred_api_key": "", "telegram_token": "", "telegram_chat_id": "",
         "interval_minutes": 15, "alert_minutes": [60, 15, 5], "desktop_notifications": True, "forecasts": {},
         "news_window": {"before": 5, "after": 3},
         "news_checklist": ["Zamknij lub zabezpiecz pozycje", "Sprawdź spread i płynność", "Nie wchodź przed pierwszą świecą 5-min po publikacji"],
         "custom_events": [], "tv_widgets": True, "tv": {}, "sound_lead_sec": 60,
         "fmp_api_key": "", "page_refresh_sec": None,
         "fomc_dates": [], "open_browser": False, "morning_briefing": True, "earnings": {}, "price_alerts": [],
         "evening_summary": True, "evening_time": "22:30", "morning_time": "08:00", "port": 8765}
    c.update(load(CFG_PATH, {}))
    HIGH.update(e["name"] for e in c.get("custom_events", []) if e.get("impact") == "high")
    FOMC.extend(d for d in c.get("fomc_dates", []) if d not in FOMC)
    if os.getenv("GITHUB_ACTIONS"):
        c["desktop_notifications"] = False
    c["fred_api_key"] = os.getenv("FRED_API_KEY", c["fred_api_key"])
    c["telegram_token"] = os.getenv("TELEGRAM_TOKEN", c["telegram_token"])
    c["telegram_chat_id"] = os.getenv("TELEGRAM_CHAT_ID", c["telegram_chat_id"])
    c["fmp_api_key"] = os.getenv("FMP_API_KEY", c.get("fmp_api_key", ""))
    return c


def fred(cfg, path, **p):
    p.update(api_key=cfg["fred_api_key"], file_type="json")
    url = f"https://api.stlouisfed.org/fred/{path}?{urllib.parse.urlencode(p)}"
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=25) as r:
                return json.load(r)
        except Exception:
            if attempt == 2:
                raise
            time.sleep(2 * (attempt + 1))


def series_m(cfg, ind, limit):
    """Lista (data, wartość) od najnowszej, w jednostkach wskaźnika (np. % m/m)."""
    sid, mode, scale = ind[1], ind[2], ind[4]
    obs = fred(cfg, "series/observations", series_id=sid, sort_order="desc", limit=limit)["observations"]
    v = [(o["date"], float(o["value"])) for o in obs if o["value"] != "."]
    RAW[sid] = v
    if mode == "pct":
        m = [(v[i][1] / v[i + 1][1] - 1) * 100 for i in range(len(v) - 1)]
    elif mode == "diff":
        m = [v[i][1] - v[i + 1][1] for i in range(len(v) - 1)]
    else:
        m = [x[1] / scale for x in v]
    return [(v[i][0], m[i]) for i in range(len(m))]


def metric(cfg, ind):
    sid = ind[1]
    dm = series_m(cfg, ind, 270 if ind[8] else 60)
    m = [x[1] for x in dm]
    n = 250 if ind[8] else 52 if sid == "ICSA" else 5 if sid == "A191RL1Q225SBEA" else 13
    hist = m[:n][::-1]
    if len(hist) > 60:
        hist = hist[::-1][::len(hist) // 60 + 1][::-1]
    v, yoy, yoyp = RAW[sid], None, None
    if ind[2] == "pct" and len(v) > 13:
        yoy, yoyp = (v[0][1] / v[12][1] - 1) * 100, (v[1][1] / v[13][1] - 1) * 100
    return {"date": dm[0][0], "now": m[0], "prev": m[1], "hist": hist, "yoy": yoy, "yoyp": yoyp}


def signal(ind, now, prev, fc):
    sign = ind[3]
    if sign == 0:
        return "none", "–", 0.0
    base = fc if fc is not None else prev
    d = now - base
    if abs(d) < 1e-9:
        return "flat", ("prognoza" if fc is not None else "poprzedni"), d
    return ("hawk" if sign * d > 0 else "dove"), ("prognoza" if fc is not None else "poprzedni"), d


def next_release(cfg, ind):
    rid, t = ind[6], ind[7]
    if rid is None:
        return []
    ds = fred(cfg, "release/dates", release_id=rid, sort_order="desc", limit=30,
              include_release_dates_with_no_data="true")["release_dates"]
    now = datetime.now(WAW)
    cands, past = [], []
    for d in ds:
        dt = datetime.combine(date.fromisoformat(d["date"]), t, NY).astimezone(WAW)
        (cands if dt > now else past).append(dt)
    PAST[ind[1]] = max(past) if past else None
    return sorted(cands)


def prices():
    out = []
    try:
        import yfinance as yf
        for sym, label in ALLPX.items():
            try:
                h = yf.Ticker(sym).history(period="5d")["Close"].dropna()
                out.append((label, float(h.iloc[-1]), (h.iloc[-1] / h.iloc[-2] - 1) * 100))
                PXV[sym] = (label, float(h.iloc[-1]))
            except Exception:
                pass
    except Exception:
        pass
    return out


def check_levels(cfg, rows, state):
    vals = {r["sid"]: (r["name"], r["now"]) for r in rows}
    vals.update(PXV)
    day = date.today().isoformat()
    for rule in cfg.get("price_alerts", []):
        name, v = vals.get(rule.get("series"), (None, None))
        if name is None:
            continue
        for k in ("above", "below"):
            t = rule.get(k)
            key = f"{day}|{rule['series']}|{k}|{t}"
            if t is not None and (v > t if k == "above" else v < t) and key not in state["alerted"]:
                notify(cfg, f"🔔 {name}: {v:.2f} ({'powyżej' if k == 'above' else 'poniżej'} {t})")
                state["alerted"] = (state["alerted"] + [key])[-300:]


def levels():
    out = {}
    try:
        import yfinance as yf
    except Exception:
        return out
    today = datetime.now(NY).date()
    for sym in ALLPX:
        try:
            h = yf.Ticker(sym).history(period="1mo", interval="1d")[["High", "Low", "Close"]].dropna()
            h.index = [i.date() for i in h.index]
            done = h[h.index < today]
            y = done.iloc[-1]
            yh, yl, yc = float(y.High), float(y.Low), float(y.Close)
            pv = (yh + yl + yc) / 3
            wk = h[h.index >= today - timedelta(days=today.weekday())]
            tr = [max(r.High - r.Low, abs(r.High - c), abs(r.Low - c))
                  for r, c in zip(done.iloc[1:].itertuples(), done.Close.iloc[:-1])][-14:]
            d = {"yh": yh, "yl": yl, "yc": yc, "p": pv, "r1": 2 * pv - yl, "s1": 2 * pv - yh,
                 "r2": pv + (yh - yl), "s2": pv - (yh - yl), "atr": sum(tr) / len(tr),
                 "wh": float(wk.High.max()) if len(wk) else None, "wl": float(wk.Low.min()) if len(wk) else None}
            try:
                m = yf.Ticker(sym).history(period="5d", interval="15m")[["High", "Low"]].dropna()
                now = datetime.now(WAW)
                end = now if now.time() < dtime(15, 30) else now.replace(hour=15, minute=30, second=0, microsecond=0)
                start = (end - timedelta(days=1)).replace(hour=22, minute=0, second=0, microsecond=0)
                seg = m[(m.index >= start) & (m.index <= end)]
                if len(seg):
                    d["oh"], d["ol"] = float(seg.High.max()), float(seg.Low.min())
            except Exception:
                pass
            out[sym] = d
        except Exception:
            pass
    return out


def labelize(rows_html, heads):
    def one(m):
        it = iter(heads)
        return re.sub(r"<td>", lambda _: f'<td data-label="{next(it, "")}">', m.group(0))
    return re.sub(r"<tr>.*?</tr>", one, rows_html, flags=re.S)


def hot():
    now = datetime.now(WAW)
    return any(abs((dt - now).total_seconds()) < 600 for dt, n in upcoming(LAST["rows"], back=15) if any(x in HIGH for x in n))


def refresh_prices(cfg):
    px = prices()
    if HAS_YF:
        set_src("yfinance", bool(px), "" if px else "brak danych")
    if px and LAST["rows"]:
        LAST["px"] = px
        PXT["t"] = datetime.now(WAW)
        render(LAST["rows"], px, LAST["errors"])


def fmp_events(cfg):
    key = cfg.get("fmp_api_key")
    if not key or time.time() - FMPC["ts"] < 1800:
        return
    FMPC["ts"] = time.time()
    try:
        q = urllib.parse.urlencode({"from": (date.today() - timedelta(days=1)).isoformat(),
                                    "to": (date.today() + timedelta(days=7)).isoformat(), "apikey": key})
        with urllib.request.urlopen("https://financialmodelingprep.com/stable/economic-calendar?" + q, timeout=20) as r:
            data = json.load(r)
        out = []
        for e in data:
            if e.get("country") != "US" or e.get("impact") not in ("High", "Medium"):
                continue
            dt = datetime.strptime(e["date"][:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=ZoneInfo("UTC")).astimezone(WAW)
            out.append((dt, e.get("event", ""), e.get("impact", ""), e.get("estimate"), e.get("previous"), e.get("actual")))
        FMPC.update(ev=sorted(out, key=lambda x: x[0])[:25], err="" if out else "Brak wydarzeń USA o średniej lub wysokiej wadze w oknie 8 dni.")
    except Exception as ex:
        FMPC.update(ev=[], err=f"Brak dostępu lub błąd ({type(ex).__name__}). Sprawdź klucz i plan FMP.")


def set_src(name, ok, msg=""):
    SRC[name] = {"ok": ok, "t": datetime.now(WAW), "msg": msg}


def track(cfg, state, name, ok):
    f = state.setdefault("fail", {})
    if ok:
        if f.get(name, 0) >= 3:
            notify(cfg, f"✅ {name}: dane znów działają")
        f[name] = 0
    else:
        f[name] = f.get(name, 0) + 1
        if f[name] == 3:
            notify(cfg, f"⚠️ {name}: brak danych od 3 cykli. Sprawdź połączenie lub klucz.")


def build_src():
    chips = ""
    for n, v in SRC.items():
        t, m = v["t"].strftime("%H:%M:%S"), (" · " + html.escape(v["msg"]) if v["msg"] else "")
        if v["ok"] is None:
            chips += f"<span class='pill'>{n}: {html.escape(v['msg'])}</span>"
        elif v["ok"]:
            chips += f"<span class='pill up'>{n} ✓ {t}{m}</span>"
        else:
            chips += f"<span class='pill dn'>{n} ✗ {html.escape(v['msg'])}</span>"
    return f"<div class='card sec src'><small>Stan źródeł danych:</small>{chips}</div>" if chips else ""


def telegram(cfg, text):
    if not (cfg["telegram_token"] and cfg["telegram_chat_id"]):
        set_src("Telegram", None, "nie skonfigurowano")
        return
    try:
        data = urllib.parse.urlencode({"chat_id": cfg["telegram_chat_id"], "text": text}).encode()
        urllib.request.urlopen(f"https://api.telegram.org/bot{cfg['telegram_token']}/sendMessage", data, timeout=20)
        set_src("Telegram", True)
    except Exception as e:
        set_src("Telegram", False, type(e).__name__)
        print("Telegram:", type(e).__name__)


def desktop(title, text):
    q = lambda x: x.replace("'", "''")
    try:
        if sys.platform.startswith("win"):
            ps = ("Add-Type -AssemblyName System.Windows.Forms;$n=New-Object System.Windows.Forms.NotifyIcon;"
                  "$n.Icon=[System.Drawing.SystemIcons]::Information;$n.Visible=$true;"
                  f"$n.ShowBalloonTip(15000,'{q(title)}','{q(text)}',[System.Windows.Forms.ToolTipIcon]::Info);"
                  "Start-Sleep -Seconds 16;$n.Dispose()")
            subprocess.Popen(["powershell", "-NoProfile", "-Command", ps], creationflags=0x08000000)
        elif sys.platform == "darwin":
            subprocess.Popen(["osascript", "-e", f'display notification "{text}" with title "{title}" sound name "Glass"'])
        else:
            subprocess.Popen(["notify-send", title, text])
    except Exception as e:
        print("Powiadomienie na pulpicie:", e)


def notify(cfg, text, title="Makro USA"):
    print("\a" + text)
    telegram(cfg, text)
    if cfg.get("desktop_notifications", True):
        desktop(title, text)


def earnings(cfg, state):
    today = date.today().isoformat()
    c = state.get("earn")
    if not (c and c.get("day") == today and (c["data"] or time.time() - c.get("ts", 0) < 3600)):
        data = {}
        try:
            import yfinance as yf
            for sym in MEGA:
                try:
                    ed = yf.Ticker(sym).calendar.get("Earnings Date") or []
                    ds = [d.date() if isinstance(d, datetime) else d for d in ed]
                    ds = [d for d in ds if d >= date.today()]
                    if ds:
                        data[sym] = min(ds).isoformat()
                except Exception:
                    pass
        except Exception:
            pass
        data.update(cfg.get("earnings", {}))
        c = state["earn"] = {"day": today, "ts": time.time(), "data": data}
    out = []
    for sym, d in c["data"].items():
        try:
            day, _, hm = str(d).strip().partition(" ")
            h, m = (hm or "16:05").split(":")
            out.append((datetime.combine(date.fromisoformat(day), dtime(int(h), int(m)), NY).astimezone(WAW), f"{sym} (wyniki)"))
        except Exception:
            pass
    return out


def upcoming(rows, back=0):
    now = datetime.now(WAW)
    g = {}
    for r in rows:
        for dt in r.get("all", []):
            g.setdefault(dt, []).append(r["name"])
        if back and r.get("last"):
            g.setdefault(r["last"], []).append(r["name"])
    for dt, n in LAST.get("earn", []) + custom_events():
        g.setdefault(dt, []).append(n)
    for d in FOMC:
        dt = datetime.combine(date.fromisoformat(d), dtime(14, 0), NY).astimezone(WAW)
        g.setdefault(dt, []).append("FOMC (decyzja)")
    return sorted((dt, n) for dt, n in g.items() if dt > now - timedelta(minutes=back))


def send_alerts(cfg, ev, state):
    now = datetime.now(WAW)
    thr = sorted(cfg["alert_minutes"])
    for dt, names in ev:
        mins = (dt - now).total_seconds() / 60
        ap = [t for t in thr if mins <= t]
        if mins > 0 and ap and f"{dt.isoformat()}|{min(ap)}" not in state["alerted"]:
            notify(cfg, f"⏰ Za {max(1, int(mins))} min: {', '.join(names)} ({dt.strftime('%H:%M')} czasu PL)")
            state["alerted"] = (state["alerted"] + [f"{dt.isoformat()}|{t}" for t in ap])[-300:]


def arrows(sig):
    return {"hawk": ("▼", "▼", "dn"), "dove": ("▲", "▲", "up"), "flat": ("•", "•", "fl"), "none": ("–", "–", "fl")}[sig]


def fmt(x, unit):
    return f"{x:,.2f} {unit}".replace(",", " ")


DNI = ["pn", "wt", "śr", "cz", "pt", "sb", "nd"]

CSS = """
:root{--bg:#f4f6fa;--card:#fff;--tx:#0f172a;--mu:#64748b;--bd:#e2e8f0;--ac:#2563eb;--up:#15803d;--upb:#dcfce7;--dn:#b91c1c;--dnb:#fee2e2;--am:#b45309;--amb:#fef3c7;--nb:#eef2f7;color-scheme:light}
@media(prefers-color-scheme:dark){:root{--bg:#0b0f17;--card:#131a26;--tx:#e6ebf3;--mu:#8b97ab;--bd:#243044;--ac:#60a5fa;--up:#4ade80;--upb:#14301f;--dn:#f87171;--dnb:#3a1717;--am:#fbbf24;--amb:#3a2c0e;--nb:#1b2536;color-scheme:dark}}
:root[data-theme="dark"]{--bg:#0b0f17;--card:#131a26;--tx:#e6ebf3;--mu:#8b97ab;--bd:#243044;--ac:#60a5fa;--up:#4ade80;--upb:#14301f;--dn:#f87171;--dnb:#3a1717;--am:#fbbf24;--amb:#3a2c0e;--nb:#1b2536;color-scheme:dark}
:root[data-theme="light"]{--bg:#f4f6fa;--card:#fff;--tx:#0f172a;--mu:#64748b;--bd:#e2e8f0;--ac:#2563eb;--up:#15803d;--upb:#dcfce7;--dn:#b91c1c;--dnb:#fee2e2;--am:#b45309;--amb:#fef3c7;--nb:#eef2f7;color-scheme:light}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--tx);font:14px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
main{max-width:1560px;margin:0 auto;padding:20px 16px 48px}
header{display:flex;justify-content:space-between;align-items:flex-end;gap:12px;flex-wrap:wrap;margin-bottom:16px}
h1{font-size:22px;margin:0;letter-spacing:-.01em}
h2{font-size:12px;text-transform:uppercase;letter-spacing:.07em;color:var(--mu);margin:0 0 10px;font-weight:600}
small{color:var(--mu)}
.card{background:var(--card);border:1px solid var(--bd);border-radius:12px;padding:14px 16px;min-width:0}
.sec{margin-top:14px}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:12px}
.kpi .lb{color:var(--mu);font-size:12px;margin-bottom:2px}
.kpi .big{font-size:25px;font-weight:650;font-variant-numeric:tabular-nums;margin:2px 0 4px}
.kpi.wide{grid-column:span 2}
@media(max-width:560px){.kpi.wide{grid-column:auto}}
.pill{display:inline-block;padding:2px 9px;border-radius:99px;font-size:12px;font-weight:600;background:var(--nb);color:var(--mu);white-space:nowrap}
.pill.up{background:var(--upb);color:var(--up)}.pill.dn{background:var(--dnb);color:var(--dn)}
.cols{display:grid;grid-template-columns:1fr 1fr;gap:12px}
@media(max-width:900px){.cols{grid-template-columns:1fr}}
.it{display:grid;grid-template-columns:1fr auto;gap:2px 10px;padding:8px 0;border-top:1px solid var(--bd)}
.it:first-of-type{border-top:0}
.ag{grid-template-columns:12px 1fr auto;align-items:center}
.dot{width:9px;height:9px;border-radius:50%;background:var(--am)}.dot.hi{background:var(--dn)}
.tm{font-weight:600;font-variant-numeric:tabular-nums}
.tb{padding:14px 0 8px}.tb>h2{padding:0 16px}
.r,.rh{display:grid;grid-template-columns:minmax(150px,1.6fr) minmax(120px,1fr) minmax(160px,1.3fr) 124px 104px minmax(120px,1fr);gap:10px;align-items:center;padding:9px 16px}
.r{border-top:1px solid var(--bd)}
.rh{color:var(--mu);font-size:11px;text-transform:uppercase;letter-spacing:.05em;padding-top:2px;padding-bottom:6px}
.r.daily,.rh.daily{grid-template-columns:minmax(150px,1.6fr) minmax(120px,1fr) minmax(160px,1.3fr) 124px}
.n b{display:block}.n small{font-size:12px}
.v{font-size:16px;font-weight:600;font-variant-numeric:tabular-nums;white-space:nowrap}.u{color:var(--mu);font-size:12px}
.vv small{display:block;white-space:nowrap;font-size:12px}
.sg{display:flex;gap:5px;flex-wrap:wrap;align-items:center}.sg small{font-size:12px}
.fc{width:92px;padding:5px 7px;border:1px solid var(--bd);border-radius:7px;background:var(--bg);color:var(--tx);font:inherit}
.nt{font-size:13px;white-space:nowrap}
button{padding:7px 14px;border-radius:8px;border:1px solid var(--bd);background:var(--card);color:var(--tx);cursor:pointer;font:inherit}
button:hover{border-color:var(--ac)}
.foot{padding:10px 16px 2px}
@media(max-width:840px){
.rh{display:none}
.r,.r.daily{grid-template-columns:1fr auto;grid-template-areas:"n v" "sg tr" "fc nt";row-gap:6px}
.r.daily{grid-template-areas:"n v" "sg tr"}
.n{grid-area:n}.vv{grid-area:v;text-align:right}.sg{grid-area:sg}.tr{grid-area:tr;justify-self:end}.fcw{grid-area:fc}.nt{grid-area:nt;text-align:right}}
.tbl{width:100%;border-collapse:collapse}
.tbl th,.tbl td{padding:7px 8px;text-align:left;border-top:1px solid var(--bd);font-variant-numeric:tabular-nums}
.tbl th{color:var(--mu);font-size:11px;text-transform:uppercase;letter-spacing:.05em;border-top:0}
.w{overflow-x:auto}
.cal{display:grid;grid-template-columns:repeat(7,minmax(0,1fr));gap:4px;min-width:680px}
.dh{color:var(--mu);font-size:11px;text-align:center;text-transform:uppercase}
.d{background:var(--card);border:1px solid var(--bd);border-radius:8px;min-height:84px;padding:5px;font-size:11px}
.d.o{background:transparent;border-color:transparent}.d.wk{background:var(--nb)}.d.t{outline:2px solid var(--ac);outline-offset:-1px}
.num{display:block;color:var(--mu);font-size:12px;margin-bottom:2px}
.ev{margin-top:3px;padding:2px 5px;border-radius:5px;background:var(--nb);line-height:1.3}
.ev.h,.ev.f{background:var(--dnb);color:var(--dn);font-weight:600}.ev.e{background:var(--amb);color:var(--am)}
.err{color:var(--dn);margin-top:12px;font-size:13px}
svg{vertical-align:middle}
.seg{display:flex;gap:6px;justify-content:flex-end;margin-bottom:6px}.seg button.on{background:var(--ac);color:#fff;border-color:var(--ac)}
body.f-hi .r[data-hi="0"]{display:none}body.f-today .sx{display:none}body.f-today .r[data-td="0"]{display:none}
.ev.x{background:transparent;border:1px dashed var(--bd);color:var(--mu)}.nt-in{width:100%;min-width:160px;padding:5px 7px;border:1px solid var(--bd);border-radius:7px;background:var(--bg);color:var(--tx);font:inherit}
.pair,.cals{display:grid;grid-template-columns:minmax(0,1.65fr) minmax(0,1fr);gap:12px;align-items:stretch}
.cals{grid-template-columns:1fr 1fr}
.pair>.sec,.cals>.sec{margin-top:0}
@media(max-width:1450px){.pair,.cals{grid-template-columns:minmax(0,1fr)}.pair>.sec+.sec,.cals>.sec+.sec{margin-top:14px}}
.pair .r.daily,.pair .rh.daily{grid-template-columns:minmax(120px,1.4fr) minmax(96px,1fr) 128px 92px}
@media(max-width:1450px){.pair .r.daily,.pair .rh.daily{grid-template-columns:minmax(150px,1.6fr) minmax(120px,1fr) minmax(160px,1.3fr) 124px}}
.tr svg{max-width:100%}
.pair>.card,.cols>.card{display:flex;flex-direction:column}
.pair>.card>.r,.cols>.card>.ag{flex:1 1 auto}
.cols>.card>.it{flex:1 1 auto;align-content:center}
.pair>.card>.foot{margin-top:auto}
body.f-today .pair{grid-template-columns:minmax(0,1fr)}
.rc3{grid-template-columns:minmax(130px,1.3fr) auto minmax(0,1fr);align-items:center}.rc3 .sg small{display:none}
.ses{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:10px}.sc{display:flex;flex-direction:column;gap:3px;align-items:flex-start}
.fg{display:grid;grid-template-columns:repeat(auto-fit,minmax(120px,1fr));gap:10px}.fg label,.card label{display:block;font-size:12px;color:var(--mu)}
.fc2{width:100%;padding:6px 8px;margin-top:3px;border:1px solid var(--bd);border-radius:7px;background:var(--bg);color:var(--tx);font:inherit}
#nw{position:fixed;top:0;left:0;right:0;z-index:50;background:var(--dn);color:#fff;padding:10px 16px;text-align:center;font-weight:650}
#nw[hidden]{display:none}#nw .nl{font-weight:400;font-size:12px;margin-top:3px;opacity:.95}
.tvbox{height:430px;padding:0;overflow:hidden}.tvh{height:520px}.seg{flex-wrap:wrap}
.lad{display:grid;grid-template-columns:1fr 1fr;gap:20px}@media(max-width:700px){.lad{grid-template-columns:1fr}}
.lv{display:flex;justify-content:space-between;gap:10px;padding:5px 8px;border-top:1px solid var(--bd);font-variant-numeric:tabular-nums}
.lv-p{background:var(--ac);color:#fff;font-weight:700;border-radius:6px;border-top-color:transparent}.lv-p small{color:#fff}
.lv-r{background:var(--dnb)}.lv-s{background:var(--upb)}.hl{margin:8px 0;padding-left:20px;font-size:13px;line-height:1.55}
.src{display:flex;gap:6px;flex-wrap:wrap;align-items:center;padding:8px 12px}body.f-compact .xc,body.f-compact .sx{display:none}
.ev.w{background:var(--amb);color:var(--am);border:0;font-weight:600}.notice div{margin-top:6px}
.warnb{background:var(--amb);color:var(--am);padding:8px 12px;margin:0 16px 8px;border-radius:8px;font-size:13px}
@media(max-width:700px){
.cal{grid-template-columns:1fr;min-width:0}.cal .dh,.cal .d:not(.has){display:none}.cal .d{min-height:0}
.cal .d.has::before{content:attr(data-l);font-weight:700;font-size:12px;display:block;margin-bottom:2px}.cal .d.has .num{display:none}
.tbl.rs tr:first-child{display:none}.tbl.rs,.tbl.rs tbody,.tbl.rs tr,.tbl.rs td{display:block}
.tbl.rs tr{border-top:1px solid var(--bd);padding:6px 0}.tbl.rs td{display:flex;justify-content:space-between;gap:10px;border:0;padding:2px 4px;text-align:right}
.tbl.rs td::before{content:attr(data-label);color:var(--mu);text-align:left}.tbl.rs td .nt-in{width:60%}}
/* ===== NOWY WYGLĄD: przestrzeń, głębia, animacje ===== */
[hidden]{display:none!important}
body:not(.t-imp) .tabimp{display:none}
body.t-imp #d1>*:not(header):not(.tabs):not(.assets):not(.tabimp):not(.kpis),body.t-imp #tv,body.t-imp #d2,body.t-imp main>p.sec{display:none}
.sg{gap:5px}.sg .pill{padding:3px 9px;font-size:11.5px}.rc3{grid-template-columns:minmax(120px,1fr) auto minmax(0,1.3fr)}
.tabs{display:flex;gap:10px;margin:-6px 0 20px;border-bottom:1px solid var(--bd)}
.tabs button{border-radius:12px 12px 0 0;border:0;border-bottom:3px solid transparent;background:transparent;padding:11px 22px;font-size:15px;font-weight:600;color:var(--mu)}
.tabs button:hover{box-shadow:none;color:var(--tx);transform:none}.tabs button.on{color:var(--tx);border-bottom-color:var(--ac);background:linear-gradient(to top,color-mix(in srgb,var(--ac) 10%,transparent),transparent)}
.lead{margin:0 0 18px;color:var(--mu);max-width:900px}.imt th{vertical-align:bottom;white-space:nowrap}.imt td{vertical-align:middle}
.im{display:flex;gap:8px;flex-wrap:wrap}.im .pill{opacity:.55;transform:scale(.96)}.im .pill.act{opacity:1;transform:scale(1.06);box-shadow:0 6px 16px -6px currentColor;font-weight:700}
.pill.fl{background:var(--nb);color:var(--mu)}
.whys{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:22px;margin:22px 0 14px}.why p{margin:4px 0 0;color:var(--mu);font-size:13.5px}
.tvrow{grid-template-columns:repeat(auto-fit,minmax(420px,1fr))}@media(max-width:900px){.tvrow{grid-template-columns:1fr}}
.assets{display:flex;flex-wrap:wrap;align-items:center;gap:10px;margin:-8px 0 22px}
.assets .al{color:var(--mu);font-size:12.5px;font-weight:600;letter-spacing:.06em;text-transform:uppercase;margin-right:4px}
.assets .sp{flex:1}
.assets button{padding:8px 18px;font-size:13.5px;background:var(--glass);-webkit-backdrop-filter:blur(10px);backdrop-filter:blur(10px)}
.assets button.on{background:linear-gradient(135deg,var(--ac),#7c3aed);color:#fff;border-color:transparent;box-shadow:0 10px 22px -10px rgba(99,102,241,.85)}
.assets button.pr{border-style:dashed;font-size:12.5px;padding:6px 14px}.assets button.pr.on{border-style:solid}
:root{--r:18px;--sh:0 1px 2px rgba(15,23,42,.04),0 8px 24px -10px rgba(15,23,42,.12);--sh2:0 2px 4px rgba(15,23,42,.06),0 18px 40px -12px rgba(37,99,235,.22);--g1:rgba(37,99,235,.10);--g2:rgba(168,85,247,.08);--glass:rgba(255,255,255,.72)}
@media(prefers-color-scheme:dark){:root{--sh:0 1px 2px rgba(0,0,0,.3),0 10px 30px -12px rgba(0,0,0,.6);--sh2:0 2px 4px rgba(0,0,0,.4),0 20px 44px -14px rgba(96,165,250,.28);--g1:rgba(59,130,246,.16);--g2:rgba(168,85,247,.12);--glass:rgba(19,26,38,.66)}}
:root[data-theme="dark"]{--sh:0 1px 2px rgba(0,0,0,.3),0 10px 30px -12px rgba(0,0,0,.6);--sh2:0 2px 4px rgba(0,0,0,.4),0 20px 44px -14px rgba(96,165,250,.28);--g1:rgba(59,130,246,.16);--g2:rgba(168,85,247,.12);--glass:rgba(19,26,38,.66)}
:root[data-theme="light"]{--sh:0 1px 2px rgba(15,23,42,.04),0 8px 24px -10px rgba(15,23,42,.12);--sh2:0 2px 4px rgba(15,23,42,.06),0 18px 40px -12px rgba(37,99,235,.22);--g1:rgba(37,99,235,.10);--g2:rgba(168,85,247,.08);--glass:rgba(255,255,255,.72)}
html{scroll-behavior:smooth}
body{font-family:Inter,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;font-size:14.5px;line-height:1.5;-webkit-font-smoothing:antialiased;
background:radial-gradient(1100px 520px at 12% -8%,var(--g1),transparent 60%),radial-gradient(900px 480px at 92% 4%,var(--g2),transparent 60%),var(--bg);background-attachment:fixed;transition:background-color .35s,color .35s}
main{max-width:1680px;padding:36px 32px 90px}
header{margin-bottom:28px;gap:20px}
h1{font-size:32px;font-weight:700;letter-spacing:-.025em;line-height:1.15}
h1 .ar{display:inline-block;margin:0 .12em;color:var(--ac);animation:nudge 2.6s ease-in-out infinite}
.kpi.wide{grid-column:1/-1}
h2{font-size:11.5px;letter-spacing:.1em;margin:0 0 16px;display:flex;align-items:center;gap:9px}
h2::before{content:"";width:3px;height:13px;border-radius:3px;background:linear-gradient(var(--ac),#a855f7)}
.card{border-radius:var(--r);padding:22px 26px;box-shadow:var(--sh);background:var(--glass);-webkit-backdrop-filter:blur(14px) saturate(1.2);backdrop-filter:blur(14px) saturate(1.2);transition:transform .35s cubic-bezier(.2,.8,.2,1),box-shadow .35s,border-color .35s,background-color .35s}
.card:hover{box-shadow:var(--sh2);border-color:color-mix(in srgb,var(--ac) 35%,var(--bd))}
.sec{margin-top:28px}
.pair,.cols,.cals{gap:28px}.kpis{gap:20px}
.pair>.sec,.cals>.sec{margin-top:0}
@media(max-width:1450px){.pair>.sec+.sec,.cals>.sec+.sec{margin-top:28px}}
.kpi{position:relative;overflow:hidden;padding-top:24px}
.kpi::before{content:"";position:absolute;left:0;right:0;top:0;height:3px;background:linear-gradient(90deg,var(--a,var(--ac)),transparent)}
.kpi::after{content:"";position:absolute;right:-30px;top:-30px;width:110px;height:110px;border-radius:50%;background:radial-gradient(circle,var(--a,var(--ac)),transparent 70%);opacity:.13;transition:opacity .4s,transform .5s}
.kpi:hover::after{opacity:.26;transform:scale(1.25)}
.kpi .lb{font-size:12.5px;font-weight:500;letter-spacing:.01em}
.kpi .big{font-size:31px;font-weight:700;letter-spacing:-.02em;margin:6px 0 10px;border-radius:8px;transition:color .3s}
.kpi.wide .big{background:linear-gradient(90deg,var(--tx),var(--ac));-webkit-background-clip:text;background-clip:text;-webkit-text-fill-color:transparent;font-size:34px}
.big.fu{animation:fu 1.4s ease-out}.big.fd{animation:fd 1.4s ease-out}.v.fu{animation:fu 1.4s ease-out}.v.fd{animation:fd 1.4s ease-out}
.pill{padding:4px 12px;font-size:12px;transition:transform .2s,box-shadow .2s}
.pill:hover{transform:translateY(-1px);box-shadow:0 4px 12px -4px rgba(0,0,0,.25)}
.pill.up,.pill.dn{box-shadow:inset 0 0 0 1px color-mix(in srgb,currentColor 22%,transparent)}
button{padding:9px 18px;border-radius:999px;font-weight:500;transition:transform .2s,box-shadow .25s,background-color .25s,border-color .25s,color .25s}
button:hover{transform:translateY(-1px);box-shadow:0 6px 16px -8px rgba(37,99,235,.5)}button:active{transform:translateY(0) scale(.97)}
.seg{gap:8px;margin-bottom:10px;padding:6px;background:var(--glass);border:1px solid var(--bd);border-radius:999px;-webkit-backdrop-filter:blur(12px);backdrop-filter:blur(12px)}
.seg button{border-color:transparent;background:transparent;padding:7px 15px;font-size:13px}
.seg button:hover{background:var(--nb);box-shadow:none}
.seg button.on{background:linear-gradient(135deg,var(--ac),#7c3aed);color:#fff;box-shadow:0 8px 18px -8px rgba(99,102,241,.8)}
.live{display:inline-block;width:8px;height:8px;border-radius:50%;background:var(--up);margin-right:7px;box-shadow:0 0 0 0 var(--up);animation:pulse 2s infinite}
.tb{padding:22px 0 14px}.tb>h2{padding:0 26px}
.r,.rh{padding:14px 26px;gap:14px}
.rh{padding-top:4px;padding-bottom:10px}
.r{transition:background-color .25s,box-shadow .25s;position:relative}
.r:hover{background:color-mix(in srgb,var(--ac) 6%,transparent);box-shadow:inset 3px 0 0 var(--ac)}
.n b{font-weight:600;font-size:15px}
.v{font-size:18px;font-weight:650;border-radius:6px}
.foot{padding:16px 26px 4px}
.warnb{margin:0 26px 14px;padding:12px 16px;border-radius:12px}
.fc,.nt-in,.fc2{border-radius:10px;padding:8px 10px;transition:border-color .2s,box-shadow .2s}
.fc:focus,.nt-in:focus,.fc2:focus{outline:0;border-color:var(--ac);box-shadow:0 0 0 4px color-mix(in srgb,var(--ac) 20%,transparent)}
.tbl th,.tbl td{padding:11px 12px}
.tbl tr{transition:background-color .2s}.tbl tr:hover td{background:color-mix(in srgb,var(--ac) 5%,transparent)}
.it{padding:12px 0;transition:padding-left .25s}.it:hover{padding-left:6px}
.dot{box-shadow:0 0 0 4px color-mix(in srgb,currentColor 0%,transparent)}.dot.hi{animation:pulse 2.2s infinite;box-shadow:0 0 0 0 var(--dn)}
.lad{grid-template-columns:repeat(auto-fit,minmax(250px,1fr));gap:34px}
.lv{padding:7px 12px;border-radius:8px;transition:background-color .2s,transform .2s}.lv:hover{transform:translateX(3px);background:var(--nb)}
.lv-p{box-shadow:0 8px 20px -10px var(--ac)}
.d{border-radius:12px;padding:8px;transition:transform .25s,box-shadow .25s,border-color .25s}.d.has:hover,.d:hover{transform:translateY(-2px);box-shadow:var(--sh)}
.cal,.dh{gap:8px}.cal{gap:8px}
.ev{border-radius:7px;padding:3px 7px}
.tvbox{border-radius:var(--r);height:480px}.tvh{height:560px}
.tvx{padding:0;overflow:hidden}.tvt{display:flex;gap:8px;padding:16px 18px 6px;flex-wrap:wrap}
.tvt button{padding:6px 16px;font-size:13px}.tvt button.on{background:linear-gradient(135deg,var(--ac),#7c3aed);color:#fff;border-color:transparent}
.tvbox2{height:470px}
.ses{gap:18px}.sc{padding:14px 16px;border-radius:14px;background:var(--nb);gap:6px;transition:transform .25s}.sc:hover{transform:translateY(-3px)}
details summary{cursor:pointer;color:var(--ac);font-weight:500}
.tr svg polyline{stroke:var(--mu)}
.src{padding:14px 22px;gap:10px}
::selection{background:color-mix(in srgb,var(--ac) 30%,transparent)}
::-webkit-scrollbar{width:11px;height:11px}::-webkit-scrollbar-thumb{background:var(--bd);border-radius:99px;border:3px solid transparent;background-clip:padding-box}
body.ready .card,body.ready .r{animation:none}
body:not(.ready) main .card{animation:rise .7s cubic-bezier(.2,.8,.2,1) both}
body:not(.ready) .kpis .card:nth-child(1){animation-delay:.02s}body:not(.ready) .kpis .card:nth-child(2){animation-delay:.08s}body:not(.ready) .kpis .card:nth-child(3){animation-delay:.14s}
body:not(.ready) .kpis .card:nth-child(4){animation-delay:.2s}body:not(.ready) .kpis .card:nth-child(5){animation-delay:.26s}body:not(.ready) .kpis .card:nth-child(6){animation-delay:.32s}
body:not(.ready) .sec>.card,body:not(.ready) .sec.card,body:not(.ready) .pair>.card,body:not(.ready) .cols>.card{animation-delay:.3s}
body:not(.ready) .r{animation:rise .6s cubic-bezier(.2,.8,.2,1) both}
body:not(.ready) .r:nth-of-type(2){animation-delay:.35s}body:not(.ready) .r:nth-of-type(3){animation-delay:.4s}body:not(.ready) .r:nth-of-type(4){animation-delay:.45s}
body:not(.ready) .r:nth-of-type(5){animation-delay:.5s}body:not(.ready) .r:nth-of-type(6){animation-delay:.55s}body:not(.ready) .r:nth-of-type(7){animation-delay:.6s}
body:not(.ready) .r:nth-of-type(8){animation-delay:.65s}body:not(.ready) .r:nth-of-type(9){animation-delay:.7s}body:not(.ready) .r:nth-of-type(n+10){animation-delay:.75s}
body:not(.ready) .tr svg polyline{stroke-dasharray:1;stroke-dashoffset:1;animation:draw 1.4s .5s ease forwards}
body:not(.ready) .tr svg circle{opacity:0;animation:fadein .4s 1.7s forwards}
.pill.up,.pill.dn{animation:pop .5s cubic-bezier(.3,1.6,.5,1) both}
@keyframes rise{from{opacity:0;transform:translateY(18px) scale(.985)}to{opacity:1;transform:none}}
@keyframes draw{to{stroke-dashoffset:0}}
@keyframes fadein{to{opacity:1}}
@keyframes pop{from{opacity:0;transform:scale(.7)}to{opacity:1;transform:scale(1)}}
@keyframes pulse{0%{box-shadow:0 0 0 0 color-mix(in srgb,currentColor 0%,var(--up))}70%{box-shadow:0 0 0 9px transparent}100%{box-shadow:0 0 0 0 transparent}}
@keyframes nudge{0%,100%{transform:translateX(0)}50%{transform:translateX(5px)}}
@keyframes fu{0%{background:var(--upb);color:var(--up)}100%{background:transparent}}
@keyframes fd{0%{background:var(--dnb);color:var(--dn)}100%{background:transparent}}
@media(max-width:840px){main{padding:22px 14px 64px}h1{font-size:25px}.card{padding:16px 16px;border-radius:16px}.sec{margin-top:18px}.pair,.cols,.cals{gap:18px}.kpis{gap:12px}
.tb{padding:16px 0 10px}.tb>h2{padding:0 16px}.r{padding:12px 16px}.foot{padding:12px 16px 2px}.warnb{margin:0 16px 12px}.kpi .big{font-size:26px}.lad{gap:22px}.tvbox{height:380px}.tvbox2{height:380px}
@media(max-width:560px){.seg{border-radius:18px}}}
@media(prefers-reduced-motion:reduce){*,*::before,*::after{animation:none!important;transition:none!important;scroll-behavior:auto!important}body:not(.ready) .tr svg polyline{stroke-dasharray:none;stroke-dashoffset:0}body:not(.ready) .tr svg circle{opacity:1}}
"""

JS = """
const $=id=>document.getElementById(id);
const SS=[{n:'Tokio',tz:'Asia/Tokyo',o:[9,0],c:[15,0],d:[1,2,3,4,5],t:['otwarta','zamknięta'],l:['do zamknięcia','do otwarcia']},
{n:'Londyn',tz:'Europe/London',o:[8,0],c:[16,30],d:[1,2,3,4,5],t:['otwarta','zamknięta'],l:['do zamknięcia','do otwarcia']},
{n:'USA (cash)',tz:'America/New_York',o:[9,30],c:[16,0],d:[1,2,3,4,5],t:['otwarta','zamknięta'],l:['do zamknięcia','do otwarcia']},
{n:'Przerwa CME',tz:'America/New_York',o:[17,0],c:[18,0],d:[1,2,3,4],t:['trwa','nie trwa'],l:['do końca','do początku']}];
const WD={Mon:1,Tue:2,Wed:3,Thu:4,Fri:5,Sat:6,Sun:7};
function lt(tz){const p=Object.fromEntries(new Intl.DateTimeFormat('en-US',{timeZone:tz,weekday:'short',hour:'numeric',minute:'numeric',second:'numeric',hourCycle:'h23'}).formatToParts(new Date()).map(x=>[x.type,x.value]));return{d:WD[p.weekday],s:+p.hour*3600+ +p.minute*60+ +p.second}}
function fm(s){const h=Math.floor(s/3600),m=Math.floor(s%3600/60);return (h?h+' h ':'')+m+' min '+(s%60)+' s'}
function ses(){const e=$('ses');if(!e)return;e.innerHTML=SS.map(x=>{const l=lt(x.tz),o=x.o[0]*3600+x.o[1]*60,c=x.c[0]*3600+x.c[1]*60;const op=x.d.includes(l.d)&&l.s>=o&&l.s<c;let left=0;if(op)left=c-l.s;else{for(let k=0;k<8;k++){const dd=(l.d-1+k)%7+1;if(x.d.includes(dd)&&(k>0||l.s<o)){left=k*86400+o-l.s;break}}}return '<div class="sc"><b>'+x.n+'</b><span class="pill '+(op?'up':'')+'">'+x.t[op?0:1]+'</span><small>'+x.l[op?0:1]+': '+fm(left)+'</small></div>'}).join('')}
let ctx=null,sndOn=false;const fired=new Set();try{sndOn=localStorage.getItem('snd')==='1'}catch(x){}
function enSnd(){if(!ctx){const A=window.AudioContext||window.webkitAudioContext;if(A)ctx=new A()}if(ctx&&ctx.state==='suspended')ctx.resume()}
function beep(){if(!ctx)return;enSnd();[0,.35,.7].forEach(d=>{const o=ctx.createOscillator(),g=ctx.createGain(),t=ctx.currentTime+d;o.frequency.value=880;o.connect(g);g.connect(ctx.destination);g.gain.setValueAtTime(.0001,t);g.gain.exponentialRampToValueAtTime(.4,t+.02);g.gain.exponentialRampToValueAtTime(.0001,t+.25);o.start(t);o.stop(t+.3)})}
document.addEventListener('click',()=>{if(sndOn)enSnd()});
function ne(){try{return JSON.parse($('d1').dataset.ne)}catch(x){return[]}}
function tick(){const d1=$('d1');if(!d1)return;const now=Date.now()/1000;
const e=$('nx');if(e){const s=Math.max(0,Math.floor(+e.dataset.ts-now)),d=Math.floor(s/86400),h=Math.floor(s%86400/3600),m=Math.floor(s%3600/60);e.textContent=(d?d+' d ':'')+h+' h '+m+' min '+(s%60)+' s'}
const NE=ne(),NB=+d1.dataset.nb||5,LD=+d1.dataset.lead||60,el=$('nw'),a=NE.find(x=>now>=x.t-NB*60&&now<=x.t+x.a*60);
if(!a)el.hidden=true;else{el.hidden=false;const dt=a.t-now;el.querySelector('.nt1').textContent=dt>0?('OKNO NEWSOWE: '+a.n+' za '+fm(Math.ceil(dt))):('PO PUBLIKACJI: '+a.n+' ('+fm(Math.floor(-dt))+' temu), poczekaj na pierwszą świecę 5-min')}
if(sndOn&&ctx)NE.forEach(x=>{const dt=x.t-now;if(dt<=LD&&dt>LD-15&&!fired.has(x.t)){fired.add(x.t);beep()}});
ses()}
function eff(){const t=document.documentElement.dataset.theme;return t||(matchMedia('(prefers-color-scheme: dark)').matches?'dark':'light')}
function thl(){const b=$('thb'),t=document.documentElement.dataset.theme;if(b)b.textContent='Motyw: '+(t==='dark'?'ciemny':t==='light'?'jasny':'auto')}
function thc(){const c=document.documentElement.dataset.theme||'',n=c===''?'dark':c==='dark'?'light':'';if(n)document.documentElement.dataset.theme=n;else delete document.documentElement.dataset.theme;try{n?localStorage.setItem('th',n):localStorage.removeItem('th')}catch(x){}thl();tv()}
let cx='silver';try{cx=localStorage.getItem('cx')||'silver'}catch(x){}
const AA=['nq','au','ag','cl','ng'];let sel=new Set(AA);try{const v=(localStorage.getItem('as')||'').split(',').filter(x=>AA.includes(x));if(v.length)sel=new Set(v)}catch(x){}
function applyAs(){document.querySelectorAll('[data-as]').forEach(e=>{const t=e.dataset.as.split(' ').filter(Boolean);if(t.length)e.hidden=!t.some(x=>sel.has(x))});document.querySelectorAll('#as button[data-a]').forEach(b=>b.classList.toggle('on',sel.has(b.dataset.a)));document.querySelectorAll('#as button[data-p]').forEach(b=>b.classList.toggle('on',b.dataset.p.split(',').sort().join()===[...sel].sort().join()))}
let tab='ov';try{tab=localStorage.getItem('tab')||'ov'}catch(x){}
function applyTab(){document.body.classList.toggle('t-imp',tab==='imp');document.querySelectorAll('#tbs button').forEach(b=>b.classList.toggle('on',b.dataset.tab===tab))}
function setTab(t){const was=tab;tab=t;try{localStorage.setItem('tab',t)}catch(x){}applyTab();if(was==='imp'&&t!=='imp')setTimeout(tv,50);window.scrollTo({top:0,behavior:'smooth'})}
function setAs(a){sel=new Set(a.length?a:AA);try{localStorage.setItem('as',[...sel].join(','))}catch(x){}applyAs();tv()}
function tv(){const r=$('tv');if(!r)return;const th=eff(),mk=(id,src,cfg)=>{const c=$(id);if(!c)return;c.innerHTML='';const w=document.createElement('div');w.className='tradingview-widget-container';w.style.height='100%';const i=document.createElement('div');i.className='tradingview-widget-container__widget';i.style.height='100%';w.appendChild(i);const s=document.createElement('script');s.src='https://s3.tradingview.com/external-embedding/'+src;s.async=true;s.text=JSON.stringify(cfg);w.appendChild(s);c.appendChild(w)};
const base={autosize:true,theme:th,locale:'pl',timezone:'Europe/Warsaw',style:'1',allow_symbol_change:false,hide_side_toolbar:true,calendar:false,interval:r.dataset.int};
mk('tv-nq','embed-widget-advanced-chart.js',Object.assign({},base,{symbol:r.dataset.nq}));
mk('tv-au','embed-widget-advanced-chart.js',Object.assign({},base,{symbol:r.dataset.gold}));
const AX={silver:'ag',oil:'cl',gas:'ng'};if(!sel.has(AX[cx])){const f=Object.keys(AX).find(k=>sel.has(AX[k]));if(f)cx=f}
if(Object.values(AX).some(a=>sel.has(a)))mk('tv-x','embed-widget-advanced-chart.js',Object.assign({},base,{symbol:r.dataset[cx]||r.dataset.silver}));
document.querySelectorAll('#tvt button').forEach(b=>{b.classList.toggle('on',b.dataset.s===cx);b.onclick=()=>{cx=b.dataset.s;try{localStorage.setItem('cx',cx)}catch(x){}tv()}});
mk('tv-ev','embed-widget-events.js',{width:'100%',height:'100%',colorTheme:th,isTransparent:false,locale:'pl',importanceFilter:'0,1',countryFilter:'us'});
mk('tv-hm','embed-widget-stock-heatmap.js',{exchanges:[],dataSource:'NASDAQ100',grouping:'sector',blockSize:'market_cap_basic',blockColor:'change',locale:'pl',colorTheme:th,hasTopBar:false,isDataSetEnabled:false,isZoomEnabled:true,hasSymbolTooltip:true,isMonoSize:false,width:'100%',height:'100%'})}
let cur='';try{cur=localStorage.getItem('mm')||''}catch(x){}
function sm(m){cur=m;document.body.classList.remove('f-hi','f-today','f-compact');if(m)document.body.classList.add(m);document.querySelectorAll('.seg button[data-m]').forEach(b=>b.classList.toggle('on',b.dataset.m===m));try{localStorage.setItem('mm',m)}catch(x){}}
async function post(u,o,btn,msg){try{const r=await fetch(u,{method:'POST',body:JSON.stringify(o)});if(!r.ok)throw 0;location.reload()}catch(x){btn.textContent=msg}}
function bind(){document.querySelectorAll('.seg button[data-m]').forEach(b=>b.onclick=()=>sm(b.dataset.m));
const sv=$('sv');if(sv)sv.onclick=async()=>{const o={};document.querySelectorAll('.fc').forEach(i=>o[i.dataset.sid]=i.value);try{const r=await fetch('/save',{method:'POST',body:JSON.stringify(o)});if(!r.ok)throw 0;location.reload()}catch(x){$('svm').textContent='Nie zapisano. Otwórz stronę przez http://localhost:__PORT__ (nie z pliku).'}};
const sn=$('svn');if(sn)sn.onclick=()=>{const o={};document.querySelectorAll('.nt-in').forEach(i=>o[i.dataset.k]=i.value);post('/note',o,sn,'Nie zapisano (otwórz przez localhost)')};
const tb=$('thb');if(tb)tb.onclick=thc;
document.querySelectorAll('#as button[data-a]').forEach(b=>b.onclick=()=>{const n=new Set(sel);n.has(b.dataset.a)?n.delete(b.dataset.a):n.add(b.dataset.a);setAs([...n])});
document.querySelectorAll('#as button[data-p]').forEach(b=>b.onclick=()=>setAs(b.dataset.p.split(',')));
applyAs();
const sb=$('snb');if(sb){sb.textContent='Dźwięk: '+(sndOn?'wł.':'wył.');sb.onclick=()=>{sndOn=!sndOn;try{localStorage.setItem('snd',sndOn?'1':'0')}catch(x){}sb.textContent='Dźwięk: '+(sndOn?'wł.':'wył.');if(sndOn){enSnd();beep()}}}
document.querySelectorAll('#tbs button').forEach(b=>b.onclick=()=>setTab(b.dataset.tab));applyTab();
sm(cur);thl()}
const num=t=>parseFloat((t||'').replace(/[^\\d.\\-]/g,''));
function snap(){const m={};document.querySelectorAll('.kpi[data-k] .big').forEach(e=>m['k|'+e.closest('.kpi').dataset.k]=e.textContent);document.querySelectorAll('.r').forEach(r=>{const n=r.querySelector('.n b'),v=r.querySelector('.v');if(n&&v)m['r|'+n.textContent]=v.textContent});return m}
function flash(o){document.querySelectorAll('.kpi[data-k] .big').forEach(e=>{const p=o['k|'+e.closest('.kpi').dataset.k];if(p!=null&&p!==e.textContent){e.classList.add(num(e.textContent)>=num(p)?'fu':'fd')}});document.querySelectorAll('.r').forEach(r=>{const n=r.querySelector('.n b'),v=r.querySelector('.v');if(!n||!v)return;const p=o['r|'+n.textContent];if(p!=null&&p!==v.textContent)v.classList.add(num(v.textContent)>=num(p)?'fu':'fd')})}
function countup(){document.querySelectorAll('.kpi[data-k] .big').forEach(e=>{const t=e.textContent,v=num(t),dec=(t.split('.')[1]||'').length;if(!isFinite(v))return;const t0=performance.now(),D=900;(function st(n){const k=Math.min(1,(n-t0)/D),f=1-Math.pow(1-k,3);e.textContent=(v*f).toLocaleString('en-US',{minimumFractionDigits:dec,maximumFractionDigits:dec});if(k<1)requestAnimationFrame(st);else e.textContent=t})(t0)})}
async function refresh(){const a=document.activeElement;if(a&&a.tagName==='INPUT')return;try{const r=await fetch(location.href,{cache:'no-store'});if(!r.ok)throw 0;const d=new DOMParser().parseFromString(await r.text(),'text/html');const old=snap();['d1','d2'].forEach(id=>{const n=d.getElementById(id),o=$(id);if(n&&o){o.innerHTML=n.innerHTML;if(id==='d1'){['ne','lead','nb','ref'].forEach(k=>o.dataset[k]=n.dataset[k])}}});bind();flash(old)}catch(x){if(location.protocol==='file:')location.reload()}}
bind();tv();tick();if(!matchMedia('(prefers-reduced-motion: reduce)').matches)countup();setTimeout(()=>document.body.classList.add('ready'),2200);setInterval(tick,1000);(function lp(){setTimeout(async()=>{await refresh();lp()},Math.max(15,+(($('d1')||{dataset:{}}).dataset.ref||300))*1000)})();
"""


def nth_wd(y, m, wd, n):
    if n > 0:
        d = date(y, m, 1)
        return d + timedelta(days=(wd - d.weekday()) % 7 + 7 * (n - 1))
    d = date(y, 12, 31) if m == 12 else date(y, m + 1, 1) - timedelta(days=1)
    return d - timedelta(days=(d.weekday() - wd) % 7)


def easter(y):
    a, b, c = y % 19, y // 100, y % 100
    d, e, f = b // 4, b % 4, (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    t = h + l - 7 * m + 114
    return date(y, t // 31, t % 31 + 1)


def obs(d):
    return d - timedelta(days=1) if d.weekday() == 5 else d + timedelta(days=1) if d.weekday() == 6 else d


def nyse(y):
    cl = {}
    if date(y, 1, 1).weekday() != 5:
        cl[obs(date(y, 1, 1))] = "Nowy Rok"
    cl[nth_wd(y, 1, 0, 3)] = "MLK Day"
    cl[nth_wd(y, 2, 0, 3)] = "Presidents Day"
    cl[easter(y) - timedelta(days=2)] = "Wielki Piątek"
    cl[nth_wd(y, 5, 0, -1)] = "Memorial Day"
    cl[obs(date(y, 6, 19))] = "Juneteenth"
    cl[obs(date(y, 7, 4))] = "Dzień Niepodległości"
    cl[nth_wd(y, 9, 0, 1)] = "Labor Day"
    tg = nth_wd(y, 11, 3, 4)
    cl[tg] = "Thanksgiving"
    cl[obs(date(y, 12, 25))] = "Boże Narodzenie"
    early = {tg + timedelta(days=1): "Skrócona sesja (do 19:00 PL)"}
    for d in (date(y, 7, 3), date(y, 12, 24)):
        if d.weekday() < 5 and d not in cl and (d.month != 7 or date(y, 7, 4).weekday() < 5):
            early[d] = "Skrócona sesja (do 19:00 PL)"
    return cl, early


def specials(y):
    out = {}
    add = lambda d, t: out.setdefault(d, []).append(t)
    cl, early = nyse(y)
    for d, v in cl.items():
        add(d, "Giełda zamknięta: " + v)
    for d, v in early.items():
        add(d, v)
    for m in range(1, 13):
        d = date(y, m, 15)
        d += timedelta(days=(4 - d.weekday()) % 7)
        if d in cl:
            d -= timedelta(days=1)
        if m % 3 == 0:
            add(d, "Triple witching: wygaśnięcie kontraktów i opcji (NQ, indeksy, akcje)")
            if m == 12:
                add(d, "Rekonstrukcja Nasdaq-100 (zwykle w grudniu)")
            add(d - timedelta(days=8), "Rollover NQ (zwykle)")
        else:
            add(d, "OpEx miesięczny")
    for m in (3, 6, 9, 12):
        d, n = date(y, m, 31 if m in (3, 12) else 30), 0
        while n < 2:
            if d.weekday() < 5 and d not in cl:
                add(d, "Koniec kwartału (rebalansing portfeli)")
                n += 1
            d -= timedelta(days=1)
    return out


def sp(d):
    SP.setdefault(d.year, specials(d.year))
    return SP[d.year].get(d, [])


DESC = {
    "Triple witching": "Wygasają kontrakty i opcje na indeksy oraz akcje. Zwykle większy wolumen i zmienność, szczególnie w ostatniej godzinie sesji USA. Ruchy bywają techniczne i niezwiązane z newsami.",
    "Rekonstrukcja": "Coroczna zmiana składu Nasdaq-100. Fundusze indeksowe przestawiają portfele, co może dać duży wolumen przy zamknięciu sesji.",
    "OpEx": "Wygasają miesięczne opcje. Cena bywa przyciągana do okrągłych poziomów (tzw. pinning) lub gwałtownie od nich odskakuje.",
    "Rollover": "Okres zmiany kontraktu NQ na kolejny termin. Mogą być różnice cen i płynności między kontraktami, więc sprawdź, który handlujesz.",
    "Skrócona": "Giełda zamyka się wcześniej. Płytsza płynność i możliwe nietypowe ruchy.",
    "Giełda zamknięta": "Brak sesji cash w USA. Futures mogą mieć skrócone godziny i niską płynność.",
    "Koniec kwartału": "Rebalansing portfeli i window dressing mogą powodować nietypowe ruchy, zwłaszcza pod koniec sesji.",
    "Tydzień NFP": "Tydzień z raportem o zatrudnieniu. Rynek często pozycjonuje się przed publikacją, a sam odczyt bywa najsilniejszym impulsem tygodnia. Uważaj na szerokie spready o 14:30.",
    "Tydzień FOMC": "Tydzień z decyzją Fed. Przed komunikatem rynek bywa ostrożny, a po decyzji i konferencji (20:30) częste są gwałtowne zwroty.",
    "Tydzień triple witching": "Tydzień wygasania kontraktów i opcji. Rosnąca zmienność i płynność przesuwają się w kierunku piątku.",
}


def short_sp(t):
    t = re.sub(r"\s*\(.*?\)", "", t)
    if t.startswith("Giełda zamknięta: "):
        return "Zamknięte: " + t.split(": ", 1)[1]
    return t.split(":")[0].replace("Rekonstrukcja Nasdaq-100", "Rekonstrukcja NDX").strip()


def desc_for(text):
    return next((v for k, v in DESC.items() if text.startswith(k) or k in text), "")


def nfp_dates(rows):
    ds = set()
    for r in rows:
        if r["name"] == "NFP":
            ds.update(dt.date() for dt in r.get("all", []))
            if r.get("last"):
                ds.add(r["last"].date())
    if not ds:
        for y in range(date.today().year - 1, date.today().year + 2):
            for m in range(1, 13):
                d = date(y, m, 1)
                ds.add(d + timedelta(days=(4 - d.weekday()) % 7))
    return ds


def week_flags(d, rows):
    mon = d - timedelta(days=d.weekday())
    days = [mon + timedelta(days=i) for i in range(7)]
    out = []
    if any(x in nfp_dates(rows) for x in days):
        out.append("Tydzień NFP")
    if any(x.isoformat() in FOMC for x in days):
        out.append("Tydzień FOMC")
    if any(t.startswith("Triple witching") for x in days for t in sp(x)):
        out.append("Tydzień triple witching")
    return [(lab, DESC[lab]) for lab in out]


def build_notices(rows):
    today = datetime.now(WAW).date()
    lines = []
    for k, lab in ((0, "Dziś"), (1, "Jutro")):
        for t in sp(today + timedelta(days=k)):
            lines.append(f"<div><b>{lab}: {html.escape(t)}</b><br><small>{html.escape(desc_for(t))}</small></div>")
    for k, lab in ((0, "Ten tydzień"), (7, "Przyszły tydzień")):
        for t, dsc in week_flags(today + timedelta(days=k), rows):
            lines.append(f"<div><b>{lab}: {t.replace('Tydzień ', '', 1)}</b><br><small>{html.escape(dsc)}</small></div>")
    return ("<div class='warnb notice' style='margin:12px 0 0'><b>⚠ Nietypowe dni na rynku</b>" + "".join(lines) + "</div>") if lines else ""


def dpl(d):
    return f"{DNI[d.weekday()]} {d.strftime('%d.%m')}"


def shorten(names, n=3):
    return ", ".join(names[:n]) + (f" +{len(names) - n}" if len(names) > n else "")


def val(x, unit):
    num = f"{x:,.2f}".replace(",", " ")
    return f"<span class='v'>{num}</span> <span class='u'>{html.escape(unit)}</span>"


def build_calendar(rows):
    groups = {}
    for r in rows:
        for dt in r.get("all", []):
            groups.setdefault((dt.date(), dt.strftime("%H:%M"), "n"), []).append(r["name"])
    for s in FOMC:
        dt = datetime.combine(date.fromisoformat(s), dtime(14, 0), NY).astimezone(WAW)
        groups.setdefault((dt.date(), dt.strftime("%H:%M"), "f"), []).append("FOMC (decyzja)")
    for dt, n in LAST.get("earn", []):
        groups.setdefault((dt.date(), dt.strftime("%H:%M"), "e"), []).append(n)
    for dt, n in custom_events():
        groups.setdefault((dt.date(), dt.strftime("%H:%M"), "n"), []).append(n)
    ev = {}
    for (d, t, k), names in sorted(groups.items(), key=lambda x: (x[0][0], x[0][1])):
        kk = "h" if k == "n" and any(x in HIGH for x in names) else k
        ev.setdefault(d, []).append((t, shorten(names, 2), ", ".join(names), kk))
    today = datetime.now(WAW).date()
    out = []
    for k in range(2):
        mm = today.month + k
        yy, mm = today.year + (mm - 1) // 12, (mm - 1) % 12 + 1
        cells = "".join(f"<div class='dh'>{d}</div>" for d in ("Pn", "Wt", "Śr", "Cz", "Pt", "So", "Nd"))
        for d in calendar.Calendar(0).itermonthdates(yy, mm):
            if d.month != mm:
                cells += "<div class='d o'></div>"
                continue
            items = "".join(f"<div class='ev {kk}' title='{html.escape(full)}'><b>{t}</b> {html.escape(n)}</div>"
                            for t, n, full, kk in ev.get(d, []))
            items += "".join(f"<div class='ev x' title='{html.escape(t + '. ' + desc_for(t), quote=True)}'>{html.escape(short_sp(t))}</div>" for t in sp(d))
            if d.weekday() == 0:
                items += "".join(f"<div class='ev x w' title='{html.escape(dsc, quote=True)}'>{lab}</div>" for lab, dsc in week_flags(d, rows))
            cls = "d" + (" t" if d == today else "") + (" wk" if d.weekday() >= 5 else "") + (" has" if items else "")
            cells += f"<div class='{cls}' data-l='{dpl(d)}'><span class='num'>{d.day}</span>{items}</div>"
        out.append(f"<div class='card sec sx'><h2>Kalendarz: {MONTHS[mm]} {yy} (czas PL)</h2>"
                   f"<div class='w'><div class='cal'>{cells}</div></div></div>")
    return "".join(out)


def spark(vals, w=116, h=30):
    if len(vals) < 2:
        return ""
    lo, hi = min(vals), max(vals)
    rng = (hi - lo) or 1
    pts = [f"{i * (w - 6) / (len(vals) - 1) + 3:.1f},{h - 4 - (v - lo) / rng * (h - 8):.1f}" for i, v in enumerate(vals)]
    lx, ly = pts[-1].split(",")
    return (f"<svg width='{w}' height='{h}' viewBox='0 0 {w} {h}'><title>min {lo:.2f} / max {hi:.2f}</title>"
            f"<polyline points='{' '.join(pts)}' pathLength='1' fill='none' stroke='#8a93a3' stroke-width='1.5' stroke-linejoin='round' stroke-linecap='round'/>"
            f"<circle cx='{lx}' cy='{ly}' r='2.8' fill='#2563eb'/></svg>")


def pills(r):
    if r["sig"] == "none":
        return "<span class='pill'>informacyjnie</span>"
    if r["sig"] == "flat":
        return "<span class='pill'>bez zmiany</span>"
    a, _, cls = arrows(r["sig"])
    out = (f"<span class='pill {cls}' data-as='nq'>NQ {a}</span><span class='pill {cls}' data-as='au'>Au {a}</span>"
           f"<span class='pill {cls}' data-as='ag' title='Srebro zwykle porusza się jak złoto (zwykle mocniej)'>Ag {a}</span>")
    typ = ITYPE.get(r["name"])
    if typ:
        for k, lab, tip in (("cl", "WTI", "Ropa: wpływ danych USA jest słabszy i niejednoznaczny"),
                            ("ng", "NG", "Gaz ziemny: zwykle brak stałego związku z danymi makro USA")):
            ar, c = impact_eff(k, typ, r["sig"] == "hawk")
            out += f"<span class='pill {c}' data-as='{k}' title='{tip}'>{lab} {ar}</span>"
    return out + f"<small>vs {r['basis']}</small>"


def build_recent(rows):
    now = datetime.now(WAW)
    items = sorted((r for r in rows if r.get("last") and now - r["last"] <= timedelta(days=14)),
                   key=lambda r: r["last"], reverse=True)[:8]
    if not items:
        return "<div class='card'><h2>Ostatnie wydarzenia (14 dni)</h2><small>Brak publikacji w tym okresie.</small></div>"
    lines = "".join(
        f"<div class='it rc3'><div><b>{html.escape(r['name'])}</b><br><small>{dpl(r['last'])} {r['last'].strftime('%H:%M')} · było {fmt(r['prev'], r['unit'])}</small></div>"
        f"<div>{val(r['now'], r['unit'])}</div><div class='sg'>{pills(r)}</div></div>" for r in items)
    return (f"<div class='card'><h2>Ostatnie wydarzenia (14 dni)</h2>{lines}"
            "<small>Dane z FRED mogą pojawiać się z opóźnieniem po publikacji.</small></div>")


def custom_events():
    out = []
    for e in CFG.get("custom_events", []):
        try:
            out.append((datetime.combine(date.fromisoformat(e["date"]), dtime.fromisoformat(e.get("time", "00:00")), WAW), e["name"]))
        except Exception:
            pass
    return out


def build_tv():
    if not CFG.get("tv_widgets", True):
        return ""
    tv, q = CFG.get("tv", {}), lambda k, d: html.escape(str(tv.get(k, d)), quote=True)
    return (f'<div id="tv" data-nq="{q("nq", "OANDA:NAS100USD")}" data-gold="{q("gold", "OANDA:XAUUSD")}" data-int="{q("interval", "5")}" '
            f'data-silver="{q("silver", "OANDA:XAGUSD")}" data-oil="{q("oil", "TVC:USOIL")}" data-gas="{q("gas", "OANDA:NATGASUSD")}">'
            '<div class="cols sec tvrow"><div class="card tvbox" id="tv-nq" data-as="nq"></div><div class="card tvbox" id="tv-au" data-as="au"></div></div>'
            '<div class="card sec tvx" data-as="ag cl ng"><div class="tvt" id="tvt"><button data-s="silver" data-as="ag">Srebro</button><button data-s="oil" data-as="cl">Ropa WTI</button>'
            '<button data-s="gas" data-as="ng">Gaz ziemny</button></div><div class="tvbox2" id="tv-x"></div></div>'
            '<div class="cols sec xc"><div class="card tvbox tvh" id="tv-ev"></div><div class="card tvbox tvh" id="tv-hm"></div></div>'
            '<small>Wykresy, kalendarz z konsensusem i mapa sektorów to widżety TradingView (dane mogą być opóźnione, a instrumenty CFD '
            'mogą różnić się od kontraktów futures).</small></div>')


def fnum(v, d=1):
    return "–" if v is None else f"{v:,.{d}f}".replace(",", " ")


LVN = {"yh": "Poprzedni high", "yl": "Poprzedni low", "yc": "Poprzedni close", "p": "Pivot", "r1": "R1", "r2": "R2",
       "s1": "S1", "s2": "S2", "oh": "Nocny high", "ol": "Nocny low", "wh": "Tydzień high", "wl": "Tydzień low"}


def ladder(sym, lab, sid, iv):
    d = DEC.get(sym, 1)
    lv, pr, v = LEV.get(sym, {}), PXV.get(sym, (0, None))[1], iv.get(sid)
    items = [(lv[k], LVN[k]) for k in LVN if lv.get(k) is not None]
    head = ""
    if pr:
        items.append((pr, "▶ CENA"))
        if v:
            e = pr * v / 100 / 252 ** 0.5
            head += f"<div><small>Oczekiwany ruch (IV): ±{fnum(e, d)} (±{v / 252 ** 0.5:.2f}%), zakres {fnum(pr - e, d)} – {fnum(pr + e, d)}</small></div>"
    if lv.get("atr"):
        head += f"<div><small>ATR(14): {fnum(lv['atr'], d)}</small></div>"
    items.sort(key=lambda x: -x[0])
    pi = next((i for i, x in enumerate(items) if x[1] == "▶ CENA"), None)
    body = ""
    for i, (val_, name) in enumerate(items):
        cls = "lv-p" if name == "▶ CENA" else "lv-r" if pi is not None and i == pi - 1 else "lv-s" if pi is not None and i == pi + 1 else ""
        dist = "" if name == "▶ CENA" or not pr else f" <small>({val_ - pr:+,.{max(d - 1, 0) if d > 1 else 0}f})</small>".replace(",", " ")
        tag = " <small>najbliższy opór</small>" if cls == "lv-r" else " <small>najbliższe wsparcie</small>" if cls == "lv-s" else ""
        body += f"<div class='lv {cls}'><span>{name}{tag}</span><span>{fnum(val_, d)}{dist}</span></div>"
    return f"<div data-as='{AK.get(sym, '')}'><h2>{lab}</h2>{head}<div style='margin-top:8px'>{body}</div></div>"


def build_levels(rows):
    if not LEV:
        return "<div class='card'><h2>Poziomy dnia</h2><small>Wymaga yfinance (pip install yfinance) i dostępu do danych.</small></div>"
    iv = {r["sid"]: r["now"] for r in rows}
    return ("<div class='card'><h2>Poziomy dnia (kontrakty futures)</h2><div class='lad'>"
            f"{ladder('NQ=F', 'NQ', 'VXNCLS', iv)}{ladder('GC=F', 'Złoto', 'GVZCLS', iv)}{ladder('SI=F', 'Srebro', None, iv)}{ladder('CL=F', 'Ropa WTI', 'OVXCLS', iv)}{ladder('NG=F', 'Gaz ziemny', None, iv)}</div>"
            "<details style='margin-top:12px'><summary>Jak czytać te poziomy</summary><ul class='hl'>"
            "<li><b>Poprzedni high / low / close:</b> granice wczorajszej sesji. Zamknięcie jest najważniejsze, a wyjście poza high lub low często zaczyna ruch kierunkowy.</li>"
            "<li><b>Pivot, R1, R2, S1, S2:</b> klasyczne poziomy liczone z wczoraj. Powyżej pivotu przewagę mają kupujący, poniżej sprzedający. R to potencjalne opory, S to wsparcia.</li>"
            "<li><b>Nocny high / low:</b> zakres od 22:00 do 15:30 PL. Wybicie po otwarciu USA bywa wskazówką kierunku dnia.</li>"
            "<li><b>Tydzień high / low:</b> mocniejsze poziomy niż dzienne, rynek reaguje przy nich silniej.</li>"
            "<li><b>Oczekiwany ruch i ATR:</b> ile rynek wycenia (IV) i ile faktycznie przechodzi średnio dziennie. Służą do doboru stopów i celów.</li>"
            "</ul></details>"
            f"<small>Dane z yfinance (opóźnione), poziomy pobrano {LEVT['t'].strftime('%H:%M') if LEVT['t'] else '–'}. Zielone pole to najbliższe wsparcie pod ceną, czerwone to najbliższy opór nad ceną. "
            "Poziomy to punkty odniesienia, nie sygnały wejścia.</small></div>")


def build_fmp():
    if not CFG.get("fmp_api_key"):
        return ""
    if not FMPC["ev"]:
        return f"<div class='card sec xc'><h2>Konsensus (FMP)</h2><small>{html.escape(FMPC['err'] or 'Ładowanie danych...')}</small></div>"
    f = lambda v: "–" if v is None else html.escape(str(v))
    rows = "".join(f"<tr><td>{dpl(dt)} {dt.strftime('%H:%M')}</td><td>{html.escape(ev)}</td><td>{imp}</td><td>{f(est)}</td>"
                   f"<td>{f(prev)}</td><td>{f(act)}</td></tr>" for dt, ev, imp, est, prev, act in FMPC["ev"])
    rows = labelize(rows, ["Czas (PL)", "Wydarzenie", "Waga", "Konsensus", "Poprzedni", "Faktyczny"])
    return ("<div class='card sec xc'><h2>Konsensus i kalendarz USA (FMP)</h2><div class='w'><table class='tbl rs'><tr><th>Czas (PL)</th>"
            f"<th>Wydarzenie</th><th>Waga</th><th>Konsensus</th><th>Poprzedni</th><th>Faktyczny</th></tr>{rows}</table></div>"
            "<small>Dane z Financial Modeling Prep, czas przeliczony z UTC (sprawdź przy pierwszym użyciu). Jednostki podaje źródło.</small></div>")


def build_agenda(rows):
    ev = upcoming(rows)[:8]
    if not ev:
        return "<div class='card'><h2>Najbliższe wydarzenia</h2><small>Brak danych o kolejnych publikacjach.</small></div>"
    lines = "".join(
        f"<div class='it ag'><span class='dot{' hi' if any(x in HIGH for x in n) else ''}'></span>"
        f"<div><b>{html.escape(shorten(n, 4))}</b> <small>{dpl(dt)}</small></div><div class='tm'>{dt.strftime('%H:%M')}</div></div>"
        for dt, n in ev)
    return (f"<div class='card'><h2>Najbliższe wydarzenia (czas PL)</h2>{lines}"
            "<small><span class='dot hi' style='display:inline-block'></span> duży wpływ &nbsp; "
            "<span class='dot' style='display:inline-block'></span> średni wpływ</small></div>")



ITYPE = {"CPI": "infl", "Core CPI": "infl", "PPI": "infl", "Core PCE": "infl", "NFP": "growth", "JOLTS": "growth",
         "Sprzedaż detal.": "growth", "PKB (ann.)": "growth", "Stopa bezrobocia": "growth", "Wnioski o zasiłek": "growth"}
AASSETS = [("nq", "NQ100"), ("au", "Złoto"), ("ag", "Srebro"), ("cl", "Ropa WTI"), ("ng", "Gaz ziemny")]
ANOTE = {
    "nq": ("silna", "Jastrzębi odczyt podnosi rentowności i oczekiwany poziom stóp, co obniża wyceny spółek wzrostowych (NQ ▼). Gołębi odczyt działa odwrotnie."),
    "au": ("silna", "Złoto reaguje na realne rentowności i dolar. Jastrzębi odczyt je podnosi (Au ▼), gołębi obniża (Au ▲)."),
    "ag": ("umiarkowana", "Srebro zwykle idzie za złotem, ale mocniej, bo jest też metalem przemysłowym. Przy bardzo mocnych danych o gospodarce reakcja bywa mieszana."),
    "cl": ("słaba", "Ropa zależy głównie od podaży (OPEC+, zapasy, geopolityka). Mocne dane o gospodarce lekko wspierają popyt (▲), ale silny dolar po jastrzębim odczycie działa w drugą stronę. Przy inflacji reakcja jest niejednoznaczna."),
    "ng": ("brak stałej", "Gaz ziemny zależy od pogody, zapasów i eksportu LNG. Dane makro USA nie mają stałego wpływu, więc zwykle nie ma tu sygnału (≈)."),
}


def impact_eff(asset, typ, hawk):
    """Zwraca (strzałka, klasa) dla jastrzębiego (hawk=True) lub gołębiego odczytu."""
    if asset in ("nq", "au", "ag"):
        up = not hawk
    elif asset == "cl":
        if typ != "growth":
            return "≈", "fl"
        up = hawk  # mocniejsza gospodarka (jastrzębi odczyt) = popyt
    else:
        return "≈", "fl"
    return ("▲", "up") if up else ("▼", "dn")


def build_impact(rows):
    items = [r for r in rows if not r["daily"] and r["name"] in ITYPE]
    items.sort(key=lambda r: (r["name"] not in HIGH, r["name"]))
    th = "".join(f"<th data-as='{k}'>{n}<br><small>wiarygodność: {ANOTE[k][0]}</small></th>" for k, n in AASSETS)

    def cell(k, typ, sign, active):
        a_hi, c_hi = impact_eff(k, typ, sign > 0)
        a_lo, c_lo = impact_eff(k, typ, sign < 0)
        hot = lambda is_hi: " act" if active is not None and active == is_hi else ""
        return (f"<td data-as='{k}'><div class='im'><span class='pill {c_hi}{hot(True)}'>↑ {a_hi}</span>"
                f"<span class='pill {c_lo}{hot(False)}'>↓ {a_lo}</span></div></td>")

    body = ""
    for r in items:
        sign = r["ind"][3] or 1
        typ = ITYPE[r["name"]]
        active = None  # True: odczyt wyższy od prognozy/poprzedniego, False: niższy
        if r["sig"] in ("hawk", "dove"):
            active = (r["sig"] == "hawk") == (sign > 0)
        last = ("odczyt wyższy" if active else "odczyt niższy") + f" ({r['basis']})" if active is not None else "bez zmiany"
        body += (f"<tr><td><b>{html.escape(r['name'])}</b><br><small>{fmt(r['now'], r['unit'])}</small></td>"
                 f"<td><small>{last}</small></td>" + "".join(cell(k, typ, sign, active) for k, _ in AASSETS) + "</tr>")
    # FOMC
    fo = "".join(f"<td data-as='{k}'><div class='im'><span class='pill {impact_eff(k, 'infl', True)[1]}'>jastrzębi {impact_eff(k, 'infl', True)[0]}</span>"
                 f"<span class='pill {impact_eff(k, 'infl', False)[1]}'>gołębi {impact_eff(k, 'infl', False)[0]}</span></div></td>" for k, _ in AASSETS)
    body += f"<tr><td><b>FOMC (decyzja i konferencja)</b><br><small>wydarzenie</small></td><td><small>zależnie od tonu</small></td>{fo}</tr>"
    why = "".join(f"<div data-as='{k}' class='why'><b>{n}</b> <small>({ANOTE[k][0]})</small><p>{ANOTE[k][1]}</p></div>" for k, n in AASSETS)
    return ("<div class='card sec tabimp'><h2>Jak publikacje wpływają na wybrane aktywa</h2>"
            "<p class='lead'>Typowa pierwsza reakcja ceny na odczyt <b>wyższy</b> (↑) i <b>niższy</b> (↓) od prognozy lub poprzedniego odczytu. "
            "Podświetlona strzałka pokazuje scenariusz zgodny z ostatnim odczytem. Aktywa wybierzesz u góry strony.</p>"
            f"<div class='w'><table class='tbl imt'><tr><th>Wskaźnik</th><th>Ostatnio</th>{th}</tr>{body}</table></div>"
            f"<div class='whys'>{why}</div>"
            "<small>To uproszczony schemat typowej reakcji, a nie rekomendacja ani prognoza. Przy dużych niespodziankach, po zmianie "
            "nastrojów lub przy publikacjach wychodzących razem reakcja bywa odwrotna. Dla srebra, ropy i gazu związek z danymi USA jest słabszy niż dla NQ i złota.</small></div>")

TABBAR = ('<div class="tabs" id="tbs"><button data-tab="ov">Przegląd</button><button data-tab="imp">Wpływ danych na aktywa</button></div>')
ASBAR = ('<div class="assets" id="as"><span class="al">Aktywa:</span><button data-a="nq">NQ100</button><button data-a="au">Złoto</button>'
         '<button data-a="ag">Srebro</button><button data-a="cl">Ropa WTI</button><button data-a="ng">Gaz ziemny</button><span class="sp"></span>'
         '<button class="pr" data-p="au,ag">Metale</button><button class="pr" data-p="nq">Indeks</button><button class="pr" data-p="cl,ng">Energia</button>'
         '<button class="pr" data-p="nq,au,ag,cl,ng">Wszystkie</button></div>')


def render(rows, px, errors):
    now = datetime.now(WAW).strftime("%H:%M:%S")
    far = datetime.max.replace(tzinfo=WAW)
    pub = sorted((r for r in rows if not r["daily"]), key=lambda r: (r["next"] is None, r["next"] or far))
    mkt = [r for r in rows if r["daily"]]

    def row(r):
        base = (f"<div class='n'><b>{html.escape(r['name'])}</b><small>dane z {r['date']}</small></div>"
                f"<div class='vv'>{val(r['now'], r['unit'])}<small>poprz. {fmt(r['prev'], r['unit'])}</small>{extra(r)}</div>"
                f"<div class='sg'>{pills(r)}</div><div class='tr'>{spark(r['hist'])}</div>")
        if r["daily"]:
            return f"<div class='r daily' data-hi='1' data-td='0'{' data-as=' + chr(39) + SIDA[r['sid']] + chr(39) if r['sid'] in SIDA else ''}>{base}</div>"
        nxt = f"{dpl(r['next'])} {r['next'].strftime('%H:%M')}" if r["next"] else "–"
        td = int(bool(r["next"] and r["next"].date() == datetime.now(WAW).date()))
        return f"<div class='r' data-hi='{int(r['name'] in HIGH)}' data-td='{td}'>{base}<div class='fcw'>{fcin(r)}</div><div class='nt'>{nxt}</div></div>"

    pxt = PXT["t"].strftime("%H:%M:%S") if PXT["t"] else "–"
    cards = "".join(f"<div class='card kpi' data-k='{html.escape(l)}' data-as='{AKL.get(l, '')}' style='--a:{ACC.get(l, '#60a5fa')}'><div class='lb'>{html.escape(l)}</div><div class='big'>{p:,.{DECL.get(l, 1)}f}</div>"
                    f"<span class='pill {'up' if c >= 0 else 'dn'}'>{c:+.2f}%</span>"
                    f"<div><small>pobrano {pxt} · dane giełdowe opóźnione do ok. 15 min</small></div></div>" for l, p, c in px)
    if not px:
        cards += ("<div class='card kpi'><div class='lb'>Ceny rynkowe</div>"
                  "<small>Zainstaluj yfinance (pip install yfinance), aby je zobaczyć.</small></div>")
    nx, wide = upcoming(rows), ""
    if nx:
        dt, names = nx[0]
        risk = any(x in HIGH for d2, n in nx if d2.date() == datetime.now(WAW).date() for x in n)
        badge = " <span class='pill dn'>dzień wysokiego ryzyka</span>" if risk else ""
        wide = (f"<div class='card kpi wide'><div class='lb'>Najbliższa publikacja{badge}</div>"
                  f"<div class='big' id='nx' data-ts='{int(dt.timestamp())}'></div>"
                  f"<div><b>{html.escape(shorten(names, 4))}</b> <small>{dpl(dt)} {dt.strftime('%H:%M')} (czas PL)</small></div>{reaction_note(names)}</div>")
    err = "".join(f"<div class='err'>{html.escape(e)}</div>" for e in errors)
    nw = CFG.get("news_window", {})
    nev = [{"t": int(dt.timestamp()), "n": shorten(n, 4), "a": 30 if "FOMC (decyzja)" in n else nw.get("after", 3)}
           for dt, n in upcoming(rows, back=40) if any(x in HIGH for x in n)]
    chk = " · ".join(html.escape(x) for x in CFG.get("news_checklist", []))
    nowt = datetime.now(WAW)
    miss = [r["name"] for r in pub if r["name"] in HIGH and r["next"] and (r["next"] - nowt).total_seconds() < 172800 and r["fc"] is None]
    warn = (f"<div class='warnb'>⚠ Brak konsensusu dla: {html.escape(', '.join(miss))}. Bez niego sygnał liczony jest względem poprzedniego "
            "odczytu. Wpisz prognozę z kalendarza TradingView (niżej na stronie).</div>") if miss else ""
    ref = CFG.get("page_refresh_sec") or (300 if os.getenv("GITHUB_ACTIONS") else 30)
    js = JS.replace("__PORT__", str(CFG.get("port", 8765)))
    nev_attr = html.escape(json.dumps(nev), quote=True)
    lead, nb = CFG.get("sound_lead_sec", 60), nw.get("before", 5)
    page = f"""<!DOCTYPE html><html lang="pl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Makro USA → NQ100, złoto i surowce</title><link rel="preconnect" href="https://fonts.googleapis.com"><link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap"><script>try{{const t=localStorage.getItem('th');if(t)document.documentElement.dataset.theme=t}}catch(e){{}}</script><style>{CSS}</style></head><body><div id="nw" hidden><div class="nt1"></div><div class="nl">{chk}</div></div><main>
<div class="dyn" id="d1" data-ne='{nev_attr}' data-lead='{lead}' data-nb='{nb}' data-ref='{ref}'>
<header><div><h1>Makro USA <span class="ar">→</span> NQ100, złoto i surowce</h1><small>Dane: FRED · yfinance · godziny w czasie polskim</small></div><div style="text-align:right"><div class="seg"><button data-m="">Wszystko</button><button data-m="f-hi">Tylko ważne</button><button data-m="f-today">Dziś</button><button data-m="f-compact">Kompakt</button><button id="snb">Dźwięk: wył.</button><button id="thb">Motyw: auto</button></div><small><span class='live'></span>Aktualizacja: {now}</small></div></header>
{TABBAR}{ASBAR}
<div class="kpis">{cards}</div>{"<div class=sec>" + wide + "</div>" if wide else ""}{build_impact(rows)}{err}
{build_src()}
{build_notices(rows)}
<div class="card sec"><h2>Sesje i przerwa CME (odliczanie)</h2><div class="ses" id="ses"></div></div>
<div class="cols sec xc">{build_agenda(rows)}{build_recent(rows)}</div>
{"<div class=sec>" + build_levels(rows) + "</div>" if CFG.get("show_levels") else ""}
{build_fmp()}
</div>
{build_tv()}
<div class="dyn" id="d2">
<div class="pair sec xc"><div class="card sec tb"><h2>Publikacje makro</h2>
{warn}
<div class="rh"><span>Wskaźnik</span><span>Odczyt</span><span>Sygnał</span><span>Trend</span><span>Konsensus (wpisz)</span><span>Następna</span></div>
{''.join(row(r) for r in pub)}
<div class="foot"><button id="sv">Zapisz prognozy</button> <small id="svm">Wpisz prognozę z kalendarza ekonomicznego (jednostki jak w „Odczyt”). Po publikacji pole czyści się samo.</small></div></div>
<div class="card sec tb sx"><h2>Rynek na bieżąco (dane dzienne, opóźnienie ok. 1 dnia)</h2>
<div class="rh daily"><span>Wskaźnik</span><span>Wartość</span><span>Sygnał</span><span>Trend</span></div>
{''.join(row(r) for r in mkt)}</div></div>
{build_stats()}<div class="cals sec xc">{build_calendar(rows)}</div>
</div>
<p class="sec"><small>NQ ▲/▼ i Au ▲/▼ to typowa reakcja na odczyt względem prognozy lub poprzedniego odczytu. To uproszczony schemat, nie rekomendacja.</small></p>
</main><script>{js}</script></body></html>"""
    with open(OUT_PATH, "w", encoding="utf-8") as f:
        f.write(page)


def save(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)


def get_state():
    st = load(STATE_PATH, {})
    for k, v in (("seen", {}), ("alerted", []), ("sched", {}), ("pending", []), ("fp", {}), ("rev", {})):
        st.setdefault(k, v)
    return st


def forecasts(cfg):
    f = dict(cfg.get("forecasts", {}))
    f.update(load(FC_PATH, {}))
    return f


def clear_forecast(sid):
    f = load(FC_PATH, {})
    if f.pop(sid, None) is not None:
        save(FC_PATH, f)


def extra(r):
    b = []
    if r.get("yoy") is not None:
        b.append(f"r/r {r['yoy']:.2f}% (poprz. {r['yoyp']:.2f}%)")
    if r.get("rev") is not None and abs(r["rev"]) >= 0.005:
        b.append(f"rewizja poprz.: {r['rev']:+.2f} {html.escape(r['unit'])}")
    return "".join(f"<small>{x}</small>" for x in b)


def fcin(r):
    if r["daily"]:
        return ""
    v = "" if r["fc"] is None else r["fc"]
    return f"<input class='fc' data-sid='{r['sid']}' value='{v}' placeholder='{html.escape(r['unit'])}' inputmode='decimal'>"


def reapply(cfg):
    fcs = forecasts(cfg)
    for r in LAST["rows"]:
        r["fc"] = fcs.get(r["sid"])
        r["sig"], r["basis"], _ = signal(r["ind"], r["now"], r["prev"], r["fc"])
    render(LAST["rows"], LAST["px"], LAST["errors"])


# ---------- dziennik reakcji rynku ----------
def intraday():
    import yfinance as yf
    return {sym: yf.Ticker(sym).history(period="5d", interval="1m")["Close"].dropna() for sym in PRICES}


def price_at(series, t):
    s2 = series[series.index <= t - timedelta(minutes=1)]  # świeca z minuty t-1 zamyka się o czasie t
    if len(s2) == 0 or (t - s2.index[-1]).total_seconds() > 360:
        return None
    return float(s2.iloc[-1])


JCOLS = ["data", "wskaznik", "odczyt", "poprzedni", "prognoza", "sygnal", "odchylenie",
         "NQ_cena", "NQ_5m", "NQ_15m", "NQ_60m", "ZLOTO_cena", "ZLOTO_5m", "ZLOTO_15m", "ZLOTO_60m"]


def write_journal(e):
    row = {"data": e["rdt"][:16].replace("T", " "), "wskaznik": e["name"], "odczyt": round(e["now"], 3),
           "poprzedni": round(e["prev"], 3), "prognoza": "" if e["fc"] is None else e["fc"],
           "sygnal": e["sig"], "odchylenie": round(e["d"], 3)}
    for sym, lab in (("NQ=F", "NQ"), ("GC=F", "ZLOTO")):
        p0 = (e["p"].get("0") or {}).get(sym)
        row[lab + "_cena"] = round(p0, 2) if p0 else ""
        for o in OFFS[1:]:
            p = (e["p"].get(str(o)) or {}).get(sym)
            row[f"{lab}_{o}m"] = round((p / p0 - 1) * 100, 3) if p0 and p else ""
    new = not os.path.exists(JOURNAL_PATH)
    with open(JOURNAL_PATH, "a", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, JCOLS)
        if new:
            w.writeheader()
        w.writerow(row)


def update_journal(state):
    now = datetime.now(WAW)
    pend = state["pending"]
    due = lambda e, o: str(o) not in e["p"] and now >= datetime.fromisoformat(e["rdt"]) + timedelta(minutes=o + 1)
    need = [e for e in pend if any(due(e, o) for o in OFFS)]
    if need:
        try:
            data = intraday()
            for e in need:
                r = datetime.fromisoformat(e["rdt"])
                for o in OFFS:
                    if due(e, o):
                        t = r + timedelta(minutes=o)
                        e["p"][str(o)] = {sym: price_at(data[sym], t) for sym in PRICES}
        except Exception as ex:
            print("Dziennik (brak danych intraday, czy zainstalowano yfinance?):", ex)
    done = [e for e in pend if len(e["p"]) == len(OFFS) or now - datetime.fromisoformat(e["rdt"]) > timedelta(days=2)]
    for e in done:
        if e["p"]:
            write_journal(e)
    state["pending"] = [e for e in pend if e not in done]


def read_journal():
    try:
        with open(JOURNAL_PATH, encoding="utf-8-sig") as f:
            return list(csv.DictReader(f))
    except Exception:
        return []


def avgk(rs, k):
    v = [float(x[k]) for x in rs if x.get(k)]
    return f"{sum(v) / len(v):+.2f}%" if v else "–"


def hit(rs, k, sg):
    v = [float(x[k]) for x in rs if x.get(k) and float(x[k]) != 0]
    if sg not in ("hawk", "dove") or not v:
        return "–"
    ok = sum(1 for x in v if (x < 0) == (sg == "hawk"))
    return f"{ok / len(v) * 100:.0f}% ({ok}/{len(v)})"


def reaction_note(names):
    jr = read_journal()
    for n in names:
        rs = [r for r in jr if r["wskaznik"] == n]
        parts = []
        for sg, lab in (("hawk", "jastrzębim"), ("dove", "gołębim")):
            x = [r for r in rs if r["sygnal"] == sg]
            if x:
                parts.append(f"po {lab}: NQ {avgk(x, 'NQ_15m')}, złoto {avgk(x, 'ZLOTO_15m')} (n={len(x)})")
        if parts:
            return f"<div><small>{html.escape(n)} w Twoim dzienniku (15 min): {'; '.join(parts)}</small></div>"
    return ""


def evening(cfg, state):
    now = datetime.now(WAW)
    today = now.date().isoformat()
    h, m = (int(x) for x in cfg["evening_time"].split(":"))
    if (not cfg.get("evening_summary", True) or state.get("evening") == today or now.time() < dtime(h, m)
            or now.weekday() > 4 or not LAST["rows"]):
        return
    state["evening"] = today
    done = [r for r in LAST["rows"] if r.get("last") and r["last"].date() == now.date()]
    if not done:
        return
    lab = {"hawk": "jastrzębio", "dove": "gołębio", "flat": "bez zmiany"}
    lines = [f"🌙 Podsumowanie dnia {dpl(now)}"]
    lines += [f"• {r['name']}: {fmt(r['now'], r['unit'])} (poprz. {fmt(r['prev'], r['unit'])}), {lab.get(r['sig'], '')}" for r in done]
    for x in (x for x in read_journal() if x["data"].startswith(today)):
        lines.append(f"  reakcja {x['wskaznik']} (15/60 min): NQ {x['NQ_15m'] or '–'}% / {x['NQ_60m'] or '–'}%, "
                     f"złoto {x['ZLOTO_15m'] or '–'}% / {x['ZLOTO_60m'] or '–'}%")
    lines += [f"{l}: {p:,.1f} ({c:+.2f}%)" for l, p, c in LAST["px"]]
    notify(cfg, "\n".join(lines), "Makro USA – podsumowanie dnia")


def build_stats():
    rows = read_journal()
    if not rows:
        return ("<div class='card sec sx'><h2>Dziennik reakcji rynku</h2><small>Na razie pusty. Wpisy pojawią się po pierwszych "
                "publikacjach, gdy program będzie włączony (wymaga yfinance). Plik: journal.csv</small></div>")
    g = {}
    for r in rows:
        g.setdefault((r["wskaznik"], r["sygnal"]), []).append(r)

    def avg(rs, k):
        v = [float(x[k]) for x in rs if x.get(k)]
        return f"{sum(v) / len(v):+.2f}%" if v else "–"
    lab = {"hawk": "jastrzębi ▼", "dove": "gołębi ▲", "flat": "neutralny"}
    body = "".join(f"<tr><td>{html.escape(n)}</td><td>{lab.get(sg, sg)}</td><td>{len(rs)}</td><td>{avg(rs, 'NQ_15m')}</td>"
                   f"<td>{avg(rs, 'NQ_60m')}</td><td>{avg(rs, 'ZLOTO_15m')}</td><td>{avg(rs, 'ZLOTO_60m')}</td><td>{hit(rs, 'NQ_15m', sg)}</td><td>{hit(rs, 'ZLOTO_15m', sg)}</td></tr>"
                   for (n, sg), rs in sorted(g.items()))
    notes = load(NOTES_PATH, {})
    last = "".join(
        f"<tr><td>{r['data']}</td><td>{html.escape(r['wskaznik'])}</td><td>{lab.get(r['sygnal'], '')}</td>"
        f"<td>{r['NQ_15m'] or '–'}%</td><td>{r['ZLOTO_15m'] or '–'}%</td>"
        f"<td><input class='nt-in' data-k='{html.escape(r['data'] + '|' + r['wskaznik'], quote=True)}' "
        f"value='{html.escape(notes.get(r['data'] + '|' + r['wskaznik'], ''), quote=True)}' placeholder='notatka'></td></tr>"
        for r in rows[-10:][::-1])
    body = labelize(body, ["Wskaźnik", "Odczyt", "Ile razy", "NQ po 15 min", "NQ po 60 min", "Złoto po 15 min", "Złoto po 60 min",
                           "Trafność NQ 15 min", "Trafność Au 15 min"])
    last = labelize(last, ["Data", "Wskaźnik", "Odczyt", "NQ 15 min", "Złoto 15 min", "Notatka"])
    return (f"<div class='card sec sx'><h2>Dziennik reakcji rynku ({len(rows)} publikacji)</h2><div class='w'><table class='tbl rs'><tr><th>Wskaźnik</th><th>Odczyt</th>"
            f"<th>Ile razy</th><th>NQ po 15 min</th><th>NQ po 60 min</th><th>Złoto po 15 min</th><th>Złoto po 60 min</th><th>Trafność NQ 15 min</th><th>Trafność Au 15 min</th></tr>{body}</table></div>"
            "<small>Trafność = jak często kierunek ▲/▼ zgodził się z ruchem ceny. Mała próba = słaba wiarygodność.</small>"
            f"<h2 style='margin-top:16px'>Ostatnie wpisy i notatki</h2><div class='w'><table class='tbl rs'><tr><th>Data</th><th>Wskaźnik</th><th>Odczyt</th>"
            f"<th>NQ 15 min</th><th>Złoto 15 min</th><th>Notatka</th></tr>{last}</table></div>"
            "<p><button id='svn'>Zapisz notatki</button></p></div>")


# ---------- plan dnia ----------
def morning(cfg, ev, state):
    now = datetime.now(WAW)
    today = now.date().isoformat()
    h, m = (int(x) for x in cfg["morning_time"].split(":"))
    if not cfg.get("morning_briefing", True) or state.get("briefing") == today or now.time() < dtime(h, m):
        return
    state["briefing"] = today
    items = [(dt, n) for dt, n in ev if dt.date() == now.date()]
    spt = sp(now.date()) + [lab for lab, _ in week_flags(now.date(), LAST["rows"])]
    if not items and not spt:
        return
    hi = lambda n: any(x in HIGH for x in n)
    lines = [f"📅 Dziś {dpl(now)}: " + ("DZIEŃ WYSOKIEGO RYZYKA 🔴" if any(hi(n) for _, n in items) else "umiarkowany dzień 🟡" if items else "brak publikacji")]
    lines += [f"{dt.strftime('%H:%M')}  {', '.join(n)} {'🔴' if hi(n) else '🟡'}" for dt, n in items]
    lines += [f"⚠️ {t}" for t in spt]
    lines.append("Uważaj na wejścia tuż przed publikacjami.")
    notify(cfg, "\n".join(lines), "Makro USA – plan dnia")


# ---------- serwer lokalny (formularz prognoz) ----------
class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _local(self):
        return self.headers.get("Host", "").split(":")[0] in ("127.0.0.1", "localhost")

    def do_GET(self):
        if not self._local():
            return self.send_error(403)
        try:
            with open(OUT_PATH, "rb") as f:
                data = f.read()
        except Exception:
            data = "<meta charset=utf-8><meta http-equiv=refresh content=5><body style='font-family:sans-serif'>Trwa pobieranie danych. Strona odświeży się sama za chwilę...".encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        try:
            if not self._local() or self.path not in ("/save", "/note"):
                return self.send_error(403)
            d = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            if self.path == "/note":
                nt = load(NOTES_PATH, {})
                for k, v in d.items():
                    v = str(v).strip()[:300]
                    if v:
                        nt[str(k)[:80]] = v
                    else:
                        nt.pop(k, None)
                save(NOTES_PATH, dict(list(nt.items())[-500:]))
                reapply(CFG)
                self.send_response(200)
                self.end_headers()
                return
            ok = {i[1] for i in IND if not i[8]}
            fc = load(FC_PATH, {})
            for k, v in d.items():
                v = str(v).strip().replace(",", ".")
                if k in ok:
                    if v == "":
                        fc.pop(k, None)
                    else:
                        fc[k] = float(v)
            save(FC_PATH, fc)
            reapply(CFG)
            self.send_response(200)
            self.end_headers()
        except Exception:
            self.send_error(400)


def start_server(cfg):
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", int(cfg["port"])), Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        print(f"Dashboard z formularzem prognoz: http://localhost:{cfg['port']}")
    except OSError as e:
        print("Nie udało się uruchomić serwera (port zajęty?):", e)


def cycle(cfg):
    state = get_state()
    first = not state["seen"]
    fcs = forecasts(cfg)
    now = datetime.now(WAW)
    rows, errors = [], []
    for ind in IND:
        name, sid = ind[0], ind[1]
        try:
            m = metric(cfg, ind)
            fc = fcs.get(sid)
            sig, basis, d = signal(ind, m["now"], m["prev"], fc)
            lst = next_release(cfg, ind)
            nxt = lst[0] if lst else None
            rows.append(dict(ind=ind, sid=sid, last=PAST.get(sid), name=name, unit=ind[5], daily=ind[8], next=nxt, all=lst,
                             sig=sig, basis=basis, fc=fc, **m))
            new = (not ind[8]) and state["seen"].get(sid) not in (None, m["date"]) and not first
            cur = state["sched"].get(sid)
            if new:
                a, _, _ = arrows(sig)
                notify(cfg, f"📊 {name}: {fmt(m['now'], ind[5])} (poprz. {fmt(m['prev'], ind[5])})\n"
                            f"vs {basis}: {'jastrzębio' if sig == 'hawk' else 'gołębio' if sig == 'dove' else 'neutralnie'} → NQ {a}, złoto {a}")
                rdt = cur if cur and datetime.fromisoformat(cur) <= now else now.isoformat()
                state["pending"].append(dict(rdt=rdt, name=name, sid=sid, now=m["now"], prev=m["prev"],
                                             fc=fc, sig=sig, d=d, p={}))
                clear_forecast(sid)
                if sid in state["fp"]:
                    state["rev"][sid] = round(m["prev"] - state["fp"][sid], 4)
            if nxt and (new or cur is None or datetime.fromisoformat(cur) > now):
                state["sched"][sid] = nxt.isoformat()
            if not ind[8]:
                if state["seen"].get(sid) != m["date"]:
                    state["fp"][sid] = m["now"]
                rows[-1]["rev"] = state["rev"].get(sid)
            state["seen"][sid] = m["date"]
        except Exception as e:
            errors.append(f"{name}: {e}")
    px = prices()
    PXT["t"] = datetime.now(WAW)
    fmp_events(cfg)
    LEV.clear()
    LEV.update(levels() if cfg.get("show_levels") else {})
    LEVT["t"] = datetime.now(WAW)
    set_src("FRED", bool(rows), (f"{len(errors)} wskaźn. z błędem" if rows and errors else errors[0] if errors else ""))
    track(cfg, state, "FRED", bool(rows))
    if HAS_YF:
        set_src("yfinance", bool(px), "" if px else "brak danych")
        track(cfg, state, "yfinance", bool(px))
    else:
        set_src("yfinance", None, "nie zainstalowano")
    if cfg.get("fmp_api_key"):
        set_src("FMP", bool(FMPC["ev"]) or None, FMPC["err"][:60])
    if "Telegram" not in SRC and cfg["telegram_token"] and cfg["telegram_chat_id"]:
        set_src("Telegram", None, "skonfigurowany")
    LAST.update(rows=rows, px=px, errors=errors, earn=earnings(cfg, state))
    ev = upcoming(rows)
    send_alerts(cfg, ev, state)
    morning(cfg, ev, state)
    evening(cfg, state)
    check_levels(cfg, rows, state)
    update_journal(state)
    render(rows, px, errors)
    save(STATE_PATH, state)
    print(datetime.now(WAW).strftime("%H:%M:%S"), f"OK: {len(rows)} wskaźników, błędów: {len(errors)}")
    for e in errors:
        print("  ", e)
    return ev


def export(cfg, years):
    """Eksport historii odczytów: historia_odczytow.csv (+ .xlsx, jeśli jest openpyxl) oraz dziennik reakcji."""
    data = {}
    for ind in IND:
        per = 260 if ind[8] else 52 if ind[1] == "ICSA" else 4 if ind[1] == "A191RL1Q225SBEA" else 12
        try:
            data[ind[0]] = (ind, series_m(cfg, ind, per * years + 2))
        except Exception as e:
            print("Pominięto", ind[0], e)
    path = os.path.join(BASE, "historia_odczytow.csv")
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["wskaznik", "series_id", "jednostka", "data", "wartosc"])
        for name, (ind, rows) in data.items():
            for d, v in reversed(rows):
                w.writerow([name, ind[1], ind[5], d, round(v, 4)])
    print("Zapisano:", path)
    try:
        from openpyxl import Workbook
    except ImportError:
        print("Brak openpyxl, zapisano tylko CSV. Dla pliku Excel: pip install openpyxl")
        return
    wb = Workbook()
    ws = wb.active
    ws.title = "Podsumowanie"
    ws.append(["Wskaźnik", "Jednostka", "Data ostatniego odczytu", "Ostatni", "Poprzedni"])
    for name, (ind, rows) in data.items():
        if len(rows) >= 2:
            ws.append([name, ind[5], date.fromisoformat(rows[0][0]), round(rows[0][1], 4), round(rows[1][1], 4)])
    for name, (ind, rows) in data.items():
        ws = wb.create_sheet(re.sub(r"[\[\]:*?/\\]", "-", name)[:31])
        ws.append(["Data (okres odniesienia)", f"Wartość ({ind[5]})"])
        for d, v in reversed(rows):
            ws.append([date.fromisoformat(d), round(v, 4)])
        ws.column_dimensions["A"].width = 24
    try:
        with open(JOURNAL_PATH, encoding="utf-8-sig") as f:
            jr = list(csv.reader(f))
        ws = wb.create_sheet("Dziennik reakcji")
        for i, row in enumerate(jr):
            ws.append(row if i == 0 else [float(x) if re.fullmatch(r"-?\d+(\.\d+)?", x) else x for x in row])
    except OSError:
        pass
    xl = os.path.join(BASE, "historia_odczytow.xlsx")
    wb.save(xl)
    print("Zapisano:", xl)


def autostart(remove=False):
    """Autostart na Windowsie przez folder Autostart (bez uprawnień administratora)."""
    if not sys.platform.startswith("win"):
        print("Ta opcja działa na Windowsie. Linux: crontab -e i dopisz: @reboot python3 " + os.path.abspath(__file__) +
              "\nMac: użyj launchd lub Automator (Elementy logowania).")
        return
    folder = os.path.join(os.environ["APPDATA"], r"Microsoft\Windows\Start Menu\Programs\Startup")
    bat = os.path.join(folder, "MakroMonitor.bat")
    if remove:
        if os.path.exists(bat):
            os.remove(bat)
        print("Usunięto autostart.")
        return
    py = sys.executable
    pyw = os.path.join(os.path.dirname(py), "pythonw.exe")
    if os.path.exists(pyw):
        py = pyw
    with open(bat, "w", encoding="utf-8") as f:
        f.write(f'@echo off\r\nchcp 65001 >nul\r\ntimeout /t 20 /nobreak >nul\r\n'
                f'start "" "{py}" "{os.path.abspath(__file__)}" --open\r\nexit\r\n')
    print("Dodano do autostartu:", bat, "\nProgram uruchomi się sam po zalogowaniu (logi: monitor.log). "
          "Aby wyłączyć: python makro_monitor.py --remove-autostart")


def main():
    global CFG
    if sys.stdout is None:  # pythonw (autostart): zapis do pliku logu
        sys.stdout = sys.stderr = open(LOG_PATH, "a", encoding="utf-8", buffering=1)
    if "--install-autostart" in sys.argv or "--remove-autostart" in sys.argv:
        return autostart(remove="--remove-autostart" in sys.argv)
    cfg = CFG = config()
    if not cfg["fred_api_key"]:
        sys.exit("Brak klucza FRED. Wpisz go w config.json (\"fred_api_key\") lub zmienną FRED_API_KEY.")
    if "--export" in sys.argv:
        i = sys.argv.index("--export") + 1
        return export(cfg, int(sys.argv[i]) if i < len(sys.argv) and sys.argv[i].isdigit() else 10)
    if "--once" in sys.argv:
        if os.getenv("GITHUB_ACTIONS") and not (cfg["telegram_token"] and cfg["telegram_chat_id"]):
            print("UWAGA: brak danych Telegrama, alerty nigdzie nie trafią.")
        return cycle(cfg)
    start_server(cfg)
    want_open = "--open" in sys.argv or cfg.get("open_browser")
    while True:
        ev = cycle(cfg)
        if want_open:
            webbrowser.open(f"http://localhost:{cfg['port']}")
            want_open = False
        lastpx = [time.time()]
        end = time.time() + max(1, cfg["interval_minutes"]) * 60
        while time.time() < end:
            time.sleep(15 if hot() else 30)
            if time.time() - lastpx[0] >= (15 if hot() else 60):
                refresh_prices(cfg)
                lastpx[0] = time.time()
            st = get_state()
            send_alerts(cfg, ev, st)
            morning(cfg, ev, st)
            evening(cfg, st)
            update_journal(st)
            save(STATE_PATH, st)


if __name__ == "__main__":
    main()
