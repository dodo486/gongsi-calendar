# -*- coding: utf-8 -*-
"""주식선물 스프레드 시세 기록 — 사실만. 배당 대상 종목마다 차월물 − 근월물 스프레드 하나(살아 있는 월물을 만기순으로 앞의 둘)를
시세 허브 KRX_SPREAD 로, 기초자산 현재가를 KRX_STATUS 로 구독해 쌓는다. 이론가·내재 배당은 배당 재료·신호가 계산한다.
store spread_quotes = {날짜: {스프레드 코드: {underlying, near, far, at, quote(허브 시세 그대로), spot(기초자산 현재가)}}} — 그날 현물가와 같이 받은 마지막 값, 체결이 없어도."""
import time, datetime
from core import market as md_feed, store, universe
from core.expiries import expiry_of
from core.krx_cal import iso

SAVE_SECONDS = 60   # 허브는 스프레드를 1분마다 받는다 — 그보다 자주 쓸 일이 없음
_now = {"day": None, "info": {}, "saved": 0.0}


def subscribe(today):
    """배당 대상 종목마다 오늘 살아 있는 월물(만기가 오늘 뒤) 중 앞의 둘 = 근월물·차월물, 그 스프레드와 기초자산 현재가를 구독한다."""
    div, months = universe.div(), {}
    for r in md_feed.stock_futures():
        if r["underlying"] in div and expiry_of(int(r["month"][:4]), int(r["month"][4:])) > today:
            months.setdefault(r["underlying"], set()).add(r["month"])
    front = {u: tuple(sorted(ms)[:2]) for u, ms in months.items()}
    info = {r["code"]: r for r in md_feed.stock_futures_spreads() if front.get(r["underlying"]) == (r["near"], r["far"])}
    _now.update(day=today, info=info)
    md_feed.watch("배당 스프레드", on_tick, {md_feed.KRX_SPREAD: sorted(info), md_feed.KRX_STATUS: sorted({r["underlying"] for r in info.values()})})


def on_tick(phase, now):
    if now.date() != _now["day"]:
        subscribe(now.date())
    if time.time() - _now["saved"] < SAVE_SECONDS:
        return
    got, spot = md_feed.latest(md_feed.KRX_SPREAD), md_feed.latest(md_feed.KRX_STATUS)
    data = dict(store.load("spread_quotes"))
    data[iso(now.date())] = {**data.get(iso(now.date()), {}),
                             **{code: {"underlying": r["underlying"], "near": r["near"], "far": r["far"], "at": now.strftime("%H:%M:%S"),
                                       "quote": got[code], "spot": (spot.get(r["underlying"]) or {}).get("price")}
                                for code, r in _now["info"].items() if got.get(code) and (spot.get(r["underlying"]) or {}).get("price")}}
    store.save("spread_quotes", data)
    _now["saved"] = time.time()


def start():
    """앱이 부른다 — 시세 허브 구독(허브가 받을 때마다 기록)."""
    subscribe(datetime.date.today())
