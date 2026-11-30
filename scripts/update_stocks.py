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

قائمة الأسهم وأسماءها العربي في symbols.json في جذر المستودع — زوّد أو شيل منها براحتك.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import yfinance as yf

ROOT = Path(__file__).resolve().parent.parent
SYMBOLS_FILE = ROOT / "symbols.json"
OUT_FILE = ROOT / "stocks.json"
CAIRO = ZoneInfo("Africa/Cairo")
MIN_BARS = 60          # التطبيق محتاج ٦٠ جلسة على الأقل لحساب متوسط ٥٠ والدعم والمقاومة
MIN_SUCCESS = 0.5      # لو أقل من نص الأسهم نجح تحميلها، منكتبش الملف (نحافظ على القديم)


def rnd(x: float) -> float:
    """تقريب الأسعار لـ ٣ أرقام عشرية (أسهم البورصة المصرية الرخيصة بتتداول بالمليم)."""
    return round(float(x), 3)


def fetch_one(sym: str, bars: int, retries: int = 3):
    ticker = f"{sym}.CA"
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            df = yf.Ticker(ticker).history(period="2y", interval="1d", auto_adjust=False, actions=False)
            if df is None or df.empty:
                raise ValueError("مفيش بيانات راجعة")
            df = df.dropna(subset=["Open", "High", "Low", "Close"])
            df = df[(df["Close"] > 0) & (df["High"] >= df["Low"])]
            if len(df) < MIN_BARS:
                raise ValueError(f"بيانات قليلة ({len(df)} جلسة)")
            df = df.tail(bars)
            out = []
            for idx, r in df.iterrows():
                vol = r.get("Volume", 0)
                vol = 0 if vol is None or (isinstance(vol, float) and math.isnan(vol)) else int(vol)
                out.append([idx.strftime("%Y-%m-%d"), rnd(r["Open"]), rnd(r["High"]), rnd(r["Low"]), rnd(r["Close"]), vol])
            return out
        except Exception as e:  # noqa: BLE001 — أي خطأ من المصدر نعيد المحاولة
            last_err = e
            time.sleep(1.5 * attempt)
    raise RuntimeError(f"{ticker}: {last_err}")


def main() -> int:
    ap = argparse.ArgumentParser(description="تحديث stocks.json من Yahoo Finance")
    ap.add_argument("--bars", type=int, default=260, help="عدد الجلسات لكل سهم (افتراضي 260 ≈ سنة)")
    args = ap.parse_args()

    symbols = json.loads(SYMBOLS_FILE.read_text(encoding="utf-8"))
    old = {}
    if OUT_FILE.exists():
        try:
            old = {x["s"]: x for x in json.loads(OUT_FILE.read_text(encoding="utf-8")).get("stocks", [])}
        except Exception:  # noqa: BLE001
            old = {}

    stocks, failed = [], []
    for item in symbols:
        s, n = item["s"].upper(), item.get("n", item["s"])
        try:
            bars = fetch_one(s, args.bars)
            stocks.append({"s": s, "n": n, "bars": bars})
            print(f"✓ {s}: {len(bars)} جلسة، آخر إغلاق {bars[-1][4]} ({bars[-1][0]})")
        except Exception as e:  # noqa: BLE001
            failed.append(s)
            print(f"✗ {e}", file=sys.stderr)
            if s in old and not old[s].get("sample"):
                stocks.append(old[s])  # نحتفظ بآخر بيانات سليمة للسهم ده
                print(f"  ↳ احتفظنا ببيانات {s} القديمة", file=sys.stderr)
        time.sleep(0.4)  # منضغطش على المصدر

    ok = len(symbols) - len(failed)
    if ok < len(symbols) * MIN_SUCCESS:
        print(f"فشل تحميل {len(failed)} من {len(symbols)} سهم — مش هنكتب الملف عشان منبوظش البيانات القديمة.", file=sys.stderr)
        return 1

    as_of = max(x["bars"][-1][0] for x in stocks)
    payload = {
        "updated": datetime.now(CAIRO).isoformat(timespec="seconds"),
        "asOf": as_of,
        "source": "Yahoo Finance (.CA)",
        "sample": False,
        "failed": failed,
        "stocks": stocks,
    }
    OUT_FILE.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"اتكتب {OUT_FILE.name}: {len(stocks)} سهم، آخر جلسة {as_of}" + (f"، فشل: {', '.join(failed)}" if failed else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
