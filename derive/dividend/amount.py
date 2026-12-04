# -*- coding: utf-8 -*-
"""우리 배당 금액 — 금액 재료(inputs.for_amount 의 v)만 읽는다. 시장 배당(컨센·SP)은 market, 날짜는 date — 서로 모르고 predict 에서만 만난다.
STEPS 차례: policy(회사가 약속한 하한·상한) → habit(회사 성향 값과 그 가정) → 성향 값을 하한~상한 안으로. 단계마다 함수 하나라 그 함수만 갈아끼운다.
단계가 꺼낸 재료는 창고(Shelf)가 기록 — 금액에 쓰인 재료(확인 목록·엑셀 메모), 그중 예상 재료가 있으면 결과는 [예상]"""
import math, statistics
from core.krx_cal import iso
from derive.dividend.facts import spiked, SPECIAL_MULT, NET_BASES, policy_text
from derive.dividend.inputs import ITEM_OF, HIGH_DIV, to_round

LINK_PASS, LINK_CAP = 0.5, 0.5   # 이익 연동 배율 — 올해 이익 증가율의 절반(증가율 50%에서 자름), 이익이 줄면 그대로
UNSURE = ("목표", "검토")   # 판독 strength 중 회사가 약속하지 않은 것 — 과거 24번 중 12번은 그보다 많이, 12번은 적게 줌
ONE = "한 값으로 밝힌 약속(\"배당성향 25%\", \"주당 1,500원\") — 상한이 아니라 하한(과거 배당성향 19번 중 0번 아래·12번 위, 주당·총액 8번 중 0번 아래·3번 위)"   # 이번 회차 금액을 정한(확정) 줄만 그 값 그대로
UNITS = (1000, 500, 100, 50, 10, 5, 1)
STEPS = ("회사 정책 — 회사가 약속한 금액·비율을 그대로 계산한 이번 회차 하한·상한(모르는 끝은 비움, 목표·검토는 원문만)",
         "성향 — 분기·중간은 직전 회차 반복, 결산은 작년 정규 연간 × 이익 연동 배율, 작년 고배당기업이 유지 의지를 밝혔으면 요건 금액까지, 그해 분기·중간 금액 아래로 안 줌",
         "금액 — 성향 값을 하한~상한 안으로 자르고 직전 금액 단위로 맞춤")   # 금액 단계 — 장부·엑셀은 이 표를 읽음
PICKS = {"exact": "회사가 정한 금액", "lo": "정책 하한", "hi": "정책 상한", "habit": "성향"}   # 금액을 정한 단계 — 장부·엑셀·채점이 읽음

AMOUNT_GRADES = {   # 금액 구분 = 그 숫자를 누가 냈나. 날짜 구분(date.GRADES)과 같은 태그. 장부·화면·엑셀은 이 표만 읽음
    "공시": {"rank": 0, "tag": "확정", "label": "[확정] 금액 공시", "desc": "회사가 현금배당결정 공시를 냄 — 금액 확정"},
    "회사": {"rank": 1, "tag": "예상", "label": "[예상] 회사가 밝힌 금액",
             "desc": "회사가 정책 공시에 올해 주당 금액이나 현금배당 총액을 밝힘(범위면 그 안에서 성향 값)"},
    "우리 계산": {"rank": 2, "tag": "예상", "label": "[예상] 우리 계산",
               "desc": "성향 값을 회사 정책 하한~상한 안으로 자른 값 — 무엇으로 했는지는 금액 근거, 기댄 가정은 적용한 가정"},
    "없음": {"rank": 3, "tag": "미정", "label": "[미정] 금액 없음", "desc": "쓸 근거가 없음(작년 결산을 안 했고 회사 정책도 없음 등)"},
}
BASE_NAME = {"조정": "조정 이익", "FCF": "잉여현금흐름(FCF)", "배당수입": "자회사 배당수입", "기타": "기타 값"}   # 정책 비율의 분모 — 메모 문구


class Shelf(dict):
    """재료 창고 — 단계가 꺼낸 재료 칸을 기록(taken). 꺼낸 칸 = 그 단계의 쓴 재료(inputs.ITEM_OF 로 재료표 줄)"""
    def __init__(self, v):
        super().__init__(v)
        self.taken = set()

    def __getitem__(self, k):
        self.taken.add(k)
        return super().__getitem__(k)

    def get(self, k, default=None):
        self.taken.add(k)
        return super().get(k, default)

    def uses(self):
        return list(dict.fromkeys(ITEM_OF[f] for f in self.taken if f in ITEM_OF))

def won(v):
    return f"{v / 1e12:,.1f}조" if v >= 1e12 else f"{v / 1e8:,.0f}억"

def span(lo, hi, f=lambda v: f"{v:,.0f}원"):
    return "없음" if lo is None and hi is None else f(lo) if lo == hi else f"{f(lo) if lo is not None else ''}~{f(hi) if hi is not None else ''}"

def policy(x):
    """1단계 — 회사가 약속한 정책 줄 → 이번 회차 하한·상한 {lo, hi, told, steps, used, skipped}. 회사 말을 그대로 계산만(우리 해석 없음):
    주당·총액은 그대로, 비율은 우리가 아는 분모(지배·별도 순이익) × 비율. 모르는 끝은 비움 — 총환원의 현금 몫을 회사가 안 밝히면 하한 없음·상한 = 전부 현금,
    자회사 배당수입 연동은 하한 = 올해 들어온 몫·상한 = 전부. 한 값으로 밝힌 약속은 하한(ONE). 여러 줄이면 하한은 가장 큰 것, 상한은 가장 작은 것(다 지킴).
    목표·검토 줄, 분모를 모르는 줄(조정 이익·FCF·배당수입 등), 분기·중간 회차 금액 줄(결산 계산)은 원문만(skipped). 분기·중간은 그 회차 주당 줄만"""
    sh, eps, final = x["shares"], x["eps"], x["t"] == "결산배당"
    rest = (x["left"] - 1) * x["q_next"]
    to_year = {"연간": (lambda v: v, ""), "결산": (lambda v: v + x["paid"] + rest, (f" + 올해 이미 정한 배당 {x['paid']:,.0f}원" if x["paid"] else "")
                                                + (f" + 남은 분기·중간 {rest:,.0f}원" if rest else ""))}   # 정책 칸(slot) 금액 → 연간(to_round 의 거꾸로)
    told_cash = any(k[0] == "cash" and k[1] == "연간" for k in x["policy"])
    same_plan = lambda p: told_cash and x["share_src"] == p["src"]   # 현금 총액을 같은 계획에서 따로 밝힘 — 그 금액을 씀
    lines, skipped = [], []
    skip = lambda p, why, open=True: skipped.append((p, why, open))   # open = 리서치로 풀 수 있는(풀어야 하는) 안 씀
    for (kind, slot, _), p in x["policy"].items():
        src = f"{iso(p['date'])} {p['title']}"
        one = p["lo"] is not None and p["lo"] == p["hi"] and p.get("strength", "확정") != "확정"
        plo, phi = p["lo"], None if one else p["hi"]
        if not final:
            if kind == "dps" and slot == ("분기" if x["t"] == "분기배당" else "중간"):
                lines.append({"pol": p, "kind": kind, "lo": plo, "hi": phi, "steps": [f"{src} {x['t']} 주당 {span(plo, phi)}" + f" — {ONE}" * one]})
            else:
                skip(p, f"{x['t']} 회차가 아닌 정책 — 결산 계산에서 씀", False)
            continue
        if p.get("strength") in UNSURE:
            skip(p, f"회사가 {p['strength']}로만 밝힘 — 약속이 아니라 금액에 안 씀(과거 24번 중 12번은 그보다 많이, 12번은 적게 줌)", False)
            continue
        if slot not in to_year:
            skip(p, f"{slot} 회차 금액 — 그 회차의 약속이라 결산 계산에 안 씀(정한 회차는 올해 이미 정한 배당으로 들어감)", False)
            continue
        if kind in ("payout", "return") and p["base"] not in NET_BASES:
            skip(p, f"분모가 {BASE_NAME.get(p['base'], p['base'] or '알 수 없는 값')} 기준이라 금액으로 못 바꿈")
            continue
        if kind in ("return", "budget") and same_plan(p):
            skip(p, "같은 계획에서 현금배당 총액을 따로 밝혀 그 금액을 씀", False)
            continue
        cash = x["share"] if x["share_src"] else None   # 회사(또는 사람)가 밝힌 현금 몫만
        if kind == "dps":
            lo, hi, what = plo, phi, f"{slot} 주당 {span(plo, phi)}"
        elif kind == "cash" and sh:
            lo, hi = plo and plo / sh, phi and phi / sh
            what = f"{slot} 현금배당 총액 {span(plo, phi, won)} ÷ 주식 수 {sh / 1e8:,.2f}억주 = {span(lo, hi)}"
        elif kind in ("payout", "return"):
            sep = p["base"] == "별도" and x["sep_eps"]
            b, b_txt = (x["sep_eps"], x["sep_txt"]) if sep else (eps, x["eps_txt"])
            if b <= 0:
                skip(p, "올해 순이익이 0 이하", False)
                continue
            k = 1 if kind == "payout" else cash
            name = "배당성향" if kind == "payout" else "총주주환원율"
            lo = plo and k and plo / 100 * b * k
            hi = phi and phi / 100 * b * (k or 1)
            what = (f"{slot} {name} {span(plo, phi, lambda v: f'{v:g}%')} × 주당 순이익 {b:,.0f}원({b_txt})"
                    + ("" if kind == "payout" else f" × 현금 몫 {k:.0%}({x['share_txt']})" if k else " — 현금 몫을 안 밝혀 하한 없음·상한은 전부 현금")
                    + (f" = {span(lo, hi)}" if lo or hi else ""))
        elif kind == "budget" and sh:
            now = p.get("now", 1)
            lo = plo and cash and plo * now * cash / sh
            hi = phi and phi * (cash or 1) / sh
            what = (f"{slot} 총주주환원 {span(plo, phi, won)}" + (f" × 올해 들어온 몫 {now:.0%}({p['now_txt']}) — 하한만" if now < 1 else "")
                    + (f" × 현금 몫 {cash:.0%}({x['share_txt']})" if cash else " — 현금 몫을 안 밝혀 하한 없음·상한은 전부 현금")
                    + (f" ÷ {sh / 1e8:,.2f}억주 = {span(lo, hi)}" if lo or hi else ""))
        elif kind == "buyback":
            skip(p, "자사주 매입 — 배당 아님", False)
            continue
        else:
            skip(p, "주식 수를 모름" if kind in ("cash", "budget") else "결산 금액 계산에 안 쓰는 종류", kind in ("cash", "budget"))
            continue
        if not lo and not hi:
            skip(p, "회사가 밝힌 숫자로는 하한·상한이 안 나옴 — " + what, False)
            continue
        f, add = to_year[slot]
        lines.append({"pol": p, "kind": kind, "lo": lo and f(lo), "hi": hi and f(hi),
                      "steps": [f"{src} {what}" + (f"{add} = 연간 {span(lo and f(lo), hi and f(hi))}" if add else "") + f" — {ONE}" * one]})
    for l in lines if final else []:
        l["lo"], l["hi"] = l["lo"] and to_round(x, l["lo"]), l["hi"] and to_round(x, l["hi"])
    lo = max((l["lo"] for l in lines if l["lo"]), default=None)
    hi = min((l["hi"] for l in lines if l["hi"] is not None), default=None)
    steps = [s for l in lines for s in l["steps"]]
    if final and lines and (x["paid"] or rest):
        steps.append(" · ".join(s for s in (f"올해 이미 정한 배당 {x['paid']:,.0f}원" * bool(x["paid"]), f"남은 분기·중간 {rest:,.0f}원" * bool(rest)) if s)
                     + f" 뺀 이번 회차 하한~상한 {span(lo, hi)}")
    lo = lo if lo and lo > 0 else None
    hi = hi if hi is None else max(hi, 0)
    exact = lo is not None and lo == hi
    if lo is not None and hi is not None and lo > hi:
        steps.append(f"하한 {lo:,.0f}원이 상한 {hi:,.0f}원보다 큼 — 회사가 약속한 최소를 씀")
        hi = lo
    told = any(l["kind"] == "cash" and l["lo"] for l in lines) or exact and any(l["kind"] in ("dps", "cash") for l in lines)
    return {"lo": lo, "hi": hi, "exact": exact, "told": told, "steps": steps, "used": [l["pol"] for l in lines], "skipped": skipped}

def habit(x):
    """2단계 — 회사 성향으로 이번 회차 값 {value, method, steps, assume, paid_amt 회사가 준 금액, need 요건 최소 금액(단위 올림)} 또는 None. 가정은 과거 재현으로 살린 것만(적용한 가정 칸에 그대로).
    분기·중간 = 직전 같은 종류 정규 회차 반복. 결산 = 작년 정규 연간 DPS(특별배당 뺌, 예상 기준일 주식 기준) × 이익 연동 배율 − 올해 이미 정한 정규 배당 − 남은 분기·중간.
    고배당 유지형(작년 KIND 고배당기업이고 회사가 유지 의지를 밝힘 — hd_said 종목별 줄) = 올해도 요건(성향 40% 또는 25%·작년 총액 10% 증가 중 싼 쪽)을 맞추는 값까지,
    의지 근거가 없거나 포기를 밝혔으면 그대로. 그해 분기·중간 정규 금액 아래로 안 줌"""
    fy, r = x["fy"], x["reg_last"]
    if x["t"] != "결산배당":
        return r and {"value": int(r["dps"]) / r["adj"], "method": "직전 반복", "paid_amt": r["adj"] == 1, "need": False, "hd": None,
                      "steps": [f"직전 회차({r['fy']} Q{r['q']}) {int(r['dps']):,}원" + (f" · 그 뒤 {'분할' if r['adj'] > 1 else '병합'} 1주→{r['adj']:g}주 보정" if r["adj"] != 1 else "")],
                      "assume": ["직전 같은 회차 금액을 반복한다고 봄"]}
    if not x["prev_adj"]:
        return None
    method, k, why = x["habit"]["method"], 1, x["habit"].get("why", "")
    if method == "이익 연동":
        prev = x["ni_by"].get(fy - 1) or 0
        g = x["ni"] / prev - 1 if (x["ni"] or 0) > 0 and prev > 0 else 0
        k = 1 + LINK_PASS * min(max(g, 0), LINK_CAP)
        why = f"올해 지배순이익 {g:+.0%}(작년 {prev / 1e8:,.0f}억 → {x['ni'] / 1e8:,.0f}억)" if g else "올해 이익이 안 늘어"
    rest = (x["left"] - 1) * x["q_next"]
    value = to_round(x, x["prev_adj"] * k, regular=True)
    steps = [f"[{method}] 작년({fy - 1}) 정규 연간 {x['prev_adj']:,.0f}원" + (f" × {k:.2f}배({why})" if k != 1 else f" ({why})" if why else "")
             + (f" − 올해 이미 정한 정규 배당 {x['paid_reg']:,.0f}원" if x["paid_reg"] else "") + (f" − 남은 분기·중간 {rest:,.0f}원" if rest else "") + f" = {value:,.0f}원"]
    assume = [f"작년 연간 금액을 이어 간다고 봄({method})"] + ([f"이익이 는 만큼의 절반을 올린다고 봄({why})"] if k != 1 else [])
    hd, paid_amt, need_amt, hd_out = x["hd"], False, False, None
    if hd and x["shares"]:
        grow = HIGH_DIV["grow"] * hd["total"] / x["shares"]   # 현금배당 총액 10% 증가 — 지금 주식 수로 나눈 주당
        need = min(HIGH_DIV["payout"] / 100 * x["eps"], max(HIGH_DIV["low"] / 100 * x["eps"], grow)) if x["eps"] > 0 else grow   # 적자면 배당성향을 25%로 봄 → 증가 요건만
        v, said = to_round(x, need), x["hd_said"]
        if v > value:   # 요건 금액이 성향보다 클 때만 의지가 금액을 바꿈
            keep = bool(said and said["on"])
            hd_out = {"grade": said["grade"] if said else "등급 4 근거 없음", "keep": keep, "need": round(v), "why": said["why"] if said else "유지 의지를 밝힌 공시·발언 못 찾음"}
            steps.append(f"{fy - 1} 고배당기업 — 올해도 요건을 맞추면 연간 {need:,.0f}원("
                         + (f"성향 {HIGH_DIV['payout']}% {HIGH_DIV['payout'] / 100 * x['eps']:,.0f}원 또는 {HIGH_DIV['low']}%·" if x["eps"] > 0 else "적자라 배당성향 25%로 봄 — ")
                         + f"작년 총액 {hd['total'] / 1e8:,.0f}억의 {HIGH_DIV['grow']:g}배 ÷ {x['shares'] / 1e8:,.2f}억주{' 중 싼 쪽' if x['eps'] > 0 else ''}) − 올해 이미 정한 배당 = {v:,.0f}원 · "
                         + (f"회사가 {'유지' if keep else '포기'} 의지를 밝힘({said['why']}) → {'맞춤' if keep else '안 맞춤'}" if said else "회사가 유지 의지를 밝힌 근거 없음 → 안 맞춤"))
            assume = [f"회사가 고배당 요건 유지 의지를 밝혀 올해도 맞춘다고 봄 — {said['why']}"] if keep else assume + [
                          f"회사가 고배당 요건 포기를 밝혀 안 맞춘다고 봄 — {said['why']}" if said
                          else f"작년 고배당기업이지만 유지 의지를 밝힌 근거가 없어 요건 금액 {v:,.0f}원을 안 씀"]
            method, value, need_amt = ("고배당 유지", v, True) if keep else (method, value, False)
    if x["reg_now"] and value < int(x["reg_now"]["dps"]):
        r = x["reg_now"]
        value, paid_amt, need_amt = int(r["dps"]), True, False
        steps.append(f"올해 Q{r['q']} {r['type']} {value:,}원 아래로 안 줌 → {value:,}원")
        assume.append("결산을 그해 분기·중간 금액 아래로 안 준다고 봄(과거 분기 43회 중 0회, 중간 31회 중 3회 아래)")
    return {"value": value, "method": method, "steps": steps, "assume": assume, "paid_amt": paid_amt, "need": need_amt, "hd": hd_out} if value > 0 else None

def estimate(x):
    """금액 하나 + 표시 둘(특별배당 가능성 — 결산에서 특별배당 이력과 올해 이익 튐이 같이 켜지면 · 실적 서프라이즈 가능성 — 직전 2개 분기 순이익이 발표 전 컨센 상회).
    STEPS 차례: 하한·상한(policy) → 성향 값(habit) → 성향 값을 하한~상한 안으로. 금액은 회사가 딱 떨어지게 주는 단위(직전 금액 단위)로 맞춤 —
    하한으로 올린 값은 올림, 상한으로 자른 값은 내림"""
    fy, final = x["fy"], x["t"] == "결산배당"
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
    ps, hs = Shelf(x), Shelf(x)
    band, hb = policy(ps), habit(hs)
    lo, hi = band["lo"], band["hi"]
    v = hb and hb["value"]
    last = round(int(x["reg_last"]["dps"]) / x["reg_last"]["adj"]) if x["reg_last"] else x["last_dps"]
    unit = next((u for u in UNITS[:-1] if last % u == 0 and last >= 2 * u), 1)
    up = lambda v: next(math.ceil(v / u) * u for u in UNITS if u <= unit and math.ceil(v / u) * u <= v * 1.1)   # 올림이 하한의 10% 넘게 키우면 더 작은 단위로
    down = lambda v: next(math.floor(v / u) * u for u in UNITS if u <= unit and math.floor(v / u) * u >= v * 0.9)
    near = lambda v: next((round(v / u) * u for u in UNITS if u <= unit and round(v / u)), 0)   # 단위보다 작으면 더 작은 단위로
    pick, value = ("exact", round(lo)) if band["exact"] else ("habit", round(v) if hb["paid_amt"] else up(v) if hb["need"] else near(v)) if v else ("lo", up(lo)) if lo else ("", 0)
    if pick in ("habit", "") and lo is not None and value < lo:   # 단위 맞춘 성향 값이 하한 아래면 하한(올림) — 정책 끝은 단위 맞춤보다 앞
        pick, value = "lo", up(lo)
    if pick == "habit" and hi is not None and value > hi:
        pick, value = "hi", down(hi)
    raw = {"habit": v, "lo": lo, "hi": hi}.get(pick) or value
    grade = "없음" if not value else "회사" if band["told"] else "우리 계산"
    rest = (x["left"] - 1) * x["q_next"]
    assume = list(dict.fromkeys(
        (hb["assume"] if value and pick == "habit" else [])
        + ([f"직전 금액 단위({unit:,}원)로 맞춤({raw:,.0f}원 → {value:,}원)"] if value and value != round(raw) else [])
        + ([f"남은 분기·중간 {x['left'] - 1}회를 직전 금액 {x['q_next']:,.0f}원으로 봄"] if value and final and rest else [])
        + [f"{i} — {x['guess'][i]}" for i in (hs.uses() if pick == "habit" else []) + (ps.uses() if band["used"] else []) if i in x["guess"]]))
    pol_out = lambda p: {"src": f"{iso(p['date'])} {p.get('title', '')}", "quote": p.get("quote") or p.get("text", ""), "read": policy_text([p]), "sig": p.get("sig"),
                         "check": p.get("check", ""), "note": p.get("note", "")}
    explain = {"policy": {"steps": band["steps"], "used": [pol_out(p) for p in band["used"]], "uses": ps.uses() if band["used"] else [],
                          "skipped": [{**pol_out(p), "why": why, "open": op} for p, why, op in band["skipped"]]},
               "habit": {"steps": hb["steps"] if hb else [], "uses": hs.uses() if hb else [], "used": [], "skipped": []}}
    uses = list(dict.fromkeys((["회사 정책"] if band["used"] else []) + explain["policy"]["uses"] + (explain["habit"]["uses"] if pick == "habit" else []))) if value else []
    band_txt = f"회사 정책 하한~상한 {span(lo and round(lo), hi and round(hi))}" if lo is not None or hi is not None else ""
    basis = (f"작년({fy - 1}) 결산배당 안 함 — 올해 근거({x['evidence'] or '없음'})로는 금액을 못 정함" if final and x["last_final"] == 0 else "금액 이력 없음") if not value \
        else f"회사가 정한 금액 {value:,}원" if pick == "exact" \
        else f"성향 {value:,}원 — " + " / ".join(hb["steps"]) + (f" ({band_txt} 안)" if band_txt else "") if pick == "habit" \
        else f"성향 {round(v):,}원이 {PICKS[pick]}{'보다 작아' if pick == 'lo' else '보다 커서'} {PICKS[pick]} {value:,}원" if v \
        else f"{PICKS[pick]} {value:,}원(성향 값 없음)"
    return {"per_share": str(value) if value else "", "amount_grade": grade, "amount_pick": pick if value else "", "amount_basis": basis,
            "amount_band": {"lo": lo and round(lo), "hi": hi and round(hi)} if band_txt else {},
            "amount_habit": round(v) if v else None, "amount_method": hb["method"] if hb else "", "amount_hd": hb and hb["hd"],   # 작년 고배당기업 — 의지 등급·요건 금액
            "amount_assume": assume, "amount_sure": "" if not value else "계산 확정" if pick in ("exact", "lo", "hi") and not assume else "예상",
            "amount_explain": explain, "amount_uses": uses, "amount_special": special, "amount_surprise": surprise}
