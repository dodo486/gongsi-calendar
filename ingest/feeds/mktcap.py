# -*- coding: utf-8 -*-
"""시가총액 — 시세 창구 전 종목 스냅샷을 하루 한 번.
store mktcap = {"date": 받은 날 YYYY-MM-DD, "cap": {종목코드: 시가총액(원)}} — 정렬용이라 최신 하루만"""
import datetime
from core import market as md_feed, store
from core.krx_cal import iso


def run():
    cap = {r["code"]: r["mktcap"] for r in md_feed.market_snapshot() if r.get("mktcap")}
    if not cap:
        return False
    store.save("mktcap", {"date": iso(datetime.date.today()), "cap": cap})
    return True
