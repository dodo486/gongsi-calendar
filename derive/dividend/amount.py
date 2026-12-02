# -*- coding: utf-8 -*-
"""배당 금액 — 금액 재료(inputs.for_amount 의 v)만 읽는다. 날짜는 date.
신호는 재료만 읽고 의견만 낸다 — 서로 모름. 값 의견(SIGNALS: {value, per, basis, tier?, floor?}, 회사 정책은 해석마다 정책 줄 목록)과
최소 의견(BOUNDS: 이 금액 아래로는 안 줌). per 연간 = 연간 DPS, 회차 = 이번 회차 DPS.
판단부(estimate)만 의견들을 만나게 해 STEPS 순서로 금액 하나로 모은다.
USES = 신호마다 읽는 재료(확인 목록이 "이 금액에 쓰인 재료"를 고를 때)"""
import math, statistics
from core.krx_cal import iso
from core import futures
from derive.dividend import law
from derive.dividend.facts import spiked, SPECIAL_MULT, GROUP, NET_BASES, policy_text

EARN_UP, MIN_SAMPLES = 1.1, 20   # 이익 증가 회사 배당 증가율 — 그 사업연도 전 해들에서 배움
CONS_MIN, CONS_DAYS = 3, 90   # 컨센을 믿는 기관 수·기준일 신선도
KEEP_PREV = 1.01   # 최소 요건 값이 직전 같은 회차 금액보다 이만큼 이내로만 크면 직전 금액(주식 수가 조금 줄어 1원 넘친 경우)
INTERPRET = {   # 해석이 둘인 규칙 — 데이터로 아직 못 정한 가정 하나씩. 기본 = 장부 금액, 공격 = 범위 끝. 앞으로 채점(verify)이 규칙별로 어느 쪽이 맞았나 셈. 장부·엑셀은 desc 를 읽음
    "현금 몫": {"기본": False, "공격": True, "desc": "총환원 금액 공시가 현금 비율을 안 밝히면 — 기본: 과거 비율 · 공격: 전부 현금"},
    "배당수입 시점": {"기본": False, "공격": True, "desc": "자회사 배당수입 연동 총환원 — 기본: 올해 들어온 몫만 · 공격: 전부 이번에"},
    "고배당 유지 비용": {"기본": 2, "공격": math.inf,
                   "desc": "고배당기업 유지에 작년 DPS 의 {기본}배 넘게 필요하면(회사가 그만큼 준다고 안 밝힘) — 기본: 포기 · 공격: 유지 (2025 요건 충족 회사들의 필요 인상은 최대 1.48배)"},
    "확정 안 된 정책": {"기본": False, "공격": True, "desc": "회사가 목표·검토로만 밝힌 정책(\"~까지 확대 목표\", \"배당 검토\") — 기본: 안 씀 · 공격: 씀"},
    "조정 이익": {"기본": False, "공격": True, "desc": "분모가 조정 이익(일회성·비경상 제외 등 우리가 모르는 이익)인 비율 정책 — 기본: 금액 못 냄 · 공격: 순이익으로 근사"},
}   # desc 의 {기본}·{공격} 은 그 규칙의 값
RANGE = {"보수": "회사 정책을 빼고 고른 값", "기본": "장부 금액(INTERPRET 기본 해석)", "공격": "회사 정책을 INTERPRET 공격 해석으로 고른 값"}   # 범위 끝 — 장부·엑셀은 이 표를 읽음
VIEWS = tuple(k for k in RANGE if k != "보수")   # 해석 = 범위 끝 중 회사 정책을 쓰는 둘
STEPS = ("신호 표 — 배당 종류에 맞는 신호만 후보를 냄", "이번 회차로(this_round) — 연간 후보는 올해 이미 정한 배당을 빼고 남은 회차 수로 나눔",
         "단위·바닥 — 직전 금액의 단위로 맞추고 그해 분기·중간 금액·회사가 밝힌 최소 주당 아래로 안 줌", "고르기(select) — 금액 구분 순서에서 후보가 있는 첫 구분, 그 안에서 가운데 값")   # 금액 단계 — 장부·엑셀은 이 표를 읽음
USES = {"repeat_last": ("작년 결산 몫", "올해 이미 정한 배당"), "consensus_left": ("연간 컨센 DPS", "올해 이미 정한 배당"),
        "payout_eps": ("과거 배당성향(3년)", "올해 순이익(EPS)", "올해 이미 정한 배당"), "earn_up": ("작년 결산 몫", "올해 지배순이익"),
        "spread": ("스프레드 시세",),
        "stated": ("회사 정책", "올해 순이익(EPS)", "주식 수", "현금 몫(총환원 중 배당)", "작년 연간 DPS", "올해 이미 정한 배당", "밸류업 공시", "부채비율", "고배당기업")}


AMOUNT_GRADES = {   # 금액 구분 = 그 숫자를 누가 냈나. 날짜 구분(date.GRADES)과 같은 태그. 장부·화면·엑셀은 이 표만 읽음
    # tiers = 고르는 순서(select) — 신호 후보의 tier, 위 구분부터 차례로 후보가 있는 첫 tier
    "공시": {"rank": 0, "tag": "확정", "label": "[확정] 금액 공시", "desc": "회사가 현금배당결정 공시를 냄 — 금액 확정", "tiers": ()},
    "회사": {"rank": 1, "tag": "예상", "label": "[예상] 회사가 밝힌 금액",
             "desc": "회사가 정책 공시에 올해 주당 금액(회사정함)이나 현금배당 총액(회사범위 — ÷ 주식 수, 범위 안에서 정책·컨센 중 큰 값)을 밝힘", "tiers": ("회사정함", "회사범위")},
    "시장": {"rank": 2, "tag": "예상", "label": "[예상] 시장 컨센",
             "desc": f"믿을 만한 네이버 연간 주당배당금 컨센(결산·기관 {CONS_MIN}곳 이상·{CONS_DAYS}일 안·그 뒤 회사 공시 없음) − 올해 이미 정한 배당", "tiers": ("시장추정",)},
    "우리 계산": {"rank": 3, "tag": "예상", "label": "[예상] 우리 계산",
               "desc": "회사 정책 비율(배당성향·총주주환원율·총환원 금액·고배당 요건) × 이익·주식 수(정책계산) > 직전 반복·이익 반영·믿기 어려운 컨센 중 가운데 값(과거패턴) "
                       "— 무엇으로 했는지는 금액 근거", "tiers": ("정책계산", "과거패턴")},
    "없음": {"rank": 4, "tag": "미정", "label": "[미정] 금액 없음", "desc": "쓸 근거가 없음(작년 결산을 안 했고 회사 정책·컨센도 없음 등)", "tiers": ()},
}
GRADE_OF = {t: g for g, d in AMOUNT_GRADES.items() for t in d["tiers"]}   # 후보 tier → 금액 구분

def learn(s):
    """수집대상 표본(inputs.samples) → 이익 증가 회사의 결산 배당 증가율 dps_up (사업연도별, 그 전 해들만)"""
    up = [(fy, fin / pfin) for fy, ni, ni_prev, fin, pfin in s["growth"] if fin and pfin and ni > 0 and ni_prev > 0 and ni >= EARN_UP * ni_prev]
    fys = {fy for fy, _ in up}
    return {"dps_up": {fy: statistics.median(xs) for fy in range(min(fys, default=0) + 1, max(fys, default=0) + 2)
                       if len(xs := [r for f, r in up if f < fy]) >= MIN_SAMPLES}}

def split_txt(adj):
    return f" · 그 뒤 {'분할' if adj > 1 else '병합'} 1주→{adj:g}주 보정" if adj != 1 else ""

def repeat_last(x, med):
    """직전 같은 배당 반복 — 결산은 작년 결산(올해 분기·중간을 시작했거나 작년 결산 몫을 모르면 작년 연간), 분기·중간은 직전 같은 종류 정규 회차. 분할·병합은 예상 기준일 주식 기준.
    2배 넘게 뛴 회차도 건너뛰지 않음 — 6년 이력에서 그런 해 40번 중 26번은 다음 해도 유지(실제 인상), 뛴 금액 반복이 오차 37% vs 63%.
    작년 결산 몫을 모를 때 작년 연간 반복(재개·첫 회차 오차 중앙 31.7→28.5%, 추정 연구 실험 1-g)"""
    fy, r = x["fy"], x["reg_last"]
    if x["t"] != "결산배당":
        return r and {"value": int(r["dps"]) / r["adj"], "per": "회차", "basis": f"직전 회차({r['fy']} Q{r['q']}) {int(r['dps']):,}원 반복" + split_txt(r["adj"])}
    if x["started"]:
        q, annual = x["reg_now"], {"value": x["prev_adj"], "per": "연간", "basis": f"올해 {x['reg_now']['type']} 시작 — 작년 연간 {x['prev_adj']:,.0f}원"}
        return annual if round(this_round(x, annual)) > int(q["dps"]) else {"value": int(q["dps"]), "per": "회차", "basis": f"올해 {q['type']} 시작 — 올해 Q{q['q']} {int(q['dps']):,}원 반복"}
    if x["last_final"] is None:
        return x["prev_adj"] and {"value": x["prev_adj"], "per": "연간", "basis": f"작년({fy - 1}) 결산 몫 모름 — 작년 연간 {x['prev_adj']:,.0f}원 반복"}
    return x["last_final"] and {"value": x["last_final"] / x["last_adj"], "per": "회차",
                                "basis": f"작년({fy - 1}) 결산 {x['last_final']:,}원 반복" + split_txt(x["last_adj"])}

def consensus_left(x, med):
    """연간 주당배당금 컨센서스 — 결산·기관 CONS_MIN 곳 이상·기준일 CONS_DAYS 일 안·그 뒤 회사 공시 없음이면 시장추정, 아니면 과거 패턴 가운데 값의 한 표"""
    c = x["cons_dps"]
    if not c:
        return None
    stale = not x["cons_day"] or (x["asof"] - x["cons_day"]).days > CONS_DAYS
    distrust = next((why for bad, why in ((x["t"] != "결산배당", "컨센 경로는 결산만"), (x["cons_n"] < CONS_MIN, f"컨센 기관 {x['cons_n']}곳"),
                                          (x["cons_news"], f"컨센 뒤 회사 공시({iso(x['cons_news'])})"), (stale, "컨센 기준일 오래됨")) if bad), "")
    return {"value": c["dps"], "per": "연간", "tier": "과거패턴" if distrust else "시장추정", "distrust": distrust,
            "basis": f"{iso(c['date'])} 네이버 연간 주당배당금 컨센 {c['dps']:,}원"}

def payout_eps(x, med):
    """최근 3년 배당성향 중앙값 × 올해 EPS — 작년 결산을 안 했으면 그 전 성향은 근거가 못 됨(재개는 회사 공시·컨센으로만)"""
    if not x["pays"] or x["last_final"] == 0 or x["eps"] <= 0:
        return None
    po = statistics.median(x["pays"])
    return {"value": po / 100 * x["eps"], "per": "연간", "tier": "참고", "basis": f"배당성향 {po:.1f}%(최근 {len(x['pays'])}년 중앙) × {x['eps_txt']}"}

def earn_up(x, med):
    """올해 지배순이익(추정)이 작년보다 EARN_UP 배 이상 는 회사만 — 직전 반복 × 과거 그런 회사들의 결산 배당 증가율"""
    rl, k = repeat_last(x, med), med["dps_up"].get(x["fy"])
    if not rl or not k or x["ni_prev"] <= 0 or x["ni"] < EARN_UP * x["ni_prev"]:
        return None
    return {"value": round(this_round(x, rl)) * k, "per": "회차",
            "basis": f"지배순이익 작년 {x['ni_prev'] / 1e8:,.0f}억 → 올해 {x['ni'] / 1e8:,.0f}억, 이렇게 늘었던 회사들 배당 {k:.2f}배 × " + rl["basis"]}

def spread(x, med):
    """선물 스프레드 내재 배당 — 이번 회차 배당락이 스프레드 안(근월물 만기 < 배당락일 ≤ 차월물 만기)일 때만 거꾸로 푼다(시세는 재료표에 늘).
    SP 이론가 = 차월물 이론가 − 근월물 이론가(core.futures, 각각 배당 없이). 차월물만 배당만큼 싸지므로
    구간 배당 = (SP 이론가 − SP 거래가격) ÷ 배당락일~차월물 만기 이자, 이번 회차 = 구간 배당 − 같은 구간의 다른 확정 배당"""
    s = x["spread"]
    if not s:
        return None
    sp_theo = futures.spread_theo(s["spot"], s["rate"], s["days_near"], s["days_far"])
    value = (sp_theo - s["price"]) / futures.carry(s["rate"], s["days_far"] - s["days_ex"]) - s["others"]
    return {"value": value if s["inside"] else None, "per": "회차", "tier": "참고",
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
    별도 기준 정책은 별도 순이익 올해 분기 실적 합 ÷ 주식 수(자회사 배당이 상반기에 몰려 ×4/3 하면 과대 — 과거 21건 오차 중앙 3.3% vs 17.5%).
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
    to_annual = {"연간": 0, "결산": x["paid"]}   # 결산 금액 + 올해 이미 정한 배당 = 연간 — 고르기는 연간 금액으로
    paid_use = {"연간": [], "결산": ["올해 이미 정한 배당"]}
    plus = {"연간": lambda v: "", "결산": lambda v: f" + 올해 이미 정한 배당 {x['paid']:,.0f}원 = 연간 {v:,.0f}원" if x["paid"] else ""}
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
                base, base_txt = ((x["sep_eps"], f"별도 순이익 올해 분기 실적 합 ÷ {sh / 1e8:,.2f}억주") if x["sep_eps"] and (p["base"] == "별도" or p["base"] == "조정" and eps <= 0)
                                  else (eps, x["eps_txt"]))
                k = 1 if kind == "payout" else share
                name = "목표 배당성향" if kind == "payout" else "총주주환원율"
                if base <= 0:
                    skip(p, "올해 순이익이 0 이하", False)
                elif k is None:
                    skip(p, "총환원 중 현금 몫을 모름")
                elif rate / 100 * base * k > cap:
                    skip(p, f"순이익 × 비율이 작년·컨센 DPS의 {SPECIAL_MULT}배를 넘어 일회성 이익으로 보고 뺌", False)
                else:
                    value = rate / 100 * base * k
                    out.append({"role": "level", "pol": p, "value": value, "floor": kind == "payout" and p["hi"] is None,
                                "uses": ["올해 순이익(EPS)"] + ([] if kind == "payout" else ["현금 몫"]),
                                "rules": unsure + (["조정 이익"] if p["base"] == "조정" else []),
                                "why": f"{src(p)} {name} {rate:g}%{more(p)} × 주당 {base:,.0f}원({base_txt}"
                                       + (", 조정 이익을 순이익으로)" if p["base"] == "조정" else ")")
                                       + ("" if kind == "payout" else f" × 현금 {share:.0%}({share_txt})"),
                                "steps": [f"{name} {rate:g}%{more(p)} × 주당 순이익 {base:,.0f}원" + ("" if kind == "payout" else f" × 현금 몫 {share:.0%}")
                                          + f" = 연간 {value:,.0f}원"]})
        elif kind == "budget":
            if same_plan(p):
                skip(p, "같은 계획에서 현금배당 총액을 따로 밝혀 그 금액을 씀", False)
            elif share is None or not sh:
                skip(p, "총환원 중 현금 몫을 모름")
            else:
                loose = x["share_src"] != p["src"]   # 현금 비율을 이 공시가 안 밝힘(과거 비율·다른 공시)
                late = p.get("now", 1) < 1   # 자회사 배당수입 중 아직 안 들어온 몫이 있음
                now = 1 if INTERPRET["배당수입 시점"][view] else p.get("now", 1)
                cash = loose and INTERPRET["현금 몫"][view]
                value = p["lo"] * now * (1 if cash else share) / sh
                out.append({"role": "level", "pol": p, "value": value, "floor": False, "uses": ["주식 수", "현금 몫"],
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

def stated(x, med):
    """회사 정책 — 해석(VIEWS)마다 정책 줄 의견 목록 {해석: [policy_levels 줄]}. 분기·중간은 그 회차 주당 금액 줄(exact) 하나만, 기본 해석으로.
    줄을 하나의 금액으로 모으는 건 판단부(company)"""
    if x["t"] == "결산배당":
        return {view: policy_levels(x, view) for view in VIEWS}
    q = policies(x, "기본").get(("dps", "분기" if x["t"] == "분기배당" else "중간", ""))
    more = " 이상" if q and q["hi"] is None else ""
    lines = [{"role": "skip", "pol": p, "why": f"{x['t']} 회차가 아닌 정책 — 결산 계산에서 씀", "open": False} for p in x["policy"].values() if p is not q] \
        + ([{"role": "exact", "pol": q, "value": q["lo"] / q["adj"], "per": "회차", "why": f"{iso(q['date'])} {q['title']} {x['t']} 주당 {q['lo']:,.0f}원{more}",
             "steps": [f"회사가 {x['t']} 주당 {q['lo']:,.0f}원{more}으로 밝힘"]}] if q else [])
    return {"기본": lines} if lines else None

SIGNALS = [(repeat_last, tuple(GROUP)), (consensus_left, tuple(GROUP)), (payout_eps, ("결산배당",)), (earn_up, ("결산배당",)), (stated, tuple(GROUP)),
           (spread, tuple(GROUP))]   # 값 의견 (신호, 도는 배당 종류)

# ── 최소 의견 — "이 금액 아래로는 안 줌". 재료만 읽음, 어디에 씌울지는 판단부 ──
def high_div_need(x, med):
    """작년 고배당기업이면 올해도 요건을 채울 연간 DPS — 올해 이익배당금액 법 최소 ÷ 주식 수"""
    hd, sh, prev = x["high_div"], x["shares"], x["prev_adj"]
    if not (hd and x["div_last"] and x["div_base"] and x["asof"] >= law.ENACTED and x["fy"] + 1 <= law.LAST_YEAR and sh and prev):
        return None
    need = law.need(x["div_last"], x["div_base"], x["ni_now"], x["debt"])
    if not need:
        return None
    return {"value": need / sh, "uses": ["주식 수", "작년 연간 DPS", "올해 지배순이익", "부채비율", "고배당기업"],
            "why": f"고배당기업 유지 — 올해 이익배당금액 법 최소 {need / 1e8:,.0f}억(작년 {x['div_last'] / 1e8:,.0f}억 · {law.BASE_YEAR}년분 {x['div_base'] / 1e8:,.0f}억 이상, 순이익 40% 또는 25% + 10% 증가) ÷ {sh / 1e8:,.2f}억주",
            "steps": [f"고배당기업 요건: 올해 이익배당 {won(need)} 이상 (작년 {won(x['div_last'])} · {law.BASE_YEAR}년분 {won(x['div_base'])} 기준, 순이익 40% 또는 25% + 10% 증가)",
                      f"{won(need)} ÷ 주식 수 {sh / 1e8:,.2f}억주 = 연간 {need / sh:,.0f}원"]}

def keep_last(x, med):
    """작년보다 배당을 안 줄일 회사(밸류업 공시를 냈거나 작년 실적으로 고배당기업) — 작년 연간 DPS"""
    return x["prev_adj"] if x["valueup"] or x["high_div"] else None

def round_floor(x, med):
    """결산 몫 바닥 [(이번 회차 금액, 이유)] — 그해 분기·중간 정규 금액(과거 분기 43회 중 0회, 중간 31회 중 3회 아래), 회사가 밝힌 최소 연간 주당 − 올해 이미 정한 배당"""
    out = []
    if x["reg_now"]:
        r = x["reg_now"]
        out.append((int(r["dps"]), f"올해 Q{r['q']} {r['type']} {int(r['dps']):,}원 아래로 안 줌"))
    mn = policies(x, "기본").get(("dps", "연간", ""))
    if mn and mn["lo"] > x["paid"]:
        out.append((math.ceil(mn["lo"] - x["paid"]), f"{iso(mn['date'])} 회사가 밝힌 최소 주당 {mn['lo']:,.0f}원 − 올해 이미 정한 {x['paid']:,.0f}원 아래로 안 줌"))
    return out

BOUNDS = [(high_div_need, ("결산배당",)), (keep_last, ("결산배당",)), (round_floor, ("결산배당",))]   # 최소 의견 (신호, 도는 배당 종류)

# ── 판단부 — 의견들이 만나는 유일한 곳 ──
def company(x, ops):
    """회사 정책 줄 의견 → 회사 정책 금액 하나 {value, per, tier, floor, basis, explain, aggr?}.
    회사가 정한 금액 > 현금 총액 범위(그 안에서 정책 계산·컨센 중 큰 값, 올해 이미 정한 배당 아래로 안 감, 벗어나면 경계) > 정책 계산 중 큰 값 —
    고배당 요건도 정책 계산 하나로 겨루고, 작년 유지 회사는 작년 DPS 아래로 안 줌(2025: 최소치 그대로 오차 28%, 작년 바닥 14.5%).
    해석마다 골라 기본보다 큰 공격 값(aggr)과 기댄 해석 규칙을 범위로 — 기본 해석으로는 금액이 없고 공격 해석에만 있으면 value None.
    explain = 엑셀 메모 재료 {used 쓴 정책 줄, steps 기본 계산, aggr_steps 공격 계산, skipped [(정책 줄, 안 쓴 이유, 리서치로 풀 수 있나)]}"""
    lvs, hd, last, cons, prev = ops.get("stated"), ops.get("high_div_need"), ops.get("keep_last"), ops.get("consensus_left"), x["prev_adj"]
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
    if x["t"] != "결산배당":
        return {"value": None, "per": "회차", "explain": {"used": [], "uses": [], "steps": [], "skipped": rest(set())}}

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
            want = max(cands + ([{"value": cons["value"], "why": "컨센", "floor": False, "rules": [], "pol": None,
                                  "uses": ["연간 컨센 DPS"], "steps": [f"정책만으로는 금액이 안 정해짐 → 컨센 연간 {cons['value']:,.0f}원을 봄"]}] if cons else []),
                       key=lambda r: r["value"], default={"value": lo, "why": "", "floor": True, "rules": [], "pol": None, "steps": []})
            v = min(max(want["value"], lo, x["paid"]), hi)
            return {"value": v, "floor": want["floor"] or v > want["value"], "rules": rng["rules"] + want["rules"], "used": [rng["pol"], want["pol"]],
                    "why": rng["why"] + (f" (범위 안 {want['why']} {want['value']:,.0f}원)" if want["why"] and want["value"] > lo else ""),
                    "uses": rng["uses"] + want.get("uses", []),
                    "steps": rng["steps"] + want["steps"] + [f"{want['value']:,.0f}원이 범위 하한보다 낮아 하한 연간 {v:,.0f}원 사용" if v > want["value"]
                                                             else f"{want['value']:,.0f}원이 범위 상한보다 높아 상한 연간 {v:,.0f}원 사용" if v < want["value"]
                                                             else f"범위 안이라 연간 {v:,.0f}원 그대로 사용"]}
        if not cands:
            return None
        choice = max(cands, key=lambda r: r["value"])
        if last and choice["value"] < last:
            return {"value": last, "floor": True, "rules": [], "used": [choice["pol"]], "uses": choice.get("uses", []) + ["작년 연간 DPS", "밸류업 공시", "고배당기업"],
                    "why": f"정책 최소({choice['why']})가 작년보다 낮음 → 밸류업·고배당 회사라 작년 DPS {last:,.0f}원 유지",
                    "steps": choice["steps"] + [f"작년 연간 {last:,.0f}원보다 낮음 → 밸류업·고배당 회사라 작년 금액 유지"]}
        return {**choice, "used": [choice["pol"]]}
    base, bold = (choose(view) for view in VIEWS)
    if not bold:
        return {"value": None, "per": "연간", "explain": {"used": [], "uses": [], "steps": [], "skipped": rest(set())}} if rest(set()) else None
    ranged = not base or bold["value"] > base["value"]
    aggr = {"aggr": bold["value"], "aggr_why": bold["why"], "rules": bold["rules"]} if ranged else {}
    used = [p for p in dict.fromkeys(id(p) for c in (base, bold if ranged else None) if c for p in c["used"] if p)]
    pols = {id(p): p for c in (base, bold) if c for p in c["used"] if p}
    explain = {"used": [pols[i] for i in used], "steps": base["steps"] if base else ["기본 해석으로는 금액을 못 냄"],
               "uses": list(dict.fromkeys((base or {}).get("uses", []) + (bold.get("uses", []) if ranged else []))),
               "aggr_steps": bold["steps"] if ranged else [], "skipped": rest(set(used))}
    if not base:
        return {"value": None, "per": "연간", "floor": bold["floor"], "explain": explain, **aggr}
    return {"value": base["value"], "per": "연간", "tier": "회사범위" if any(r["role"] == "range" for r in lvs["기본"]) else "정책계산", "floor": base["floor"],
            "basis": f"{base['why']} → 연간 {base['value']:,.0f}원", "explain": explain, **aggr}

NAMES = {"repeat_last": "직전 반복", "consensus_left": "컨센", "payout_eps": "성향×이익", "earn_up": "이익 반영", "stated": "회사 정책", "spread": "SP 내재배당"}

def this_round(x, c, key="value"):
    """후보 → 이번 회차 금액. 연간이면 올해 이미 정한 배당을 빼고 남은 회차 수로 나눔(이미 정한 배당을 빼는 유일한 곳)"""
    return c[key] if c["per"] == "회차" else (c[key] - x["paid"]) / x["left"]

def select(cands):
    """후보 {이름: 후보} → 고른 이름. GRADE_OF(구분표 tiers) 순서로 후보가 있는 첫 tier, 그 안에서 가운데 값(짝수면 낮은 쪽 — 실제 신호 하나라 근거가 남음).
    과거 패턴끼리 서로 다른 방향으로 틀릴 때 튀는 하나를 막음"""
    for t in GRADE_OF:
        tier = sorted((c["value"], k) for k, c in cands.items() if c["tier"] == t)
        if tier:
            return tier[(len(tier) - 1) // 2][1]
    return None

def estimate(x, med):
    """금액 하나 + 표시 둘 — 특별배당 가능성(결산에서 특별배당 이력과 올해 이익 튐이 같이 켜지면,
    특별 몫 금액은 과거 검증에서 오차를 키워 더하지 않음), 실적 서프라이즈 가능성(직전 2개 분기 순이익이 발표 전 컨센 상회).
    후보는 회사가 딱 떨어지게 주는 단위(직전 반복 금액, 없으면 마지막 공시 금액의 단위)로 맞추고(최소 요건에서 나온 값 floor 는 올림), 결산 몫은 바닥 아래로 안 줌 —
    그해 분기·중간 정규 금액(과거 분기 43회 중 0회, 중간 31회 중 3회), 회사가 밝힌 최소 연간 주당 금액 − 올해 이미 정한 배당"""
    t, fy, final = x["t"], x["fy"], x["t"] == "결산배당"
    act, est = {}, {}
    for c in x["cons_q"]:
        if "ni_act" in c:
            act.setdefault(c["quarter"], c["ni_act"])
        if "ni" in c:
            est[c["quarter"]] = c["ni"]
    beat = [(q, act[q], est[q]) for q in sorted(act) if est.get(q)]
    surprise = (f"실적 서프라이즈 가능성 — 직전 2개 분기 순이익이 컨센 상회 ("
                + ", ".join(f"{q[:4]}.{q[4:]} {a:,}억 vs 컨센 {e:,}억" for q, a, e in beat[-2:]) + ")"
                if len(beat) >= 2 and all(a > e for _, a, e in beat[-2:]) else "")
    special = (f"특별배당 가능성 — 특별배당 준 적 있음 + 올해 지배순이익 {x['ni'] / 1e8:,.0f}억이 평소({statistics.median(x['ni_hist']) / 1e8:,.0f}억)의 {SPECIAL_MULT}배 넘음"
               if final and x["special_seen"] and spiked(x["ni_hist"], x["ni"]) else "")
    ops = {s.__name__: s(x, med) for s, types in SIGNALS + BOUNDS if t in types}   # 신호마다 의견 — 서로 모름
    got = {s.__name__: ops[s.__name__] for s, types in SIGNALS if t in types}
    got["stated"] = company(x, ops) if "stated" in got else None
    rl = max(round(this_round(x, got["repeat_last"])), 0) if got["repeat_last"] else 0
    last = rl or x["last_dps"]
    unit = next((u for u in (1000, 500, 100, 50, 10, 5) if last % u == 0 and last >= 2 * u), 1)
    up = lambda v: next(math.ceil(v / u) * u for u in (unit, 500, 100, 50, 10, 5, 1) if u <= unit and math.ceil(v / u) * u <= v * 1.1)   # 올림이 요건의 10% 넘게 키우면 더 작은 단위로
    fit = lambda v, floor: (rl if rl and rl < v <= rl * KEEP_PREV else up(v)) if floor else next((round(v / u) * u for u in (unit, 500, 100, 50, 10, 5, 1) if u <= unit and round(v / u)), 0)   # 단위보다 작으면 더 작은 단위로
    floors = [(0, "")] + (ops.get("round_floor") or [])
    low, low_why = max(floors)
    st = got.get("stated")
    aggr = fit(v, st["floor"]) if st and "aggr" in st and (v := round(this_round(x, st, "aggr"))) > 0 else 0   # 올해 이미 정한 배당이 넘으면 공격 값 없음
    cands = {}
    raws = {k: round(this_round(x, c)) for k, c in got.items() if c and c["value"] is not None}   # 신호가 낸 이번 회차 값 그대로
    for k, c in got.items():
        if k not in raws:
            continue
        tier = c.get("tier", "과거패턴")
        if tier in GRADE_OF:   # 고르는 신호 — 단위·바닥에 맞추고 0 이하는 버림
            if (v := raws[k]) <= 0 or (v := fit(v, c.get("floor"))) <= 0:
                continue
            value, note = max(v, low), " → " + low_why if v < low else ""
        else:   # 참고 신호(tier 가 구분표에 없음 — 채점 전이라 고르기에 안 씀) — 시장이 본 값 그대로, 0 이하는 0원
            value, note = max(raws[k], 0), ""
        basis = c["basis"] + ("" if c["per"] == "회차" else (f" − 올해 이미 정한 {x['paid']:,.0f}원" if x["paid"] else "") + (f" ÷ 남은 {x['left']}회" if x["left"] > 1 else ""))
        cands[k] = {"signal": k, "name": NAMES[k], "tier": tier, "grade": GRADE_OF.get(tier, "참고"), "value": value, "basis": basis + note,
                    **({"distrust": c["distrust"]} if "distrust" in c else {})}
    paid_txt = (f" − 올해 이미 정한 배당 {x['paid']:,.0f}원" if x["paid"] else "") + (f" ÷ 남은 {x['left']}회" if x["left"] > 1 else "")
    def steps(c, key, raw, final):
        """신호 계산 줄 + 이번 회차로(연간이면 이미 정한 배당 빼기) + 단위·바닥 맞춤 — 엑셀 메모"""
        return ([f"연간 {c[key]:,.0f}원{paid_txt} = {raw:,}원"] if c["per"] == "연간" and paid_txt else []) \
            + ([f"단위·바닥 맞춤 → {final:,}원"] if final is not None and final != raw else [])
    pol_out = lambda p: {"src": f"{iso(p['date'])} {p.get('title', '')}", "quote": p.get("quote") or p.get("text", ""), "read": policy_text([p]), "sig": p.get("sig"),
                         "check": p.get("check", ""), "note": p.get("note", "")} if p else None
    explain = {}
    for k, c in got.items():
        if not c:
            continue
        ex = c.get("explain", {})
        explain[k] = {"steps": (ex["steps"] if ex else [c["basis"]] if c["value"] is not None else []) + (steps(c, "value", raws[k], cands[k]["value"] if k in cands else None) if k in raws else []),
                      "aggr_steps": ex.get("aggr_steps", []) + (steps(c, "aggr", round(this_round(x, c, "aggr")), aggr or None) if ex.get("aggr_steps") else []),
                      "used": [pol_out(p) for p in ex.get("used", [])],
                      "uses": None if "uses" not in ex else ex["uses"] + (["올해 이미 정한 배당"] if c["per"] == "연간" and paid_txt else []), "skipped": [{**pol_out(p), "why": why, "open": op} for p, why, op in ex.get("skipped", []) if p]}
    chosen = select(cands)
    best = cands.get(chosen)
    ranged = bool(best) and aggr > best["value"]   # 회사 정책 해석이 둘이라 범위가 벌어짐
    calm = ranged and select({k: c for k, c in cands.items() if k != "stated"})
    span = dict(zip(RANGE, (min(cands[calm]["value"], best["value"]) if calm else best["value"], best["value"], aggr if ranged else best["value"]))) if best else {}
    cons = cands.get("consensus_left")
    route = (f"컨센 경로 — 기관 {x['cons_n']}곳, 컨센 뒤 회사 공시 없음" if best and best["grade"] == "시장" else
             "우리 계산 — " + ("컨센 없음" if not cons else "회사가 올해 금액(주당·현금배당 총액)을 밝힘" if cands.get("stated", {}).get("grade") == "회사" else cons["distrust"]))
    empty = (f"작년({fy - 1}) 결산배당 안 함 — 올해 근거({x['evidence'] or '없음'})로는 금액을 못 정함" if final and x["last_final"] == 0 else "금액 이력 없음")
    return {"per_share": str(best["value"]) if best else "", "amount_route": route, "amount_range": span, "amount_rules": st["rules"] if ranged else [], "amount_raw": raws,
            "amount_raw_aggr": {"stated": aggr} if ranged else {},   # 공격 해석으로 낸 신호 값 — 엑셀 신호 칸에 기본~공격
            "amount_basis": f"{best['basis']} [{route}]" + (" · " + " ~ ".join(f"{k} {v:,}원" for k, v in span.items()) + f"({st['aggr_why']})" if ranged else "") if best else empty,
            "amount_from": list(dict.fromkeys(k for k in (chosen, calm if calm and cands[calm]["value"] < best["value"] else None, "stated" if ranged else None) if k)),   # 범위(기본·보수·공격)를 낸 신호
            "amount_range_why": {"보수": f"회사 정책 빼고 고른 {cands[calm]['name']}: {cands[calm]['basis']}" if calm and cands[calm]["value"] < best["value"] else "",
                                 "공격": f"갈린 해석 {' · '.join(st['rules'])} — {st['aggr_why']}"} if ranged else {},
            "amount_explain": explain,   # 신호별 계산 줄·쓴 정책·안 쓴 정책 — 엑셀 메모
            "amount_special": special, "amount_surprise": surprise,
            "amount_signals": [{k: c[k] for k in ("signal", "name", "value", "basis", "grade")} for c in cands.values()],
            "amount_cands": " · ".join(f"{c['name']} {c['value']:,}원" for c in cands.values()),
            "amount_pick": chosen or "", "amount_uses": list(USES.get(chosen, ())), "amount_grade": best["grade"] if best else "없음"}
