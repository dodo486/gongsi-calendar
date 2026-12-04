# -*- coding: utf-8 -*-
"""배당 장부 — 재료(inputs) → 공시 회차 + 예상 회차(predict)를 회차마다 한 줄로 → data/out/div_book.json

화면·엑셀·지수배당포인트·점검은 이 장부만 읽는다 — companies(회사 판정·정관·회차 이력), rows(회차별 구분·날짜·만기·금액·근거·캘린더 표시).
기준일 공고만 있고 금액이 없는 공시 회차는 그 회차의 예상 금액을 붙인다.
참고 공시(배당 산출이 읽은 공시와 읽어 낸 내용) → data/out/div_sources.json

  python -m derive.dividend.book
"""
import datetime
from core import store
from core.paths import save_json, load_json, stamp, DIV_BOOK_PATH, DIV_SOURCES_PATH, DIV_VERIFY_PATH, EXPIRIES_PATH, DART_VIEW
from core.krx_cal import iso, ymd, days_ago, t_minus
from derive.dividend.facts import quarter_owner, pattern, cons_of, policy_text
from derive.dividend.inputs import contexts, view, for_date
from derive.dividend import predict
from derive.dividend.date import GRADES, TAGS, END_WORD, FLOAT_FROM, judge, ladder, grade_out
from derive.dividend.amount import AMOUNT_GRADES, SIGNALS, NAMES, INTERPRET, RANGE, VIEWS, STEPS

FILED_DAYS = 90   # 공시 회차는 최근 접수분만 (지난 회차는 companies 이력)


XL_ID = [   # 엑셀 칸 (이름, 묶음, 뜻, 색 기준 date·amount, 폭, 값, 셀 메모) — 화면이 이 목록에서 골라 뽑는다. 칸은 숫자·판정만, 근거·재료는 그 칸의 메모
    ("종목코드", "종목", "A + 6자리 종목코드", None, 9, lambda r: "A" + r["code"], None),
    ("종목명", "종목", "메모에 시장", None, 16, lambda r: r["name"], lambda r: r["market"]),
    ("시가총액(억원)", "종목", "오늘 시가총액 — 엑셀은 이 순서(큰 것부터)로 뽑음", None, 12, lambda r: r["mktcap"] or "", None),
    ("배당", "종목", "배당종류 · 회차(사업연도 · 분기)", None, 16, lambda r: f"{r.get('div_type', '')} {r.get('quarter', '')}".strip(), None),
    ("배당락일(T-1)", "날짜", "이날부터 사면 배당 없음 — 메모에 배당매수일·기준일·몇월 만기 후", None, 13, lambda r: r["ex_date"],
     lambda r: f"배당매수일(T-2) {r['confirm_date']} — 이날까지 사야 배당을 받음\n기준일 {r['record_date']}\n{r['after_expiry']}"),
    ("배당락 월물", "날짜", "배당락이 걸리는 주식선물 월물 = 배당락일 이후 첫 만기(매월 둘째 목요일)", None, 10, lambda r: r["ex_month"], None),
    ("날짜 구분", "날짜", "그 회차의 날짜가 얼마나 확실한지 — 설명 탭 날짜 구분 표, 칸 색도 그 표. 메모에 날짜 근거·사례", "date", 34, lambda r: r["grade_label"],
     lambda r: r.get("basis_text", "") + (f"\n\n사례: {r['case']}" if r.get("case") else "")),
]
XL_SIGNALS = ("stated", "history", "high_div", "consensus_left", "spread", "payout_eps")   # 신호 칸 순서 = 금액 구분 순서(회사 → 이력) → 참고(고배당 유지·컨센·SP·성향×이익)


def _signal_memo(ex, rules, inputs):
    """신호 칸 엑셀 메모 — ■ 쓴 정책 / ■ 계산(기본·공격) / ■ 읽었지만 계산에 안 쓴 정책 / ■ 쓴 재료. 값과 출처는 ':'·괄호, '−'는 빼기에만"""
    num = lambda xs: [f"{i}) {s}" for i, s in enumerate(xs, 1)]
    seen = lambda p: f"\n  확인: {p['check']} — {p['note']}" if p.get("note") and p.get("check") in ("리서치 확인", "사람 확인") else ""   # 리서치·사람이 정한 근거
    parts = [["■ 쓴 정책"] + [f"{p['src']}\n  원문: \"{p['quote']}\"\n  읽은 값: {p['read']}{seen(p)}" for p in ex.get("used", [])]] if ex.get("used") else []
    if ex.get("aggr_steps"):
        parts += [["■ 기본"] + num(ex["steps"]), [f"■ 공격 (해석: {' · '.join(rules)})"] + num(ex["aggr_steps"])]
    elif ex.get("steps"):
        parts += [["■ 계산"] + num(ex["steps"])]
    if ex.get("skipped"):
        parts += [["■ 읽었지만 계산에 안 쓴 정책"] + [f"· {p['read']}: {p['why']}\n  ({p['src']}){seen(p)}" for p in ex["skipped"]]]
    if inputs:
        parts += [["■ 쓴 재료"] + [f"{x['item']}: {x['value'] or '(' + x['status'] + ')'}\n  (출처: {x['src']})" + (f"\n  예상분: {x['guess']}" if x.get("guess") else "")
                                 for x in inputs]]
    return "\n\n".join("\n".join(p) for p in parts)

def _md(d):
    return f"{int(d[5:7])}/{int(d[8:10])}" if d else ""

def _won(s):
    return f"{int(float(s)):,}"

def _label(key, t):
    return GRADES[key]["label"].format(end=END_WORD.get(t, "기말"))

def company_out(ctx, missed, today):
    by_type, owner = quarter_owner(ctx["rounds"])
    ev = list(missed)
    for r in ctx["rounds"]:
        if not r["fixed"] and r["fy"] < FLOAT_FROM[r["type"]]:
            ev.append(f"⚠ 이상치: {r['fy']} Q{r['q']} {r['type']} 기준일 {r['record']} — 제도 시행 전인데 결산기말·분기말 아님")
    if not ctx["acc_known"]:
        ev.append("⚠ 결산월 조회 실패 — 12월 결산으로 가정")
    judgments = {}
    for t, rs in by_type.items():
        qs = sorted(q for q, ot in owner.items() if ot == t) or [rs[-1]["q"]]
        nq = next((x for x in qs if x > rs[-1]["q"]), None)
        fy, q = (rs[-1]["fy"], nq) if nq else (rs[-1]["fy"] + 1, qs[0])
        j = judge(for_date(ctx, t, fy, q)["v"])
        judgments[t] = {"method": j["method"], "why": j["why"], **grade_out(j["grade"], t), "case": j["case"], "quarter": f"{fy} Q{q}"}
    ladders = {f"{r['type']}|{iso(r['record'])}": ladder(for_date(view(ctx, r["decided"] or r["record"]), r["type"], r["fy"], r["q"])["v"], True)
               for r in ctx["rounds"][-12:]}
    return {"name": ctx["name"], "market": ctx["market"], "acc_mt": ctx["acc"], "acc_known": ctx["acc_known"],
            "charter": {g: {"v": c["v"], "src": c["src"], "date": iso(c["date"])} for g, c in ctx["charter"].items()},
            "charter_pending": ctx["charter_pending"], "organ": ctx["organ"], "policy_report": ctx["policy_report"],
            "pattern": pattern(owner) if owner else "", "judgments": judgments, "ladders": ladders,
            "rounds": [{"quarter": f"{r['fy']} Q{r['q']}", "div_type": r["type"], "decided": iso(r["decided"]),
                        "record_date": iso(r["record"]), "quarter_end": iso(r["qe"]), "fixed": r["fixed"],
                        "amount_first": r["amount_first"], "per_share": r["dps"], "special": r["special"], "src": r["src"],
                        "note": r["note"]}
                       for r in reversed(ctx["rounds"])],
            "notices": [{"date": iso(n["date"]), "div_type": n["div_type"], "quarter": f"{n['fy']} Q{n['q']}",
                         "hint": n["hint"], "title": n["title"]} for n in ctx["notices"]][-4:],
            "agms": [{"date": iso(a["date"]), "kind": a["kind"], "regular": a["regular"], "charter": a["charter"]}
                     for a in ctx["agms"]][-4:],
            "statements": [{**x, "date": iso(x["date"]), "read": policy_text(x["rows"])} for x in ctx["statements"] if x["date"] >= today - datetime.timedelta(days=365)],
            "policies": [{**p, "date": iso(p["date"]), **({"since": iso(p["since"])} if "since" in p else {}), "said": [[iso(d), no] for d, no in p["said"]]} for p in ctx["policies"] if p["fy"][1] >= today.year - 1],
            "reports": {fy: {"dps": d["dps"]} for fy, d in ctx["years"].items() if fy >= today.year - 1},
            "cons_dps": {fy: c["dps"] for fy in (today.year, today.year + 1) if (c := cons_of(ctx, fy, "dps"))},
            "exdivs": [{**x, "date": iso(x["date"])} for x in ctx["exdivs"]][-6:],
            "suggested": [{**s, "text": policy_text([s["value"]])} for s in ctx["suggested"]],
            "evidence": ev}


def build():
    today = datetime.date.today()
    since = ymd(days_ago(FILED_DAYS))
    exps = sorted(e["date"] for e in load_json(EXPIRIES_PATH, {}).get("events", []))
    ctxs = contexts()
    med = predict.learn(ctxs, today)

    companies, rows = {}, []
    for c in ctxs:
        if not c["name"] and not c["charter"]:
            continue
        preds, missed = predict.upcoming(c, today, med)
        companies[c["code"]] = company_out(c, missed, today)
        noticed = {p["record_date"]: p for p in preds if p["grade"] == "공고"}
        for f in c["filings"]:
            if f["rcept_dt"] < since:
                continue
            url = DART_VIEW + f["rcept_no"]
            r = {**{k: v for k, v in f.items() if k != "decided"}, "url": url, "kind": "div",
                 "basis_text": f"DART 공시 {iso(f['rcept_dt'])} {url}"}
            p = noticed.get(f["record_date"])
            if f["per_share"]:
                r.update(grade="확정", amount_src="공시", amount_basis="공시 금액", amount_grade="공시")
            elif p and p["per_share"]:
                r.update(grade="공고", per_share=p["per_share"], amount_src="예상", **{k: v for k, v in p.items() if k.startswith("amount_")})
            else:
                r.update(grade="공고", amount_src="", amount_basis="", amount_grade="없음")
            rows.append(r)
        for p in preds:
            if p["grade"] == "공고":
                continue
            rows.append({"name": c["name"], "code": c["code"], "market": c["market"], **p, "kind": "est", "url": "",
                         "amount_src": "예상" if p["per_share"] else "",
                         "basis": f"{p['quarter']} {p['div_type']} · {p['method']} — {p['why']} · {p['anchor']} · 금액 {p['amount_basis']}",
                         "headline": f"예상 기준일 {_md(p['record_date'])} — {p['reason']}",
                         "basis_text": f"예상 기준일 {_md(p['record_date'])} — {p['reason']} / {p['why']} / 날짜 근거: {p['anchor']}"})

    cap = store.load("mktcap").get("cap", {})   # 시가총액(원) — ingest/feeds/mktcap
    spreads = {t: a.get("오차 폭", {}) for t, a in load_json(DIV_VERIFY_PATH, {}).get("summary", {}).get("금액(공시 직전)", {}).items()}   # 직전 검증의 과거 재현 오차 폭
    for r in rows:
        s = spreads.get(r.get("div_type"), {})
        if r.get("amount_src") == "예상" and (g := s.get(r.get("amount_pick")) or s.get("전체")):
            v = int(r["per_share"])
            r["amount_spread"] = {"lo": round(v * (1 + g["lo"])), "hi": round(v * (1 + g["hi"])), "n": g["n"], "q": g["q"],
                                  "of": NAMES[r["amount_pick"]] if r.get("amount_pick") in s else f"{r['div_type']} 전체"}
        t, g = r.get("div_type", ""), GRADES[r["grade"]]
        r["id"] = f"{r['code']}|{t}|{r['record_date']}"
        r["mktcap"] = round(cap[r["code"]] / 1e8) if r["code"] in cap else None   # 억원
        r["confirm_date"], r["ex_date"] = t_minus(r["record_date"], 2), t_minus(r["record_date"], 1)
        r["grade_label"] = _label(r["grade"], t)
        r["rank"] = g["rank"]
        after = [d for d in exps if d <= r["confirm_date"]]
        month = [d for d in exps if d >= r["ex_date"]]
        r["after_expiry"] = f"{int(after[-1][5:7])}월 만기 후" if after else ""
        r["ex_month"] = f"{month[0][:7]}물" if month else ""
        amt = r.get("per_share")
        if r["kind"] == "est":
            money = f"(예상 {_won(amt)}원)" if amt else "(예상 미정)"
            names = {"buy": "💡[예상 배당매수일]", "ex": "💡[예상 배당락]"}
        else:
            money = f"({'예상 ' if r['amount_src'] == '예상' else ''}{_won(amt)}원)" if amt else "(금액 미정)"
            names = {"buy": "[배당매수일]", "ex": "[배당권리락]"}
        r["marks"] = [{"type": k, "date": r["confirm_date" if k == "buy" else "ex_date"], "group": n,
                       "title": f"{n} {r['name']} {money} {r['grade_label']}"} for k, n in names.items()]
    rows.sort(key=lambda r: (r["ex_date"], r["name"]))
    ends = [k for k in RANGE if k != VIEWS[0]]   # 범위 끝(보수·공격) — 장부 금액(기본)과 다를 때만 범위로
    sig_col = lambda k: f"{NAMES[k]}(원)"   # 신호 값 칸 이름
    types = {s.__name__: t for s, t in SIGNALS}
    per = lambda r: int(r["per_share"]) if str(r.get("per_share") or "").isdigit() else ""
    xl = XL_ID + [("배당 범위(원)", "금액", f"우리 예상 금액 — 해석이 갈리면 {'~'.join(ends)}. 메모에 근거·범위 끝이 나온 이유·특별배당·실적 서프라이즈 가능성", None, 16,
                   lambda r: "~".join(f"{g[k]:,}" for k in ends) if (g := r.get("amount_range")) and any(g[k] != g[VIEWS[0]] for k in ends) else per(r),
                   lambda r: "\n\n".join(x for x in (r.get("amount_basis"), *(f"{k} {r['amount_range'][k]:,}원 — {w}" for k, w in r.get("amount_range_why", {}).items() if w),
                                                     r.get("amount_special"), r.get("amount_surprise")) if x)),
                  ("예상 오차 범위(원)", "금액", "예상 금액에 과거 재현 오차 폭(같은 근거로 고른 과거 회차의 실제 ÷ 예상 분위)을 씌운 범위 — 메모에 몇 회차의 몇 % 분위인지", None, 16,
                   lambda r: f"{g['lo']:,}~{g['hi']:,}" if (g := r.get("amount_spread")) else "",
                   lambda r: f"과거 재현 {g['of']} {g['n']}회차의 실제 ÷ 예상 {g['q'][0]}~{g['q'][1]}% 분위 — 과거 {g['q'][1] - g['q'][0]}%가 이 폭 안" if (g := r.get("amount_spread")) else ""),
                  ("금액 구분", "금액", "배당 범위를 가져온 신호 칸(노란 칸) — 색은 그 값을 낸 쪽의 확실도(설명 탭 금액 구분 표). 메모에 그 확실도 뜻", "amount", 20,
                   lambda r: f"[{r.get('amount_sure') or AMOUNT_GRADES[r['amount_grade']]['tag']}] {NAMES[r['amount_pick']] if r.get('amount_pick') else r['amount_grade']}" if r.get("amount_grade") in AMOUNT_GRADES else "",
                   lambda r: "\n".join([AMOUNT_GRADES.get(r.get("amount_grade"), {}).get("desc", "")] + (["■ 기댄 예상"] + r["amount_lean"] if r.get("amount_lean") else [])))] \
        + [(sig_col(k), "신호", f"{NAMES[k]} 신호({'·'.join(types[k])})가 낸 이번 회차 금액 그대로(우리 단위 맞추기·바닥 전) — 배당 범위로 고른 신호와 그와 같은 값을 낸 신호는 칸을 칠함. "
                                 "해석이 갈린 신호는 기본~공격. 메모에 근거와 쓴 재료", None, 12,
            lambda r, k=k: f"{v:,}~{a:,}" if (a := r.get("amount_raw_aggr", {}).get(k)) and (v := r["amount_raw"].get(k)) is not None
                           else f"~{a:,}" if a else r.get("amount_raw", {}).get(k, ""),
            lambda r, k=k: _signal_memo(r.get("amount_explain", {}).get(k, {}), r.get("amount_rules", []),
                                        [x for x in r.get("amount_inputs", []) if x["item"] != "회사 정책"
                                         and any(x["item"].startswith(i) for i in r.get("amount_explain", {}).get(k, {}).get("uses") or [])]))
           for k in XL_SIGNALS]
    for r in rows:
        r["xl"] = {name: get(r) for name, *_, get, _ in xl}
        r["xl_memo"] = {name: m for name, *_, note in xl if note and (m := note(r))}   # 엑셀 셀 메모 — 그 값의 근거
        src = r.get("amount_from", [])
        raw = r.get("amount_raw", {})
        vals = {raw[k] for k in src if k in raw}
        r["xl_pick"] = [sig_col(k) for k in XL_SIGNALS if k in src or raw.get(k) in vals]   # 배당 범위를 낸 신호 칸 + 같은 값을 낸 신호 칸 — 엑셀이 칠함

    today = today.isoformat()
    nxt = next((d for d in exps if d > today), "")
    payload = {"generated_at": stamp(), "today": today,
               "tags": TAGS, "amount_grades": AMOUNT_GRADES,
               "fields": [{"name": n, "group": g, "desc": d, "color": c, "width": w} for n, g, d, c, w, _, _ in xl],
               "amount_logic": {"signals": [{"name": NAMES[s.__name__], "types": types} for s, types in SIGNALS], "interpret": {k: v["desc"].format(**v) for k, v in INTERPRET.items()},
                                "range": RANGE, "steps": STEPS},
               "grades": {k: {**g, **{f: g[f].format(end="기말") for f in ("label", "desc", "rule")}} for k, g in GRADES.items()}, "next_expiry": nxt,
               "today_ids": [r["id"] for r in rows if r["kind"] == "div" and r.get("rcept_dt") == ymd(today)],
               "upcoming_ids": [r["id"] for r in rows if r["kind"] == "div" and today < r["ex_date"] and (not nxt or r["ex_date"] <= nxt)],
               "count": {"div": sum(r["kind"] == "div" for r in rows), "est": sum(r["kind"] == "est" for r in rows)},
               "companies": companies, "rows": rows}
    save_json(DIV_BOOK_PATH, payload)
    build_sources({r["code"] for r in rows}, companies)
    return payload


KIND = {"decision": "현금배당결정", "record": "배당 기준일(주주명부폐쇄) 공고", "notice": "기타경영사항(자율공시)",
        "agm_call": "주주총회소집결의", "agm_result": "주주총회결과", "plan": "기업가치제고계획·지배구조보고서",
        "return_plan": "주주환원 공정공시", "split": "주식분할·병합결정"}

def _ox(c):
    return ", ".join(f"{k} {'이사회가 정할 수 있음' if v == 'O' else '결산기말 고정'}" for k, v in (c or {}).items())

READ = {
    "decision": lambda h: f"{h.get('div_type', '')} 주당 {h.get('per_share', '')}원 · 기준일 {h.get('record_date', '')}",
    "record": lambda h: f"{h.get('div_type', '')} 기준일 {h.get('record_date', '')}",
    "notice": lambda h: (f"{h.get('div_type', '')} 기준일 안내" + (f" · {', '.join(h['months'])}" if h.get("months") else "")
                         + (f" · {h['fyq']}" if h.get("fyq") else "")) if h.get("is_div") else "배당 기준일 안내 아님",
    "agm_call": lambda h: " · ".join(x for x in [f"{'정기' if h.get('regular') else '임시'}주총 {h.get('agm_date', '')}",
                                                  h.get("charter") and f"정관: {_ox(h['charter'])}"] if x),
    "agm_result": lambda h: " · ".join(x for x in [f"{'정기' if h.get('regular') else '임시'}주총 {h.get('agm_date', '')}",
                                                    h.get("rejected") and "부결", h.get("charter") and f"정관: {_ox(h['charter'])}"] if x),
    "plan": lambda h: policy_text(h.get("rows")) or " ".join(h.get("lines") or [])[:500],
    "return_plan": lambda h: policy_text(h.get("rows")) or "배당 숫자 못 읽음",
    "split": lambda h: f"1주 → {h['factor']:g}주 · 효력발생일 {h['effective']}" if h.get("factor") else "비율 못 읽음",
}

def build_sources(stocks, companies):
    """엑셀 참고 공시 탭 — 장부 종목에 대해 배당 산출이 읽은 DART 공시(2년치)와 정기보고서 배당 표"""
    hist = {no: h for k in KIND for no, h in store.load(k).items()}
    rows = [{"code": h["code"], "종목코드": "A" + h["code"], "종목명": h.get("name", ""), "공시일": iso(h["rcept_dt"]),
             "공시 종류": KIND[h["kind"]], "공시 제목": h.get("title") or KIND[h["kind"]], "읽은 내용": READ[h["kind"]](h), "DART": DART_VIEW + no}
            for no, h in hist.items() if h.get("code") in stocks and h.get("kind") in KIND]
    for st in stocks:
        c = companies.get(st) or {}
        if not c.get("policy_report"):
            continue
        read = [c.get("organ") and "배당액 결정기관 " + ", ".join(f"{k} {v}" for k, v in c["organ"].items()),
                c.get("charter") and "정관: " + ", ".join(f"{k} {'이사회가 정할 수 있음' if v['v'] == 'O' else '결산기말 고정'}" for k, v in c["charter"].items())]
        rows.append({"code": st, "종목코드": "A" + st, "종목명": c.get("name", ""), "공시일": "", "공시 종류": "정기보고서 배당 표",
                     "공시 제목": c["policy_report"], "읽은 내용": " · ".join(x for x in read if x), "DART": ""})
    by = {}
    for r in rows:
        by.setdefault(r["종목명"], []).append(r)
    rows = [r for nm in sorted(by) for r in sorted(by[nm], key=lambda r: r["공시일"], reverse=True)]
    save_json(DIV_SOURCES_PATH, {"generated_at": stamp(), "rows": rows})


if __name__ == "__main__":
    p = build()
    print(f"저장: div_book.json — 확정 {p['count']['div']} · 예상 {p['count']['est']} · 다음 만기 {p['next_expiry']}")
