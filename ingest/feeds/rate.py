# -*- coding: utf-8 -*-
"""국내 금리 — 시세 창구 interest_rates(KIS 금리 종합)를 하루 한 번.
store rates = {고시일 YYYY-MM-DD: {이름(원천 그대로): 연 %}} — 날마다 쌓아 그날의 금리를 다시 볼 수 있게"""
from core import market as md_feed, store
from core.krx_cal import iso


def run():
    data, changed = dict(store.load("rates")), False
    for name, r in md_feed.interest_rates().items():
        day = dict(data.get(iso(r["date"]), {}))
        if day.get(name) != r["rate"]:
            day[name], changed = r["rate"], True
            data[iso(r["date"])] = day
    if changed:
        store.save("rates", data)
    return changed
