#!/usr/bin/env python3
"""
ক্রোনোজ: NSE সুইং ট্রেডিং সহায়ক (১-৭ দিনের হোল্ড), এক ফাইলে।
এটা ব্রোকারে কিছু করে না। সিদ্ধান্ত আর ট্রেড আপনার নিজের। আর্থিক পরামর্শ নয়।
চালানো: streamlit run kronos_app.py
"""
import datetime as dt
import email.utils
import json
import math
import os
import re
import xml.etree.ElementTree as ET
from urllib.parse import quote

import altair as alt
import numpy as np
import pandas as pd
import requests
import streamlit as st
import streamlit.components.v1 as components
import yfinance as yf

st.set_page_config(page_title="ক্রোনোজ সুইং", page_icon="📈", layout="centered")
UA = {"User-Agent": "Mozilla/5.0"}
PF = "portfolio.json"
SECTOR_INDEX = {
    "Technology": "^CNXIT", "Healthcare": "^CNXPHARMA", "Financial Services": "^NSEBANK",
    "Consumer Defensive": "^CNXFMCG", "Consumer Cyclical": "^CNXAUTO", "Basic Materials": "^CNXMETAL",
    "Energy": "^CNXENERGY", "Utilities": "^CNXENERGY", "Industrials": "^CNXINFRA",
    "Real Estate": "^CNXREALTY", "Communication Services": "^CNXMEDIA"}
NEG = r"fraud|probe|raid|penalty|default|downgrade|resign|lawsuit|sebi|ban\b|plunge|crash|scam|fine[sd]?\b|recall|loss|slump|tumble|cut"


# ───────────────────────── ডেটা ─────────────────────────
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


@st.cache_data(ttl=1800, show_spinner=False)
def news(name):
    try:
        url = "https://news.google.com/rss/search?q=%s&hl=en-IN&gl=IN&ceid=IN:en" % quote(name + " share")
        root = ET.fromstring(requests.get(url, timeout=8, headers=UA).content)
    except Exception:
        return None
    out, cut = [], dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=7)
    for it in list(root.iter("item"))[:15]:
        try:
            when = email.utils.parsedate_to_datetime(it.findtext("pubDate"))
        except Exception:
            continue
        if when >= cut:
            out.append((it.findtext("title") or "", it.findtext("link") or ""))
    return out


# ───────────────────────── ইন্ডিকেটর ─────────────────────────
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
def find_setups(df, e20, r, sup, a):
    c, last = df.Close, df.iloc[-1]
    s = []
    if c.iloc[-1] > c.iloc[-21:-1].max():
        s.append("২০ দিনের ক্লোজিং হাই ব্রেকআউট")
    if df.Low.iloc[-3:].min() <= sup + 0.5 * a and last.Close > last.Open and c.iloc[-1] > c.iloc[-2]:
        s.append("সাপোর্ট থেকে বাউন্স")
    if c.iloc[-2] < e20.iloc[-2] and c.iloc[-1] > e20.iloc[-1]:
        s.append("২০ দিনের গড় ফিরে দখল")
    if r.iloc[-2] < 35 and c.iloc[-1] > c.iloc[-2]:
        s.append("ওভারসোল্ড থেকে ওঠা")
    return s


def volume_view(df, sup, a):
    avg = df.Volume.iloc[-21:-1].mean()
    near = bool((df.Low.iloc[-5:] <= sup + 0.5 * a).any())
    last5 = df.iloc[-5:]
    down = last5[last5.Close < last5.Open]
    dry = bool(near and len(down) and down.Volume.mean() < 0.8 * avg)
    last = df.iloc[-1]
    ratio = float(last.Volume / avg) if avg else 0.0
    return {"avg": avg, "near": near, "dry": dry, "ratio": ratio,
            "bounce": bool(last.Close > last.Open and ratio > 1.2)}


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


def absorption(df, sup, a, avgv, stress):
    last5 = df.iloc[-5:]
    held = bool((last5.Close >= sup * 0.99).all())
    rng = (last5.High - last5.Low).replace(0, np.nan)
    wick = (np.minimum(last5.Open, last5.Close) - last5.Low) / rng
    pos = (last5.Close - last5.Low) / rng
    absorbed = bool(((wick > 0.5) & (pos > 0.5) & (last5.Volume > 1.3 * avgv)).any())
    if not stress:
        return "no_stress", held, absorbed
    if held and absorbed:
        return "absorbing", held, absorbed
    return ("holding" if held else "weak"), held, absorbed


def monte_carlo(df, entry, stop, target, days, n=3000, seed=19):
    r = df.iloc[-250:]
    pc = r.Close.shift().iloc[1:]
    r = r.iloc[1:]
    H, L, C = (r.High / pc).values, (r.Low / pc).values, (r.Close / pc).values
    idx = np.random.default_rng(seed).integers(0, len(C), size=(n, days))
    p, res = np.full(n, float(entry)), np.zeros(n)
    for d in range(days):
        i = idx[:, d]
        alive = res == 0
        stop_hit = alive & (p * L[i] <= stop)
        tgt_hit = alive & ~stop_hit & (p * H[i] >= target)
        res[stop_hit], res[tgt_hit] = 2, 1
        p = p * C[i]
    pt, ps = (res == 1).mean(), (res == 2).mean()
    R = (target - entry) / (entry - stop)
    even = 1 / (1 + R)
    share = pt / (pt + ps) if pt + ps else 0
    return {"pt": pt * 100, "ps": ps * 100, "pn": (res == 0).mean() * 100, "even": even * 100,
            "edge": (share - even) * 100}


def analyze(sym, cfg, nifty):
    df = hist(sym)
    if df is None:
        return {"sym": sym, "err": "ডেটা পাওয়া যায়নি (NSE টিকার ঠিক আছে? যেমন TATASTEEL, M&M)"}
    c = df.Close
    price, a = float(c.iloc[-1]), float(atr(df).iloc[-1])
    e20, e50, r = ema(c, 20), ema(c, 50), rsi(c)
    sup = float(df.Low.iloc[-30:].min())
    res60 = float(df.High.iloc[-60:].max())
    turn = price * float(df.Volume.iloc[-21:-1].mean()) / 1e7
    m = meta(sym)
    today = dt.date.today()
    blocks, warns, goods = [], [], []

    # ইভেন্ট
    de = (m["earn"] - today).days if m["earn"] else None
    dd = (m["exdiv"] - today).days if m["exdiv"] and m["exdiv"] >= today else None
    if de is None:
        warns.append("কোয়ার্টারলি রেজাল্টের তারিখ জানা যায়নি: কোম্পানির সাইটে দেখে নিন")
    elif de <= cfg["hold_days"]:
        blocks.append("রেজাল্ট %d দিনের মধ্যে (%s): হোল্ডের সময়েই পড়ছে" % (de, m["earn"]))
    elif de <= 14:
        warns.append("রেজাল্ট %d দিন পরে (%s)" % (de, m["earn"]))
    else:
        goods.append("২ সপ্তাহের মধ্যে রেজাল্ট নেই")
    if dd is not None and dd <= 14:
        warns.append("লভ্যাংশের এক্স-ডেট %d দিন পরে (%s): সেদিন দাম সেই পরিমাণ কমে" % (dd, m["exdiv"]))

    # সেক্টর
    sec = sector_view(m["sector"])
    if sec["stance"] == "bearish":
        (blocks if c.iloc[-1] < e50.iloc[-1] else warns).append("সেক্টর (%s) বিয়ারিশ" % sec["idx"])
    elif sec["stance"] == "bullish":
        goods.append("সেক্টর (%s) বুলিশ" % sec["idx"])
    elif sec["stance"] == "unknown":
        warns.append("সেক্টরের তথ্য মেলেনি")

    # ভলিউম
    vol = volume_view(df, sup, a)
    if vol["dry"]:
        goods.append("সাপোর্টে সেলিং ভলিউম শুকিয়েছে")
    if vol["bounce"]:
        goods.append("বাউন্সে ভলিউম গড়ের %.1f গুণ" % vol["ratio"])
    if vol["near"] and not vol["dry"] and not vol["bounce"]:
        warns.append("সাপোর্টের কাছে, কিন্তু ভলিউমে পরিষ্কার সংকেত নেই")

    # খবর ও প্যানিক
    items = news(m["name"])
    bad = [(t, l) for t, l in (items or []) if re.search(NEG, t, re.I)]
    mkt_drop = bool(nifty is not None and (nifty.Close.iloc[-1] / nifty.Close.iloc[-4] - 1 < -0.015
                                           or nifty.Close.iloc[-1] / nifty.Close.iloc[-2] - 1 < -0.01))
    pan, held, absorbed = absorption(df, sup, a, float(df.Volume.iloc[-21:-1].mean()), bool(bad) or mkt_drop)
    if items is None:
        warns.append("খবর আনা যায়নি")
    if pan == "weak":
        blocks.append("খারাপ খবর/বাজার পতনের মধ্যে সাপোর্ট ধরে রাখতে পারেনি")
    elif pan == "absorbing":
        goods.append("প্যানিকের মধ্যেও সাপোর্ট ধরে রেখেছে, বড় ক্রেতা বিক্রি শুষে নিচ্ছে")
    elif pan == "holding":
        warns.append("সাপোর্ট ধরে আছে, কিন্তু শোষণের পরিষ্কার ক্যান্ডেল নেই")
    if len(bad) >= 3:
        blocks.append("গত ৭ দিনে ৩টি+ ক্ষতিকর খবর")
    elif bad:
        warns.append("গত ৭ দিনে %d টি সন্দেহজনক খবর" % len(bad))

    # পরিকল্পনা
    entry = tick(price * 1.001, up=True)
    stop = tick(sup - 0.5 * a)
    if entry - stop > 2.5 * a:
        stop = tick(entry - 2.5 * a)
    if stop >= entry - 0.5 * a:
        stop = tick(entry - a)
    risk = round(entry - stop, 2)
    target = tick(entry + cfg["target_r"] * risk, up=True)
    budget = cfg["capital"] * cfg["risk_pct"] / 100
    qty = int(min(budget // risk, cfg["capital"] * cfg["max_pos_pct"] / 100 // entry)) if risk > 0 else 0
    mc = monte_carlo(df, entry, stop, target, cfg["hold_days"])
    if target - entry > 1.3 * math.sqrt(cfg["hold_days"]) * a:
        warns.append("টার্গেট %d দিনের জন্য একটু দূরে (ATR অনুযায়ী)" % cfg["hold_days"])
    if entry < res60 < target:
        warns.append("টার্গেটের আগে ₹%.2f-এ প্রতিরোধ আছে" % res60)
    if mc["edge"] < 0:
        blocks.append("টার্গেট আগে ছোঁয়ার চান্স ব্রেক-ইভেন (%.0f%%) এর নিচে" % mc["even"])
    if qty < 1:
        blocks.append("ঝুঁকির বাজেটে একটা শেয়ারও কেনা যায় না")
    if turn < cfg["min_turnover_cr"]:
        blocks.append("লেনদেন কম (গড় ₹%.1f কোটি/দিন)" % turn)

    setups = find_setups(df, e20, r, sup, a)
    r_now = float(r.iloc[-1])
    trig = bool(setups) and (vol["bounce"] or vol["dry"] or vol["ratio"] >= 1.2) and r_now < 75
    code = "SKIP" if blocks else "ENTER" if trig else "WAIT"
    chart = pd.DataFrame({"দাম": c.iloc[-90:], "EMA20": e20.iloc[-90:], "EMA50": e50.iloc[-90:]})
    return dict(sym=sym, name=m["name"], sector=m["sector"], price=price, atr=a, rsi=r_now, sup=sup, res=res60,
                setups=setups, vol=vol, sec=sec, pan=pan, bad=bad, blocks=blocks, warns=warns, goods=goods,
                entry=entry, stop=stop, target=target, risk=risk, qty=qty, mc=mc, code=code, chart=chart,
                date=df.index[-1].date(), vs=volume_story(df))


# ───────────────────────── আওয়াজ, ভলিউম, প্যাটার্ন ─────────────────────────
SPK = """<button id="b" style="font-size:16px;padding:6px 14px;border:1px solid #bbb;border-radius:8px;background:#fff;color:#222">🔊 শুনুন</button>
<script>
const b=document.getElementById('b'),T=__T__;let on=false;
function stop(){speechSynthesis.cancel();on=false;b.textContent='🔊 শুনুন';}
b.onclick=()=>{
 if(on){stop();return;}
 speechSynthesis.cancel();
 const parts=T.match(/[^।.!?]+[।.!?]?/g)||[T];
 const v=speechSynthesis.getVoices().find(x=>x.lang&&x.lang.toLowerCase().startsWith('bn'));
 on=true;b.textContent='⏹ থামান';
 parts.forEach((p,i)=>{const u=new SpeechSynthesisUtterance(p.trim());u.lang='bn-IN';u.rate=0.95;if(v)u.voice=v;
  if(i===parts.length-1)u.onend=()=>{on=false;b.textContent='🔊 শুনুন'};speechSynthesis.speak(u);});
};
</script>"""


def clean(t):
    t = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", t)
    t = re.sub(r"[*_#`•]", "", t)
    t = re.sub(r"₹\s*([\d,]+(?:\.\d+)?)", r"\1 টাকা", t)
    for a, b in (("%", " শতাংশ"), ("≈", "প্রায় "), ("×", " গুণ "), ("÷", " ভাগ "), ("−", " বিয়োগ "),
                 ("✓", "হ্যাঁ "), ("✗", "না "), ("⚠️", ""), ("✅", ""), ("⛔", ""), ("⏳", "")):
        t = t.replace(a, b)
    return re.sub(r"\s+", " ", t).strip()


def speaker(text):
    components.html(SPK.replace("__T__", json.dumps(clean(text))), height=46)


def section(title, lines):
    st.markdown("#### " + title)
    st.markdown("\n\n".join(lines))
    speaker(title + "। " + " ".join(lines))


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


def history(X, n):
    """এই স্টকে আগে সাপোর্টে এই প্যাটার্ন হওয়ার পর কী হয়েছিল (৭ দিন, ২R টার্গেট, স্টপ আগে ধরা)।"""
    res, last = [], -9
    for i in range(210, n - 7):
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


def pattern_report(sym, cfg, nifty):
    df = hist5(sym)
    if df is None:
        return {"sym": sym, "err": "ডেটা পাওয়া যায়নি বা ইতিহাস কম (কমপক্ষে ১ বছরের ডেটা লাগে)"}
    X, n = arrays(df), len(df)
    ist = dt.datetime.utcnow() + dt.timedelta(hours=5, minutes=30)
    last_d = df.index[-1].date()
    live = last_d == ist.date() and ist.weekday() < 5 and (ist.hour, ist.minute) < (15, 30)
    sig, j = None, n - 1
    for back in (0, 1):
        sig = signal(X, n - 1 - back)
        if sig:
            j = n - 1 - back
            break
    price = float(X["C"][-1])
    if not sig:
        return {"sym": sym, "none": True, "price": price, "date": last_d}
    o, h, l, c, a = (float(X[k][j]) for k in ("O", "H", "L", "C", "A"))
    rng = max(h - l, 1e-9)
    body, lw, upw = abs(c - o), min(o, c) - l, h - max(o, c)
    vs = volume_story(df.iloc[:j + 1])
    m = meta(sym)
    de = (m["earn"] - dt.date.today()).days if m["earn"] else None
    sec = sector_view(m["sector"])
    mkt_bad = bool(nifty is not None and nifty.Close.iloc[-1] / nifty.Close.iloc[-6] - 1 < -0.02)
    r_now, r_prev = float(X["R"][j]), float(X["R"][j - 1])
    e200 = X["E200"][j]
    trend_ok = bool(c > e200) if e200 == e200 else bool(X["E50"][j] > X["E50"][j - 5])
    sr = vs["sr"]
    names = " + ".join(x for x in (sig["kind"], "এনগালফিং" if sig["eng"] else None) if x)
    checks = [
        ("ক্যান্ডেল প্যাটার্ন", 25, True, names + (" (আগের ক্যান্ডেলের হাইয়ের ওপরেও ক্লোজ: আরও শক্ত)" if sig["strong"] else "")),
        ("সাপোর্টে হয়েছে", 20, True, "%s (₹%.2f)%s" % (sig["level"], sig["lvl"], " এর নিচে নেমে ওপরে ক্লোজ করেছে: ফাঁদ ভেঙে ঘুরে দাঁড়ানো, বেশ শক্ত সংকেত" if sig["under"] else " ছুঁয়ে ফিরেছে")),
        ("আগে পতন ছিল", 10, sig["fall"], "গত ৫ দিনে নেমেছে, তাই ঘুরে ওঠার মানে আছে" if sig["fall"] else "আগে পরিষ্কার পতন ছিল না, ঘুরে ওঠার মানে কম"),
        ("ভলিউমে ক্রেতার জোর", 15, bool(vs["green"] and vs["ratio"] >= 1.3), "ভলিউম গড়ের %.1f গুণ%s" % (vs["ratio"], "" if vs["green"] and vs["ratio"] >= 1.3 else " (সবুজ ক্যান্ডেলে ১.৩ গুণ বা বেশি চাই)")),
        ("নামার সময় বিক্রি শুকিয়েছিল", 10, bool(sr is not None and sr < 0.9), "নামার দিনের ভলিউম গড়ের %.1f গুণ" % sr if sr is not None else "গত ৫ দিনে লাল ক্যান্ডেল ছিল না"),
        ("RSI নিচু থেকে ঘুরছে", 5, bool(r_now < 45 and r_now > r_prev), "RSI %.0f (আগের দিন %.0f)" % (r_now, r_prev)),
        ("বড় ট্রেন্ড ওপরমুখী", 5, trend_ok, "দাম ২০০ দিনের গড়ের ওপরে" if trend_ok else "দাম বড় ট্রেন্ডের নিচে, উল্টো স্রোতে সাঁতার"),
        ("বাজার ও সেক্টর বিয়ারিশ নয়", 5, (not mkt_bad) and sec["stance"] != "bearish", "নিফটি ৫ দিনে ২%% এর বেশি পড়েনি, সেক্টর %s" % STANCE[sec["stance"]] if not mkt_bad else "নিফটি গত ৫ দিনে ২% এর বেশি পড়েছে"),
        ("এই সপ্তাহে রেজাল্ট নেই", 5, bool(de is not None and de > cfg["hold_days"]), "রেজাল্ট %d দিন পরে" % de if de is not None else "রেজাল্টের তারিখ জানা যায়নি, নিজে দেখে নিন"),
    ]
    score = sum(p for _, p, ok, _ in checks if ok)
    entry = tick(h * 1.001, up=True)
    stop = tick(sig["lo"] - 0.25 * a)
    risk = round(entry - stop, 2)
    target = tick(entry + cfg["target_r"] * risk, up=True)
    qty = int(min(cfg["capital"] * cfg["risk_pct"] / 100 // risk, cfg["capital"] * cfg["max_pos_pct"] / 100 // entry)) if risk > 0 else 0
    return dict(sym=sym, name=m["name"], sig=sig, names=names, day="আজকের" if j == n - 1 else "গতকালের", date=df.index[j].date(),
                price=price, o=o, h=h, l=l, c=c, rng=rng, body=body, lw=lw, up=upw, vs=vs, checks=checks, score=score,
                hist=history(X, n), entry=entry, stop=stop, target=target, risk=risk, qty=qty, live=live,
                friday=ist.weekday() == 4, df=df.iloc[-45:])


# ───────────────────────── পোর্টফোলিও ─────────────────────────
def pf_load():
    try:
        with open(PF, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"positions": [], "closed": []}


def pf_save(d):
    with open(PF, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)


def pf_add(sym, qty, entry, sl, t1):
    d = pf_load()
    sym = sym.upper().replace(".NS", "")
    if any(p["symbol"] == sym for p in d["positions"]):
        return "%s আগে থেকেই আছে" % sym
    d["positions"].append({"symbol": sym, "qty": float(qty), "entry": float(entry), "sl": float(sl),
                           "t1": float(t1) if t1 else None, "date": dt.date.today().isoformat()})
    pf_save(d)
    return None


def pf_close(sym, px):
    d = pf_load()
    p = next((x for x in d["positions"] if x["symbol"] == sym), None)
    if not p:
        return None
    pnl = (float(px) - p["entry"]) * p["qty"]
    d["positions"].remove(p)
    d["closed"].append({"symbol": sym, "pnl": round(pnl, 2), "exit": float(px), "date": dt.date.today().isoformat()})
    pf_save(d)
    return pnl


def pf_tab(cfg):
    d = pf_load()
    if not d["positions"]:
        st.info("কোনো খোলা পজিশন নেই")
    for p in d["positions"]:
        df = hist(p["symbol"])
        last = float(df.Close.iloc[-1]) if df is not None else None
        held = int(np.busday_count(dt.date.fromisoformat(p["date"]), dt.date.today()))
        st.markdown("**%s** · %g শেয়ার @ ₹%s · %d দিন" % (p["symbol"], p["qty"], p["entry"], held))
        if last:
            pnl = (last - p["entry"]) * p["qty"]
            st.write("এখন ₹%.2f · লাভ/লোকসান ₹%.0f (%+.2f%%) · স্টপ ₹%s" % (last, pnl, (last / p["entry"] - 1) * 100, p["sl"]))
            if last <= p["sl"]:
                st.error("স্টপ ছুঁয়েছে: পরিকল্পনা অনুযায়ী বেরোন")
            if p.get("t1") and last >= p["t1"]:
                st.success("টার্গেট ছুঁয়েছে: অর্ধেক বিক্রি, বাকিটার স্টপ এন্ট্রিতে সরান")
        if held >= cfg["hold_days"]:
            st.warning("%d ট্রেডিং দিন পূর্ণ: সময়ের স্টপ, বেরোনোর কথা" % cfg["hold_days"])
        c1, c2 = st.columns([2, 1])
        px = c1.number_input("বিক্রির দাম", min_value=0.0, value=float(last or p["entry"]), key="px_" + p["symbol"])
        if c2.button("বন্ধ করুন", key="cl_" + p["symbol"]):
            st.success("বন্ধ। লাভ/লোকসান ₹%.2f" % pf_close(p["symbol"], px))
            st.rerun()
        st.divider()
    with st.expander("হাতে পজিশন যোগ করুন"):
        s = st.text_input("সিম্বল", key="a_s")
        q = st.number_input("শেয়ার", min_value=1, value=1, key="a_q")
        e = st.number_input("এন্ট্রি দাম", min_value=0.0, key="a_e")
        sl = st.number_input("স্টপ", min_value=0.0, key="a_sl")
        t = st.number_input("টার্গেট ১", min_value=0.0, key="a_t")
        if st.button("যোগ করুন") and s and e > 0 and 0 < sl < e:
            err = pf_add(s, q, e, sl, t)
            st.error(err) if err else st.rerun()
    if d["closed"]:
        tot = sum(x["pnl"] for x in d["closed"])
        st.caption("বন্ধ ট্রেড %d টি, মোট লাভ/লোকসান ₹%.0f" % (len(d["closed"]), tot))
    st.download_button("পোর্টফোলিও ব্যাকআপ (JSON)", json.dumps(d, ensure_ascii=False), "portfolio.json")
    up = st.file_uploader("ব্যাকআপ ফেরত আনুন", type="json")
    if up is not None and st.button("রিস্টোর"):
        pf_save(json.load(up))
        st.rerun()
    st.caption("Streamlit Cloud রিবুট হলে ফাইল মুছে যায়: নিয়মিত ব্যাকআপ নিন।")


# ───────────────────────── দেখানো ─────────────────────────
LABEL = {"ENTER": "✅ এন্ট্রির মতো", "WAIT": "⏳ অপেক্ষা", "SKIP": "⛔ বাদ"}
STANCE = {"bullish": "বুলিশ", "bearish": "বিয়ারিশ", "neutral": "নিরপেক্ষ", "unknown": "অজানা"}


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


def show(r, cfg):
    if r.get("err"):
        st.error("%s: %s" % (r["sym"], r["err"]))
        return
    q, e, s_, t, mc = r["qty"], r["entry"], r["stop"], r["target"], r["mc"]
    days = cfg["hold_days"]
    with st.expander("%s  %s  %s" % (LABEL[r["code"]], r["sym"], rs(r["price"])), expanded=r["code"] == "ENTER"):
        st.caption("%s · %s · ডেটা %s পর্যন্ত" % (r["name"], r["sector"] or "সেক্টর অজানা", r["date"]))
        if r["code"] == "SKIP":
            vt = "রায়: এখন কেনার মতো নয়। কারণ: " + "। ".join(r["blocks"])
            st.error("**রায়: এখন কেনার মতো নয়।** কারণ:\n\n" + "\n\n".join("• " + x for x in r["blocks"]))
        elif r["code"] == "ENTER":
            vt = "রায়: কেনার মতো অবস্থা। ধরা পড়েছে: " + ", ".join(r["setups"])
            st.success("**রায়: কেনার মতো অবস্থা।** ধরা পড়েছে: " + ", ".join(r["setups"]))
        else:
            rest = "কোনো বড় বাধা নেই, কিন্তু কেনার পরিষ্কার সংকেত, যেমন সাপোর্ট থেকে ওঠা বা ব্রেকআউট, সঙ্গে ভলিউম বাড়া, এখনো আসেনি।"
            vt = "রায়: এখনই না, অপেক্ষা করুন। " + rest
            st.warning("**রায়: এখনই না, অপেক্ষা করুন।** " + rest)
        speaker(vt)
        if q >= 1:
            note = " (নিচের হিসাব শুধু দেখানোর জন্য, কেনার পরামর্শ নয়)" if r["code"] == "SKIP" else ""
            section("কিনলে হিসাবটা কেমন হতো" + note, plan_lines(q, e, s_, t, cfg))
        share = mc["pt"] / (mc["pt"] + mc["ps"]) * 100 if mc["pt"] + mc["ps"] else 0
        R = (t - e) / (e - s_) if e > s_ else 0
        section("গত ১ বছরের ওঠানামা দিয়ে পরীক্ষা (%d দিনের হোল্ড)" % days, [
            "ট্রেডটা ১০০ বার নিলে সম্ভবত:",
            "• **%.0f বার** লক্ষ্যে আগে পৌঁছাত (লাভ)" % mc["pt"],
            "• **%.0f বার** স্টপে আগে লাগত (লোকসান)" % mc["ps"],
            "• **%.0f বার** কোনোটাই হতো না, %d দিন পরে বেরোতে হতো" % (mc["pn"], days),
            "লক্ষ্য স্টপের %.1f গুণ দূরে, তাই যে ট্রেডগুলো শেষ হয় (লক্ষ্য বা স্টপে), তার অন্তত **%.0f%%** এ লক্ষ্য আগে লাগা দরকার, "
            "না হলে দীর্ঘমেয়াদে লোকসান। এখানে লেগেছে **%.0f%%**: %s।" % (R, mc["even"], share, "যথেষ্ট" if share >= mc["even"] else "কম"),
        ])
        section("ভলিউম বিশ্লেষণ: ক্রেতা না বিক্রেতা সক্রিয়", r["vs"]["lines"])
        section("বাজারের অবস্থা", [
            "• **সাপোর্ট %s:** এর কাছে এসে দাম আগে ঘুরে উঠেছে। নিচে ভাঙলে সাধারণত আরও পড়ে।" % rs(r["sup"]),
            "• **প্রতিরোধ %s:** ওপরে উঠতে এখানে বাধা পায়।" % rs(r["res"]),
            "• **RSI %.0f:** ৩০-এর নিচে মানে অতিরিক্ত বিক্রি হয়েছে, ৭০-এর ওপরে মানে অতিরিক্ত কেনা হয়েছে।" % r["rsi"],
            "• **সেক্টর:** %s" % STANCE[r["sec"]["stance"]],
        ])
        if r["warns"]:
            section("⚠️ সাবধান", ["• " + x for x in r["warns"]])
        if r["goods"]:
            section("✅ ভালো দিক", ["• " + x for x in r["goods"]])
        if r["bad"]:
            section("সন্দেহজনক খবর (গত ৭ দিন)", ["• [%s](%s)" % (tt, l) for tt, l in r["bad"][:3]])
        cd = r["chart"].reset_index()
        cd.columns = ["তারিখ"] + list(cd.columns[1:])
        long = cd.melt("তারিখ", var_name="লাইন", value_name="মূল্য")
        line = alt.Chart(long).mark_line().encode(
            x=alt.X("তারিখ:T", title=None), y=alt.Y("মূল্য:Q", scale=alt.Scale(zero=False), title=None),
            color=alt.Color("লাইন:N", legend=alt.Legend(orient="bottom", title=None)))
        lv = pd.DataFrame({"মূল্য": [s_, e, t], "নাম": ["স্টপ", "এন্ট্রি", "লক্ষ্য"]})
        rules = alt.Chart(lv).mark_rule(strokeDash=[4, 4]).encode(
            y=alt.Y("মূল্য:Q", scale=alt.Scale(zero=False)),
            color=alt.Color("নাম:N", scale=alt.Scale(domain=["স্টপ", "এন্ট্রি", "লক্ষ্য"], range=["#d33", "#888", "#2a2"]),
                            legend=alt.Legend(orient="bottom", title=None)))
        st.altair_chart(alt.layer(line, rules).resolve_scale(color="independent").properties(height=260), use_container_width=True)
        if r["code"] != "SKIP" and q >= 1 and st.button("পোর্টফোলিওতে যোগ (কেনার পর)", key="add_" + r["sym"]):
            err = pf_add(r["sym"], q, e, s_, t)
            st.error(err) if err else st.success("যোগ হয়েছে")


GLOSS = """**এন্ট্রি:** যে দামে কিনবেন।

**স্টপ:** দাম এর নিচে নামলে বিক্রি করে বেরোবেন, ক্ষতি আটকাতে।

**লক্ষ্য:** দাম এখানে পৌঁছালে বিক্রি করে লাভ তুলবেন।

**প্রতি শেয়ারে ঝুঁকি:** এন্ট্রি − স্টপ।

**কয়টা শেয়ার:** এক স্টকের কয়টা শেয়ার কিনবেন। ঝুঁকির সীমা ÷ প্রতি শেয়ারে ঝুঁকি, নিচে ধরে।

**সর্বোচ্চ ক্ষতি:** স্টপে লাগলে মোট কত টাকা যাবে।

**R:** ঝুঁকির কত গুণ লাভের লক্ষ্য। ২R মানে লক্ষ্য স্টপের দ্বিগুণ দূরে।

**ব্রেক-ইভেন:** লাভ-লোকসান সমান হতে লক্ষ্য কতবার আগে লাগা দরকার।

**সাপোর্ট/প্রতিরোধ:** নিচের/ওপরের যে দামে দাম আগে আটকেছে।

**RSI:** ৩০-এর নিচে অতিরিক্ত বিক্রি, ৭০-এর ওপরে অতিরিক্ত কেনা।

**ভলিউম:** ওই দিন কয়টা শেয়ার হাতবদল হয়েছে। বেশি ভলিউমের চাল ভরসাযোগ্য।

**প্রাইস রিজেকশন:** দাম নিচে গিয়ে ক্রেতাদের ঠেলায় ফিরে এসেছে। হ্যামার ও ড্রাগনফ্লাই ডোজি এর উদাহরণ।

**বুলিশ এনগালফিং:** সবুজ ক্যান্ডেল আগের লাল ক্যান্ডেলকে ঢেকে দিয়েছে।

**অ্যাক্যুমুলেশন:** বড় ক্রেতারা চুপচাপ জমা করছে।"""


def grade(score):
    return "শক্তিশালী" if score >= 75 else "মাঝারি" if score >= 55 else "দুর্বল"


def show_pattern(p, cfg):
    sg, vs, hs = p["sig"], p["vs"], p["hist"]
    with st.expander("%s %s · স্কোর %d/১০০ (%s) · %s" % (p["sym"], rs(p["price"]), p["score"], grade(p["score"]), p["names"]),
                     expanded=p["score"] >= 75):
        st.caption("%s · %s ক্যান্ডেল (%s)" % (p["name"], p["day"], p["date"]))
        if p["live"]:
            st.warning("বাজার এখনো খোলা: আজকের ক্যান্ডেল ক্লোজ পর্যন্ত বদলাতে পারে। বিকেল ৩:২০-র পরে দেখলে ভরসা বেশি।")
        section("সারাংশ", [
            "**%s ক্যান্ডেলে %s ধরা পড়েছে, সাপোর্টে (%s)।**" % (p["day"], p["names"], sg["level"]),
            "স্কোর **%d/১০০: %s।** নিচের ৯টা শর্তের মধ্যে যেগুলো মিলেছে তার নম্বর যোগ করে এই স্কোর। এটা সম্ভাবনা বাড়ানোর হিসাব, নিশ্চয়তা নয়।" % (p["score"], grade(p["score"])),
        ])
        ex = [EXPL[sg["kind"]]] if sg["kind"] in EXPL else []
        if sg["eng"]:
            ex.append(EXPL["এনগালফিং"])
        rng = p["rng"]
        section("ক্যান্ডেলটা কী বলছে", ex + [
            "**মাপজোখ:** দিনের রেঞ্জ ₹%.2f (হাই %s, লো %s)। নিচের ছায়া রেঞ্জের **%.0f%%**, বডি **%.0f%%**, ওপরের ছায়া **%.0f%%**। ক্লোজ দিনের লো থেকে রেঞ্জের **%.0f%%** ওপরে।"
            % (rng, rs(p["h"]), rs(p["l"]), 100 * p["lw"] / rng, 100 * p["body"] / rng, 100 * p["up"] / rng, 100 * (p["c"] - p["l"]) / rng),
            "নিচের ছায়া যত লম্বা আর ক্লোজ যত ওপরে, ক্রেতাদের জোর তত বেশি।",
        ])
        section("সাপোর্ট কোথায়", [
            "**%s:** ₹%.2f। সাপোর্ট মানে যে দামে এসে দাম আগে বারবার ঘুরে উঠেছে।" % (sg["level"], sg["lvl"]),
            ("ক্যান্ডেলের লো এই লেভেলের **নিচে** নেমেও ক্লোজ ওপরে হয়েছে: বিক্রেতাদের ফাঁদ ভেঙে গেছে, যারা স্টপ ধরে বেচছিল তারা আটকা পড়েছে। এটা বেশ শক্ত সংকেত।"
             if sg["under"] else "ক্যান্ডেলের লো এই লেভেল ছুঁয়ে ফিরে এসেছে।"),
        ])
        section("ভলিউম বিশ্লেষণ: ক্রেতা না বিক্রেতা সক্রিয়", vs["lines"])
        section("চেকলিস্ট: ৯টা শর্তের কোনটা মিলেছে", [
            "%s **%s** (%d নম্বর): %s" % ("✓" if ok else "✗", t, pts, d) for t, pts, ok, d in p["checks"]
        ] + ["**মোট: %d/১০০।** ৭৫ বা তার বেশি শক্তিশালী, ৫৫ থেকে ৭৪ মাঝারি, তার নিচে দুর্বল।" % p["score"]])
        if hs["n"] >= 5:
            hl = ["গত ৫ বছরে এই স্টকে সাপোর্টে এই ধরনের প্যাটার্ন হয়েছিল **%d বার।** তার পরে:" % hs["n"],
                  "• পরের দিন সবুজ ক্লোজ: **%d বার (%.0f%%)**" % (hs["green"], 100 * hs["green"] / hs["n"]),
                  "• ৭ দিনের মধ্যে ২R লক্ষ্যে আগে পৌঁছেছে: **%d বার (%.0f%%)**" % (hs["target"], 100 * hs["target"] / hs["n"]),
                  "• স্টপে আগে লেগেছে: **%d বার (%.0f%%)**, কোনোটাই না: %d বার" % (hs["stop"], 100 * hs["stop"] / hs["n"], hs["none"]),
                  "২R লক্ষ্যে লাভ-লোকসান সমান হতে লক্ষ্য আর স্টপের মধ্যে অন্তত ৩৩% বার লক্ষ্য আগে লাগা দরকার।"]
        else:
            hl = ["গত ৫ বছরে এই স্টকে এই প্যাটার্ন মাত্র %d বার হয়েছে। নমুনা এত কম যে ইতিহাস দেখে ভরসা করা যায় না।" % hs["n"]]
        section("এই স্টকের নিজের ইতিহাস", hl)
        q, e, s_, t = p["qty"], p["entry"], p["stop"], p["target"]
        wk = ["**কিভাবে ঢুকবেন:** ক্যান্ডেল দেখেই কিনবেন না। **পরের দিন দাম এই ক্যান্ডেলের হাই (%s) পার করলে তবেই** কিনবেন। পার না করলে ট্রেড বাদ। "
              "এতে ভুল সংকেত অনেক কমে।" % rs(p["h"])]
        if p["friday"]:
            wk.append("**আজ শুক্রবার:** সোমবারে গ্যাপ-ডাউনের ঝুঁকি থাকে। শুক্রবার রাতে আমেরিকার বাজার আর সপ্তাহান্তের খবর দেখে নিন। "
                      "সবচেয়ে নিরাপদ হলো সোমবার দাম হাই পার হলে ঢোকা।")
        section("ট্রেড পরিকল্পনা", wk + (plan_lines(q, e, s_, t, cfg, " (ক্যান্ডেলের হাইয়ের সামান্য ওপরে)") if q >= 1 else
                                         ["ঝুঁকির বাজেটে একটা শেয়ারও কেনা যায় না। সাইডবারে ঝুঁকি বাড়ান বা এই স্টক বাদ দিন।"])
                + ["স্টপ ক্যান্ডেলের লো-র সামান্য নিচে। দাম এর নিচে গেলে প্যাটার্ন ব্যর্থ, তাই বেরিয়ে যাবেন।"])
        section("কী ভুল হতে পারে", [
            "• কোনো প্যাটার্নই নিশ্চিত নয়। স্কোর বেশি হলেও পরের দিন দাম নামতে পারে।",
            "• খারাপ খবর বা বাজার পতনে সাপোর্টও ভেঙে যায়।",
            "• গ্যাপ-ডাউন হলে স্টপের নিচে বিক্রি হবে, ক্ষতি হিসাবের চেয়ে বেশি হতে পারে।",
            "• ডেটা Yahoo থেকে আসে, বিলম্বিত হতে পারে। কেনার আগে ব্রোকারে লাইভ চার্ট মিলিয়ে নিন।",
        ])
        d = p["df"].reset_index()
        d.columns = ["তারিখ"] + list(d.columns[1:])
        d["রং"] = np.where(d.Close >= d.Open, "সবুজ", "লাল")
        base = alt.Chart(d).encode(x=alt.X("তারিখ:T", title=None), color=alt.Color(
            "রং:N", scale=alt.Scale(domain=["সবুজ", "লাল"], range=["#2a9d3f", "#d33"]), legend=None))
        wick = base.mark_rule().encode(y=alt.Y("Low:Q", scale=alt.Scale(zero=False), title=None), y2="High:Q")
        bars = base.mark_bar(size=5).encode(y="Open:Q", y2="Close:Q")
        lvl = alt.Chart(pd.DataFrame({"y": [sg["lvl"]]})).mark_rule(strokeDash=[4, 4], color="#888").encode(y="y:Q")
        st.altair_chart(alt.layer(wick, bars, lvl).properties(height=260), use_container_width=True)
        st.caption("ধূসর ড্যাশ রেখা: সাপোর্ট লেভেল। শেষ ৪৫ দিনের ক্যান্ডেল।")
        if q >= 1 and st.button("পোর্টফোলিওতে যোগ (কেনার পর)", key="padd_" + p["sym"]):
            err = pf_add(p["sym"], q, e, s_, t)
            st.error(err) if err else st.success("যোগ হয়েছে")


def pattern_tab(cfg):
    st.markdown("সাপোর্টের কাছে **প্রাইস রিজেকশন** (হ্যামার, ড্রাগনফ্লাই ডোজি) বা **বুলিশ এনগালফিং** খোঁজে, আর ভলিউম ও আরও ৭টা শর্ত মিলিয়ে ০-১০০ স্কোর দেয়।")
    txt = st.text_area("NSE স্টক (কমা দিয়ে)", "TCS, INFY, TATASTEEL", key="ptxt")
    if st.button("প্যাটার্ন খুঁজুন", type="primary", key="pbtn"):
        syms = list(dict.fromkeys(s.strip().upper().replace(".NS", "") for s in re.split(r"[,\s]+", txt) if s.strip()))
        nifty, out, bar = hist("^NSEI", 30), [], st.progress(0.0)
        for i, s in enumerate(syms):
            bar.progress(i / max(len(syms), 1), text="খোঁজা হচ্ছে: " + s)
            try:
                out.append(pattern_report(s, cfg, nifty))
            except Exception as e:
                out.append({"sym": s, "err": "ত্রুটি: %s" % e})
        bar.empty()
        st.session_state["pres"] = out
    res = st.session_state.get("pres", [])
    found = sorted([p for p in res if not p.get("none") and not p.get("err")], key=lambda p: -p["score"])
    if res and not found:
        st.info("আজ বা গতকালের ক্যান্ডেলে সাপোর্টে কোনো প্যাটার্ন পাওয়া যায়নি।")
    for p in found:
        show_pattern(p, cfg)
    rest = [p for p in res if p.get("none") or p.get("err")]
    if rest:
        st.markdown("**প্যাটার্ন পাওয়া যায়নি:**")
        for p in rest:
            st.write("• %s: %s" % (p["sym"], p["err"] if p.get("err") else "আজ বা গতকাল সাপোর্টে কোনো প্যাটার্ন নেই"))
    st.caption("ডেটা Yahoo Finance। কোনো স্কোরই লাভের নিশ্চয়তা নয়। আর্থিক পরামর্শ নয়।")


def main():
    st.title("📈 ক্রোনোজ সুইং")
    with st.sidebar:
        st.header("সেটিংস")
        cfg = {
            "capital": st.number_input("মূলধন (₹)", 1000, 100000000, 100000, 1000),
            "risk_pct": st.number_input("প্রতি ট্রেডে ঝুঁকি (%)", 0.1, 5.0, 1.0, 0.1),
            "max_pos_pct": st.number_input("এক শেয়ারে সর্বোচ্চ (%)", 5, 100, 30, 5),
            "hold_days": st.slider("সর্বোচ্চ হোল্ড (ট্রেডিং দিন)", 1, 7, 7),
            "target_r": st.number_input("টার্গেট (R গুণ)", 1.0, 5.0, 2.0, 0.5),
            "min_turnover_cr": st.number_input("ন্যূনতম গড় লেনদেন (₹ কোটি/দিন)", 0.0, 100.0, 5.0, 1.0),
        }
    tab1, tab2, tab3 = st.tabs(["বিশ্লেষণ", "প্যাটার্ন স্ক্যানার", "পোর্টফোলিও"])
    with tab1:
        with st.expander("শব্দগুলোর মানে (সহজ ভাষায়)"):
            st.markdown(GLOSS)
        txt = st.text_area("NSE স্টকের নাম (কমা দিয়ে)", "TCS, INFY, TATASTEEL")
        if st.button("বিশ্লেষণ করুন", type="primary"):
            syms = list(dict.fromkeys(s.strip().upper().replace(".NS", "") for s in re.split(r"[,\s]+", txt) if s.strip()))
            nifty, out, bar = hist("^NSEI", 30), [], st.progress(0.0)
            for i, s in enumerate(syms):
                bar.progress(i / max(len(syms), 1), text="বিশ্লেষণ: " + s)
                try:
                    out.append(analyze(s, cfg, nifty))
                except Exception as e:
                    out.append({"sym": s, "err": "ত্রুটি: %s" % e})
            bar.empty()
            order = {"ENTER": 0, "WAIT": 1, "SKIP": 2}
            out.sort(key=lambda r: (order.get(r.get("code"), 3), -r.get("mc", {}).get("edge", -999)))
            st.session_state["res"] = out
        for r in st.session_state.get("res", []):
            show(r, cfg)
        st.caption("ডেটা Yahoo Finance (বিলম্বিত হতে পারে)। সিমুলেশন ভবিষ্যদ্বাণী নয়। আর্থিক পরামর্শ নয়।")
    with tab2:
        pattern_tab(cfg)
    with tab3:
        pf_tab(cfg)


main()
