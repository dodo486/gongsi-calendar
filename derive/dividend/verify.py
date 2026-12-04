# -*- coding: utf-8 -*-
"""배당 검증 — 두 가지 성적. 과거 재현: 과거 회차마다 공시 직전 사실(view)로 같은 추정을 돌려 날짜·구분·금액 적중률(금액은 작년 같은 회차 대비 방향·치우침·기준선도),
금액은 장부와 같은 추정(predict.one)이 고른 값. 앞으로 채점: 결산 금액은 과거 컨센 이력이 없어 재현 대신 매일 장부의 예상 회차를
store div_pred 에 쌓고(바뀐 날만), 실제 배당결정이 나온 회차마다 결정 직전 마지막 예상과 비교 — 우리 최종·컨센·신호마다 오차, 무리별 요약.
store div_pred = {날짜: {"종목|배당종류|사업연도|분기": {per_share, pick, route, signals{신호: 원}, rules 범위가 기댄 해석 규칙, method 이력 방식, check 시장 대조에서 확인 목록에 올랐나, cons_n, policy}}}.
store div_pred_inputs = {"종목|배당종류|사업연도|분기": {재료 이름: [[바뀐 날, [{value, status, check, src}]]]}} — 그 회차 금액 재료표, 재료마다 바뀐 날만(없어지면 빈 목록).
재료가 틀렸는지(쓴 순이익·주식 수·정책 줄 vs 실제)는 이 기록으로만 채점 — 네이버 추정·컨센은 과거 이력을 다시 못 받음. 설계 정본 docs/배당예측-워크플로우.md §5

  python -m derive.dividend.verify   → data/out/div_verify.json
"""
import json, datetime, statistics
from core import store
from core.paths import save_json, load_json, stamp, DIV_VERIFY_PATH, DIV_BOOK_PATH, EXPIRIES_PATH
from core.krx_cal import t_minus, to_date, iso
from derive.dividend.facts import quarter_end, GROUP, TYPE_QUARTERS, dps_of, share_factor
from derive.dividend.inputs import contexts, view, for_year
from derive.dividend import predict
from derive.dividend.date import GRADES
from derive.dividend.amount import RANGE

LEAK_YEARS = 5   # 미래 오염 시험 — 최근 이만큼 해의 6월 초(분기·중간)·12월 초(결산)
BAD = 1000
BANDS = (5, 20)   # 금액 오차 적중 폭(%) — 앞 것은 '같음'으로 보는 폭(방향·치우침)
SPREAD_Q, SPREAD_MIN = (10, 90), 20   # 금액 오차 폭 = 과거 재현 (실제 ÷ 예상 − 1)의 이 분위 — 고른 신호별(회차가 이만큼 이상일 때만, 아니면 배당 종류 전체). 장부가 읽음

def spoil(ctx, cut):
    """cut 날부터 일어난 일(사건 날짜 기준)을 전부 엉터리로 — 예측이 하나라도 바뀌면 미래가 섞인 것"""
    later = lambda d: d is not None and d >= cut
    bad = lambda d, keys: {**d, **{k: d[k] * BAD for k in keys if isinstance(d.get(k), (int, float))}}
    s = dict(ctx)
    shift = lambda d: d and d + datetime.timedelta(days=17)
    s["rounds"] = [{**r, "dps": str(int(r["dps"] or 1) * BAD), "total": (r["total"] or 1) * BAD, "record": shift(r["record"]), "decided": shift(r["decided"]),
                    "pay": shift(r["pay"]), "fixed": False, "amount_first": True} if later(r["decided"] or r["record"]) else r for r in ctx["rounds"]]
    s["years"] = {fy: {k: x * BAD for k, x in d.items()} if later(quarter_end(fy, 4, ctx["acc"])) else d for fy, d in ctx["years"].items()}
    s["share_counts"] = {d: {**x, "n": x["n"] * BAD} if later(d) else x for d, x in ctx["share_counts"].items()}
    s["nfin"] = {k: {**r, "v": {i: x * BAD for i, x in r["v"].items() if isinstance(x, (int, float))}} if later(r["seen"]) else r for k, r in ctx["nfin"].items()}
    s["results"] = [bad(x, ("v",)) if later(x["known"]) else x for x in ctx["results"]]
    s["cons"] = [bad(x, ("dps", "eps", "dps_act", "eps_act", "ni", "ni_act", "ni_own", "ni_own_act")) if later(x["date"]) else x for x in ctx["cons"]]
    s["policies"] = [bad(p, ("lo", "hi")) if all(later(d) for d, _ in p["said"]) else p for p in ctx["policies"]]
    s["rec_notices"] = ctx["rec_notices"] + [{"date": cut, "record": cut + datetime.timedelta(days=10), "div_type": ""}]
    s["notices"] = ctx["notices"] + [{"date": cut, "div_type": "결산배당", "fy": cut.year, "q": 4, "hint": "", "title": "오염", "rcept_no": "0"}]
    s["earn"] = ctx["earn"] + [{"rcept_dt": cut.strftime("%Y%m%d"), "expected_date": iso(cut + datetime.timedelta(days=20)), "src": "IR"}]
    s["agms"] = ctx["agms"] + [{"date": cut + datetime.timedelta(days=30), "kind": "agm_result", "rcept": cut, "charter": {"결산": "O", "분기중간": "O"},
                                "regular": True, "rejected": False, "fy": cut.year}]
    s["agm_records"] = ctx["agm_records"] + [cut]
    s["treasury"] = ctx["treasury"] + [{"date": cut + datetime.timedelta(days=5), "known": cut, "delta": -10 ** 9}]
    s["buybacks"] = ctx["buybacks"] + [{"year": cut.year, "known": cut, "amount": 10 ** 15}]
    s["splits"] = ctx["splits"] + [{"date": cut, "effective": cut + datetime.timedelta(days=1), "factor": 10.0}]
    s["charter_since"] = {**{g: cut for g in GROUP.values()}, **ctx["charter_since"]}
    s["spreads"] = {k: {**q, "quote": bad(q["quote"], ("price", "bid", "ask")), "spot": q["spot"] and q["spot"] * BAD} if later(to_date(q["date"])) else q
                    for k, q in ctx["spreads"].items()}
    s["subs"] = {k: {**x, "rounds": [{**r, "total": r["total"] * BAD} if later(r["decided"]) else r for r in x["rounds"]],
                     "cash": [{**q, "lo": q["lo"] * BAD} if all(later(d) for d, _ in q["said"]) else q for q in x["cash"]]} for k, x in ctx["subs"].items()}
    return s

def leak_test(ctxs, today):
    """앞으로 올 배당 예측을 원래 사실과 오염된 사실로 두 번 — 다른 예측 목록"""
    out = []
    for cut in [datetime.date(y, m, 1) for y in range(today.year - LEAK_YEARS, today.year) for m in (6, 12)]:
        spoiled = [spoil(c, cut) for c in ctxs]
        med, med_s = predict.learn(ctxs, cut), predict.learn(spoiled, cut)
        for c, s in zip(ctxs, spoiled):
            a, b = (sorted((p["div_type"], p["quarter"], p["record_date"], p["per_share"]) for p in predict.upcoming(view(x, cut), cut, m)[0])
                    for x, m in ((c, med), (s, med_s)))
            if a != b:
                out.append({"cut": iso(cut), "code": c["code"], "name": c["name"], "원래": a, "오염": b})
    return out

def hits(errs):
    """오차(%) 목록 → 회차 · 같음 · ±BANDS · 오차 중앙값"""
    if not errs:
        return {}
    pct = lambda k: f"{k}/{len(errs)} ({k / len(errs) * 100:.0f}%)"
    return {"회차": len(errs), "같음": pct(sum(e == 0 for e in errs)), **{f"±{b}%": pct(sum(e <= b for e in errs)) for b in BANDS},
            "오차 중앙값(%)": round(statistics.median(errs), 1)}

def way(v, base):
    """base 대비 방향 — 올림 1 · 같음 0(±BANDS[0]%) · 내림 −1"""
    b = BANDS[0] / 100
    return (v > base * (1 + b)) - (v < base * (1 - b))

def amount_hits(xs):
    """과거 재현 금액 줄 → 오차 · 방향 적중(작년 같은 회차 대비) · 치우침(실제보다 작게·크게) · 기준선(작년 같은 회차 그대로) 오차"""
    based = [x for x in xs if x["last_dps"]]
    err = lambda p, x: abs(p - x["actual_dps"]) / x["actual_dps"] * 100
    return {**hits([err(x["pred_dps"], x) for x in xs]),
            "방향 적중": f"{sum(way(x['pred_dps'], x['last_dps']) == way(x['actual_dps'], x['last_dps']) for x in based)}/{len(based)}",
            "작게": sum(way(x["pred_dps"], x["actual_dps"]) < 0 for x in xs), "크게": sum(way(x["pred_dps"], x["actual_dps"]) > 0 for x in xs),
            "기준선 오차 중앙값(%)": hits([err(x["last_dps"], x) for x in based]).get("오차 중앙값(%)"),
            "특별배당 섞인 회차": sum(x["actual_special"] for x in xs)}

def forward():
    """앞으로 채점 — 오늘 장부의 예상 회차를 기록에 더하고, 결정이 나온 회차를 결정 직전 마지막 예상과 비교 → (요약, 회차들)"""
    book, today = load_json(DIV_BOOK_PATH, {}), datetime.date.today().isoformat()
    log, snap, mats = dict(store.load("div_pred")), {}, dict(store.load("div_pred_inputs"))
    moved = False
    for r in book.get("rows", []):
        if r["kind"] != "est" or not r.get("per_share"):
            continue
        key, now = f"{r['code']}|{r['div_type']}|{r['fy']}|{r['q']}", {}
        for x in r.get("amount_inputs", []):
            now.setdefault(x["item"], []).append({k: x[k] for k in ("value", "status", "check", "src")})
        inp = {item: xs[-1]["value"] for item, xs in now.items()}
        hist = mats.setdefault(key, {})
        for item in now.keys() | hist.keys():
            h = hist.setdefault(item, [])
            if (h[-1][1] if h else None) != now.get(item, []):
                h.append([today, now.get(item, [])])
                moved = True
        snap[key] = {
            "per_share": int(r["per_share"]), "pick": r.get("amount_pick", ""), "route": r.get("amount_route", ""),
            "signals": {**{s["signal"]: s["value"] for s in r.get("amount_signals", [])}, **{f"범위 {k}": v for k, v in r.get("amount_range", {}).items()}},
            "rules": r.get("amount_rules", []), "method": r.get("amount_method", ""), "check": bool(r.get("amount_check")), "cons_n": int((inp.get("컨센 기관 수") or "0곳").rstrip("곳") or 0),
            "policy": "회사 정책" in inp}
    if snap and (not log or log[max(log)] != snap):
        log[today] = snap
        store.save("div_pred", log)
    if moved:
        store.save("div_pred_inputs", mats)
    rows = []
    for code, c in book.get("companies", {}).items():
        for r in c.get("rounds", []):
            if not r.get("per_share") or not r.get("decided") or not r["per_share"].isdigit():
                continue
            fy, q = r["quarter"].split(" Q")
            key = f"{code}|{r['div_type']}|{fy}|{q}"
            day = max((d for d in log if d < r["decided"] and key in log[d]), default=None)
            if not day:
                continue
            p, act = log[day][key], int(r["per_share"])
            err = lambda v: abs(v - act) / act * 100
            rows.append({"key": key, "name": c.get("name", ""), "decided": r["decided"], "pred_day": day, "actual": act, **p,
                         "err": err(p["per_share"]), "cons_err": err(p["signals"]["consensus_left"]) if "consensus_left" in p["signals"] else None,
                         "sig_err": {k: err(v) for k, v in p["signals"].items()}})
    by = lambda f: {k: hits([x["err"] for x in rows if f(x) == k]) for k in sorted({f(x) for x in rows})}
    both = [x for x in rows if x["cons_err"] is not None]
    mid = lambda errs: hits(errs).get("오차 중앙값(%)")
    return ({"기록 날짜": len(log), "채점 회차": len(rows), "우리": mid([x["err"] for x in rows]),
             "컨센 있던 회차": len(both), "그 회차 우리": mid([x["err"] for x in both]), "그 회차 컨센": mid([x["cons_err"] for x in both]),
             "배당 종류별": by(lambda x: x["key"].split("|")[1]),
             "컨센 기관 수별": by(lambda x: "0곳" if not x["cons_n"] else "1~2곳" if x["cons_n"] < 3 else "3곳+"),
             "고른 경로별": by(lambda x: x["route"].split(" —")[0]), "회사 정책": by(lambda x: x["policy"]),
             "해석 규칙별": {rule: {v: hits([x["sig_err"][f"범위 {v}"] for x in rows if rule in x.get("rules", [])]) for v in RANGE}
                         for rule in sorted({r for x in rows for r in x.get("rules", [])})},
             "신호별": {s: hits([x["sig_err"][s] for x in rows if s in x["sig_err"]]) for s in sorted({s for x in rows for s in x["sig_err"]})}}, rows)

def replay(ctxs):
    """과거 재현 — 공시로 정한 회차마다 공시 직전 사실(view)로 장부와 같은 추정(predict.one)"""
    learned = {}
    med = lambda cut: learned.get(cut) or learned.setdefault(cut, predict.learn(ctxs, cut))
    exps = sorted(to_date(e["date"]) for e in load_json(EXPIRIES_PATH, {}).get("events", []) if e.get("type") == "선·옵 동시만기")
    month = lambda ex: next((x for x in exps if x >= ex), None)
    rows = []
    for c in ctxs:
        for r in c["rounds"]:
            if r["src"] != "공시" or not r["decided"]:
                continue
            cut = min([r["decided"]] + [n["date"] for n in c["rec_notices"] if n["record"] == r["record"]])
            v = view(c, cut)
            p, miss = predict.one(v, r["type"], r["fy"], r["q"], cut, med(cut.replace(day=1)), for_year(v, r["fy"], cut))
            base = {"code": c["code"], "name": c["name"], "type": r["type"], "quarter": f"{r['fy']} Q{r['q']}",
                    "actual_record": iso(r["record"]), "actual_fixed": r["fixed"]}
            if p is None:
                rows.append({**base, "pred": "미실시 판정", "note": miss})
                continue
            prec, last = to_date(p["record_date"]), dps_of(v, r["fy"] - 1, r["q"])
            pex, aex = to_date(t_minus(iso(prec), 1)), to_date(t_minus(iso(r["record"]), 1))
            rows.append({**base, "pred": p["method"], "grade": p["grade"], "pred_record": p["record_date"], "alt": p["alt"],
                         "err": abs((prec - r["record"]).days),
                         "err_alt": {k: abs((to_date(x) - r["record"]).days) for k, x in p["alt"].items()},
                         "month_ok": month(pex) == month(aex), "cond": p["cond"],
                         "actual_dps": int(r["dps"]) if r["dps"] else None,
                         "actual_special": bool(r["special"]), "sig_dps": {c["signal"]: c["value"] for c in p["amount_signals"]}, "pred_dps": int(p["per_share"]) if p["per_share"] else None,
                         "last_dps": last and last / share_factor(v["splits"], quarter_end(r["fy"] - 1, r["q"], c["acc"]), r["record"]),
                         "fy": r["fy"], "pick": p["amount_pick"],
                         "charter": (c["charter"].get(GROUP[r["type"]]) or {}).get("v", ""),
                         "prev_fixed": next((x["fixed"] for x in reversed(v["rounds"]) if x["type"] == r["type"]), None)})
    return rows

def amounts(rows):
    """과거 재현 금액 — 배당 종류마다 사업연도별·고른 신호별 적중, 오차 폭(SPREAD_Q 분위 — 장부의 예상 오차 범위)"""
    got = [x for x in rows if x.get("pred_dps") and x.get("actual_dps")]
    of = lambda t, key: {k: [x for x in got if x["type"] == t and x[key] == k] for k in sorted({x[key] for x in got if x["type"] == t})}
    spread = lambda xs: {**dict(zip(("lo", "hi"), (statistics.quantiles([x["actual_dps"] / x["pred_dps"] - 1 for x in xs], n=100)[q - 1] for q in SPREAD_Q))), "n": len(xs), "q": SPREAD_Q}
    return {t: {"사업연도별": {k: amount_hits(xs) for k, xs in of(t, "fy").items()}, "고른 신호별": {k: amount_hits(xs) for k, xs in of(t, "pick").items()},
                "오차 폭": {k: spread(xs) for k, xs in {"전체": [x for x in got if x["type"] == t], **of(t, "pick")}.items() if len(xs) >= SPREAD_MIN}}
            for t in TYPE_QUARTERS}

def verify():
    today = datetime.date.today()
    ctxs = contexts()
    leaks = leak_test(ctxs, today)
    ahead, ahead_rows = forward()
    rows = replay(ctxs)
    judged = [x for x in rows if x["pred"] in ("고정", "유동")]
    ok = [x for x in judged if (x["pred"] == "고정") == x["actual_fixed"]]
    flo = [x for x in rows if x["pred"] == "유동" and not x["actual_fixed"]]
    pct = lambda a, b: f"{a}/{b} ({a / b * 100:.0f}%)" if b else "0/0"
    medv = lambda xs: int(statistics.median(xs)) if xs else None
    cond = {}
    for k in ("D13", "D14"):
        base = [x for x in rows if (x.get("cond") or {}).get(k) is not None and x["charter"] == "O" and x["prev_fixed"]]
        on = [x for x in base if x["cond"][k]]
        cond[k] = {"대상": len(base), "켜짐": len(on), "켜짐 중 실제 유동": sum(1 for x in on if not x["actual_fixed"]),
                   "꺼짐 중 실제 유동": sum(1 for x in base if not x["cond"][k] and not x["actual_fixed"])}
    summary = {
        "회차": len(rows),
        "판정 적중(고정/유동)": pct(len(ok), len(judged)),
        "판정 내역": {m: sum(1 for x in rows if x["pred"] == m) for m in ("고정", "유동", "유동 가능", "판별 불가", "확정 기준일", "미실시 판정")},
        "구분 내역": {k: sum(1 for x in rows if x.get("grade") == k) for k in GRADES},
        "유동 기준일 오차 중앙값(일)": medv([x["err"] for x in flo]),
        "A1 오차 중앙값(일)": medv([x["err_alt"]["A1"] for x in flo if "A1" in x["err_alt"]]),
        "A2 오차 중앙값(일)": medv([x["err_alt"]["A2"] for x in flo if "A2" in x["err_alt"]]),
        "유동 기준일 ±7일 이내": pct(sum(1 for x in flo if x["err"] <= 7), len(flo)),
        "월물 적중": pct(sum(1 for x in rows if x.get("month_ok")), sum(1 for x in rows if "month_ok" in x)),
        "조건부 신호(정관 O · 직전 고정)": cond,
        "금액(공시 직전)": amounts(rows),
        "결산 금액(앞으로 채점)": ahead,
        "미래 오염 시험": {"다른 예측": len(leaks), "예": leaks[:5]},
        "한계": "정관(정기보고서 표)은 최신값 사용 — 과거 시점 값이 아님. 실적발표 예정일은 최근 수집분만 → 백테스트에서 A2 이사회형은 거의 안 쓰임",
    }
    save_json(DIV_VERIFY_PATH, {"generated_at": stamp(), "summary": summary, "rows": rows, "ahead_rows": ahead_rows})
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    wrong = [x for x in judged if (x["pred"] == "고정") != x["actual_fixed"]]
    print(f"\n판정 틀린 회차 {len(wrong)}건 (앞 20):")
    for x in wrong[:20]:
        print(f"  {x['name']} {x['quarter']} {x['type']} 예측 {x['pred']} · 실제 기준일 {x['actual_record']}")
    return summary


if __name__ == "__main__":
    verify()
