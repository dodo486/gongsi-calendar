# -*- coding: utf-8 -*-
"""주식선물 스프레드 시세 기록 — 사실만. 시세 허브 KRX_SPREAD(스프레드 체결·호가)와 KRX_STATUS(기초자산 현재가)를 구독해
배당 대상 종목의 살아 있는 스프레드(원월물 − 근월물)를 쌓는다. 이론가·내재 배당은 배당 재료·신호가 계산한다.
store spread_quotes = {날짜: {스프레드 코드: {underlying, near, far, at, quote(허브 시세 그대로), spot(기초자산 현재가)}}}
— 그날 마지막 값, 체결 또는 양쪽 호가가 있는 것만. 기초자산가는 그런 스프레드의 종목만 받는다(종목마다 한 콜이라)."""
import time, datetime
from core import market as md_feed, store, universe
from core.expiries import expiry_of
from core.krx_cal import iso

SAVE_SECONDS = 60   # 허브는 스프레드를 1분마다 받는다 — 그보다 자주 쓸 일이 없음
_now = {"day": None, "info": {}, "spot": [], "saved": 0.0}


def live(q):
    """체결 또는 양쪽 호가가 있나 — 스프레드는 0원도 가격이라 수량으로 본다"""
    return bool(q.get("volume") or (q.get("bid_qty") and q.get("ask_qty")))


def subscribe(today, active=()):
    """오늘 살아 있는(근월물 만기가 오늘 뒤) 배당 대상 종목 스프레드, 그리고 기록된 스프레드(active) 종목의 현재가를 구독한다."""
    div = universe.div()
    info = {r["code"]: r for r in md_feed.stock_futures_spreads()
            if r["underlying"] in div and expiry_of(int(r["near"][:4]), int(r["near"][4:])) > today}
    spot = sorted({info[c]["underlying"] for c in active if c in info})
    _now.update(day=today, info=info, spot=spot)
    md_feed.watch("배당 스프레드", on_tick, {md_feed.KRX_SPREAD: sorted(info), md_feed.KRX_STATUS: spot})


def on_tick(phase, now):
    if now.date() != _now["day"]:
        subscribe(now.date())
    if time.time() - _now["saved"] < SAVE_SECONDS:
        return
    info, got, spot = _now["info"], md_feed.latest(md_feed.KRX_SPREAD), md_feed.latest(md_feed.KRX_STATUS)
    data = dict(store.load("spread_quotes"))
    day = dict(data.get(iso(now.date()), {}))
    for code, q in got.items():
        if code in info and live(q):
            r = info[code]
            day[code] = {"underlying": r["underlying"], "near": r["near"], "far": r["far"], "at": now.strftime("%H:%M:%S"),
                         "quote": q, "spot": (spot.get(r["underlying"]) or {}).get("price")}
    data[iso(now.date())] = day
    store.save("spread_quotes", data)
    _now["saved"] = time.time()
    if set(_now["spot"]) != {v["underlying"] for v in day.values()}:
        subscribe(now.date(), day)   # 새로 기록된 스프레드 종목의 현재가도 받게


def start():
    """앱이 부른다 — 시세 허브 구독(허브가 받을 때마다 기록). 오늘 이미 기록한 스프레드 종목의 현재가부터 받는다."""
    today = datetime.date.today()
    subscribe(today, store.load("spread_quotes").get(iso(today), {}))
