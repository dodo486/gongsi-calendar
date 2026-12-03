# -*- coding: utf-8 -*-
"""배당 금액 — 금액 재료(inputs.for_amount 의 v)만 읽는다. 날짜는 date.
신호는 재료만 읽고 의견만 낸다 — 서로 모름. 값 의견(SIGNALS: {value, per, basis}, 회사 정책은 해석마다 정책 줄 목록)과
최소 의견(BOUNDS: 이 금액 아래로는 안 줌). per 연간 = 연간 DPS, 회차 = 이번 회차 DPS. 참고 신호(REFERENCE)는 보여 주고 채점만 함.
판단부(company·estimate)만 의견들을 만나게 해 STEPS 순서로 금액 하나로 모은다.
신호가 꺼낸 재료는 창고(Shelf)가 기록 — 금액에 쓰인 재료 = 고른 신호가 꺼낸 재료(확인 목록·엑셀 메모), 그중 예상 재료가 있으면 결과는 [예상]"""
import math, statistics
from core.krx_cal import iso
from core import futures
from derive.dividend import law
from derive.dividend.facts import spiked, SPECIAL_MULT, GROUP, NET_BASES, policy_text
from derive.dividend.inputs import ITEM_OF

CONS_MIN, CONS_DAYS = 3, 90   # 컨센을 믿는 기관 수·기준일 신선도
DOUBT = 0.3   # 시장 대조 — 컨센을 쓴 회차에서 우리 값이 컨센과 이만큼 넘게 다르면 확인 목록(오독 의심)
KEEP_PREV = 1.01   # 최소 요건 값이 직전 같은 회차 금액보다 이만큼 이내로만 크면 직전 금액(주식 수가 조금 줄어 1원 넘친 경우)
LINK_PASS, LINK_CAP = 0.5, 0.5   # 이익 연동 배율 — 올해 이익 증가율의 절반(증가율 50%에서 자름), 이익이 줄면 그대로
STEP_PASS = 0.5   # 누진 배율 — 최근 3년 증가율 가운데의 절반
INTERPRET = {   # 해석이 둘인 규칙 — 데이터로 아직 못 정한 가정 하나씩. 기본 = 장부 금액, 공격 = 범위 끝. 앞으로 채점(verify)이 규칙별로 어느 쪽이 맞았나 셈. 장부·엑셀은 desc 를 읽음
    "현금 몫": {"기본": False, "공격": True, "desc": "총환원 금액 공시가 현금 비율을 안 밝히면 — 기본: 과거 비율 · 공격: 전부 현금"},
    "배당수입 시점": {"기본": False, "공격": True, "desc": "자회사 배당수입 연동 총환원 — 기본: 올해 들어온 몫만 · 공격: 전부 이번에"},
    "고배당 유지 비용": {"기본": 2, "공격": math.inf,
                   "desc": "고배당기업 유지에 작년 DPS 의 {기본}배 넘게 필요하면(회사가 그만큼 준다고 안 밝힘) — 기본: 포기 · 공격: 유지 (2025 요건 충족 회사들의 필요 인상은 최대 1.48배)"},
    "확정 안 된 정책": {"기본": False, "공격": True, "desc": "회사가 목표·검토로만 밝힌 정책(\"~까지 확대 목표\", \"배당 검토\") — 기본: 안 씀 · 공격: 씀"},
    "조정 이익": {"기본": False, "공격": True, "desc": "분모가 조정 이익(일회성·비경상 제외 등 우리가 모르는 이익)인 비율 정책 — 기본: 금액 못 냄 · 공격: 순이익으로 근사"},
    "시장 대조": {"기본": "컨센", "공격": "우리 값", "desc": f"우리 값이 믿을 만한 컨센과 {DOUBT:.0%} 넘게 다르고 컨센 뒤 회사 공시가 없으면 — 기본: 컨센 · 범위 끝(보수·공격): 우리 값 "
                                                       "(컨센이 더 맞다는 데이터는 아직 없음 — 결산 채점으로 정함)"},
}   # desc 의 {기본}·{공격} 은 그 규칙의 값
RANGE = {"보수": "회사 정책을 빼고 판단한 값", "기본": "장부 금액(INTERPRET 기본 해석)", "공격": "회사 정책을 INTERPRET 공격 해석으로 판단한 값"}   # 범위 끝 — 장부·엑셀은 이 표를 읽음
VIEWS = tuple(k for k in RANGE if k != "보수")   # 해석 = 범위 끝 중 회사 정책을 쓰는 둘
STEPS = ("신호 — 이력(방식 배율)·회사 정책(해석마다)·컨센이 각자 값을 냄, 성향×이익·SP 내재배당은 참고",
         "이번 회차로(this_round) — 연간 값은 올해 이미 정한 배당을 빼고 남은 회차 수로 나눔",
         "우리 값 — 회사가 금액을 밝혔으면 그 금액, 아니면 이력 값과 바닥(회사 정책·고배당 요건·그해 분기·중간 금액) 중 큰 값, 직전 금액 단위로 맞춤",
         f"시장 대조 — 믿을 만한 컨센(결산·기관 {CONS_MIN}곳 이상·{CONS_DAYS}일 안)이 있고 그 뒤 회사 공시가 없으면 컨센(우리 값과 {DOUBT:.0%} 넘게 다르면 확인 목록), 아니면 우리 값")   # 금액 단계 — 장부·엑셀은 이 표를 읽음


AMOUNT_GRADES = {   # 금액 구분 = 그 숫자를 누가 냈나. 날짜 구분(date.GRADES)과 같은 태그. 장부·화면·엑셀은 이 표만 읽음
    "공시": {"rank": 0, "tag": "확정", "label": "[확정] 금액 공시", "desc": "회사가 현금배당결정 공시를 냄 — 금액 확정"},
    "회사": {"rank": 1, "tag": "예상", "label": "[예상] 회사가 밝힌 금액",
             "desc": "회사가 정책 공시에 올해 주당 금액이나 현금배당 총액(÷ 주식 수, 범위면 그 안에서 우리 값·컨센 중 큰 값)을 밝힘"},
    "시장": {"rank": 2, "tag": "예상", "label": "[예상] 시장 컨센",
             "desc": f"믿을 만한 네이버 연간 주당배당금 컨센(결산·기관 {CONS_MIN}곳 이상·{CONS_DAYS}일 안·그 뒤 회사 공시 없음) − 올해 이미 정한 배당"},
    "우리 계산": {"rank": 3, "tag": "예상", "label": "[예상] 우리 계산",
               "desc": "이력 방식 값(고정·이익 연동·누진·유지)과 바닥(회사 정책 비율·총환원·고배당 요건·그해 분기 금액) 중 큰 값 — 무엇으로 했는지는 금액 근거"},
    "없음": {"rank": 4, "tag": "미정", "label": "[미정] 금액 없음", "desc": "쓸 근거가 없음(작년 결산을 안 했고 회사 정책·컨센도 없음 등)"},
}

def split_txt(adj):
    return f" · 그 뒤 {'분할' if adj > 1 else '병합'} 1주→{adj:g}주 보정" if adj != 1 else ""

def history(x):
    """회사 배당 이력 — 직전 같은 배당 반복에 이력 방식(재료 habit, inputs.METHODS)의 올해 배율을 곱함(결산만). 결산은 작년 결산(올해 분기·중간을 시작했거나
    작년 결산 몫을 모르면 작년 연간), 분기·중간은 직전 같은 종류 정규 회차. 분할·병합은 예상 기준일 주식 기준.
    2배 넘게 뛴 회차도 건너뛰지 않음 — 6년 이력에서 그런 해 40번 중 26번은 다음 해도 유지(실제 인상), 뛴 금액 반복이 오차 37% vs 63%.
    작년 결산 몫을 모를 때 작년 연간 반복(재개·첫 회차 오차 중앙 31.7→28.5%, 추정 연구 실험 1-g)"""
    fy, r = x["fy"], x["reg_last"]
    if x["t"] != "결산배당":
        return r and {"value": int(r["dps"]) / r["adj"], "per": "회차", "last": round(int(r["dps"]) / r["adj"]),
                      "basis": f"직전 회차({r['fy']} Q{r['q']}) {int(r['dps']):,}원 반복" + split_txt(r["adj"])}
    if x["started"]:
        q, annual = x["reg_now"], {"value": x["prev_adj"], "per": "연간", "basis": f"올해 {x['reg_now']['type']} 시작 — 작년 연간 {x['prev_adj']:,.0f}원"}
        base = annual if round(this_round(x, annual)) > int(q["dps"]) else {"value": int(q["dps"]), "per": "회차", "basis": f"올해 {q['type']} 시작 — 올해 Q{q['q']} {int(q['dps']):,}원 반복"}
    elif x["last_special"] and x["reg_last"]:
        r = x["reg_last"]
        base = {"value": int(r["dps"]) / r["adj"], "per": "회차",
                "basis": f"작년({fy - 1}) 결산은 특별배당 — 직전 정규 결산({r['fy']}) {int(r['dps']):,}원 반복" + split_txt(r["adj"])}
    elif x["last_final"] is None:
        base = x["prev_adj"] and {"value": x["prev_adj"], "per": "연간", "basis": f"작년({fy - 1}) 결산 몫 모름 — 작년 연간 {x['prev_adj']:,.0f}원 반복"}
    else:
        base = x["last_final"] and {"value": x["last_final"] / x["last_adj"], "per": "회차",
                                    "basis": f"작년({fy - 1}) 결산 {x['last_final']:,}원 반복" + split_txt(x["last_adj"])}
    if not base:
        return base
    method, why = x["habit"]["method"], x["habit"].get("why", "")
    k = 1 + STEP_PASS * x["habit"]["growth"] if method == "누진" else 1   # 이력 방식 배율은 여기 한 곳
    if method == "이익 연동":
        prev = x["ni_by"].get(fy - 1) or 0
        g = x["ni"] / prev - 1 if (x["ni"] or 0) > 0 and prev > 0 else 0
        k = 1 + LINK_PASS * min(max(g, 0), LINK_CAP)
        why = f"올해 지배순이익 {g:+.0%}(작년 {prev / 1e8:,.0f}억 → {x['ni'] / 1e8:,.0f}억)" if g else "올해 이익이 안 늘어"
    return {**base, "value": base["value"] * k, "method": method, "last": round(this_round(x, base)),   # last = 직전 금액(이번 회차) — 판단부가 단위를 맞출 때
            "basis": f"[{method}] " + base["basis"] + (f" × {k:.2f}배({why})" if k != 1 else f" ({why})" if why else "")}

def consensus_left(x):
    """연간 주당배당금 컨센서스 — 값과 믿을지 판단에 쓸 사실(기관 수·기준일·그 뒤 회사 공시)만 냄. 믿을지는 판단부(estimate)"""
    c = x["cons_dps"]
    return c and {"value": c["dps"], "per": "연간", "n": x["cons_n"], "day": x["cons_day"], "news": x["cons_news"],
                  "basis": f"{iso(c['date'])} 네이버 연간 주당배당금 컨센 {c['dps']:,}원"}

def payout_eps(x):
    """최근 3년 배당성향 중앙값 × 올해 EPS — 작년 결산을 안 했으면 그 전 성향은 근거가 못 됨(재개는 회사 공시·컨센으로만)"""
    if not x["pays"] or x["last_final"] == 0 or x["eps"] <= 0:
        return None
    po = statistics.median(x["pays"])
    return {"value": po / 100 * x["eps"], "per": "연간", "basis": f"배당성향 {po:.1f}%(최근 {len(x['pays'])}년 중앙) × {x['eps_txt']}"}

def spread(x):
    """선물 스프레드 내재 배당 — 이번 회차 배당락이 스프레드 안(근월물 만기 < 배당락일 ≤ 차월물 만기)일 때만 거꾸로 푼다(시세는 재료표에 늘).
    SP 이론가 = 차월물 이론가 − 근월물 이론가(core.futures, 각각 배당 없이). 차월물만 배당만큼 싸지므로
    구간 배당 = (SP 이론가 − SP 거래가격) ÷ 배당락일~차월물 만기 이자, 이번 회차 = 구간 배당 − 같은 구간의 다른 확정 배당"""
    s = x["spread"]
    if not s:
        return None
    sp_theo = futures.spread_theo(s["spot"], s["rate"], s["days_near"], s["days_far"])
    value = (sp_theo - s["price"]) / futures.carry(s["rate"], s["days_far"] - s["days_ex"]) - s["others"]
    return {"value": value if s["inside"] else None, "per": "회차",
            "basis": f"{s['date']} SP {s['near'][2:]}-{s['far'][2:]} {s['how']} {s['price']:,.0f}원(거래 {s['volume']:,.0f}계약) · SP 이론가 {sp_theo:,.0f}원"
                     + (f" · 구간 다른 확정 배당 {s['others']:,}원 뺌" if s["others"] else "")}


def won(v):
    return f"{v / 1e12:,.1f}조" if v >= 1e12 else f"{v / 1e8:,.0f}억"

BASE_NAME = {"조정": "조정 이익", "FCF": "잉여현금흐름(FCF)", "배당수입": "자회사 배당수입", "기타": "기타 값"}   # 정책 비율의 분모 — 메모 문구
UNSURE = ("목표", "검토")   # 판독 strength 중 회사가 약속하지 않은 것

def policies(x, view):
    """이 해석(view)에서 쓰는 정책 줄 — 목표·검토로만 밝힌 정책은 '확정 안 된 정책' 해석이 켜진 쪽만"""
    return {k: p for k, p in x["policy"].items() if (p.get("strength") not in UNSURE or INTERPRET["확정 안 된 정책"][view]) and view in p.get("views", (view,))}

def policy_levels(x, view):
    """1단계 — 이 사업연도 정책 줄 하나하나를 해석 view(INTERPRET)로 금액으로 → [{role, value, per, why, steps, pol, floor}], level 줄은 rules = 이 줄이 기대는 해석 규칙.
    role: exact 회사가 정한 금액 · level 정책으로 계산한 연간 금액(최소 주당 금액도 — 확정·약속한 최소는 estimate 에서 바닥으로도 씀) · range 현금 총액 범위(value = (하한, 상한))
    · skip 금액 계산에 안 쓴 정책 줄(why = 안 쓴 이유). steps = 엑셀 메모에 적는 계산 줄, pol = 그 정책 줄.
    floor(값) = 최소 요건이라 단위 맞출 때 올림. 순이익 × 비율이 작년·연간 컨센 DPS 중 큰 값의 SPECIAL_MULT 배 넘으면 일회성 이익이라 뺌
    (컨센은 같은 정책을 보고 낸 숫자라 실적이 진짜 는 해는 통과). 총환원율·총환원 금액은 자사주 포함이라 현금 몫을 곱함 — 그 총환원을 밝힌 공시가 현금·자사주도
    나눠 밝혔고(현금 몫이 그 공시에서 옴) 그해 현금배당 총액도 있으면, 그 현금 총액이 같은 계획의 현금이라 총환원에서 현금을 다시 만들지 않음.
    별도 기준 정책은 별도 순이익(facts.net_income — 연간 실적 > 분기 실적 + 남은 분기 추정·작년 같은 분기) ÷ 주식 수.
    분모가 순이익(연결·별도)이 아닌 비율 정책은 금액으로 안 바꿈(조정 이익만 '조정 이익' 해석이 켜진 쪽에서 순이익으로 근사, FCF·배당수입 등은 데이터 없음)"""
    pol, sh, prev, eps, out = policies(x, view), x["shares"], x["prev_adj"], x["eps"], []
    cap = SPECIAL_MULT * max(prev, x["cons_dps"]["dps"] if x["cons_dps"] else 0)
    share, share_txt = x["share"], x["share_txt"]
    told_cash = any(kind == "cash" and slot == "연간" for kind, slot, _ in pol)
    same_plan = lambda p: told_cash and x["share_src"] == p["src"]   # 현금 총액이 이 총환원과 같은 계획
    src = lambda p: f"{iso(p['date'])} {p['title']}"
    more = lambda p: " 이상" if p["hi"] is None else ""
    shares = f"주식 수 {sh / 1e8:,.2f}억주" if sh else ""
    skip = lambda p, why, open=True: out.append({"role": "skip", "pol": p, "why": why, "open": open})   # open = 리서치로 풀 수 있는(풀어야 하는) 안 씀
    rest = (x["left"] - 1) * x["q_next"]   # 결산 전 남은 분기·중간 예상
    to_annual = {"연간": 0, "결산": x["paid"] + rest}   # 결산 금액 + 올해 이미 정한 배당 + 남은 분기·중간 = 연간(this_round 의 거꾸로)
    paid_use = {"연간": [], "결산": ["올해 이미 정한 배당"]}
    plus = {"연간": lambda v: "", "결산": lambda v: (f" + 올해 이미 정한 배당 {x['paid']:,.0f}원" if x["paid"] else "") + (f" + 남은 분기·중간 {rest:,.0f}원" if rest else "")
            + (f" = 연간 {v:,.0f}원" if x["paid"] or rest else "")}
    for key, p in x["policy"].items():
        kind, slot, _ = key
        if key not in pol:
            skip(p, "회사가 목표·검토로만 밝힘 — 공격 해석에서만 씀")
            continue
        unsure = ["확정 안 된 정책"] if p.get("strength") in UNSURE else []
        if kind == "dps" and slot == "결산" and p["hi"] and p.get("strength", "확정") == "확정":
            out.append({"role": "exact", "pol": p, "value": p["hi"], "per": "회차", "floor": False, "why": f"{src(p)} 결산 주당 {p['hi']:,.0f}원",
                        "steps": [f"회사가 결산 주당 {p['hi']:,.0f}원으로 못 박음"]})
        elif kind == "dps" and slot == "연간" and p["hi"] and p.get("strength", "확정") == "확정":
            out.append({"role": "exact", "pol": p, "value": p["hi"], "per": "연간", "floor": False, "why": f"{src(p)} {x['fy']}년 주당 {p['hi']:,.0f}원",
                        "steps": [f"회사가 {x['fy']}년 연간 주당 {p['hi']:,.0f}원으로 못 박음"]})
        elif kind == "dps" and slot in to_annual and p["lo"]:
            v = p["lo"] + to_annual[slot]
            out.append({"role": "level", "pol": p, "value": v, "floor": True, "rules": unsure, "why": f"{src(p)} {slot} 주당 {p['lo']:,.0f}원{more(p)}",
                        "uses": paid_use[slot], "steps": [f"{slot} 주당 {p['lo']:,.0f}원{more(p)}" + plus[slot](v)]})
        elif kind == "cash" and slot in to_annual and sh:
            lo, hi = (p["lo"] or 0) / sh + to_annual[slot], (p["hi"] or math.inf) / sh + to_annual[slot]
            out.append({"role": "range", "pol": p, "value": (lo, hi), "floor": True, "rules": unsure,
                        "why": f"{src(p)} {x['fy']} {slot} 현금배당 총액 {(p['lo'] or 0) / 1e8:,.0f}억~" + (f"{p['hi'] / 1e8:,.0f}억" if p["hi"] else "") + f" ÷ {sh / 1e8:,.2f}억주",
                        "uses": ["주식 수"] + paid_use[slot], "steps": [f"{slot} 현금배당 총액 {won(p['lo']) if p['lo'] else ''}~{won(p['hi']) if p['hi'] else ''} ÷ {shares} = "
                                  + (f"{lo - to_annual[slot]:,.0f}원" if p["lo"] else "") + "~" + (f"{hi - to_annual[slot]:,.0f}원" if p["hi"] else "")
                                  + (f" + 올해 이미 정한 배당 {x['paid']:,.0f}원 = 연간 " + (f"{lo:,.0f}원" if p["lo"] else "") + "~" + (f"{hi:,.0f}원" if p["hi"] else "")
                                     if to_annual[slot] else "")]})
        elif kind in ("payout", "return"):
            if kind == "return" and same_plan(p):
                skip(p, "같은 계획에서 현금배당 총액을 따로 밝혀 그 금액을 씀", False)
            elif not p["lo"] or not (p["base"] in NET_BASES or p["base"] == "조정" and INTERPRET["조정 이익"][view]):
                skip(p, f"분모가 {BASE_NAME.get(p['base'], p['base'] or '알 수 없는 값')} 기준이라 금액으로 못 바꿈" + (" — 공격 해석에서 순이익으로 근사" if p["base"] == "조정" else ""))
            else:
                rate = (p["lo"] + p["hi"]) / 2 if p["hi"] else p["lo"]
                base, base_txt, ni_item = ((x["sep_eps"], f"{x['sep_txt']} ÷ {sh / 1e8:,.2f}억주", "올해 별도 순이익")
                                           if x["sep_eps"] and (p["base"] == "별도" or p["base"] == "조정" and eps <= 0) else (eps, x["eps_txt"], "올해 지배순이익"))
                guessed = kind == "return" and share is None and INTERPRET["현금 몫"][view]   # 현금 몫을 모름 — 공격 해석은 전부 현금
                k = 1 if kind == "payout" or guessed else share
                name = "목표 배당성향" if kind == "payout" else "총주주환원율"
                if base <= 0:
                    skip(p, "올해 순이익이 0 이하", False)
                elif k is None:
                    skip(p, "총환원 중 현금 몫을 모름 — 공격 해석에서 전부 현금")
                elif cap and rate / 100 * base * k > cap:   # 작년 DPS·컨센이 둘 다 없으면(첫 배당·재개) 검사 안 함
                    skip(p, f"순이익 × 비율이 작년·컨센 DPS의 {SPECIAL_MULT}배를 넘어 일회성 이익으로 보고 뺌", False)
                else:
                    value = rate / 100 * base * k
                    out.append({"role": "level", "pol": p, "value": value, "floor": kind == "payout" and p["hi"] is None,
                                "uses": [ni_item] + ([] if kind == "payout" else ["현금 몫(총환원 중 배당)"]),
                                "rules": unsure + (["조정 이익"] if p["base"] == "조정" else []) + (["현금 몫"] if guessed else []),
                                "why": f"{src(p)} {name} {rate:g}%{more(p)} × 주당 {base:,.0f}원({base_txt}"
                                       + (", 조정 이익을 순이익으로)" if p["base"] == "조정" else ")")
                                       + ("" if kind == "payout" else " × 전부 현금(현금 몫 모름)" if guessed else f" × 현금 {share:.0%}({share_txt})"),
                                "steps": [f"{name} {rate:g}%{more(p)} × 주당 순이익 {base:,.0f}원" + ("" if kind == "payout" else " (전부 현금으로 봄)" if guessed else f" × 현금 몫 {share:.0%}")
                                          + f" = 연간 {value:,.0f}원"]})
        elif kind == "budget":
            if same_plan(p):
                skip(p, "같은 계획에서 현금배당 총액을 따로 밝혀 그 금액을 씀", False)
            elif not sh or share is None and not INTERPRET["현금 몫"][view]:
                skip(p, "총환원 중 현금 몫을 모름 — 공격 해석에서 전부 현금" if sh else "주식 수를 모름")
            else:
                loose = share is None or x["share_src"] != p["src"]   # 현금 비율을 이 공시가 안 밝힘(과거 비율·다른 공시·모름)
                late = p.get("now", 1) < 1   # 자회사 배당수입 중 아직 안 들어온 몫이 있음
                now = 1 if INTERPRET["배당수입 시점"][view] else p.get("now", 1)
                cash = loose and INTERPRET["현금 몫"][view]
                value = p["lo"] * now * (1 if cash else share) / sh
                out.append({"role": "level", "pol": p, "value": value, "floor": False, "uses": ["주식 수", "현금 몫(총환원 중 배당)"],
                            "rules": unsure + [r for r, on in (("배당수입 시점", late), ("현금 몫", loose)) if on],
                            "why": f"{src(p)} 총주주환원 {p['lo'] / 1e8:,.0f}억원{more(p)}" + (f" × 올해 들어온 몫 {now:.0%}({p['now_txt']})" if now < 1 else " 전부 이번에" if late else "")
                                   + (" 전부 현금" if cash else f" × 현금 {share:.0%}({share_txt})") + f" ÷ {sh / 1e8:,.2f}억주",
                            "steps": [f"총주주환원 {won(p['lo'])}{more(p)}" + (f" × 올해 들어온 몫 {now:.0%}" if now < 1 else "")
                                      + (" (전부 현금으로 봄)" if cash else f" × 현금 몫 {share:.0%}") + f" ÷ {shares} = 연간 {value:,.0f}원"]})
        elif kind == "buyback":
            skip(p, "자사주 매입 — 배당 아님")
        elif kind == "high_div":
            skip(p, "고배당기업 해당 여부 공시 — 요건 금액은 KIND 고배당기업 현황으로 계산", False)
        else:
            skip(p, f"{slot} 회차 금액 — 결산 계산에 안 씀" if slot != "연간" else "결산 금액 계산에 안 쓰는 종류")
    return out

def stated(x):
    """회사 정책 — 해석(VIEWS)마다 정책 줄 의견 목록 {해석: [policy_levels 줄]}. 분기·중간은 그 회차 주당 금액 줄(exact) 하나만, 기본 해석으로.
    줄을 하나의 금액으로 모으는 건 판단부(company)"""
    if x["t"] == "결산배당":
        return {view: policy_levels(x, view) for view in VIEWS}
    q = policies(x, "기본").get(("dps", "분기" if x["t"] == "분기배당" else "중간", ""))
    more = " 이상" if q and q["hi"] is None else ""
    lines = [{"role": "skip", "pol": p, "why": f"{x['t']} 회차가 아닌 정책 — 결산 계산에서 씀", "open": False} for p in x["policy"].values() if p is not q] \
        + ([{"role": "exact" if q["hi"] else "level", "pol": q, "value": q["lo"] / q["adj"], "per": "회차", "why": f"{iso(q['date'])} {q['title']} {x['t']} 주당 {q['lo']:,.0f}원{more}",
             "steps": [f"회사가 {x['t']} 주당 {q['lo']:,.0f}원{more}으로 밝힘"]}] if q else [])
    return {"기본": lines} if lines else None

SIGNALS = [(history, tuple(GROUP)), (consensus_left, ("결산배당",)), (payout_eps, ("결산배당",)), (stated, tuple(GROUP)), (spread, tuple(GROUP))]   # 값 의견 (신호, 도는 배당 종류)
REFERENCE = ("payout_eps", "spread")   # 참고 신호 — 보여 주고 채점만, 판단에 안 씀(성향×이익 후보 214번 중 뽑힌 적 0번, SP 는 채점 전)

# ── 최소 의견 — "이 금액 아래로는 안 줌". 재료만 읽음, 어디에 씌울지는 판단부 ──
def high_div_need(x):
    """작년 고배당기업이면 올해도 요건을 채울 연간 DPS — 올해 이익배당금액 법 최소 ÷ 주식 수"""
    hd, sh, prev = x["high_div"], x["shares"], x["prev_adj"]
    if not (hd and x["div_last"] and x["div_base"] and x["asof"] >= law.ENACTED and x["fy"] + 1 <= law.LAST_YEAR and sh and prev and x["ni"] is not None):
        return None
    need = law.need(x["div_last"], x["div_base"], x["ni"], x["debt"])
    if not need:
        return None
    return {"value": need / sh, "uses": ["주식 수", "작년 연간 DPS", "올해 지배순이익", "부채비율", "고배당기업"],
            "why": f"고배당기업 유지 — 올해 이익배당금액 법 최소 {need / 1e8:,.0f}억(작년 {x['div_last'] / 1e8:,.0f}억 · 2024년 지급분 ≈ {law.BASE_YEAR}년분 {x['div_base'] / 1e8:,.0f}억 이상, 순이익 40% 또는 25% + 10% 증가) ÷ {sh / 1e8:,.2f}억주",
            "steps": [f"고배당기업 요건: 올해 이익배당 {won(need)} 이상 (작년 {won(x['div_last'])} · 2024년 지급분 ≈ {law.BASE_YEAR}년분 {won(x['div_base'])} 기준, 순이익 40% 또는 25% + 10% 증가)",
                      f"{won(need)} ÷ 주식 수 {sh / 1e8:,.2f}억주 = 연간 {need / sh:,.0f}원"]}

def round_floor(x):
    """결산 몫 바닥 [(이번 회차 금액, 이유)] — 그해 분기·중간 정규 금액(과거 분기 43회 중 0회, 중간 31회 중 3회 아래), 회사가 밝힌 최소 연간 주당을 회차로 나눈 몫"""
    out = []
    if x["reg_now"]:
        r = x["reg_now"]
        out.append((int(r["dps"]), f"올해 Q{r['q']} {r['type']} {int(r['dps']):,}원 아래로 안 줌"))
    mn = policies(x, "기본").get(("dps", "연간", ""))
    if mn and (v := this_round(x, {"value": mn["lo"], "per": "연간"})) > 0:
        out.append((math.ceil(v), f"{iso(mn['date'])} 회사가 밝힌 최소 연간 주당 {mn['lo']:,.0f}원에서 올해 이미 정한·남은 분기 몫을 뺀 {math.ceil(v):,}원 아래로 안 줌"))
    return out

BOUNDS = [(high_div_need, ("결산배당",)), (round_floor, ("결산배당",))]   # 최소 의견 (신호, 도는 배당 종류)

# ── 판단부 — 의견들이 만나는 유일한 곳 ──
def company(x, ops):
    """회사 정책 줄 의견 → 회사 정책 금액 하나 {value, per, tier, floor, basis, explain, aggr?}. tier 회사정함·회사범위 = 회사가 밝힌 금액(우리 값이 됨),
    정책계산 = 비율·총환원·고배당 요건으로 계산한 연간 금액 — 2025 결산에서 실제가 이 값 아래였던 회사는 38곳 중 2곳뿐이라 우리 값의 바닥으로 씀.
    회사가 정한 금액 > 현금 총액 범위(그 안에서 정책 계산 중 큰 값, 올해 이미 정한 배당 아래로 안 감, 벗어나면 경계 — 컨센은 판단부 estimate 가 봄, hi 상한) > 정책 계산 중 큰 값 —
    고배당 요건도 정책 계산 하나로 겨룸. 해석마다 골라 기본보다 큰 공격 값(aggr)과 기댄 해석 규칙을 범위로 — 기본 해석으로는 금액이 없고 공격 해석에만 있으면 value None.
    explain = 엑셀 메모 재료 {used 쓴 정책 줄, steps 기본 계산, aggr_steps 공격 계산, skipped [(정책 줄, 안 쓴 이유, 리서치로 풀 수 있나)]}"""
    lvs, hd, prev = ops.get("stated"), ops.get("high_div_need"), x["prev_adj"]
    if not lvs and not hd:
        return None
    lvs = lvs or {view: [] for view in VIEWS}
    rest = lambda used: [(r["pol"], r["why"] if r["role"] == "skip" else f"계산 연간 {r['value'] if r['role'] != 'range' else r['value'][0]:,.0f}원 — 더 큰 값을 골라 안 씀",
                          r.get("open", False))
                         for r in lvs["기본"] if r["pol"] and id(r["pol"]) not in used]   # 이 회차 메모의 '읽었지만 안 쓴 정책'
    exact = next((r for r in lvs["기본"] if r["role"] == "exact"), None)
    if exact:
        return {"value": exact["value"], "per": exact["per"], "tier": "회사정함", "floor": False, "basis": exact["why"],
                "explain": {"used": [exact["pol"]], "uses": [], "steps": exact["steps"], "skipped": rest({id(exact["pol"])})}}
    if x["t"] != "결산배당":   # 분기·중간 'N원 이상' — 바닥(정책계산)
        low = next((r for r in lvs["기본"] if r["role"] == "level"), None)
        return {"value": low and low["value"], "per": "회차", "tier": "정책계산", "floor": True, "basis": low and low["why"],
                "explain": {"used": [low["pol"]] if low else [], "uses": [], "steps": low["steps"] if low else [], "skipped": rest({id(low["pol"])} if low else set())}}

    def choose(view):
        """한 해석의 정책 줄들 + 고배당 요건 → 연간 금액 하나 {value, floor, why, rules, steps, used} 또는 None"""
        lv = lvs[view]
        rng = next((r for r in lv if r["role"] == "range"), None)
        cands = [r for r in lv if r["role"] == "level"]
        if hd:
            cut = INTERPRET["고배당 유지 비용"]
            over = hd["value"] > cut["기본"] * prev and not any(r["role"] == "range" and r["value"][0] >= hd["value"] for r in lv)   # 회사가 그만큼 이상 준다고 밝혔으면 해석 아님
            if not over or hd["value"] <= cut[view] * prev:
                cands.append({**hd, "role": "level", "pol": None, "floor": True, "rules": ["고배당 유지 비용"] if over else [],
                              "steps": hd["steps"] + ([f"작년 연간 {prev:,.0f}원의 {cut['기본']}배를 넘게 써야 함 — 기본 해석은 고배당을 포기한다고 봄"] if over else [])})
        if rng:
            lo, hi = rng["value"]
            want = max(cands, key=lambda r: r["value"], default={"value": lo, "why": "", "floor": True, "rules": [], "pol": None, "steps": []})
            v = min(max(want["value"], lo, x["paid"]), hi)
            return {"value": v, "hi": hi, "want": want["value"], "rng_rules": rng["rules"], "floor": want["floor"] or v > want["value"], "rules": rng["rules"] + want["rules"], "used": [rng["pol"], want["pol"]],
                    "why": rng["why"] + (f" (범위 안 {want['why']} {want['value']:,.0f}원)" if want["why"] and lo < want["value"] <= hi else ""),
                    "uses": rng["uses"] + want.get("uses", []),
                    "steps": rng["steps"] + want["steps"] + [f"{want['value']:,.0f}원이 범위 하한보다 낮아 하한 연간 {v:,.0f}원 사용" if v > want["value"]
                                                             else f"{want['value']:,.0f}원이 범위 상한보다 높아 상한 연간 {v:,.0f}원 사용" if v < want["value"]
                                                             else f"범위 안이라 연간 {v:,.0f}원 그대로 사용"]}
        if not cands:
            return None
        return {**max(cands, key=lambda r: r["value"]), "used": [max(cands, key=lambda r: r["value"])["pol"]]}
    base, bold = (choose(view) for view in VIEWS)
    if not bold:
        return {"value": None, "per": "연간", "explain": {"used": [], "uses": [], "steps": [], "skipped": rest(set())}} if rest(set()) else None
    ranged = not base or bold["value"] > base["value"]
    aggr = {"aggr": bold["value"], "aggr_hi": bold.get("hi"), "aggr_want": bold.get("want"), "aggr_rng_rules": bold.get("rng_rules"),
            "aggr_why": bold["why"], "rules": bold["rules"]} if ranged else {}
    used = [p for p in dict.fromkeys(id(p) for c in (base, bold if ranged else None) if c for p in c["used"] if p)]
    pols = {id(p): p for c in (base, bold) if c for p in c["used"] if p}
    explain = {"used": [pols[i] for i in used], "steps": base["steps"] if base else ["기본 해석으로는 금액을 못 냄"],
               "uses": list(dict.fromkeys((base or {}).get("uses", []) + (bold.get("uses", []) if ranged else []))),
               "aggr_steps": bold["steps"] if ranged else [], "skipped": rest(set(used))}
    tier = "회사범위" if any(r["role"] == "range" and r["pol"]["lo"] for r in lvs["기본"]) else "정책계산"   # 상한만 밝힌 현금 범위는 회사 금액이 아님
    if not base:
        return {"value": None, "per": "연간", "tier": tier, "floor": bold["floor"], "explain": explain, **aggr}
    return {"value": base["value"], "hi": base.get("hi"), "want": base.get("want"), "per": "연간", "tier": tier, "floor": base["floor"],
            "why": base["why"], "basis": f"{base['why']} → 연간 {base['value']:,.0f}원", "explain": explain, **aggr}

NAMES = {"history": "이력", "consensus_left": "컨센", "payout_eps": "성향×이익", "stated": "회사 정책", "spread": "SP 내재배당", "round_floor": "분기·최소 바닥"}

class Shelf(dict):
    """재료 창고 — 신호가 꺼낸 재료 칸을 기록(taken). 꺼낸 칸 = 그 신호의 쓴 재료(inputs.ITEM_OF 로 재료표 줄)"""
    def __init__(self, v):
        super().__init__(v)
        self.taken = set()

    def __getitem__(self, k):
        self.taken.add(k)
        return super().__getitem__(k)

    def get(self, k, default=None):
        self.taken.add(k)
        return super().get(k, default)

def this_round(x, c, key="value"):
    """연간 값 → 이번 회차 금액(회차 나누기, 이미 정한 배당을 빼는 유일한 곳). 결산 = 연간 − 올해 이미 정한 배당 − 남은 분기·중간 예상(직전 분기·중간 금액 유지),
    분기·중간 = (연간 − 이미 정한 배당) ÷ 남은 회차 수"""
    if c["per"] == "회차":
        return c[key]
    return c[key] - x["paid"] - (x["left"] - 1) * x["q_next"] if x["t"] == "결산배당" else (c[key] - x["paid"]) / x["left"]

def estimate(x):
    """금액 하나 + 범위 + 표시 둘(특별배당 가능성 — 결산에서 특별배당 이력과 올해 이익 튐이 같이 켜지면, 특별 몫 금액은 과거 검증에서 오차를 키워 더하지 않음 ·
    실적 서프라이즈 가능성 — 직전 2개 분기 순이익이 발표 전 컨센 상회). STEPS 순서:
    우리 값 = 회사가 밝힌 금액(회사정함·회사범위), 아니면 이력 값과 바닥(회사 정책 계산·고배당 요건·그해 분기·중간 금액·회사가 밝힌 최소 주당) 중 큰 값.
    시장 대조 = 믿을 만한 컨센이 있고 그 뒤 회사 공시가 없으면 컨센 — 우리 값과 DOUBT 넘게 다르면 amount_check(확인 목록). 컨센 뒤 회사 공시가 있으면 우리 값.
    금액은 회사가 딱 떨어지게 주는 단위(이력 의견의 직전 금액, 없으면 마지막 공시 금액)로 맞춤(바닥에서 나온 값은 올림)"""
    t, fy, final = x["t"], x["fy"], x["t"] == "결산배당"
    act, est = {}, {}
    for c in x["cons_q"]:
        if "ni_act" in c:
            act.setdefault(c["quarter"], c["ni_act"])
        if "ni" in c:
            est[c["quarter"]] = c["ni"]
    beat = [(q, act[q], est[q]) for q in sorted(act) if est.get(q)]
    surprise = ("실적 서프라이즈 가능성 — 직전 2개 분기 순이익이 컨센 상회 ("
                + ", ".join(f"{q[:4]}.{q[4:]} {a:,}억 vs 컨센 {e:,}억" for q, a, e in beat[-2:]) + ")"
                if len(beat) >= 2 and all(a > e for _, a, e in beat[-2:]) else "")
    hist = [v for f in range(fy - 5, fy) if (v := x["ni_by"].get(f)) and v > 0]
    special = (f"특별배당 가능성 — 특별배당 준 적 있음 + 올해 지배순이익 {x['ni'] / 1e8:,.0f}억이 평소({statistics.median(hist) / 1e8:,.0f}억)의 {SPECIAL_MULT}배 넘음"
               if final and x["special_seen"] and x["ni"] is not None and spiked(hist, x["ni"]) else "")
    shelves = {s.__name__: Shelf(x) for s, types in SIGNALS + BOUNDS if t in types}   # 신호마다 창고 — 꺼낸 재료를 기록
    ops = {s.__name__: s(shelves[s.__name__]) for s, types in SIGNALS + BOUNDS if t in types}   # 신호마다 의견 — 서로 모름
    got = {s.__name__: ops[s.__name__] for s, types in SIGNALS if t in types}
    got["stated"] = st = company(x, ops) if "stated" in got else None
    c = got.get("consensus_left")
    for key, hi, want in (("value", "hi", "want"), ("aggr", "aggr_hi", "aggr_want")):   # 회사가 밝힌 현금 총액 범위 안에서는 컨센이 정책 계산보다 크면 컨센(범위를 넘으면 상한)
        if st and c and st.get(hi) is not None and st.get(want) is not None and c["value"] > st[want]:
            old, st[key] = st[key], min(max(st[key], c["value"]), st[hi])
            st["explain"]["steps" if key == "value" else "aggr_steps"] += [f"범위 안에서 컨센 연간 {c['value']:,}원이 더 큼 → 연간 {st[key]:,.0f}원"] if st[key] > old else []
            st["explain"]["uses"] += ["연간 컨센 DPS"] if key == "value" and st[key] > old else []
            st.update(({"floor": st[key] > c["value"]} | ({"basis": f"{st['why']} (범위 안 컨센 {c['value']:,}원) → 연간 {st[key]:,.0f}원"} if st[key] > old else {}))
                      if key == "value" else {"rules": st["aggr_rng_rules"]})
    raws = {k: round(this_round(x, c)) for k, c in got.items() if c and c["value"] is not None}   # 신호가 낸 이번 회차 값 그대로
    rl = max(got["history"]["last"], 0) if got.get("history") else 0
    last = rl or x["last_dps"]
    unit = next((u for u in (1000, 500, 100, 50, 10, 5) if last % u == 0 and last >= 2 * u), 1)
    up = lambda v: next(math.ceil(v / u) * u for u in (unit, 500, 100, 50, 10, 5, 1) if u <= unit and math.ceil(v / u) * u <= v * 1.1)   # 올림이 요건의 10% 넘게 키우면 더 작은 단위로
    h = max(raws.get("history", 0), 0)
    fit = lambda v, floor: (rl if rl and rl < v <= rl * KEEP_PREV else up(v)) if floor else next((round(v / u) * u for u in (unit, 500, 100, 50, 10, 5, 1) if u <= unit and round(v / u)), 0)   # 단위보다 작으면 더 작은 단위로
    low, low_why = max([(0, "")] + (ops.get("round_floor") or []))
    told = bool(st) and st.get("value") is not None and st.get("tier") in ("회사정함", "회사범위")   # 회사가 금액을 밝힘
    pol = fit(raws["stated"], st["floor"]) if st and "stated" in raws and raws["stated"] > 0 else 0
    hist_v = fit(h, False) if h else 0
    cv = next((round(v / u) * u for v in [raws["consensus_left"]] for u in (unit, 500, 100, 50, 10, 5, 1) if u <= unit and abs(round(v / u) * u - v) <= 0.05 * v), 0) if c and raws.get("consensus_left", 0) > 0 else 0   # 컨센은 5% 안에서만 단위로
    mine, mine_pick = (pol, "stated") if told and pol else max((hist_v, "history"), (pol, "stated"), key=lambda p: p[0])   # 우리 값 — 회사가 밝힌 금액, 아니면 이력·바닥 중 큰 값
    mine, mine_pick = (mine, mine_pick) if mine or told and pol else (cv, "consensus_left")   # 둘 다 없으면 (믿기 어려운) 컨센
    mine, mine_pick = (low, "round_floor") if not (told and pol) and low > mine else (mine, mine_pick)   # 바닥이 더 크면 바닥
    stale = c and (not c["day"] or (x["asof"] - c["day"]).days > CONS_DAYS)
    distrust = next((why for bad, why in ((not final, "컨센 경로는 결산만"), (c and c["n"] < CONS_MIN, f"컨센 기관 {c and c['n']}곳"), (stale, "컨센 기준일 오래됨")) if bad), "") if c else "컨센 없음"
    market = not told and c and cv > 0 and not distrust and not c["news"]
    pick, value = (("round_floor", low) if low > cv else ("consensus_left", cv)) if market else (mine_pick, mine)
    grade = "없음" if not value else "회사" if told and pick == "stated" else "시장" if pick == "consensus_left" and market else "우리 계산"
    check = (f"우리 값 {mine:,}원({NAMES[mine_pick]})이 컨센 {value:,}원과 {abs(mine - value) / value:.0%} 다름 — 컨센 뒤 회사 공시가 없어 컨센을 씀, 우리 재료(정책 줄·이익·주식 수) 확인"
             if market and mine and abs(mine - value) > DOUBT * value else "")
    route = (f"시장 대조 — 컨센 기관 {c['n']}곳, 컨센 뒤 회사 공시 없음" + (" · 우리 값과 다름(확인 목록)" if check else "") if market
             else "우리 계산 — " + ("회사가 올해 금액(주당·현금배당 총액)을 밝힘" if grade == "회사" else distrust or (f"컨센 뒤 회사 공시({iso(c['news'])})" if c["news"] else "컨센 − 올해 이미 정한 배당이 0 이하")))
    aggr = fit(v, st["floor"]) if st and "aggr" in st and (v := round(this_round(x, st, "aggr"))) > 0 else 0   # 올해 이미 정한 배당이 넘으면 공격 값 없음
    bold = max(aggr, value)   # 공격 해석의 회사 정책으로 판단한 값
    calm = value if market else max(hist_v, low) or value   # 회사 정책을 빼고 판단한 값
    span = dict(zip(RANGE, (min(calm, value, mine if check else value), value, max(bold, mine if check else 0)))) if value else {}   # 시장 대조가 갈리면 우리 값도 범위 끝으로
    ranged = bool(span) and span["공격"] > value
    cands = {k: {"signal": k, "name": NAMES[k], "value": fit(v, (got[k] or {}).get("floor")) if k not in REFERENCE else max(v, 0), "basis": got[k]["basis"],
                 "grade": "참고" if k in REFERENCE else "시장" if k == "consensus_left" else "회사" if k == "stated" and told else "우리 계산"}
             for k, v in raws.items() if k not in REFERENCE and v > 0 or k in REFERENCE}
    paid_txt = (f" − 올해 이미 정한 배당 {x['paid']:,.0f}원" if x["paid"] else "") + ("" if x["left"] == 1 else f" ÷ 남은 {x['left']}회" if not final
                                                                               else f" − 남은 분기·중간 {x['left'] - 1}회 × {x['q_next']:,.0f}원(직전 금액 유지)")
    def steps(c, key, raw, final):
        """신호 계산 줄 + 이번 회차로(연간이면 이미 정한 배당 빼기) + 단위·바닥 맞춤 — 엑셀 메모"""
        return ([f"연간 {c[key]:,.0f}원{paid_txt} = {raw:,}원"] if c["per"] == "연간" and paid_txt else []) \
            + ([f"단위·바닥 맞춤 → {final:,}원"] if final is not None and final != raw else [])
    pol_out = lambda p: {"src": f"{iso(p['date'])} {p.get('title', '')}", "quote": p.get("quote") or p.get("text", ""), "read": policy_text([p]), "sig": p.get("sig"),
                         "check": p.get("check", ""), "note": p.get("note", "")} if p else None
    explain = {}
    for k, c_ in got.items():
        if not c_:
            continue
        ex = c_.get("explain", {})
        explain[k] = {"steps": (ex["steps"] if ex else [c_["basis"]] if c_["value"] is not None else []) + (steps(c_, "value", raws[k], cands[k]["value"] if k in cands else None) if k in raws else []),
                      "aggr_steps": ex.get("aggr_steps", []) + (steps(c_, "aggr", round(this_round(x, c_, "aggr")), aggr or None) if ex.get("aggr_steps") else []),
                      "used": [pol_out(p) for p in ex.get("used", [])],
                      "uses": list(dict.fromkeys((ex["uses"] if "uses" in ex else [ITEM_OF[f] for f in shelves[k].taken if f in ITEM_OF])
                                                 + (["올해 이미 정한 배당"] if c_["per"] == "연간" and paid_txt else []))),
                      "skipped": [{**pol_out(p), "why": why, "open": op} for p, why, op in ex.get("skipped", []) if p]}
    explain["round_floor"] = {"steps": [low_why] if low else [], "uses": [ITEM_OF[f] for f in shelves.get("round_floor", Shelf({})).taken if f in ITEM_OF], "used": [], "skipped": []}
    uses = list(dict.fromkeys((["회사 정책"] if pick == "stated" and explain["stated"]["used"] else []) + explain[pick]["uses"])) if value else []   # 6: 금액을 정한 정책 줄도 쓴 재료
    lean = ([f"{i} — {x['guess'][i]}" for i in uses if i in x["guess"]]
            + ([f"남은 분기·중간 {x['left'] - 1}회를 직전 금액 {x['q_next']:,.0f}원으로 봄"] if value and final and x["left"] > 1 and x["q_next"] else [])   # 7
            + ([f"과거 배당 습관({got['history'].get('method', '직전 회차')}) 그대로 간다고 봄"] if value and pick == "history" else [])
            + (["결산을 올해 분기·중간 금액·회사 최소 아래로 안 준다고 봄"] if value and pick == "round_floor" else []))
    sure = "" if not value else "계산 확정" if pick == "stated" and not lean else "예상"   # 계산 확정 = 회사가 밝힌 규칙·금액에 확정 재료만 넣음
    basis = (low_why if pick == "round_floor" else got[pick]["basis"] + ("" if got[pick]["per"] == "회차" else paid_txt)) if value else ""
    empty = (f"작년({fy - 1}) 결산배당 안 함 — 올해 근거({x['evidence'] or '없음'})로는 금액을 못 정함" if final and x["last_final"] == 0 else "금액 이력 없음")
    return {"per_share": str(value) if value else "", "amount_route": route, "amount_range": span, "amount_rules": (st["rules"] if ranged and st and aggr > value else []) + (["시장 대조"] if check else []), "amount_raw": raws,
            "amount_raw_aggr": {"stated": aggr} if ranged and aggr else {},   # 공격 해석으로 낸 신호 값 — 엑셀 신호 칸에 기본~공격
            "amount_basis": f"{basis} [{route}]" + (" · " + " ~ ".join(f"{k} {v:,}원" for k, v in span.items()) + f"({st['aggr_why']})" if ranged and st and st.get("aggr_why") else "") if value else empty,
            "amount_from": list(dict.fromkeys(k for k in (pick if value else None, "stated" if ranged and aggr > value else None, mine_pick if check else None) if k)),   # 범위를 낸 신호
            "amount_range_why": {"보수": f"우리 값 {NAMES[mine_pick]} {mine:,}원 — 컨센과 갈림(시장 대조)" if check and mine < value
                                         else f"회사 정책 빼고 판단: {NAMES['history']} {hist_v:,}원" if span and span["보수"] < value else "",
                                 "공격": f"우리 값 {NAMES[mine_pick]} {mine:,}원 — 컨센과 갈림(시장 대조)" if check and mine > value and mine >= bold
                                         else (f"갈린 해석 {' · '.join(st['rules'])} — " if st["rules"] else "회사 정책 공격 해석 — ") + st["aggr_why"]
                                         if ranged and st and st.get("aggr_why") else ""} if span else {},
            "amount_explain": explain,   # 신호별 계산 줄·쓴 정책·안 쓴 정책 — 엑셀 메모
            "amount_special": special, "amount_surprise": surprise, "amount_check": check,
            "amount_method": (got.get("history") or {}).get("method", ""),
            "amount_signals": [{k: c_[k] for k in ("signal", "name", "value", "basis", "grade")} for c_ in cands.values()],
            "amount_cands": " · ".join(f"{c_['name']} {c_['value']:,}원" for c_ in cands.values()),
            "amount_pick": pick if value else "", "amount_uses": uses, "amount_grade": grade,
            "amount_sure": sure, "amount_lean": lean}   # 확정도(계산 확정·예상)와 기댄 예상 재료
