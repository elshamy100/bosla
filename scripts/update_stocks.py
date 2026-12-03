#!/usr/bin/env python3
"""
تحديث ملف stocks.json بأسعار إغلاق وتاريخ أسهم البورصة المصرية (EGX).

المصدر: Yahoo Finance عن طريق مكتبة yfinance، والأسهم المصرية عليه بلاحقة ".CA"
(مثلاً COMI.CA). البيانات متأخرة شوية ومجانية — مناسبة لأداة تعليمية،
مش لتنفيذ أوامر لحظية.

الاستخدام:
    pip install -r requirements.txt
    python scripts/update_stocks.py              # تحديث كل الأسهم في symbols.json
    python scripts/update_stocks.py --bars 200   # عدد الجلسات اللي تتحفظ لكل سهم

قائمة الأسهم في symbols.json. لكل سهم:
    "s": رمز البورصة المصرية (اللي بيظهر في التطبيق)
    "n": الاسم العربي
    "y": (اختياري) رموز Yahoo البديلة بالترتيب، لو الرمز العادي SYM.CA مش شغال
    "q": (اختياري) اسم إنجليزي للبحث في Yahoo لو كل الرموز فشلت
    "sec": القطاع (بيظهر في ماسح الأسهم وخريطة القطاعات)

فحص الجودة: بعد التحميل كل سهم بيتفحص (بيانات قديمة، قفزات غير منطقية، أيام من غير تداول،
شموع متلخبطة) والتحذيرات بتتكتب في الملف وبتظهر في التطبيق وفي ملخص الـAction.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import yfinance as yf

ROOT = Path(__file__).resolve().parent.parent
SYMBOLS_FILE = ROOT / "symbols.json"
OUT_FILE = ROOT / "stocks.json"
CAIRO = ZoneInfo("Africa/Cairo")
MIN_BARS = 60          # التطبيق محتاج ٦٠ جلسة على الأقل لحساب متوسط ٥٠ والدعم والمقاومة
MIN_SUCCESS = 0.5      # لو أقل من نص الأسهم نجح تحميلها، منكتبش الملف (نحافظ على القديم)
ADJUST_PCT = 25.0      # البورصة المصرية بتوقف السهم قبل الحركة دي في جلسة عادية — فالقفزة الأكبر غالبًا أسهم مجانية/تجزئة
JUMP_PCT = 20.0        # تغير يومي أكبر من كده في الإغلاق = قفزة تستاهل مراجعة
INDEX_TICKERS = ["^CASE30", "^EGX30", "EGX30.CA"]  # مؤشر EGX30 على Yahoo — بنجرّب بالترتيب
STALE_DAYS = 5         # آخر شمعة أقدم من آخر جلسة في السوق بالأيام دي = بيانات قديمة


def rnd(x: float) -> float:
    """تقريب الأسعار لـ ٣ أرقام عشرية (أسهم البورصة المصرية الرخيصة بتتداول بالمليم)."""
    return round(float(x), 3)


def download(ticker: str, bars: int, period: str = "2y"):
    """يرجّع (الشموع، عدد الشموع اللي اتصلحت) أو يرفع خطأ."""
    df = yf.Ticker(ticker).history(period=period, interval="1d", auto_adjust=False, actions=False)
    if df is None or df.empty:
        raise ValueError("مفيش بيانات راجعة")
    df = df.dropna(subset=["Open", "High", "Low", "Close"])
    df = df[(df["Close"] > 0) & (df["Open"] > 0)]
    if len(df) < MIN_BARS:
        raise ValueError(f"بيانات قليلة ({len(df)} جلسة)")
    df = df.tail(bars)
    out, fixed = [], 0
    for idx, r in df.iterrows():
        o, h, l, c = rnd(r["Open"]), rnd(r["High"]), rnd(r["Low"]), rnd(r["Close"])
        # Yahoo أحيانًا بيرجّع أعلى/أقل سعر مش شاملين الفتح أو الإغلاق — نصلحها
        hh, ll = max(h, o, c), min(l, o, c)
        if hh != h or ll != l:
            fixed += 1
        vol = r.get("Volume", 0)
        vol = 0 if vol is None or (isinstance(vol, float) and math.isnan(vol)) else int(vol)
        out.append([idx.strftime("%Y-%m-%d"), o, hh, ll, c, vol])
    return out, fixed


def intraday_bar(ticker: str, day: str):
    """شمعة جلسة النهارده من بيانات الدقايق (Yahoo بيتأخر في إضافة الشمعة اليومية للبورصة المصرية).
    بترجع [تاريخ، فتح، أعلى، أقل، آخر سعر، حجم] أو None لو مفيش تداول النهارده لسه."""
    for iv in ("5m", "15m"):
        try:
            df = yf.Ticker(ticker).history(period="1d", interval=iv, auto_adjust=False, actions=False)
        except Exception:  # noqa: BLE001
            continue
        if df is None or df.empty:
            continue
        df = df.dropna(subset=["Open", "High", "Low", "Close"])
        idx = df.index.tz_convert(CAIRO) if df.index.tz is not None else df.index.tz_localize("UTC").tz_convert(CAIRO)
        df = df[[d.strftime("%Y-%m-%d") == day for d in idx]]
        df = df[(df["Close"] > 0) & (df["Open"] > 0)]
        if df.empty:
            continue
        vol = int(df["Volume"].fillna(0).sum()) if "Volume" in df else 0
        o, c = rnd(df["Open"].iloc[0]), rnd(df["Close"].iloc[-1])
        return [day, o, max(rnd(df["High"].max()), o, c), min(rnd(df["Low"].min()), o, c), c, vol]
    return None


def search_tickers(query: str) -> list[str]:
    """بحث في Yahoo عن رموز البورصة المصرية (.CA) بالاسم الإنجليزي."""
    try:
        res = yf.Search(query, max_results=10)
        quotes = getattr(res, "quotes", None) or []
        return [q["symbol"] for q in quotes if str(q.get("symbol", "")).endswith(".CA")]
    except Exception:  # noqa: BLE001 — البحث اختياري، لو فشل نكمل
        return []


def fetch_one(item: dict, bars: int, retries: int = 2):
    """يجرّب الرموز بالترتيب: y المحددة، وبعدين SYM.CA، وبعدين نتايج البحث بالاسم."""
    sym = item["s"].upper()
    cands = list(item.get("y") or [])
    if f"{sym}.CA" not in cands:
        cands.append(f"{sym}.CA")
    errors, searched = [], False
    i = 0
    while i < len(cands):
        t = cands[i]
        for attempt in range(1, retries + 1):
            try:
                data, fixed = download(t, bars)
                return t, data, fixed
            except Exception as e:  # noqa: BLE001
                err = e
                time.sleep(1.2 * attempt)
        errors.append(f"{t}: {err}")
        i += 1
        if i == len(cands) and not searched and item.get("q"):
            searched = True
            extra = [x for x in search_tickers(item["q"]) if x not in cands]
            if extra:
                print(f"  ↳ بحث «{item['q']}» لقى: {', '.join(extra)}", file=sys.stderr)
            cands.extend(extra)
    raise RuntimeError(" | ".join(errors))


def fetch_index(bars: int):
    """مؤشر EGX30 — اختياري، لو فشل التطبيق بيشتغل عادي من غيره."""
    for t, per in [(t, per) for t in INDEX_TICKERS for per in ("2y", "1y", "max")]:
        try:
            data, _ = download(t, bars, per)
            print(f"✓ EGX30 عن طريق {t}: آخر إغلاق {data[-1][4]} ({data[-1][0]})")
            return {"s": "EGX30", "n": "مؤشر EGX30", "y": t, "bars": data}
        except Exception as e:  # noqa: BLE001
            print(f"✗ EGX30 ({t}, {per}): {e}", file=sys.stderr)
    return None


def adjust_actions(bars: list) -> list[str]:
    """تعديل الأسعار القديمة لو فيه قفزة أكبر من ADJUST_PCT في يوم واحد (غالبًا أسهم مجانية أو تجزئة
    Yahoo ماعدّلهاش). من غير التعديل ده المتوسطات والمقاومات والأهداف بتطلع غلط."""
    notes = []
    for i in range(len(bars) - 1, 0, -1):
        prev, cur = bars[i - 1][4], bars[i][4]
        ch = (cur / prev - 1) * 100
        if abs(ch) > ADJUST_PCT:
            k = cur / prev
            for j in range(i):
                b = bars[j]
                bars[j] = [b[0], rnd(b[1] * k), rnd(b[2] * k), rnd(b[3] * k), rnd(b[4] * k), int(b[5] / k) if k else b[5]]
            notes.append(f"قفزة {ch:+.1f}% يوم {bars[i][0]} — الأسعار اللي قبلها اتعدّلت (غالبًا أسهم مجانية أو تجزئة). راجع السعر على مباشر")
    return notes


def quality(bars: list, market_last: str) -> list[str]:
    """تحذيرات جودة البيانات لسهم واحد (بالعامية، بتظهر في التطبيق)."""
    w = []
    last = bars[-1][0]
    gap = (date.fromisoformat(market_last) - date.fromisoformat(last)).days
    if gap >= STALE_DAYS:
        w.append(f"آخر سعر من {last} — أقدم من باقي السوق بـ {gap} يوم")
    recent = bars[-60:]
    for prev, cur in zip(recent, recent[1:]):
        ch = (cur[4] / prev[4] - 1) * 100
        if abs(ch) > JUMP_PCT:
            w.append(f"قفزة {ch:+.1f}% يوم {cur[0]} — ممكن تكون أسهم مجانية/تجزئة أو خطأ في المصدر")
    zero = sum(1 for b in bars[-5:] if b[5] == 0)
    if zero >= 3:
        w.append(f"مفيش تداول في {zero} من آخر ٥ جلسات — ممكن يكون موقوف")
    closes = [b[4] for b in bars[-5:]]
    if len(set(closes)) == 1 and zero < 3:
        w.append("نفس سعر الإغلاق آخر ٥ جلسات — اتأكد إن السهم مش موقوف")
    return w


def main() -> int:
    ap = argparse.ArgumentParser(description="تحديث stocks.json من Yahoo Finance")
    ap.add_argument("--bars", type=int, default=260, help="عدد الجلسات لكل سهم (افتراضي 260 ≈ سنة)")
    args = ap.parse_args()

    symbols = json.loads(SYMBOLS_FILE.read_text(encoding="utf-8"))
    old = {}
    if OUT_FILE.exists():
        try:
            j = json.loads(OUT_FILE.read_text(encoding="utf-8"))
            if not j.get("sample"):
                # نحتفظ بس بالأسهم اللي جت فعلًا من Yahoo (عليها حقل y)، مش بيانات النموذج التجريبي
                old = {x["s"]: x for x in j.get("stocks", []) if x.get("y")}
        except Exception:  # noqa: BLE001
            old = {}

    now = datetime.now(CAIRO)
    today = now.strftime("%Y-%m-%d")
    # الأحد=6 في Python، والخميس=3: أيام التداول الأحد للخميس، وبعد فتح الجلسة 10:00
    trading_day = now.weekday() in (6, 0, 1, 2, 3) and now.hour * 60 + now.minute >= 600
    stocks, failed, dropped, fixed_total, live = [], [], [], 0, []
    for item in symbols:
        s, n = item["s"].upper(), item.get("n", item["s"])
        try:
            ticker, bars, fixed = fetch_one(item, args.bars)
            fixed_total += fixed
            if trading_day and bars[-1][0] < today:
                bar = intraday_bar(ticker, today)
                if bar and bar[0] > bars[-1][0]:
                    bars = bars[1:] + [bar]
                    live.append(s)
            stocks.append({"s": s, "n": n, "sec": item.get("sec", ""), "y": ticker, "bars": bars})
            alt = f" عن طريق {ticker}" if ticker != f"{s}.CA" else ""
            print(f"✓ {s}: {len(bars)} جلسة، آخر إغلاق {bars[-1][4]} ({bars[-1][0]}){alt}")
        except Exception as e:  # noqa: BLE001
            failed.append(s)
            print(f"✗ {s}: {e}", file=sys.stderr)
            if s in old:
                old[s]["stale"] = True
                old[s]["sec"] = item.get("sec", old[s].get("sec", ""))
                stocks.append(old[s])
                print(f"  ↳ احتفظنا ببيانات {s} القديمة الحقيقية", file=sys.stderr)
            else:
                dropped.append(s)
                print(f"  ↳ {s} اتشال من الملف (مفيش له بيانات حقيقية قبل كده)", file=sys.stderr)
        time.sleep(0.4)  # منضغطش على المصدر

    ok = len(symbols) - len(failed)
    if ok < len(symbols) * MIN_SUCCESS:
        print(f"فشل تحميل {len(failed)} من {len(symbols)} سهم — مش هنكتب الملف عشان منبوظش البيانات القديمة.", file=sys.stderr)
        return 1

    # آخر جلسة في السوق = أكتر تاريخ متكرر كآخر شمعة (أدق من الأحدث، لو سهم واحد جه بتاريخ غريب)
    lasts = [x["bars"][-1][0] for x in stocks]
    as_of = max(set(lasts), key=lambda d: (lasts.count(d), d))

    warned = {}
    for x in stocks:
        w = adjust_actions(x["bars"]) + quality(x["bars"], as_of)
        if x.get("stale"):
            w.insert(0, "التحميل فشل النهارده — دي آخر بيانات سليمة اتحفظت")
        x.pop("stale", None)
        if w:
            x["warn"] = w
            warned[x["s"]] = w
        else:
            x.pop("warn", None)

    index = fetch_index(args.bars)
    if index is None and OUT_FILE.exists():
        try:
            index = json.loads(OUT_FILE.read_text(encoding="utf-8")).get("index")
        except Exception:  # noqa: BLE001
            index = None

    payload = {
        "updated": datetime.now(CAIRO).isoformat(timespec="seconds"),
        "asOf": as_of,
        "source": "Yahoo Finance (.CA)",
        "sample": False,
        "failed": failed,
        "dropped": dropped,
        "intraday": live,
        "stocks": stocks,
    }
    if index:
        payload["index"] = index
    OUT_FILE.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    # ملخص الجودة
    lines = [f"## تحديث الأسعار — {as_of}", "",
             f"- اتحمّل: **{ok}** من {len(symbols)} سهم",
             f"- فشل: {', '.join(failed) or 'مفيش'}",
             f"- اتشال من الملف: {', '.join(dropped) or 'مفيش'}",
             f"- شموع اتصلحت (أعلى/أقل مش شاملين الفتح أو الإغلاق): {fixed_total}",
             f"- أسهم سعرها من جلسة النهارده (بيانات الدقايق): {len(live)}",
             f"- مؤشر EGX30: {('اتحمّل عن طريق ' + index['y']) if index else 'مش متاح'}",
             f"- أسهم عليها تحذيرات: {len(warned)}"]
    for s, w in warned.items():
        lines += [f"  - **{s}**: " + " · ".join(w)]
    summary = "\n".join(lines)
    print("\n" + summary)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
            fh.write(summary + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
