# -*- coding: utf-8 -*-
"""우리 배당 금액 — 금액 재료(inputs.for_amount 의 v)만 읽는다. 시장 배당(컨센·SP)은 market, 날짜는 date — 서로 모르고 predict 에서만 만난다.
STEPS 차례: policy(회사가 약속한 하한·상한) → habit(회사 성향 값과 그 가정) → 성향 값을 하한~상한 안으로. 단계마다 함수 하나라 그 함수만 갈아끼운다.
단계가 꺼낸 재료는 창고(Shelf)가 기록 — 금액에 쓰인 재료(확인 목록·엑셀 메모), 그중 예상 재료가 있으면 결과는 [예상]"""
import math, statistics
from core.krx_cal import iso
from derive.dividend.facts import spiked, SPECIAL_MULT, BASE_NAME, policy_text
from derive.dividend.inputs import ITEM_OF, HIGH_DIV, BASE_ITEM, to_round

LINK_PASS, LINK_CAP = 0.5, 0.5   # 이익 연동 배율 — 올해 이익 증가율의 절반(증가율 50%에서 자름), 이익이 줄면 그대로
UNSURE = ("목표", "검토")   # 판독 strength 중 회사가 약속하지 않은 것 — 과거 24번 중 12번은 그보다 많이, 12번은 적게 줌
ONE = "한 값으로 밝힌 약속(\"배당성향 25%\", \"주당 1,500원\") — 상한이 아니라 하한(과거 배당성향 19번 중 0번 아래·12번 위, 주당·총액 8번 중 0번 아래·3번 위)"   # 이번 회차 금액을 정한(확정) 줄만 그 값 그대로
UNITS = (1000, 500, 100, 50, 10, 5, 1)
STEPS = ("회사 정책 — 회사가 밝힌 금액·비율을 그대로 계산: 약속·확정은 이번 회차 하한·상한(해석이 갈리면 모든 해석에서 맞는 끝만), 목표·검토는 목표 금액",
         "성향 — 분기·중간은 직전 회차 반복, 결산은 작년 정규 연간 × 이익 연동 배율, 작년 고배당기업이 유지 의지를 밝혔으면 요건 금액까지, 그해 분기·중간 금액 아래로 안 줌",
         "금액 — 성향 값을 하한~상한 안으로 자르고 직전 금액 단위로 맞춤, 성향 값·하한이 없으면 상한")   # 금액 단계 — 장부·엑셀은 이 표를 읽음
PICKS = {"exact": "회사가 정한 금액", "lo": "정책 하한", "hi": "정책 상한", "habit": "성향", "market": "시장 값"}
EVIDENCE = {   # 근거 — 올해 이 회사 배당에 대해 회사가 공식으로 말했거나 배당을 정하는 규칙이 있으면 우리 값, 과거 모양·표본뿐이면 시장 값(predict.choose)
    1: ("우리", "회사가 정한 금액"), 2: ("우리", "회사 약속(정책 하한·상한)"), 3: ("우리", "회사의 올해 의지·발언"), 4: ("우리", "회사 목표를 따라가는 중"),
    5: ("우리", "직전 회차 반복(분기·중간)"),
    9: ("우리", "회사가 지켜 온 배당성향(최근 3해 일정 — 2022~2025 재현 해마다 이력 규칙보다 맞음)"),
    6: ("시장", "과거 배당 모양뿐"), 7: ("시장", "작년 행동뿐(올해 발언 없음)"), 8: ("시장", "재개·처음·안 줌을 표본으로 추정")}   # 금액을 정한 단계 — 장부·엑셀·채점이 읽음

AMOUNT_GRADES = {   # 금액 구분 = 그 숫자를 누가 냈나. 날짜 구분(date.GRADES)과 같은 태그. 장부·화면·엑셀은 이 표만 읽음
    "공시": {"rank": 0, "tag": "확정", "label": "[확정] 금액 공시", "desc": "회사가 현금배당결정 공시를 냄 — 금액 확정"},
    "회사": {"rank": 1, "tag": "예상", "label": "[예상] 회사가 밝힌 금액",
             "desc": "회사가 정책 공시에 올해 주당 금액이나 현금배당 총액을 밝힘(범위면 그 안에서 성향 값)"},
    "우리 계산": {"rank": 2, "tag": "예상", "label": "[예상] 우리 계산",
               "desc": "성향 값을 회사 정책 하한~상한 안으로 자른 값 — 무엇으로 했는지는 금액 근거, 기댄 가정은 적용한 가정"},
    "시장": {"rank": 2.5, "tag": "예상", "label": "[예상] 시장 값",
            "desc": "우리 근거가 약해(과거 모양·표본뿐) 시장 값(컨센)을 씀 — 우리 계산은 성향·정책 칸에 참고로"},
    "없음": {"rank": 3, "tag": "미정", "label": "[미정] 금액 없음", "desc": "쓸 근거가 없음(작년 결산을 안 했고 회사 정책도 없음 등)"},
}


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

BASE_KEY = {None: "순이익", "연결": "순이익", "별도": "순이익", "조정": "순이익", "FCF": "FCF", "영업이익": "영업이익", "배당수입": "배당수입", "시가총액": "시가총액", "작년총액": "작년총액"}
NI_LABEL = {None: "순이익(기준 안 밝힘)", "조정": "순이익으로 근사한 조정 순이익"}   # 순이익 기준의 해석 이름 — 연결·별도를 밝혔으면 그대로

def bases(x, p, y):
    """비율 정책의 기준 값 — 사업연도 y(올해, 또는 작년 대조의 작년)의 해석들 [(이름, 주당 값, 근거, 하한만, 재료표 줄)] 또는 없는 재료 이름(str).
    순이익은 밝힌 기준(연결·별도)만, 안 밝혔거나 조정 순이익(보고 순이익으로 근사)이면 연결·별도 둘 다. 여러 해 평균(avg)은 y까지 거슬러 n해 평균. 주당 = 회사 전체 ÷ 그해 주식 수"""
    b, n, sh = p["base"], p.get("avg") or 1, x["shares_at"].get(y)
    if b in ("작년DPS", "기준해DPS"):
        ref = (x["fy"] - 1 if y == x["fy"] else y - 1) if b == "작년DPS" else p.get("base_year")
        v = x["prev_adj"] if b == "작년DPS" and y == x["fy"] else x["dps_by"].get(ref)
        return [(f"{ref} 정규 연간 DPS", v, "KIND 배당정보·공시 회차", False, "작년 연간 DPS" if b == "작년DPS" else "")] if v else f"{ref or '기준해'} 주당배당금"
    key = BASE_KEY.get(b)
    if not key or not sh:
        return BASE_NAME.get(b, b)
    now = [e for e in x["base"][y][key] if b not in ("연결", "별도") or e[0] == b]
    need = [e[0] for e in now if e[1] is None]
    if not now or need:
        return f"{'·'.join(need)} {BASE_NAME.get(b, b)}" if need else BASE_NAME.get(b, b)
    years = range(y - n + 1, y + 1)
    out = []
    for name, *_ in now:
        got = [next((e for e in x["base"].get(z, {}).get(key, []) if e[0] == name), None) for z in years]
        if any(e is None or e[1] is None for e in got):
            return f"{n}개년 평균 {BASE_NAME.get(b, b)}({', '.join(str(z) for z, e in zip(years, got) if e is None or e[1] is None)} 없음)"
        label = (f"{n}개년 평균 " if n > 1 else "") + (f"{name} {NI_LABEL.get(b, '순이익')}" if key == "순이익" else f"{name} {BASE_NAME[b]}")
        out.append((label, sum(e[1] for e in got) / n / sh, got[-1][2] + (f" 외 {n - 1}해 평균" if n > 1 else ""), got[-1][4], BASE_ITEM.get((key, name)) or BASE_ITEM.get(key, "")))
    return out

def calc(m, p, plo, phi, aim=False, y=None):
    """정책 줄 하나 × 사업연도 y(기본 올해, 작년 대조면 작년)의 재료 → ("ok", 하한, 상한, 계산 글, 쓴 재료표 줄) 주당·그 줄의 회차 칸 기준, 못 하면 ("skip", 이유, 풀 거리인가, 없는 재료).
    현금 몫: 회사가 그 공시에서 밝힌 비율(또는 사람이 정한 것). 안 밝혔으면 하한·상한(aim 아님)은 하한 없음·상한 전부 현금(모든 해석에서 맞는 끝),
    목표 금액(aim)은 회사의 실제 행동 — 지난 정책 주기에 자사주를 안 샀으면 환원이 전부 현금, 사 왔으면 목표는 자사주가 채우고 배당은 성향대로(하한 없음)"""
    y = y or m["fy"]
    what, cash, slot, sh = p["what"], p["cash"], p["slot"], m["shares_at"].get(y)
    uses = []
    told = m["share_src"] in (p["src"], "사람")
    k = 1 if cash == "배당" else m["share"] if told else 1 if aim and m["cash_only"] else None
    cash_txt = ("" if cash == "배당" else f" × 현금 몫 {k:.0%}({m['share_txt']})" if told and k
                else f" × 현금 몫 100%({m['cash_only']})" if k
                else " — 자사주를 해 온 회사라 목표는 자사주가 채우고 배당은 성향대로라 봄" if aim else " — 현금 몫을 안 밝혀 하한 없음·상한은 전부 현금")
    if what == "주당":
        reads = [(plo, phi, f"{slot} 주당 {span(plo, phi)}")]
    elif what == "총액":
        if not sh:
            return "skip", "주식 수를 모름", True, "주식 수"
        reads = [(plo and plo / sh, phi and phi / sh, f"{slot} {'현금배당' if cash == '배당' else '주주환원'} 총액 {span(plo, phi, won)} ÷ 주식 수 {sh / 1e8:,.2f}억주")]
    else:
        got = bases(m, p, y)
        if isinstance(got, str):
            return "skip", f"재료 없음: {got}", True, got
        if any(v <= 0 for _, v, *_ in got):
            return "skip", "기준 값이 0 이하 — " + " · ".join(f"{n} {v:,.0f}원" for n, v, *_ in got), False, ""
        uses = [u for *_, u in got if u]
        reads = [(plo and plo / 100 * v, None if low else phi and phi / 100 * v,
                  f"{slot} {span(plo, phi, lambda r: f'{r:g}%')} × {n} 주당 {v:,.0f}원({t})" + (" — 실제 값은 이보다 크거나 같아 하한만" if low else "")) for n, v, t, low, _ in got]
    los, his = [r[0] for r in reads], [r[1] for r in reads]
    lo = min(los) * k if all(v is not None for v in los) and k else None
    hi = max(his) * (k or 1) if all(v is not None for v in his) else None
    txt = " / ".join(t for *_, t in reads) + cash_txt + (" — 해석 중 가장 작은 하한·가장 큰 상한" if len(reads) > 1 else "")
    if not lo and hi is None:
        return "skip", "회사가 밝힌 숫자로는 하한·상한이 안 나옴 — " + txt, False, ""
    return "ok", lo, hi, txt, uses

def line_of(x, p, src, plo, phi, one, to_year, aim):
    """정책 줄 하나 → 계산한 줄 {pol, what, lo, hi(연간), cond, approx, steps} 또는 (안 쓴 이유, 풀 거리인가, 없는 재료, 작년 대조 불일치 글).
    하한·상한 줄(aim 아님)은 작년 대조 — 같은 식을 작년 재료로 계산해 작년 실제가 범위 밖이면 우리가 읽은 식이 틀림. 조정 순이익 근사는 작년 대조를 통과할 때만"""
    got = calc(x, p, plo, phi, aim)
    if got[0] == "skip":
        return got[1], got[2], got[3], ""
    _, lo, hi, what_txt, uses = got
    was = (x["last_decided"] and p.get("since", p["date"]) < x["last_decided"] and p["slot"] == "연간" and p["fy"][0] < x["fy"]
           and p.get("strength") not in UNSURE and calc(x, p, plo, phi, aim, x["fy"] - 1))   # 같은 식을 작년 재료로 — 작년 실제가 범위 안이어야 우리가 읽은 식이 맞음
    unit = was and was[0] == "ok" and x["prev_adj"] and next((u for u in UNITS[:-1] if x["prev_adj"] % u == 0 and x["prev_adj"] >= 2 * u), 1)   # 작년 금액이 맞춘 단위만큼은 봐줌(회사가 딱 떨어지게 줌)
    if p["base"] == "조정" and not (was and was[0] == "ok"):
        return "재료 없음: 조정 순이익 — 보고 순이익 근사가 맞는지 작년 대조로 확인 못 함(정책이 작년 결산 전에 없었거나 작년 재료 없음)", True, "조정 순이익", ""
    if unit and (was[1] and x["prev_adj"] < was[1] - unit or was[2] is not None and x["prev_adj"] > was[2] + unit):
        return (f"작년 대조 불일치 — 같은 식으로 {x['fy'] - 1}년은 {span(was[1], was[2])}인데 실제 {x['prev_adj']:,.0f}원({was[3]})", True, "",
                f"{src} {policy_text([p])}")
    f, add = to_year[p["slot"]]
    return {"pol": p, "what": p["what"], "lo": lo and f(lo), "hi": hi and f(hi), "cond": p.get("cond") or "", "approx": p["base"] == "조정", "uses": uses,
            "steps": [f"{src} {what_txt} = {span(lo, hi)}" + (f"{add} = 연간 {span(lo and f(lo), hi and f(hi))}" if add else "") + f" — {ONE}" * one]}

def policy(x):
    """1단계 — 회사가 밝힌 정책 줄 → 이번 회차 {lo, hi, exact, told, steps, used, skipped, targets, missing}. 회사 말을 그대로 계산만:
    주당·총액은 그대로(총액 ÷ 주식 수), 비율은 기준 재료(bases) × 비율. 해석이 갈리면(기준을 안 밝힌 비율 = 연결·별도) 모든 해석에서 맞는 끝 —
    하한은 해석들 중 가장 작은 값, 상한은 가장 큰 값. 돈이 배당+자사주거나 모르면 현금 몫을 회사가 밝혔을 때만 하한, 상한은 전부 현금.
    상장 자회사 배당수입은 실제 수입보다 작거나 같아 하한만. 한 값으로 밝힌 약속은 하한(ONE). 여러 줄이면 하한은 가장 큰 것, 상한은 가장 작은 것(다 지킴).
    약속·확정 줄 → 하한·상한, 목표·검토 줄 → 목표 금액(targets, 2단계 성향이 씀). 재료가 없어 계산 못 한 줄은 missing(확인 목록 맨 위).
    분기·중간 회차는 그 회차 주당 줄만, 분기·중간 회차 금액 줄은 결산 계산에 안 씀(정한 회차는 올해 이미 정한 배당으로 들어감)"""
    final = x["t"] == "결산배당"
    rest = (x["left"] - 1) * x["q_next"]
    to_year = {"연간": (lambda v: v, ""), "결산": (lambda v: v + x["paid"] + rest, (f" + 올해 이미 정한 배당 {x['paid']:,.0f}원" if x["paid"] else "")
                                                + (f" + 남은 분기·중간 {rest:,.0f}원" if rest else ""))}   # 정책 칸(slot) 금액 → 연간(to_round 의 거꾸로)
    told_cash = any(k[0] == "총액" and k[2] == "배당" and k[3] == "연간" for k in x["policy"])
    lines, targets, skipped, missing, mismatch = [], [], [], [], []
    skip = lambda p, why, open=True: skipped.append((p, why, open))   # open = 리서치·재료로 풀 수 있는(풀어야 하는) 안 씀
    for (what, base, cash, slot, _, regular), p in x["policy"].items():
        src = f"{iso(p['date'])} {p['title']}"
        one = p["lo"] is not None and p["lo"] == p["hi"] and p["lo"] > 0 and p.get("strength", "확정") != "확정"   # "배당 안 함"(0원)은 상한 0원
        plo, phi = p["lo"], None if one else p["hi"]
        if not final:
            if what == "주당" and cash == "배당" and slot == ("분기" if x["t"] == "분기배당" else "중간"):
                lines.append({"pol": p, "what": what, "lo": plo, "hi": phi, "steps": [f"{src} {x['t']} 주당 {span(plo, phi)}" + f" — {ONE}" * one]})
            else:
                skip(p, f"{x['t']} 회차가 아닌 정책 — 결산 계산에서 씀", False)
            continue
        if cash == "자사주":
            skip(p, "자사주 매입 — 배당 아님", False)
            continue
        if regular != "정규":
            skip(p, "특별배당·일회성 재원" + (" 몫" if regular == "특별" else "을 합친 금액") + " — 정규 배당 하한·상한에 안 씀", False)
            continue
        if slot not in to_year:
            skip(p, f"{slot} 회차 금액 — 그 회차의 약속이라 결산 계산에 안 씀(정한 회차는 올해 이미 정한 배당으로 들어감)", False)
            continue
        if p.get("per") == "기간":
            skip(p, f"{p['fy'][0]}~{p['fy'][1]} 기간 합으로 맞추는 약속 — 해마다의 하한·상한이 아님(남은 해에 더 줄 수 있음)", False)
            continue
        if cash != "배당" and what == "총액" and told_cash:
            skip(p, "같은 해 현금배당 총액을 따로 밝혀 그 금액을 씀", False)
            continue
        unsure = p.get("strength") in UNSURE
        got = line_of(x, p, src, plo, phi, one, to_year, aim=unsure)
        if isinstance(got, tuple):
            missing += [got[2]] if got[2] else []
            mismatch += [got[3]] if got[3] else []
            skip(p, got[0], got[1])
        else:
            (targets if unsure else lines).append(got)
        if not unsure and cash in ("모름", "배당+자사주") and not (isinstance(got, dict) and got["lo"]):   # 약속인데 현금 몫을 몰라 하한이 없는 줄 — 목표 금액으로는 씀(회사의 실제 행동)
            aim = line_of(x, p, src, plo, phi, one, to_year, aim=True)
            if isinstance(aim, dict) and aim["lo"]:
                targets.append(aim)
    for l in (lines + targets) if final else []:
        l["year"] = (l["lo"], l["hi"])   # 연간 값 — 목표 경로(toward)가 씀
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
    told = any(l["what"] == "총액" and l["lo"] for l in lines) or exact and any(l["what"] in ("주당", "총액") for l in lines)
    return {"lo": lo, "hi": hi, "exact": exact, "told": told, "steps": steps, "used": [l["pol"] for l in lines], "skipped": skipped,
            "targets": targets, "missing": list(dict.fromkeys(missing)), "mismatch": mismatch, "cond": [l["cond"] for l in lines if l.get("cond")], "approx": any(l.get("approx") for l in lines),
            "uses": list(dict.fromkeys(u for l in lines for u in l.get("uses", [])))}

def learn(s):
    """수집대상 전체 표본(inputs.samples) → 작년 배당 없는 회사의 결산 금액 통계 — 재개 배율(예전 마지막 정규 DPS 대비) · 첫 배당 성향(별도 순이익 대비), 중앙값"""
    mid = lambda v: statistics.median(v) if v else None
    return {"resume": mid(s["resume"]), "first": mid(s["first"]), "n": {"resume": len(s["resume"]), "first": len(s["first"])}}

def start(x, learned):
    """2단계 줄까 — 작년 정규 배당이 없는 결산: 올해 별도 순이익이 0 이하면 0원, 예전(지난 PAST_YEARS년)에 준 적 있으면 예전 마지막 정규 DPS × 재개 배율,
    처음이면 배당하겠다는 회사 정책(현금배당 정규 줄, 약속·확정·목표 — 검토 제외)이 있을 때만 별도 주당 순이익 × 첫 배당 성향, 아니면 0원. 배율·성향은 learn"""
    promise = next((p for p in x["policy"].values() if p["cash"] == "배당" and (p.get("regular") or "정규") == "정규" and p.get("strength") in ("약속", "확정", "목표")
                    and ((p.get("lo") or 0) > 0 or (p.get("hi") or 0) > 0)), None)
    n = learned["n"]
    if x["sep"] is not None and x["sep"] <= 0:
        value, method, why = 0, "안 줌", f"올해 별도 순이익 {x['sep'] / 1e8:,.0f}억 — 0 이하라 0원"
    elif x["past_last"] and learned["resume"]:
        value, method = x["past_last"][0] * learned["resume"], "재개"
        why = f"작년 배당 없음 · 마지막으로 준 {x['past_last'][1]} 정규 연간 {x['past_last'][0]:,.0f}원 × 재개 배율 {learned['resume']:.2f}(과거 재개 {n['resume']}번 중앙)"
    elif promise and x["sep_eps"] and learned["first"]:
        value, method = x["sep_eps"] * learned["first"], "첫 배당"
        why = (f"배당 이력 없음 · 회사가 배당을 밝힘({iso(promise['date'])} {policy_text([promise])}) → 별도 주당 순이익 {x['sep_eps']:,.0f}원 × 첫 배당 성향 "
               f"{learned['first']:.1%}(과거 첫 배당 {n['first']}번 중앙)")
    else:
        value, method, why = 0, "안 줌", "작년 배당 없음 · 예전 이력 없음 · 배당하겠다는 회사 정책 없음 — 0원"
    value = max(to_round(x, value, regular=True), 0) if value else 0
    return {"value": value, "method": method, "paid_amt": False, "need": False, "hd": None, "steps": [why + (f" → 이번 회차 {value:,.0f}원" if value else "")],
            "assume": [{"재개": "예전에 주던 회사가 다시 주면 마지막으로 준 금액의 중앙 배율만큼 준다고 봄", "첫 배당": "처음 주는 회사는 별도 순이익의 중앙 성향만큼 준다고 봄",
                        "안 줌": "근거가 없어 안 준다고 봄"}[method]]}

def habit(x, learned):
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
        return start(x, learned)
    method, k, why = x["habit"]["method"], 1, x["habit"].get("why", "")
    if method == "이익 연동":
        prev = x["ni_by"].get(fy - 1) or 0
        g = x["ni"] / prev - 1 if (x["ni"] or 0) > 0 and prev > 0 else 0
        k = 1 + LINK_PASS * min(max(g, 0), LINK_CAP)
        why = f"올해 지배순이익 {g:+.0%}(작년 {prev / 1e8:,.0f}억 → {x['ni'] / 1e8:,.0f}억)" if g else "올해 이익이 안 늘어"
    rest = (x["left"] - 1) * x["q_next"]
    if method == "성향 일정" and x["eps"] > 0:
        annual, head = x["habit"]["payout"] / 100 * x["eps"], f"[{method}] 성향 {x['habit']['payout']:.1f}% × 올해 주당 지배순이익 {x['eps']:,.0f}원 ({why})"
        assume = [f"최근 3해 배당성향이 일정해 올해도 그 성향(가운데 값)으로 준다고 봄 — {why}"]
    else:
        method = "유지" if method == "성향 일정" else method
        annual, head = x["prev_adj"] * k, f"[{method}] 작년({fy - 1}) 정규 연간 {x['prev_adj']:,.0f}원" + (f" × {k:.2f}배({why})" if k != 1 else f" ({why})" if why else "")
        assume = [f"작년 연간 금액을 이어 간다고 봄({method})"] + ([f"이익이 는 만큼의 절반을 올린다고 봄({why})"] if k != 1 else [])
    value = to_round(x, annual, regular=True)
    steps = [head + (f" − 올해 이미 정한 정규 배당 {x['paid_reg']:,.0f}원" if x["paid_reg"] else "") + (f" − 남은 분기·중간 {rest:,.0f}원" if rest else "") + f" = {value:,.0f}원"]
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

def toward(x, targets, v):
    """2단계 얼마 — 성향 값 v(이번 회차)가 회사가 밝힌 목표 하한보다 낮으면 목표 쪽으로. 목표가 여럿이면 가장 최근에 정한 것.
    기한이 있으면(원문이 밝힌 끝 해) 발표 직전 해 정규 연간 DPS → 기한 해 목표를 고르게 잇는 경로 위 올해 값, 기한이 없으면 발표 뒤 실제로 오른 해마다 폭만큼 한 해 더(목표는 안 넘음),
    발표 뒤 이력이 없거나 발표 뒤 배당이 오히려 줄었으면(목표를 안 따름) 그대로 → (값, 단계 글) 또는 (v, "")"""
    t = max((l for l in targets if l["year"][0]), key=lambda l: (l["pol"].get("since", l["pol"]["date"]), l["pol"]["date"]), default=None)
    if not t or v is None or v >= t["lo"]:
        return v, ""
    p, aim = t["pol"], t["year"][0]
    y0, end, fy = p.get("since", p["date"]).year - 1, (p.get("fy_said") or [None, None])[1], x["fy"]
    start, last = x["dps_by"].get(y0), x["dps_by"].get(fy - 1)
    src = f"목표 {iso(p['date'])} {policy_text([p])} = 연간 {aim:,.0f}원"
    if not start:
        return v, f"{src} — 발표 직전({y0}) 배당이 없어 경로를 못 그음, 성향 그대로"
    if last is not None and last < start:
        return v, f"{src} — 발표 뒤 배당이 오히려 줄어({y0} {start:,.0f}원 → {fy - 1} {last:,.0f}원) 목표를 안 따름, 성향 그대로"
    if end and end > y0:
        year = start + (aim - start) * min(1, (fy - y0) / (end - y0))
        how = f"{y0} {start:,.0f}원 → {end} {aim:,.0f}원 경로의 {fy} 값 {year:,.0f}원"
    elif last and fy - 1 > y0:
        step = (last - start) / (fy - 1 - y0)
        year = min(last + max(step, 0), aim)
        how = f"발표 뒤 해마다 {step:+,.0f}원({y0} {start:,.0f}원 → {fy - 1} {last:,.0f}원) 한 해 더 = {year:,.0f}원"
    else:
        return v, f"{src} — 발표 뒤 이력이 없어 오르는 속도를 모름, 성향 그대로"
    got = to_round(x, year, regular=True)
    return (got, f"{src} · {how} → 이번 회차 {got:,.0f}원") if got > v else (v, f"{src} · {how} — 성향 값이 더 커 그대로")

def estimate(x, learned):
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
    band, hb = policy(ps), habit(hs, learned)
    lo, hi = band["lo"], band["hi"]
    v = hb and hb["value"]
    v, aimed = toward(x, band["targets"], v) if final and hb else (v, "")
    if aimed and hb:
        hb = {**hb, "steps": hb["steps"] + [aimed], "method": hb["method"] + "→목표" if v != hb["value"] else hb["method"],
              "assume": hb["assume"] + (["회사가 밝힌 목표 쪽으로 간다고 봄"] if v != hb["value"] else [])}
    last = round(int(x["reg_last"]["dps"]) / x["reg_last"]["adj"]) if x["reg_last"] else x["last_dps"]
    unit = next((u for u in UNITS[:-1] if last % u == 0 and last >= 2 * u), 1)
    up = lambda v: next(math.ceil(v / u) * u for u in UNITS if u <= unit and math.ceil(v / u) * u <= v * 1.1)   # 올림이 하한의 10% 넘게 키우면 더 작은 단위로
    down = lambda v: next(math.floor(v / u) * u for u in UNITS if u <= unit and math.floor(v / u) * u >= v * 0.9)
    near = lambda v: next((round(v / u) * u for u in UNITS if u <= unit and round(v / u)), 0)   # 단위보다 작으면 더 작은 단위로
    pick, value = ("exact", round(lo)) if band["exact"] else ("habit", round(v) if hb["paid_amt"] else up(v) if hb["need"] else near(v)) if hb else ("lo", up(lo)) if lo else ("hi", down(hi)) if hi else ("", 0)
    if pick in ("habit", "") and lo is not None and value < lo:   # 단위 맞춘 성향 값이 하한 아래면 하한(올림) — 정책 끝은 단위 맞춤보다 앞
        pick, value = "lo", up(lo)
    if pick == "habit" and hi is not None and value > hi:
        pick, value = "hi", down(hi)
    raw = {"habit": v, "lo": lo, "hi": hi}.get(pick) or value
    grade = "없음" if not pick else "회사" if band["told"] else "우리 계산"
    rest = (x["left"] - 1) * x["q_next"]
    assume = list(dict.fromkeys(
        (hb["assume"] if pick == "habit" else [])
        + (["성향 값·하한이 없어 회사가 밝힌 상한까지 준다고 봄"] if pick == "hi" and not v else [])
        + [f"회사가 붙인 조건 '{c}'을 충족한다고 봄" for c in band["cond"]]
        + (["조정 순이익을 보고 순이익으로 근사(일회성 손익이 작다고 봄 — 같은 근사로 작년 실제 배당이 범위 안)"] if band["approx"] else [])
        + ([f"직전 금액 단위({unit:,}원)로 맞춤({raw:,.0f}원 → {value:,}원)"] if value and value != round(raw) else [])
        + ([f"남은 분기·중간 {x['left'] - 1}회를 직전 금액 {x['q_next']:,.0f}원으로 봄"] if value and final and rest else [])
        + [f"{i} — {x['guess'][i]}" for i in (hs.uses() if pick == "habit" else []) + (ps.uses() + band["uses"] if band["used"] else []) if i in x["guess"]]))
    pol_out = lambda p: {"src": f"{iso(p['date'])} {p.get('title', '')}", "quote": p.get("quote") or p.get("text", ""), "read": policy_text([p]), "sig": p.get("sig"),
                         "check": p.get("check", ""), "note": p.get("note", "")}
    explain = {"policy": {"steps": band["steps"], "used": [pol_out(p) for p in band["used"]], "uses": list(dict.fromkeys(ps.uses() + band["uses"])) if band["used"] else [],
                          "targets": [{**pol_out(l["pol"]), "lo": l["lo"] and round(l["lo"]), "hi": l["hi"] and round(l["hi"]), "steps": l["steps"]} for l in band["targets"]],
                          "missing": band["missing"], "mismatch": band["mismatch"],
                          "skipped": [{**pol_out(p), "why": why, "open": op} for p, why, op in band["skipped"]]},
               "habit": {"steps": hb["steps"] if hb else [], "uses": hs.uses() if hb else [], "used": [], "skipped": []}}
    uses = list(dict.fromkeys((["회사 정책"] if band["used"] else []) + explain["policy"]["uses"] + (explain["habit"]["uses"] if pick == "habit" else []))) if value else []
    band_txt = f"회사 정책 하한~상한 {span(lo and round(lo), hi and round(hi))}" if lo is not None or hi is not None else ""
    basis = (f"작년({fy - 1}) 결산배당 안 함 — 올해 근거({x['evidence'] or '없음'})로는 금액을 못 정함" if final and x["last_final"] == 0 else "금액 이력 없음") if not pick \
        else "0원 — " + " / ".join(hb["steps"]) if pick == "habit" and not value \
        else f"회사가 정한 금액 {value:,}원" if pick == "exact" \
        else f"성향 {value:,}원 — " + " / ".join(hb["steps"]) + (f" ({band_txt} 안)" if band_txt else "") if pick == "habit" \
        else f"성향 {round(v):,}원이 {PICKS[pick]}{'보다 작아' if pick == 'lo' else '보다 커서'} {PICKS[pick]} {value:,}원" if v \
        else f"{PICKS[pick]} {value:,}원(성향 값 없음)"
    hd = hb and hb.get("hd")
    no = (5 if not final else 1 if pick == "exact" else 2 if pick in ("lo", "hi") else 3 if hd and hd["keep"] and hd["grade"][:4] in ("등급 1", "등급 2")
          else 7 if hd and hd["keep"] else 4 if hb and hb["method"].endswith("→목표") else 8 if hb and hb["method"] in ("재개", "첫 배당", "안 줌") else 9 if hb and hb["method"] == "성향 일정" else 6) if pick else None
    return {"per_share": str(value) if pick else "", "amount_grade": grade, "amount_pick": pick, "amount_basis": basis,
            "amount_evidence": no and {"no": no, "side": EVIDENCE[no][0], "label": EVIDENCE[no][1]},
            "amount_band": {"lo": lo and round(lo), "hi": hi and round(hi)} if band_txt else {},
            "amount_habit": round(v) if v else None, "amount_method": hb["method"] if hb else "", "amount_hd": hb and hb["hd"],   # 작년 고배당기업 — 의지 등급·요건 금액
            "amount_assume": assume, "amount_sure": "" if not pick else "계산 확정" if pick in ("exact", "lo", "hi") and not assume else "예상",
            "amount_explain": explain, "amount_uses": uses, "amount_special": special, "amount_surprise": surprise}
