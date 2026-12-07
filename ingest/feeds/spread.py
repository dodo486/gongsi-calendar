# -*- coding: utf-8 -*-
"""주식선물 스프레드 시세 기록 — 사실만. 배당 대상 종목의 상장 스프레드 전부(먼 월물 − 가까운 월물, 가까운 월물 만기가 안 지난 것)를
시세 허브 KRX_SPREAD 로, 기초자산 현재가를 KRX_STATUS 로 구독해 쌓는다. 회차마다 배당락일이 들어가는 구간의 스프레드는 배당 재료가 고른다.
store spread_quotes = {날짜: {스프레드 코드: {underlying, near, far, at, quote(허브 시세 그대로), spot(기초자산 현재가)}}} — 그날 현물가와 같이 받은 마지막 값, 체결이 없어도."""
import time, datetime
from core import market as md_feed, store, universe
from core.expiries import expiry_of
from core.krx_cal import iso

SAVE_SECONDS = 60     # 스프레드를 1분마다 받아 쌓는다 — 그보다 자주 쓸 일이 없음
STATUS_SECONDS = 300  # 기초자산 현재가(종목 상태 시세) 신선도
_now = {"day": None, "info": {}, "saved": 0.0}


def subscribe(today):
    """배당 대상 종목의 상장 스프레드 중 가까운 월물 만기가 오늘 뒤인 것 전부와 기초자산 현재가를 구독한다."""
    div = universe.div()
    info = {r["code"]: r for r in md_feed.stock_futures_spreads() if r["underlying"] in div and expiry_of(int(r["near"][:4]), int(r["near"][4:])) > today}
    _now.update(day=today, info=info)
    md_feed.watch("배당 스프레드", on_tick, {md_feed.KRX_SPREAD: (sorted(info), SAVE_SECONDS),
                                       md_feed.KRX_STATUS: (sorted({r["underlying"] for r in info.values()}), STATUS_SECONDS)})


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
