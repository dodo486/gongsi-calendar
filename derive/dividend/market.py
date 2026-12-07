# -*- coding: utf-8 -*-
"""시장 배당 — 시장 재료(inputs.for_amount 의 m: 배당 컨센·선물 스프레드)만 읽는다. 우리 배당(amount)과 서로 모르고, 장부(book)에서 처음 만나 차이를 본다.
값마다 함수 하나(SOURCES) — 이번 회차 금액과 근거 {value, basis}"""
from core.krx_cal import iso
from core import futures
from derive.dividend.inputs import to_round


def consensus(m):
    """연간 주당배당금 컨센서스 → 이번 회차(올해 이미 정한 배당·남은 분기 뺌)"""
    c = m["cons_dps"]
    return c and {"value": to_round(m, c["dps"]), "basis": f"{iso(c['date'])} 네이버 연간 주당배당금 컨센 {c['dps']:,}원(기관 {m['cons_n']}곳)"
                                                         + (f" − 올해 이미 정한 배당 {m['paid']:,.0f}원" if m["paid"] else "")}

def spread(m):
    """선물 스프레드 내재 배당 — 이번 회차 배당락일이 들어가는 구간의 스프레드(재료가 고름, 가까운 월물 만기 < 배당락일 ≤ 먼 월물 만기)로 거꾸로 푼다.
    SP 이론가 = 차월물 이론가 − 근월물 이론가(core.futures, 각각 배당 없이). 차월물만 배당만큼 싸지므로
    구간 배당 = (SP 이론가 − SP 거래가격) ÷ 배당락일~차월물 만기 이자, 이번 회차 = 구간 배당 − 같은 구간의 다른 확정 배당"""
    s = m["spread"]
    if not s:
        return None
    implied = lambda x: (futures.spread_theo(x["spot"], x["rate"], x["days_near"], x["days_far"]) - x["price"]) / futures.carry(x["rate"], x["days_far"] - x["days_ex"]) - s["others"]
    sp_theo = futures.spread_theo(s["spot"], s["rate"], s["days_near"], s["days_far"])
    daily = [round(implied(x)) if x["price"] is not None else None for x in s["days"]]
    return {"value": implied(s), "daily": daily, "steady": bool(daily) and None not in daily,   # steady = 기록된 날 모두 체결
            "basis": f"{s['date']} SP {s['near'][2:]}-{s['far'][2:]} {s['how']} {s['price']:,.0f}원(거래 {s['volume']:,.0f}계약) · SP 이론가 {sp_theo:,.0f}원"
                     + (f" · 구간 다른 확정 배당 {s['others']:,}원 뺌" if s["others"] else "")}

SOURCES = {"cons": ("컨센", consensus, ("결산배당",)), "sp": ("SP 내재배당", spread, ("결산배당", "분기배당", "중간배당"))}   # 열쇠: (이름, 함수, 도는 배당 종류)

def estimate(m):
    """시장 값들 {"market_dps": {열쇠: {name, value, basis}}} — 값이 없으면 빠짐(장부 줄의 market 은 상장 시장이라 다른 이름)"""
    out = {}
    for k, (name, f, types) in SOURCES.items():
        if m["t"] in types and (r := f(m)):
            out[k] = {"name": name, "value": max(round(r["value"]), 0), "basis": r["basis"], **{f: r[f] for f in ("daily", "steady") if f in r}}
    return {"market_dps": out}
