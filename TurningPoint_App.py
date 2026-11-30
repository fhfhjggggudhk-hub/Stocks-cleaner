#!/usr/bin/env python3
"""
ক্যান্ডেল স্ক্যানার (আলাদা অ্যাপ): সাপোর্টে প্রাইস রিজেকশন (হ্যামার, ড্রাগনফ্লাই ডোজি) ও বুলিশ এনগালফিং খোঁজে।
দৈনিক ও সাপ্তাহিক চার্ট, ১-৭ দিনের সুইং ট্রেড। ব্রোকারে কিছু করে না। আর্থিক পরামর্শ নয়।
চালানো: streamlit run candle_scanner.py
"""
import datetime as dt
import io
import json
import math
import re
import time
import xml.etree.ElementTree as ET
from urllib.parse import quote

import altair as alt
import numpy as np
import pandas as pd
import requests
import streamlit as st
import streamlit.components.v1 as components
import yfinance as yf

st.set_page_config(page_title="ক্যান্ডেল স্ক্যানার", page_icon="🕯️", layout="centered")

UA = {"User-Agent": "Mozilla/5.0"}
PF = "portfolio.json"
SECTOR_INDEX = {
    "Technology": "^CNXIT", "Healthcare": "^CNXPHARMA", "Financial Services": "^NSEBANK",
    "Consumer Defensive": "^CNXFMCG", "Consumer Cyclical": "^CNXAUTO", "Basic Materials": "^CNXMETAL",
    "Energy": "^CNXENERGY", "Utilities": "^CNXENERGY", "Industrials": "^CNXINFRA",
    "Real Estate": "^CNXREALTY", "Communication Services": "^CNXMEDIA"}
NEG = r"fraud|probe|raid|penalty|default|downgrade|resign|lawsuit|sebi|ban\b|plunge|crash|scam|fine[sd]?\b|recall|loss|slump|tumble|cut"




SPK = """<div id="w" style="display:flex;flex-wrap:wrap;gap:6px"></div>
<script>
const items=__I__;let cur=-1;const w=document.getElementById('w');const btns=[];
function reset(){btns.forEach((b,i)=>b.textContent=items[i][0]);cur=-1;}
items.forEach((it,i)=>{const b=document.createElement('button');
 b.style.cssText='font-size:15px;padding:6px 12px;border:1px solid #bbb;border-radius:8px;background:#fff;color:#222';
 b.textContent=it[0];
 b.onclick=()=>{
  if(cur===i){speechSynthesis.cancel();reset();return;}
  speechSynthesis.cancel();reset();cur=i;b.textContent='⏹ থামান';
  const parts=it[1].match(/[^।.!?]+[।.!?]?/g)||[it[1]];
  const v=speechSynthesis.getVoices().find(x=>x.lang&&x.lang.toLowerCase().startsWith('bn'));
  parts.forEach((p,k)=>{const u=new SpeechSynthesisUtterance(p.trim());u.lang='bn-IN';u.rate=0.95;if(v)u.voice=v;
   if(k===parts.length-1)u.onend=()=>{if(cur===i)reset();};speechSynthesis.speak(u);});};
 w.appendChild(b);btns.push(b);});
</script>"""


def clean(t):
    t = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", t)
    t = re.sub(r"[*_#`•]", "", t)
    t = re.sub(r"₹\s*([\d,]+(?:\.\d+)?)", r"\1 টাকা", t)
    for a, b in (("%", " শতাংশ"), ("≈", "প্রায় "), ("×", " গুণ "), ("÷", " ভাগ "), ("−", " বিয়োগ "),
                 ("✓", "হ্যাঁ "), ("✗", "না "), ("⚠️", ""), ("✅", ""), ("⛔", ""), ("⏳", "")):
        t = t.replace(a, b)
    return re.sub(r"\s+", " ", t).strip()


def speaker_multi(items):
    """items: [(বোতামের লেখা, পড়ার লেখা)]। একটা বোতাম চাপলে পড়ে, আবার চাপলে থামে।"""
    data = json.dumps([[a, clean(b)] for a, b in items])
    components.html(SPK.replace("__I__", data), height=52 * math.ceil(len(items) / 3) + 8)


@st.cache_data(ttl=900, show_spinner=False)
def hist(sym, min_len=80):
    try:
        t = sym if sym.startswith("^") else sym + ".NS"
        df = yf.Ticker(t).history(period="1y", auto_adjust=False)
    except Exception:
        return None
    if df is None or len(df) < min_len:
        return None
    df = df[["Open", "High", "Low", "Close", "Volume"]].dropna()
    df.index = pd.to_datetime(df.index).tz_localize(None)
    return df if len(df) >= min_len else None


def to_date(x):
    if isinstance(x, dt.datetime):
        return x.date()
    return x if isinstance(x, dt.date) else None


@st.cache_data(ttl=3600, show_spinner=False)
def meta(sym):
    out = {"name": sym, "sector": None, "earn": None, "exdiv": None}
    today = dt.date.today()
    try:
        t = yf.Ticker(sym + ".NS")
        inf = t.info or {}
        out["name"] = inf.get("longName") or inf.get("shortName") or sym
        out["sector"] = inf.get("sector")
        if inf.get("exDividendDate"):
            out["exdiv"] = dt.datetime.fromtimestamp(inf["exDividendDate"]).date()
        cal = t.calendar
        if isinstance(cal, dict):
            fut = [to_date(x) for x in (cal.get("Earnings Date") or [])]
            fut = [x for x in fut if x and x >= today]
            out["earn"] = min(fut) if fut else None
            xd = to_date(cal.get("Ex-Dividend Date"))
            if xd:
                out["exdiv"] = xd
    except Exception:
        pass
    return out


def ema(s, n):
    return s.ewm(span=n, adjust=False).mean()


def rsi(c, n=14):
    d = c.diff()
    g = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    l = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + g / l.replace(0, np.nan))


def atr(df, n=14):
    pc = df.Close.shift()
    tr = pd.concat([df.High - df.Low, (df.High - pc).abs(), (df.Low - pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


def tick(x, up=False):
    f = math.ceil if up else math.floor
    return round(f(x / 0.05 - 1e-9) * 0.05, 2)


# ───────────────────────── এজেন্টের কাজ ─────────────────────────
def sector_view(sector):
    idx = SECTOR_INDEX.get(sector or "", "^NSEI")
    s = hist(idx, 60)
    if s is None:
        idx, s = "^NSEI", hist("^NSEI", 60)
    if s is None:
        return {"idx": idx, "stance": "unknown", "ret": None}
    ret = float(s.Close.iloc[-1] / s.Close.iloc[-22] - 1) * 100
    above = s.Close.iloc[-1] > ema(s.Close, 50).iloc[-1]
    stance = "bullish" if ret > 0 and above else "bearish" if ret < 0 and not above else "neutral"
    return {"idx": idx, "stance": stance, "ret": ret}


def fv(x):
    x = float(x)
    return "%.2f কোটি" % (x / 1e7) if x >= 1e7 else "%.1f লাখ" % (x / 1e5) if x >= 1e5 else "%d" % x


def volume_story(dfx):
    """ভলিউম A-Z: এই ক্যান্ডেলে, নামার সময়, আর গত ১০ দিনে ক্রেতা-বিক্রেতার জোর।"""
    avg = float(dfx.Volume.iloc[-21:-1].mean())
    last = dfx.iloc[-1]
    ratio = float(last.Volume / avg) if avg else 0.0
    green = bool(last.Close > last.Open)
    prior = dfx.iloc[-6:-1]
    red = prior[prior.Close < prior.Open]
    sr = float(red.Volume.mean() / avg) if len(red) and avg else None
    w = dfx.iloc[-10:]
    up, dn = float(w[w.Close >= w.Open].Volume.sum()), float(w[w.Close < w.Open].Volume.sum())
    ud = up / dn if dn else None
    L = ["**ভলিউম কী:** ওই দিন মোট কয়টা শেয়ার হাতবদল হয়েছে। দাম কোথায় গেল সেটা চার্ট বলে, আর কতজন বড় খেলোয়াড় সেই চালে ছিল সেটা ভলিউম বলে। "
         "বেশি ভলিউমের চাল ভরসাযোগ্য, কম ভলিউমের চাল সহজেই উল্টে যায়।",
         "**১. এই ক্যান্ডেলের ভলিউম:** %s। গত ২০ দিনের গড় %s। অর্থাৎ গড়ের **%.1f গুণ**।" % (fv(last.Volume), fv(avg), ratio)]
    if green and ratio >= 1.5:
        L.append("   সবুজ ক্যান্ডেলে ভলিউম অনেক বেশি: **বড় ক্রেতারা সক্রিয়**, তারা সত্যিই কিনছে।")
    elif green and ratio >= 1.2:
        L.append("   সবুজ ক্যান্ডেলে ভলিউম কিছুটা বেশি: ক্রেতারা সক্রিয় হতে শুরু করেছে, তবে জোরালো নয়।")
    elif green:
        L.append("   সবুজ ক্যান্ডেল, কিন্তু ভলিউম সাধারণ বা কম: ওঠার পেছনে বড় ক্রেতার জোর দেখা যাচ্ছে না।")
    elif ratio >= 1.5:
        L.append("   লাল ক্যান্ডেলে ভলিউম বেশি: **বিক্রেতারা সক্রিয়**, সাবধান।")
    elif ratio < 1:
        L.append("   লাল ক্যান্ডেল, কিন্তু ভলিউম কম: বিক্রির জোর নেই।")
    else:
        L.append("   লাল ক্যান্ডেল, ভলিউম সাধারণ: স্পষ্ট কিছু বলা যায় না।")
    if sr is None:
        L.append("**২. নামার সময় ভলিউম:** গত ৫ দিনে কোনো লাল ক্যান্ডেল ছিল না, তাই তুলনা করা যায়নি।")
    elif sr < 0.8:
        L.append("**২. নামার সময় ভলিউম:** গত ৫ দিনের লাল ক্যান্ডেলে ভলিউম গড়ের মাত্র %.1f গুণ। বিক্রেতারা ক্লান্ত, বিক্রি শুকিয়ে গেছে: **ভালো লক্ষণ**।" % sr)
    elif sr > 1.3:
        L.append("**২. নামার সময় ভলিউম:** লাল ক্যান্ডেলে ভলিউম গড়ের %.1f গুণ। জোর করে বিক্রি হচ্ছে, এখনই সাপোর্টে ভরসা করা ঠিক নয়।" % sr)
    else:
        L.append("**২. নামার সময় ভলিউম:** গড়ের %.1f গুণ, অর্থাৎ সাধারণ। বিক্রি শুকায়ওনি, বাড়েওনি।" % sr)
    if ud is None:
        L.append("**৩. গত ১০ দিনের তুলনা:** লাল দিনের ভলিউম নেই, ক্রেতারাই টানা এগিয়ে।")
    elif ud > 1.2:
        L.append("**৩. গত ১০ দিনের তুলনা:** সবুজ দিনের মোট ভলিউম লাল দিনের %.1f গুণ। ক্রেতারা চুপচাপ জমা করছে (অ্যাক্যুমুলেশন)।" % ud)
    elif ud < 0.8:
        L.append("**৩. গত ১০ দিনের তুলনা:** সবুজ দিনের ভলিউম লাল দিনের মাত্র %.1f গুণ। বিক্রেতারা ভারী (ডিস্ট্রিবিউশন)।" % ud)
    else:
        L.append("**৩. গত ১০ দিনের তুলনা:** প্রায় সমান (%.1f গুণ)। কোনো পক্ষের স্পষ্ট দখল নেই।" % ud)
    b = int(green and ratio >= 1.2) + int(sr is not None and sr < 0.8) + int(ud is not None and ud > 1.2)
    s = int((not green) and ratio >= 1.5) + int(sr is not None and sr > 1.3) + int(ud is not None and ud < 0.8)
    verdict = "ক্রেতা সক্রিয়" if b >= 2 and b > s else "বিক্রেতা সক্রিয়" if s >= 2 and s > b else "অস্পষ্ট"
    L.append("**মোট কথা: %s।** (তিনটা সংকেতের মধ্যে ক্রেতার পক্ষে %d, বিক্রেতার পক্ষে %d)" % (verdict, b, s))
    return {"lines": L, "verdict": verdict, "ratio": ratio, "sr": sr, "ud": ud, "green": green}


def reject_kind(o, h, l, c):
    rng = max(h - l, 1e-9)
    body, lw, up = abs(c - o), min(o, c) - l, h - max(o, c)
    if lw < 0.5 * rng or (c - l) < 0.6 * rng:
        return None
    if body <= 0.1 * rng and up <= 0.15 * rng:
        return "ড্রাগনফ্লাই ডোজি"
    if lw >= 2 * body and up <= 0.25 * rng:
        return "হ্যামার"
    return "প্রাইস রিজেকশন ক্যান্ডেল (লম্বা নিচের ছায়া)"


def engulf(X, i):
    O, C = X["O"], X["C"]
    return bool(C[i - 1] < O[i - 1] and C[i] > O[i] and O[i] <= C[i - 1] and C[i] >= O[i - 1])


def arrays(df):
    c = df.Close
    e200 = ema(c, 200).where(np.arange(len(c)) >= 199)
    return {"O": df.Open.values, "H": df.High.values, "L": df.Low.values, "C": c.values, "V": df.Volume.values,
            "A": atr(df).values, "E50": ema(c, 50).values, "E200": e200.values, "R": rsi(c).values,
            "S": df.Low.rolling(30).min().shift(1).values}


def signal(X, i):
    """সাপোর্টে প্রাইস রিজেকশন বা এনগালফিং হয়েছে কি না। না হলে None।"""
    if i < 31:
        return None
    o, h, l, c, a = (float(X[k][i]) for k in ("O", "H", "L", "C", "A"))
    kind, eng = reject_kind(o, h, l, c), engulf(X, i)
    if not kind and not eng:
        return None
    lo = min(l, float(X["L"][i - 1])) if eng else l
    for nm, x in (("৩০ দিনের সুইং লো", X["S"][i]), ("৫০ দিনের গড় (EMA50)", X["E50"][i]), ("২০০ দিনের গড় (EMA200)", X["E200"][i])):
        if x == x and x - 1.5 * a <= lo <= x + 0.5 * a and c > x:
            fall = bool(X["C"][i - 1] / X["C"][i - 6] - 1 <= -0.03 or sum(X["C"][k] < X["O"][k] for k in range(i - 5, i)) >= 3)
            return {"kind": kind, "eng": eng, "strong": bool(eng and c > X["H"][i - 1]), "level": nm, "lvl": float(x),
                    "under": bool(lo < x), "fall": fall, "lo": float(lo)}
    return None


def history(X, n, start=210):
    """এই স্টকে আগে সাপোর্টে এই প্যাটার্ন হওয়ার পর কী হয়েছিল (৭ দিন, ২R টার্গেট, স্টপ আগে ধরা)।"""
    res, last = [], -9
    for i in range(start, n - 7):
        if i - last < 3:
            continue
        s = signal(X, i)
        if not s:
            continue
        last = i
        e = float(X["C"][i])
        stop = s["lo"] - 0.25 * float(X["A"][i])
        risk = e - stop
        if risk <= 0:
            continue
        tgt, out = e + 2 * risk, "none"
        for j in range(i + 1, i + 8):
            if X["L"][j] <= stop:
                out = "stop"
                break
            if X["H"][j] >= tgt:
                out = "target"
                break
        res.append((bool(X["C"][i + 1] > e), out))
    return {"n": len(res), "green": sum(1 for g, _ in res if g), "target": sum(1 for _, o in res if o == "target"),
            "stop": sum(1 for _, o in res if o == "stop"), "none": sum(1 for _, o in res if o == "none")}


@st.cache_data(ttl=900, show_spinner=False)
def hist5(sym):
    try:
        df = yf.Ticker(sym + ".NS").history(period="5y", auto_adjust=False)
    except Exception:
        return None
    if df is None or len(df) < 260:
        return None
    df = df[["Open", "High", "Low", "Close", "Volume"]].dropna()
    df.index = pd.to_datetime(df.index).tz_localize(None)
    return df if len(df) >= 260 else None


EXPL = {
    "হ্যামার": "**হ্যামার:** দিনের মধ্যে বিক্রেতারা দাম অনেক নিচে নামিয়ে ফেলেছিল, কিন্তু ক্রেতারা সেটা ফিরিয়ে এনে প্রায় ওপরে ক্লোজ করিয়েছে। "
               "লম্বা নিচের ছায়া মানে নিচের দামে ক্রেতারা কিনতে নেমেছে। একেই প্রাইস রিজেকশন বলে: নিচের দাম প্রত্যাখ্যাত হয়েছে।",
    "ড্রাগনফ্লাই ডোজি": "**ড্রাগনফ্লাই ডোজি:** দিনের শুরু আর শেষ প্রায় একই দামে, মাঝে দাম অনেক নিচে নেমে আবার পুরোটাই উঠে এসেছে। নিচের দাম পুরোপুরি প্রত্যাখ্যাত হয়েছে।",
    "প্রাইস রিজেকশন ক্যান্ডেল (লম্বা নিচের ছায়া)": "**প্রাইস রিজেকশন:** দাম নিচে গিয়েছিল, কিন্তু ক্রেতারা ঠেলে ওপরে তুলে এনেছে। লম্বা নিচের ছায়া সেটারই চিহ্ন।",
    "এনগালফিং": "**বুলিশ এনগালফিং:** আগের লাল ক্যান্ডেলকে এই সবুজ ক্যান্ডেল পুরো ঢেকে দিয়েছে। মানে আগের দিনের সব বিক্রি ক্রেতারা একদিনে উল্টে দিয়েছে।",
}


def rs(x):
    return "₹{:,.2f}".format(x).replace(".00", "")


def plan_lines(q, e, s_, t, cfg, note_entry=""):
    risk = e - s_
    return [
        "**১. কেনার দাম:** %s%s" % (rs(e), note_entry),
        "**২. স্টপ (বেরোনোর দাম):** %s। দাম এর নিচে নামলে বিক্রি করে বেরিয়ে যাবেন, যাতে ক্ষতি বড় না হয়।" % rs(s_),
        "**৩. লাভের লক্ষ্য:** %s। দাম এখানে পৌঁছালে বিক্রি করে লাভ তুলবেন।" % rs(t),
        "**৪. প্রতি শেয়ারে ঝুঁকি:** %s (%s − %s)। স্টপে লাগলে প্রতিটা শেয়ারে এত টাকা যাবে।" % (rs(risk), rs(e), rs(s_)),
        "**৫. কয়টা শেয়ার:** **%d টা** শেয়ার। এই এক স্টকেরই %d টা, আলাদা স্টক নয়। (আপনার ঝুঁকির সীমা %s ÷ %s = এত, নিচে ধরে)"
        % (q, q, rs(cfg["capital"] * cfg["risk_pct"] / 100), rs(risk)),
        "**৬. মোট খরচ:** %s (%d × %s), মূলধনের %.0f%%।" % (rs(q * e), q, rs(e), q * e / cfg["capital"] * 100),
        "**৭. স্টপে লাগলে সর্বোচ্চ ক্ষতি:** %s (%d × %s)। রাতারাতি গ্যাপ-ডাউন হলে এর চেয়ে বেশিও হতে পারে।" % (rs(q * risk), q, rs(risk)),
        "**৮. লক্ষ্যে পৌঁছালে লাভ:** %s (%d × %s)।" % (rs(q * (t - e)), q, rs(t - e)),
    ]


# ───────────────────────── তালিকা ও ডেটা ─────────────────────────
NSE_LISTS = {"নিফটি ৫০": "ind_nifty50list.csv", "নিফটি ১০০": "ind_nifty100list.csv", "নিফটি ২০০": "ind_nifty200list.csv",
             "নিফটি ৫০০": "ind_nifty500list.csv", "মিডক্যাপ ১৫০": "ind_niftymidcap150list.csv",
             "স্মলক্যাপ ২৫০": "ind_niftysmallcap250list.csv"}
ALL_KEY = "সব NSE স্টক"
ALIAS = {"NIFTY50": "নিফটি ৫০", "NIFTY100": "নিফটি ১০০", "NIFTY200": "নিফটি ২০০", "NIFTY500": "নিফটি ৫০০",
         "MIDCAP150": "মিডক্যাপ ১৫০", "SMALLCAP250": "স্মলক্যাপ ২৫০", "ALL": ALL_KEY, "NSE": ALL_KEY}
FALLBACK50 = ("RELIANCE TCS HDFCBANK ICICIBANK INFY HINDUNILVR ITC SBIN BHARTIARTL KOTAKBANK LT AXISBANK ASIANPAINT MARUTI "
              "SUNPHARMA TITAN ULTRACEMCO BAJFINANCE NESTLEIND WIPRO HCLTECH M&M NTPC POWERGRID TATASTEEL ONGC JSWSTEEL TECHM "
              "ADANIENT ADANIPORTS COALINDIA BAJAJFINSV HDFCLIFE SBILIFE GRASIM CIPLA DRREDDY EICHERMOT BPCL HEROMOTOCO "
              "BRITANNIA APOLLOHOSP INDUSINDBK TATACONSUM HINDALCO DIVISLAB TRENT BEL SHRIRAMFIN").split()
STANCE = {"bullish": "বুলিশ", "bearish": "বিয়ারিশ", "neutral": "নিরপেক্ষ", "unknown": "অজানা"}
BATCH = 50


@st.cache_data(ttl=86400, show_spinner=False)
def nse_list(key):
    path = "equities/EQUITY_L.csv" if key == ALL_KEY else "indices/" + NSE_LISTS[key]
    hdr = {"User-Agent": "Mozilla/5.0", "Accept": "text/csv,*/*", "Referer": "https://www.nseindia.com/"}
    for base in ("https://nsearchives.nseindia.com/content/", "https://archives.nseindia.com/content/"):
        try:
            r = requests.get(base + path, headers=hdr, timeout=15)
            if r.status_code != 200 or len(r.content) < 500:
                continue
            df = pd.read_csv(io.StringIO(r.text))
            df.columns = [str(c).strip() for c in df.columns]
            sc = next((c for c in df.columns if c.lower() == "series"), None)
            if sc:
                df = df[df[sc].astype(str).str.strip() == "EQ"]
            col = next(c for c in df.columns if c.lower() == "symbol")
            return list(dict.fromkeys(str(x).strip().upper() for x in df[col].dropna()))
        except Exception:
            continue
    return []


def parse_names(txt):
    txt = re.sub(r"(?i)(nifty|midcap|smallcap)\s*[-_]?\s*(\d+)", r"\1\2", txt)
    out = []
    for tok in re.split(r"[,\s;]+", txt):
        t = tok.strip()
        if not t:
            continue
        k = re.sub(r"[_\-]", "", t.upper())
        out += nse_list(ALIAS[k]) if k in ALIAS else [t.upper().replace(".NS", "")]
    return list(dict.fromkeys(out))


def read_upload(up):
    try:
        df = pd.read_csv(up)
        col = next((c for c in df.columns if str(c).strip().lower() in ("symbol", "symbols", "ticker")), df.columns[0])
        return [str(x).strip().upper().replace(".NS", "") for x in df[col].dropna()]
    except Exception:
        return []


def bulk(part, period="2y"):
    out = {}
    raw = None
    for attempt in (0, 1):
        try:
            raw = yf.download([s + ".NS" for s in part], period=period, interval="1d", group_by="ticker",
                              auto_adjust=False, threads=True, progress=False)
            break
        except Exception:
            time.sleep(2)
    if raw is None or len(raw) == 0:
        return out
    for s in part:
        try:
            d = raw[s + ".NS"] if isinstance(raw.columns, pd.MultiIndex) else raw
            d = d[["Open", "High", "Low", "Close", "Volume"]].dropna()
            if len(d):
                d.index = pd.to_datetime(d.index).tz_localize(None)
                out[s] = d
        except Exception:
            pass
    return out


# ───────────────────────── সাপ্তাহিক, চেকলিস্ট, বাছাই ─────────────────────────
def weekly_trend(df):
    w = df.resample("W-FRI").agg({"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}).dropna()
    if len(w) < 40:
        return None
    c = w.Close
    e10, e30 = ema(c, 10), ema(c, 30)
    rising = bool(e30.iloc[-1] > e30.iloc[-6])
    return {"up": bool(c.iloc[-1] > e30.iloc[-1] and rising), "rising": rising, "close": float(c.iloc[-1]),
            "e10": float(e10.iloc[-1]), "e30": float(e30.iloc[-1]), "w": w, "ema10": e10, "ema30": e30}


def higher_low(X, j):
    recent = float(np.nanmin(X["L"][j - 30:j]))
    old = float(np.nanmin(X["L"][max(0, j - 90):j - 30]))
    return recent >= old, recent, old


def checks_for(X, j, sig, vs, wk, extra=None):
    c = float(X["C"][j])
    r_now, r_prev, sr = float(X["R"][j]), float(X["R"][j - 1]), vs["sr"]
    hl, hl_recent, hl_old = higher_low(X, j)
    names = " + ".join(x for x in (sig["kind"], "এনগালফিং" if sig["eng"] else None) if x)
    wk_ok = bool(wk and wk["up"])
    ch = [
        ("ক্যান্ডেল প্যাটার্ন", 20, True, names + (" (আগের ক্যান্ডেলের হাইয়ের ওপরেও ক্লোজ: আরও শক্ত)" if sig["strong"] else "")),
        ("সাপোর্টে হয়েছে", 15, True, "%s (₹%.2f)%s" % (sig["level"], sig["lvl"], " এর নিচে নেমে ওপরে ক্লোজ করেছে: ফাঁদ ভেঙে ঘুরে দাঁড়ানো, শক্ত সংকেত" if sig["under"] else " ছুঁয়ে ফিরেছে")),
        ("হায়ার লো গঠন", 10, hl, ("গত ৩০ দিনের সর্বনিম্ন ₹%.2f, তার আগের ৬০ দিনের সর্বনিম্ন ₹%.2f: লো ধাপে ধাপে উঁচু হচ্ছে" % (hl_recent, hl_old)) if hl
         else "গত ৩০ দিনের লো (₹%.2f) আগের লো (₹%.2f) এর নিচে: হায়ার লো গঠন হয়নি" % (hl_recent, hl_old)),
        ("আগে পতন ছিল", 5, sig["fall"], "গত ৫ দিনে নেমেছে, তাই ঘুরে ওঠার মানে আছে" if sig["fall"] else "আগে পরিষ্কার পতন ছিল না, ঘুরে ওঠার মানে কম"),
        ("ভলিউমে ক্রেতার জোর", 15, bool(vs["green"] and vs["ratio"] >= 1.3),
         "ভলিউম গড়ের %.1f গুণ%s" % (vs["ratio"], "" if vs["green"] and vs["ratio"] >= 1.3 else " (সবুজ ক্যান্ডেলে ১.৩ গুণ বা বেশি চাই)")),
        ("নামার সময় বিক্রি শুকিয়েছিল", 10, bool(sr is not None and sr < 0.9),
         ("নামার দিনের ভলিউম গড়ের %.1f গুণ" % sr) if sr is not None else "গত ৫ দিনে লাল ক্যান্ডেল ছিল না"),
        ("RSI নিচু থেকে ঘুরছে", 5, bool(r_now < 45 and r_now > r_prev), "RSI %.0f (আগের দিন %.0f)" % (r_now, r_prev)),
        ("সাপ্তাহিক ট্রেন্ড ওপরমুখী", 10, wk_ok,
         ("সাপ্তাহিক দাম ৩০ সপ্তাহের গড়ের ওপরে, আর গড়টা ওপরমুখী" if wk_ok else "সাপ্তাহিক ট্রেন্ড ওপরমুখী নয়: উল্টো স্রোতে সাঁতার") if wk else "সাপ্তাহিক ডেটা কম"),
    ]
    if extra:
        de = extra["de"]
        ch += [("বাজার ও সেক্টর বিয়ারিশ নয়", 5, (not extra["mkt_bad"]) and extra["stance"] != "bearish",
                ("নিফটি ৫ দিনে ২%% এর বেশি পড়েনি, সেক্টর %s" % STANCE[extra["stance"]]) if not extra["mkt_bad"] else "নিফটি গত ৫ দিনে ২% এর বেশি পড়েছে"),
               ("এই সপ্তাহে রেজাল্ট নেই", 5, bool(de is not None and de > extra["hold"]),
                ("রেজাল্ট %d দিন পরে" % de) if de is not None else "রেজাল্টের তারিখ জানা যায়নি, নিজে দেখে নিন")]
    return ch


def wk_df(df):
    return df.resample("W-FRI").agg({"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}).dropna()


def uni(t):
    """সাপ্তাহিক মোডে 'দিন' কে 'সপ্তাহ' করে।"""
    for a_, b_ in (("দিনের", "সপ্তাহের"), ("দিনে", "সপ্তাহে"), ("দিন", "সপ্তাহ")):
        t = t.replace(a_, b_)
    return t


def pivots(arr, lo, hi, kind):
    out = []
    for k in range(max(2, lo), hi):
        w = arr[k - 2:k + 3]
        if (kind == "low" and arr[k] <= w.min()) or (kind == "high" and arr[k] >= w.max()):
            out.append(k)
    return out


def equal_lows(X, j, look=40):
    """আগের ৪০ ক্যান্ডেলে প্রায় সমান দুটো লো (ইকুয়াল লো), যার নিচে বিক্রেতাদের স্টপ জমে থাকে।"""
    L, a_ = X["L"], float(X["A"][j])
    pv = pivots(L, j - look, j - 2, "low")
    for b_ in range(len(pv) - 1, 0, -1):
        for k in range(b_ - 1, -1, -1):
            if abs(L[pv[b_]] - L[pv[k]]) <= 0.3 * a_:
                return float(min(L[pv[b_]], L[pv[k]]))
    return None


def last_lower_high(X, j, look=40):
    """পতনের ধারার শেষ সুইং হাই।"""
    pv = pivots(X["H"], j - look, j - 2, "high")
    return float(X["H"][pv[-1]]) if pv else None


@st.cache_data(ttl=900, show_spinner=False)
def hourly(sym):
    try:
        d = yf.Ticker(sym + ".NS").history(period="3mo", interval="1h", auto_adjust=False)
        d = d[["Open", "High", "Low", "Close", "Volume"]].dropna()
        d.index = pd.to_datetime(d.index).tz_localize(None)
        return d
    except Exception:
        return None


def inside(inner, l, h, c, eq, llh, weekly):
    """প্যাটার্ন ক্যান্ডেলের ভেতরের ছোট ক্যান্ডেল দেখে ক্রেতা সত্যিই এসেছিল কি না যাচাই।"""
    kind = "দৈনিক" if weekly else "ঘণ্টার"
    if inner is None or len(inner) < 3:
        return {"lines": ["ভেতরের %s ক্যান্ডেলের ডেটা পাওয়া যায়নি (Yahoo থেকে আসেনি), তাই এই বিশ্লেষণ করা গেল না।" % kind], "verdict": "অজানা", "rank": 0}
    rng = max(h - l, 1e-9)
    li = int(np.argmin(inner.Low.values))
    after = inner.iloc[li + 1:]
    swept = bool(eq is not None and l < eq and c > eq)
    brk = bool(llh is not None and len(after) and (after.Close > llh).any())
    bounce = bool(len(after) >= 2 and float(after.Close.iloc[0] - after.Open.iloc[0]) >= 0.4 * rng)
    stall = bool(len(after) >= 3 and float(after.High.iloc[1:].max() - after.Low.iloc[1:].min()) <= 0.35 * rng)
    lab = (lambda t: t.strftime("%d/%m")) if weekly else (lambda t: t.strftime("%H:%M"))
    L = ["**কেন দেখি:** একই রকম দেখতে প্যাটার্নের ভেতরে কী ঘটেছিল তা দেখলে বোঝা যায় ক্রেতা সত্যিই এসেছিল কি না। ভেতরে %s %d টা ছোট ক্যান্ডেল দেখা হয়েছে। "
         "(এই নিয়ম একটা শিক্ষামূলক ভিডিও থেকে নেওয়া। আমরা ইতিহাসে পরীক্ষা করিনি, তাই এটা স্কোরে ধরা হয়নি।)" % (kind, len(inner))]
    if eq is None:
        L.append("**প্রশ্ন ১: লিকুইডিটি কার গেল?** ✗ আগের ৪০ ক্যান্ডেলে প্রায় সমান দুটো লো (ইকুয়াল লো) পাওয়া যায়নি। তাই বিক্রেতাদের স্টপ লাগার স্পষ্ট জায়গা ছিল না।")
    elif swept:
        L.append("**প্রশ্ন ১: লিকুইডিটি কার গেল?** ✓ ইকুয়াল লো ₹%.2f এর নিচে ছায়া নেমেছে (লো ₹%.2f), তারপর ক্লোজ ওপরে। ওই লো-র নিচে যাদের স্টপলস ছিল সেগুলো লেগে গেছে, তারপরেই দাম উঠেছে।" % (eq, l))
    else:
        L.append("**প্রশ্ন ১: লিকুইডিটি কার গেল?** ✗ ইকুয়াল লো ₹%.2f আছে, কিন্তু ক্যান্ডেলের লো ₹%.2f সেটার নিচে নেমে ওপরে ক্লোজ করেনি। লিকুইডিটি নেওয়া হয়নি।" % (eq, l))
    if llh is None:
        L.append("**প্রশ্ন ২: স্ট্রাকচার কে ভাঙল?** ✗ পতনের ধারার শেষ সুইং হাই পাওয়া যায়নি।")
    elif brk:
        L.append("**প্রশ্ন ২: স্ট্রাকচার কে ভাঙল?** ✓ লো-র পর ভেতরের ছোট ক্যান্ডেল শেষ লোয়ার হাই ₹%.2f এর ওপরে ক্লোজ করেছে। পতনের ধারা ভেঙেছে, ক্রেতারা নিয়ন্ত্রণ নিয়েছে।" % llh)
    else:
        mx = float(after.Close.max()) if len(after) else float(inner.Close.iloc[-1])
        L.append("**প্রশ্ন ২: স্ট্রাকচার কে ভাঙল?** ✗ শেষ লোয়ার হাই ₹%.2f এখনো ভাঙেনি (লো-র পর ভেতরের সর্বোচ্চ ক্লোজ ₹%.2f)। পতনের ধারা এখনো বহাল।" % (llh, mx))
    L.append("**ভেতরের ক্যান্ডেল (%d টা):** %s। সবচেয়ে নিচের লো হয়েছে %s-এ।" % (
        len(inner), ", ".join("%s %s" % (lab(t), "সবুজ" if r_.Close >= r_.Open else "লাল") for t, r_ in inner.iterrows()), lab(inner.index[li])))
    if bounce:
        L.append("লো-র পরের ছোট ক্যান্ডেল বড় সবুজ: **তীব্র বাউন্স**।" + (" তারপর দাম সরু রেঞ্জে আটকে আছে (**সাইডওয়েজ**)।" if stall else ""))
    if swept and brk:
        v, rk, why = "শক্তিশালী", 3, "লিকুইডিটি নেওয়া হয়েছে, তারপর স্ট্রাকচার ভেঙেছে। ক্রেতার আসল জোরের প্রমাণ সবচেয়ে শক্ত। (ভিডিওর হ্যামার ৩ ধরন)"
    elif swept or brk:
        v, rk, why = "মাঝারি", 2, "দুটোর একটা মিলেছে, অন্যটা নয়। ক্রেতা এসেছে, কিন্তু পুরো প্রমাণ নেই।"
    elif bounce and stall:
        v, rk, why = "দুর্বল", 1, "তীব্র বাউন্সের পর দাম আটকে গেছে। ক্রেতা এসেছিল, কিন্তু আর এগোতে পারেনি। নিশ্চিত হতে পরের ক্যান্ডেলের অপেক্ষা করুন। (ভিডিওর হ্যামার ২ ধরন)"
    else:
        v, rk, why = "দুর্বল", 1, "শুধু নেমেছে আর উঠেছে, লিকুইডিটি নেওয়া বা স্ট্রাকচার ভাঙা কিছুই হয়নি। (ভিডিওর হ্যামার ১ ধরন)"
    L.append("**ভেতরের বিশ্লেষণের রায়: %s।** %s" % (v, why))
    return {"lines": L, "verdict": v, "rank": rk}


def quick(s, df, cfg, stats):
    if df is None or len(df) < 260:
        stats["no_data"] += 1
        return None
    if df.Close.iloc[-1] * df.Volume.iloc[-21:-1].mean() / 1e7 < cfg["min_turnover_cr"]:
        stats["illiquid"] += 1
        return None
    weekly = cfg.get("tf") == "সাপ্তাহিক"
    bdf = wk_df(df) if weekly else df
    if len(bdf) < 70:
        stats["no_data"] += 1
        return None
    X, n = arrays(bdf), len(bdf)
    sig, j = None, n - 1
    for back in (0, 1):
        sig = signal(X, n - 1 - back)
        if sig:
            j = n - 1 - back
            break
    if not sig:
        stats["no_pattern"] += 1
        return None
    if weekly:
        sig["level"] = sig["level"].replace("দিনের", "সপ্তাহের")
    wk = weekly_trend(df)
    if cfg["need_trend"] and not (wk and wk["up"]):
        stats["no_trend"] += 1
        return None
    vs = volume_story(bdf.iloc[:j + 1])
    pre = sum(p for _, p, ok, _ in checks_for(X, j, sig, vs, wk) if ok)
    return dict(sym=s, df=df, bdf=bdf, weekly=weekly, X=X, j=j, sig=sig, wk=wk, vs=vs, pre=pre)


def build_full(r, cfg, nifty):
    s, df, bdf, X, j, sig, wk, vs, weekly = r["sym"], r["df"], r["bdf"], r["X"], r["j"], r["sig"], r["wk"], r["vs"], r["weekly"]
    n = len(bdf)
    m = meta(s)
    de = (m["earn"] - dt.date.today()).days if m["earn"] else None
    sec = sector_view(m["sector"])
    mkt_bad = bool(nifty is not None and nifty.Close.iloc[-1] / nifty.Close.iloc[-6] - 1 < -0.02)
    checks = checks_for(X, j, sig, vs, wk, dict(de=de, mkt_bad=mkt_bad, stance=sec["stance"], hold=cfg["hold_days"]))
    ist = dt.datetime.utcnow() + dt.timedelta(hours=5, minutes=30)
    cd = bdf.index[j].date()
    if weekly:
        live = j == n - 1 and (ist.date() < cd or (ist.date() == cd and (ist.hour, ist.minute) < (15, 30)))
        day = "চলতি সপ্তাহের" if j == n - 1 else "গত সপ্তাহের"
    else:
        live = df.index[-1].date() == ist.date() and ist.weekday() < 5 and (ist.hour, ist.minute) < (15, 30)
        day = "আজকের" if j == n - 1 else "গতকালের"
    d5 = hist5(s)
    empty = {"n": 0, "green": 0, "target": 0, "stop": 0, "none": 0}
    if d5 is None:
        hs = empty
    elif weekly:
        w5 = wk_df(d5)
        hs = history(arrays(w5), len(w5), 60) if len(w5) > 80 else empty
    else:
        hs = history(arrays(d5), len(d5))
    o, h, l, c, a_ = (float(X[k][j]) for k in ("O", "H", "L", "C", "A"))
    if weekly:
        inner = df.loc[(df.index > bdf.index[j] - pd.Timedelta(days=7)) & (df.index <= bdf.index[j])]
    else:
        inner = hourly(s)
        if inner is not None:
            inner = inner[inner.index.date == cd]
    ins = inside(inner, l, h, c, equal_lows(X, j), last_lower_high(X, j), weekly)
    entry = tick(h * 1.001, up=True)
    stop = tick(sig["lo"] - 0.25 * a_)
    risk = round(entry - stop, 2)
    target = tick(entry + cfg["target_r"] * risk, up=True)
    qty = int(min(cfg["capital"] * cfg["risk_pct"] / 100 // risk, cfg["capital"] * cfg["max_pos_pct"] / 100 // entry)) if risk > 0 else 0
    ud = vs["ud"]
    buy = 100.0 if ud is None else 100.0 * ud / (1 + ud)
    return dict(sym=s, name=m["name"], sig=sig, names=" + ".join(x for x in (sig["kind"], "এনগালফিং" if sig["eng"] else None) if x),
                day=day, date=cd, price=float(df.Close.iloc[-1]), weekly=weekly, ins=ins,
                o=o, h=h, l=l, c=c, rng=max(h - l, 1e-9), body=abs(c - o), lw=min(o, c) - l, up=h - max(o, c),
                vs=vs, wk=wk, checks=checks, score=sum(p for _, p, ok, _ in checks if ok), hist=hs, buy=buy,
                hl=higher_low(X, j), entry=entry, stop=stop, target=target, risk=risk, qty=qty, live=live,
                friday=ist.weekday() == 4, df45=bdf.iloc[-45:], sec=sec)


def run_scan(symbols, cfg, offset=0, label=""):
    nifty = hist("^NSEI", 30)
    weekly = cfg.get("tf") == "সাপ্তাহিক"
    tag = "|W" if weekly else "|D"
    bar, status = st.progress(0.0), st.empty()
    stats = dict(no_data=0, illiquid=0, no_trend=0, no_pattern=0)
    cands = []
    for ci in range(0, len(symbols), BATCH):
        part = symbols[ci:ci + BATCH]
        status.write("%sতালিকার %d–%d নম্বর স্টকের ডেটা আনা হচ্ছে (এই স্ক্যানের %d–%d / %d)" % (label + " · " if label else "", offset + ci + 1, offset + ci + len(part), ci + 1, ci + len(part), len(symbols)))
        frames = bulk(part, "5y" if weekly else "2y")
        for s in part:
            r = quick(s, frames.get(s), cfg, stats)
            if r:
                cands.append(r)
        bar.progress(min(1.0, (ci + len(part)) / len(symbols)))
    cands.sort(key=lambda r: -r["pre"])
    top, rest = cands[:cfg["detail_n"]], cands[cfg["detail_n"]:]
    found = st.session_state.setdefault("found", {})
    others = st.session_state.setdefault("others", {})
    for k, r in enumerate(top, 1):
        status.write("বিস্তারিত বিশ্লেষণ: %s (%d/%d)" % (r["sym"], k, len(top)))
        bar.progress(k / max(len(top), 1))
        try:
            found[r["sym"] + tag] = build_full(r, cfg, nifty)
        except Exception as e:
            others[r["sym"] + tag] = "বিস্তারিত করা যায়নি (%s)" % e
    for r in rest:
        others[r["sym"] + tag] = "প্রাথমিক স্কোর %d, %s (সেরা %d টার বাইরে, তাই বিস্তারিত করা হয়নি)" % (r["pre"], r["sig"]["kind"] or "এনগালফিং", cfg["detail_n"])
    st.session_state.setdefault("scanned", set()).update(symbols)
    st.session_state.setdefault("labels", []).append("%s · %s" % (cfg["tf"], label or "আপনার দেওয়া তালিকা"))
    tot = st.session_state.setdefault("stats", dict(no_data=0, illiquid=0, no_trend=0, no_pattern=0))
    for k, v in stats.items():
        tot[k] += v
    bar.empty()
    status.empty()


# ───────────────────────── দেখানো ─────────────────────────
def show_stock(p, cfg):
    sg, vs, hs, wk, sym = p["sig"], p["vs"], p["hist"], p["wk"], p["sym"]
    rng = p["rng"]
    with st.expander("🟢 %s  %s · %sস্কোর %d · %s · ভেতর: %s" % (sym, rs(p["price"]), "[সাপ্তাহিক] " if p["weekly"] else "", p["score"], p["names"], p["ins"]["verdict"]), expanded=p["score"] >= 75):
        st.caption("NSE | %s | %s ক্যান্ডেল (%s)" % (p["name"], p["day"], p["date"]))
        if p["live"]:
            st.warning("বাজার এখনো খোলা: আজকের ক্যান্ডেল ক্লোজ পর্যন্ত বদলাতে পারে। বিকেল ৩:২০-র পরে দেখলে ভরসা বেশি।")
        st.markdown("**স্কোর %d/১০০ (%s)**" % (p["score"], grade(p["score"])) + (
            " · এই স্টকে আগে এই প্যাটার্নের পর ৭ দিনে ২R লক্ষ্যে আগে পৌঁছেছে **%.0f%%** (%d বারের মধ্যে)" % (100 * hs["target"] / hs["n"], hs["n"])
            if hs["n"] >= 5 else " · ইতিহাসের নমুনা কম"))
        st.progress(int(round(p["buy"])))
        st.caption("🟢 ক্রেতা %.0f%% | 🔴 বিক্রেতা %.0f%% (গত ১০ দিনের ভলিউম থেকে অনুমান, আসল সংখ্যা নয়)" % (p["buy"], 100 - p["buy"]))
        c1, c2 = st.columns(2)
        c1.link_button("NSE পাতা", "https://www.nseindia.com/get-quotes/equity?symbol=" + quote(sym))
        c2.link_button("লাইভ চার্ট", "https://www.tradingview.com/chart/?symbol=" + quote("NSE:" + sym))

        hl_ok, hl_recent, hl_old = p["hl"]
        q, e, s_, t = p["qty"], p["entry"], p["stop"], p["target"]
        ex = [EXPL[sg["kind"]]] if sg["kind"] in EXPL else []
        if sg["eng"]:
            ex.append(EXPL["এনগালফিং"])
        entry_txt = ("**কিভাবে ঢুকবেন:** সাপ্তাহিক ক্যান্ডেল দেখেই কিনবেন না। **দৈনিক চার্টে দাম এই সাপ্তাহিক ক্যান্ডেলের হাই (%s) পার করলে তবেই** কিনবেন, না করলে ট্রেড বাদ। সাপ্তাহিক ক্যান্ডেলের স্টপ দূরে থাকে, তাই শেয়ারের সংখ্যা কম হয় আর ট্রেড এক সপ্তাহের বেশিও চলতে পারে।" if p["weekly"]
                     else "**কিভাবে ঢুকবেন:** ক্যান্ডেল দেখেই কিনবেন না। **পরের দিন দাম এই ক্যান্ডেলের হাই (%s) পার করলে তবেই** কিনবেন। পার না করলে ট্রেড বাদ।") % rs(p["h"])
        secs = [
            ("সারাংশ", [
                "**%s ক্যান্ডেলে %s ধরা পড়েছে, সাপোর্টে (%s)।**" % (p["day"], p["names"], sg["level"]),
                "স্কোর **%d/১০০: %s।** নিচের চেকলিস্টের যেগুলো মিলেছে তার নম্বর যোগ করে এই স্কোর। এটা সংকেত কতটা শক্ত তার মাপ, ওপরে যাওয়ার নিশ্চয়তা নয়।" % (p["score"], grade(p["score"])),
                ("ইতিহাসের হার: এই স্টকে আগে সাপোর্টে এই প্যাটার্নের পর %.0f%% বার ৭ দিনে ২R লক্ষ্যে আগে পৌঁছেছে।" % (100 * hs["target"] / hs["n"])) if hs["n"] >= 5
                else "ইতিহাসের নমুনা কম, তাই এই স্টকের নিজস্ব হার বলা যায় না।",
                "ক্রেতা-বিক্রেতার শতাংশ গত ১০ দিনের সবুজ ও লাল দিনের ভলিউমের ভাগ থেকে অনুমান। আসল ক্রেতা-বিক্রেতার সংখ্যা দেখতে ওপরের NSE পাতা বোতামে চাপুন।",
            ]),
            ("ক্যান্ডেলটা কী বলছে", ex + [
                "**মাপজোখ:** দিনের রেঞ্জ ₹%.2f (হাই %s, লো %s)। নিচের ছায়া রেঞ্জের **%.0f%%**, বডি **%.0f%%**, ওপরের ছায়া **%.0f%%**। ক্লোজ দিনের লো থেকে রেঞ্জের **%.0f%%** ওপরে।"
                % (rng, rs(p["h"]), rs(p["l"]), 100 * p["lw"] / rng, 100 * p["body"] / rng, 100 * p["up"] / rng, 100 * (p["c"] - p["l"]) / rng),
                "নিচের ছায়া যত লম্বা আর ক্লোজ যত ওপরে, ক্রেতাদের জোর তত বেশি।"]),
            ("সাপোর্ট আর হায়ার লো", [
                "**%s:** ₹%.2f। সাপোর্ট মানে যে দামে এসে দাম আগে বারবার ঘুরে উঠেছে।" % (sg["level"], sg["lvl"]),
                ("ক্যান্ডেলের লো এই লেভেলের **নিচে** নেমেও ক্লোজ ওপরে হয়েছে: বিক্রেতাদের ফাঁদ ভেঙে গেছে। এটা শক্ত সংকেত।" if sg["under"] else "ক্যান্ডেলের লো এই লেভেল ছুঁয়ে ফিরে এসেছে।"),
                ("**হায়ার লো:** গত ৩০ দিনের সর্বনিম্ন ₹%.2f, আগের ৬০ দিনের সর্বনিম্ন ₹%.2f। লো ধাপে ধাপে উঁচু হচ্ছে, মানে ক্রেতারা প্রতিবার আগের চেয়ে উঁচুতে কিনছে।" % (hl_recent, hl_old)) if hl_ok
                else ("**হায়ার লো নয়:** গত ৩০ দিনের লো ₹%.2f আগের লো ₹%.2f এর নিচে। ট্রেন্ড এখনো নিচের দিকে ঝুঁকে আছে।" % (hl_recent, hl_old))]),
            ("সাপ্তাহিক চার্ট কী বলছে", ([
                "সাপ্তাহিক চার্টে প্রতি সপ্তাহের একটা ক্যান্ডেল। দৈনিকের ছোট ওঠানামা বাদ যায়, বড় ট্রেন্ড পরিষ্কার দেখা যায়।",
                "শেষ সাপ্তাহিক ক্লোজ ₹%.2f, ১০ সপ্তাহের গড় ₹%.2f, ৩০ সপ্তাহের গড় ₹%.2f।" % (wk["close"], wk["e10"], wk["e30"]),
                ("দাম ৩০ সপ্তাহের গড়ের **ওপরে**, আর গড়টা **ওপরমুখী**। বড় ছবিতে ট্রেন্ড আপনার পক্ষে।" if wk["up"]
                 else "দাম ৩০ সপ্তাহের গড়ের নিচে বা গড়টা নিচমুখী। বড় ছবিতে ট্রেন্ড আপনার পক্ষে নয়, তাই সাবধান।"),
                "চলতি সপ্তাহের ক্যান্ডেল এখনো শেষ হয়নি, শুক্রবার ক্লোজের পর চূড়ান্ত।"] if wk else ["সাপ্তাহিক ডেটা পর্যাপ্ত নয়।"])),
            ("ভলিউম বিশ্লেষণ: ক্রেতা না বিক্রেতা সক্রিয়", vs["lines"]),
            ("ক্যান্ডেলের ভেতরে কী হয়েছিল (%s ক্যান্ডেল দিয়ে)" % ("দৈনিক" if p["weekly"] else "ঘণ্টার"), p["ins"]["lines"]),
            ("চেকলিস্ট: কোন শর্ত মিলেছে", ["%s **%s** (%d নম্বর): %s" % ("✓" if ok else "✗", t_, pts, d) for t_, pts, ok, d in p["checks"]]
             + ["**মোট: %d/১০০।** ৭৫ বা তার বেশি শক্তিশালী, ৫৫ থেকে ৭৪ মাঝারি, তার নিচে দুর্বল।" % p["score"]]),
            ("এই স্টকের নিজের ইতিহাস", ([
                "গত ৫ বছরে এই স্টকে সাপোর্টে এই ধরনের প্যাটার্ন হয়েছিল **%d বার।** তার পরে:" % hs["n"],
                "• পরের দিন সবুজ ক্লোজ: **%d বার (%.0f%%)**" % (hs["green"], 100 * hs["green"] / hs["n"]),
                "• ৭ দিনের মধ্যে ২R লক্ষ্যে আগে পৌঁছেছে: **%d বার (%.0f%%)**" % (hs["target"], 100 * hs["target"] / hs["n"]),
                "• স্টপে আগে লেগেছে: **%d বার (%.0f%%)**, কোনোটাই না: %d বার" % (hs["stop"], 100 * hs["stop"] / hs["n"], hs["none"]),
                "২R লক্ষ্যে লাভ-লোকসান সমান হতে লক্ষ্য আর স্টপের মধ্যে অন্তত ৩৩% বার লক্ষ্য আগে লাগা দরকার।"] if hs["n"] >= 5
                else ["গত ৫ বছরে এই স্টকে এই প্যাটার্ন মাত্র %d বার হয়েছে। নমুনা এত কম যে ইতিহাস দেখে ভরসা করা যায় না।" % hs["n"]])),
            ("ট্রেড পরিকল্পনা", [entry_txt]
             + (["**আজ শুক্রবার:** সোমবারে গ্যাপ-ডাউনের ঝুঁকি থাকে। শুক্রবার রাতে আমেরিকার বাজার আর সপ্তাহান্তের খবর দেখে নিন। সবচেয়ে নিরাপদ হলো সোমবার দাম হাই পার হলে ঢোকা।"] if p["friday"] else [])
             + (plan_lines(q, e, s_, t, cfg, " (ক্যান্ডেলের হাইয়ের সামান্য ওপরে)") if q >= 1 else ["ঝুঁকির বাজেটে একটা শেয়ারও কেনা যায় না। সাইডবারে ঝুঁকি বাড়ান বা এই স্টক বাদ দিন।"])
             + ["স্টপ ক্যান্ডেলের লো-র সামান্য নিচে। **এক্সিট নিয়ম:** %s ক্লোজ ক্যান্ডেলের লো (%s)-র নিচে হলে স্টপের আগেই বেরিয়ে যাবেন: প্যাটার্ন ব্যর্থ।" % ("সাপ্তাহিক" if p["weekly"] else "দৈনিক", rs(p["l"]))]),
            ("কী ভুল হতে পারে", [
                "• কোনো প্যাটার্নই নিশ্চিত নয়। স্কোর বেশি হলেও পরের দিন দাম নামতে পারে।",
                "• খারাপ খবর বা বাজার পতনে সাপোর্টও ভেঙে যায়।",
                "• গ্যাপ-ডাউন হলে স্টপের নিচে বিক্রি হবে, ক্ষতি হিসাবের চেয়ে বেশি হতে পারে।",
                "• ডেটা Yahoo থেকে আসে, বিলম্বিত হতে পারে। কেনার আগে লাইভ চার্ট বোতামে চেপে মিলিয়ে নিন।"]),
        ]
        if p["weekly"]:
            secs = [(t_, ls if t_.startswith(("ক্যান্ডেলের ভেতরে", "ট্রেড পরিকল্পনা")) else [uni(x) for x in ls]) for t_, ls in secs]
        pref = [("সারাংশ", "🔊 সারাংশ"), ("সাপ্তাহিক চার্ট", "🔊 সাপ্তাহিক"), ("ভলিউম", "🔊 ভলিউম"), ("ক্যান্ডেলের ভেতরে", "🔊 ভেতরের বিশ্লেষণ"),
                ("চেকলিস্ট", "🔊 চেকলিস্ট"), ("এই স্টকের নিজের ইতিহাস", "🔊 ইতিহাস"), ("ট্রেড পরিকল্পনা", "🔊 পরিকল্পনা")]
        full = " ".join(t_ + "। " + " ".join(ls) for t_, ls in secs)
        items = [("🔊 পুরোটা শুনুন", full)]
        for t_, ls in secs:
            lb = next((v for k, v in pref if t_.startswith(k)), None)
            if lb:
                items.append((lb, t_ + "। " + " ".join(ls)))
        speaker_multi(items)
        for t_, ls in secs:
            st.markdown("#### " + t_)
            st.markdown("\n\n".join(ls))
        d = p["df45"].reset_index()
        d.columns = ["তারিখ"] + list(d.columns[1:])
        d["রং"] = np.where(d.Close >= d.Open, "সবুজ", "লাল")
        base = alt.Chart(d).encode(x=alt.X("তারিখ:T", title=None), color=alt.Color(
            "রং:N", scale=alt.Scale(domain=["সবুজ", "লাল"], range=["#2a9d3f", "#d33"]), legend=None))
        wick = base.mark_rule().encode(y=alt.Y("Low:Q", scale=alt.Scale(zero=False), title=None), y2="High:Q")
        bars = base.mark_bar(size=5).encode(y="Open:Q", y2="Close:Q")
        lvl = alt.Chart(pd.DataFrame({"y": [sg["lvl"]]})).mark_rule(strokeDash=[4, 4], color="#888").encode(y="y:Q")
        st.markdown("#### " + ("সাপ্তাহিক ক্যান্ডেল চার্ট" if p["weekly"] else "দৈনিক চার্ট"))
        st.altair_chart(alt.layer(wick, bars, lvl).properties(height=240), use_container_width=True)
        st.caption("ধূসর ড্যাশ রেখা: সাপোর্ট লেভেল। শেষ ৪৫ %s ক্যান্ডেল।" % ("সপ্তাহের" if p["weekly"] else "দিনের"))
        if wk:
            wd = pd.DataFrame({"সাপ্তাহিক ক্লোজ": wk["w"].Close, "১০ সপ্তাহের গড়": wk["ema10"], "৩০ সপ্তাহের গড়": wk["ema30"]}).iloc[-52:].reset_index()
            wd.columns = ["তারিখ"] + list(wd.columns[1:])
            wl = wd.melt("তারিখ", var_name="লাইন", value_name="মূল্য")
            st.markdown("#### সাপ্তাহিক চার্ট")
            st.altair_chart(alt.Chart(wl).mark_line().encode(
                x=alt.X("তারিখ:T", title=None), y=alt.Y("মূল্য:Q", scale=alt.Scale(zero=False), title=None),
                color=alt.Color("লাইন:N", legend=alt.Legend(orient="bottom", title=None))).properties(height=220), use_container_width=True)


def grade(score):
    return "শক্তিশালী" if score >= 75 else "মাঝারি" if score >= 55 else "দুর্বল"


LINKS = [
    ("হ্যামার (Hammer)", [("Tapetide", "https://tapetide.com/screener/hammer"),
                          ("Trendlyne", "https://trendlyne.com/fundamentals/screen/5889/hammer-bullish-reversal/")]),
    ("ড্রাগনফ্লাই ডোজি (Dragonfly Doji)", [("Trendlyne", "https://trendlyne.com/fundamentals/screen/5906/dragonfly-doji-bullish-reversal"),
                                          ("5paisa", "https://www.5paisa.com/stock-screener/candlesticks/dragonfly-doji")]),
    ("বুলিশ এনগালফিং (Bullish Engulfing)", [("Tapetide", "https://tapetide.com/screener/bullish-engulfing"),
                                            ("Trendlyne", "https://trendlyne.com/fundamentals/v1/stock-screener/5892/bullish-engulfing-pattern-bullish-reversal")]),
    ("লম্বা নিচের ছায়ার রিজেকশন (Pin Bar)", [("Google", "https://www.google.com/search?q=NSE+pin+bar+candlestick+screener")]),
]


def main():
    st.title("🕯️ ক্যান্ডেল স্ক্যানার")
    st.caption("সাপোর্টে প্রাইস রিজেকশন (হ্যামার, ড্রাগনফ্লাই ডোজি) আর বুলিশ এনগালফিং। দৈনিক ও সাপ্তাহিক চার্ট, ১-৭ দিনের সুইং ট্রেড। শুধু বাছাই করে দেয়, কেনার নিশ্চয়তা দেয় না।")
    with st.sidebar:
        st.header("সেটিংস")
        cfg = {
            "capital": st.number_input("মূলধন (₹)", 1000, 100000000, 100000, 1000),
            "risk_pct": st.number_input("প্রতি ট্রেডে ঝুঁকি (%)", 0.1, 5.0, 1.0, 0.1),
            "max_pos_pct": st.number_input("এক শেয়ারে সর্বোচ্চ (%)", 5, 100, 30, 5),
            "hold_days": st.slider("সর্বোচ্চ হোল্ড (ট্রেডিং দিন)", 1, 7, 7),
            "target_r": st.number_input("টার্গেট (R গুণ)", 1.0, 5.0, 2.0, 0.5),
            "min_turnover_cr": st.number_input("ন্যূনতম গড় লেনদেন (₹ কোটি/দিন)", 0.0, 100.0, 2.0, 1.0),
            "need_trend": st.checkbox("শুধু সাপ্তাহিক ট্রেন্ড ওপরমুখী স্টক", True),
            "detail_n": st.slider("সবচেয়ে ভালো কয়টার বিস্তারিত বিশ্লেষণ", 5, 60, 30, 5),
            "need_inside": st.checkbox("শুধু ভেতরের বিশ্লেষণে মাঝারি বা শক্তিশালী", False),
        }
        min_score = st.slider("ন্যূনতম স্কোর দেখানো", 0, 90, 40, 5)
    with st.expander("প্যাটার্নের নাম ও অন্য সাইটে তালিকা দেখুন"):
        st.markdown("প্রতিটা প্যাটার্ন কোন কোন স্টকে হয়েছে, অন্য সাইটে নিজে দেখতে পারেন। ওই সাইটগুলো সাপোর্টে হয়েছে কি না দেখে না। "
                    "নামগুলো নিচের ঘরে বসিয়ে স্ক্যান করলে এই অ্যাপ সাপোর্ট, ভলিউম ও সাপ্তাহিক ট্রেন্ড যাচাই করে দেবে। সাইটের পাতা বদলে যেতে পারে।")
        for nm, ls in LINKS:
            st.markdown("**" + nm + "**")
            cols = st.columns(len(ls))
            for cc, (lab, url) in zip(cols, ls):
                cc.link_button(lab, url)
    cfg["tf"] = st.radio("টাইম ফ্রেম (কোন ক্যান্ডেলে প্যাটার্ন খুঁজবে)", ["দৈনিক", "সাপ্তাহিক"], horizontal=True)
    wmode = cfg["tf"] == "সাপ্তাহিক"
    lst = st.selectbox("তালিকা", list(NSE_LISTS) + [ALL_KEY])
    names = nse_list(lst)
    if not names:
        st.warning("NSE থেকে এই তালিকা আনা যায়নি (সাইট ক্লাউড থেকে মাঝে মাঝে আটকায়)। নিচে নাম লিখুন বা CSV দিন।")
        if lst == "নিফটি ৫০":
            names = FALLBACK50
            st.info("তাই অনুমানিক নিফটি ৫০ তালিকা (পুরোনো হতে পারে) ব্যবহার হচ্ছে।")
    size = st.selectbox("ব্যাচের মাপ", [100, 200, 300, 500], index=2)
    nb = max(1, math.ceil(len(names) / size))
    labels = ["%d–%d" % (i * size + 1, min((i + 1) * size, len(names))) for i in range(nb)]
    bi = labels.index(st.selectbox("ব্যাচ (%d টা স্টকের মধ্যে)" % len(names), labels)) if names else 0
    typed = st.text_area("স্টক বা ইনডেক্সের নাম (ফাঁকা রাখলে ওপরের ব্যাচ স্ক্যান হবে)", "", placeholder="যেমন: TCS, INFY অথবা NIFTY200")
    up = st.file_uploader("তালিকা না এলে CSV দিন (Symbol নামে কলাম)", type="csv")
    if st.button("স্ক্যান শুরু করুন", type="primary"):
        off, lab = 0, "আপনার দেওয়া তালিকা"
        if typed.strip():
            symbols = parse_names(typed)
        elif up is not None:
            symbols, lab = read_upload(up), "CSV তালিকা"
        else:
            symbols = names[bi * size:(bi + 1) * size]
            off, lab = bi * size, "%s, ব্যাচ %s" % (lst, labels[bi])
        if len(symbols) > 600:
            st.warning("একবারে সর্বোচ্চ ৬০০ স্টক: প্রথম ৬০০ টা নেওয়া হলো।")
            symbols = symbols[:600]
        if not symbols:
            st.error("স্ক্যান করার মতো কোনো স্টক নেই।")
        else:
            run_scan(symbols, cfg, off, lab)
    found = st.session_state.get("found", {})
    if st.session_state.get("scanned"):
        st.success("স্ক্যানিং সম্পন্ন! এ পর্যন্ত %d টা স্টক দেখা হয়েছে, বাছাই হয়েছে %d টা।" % (len(st.session_state["scanned"]), len([q for q in found.values() if q["weekly"] == wmode])))
        t = st.session_state["stats"]
        st.caption("বাদ পড়েছে: ডেটা নেই %d, লেনদেন কম %d, প্যাটার্ন নেই %d, সাপ্তাহিক ট্রেন্ড ওপরমুখী নয় %d।" % (t["no_data"], t["illiquid"], t["no_pattern"], t["no_trend"]))
        st.caption("স্ক্যান হয়েছে: " + "; ".join(dict.fromkeys(st.session_state.get("labels", []))))
        if st.button("সব ফল মুছুন"):
            for k in ("found", "others", "scanned", "stats", "labels"):
                st.session_state.pop(k, None)
            st.rerun()
    shown = sorted([p for p in found.values() if p["weekly"] == wmode and p["score"] >= min_score and (not cfg["need_inside"] or p["ins"]["rank"] >= 2)], key=lambda p: -p["score"])
    if found and not shown:
        st.info("কোনো স্টকের স্কোর %d এর ওপরে নয়। সাইডবারে ন্যূনতম স্কোর কমিয়ে দেখুন।" % min_score)
    if shown:
        st.subheader("🟢 সাপোর্টে তৈরি হওয়া বুলিশ সেটআপ (%d)" % len(shown))
    for p in shown:
        show_stock(p, cfg)
    others = st.session_state.get("others", {})
    if others:
        with st.expander("আরও %d টা স্টকে প্যাটার্ন পাওয়া গেছে (বিস্তারিত ছাড়া)" % len(others)):
            for s, msg in others.items():
                st.write("• %s: %s" % (s, msg))
    st.caption("ডেটা Yahoo Finance (বিলম্বিত হতে পারে)। কোনো স্কোরই লাভের নিশ্চয়তা নয়। আর্থিক পরামর্শ নয়।")


main()
