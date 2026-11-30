# -*- coding: utf-8 -*-
"""주식선물 스프레드 시세 기록 — 시세 허브 KRX_SPREAD 를 구독해 배당 대상 종목의 살아 있는 스프레드(원월물 − 근월물)를 쌓는다.
store spread_quotes = {날짜: {스프레드 코드: {underlying, near, far, at, price, bid, ask, bid_qty, ask_qty, volume}}} — 그날 마지막 값, 체결·호가가 있는 것만.
배당은 재료(inputs)로만 읽는다."""
import time, datetime
from core import market as md_feed, store, universe
from core.expiries import expiry_of
from core.krx_cal import iso

SAVE_SECONDS = 60   # 허브는 1분마다 받는다 — 그보다 자주 쓸 일이 없음
FIELDS = ("price", "bid", "ask", "bid_qty", "ask_qty", "volume")
_now = {"day": None, "info": {}, "saved": 0.0}


def subscribe(today):
    """오늘 살아 있는(근월물 만기가 오늘 뒤) 배당 대상 종목 스프레드를 구독한다."""
    div = universe.div()
    info = {r["code"]: r for r in md_feed.stock_futures_spreads()
            if r["underlying"] in div and expiry_of(int(r["near"][:4]), int(r["near"][4:])) > today}
    _now.update(day=today, info=info)
    md_feed.watch("배당 스프레드", on_tick, {md_feed.KRX_SPREAD: sorted(info)})


def on_tick(phase, now):
    if now.date() != _now["day"]:
        subscribe(now.date())
    if time.time() - _now["saved"] < SAVE_SECONDS:
        return
    info, got = _now["info"], md_feed.latest(md_feed.KRX_SPREAD)
    data = dict(store.load("spread_quotes"))
    day = dict(data.get(iso(now.date()), {}))
    for code, v in got.items():
        if code in info and any(v.get(f) for f in FIELDS):
            r = info[code]
            day[code] = {"underlying": r["underlying"], "near": r["near"], "far": r["far"], "at": now.strftime("%H:%M:%S"), **{f: v.get(f) for f in FIELDS}}
    data[iso(now.date())] = day
    store.save("spread_quotes", data)
    _now["saved"] = time.time()


def start():
    """앱이 부른다 — 시세 허브 구독(허브가 받을 때마다 기록)."""
    subscribe(datetime.date.today())
