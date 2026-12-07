# -*- coding: utf-8 -*-
"""배당 예측 — 재료(inputs)로 날짜(date)·우리 배당 금액(amount)·시장 배당(market)을 따로 구해 회차 한 줄로 붙인다. 셋은 서로 모르고 여기서만 만난다. 장부·검증이 같이 씀"""
import datetime
from core.krx_cal import to_date
from derive.dividend import inputs, date, amount, market
from derive.dividend.facts import quarter_end, quarter_owner

HORIZON_DAYS = 270


def learn(ctxs, cut):
    """수집대상 전체 통계 — 날짜 기본 간격(date.learn) · 작년 배당 없는 회사의 결산 배율·성향(amount.learn), cut 전에 알던 것만"""
    s = inputs.samples([inputs.view(c, cut) for c in ctxs])
    return {"date": date.learn(s), "amount": amount.learn(s)}

def one(ctx, t, fy, q, today, med, year):
    """한 회차 → (날짜 예측 + 우리 금액 + 시장 값 + 재료표들, None) 또는 미실시면 (None, 사유). 금액 재료 = 사업연도 재료(year = inputs.for_year) + 회차 재료(주식 수·분할 보정은 예상 기준일 기준)"""
    d = inputs.for_date(ctx, t, fy, q)
    p, miss = date.predict(d["v"], today, med["date"])
    if miss:
        return None, miss
    a = inputs.for_amount(ctx, t, fy, to_date(p["record_date"]), today, year)
    return {**p, "date_inputs": d["table"], **choose(amount.estimate(a["v"], med["amount"]), market.estimate(a["m"]), date.GRADES[p["grade"]]["firm"]),
            "amount_inputs": a["table"], "market_inputs": a["mtable"]}, None

def choose(ours, mkt, firm):
    """우리 값과 시장 값이 만나는 곳 — 근거(amount_evidence)가 시장 쪽(우리 근거 약함)이면: 날짜가 확정이고 SP 가 기록된 날 모두 체결됐으면 우리 값과 컨센 중 SP 에 가까운 쪽,
    아니면 컨센, 컨센이 없으면 우리 값. 컨센을 쓰면 우리 계산은 amount_ours 로 남김(SP 는 금액 자체로는 안 씀 — 날짜가 섞이고 거래가 적으면 흔들림)"""
    ev, got, sp = ours.get("amount_evidence"), mkt["market_dps"].get("cons"), mkt["market_dps"].get("sp")
    if not (ev and ev["side"] == "시장"):
        return {**ours, **mkt}
    judge = firm and sp and sp.get("steady") and got and ours["per_share"]
    if judge and abs(sp["value"] - int(ours["per_share"])) <= abs(sp["value"] - got["value"]):
        return {**ours, **mkt, "amount_evidence": {**ev, "side": "우리", "label": ev["label"] + f" — SP {sp['value']:,}원이 컨센 {got['value']:,}원보다 우리 쪽"}}
    if not got:
        return {**ours, **mkt}
    lo, hi = (ours.get("amount_band") or {}).get("lo"), (ours.get("amount_band") or {}).get("hi")   # 회사 약속(정책 하한·상한)은 시장 값에도 걸림
    v = got["value"] if lo is None or got["value"] >= lo else lo
    v = v if hi is None or v <= hi else hi
    if v != got["value"]:
        return {**ours, **mkt, "per_share": str(v), "amount_ours": ours["per_share"], "amount_grade": "시장", "amount_pick": "market", "amount_sure": "예상",
                "amount_evidence": {"no": 2, "side": "우리", "label": f"회사 약속(정책 {'하한' if v == lo else '상한'} {v:,}원이 컨센 {got['value']:,}원을 막음)"},
                "amount_basis": f"컨센 {got['value']:,}원을 회사 약속 {'하한' if v == lo else '상한'} {v:,}원으로 자름 · 우리 계산 {int(ours['per_share']):,}원: {ours['amount_basis']}"}
    return {**ours, **mkt, "per_share": str(got["value"]), "amount_ours": ours["per_share"], "amount_grade": "시장", "amount_pick": "market", "amount_sure": "예상",
            "amount_basis": f"시장 값 {got['name']} {got['value']:,}원 — 우리 근거 약함({ev['label']}) · 우리 계산 {int(ours['per_share']):,}원: {ours['amount_basis']}"}

def upcoming(ctx, today, med):
    """앞으로 올 배당 건 — 과거 회차가 맡은 분기마다, 그리고 결산은 모든 회사(줄지 말지는 금액 2단계가 정함 — 안 주면 0원 예측).
    결산기말·근거 날짜가 지났는데 공시가 없으면 미실시(missed)"""
    by_type, owner = quarter_owner(ctx["rounds"])
    observed = {(r["type"], r["fy"], r["q"]) for r in ctx["rounds"]}
    out, missed, years = [], [], {}   # years = 사업연도 금액 재료, 종목·사업연도마다 한 번
    for q, t in {**owner, 4: owner.get(4, "결산배당")}.items():
        last_qe = max((r["qe"] for r in by_type.get(t, [])), default=datetime.date.min)
        for fy in (today.year - 1, today.year, today.year + 1):
            qe = quarter_end(fy, q, ctx["acc"])
            if qe <= last_qe or (t, fy, q) in observed:
                continue
            p, miss = one(ctx, t, fy, q, today, med, years.get(fy) or years.setdefault(fy, inputs.for_year(ctx, fy, today)))
            if miss:
                missed.append(miss)
            elif today < to_date(p["record_date"]) <= today + datetime.timedelta(days=HORIZON_DAYS):
                out.append(p)
    return out, missed
