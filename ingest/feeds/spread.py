# -*- coding: utf-8 -*-
"""주식선물 스프레드 시세 기록 — 시세 허브 KRX_SPREAD(스프레드 체결·호가)·KRX_FUT_THEO(두 다리 거래소 이론가)를 구독해
배당 대상 종목의 살아 있는 스프레드(원월물 − 근월물)를 쌓는다. SP 이론가 = 원월물 이론가 − 근월물 이론가, 배당 = SP 이론가 − SP 거래가격.
거래소 이론가가 그 종목의 배당을 이미 넣었는지 보이게 다리마다 이론 베이시스(이론가 − 기초자산가)와 남은 날도 남긴다.
store spread_quotes = {날짜: {스프레드 코드: {underlying, near, far, at, price, bid, ask, bid_qty, ask_qty, volume,
                                            theo_near, theo_far, basis_near, basis_far, days_near, days_far, sp_theo, implied}}}
— 그날 마지막 값, 체결·호가가 있는 것만. 이론가는 체결·호가가 있는 스프레드의 다리만 받는다(종목마다 한 콜이라).
배당은 재료(inputs)로만 읽는다."""
import time, datetime
from core import market as md_feed, store, universe
from core.expiries import expiry_of
from core.krx_cal import iso

SAVE_SECONDS = 60   # 허브는 스프레드를 1분마다 받는다 — 그보다 자주 쓸 일이 없음
FIELDS = ("price", "bid", "ask", "bid_qty", "ask_qty", "volume")
_now = {"day": None, "info": {}, "legs": {}, "theo": [], "saved": 0.0}


def subscribe(today, active=()):
    """오늘 살아 있는(근월물 만기가 오늘 뒤) 배당 대상 종목 스프레드, 그리고 체결·호가가 있는 스프레드(active)의 두 다리 이론가를 구독한다."""
    div = universe.div()
    info = {r["code"]: r for r in md_feed.stock_futures_spreads()
            if r["underlying"] in div and expiry_of(int(r["near"][:4]), int(r["near"][4:])) > today}
    legs = {(r["underlying"], r["month"]): r["code"] for r in md_feed.stock_futures() if r["underlying"] in div}
    theo = sorted({legs[(info[c]["underlying"], m)] for c in active if c in info for m in (info[c]["near"], info[c]["far"])
                   if (info[c]["underlying"], m) in legs})
    _now.update(day=today, info=info, legs=legs, theo=theo)
    md_feed.watch("배당 스프레드", on_tick, {md_feed.KRX_SPREAD: sorted(info), md_feed.KRX_FUT_THEO: theo})


def on_tick(phase, now):
    if now.date() != _now["day"]:
        subscribe(now.date())
    if time.time() - _now["saved"] < SAVE_SECONDS:
        return
    info, legs, got, theo = _now["info"], _now["legs"], md_feed.latest(md_feed.KRX_SPREAD), md_feed.latest(md_feed.KRX_FUT_THEO)
    data = dict(store.load("spread_quotes"))
    day = dict(data.get(iso(now.date()), {}))
    for code, v in got.items():
        if code not in info or not any(v.get(f) for f in FIELDS):
            continue
        r = info[code]
        n, f = (theo.get(legs.get((r["underlying"], m)), {}) for m in (r["near"], r["far"]))
        row = {"underlying": r["underlying"], "near": r["near"], "far": r["far"], "at": now.strftime("%H:%M:%S"), **{k: v.get(k) for k in FIELDS},
               "theo_near": n.get("theo"), "theo_far": f.get("theo"), "basis_near": n.get("basis"), "basis_far": f.get("basis"),
               "days_near": n.get("days_left"), "days_far": f.get("days_left")}
        row["sp_theo"] = row["theo_far"] - row["theo_near"] if row["theo_far"] and row["theo_near"] else None
        row["implied"] = row["sp_theo"] - row["price"] if row["sp_theo"] is not None and v.get("volume") else None
        day[code] = row
    data[iso(now.date())] = day
    store.save("spread_quotes", data)
    _now["saved"] = time.time()
    if set(_now["theo"]) != {legs[(day[c]["underlying"], m)] for c in day for m in (day[c]["near"], day[c]["far"]) if (day[c]["underlying"], m) in legs}:
        subscribe(now.date(), day)   # 체결·호가가 새로 생긴 스프레드의 다리 이론가도 받게


def start():
    """앱이 부른다 — 시세 허브 구독(허브가 받을 때마다 기록). 오늘 이미 기록한 스프레드의 다리 이론가부터 받는다."""
    today = datetime.date.today()
    subscribe(today, store.load("spread_quotes").get(iso(today), {}))
