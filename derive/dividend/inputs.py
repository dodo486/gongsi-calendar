# -*- coding: utf-8 -*-
"""배당 재료 — 사실(facts) + 사람·판독자 판정 → 날짜(date)·금액(amount)이 읽는 재료. 날짜·금액은 이 재료만 읽고, 사람·하네스는 같은 표로 확인한다.

contexts() → 종목마다 사실 + 정책 목록(사람 판정 반영). view(ctx, cut) = cut 전까지 알던 것만
samples(ctxs) → 수집대상 전체 표본 — date.learn 이 통계로 바꿈
for_date(ctx, t, fy, q) → {"v": 계산용 값, "table": 사람용 줄}
for_amount(ctx, t, fy, rec, today, year) → {"v": 우리 배당(amount) 재료, "table", "m": 시장 배당(market) 재료 — 컨센·SP, "mtable"} — 두 묶음은 서로 안 섞임
  year = for_year(ctx, fy, today) — 회차(기준일)와 상관없는 금액 재료, 종목·사업연도마다 한 번
to_round(x, 연간 값) — 연간 → 이번 회차, 금액·시장이 같이 씀
  table 한 줄 = {item 재료 이름, value 값 글, status 있음·없음·모름·의심·안 함, check 자동·판독자 확인·판독자 다름·사람 확인, src 출처, sig 판정 열쇠}
  금액 재료가 있음이 아니거나 회사 정책이 아직 사람 확인 전이면 확인 목록(review)에 오른다."""
import datetime
from core.paths import load_json, DIV_POLICY_PATH, DIV_CHECKED_PATH, DART_VIEW
from core.krx_cal import to_date, iso, t_minus
from core.expiries import expiry_of
from derive.dividend import facts
from derive.dividend.facts import (GROUP, SEASON_DAYS, share_factor, paid, annual_dps, regular_dps, dps_of, last_annual, shares, cons_of, owner_ni, net_income,
                                   quarter_end, said_bases, _base, policy_sig, fact_of, policy_text)

FIXED_BAND = 1.01   # 고정 — 최근 3년 연간 DPS 변동이 이만큼 이내
LINK_UP, LINK_TIMES, LINK_SHARE = 1.1, 2, 0.6   # 이익 연동 — 이익이 10% 넘게 는 해가 2번 이상이고 그중 60% 이상 해에 DPS 를 올림
HIGH_DIV = {"payout": 40, "low": 25, "grow": 1.1}   # 고배당기업 요건(조특법 §104의27) — 배당성향(연결 지배순이익, 적자면 25%로 봄) payout% 이상, 또는 low% 이상 + 직전 해 현금배당 총액의 grow 배 이상
                                                    # ('직전 사업연도 발생 배당소득 ≥ 2024 사업연도 발생분'은 지급 기준이라 그해 결산(다음 해 지급)의 바닥이 아님)

OVERRIDE = {"올해 지배순이익": ("ni",), "작년 연간 DPS": ("prev_adj",), "작년 결산 몫": ("last_final",), "올해 이미 정한 배당": ("paid",),
            "주식 수": ("shares",), "연간 컨센 DPS": ("cons_dps",), "현금 몫(총환원 중 배당)": ("share",)}   # 사람이 고칠 수 있는 재료 → 계산용 값 칸(v 또는 m)
MARKET = ("cons_dps", "cons_n", "cons")   # 사업연도 재료 중 시장 재료(m) — 우리 배당 재료(v)에는 안 넣음
ROUND_KEYS = ("t", "paid", "paid_reg", "left", "q_next")   # 회차 나누기(to_round)에 필요한 칸 — v·m 둘 다 가짐
ITEM_OF = {"ni": "올해 지배순이익", "eps": "올해 지배순이익", "sep_eps": "올해 별도 순이익", "prev_adj": "작년 연간 DPS", "last_final": "작년 결산 몫",
           "paid": "올해 이미 정한 배당", "paid_reg": "올해 이미 정한 배당", "shares": "주식 수", "share": "현금 몫(총환원 중 배당)",
           "hd": "작년 고배당기업", "hd_said": "회사가 밝힌 고배당 유지", "policy": "회사 정책"}   # 계산용 값 칸 → 재료표 줄(금액이 꺼낸 재료 = 이 금액에 쓰인 재료)


def contexts():
    """사실 + 판정. 정책 목록 = 정책 사실(같은 내용은 여러 공시가 말해도 한 줄, 출처 said) − 사람이 틀림 판정한 사실 + 사람 줄"""
    human = {}
    for p in load_json(DIV_POLICY_PATH, {}).get("rows", []):
        human.setdefault(p["code"], []).append({**p, "date": to_date(p["date"])})
    checked = {}   # 회사 → {"사람": {열쇠: 판정}, "리서치": {열쇠: 판정}, "판독자": {열쇠: [공시마다 판정]}}
    for d in load_json(DIV_CHECKED_PATH, {}).get("decisions", []):
        who = checked.setdefault(d["code"], {"사람": {}, "리서치": {}, "판독자": {}})
        if d["by"] in ("사람", "리서치"):   # 리서치 = 하네스가 원문·이력·기사로 정한 판정 — 사람 판정이 있으면 사람이 이김
            who[d["by"]][d["sig"]] = d
        else:
            who["판독자"].setdefault(d["sig"], []).append(d)
    out = facts.contexts()
    for c in out:
        facts_ = {}
        sts = sorted(c["statements"], key=lambda st: (st["date"], st["rcept_no"]))   # 같은 날이면 접수번호 뒤(정정)가 나중
        said = said_bases([r for st in sts for r in st["rows"]] + human.get(c["code"], []))
        for st in sts:
            for r in st["rows"]:
                f = fact_of(r, st["date"])
                if not f:
                    continue
                p = {**f, "base": _base(r, said), "date": st["date"], "src": st["rcept_no"], "title": st["title"], "by": "공시 자동", "since": since_of(r, st["date"])}
                sig = policy_sig(p)
                old = facts_.pop(sig, {})   # 같은 사실은 가장 최근 공시가 대표, 말한 공시는 모두 said(날짜·접수번호) — 검증은 그때까지 말한 것만(view)
                facts_[sig] = {**p, "sig": sig, "since": min(p["since"], old.get("since", p["since"])), "said": old.get("said", []) + [(st["date"], st["rcept_no"])]}
        mine = checked.get(c["code"], {"사람": {}, "리서치": {}, "판독자": {}})
        man, bot = {**mine["리서치"], **mine["사람"]}, mine["판독자"]
        rows = []
        for p in list(facts_.values()) + [{**p, "base": _base(p, said), "sig": policy_sig({**p, "base": _base(p, said)}), "said": [(p["date"], p["src"])]} for p in human.get(c["code"], [])]:
            if (p["by"] == "공시 자동" or p["kind"] == "hd_keep" and p["sig"] in mine["사람"]) and man.get(p["sig"], {}).get("verdict") == "틀림":   # 틀림 판정은 자동 판독 줄만 뺌 — 사람·리서치가 고쳐 넣은 줄은 내용이 같아도 남김(고배당 유지 의지 줄은 사람이 틀림이면 뺌)
                continue
            reads = bot.get(p["sig"], [])   # 판독자는 공시마다 판정 — 한 공시라도 맞음·빠짐(판독자도 읽은 사실)이면 확인됨, 전부 틀림이어야 다름
            check = ("사람 확인" if p["sig"] in mine["사람"] or p["by"].startswith("사람") else "리서치 확인" if p["sig"] in man or p["by"].startswith("리서치") else "판독자 확인" if any(d["verdict"] in ("맞음", "빠짐") for d in reads)
                     else "판독자 다름" if reads else "자동")
            fix = next((d["value"] for d in reads if "value" in d), None) if check == "판독자 다름" else None
            rows.append({**p, "check": check, **({"fix": fix} if fix else {}), **({"note": man[p["sig"]]["note"]} if man.get(p["sig"], {}).get("note") else {})})
        c["policies"] = sorted(rows, key=lambda p: (p["date"], p["src"]))
    names = sorted(out, key=lambda c: -len(c["name"]))
    for c in out:   # 자회사 배당수입에 비율을 곱한 총환원("수취할 배당수입 6.2조 … 배당수입의 60%") — 원문에 이름이 나온 수집대상 회사가 자회사
        c["subs"] = {}
        for p in c["policies"]:
            body = next((st["text"] for st in c["statements"] if st["rcept_no"] == p["src"]), "") if p["kind"] == "budget" and "배당수입" in (p.get("text") or "") else ""
            sub = next((s for s in names if s is not c and s["name"] in body), None)
            if sub:
                p["sub"] = sub["code"]
                c["subs"][sub["code"]] = {"name": sub["name"], "rounds": [{"decided": r["decided"], "fy": r["fy"], "total": r["total"]} for r in sub["rounds"] if r["decided"] and r["total"]],
                                          "cash": [{"fy": q["fy"], "lo": q["lo"], "said": q["said"]} for q in sub["policies"] if q["kind"] == "cash" and q["slot"] == "연간" and q["lo"]]}
        have = {p["sig"] for p in rows} | set(man)
        c["suggested"] = list({sig: ds[0] for sig, ds in bot.items() if sig not in have and all(d["verdict"] == "빠짐" for d in ds)}.values())   # 판독자만 읽은 사실
        c["human_sigs"] = set(man)
        c["overrides"] = {(d["fy"], d["item"]): float(d["value"]) for d in man.values()
                          if d["verdict"] == "틀림" and "value" in d and not d["item"].startswith("회사 정책")}   # 사람이 고친 재료 값
    by_group = {}
    for c in out:
        if c["group"]:
            by_group.setdefault(c["group"], []).append(c)
    for c in out:   # 같은 기업집단 계열사가 선진화 정관 뒤 처음 치른 종류별 배당 회차 — 날짜 판정의 그룹 사례
        c["group_cases"] = [{"name": s["name"], **r} for s in by_group.get(c["group"], []) if s is not c for t in GROUP
                            if (since := s["charter_since"].get(GROUP[t])) and (r := next((r for r in s["rounds"] if r["type"] == t and r["record"] > since), None))]
    return out

def view(ctx, cut):
    """cut 이전에 공시된 것만 남긴 ctx — 검증·확정 회차 사다리용"""
    v = dict(ctx)
    v["rounds"] = [r for r in ctx["rounds"] if (r["decided"] or r["record"]) < cut]
    v["rec_notices"] = [n for n in ctx["rec_notices"] if n["date"] < cut]
    v["notices"] = [n for n in ctx["notices"] if n["date"] < cut]
    v["agms"] = [a for a in ctx["agms"] if a["rcept"] < cut]
    v["agm_records"] = [d for d in ctx["agm_records"] if d < cut]
    v["charter_since"] = {g: d for g, d in ctx["charter_since"].items() if d < cut}
    v["splits"] = [x for x in ctx["splits"] if x["date"] < cut]
    v["treasury"] = [x for x in ctx["treasury"] if x["known"] < cut]
    v["group_cases"] = [r for r in ctx["group_cases"] if (r["decided"] or r["record"]) < cut]
    v["nfin"] = {k: r for k, r in ctx["nfin"].items() if r["seen"] < cut}
    v["results"] = [x for x in ctx["results"] if x["known"] < cut]
    v["cons"] = [x for x in ctx["cons"] if x["date"] < cut]
    v["earn"] = [e for e in ctx["earn"] if to_date(e["rcept_dt"]) < cut]
    v["statements"] = [p for p in ctx["statements"] if p["date"] < cut]
    v["policies"] = [{**p, "date": s[-1][0], "src": s[-1][1]} for p in ctx["policies"] if (s := [x for x in p["said"] if x[0] < cut])]   # 그때까지 마지막으로 말한 공시가 대표
    v["share_counts"] = {d: x for d, x in ctx["share_counts"].items() if x["dt"] < cut}
    v["years"] = {fy: d for fy, d in ctx["years"].items() if ctx["years_known"][fy] < cut}
    v["subs"] = {k: {**s, "rounds": [r for r in s["rounds"] if r["decided"] < cut], "cash": [q for q in s["cash"] if q["said"][0][0] < cut]} for k, s in ctx["subs"].items()}
    v["spreads"] = {k: q for k, q in ctx["spreads"].items() if to_date(q["date"]) < cut}
    return v

def samples(ctxs):
    """수집대상 전체 표본 — 이사회가 정한 회차의 날짜 간격(qe 기말→기준일 · dec 배당결정→기준일 · agm 주총→기준일, 종류별 일수)과 pay 기준일→지급"""
    s = {"qe": {}, "dec": {}, "pay": {}, "agm": []}
    for c in ctxs:
        agm_by_fy = {a["fy"]: a["date"] for a in c["agms"] if a["regular"]}
        for r in c["rounds"]:
            t = r["type"]
            if r["pay"]:
                s["pay"].setdefault(t, []).append((r["pay"] - r["record"]).days)
            if r["fixed"]:
                continue
            s["qe"].setdefault(t, []).append((r["record"] - r["qe"]).days)
            if r["decided"] and r["decided"] < r["record"]:
                s["dec"].setdefault(t, []).append((r["record"] - r["decided"]).days)
            if t == "결산배당" and r["fy"] in agm_by_fy:
                s["agm"].append((r["record"] - agm_by_fy[r["fy"]]).days)
    return s

def since_of(r, date):
    """정책을 회사가 처음 정한 때(판독이 읽은 decided) — 날짜면 그날(월까지면 1일), "이전"이면 이 공시보다 앞(공시일 하루 전), 없으면 이 공시가 정함"""
    d = r.get("decided") or ""
    if d[:4].isdigit():
        return datetime.date(int(d[:4]), int(d[5:7] or 1) if len(d) >= 7 else 1, int(d[8:10]) if len(d) >= 10 else 1)
    return date - datetime.timedelta(days=1) if d else date

def policy(ctx, fy):
    """사업연도 fy 에 걸린 정책 줄 {(kind, slot, base): 줄} — 같은 칸은 사람 줄 > 리서치 줄이 이기고, 그다음 회사가 처음 정한 때(since)가 늦은 것 —
    해마다 내는 보고서가 옛 정책을 다시 적어도 새 정책을 못 덮음(같은 때면 공시가 늦은 것, 같은 날이면 접수번호 뒤 = 정정).
    상한만 있는 줄("최대 배당성향 40%", "현금배당 최대 110조")은 하한 줄과 칸을 다투지 않음(따로 칸) — 둘 다 회사가 약속한 끝"""
    rows = sorted((p for p in ctx["policies"] if p["fy"][0] <= fy <= p["fy"][1] and (p.get("lo") is not None or p.get("hi") is not None)),
                  key=lambda p: (p["by"].startswith("사람"), p["by"].startswith("리서치"), p.get("since", p["date"]), p["date"], p["src"]))
    return {(p["kind"], p["slot"], p["base"] + ("|상한" if p.get("lo") is None else "")): p for p in rows}

def evidence(ctx, fy):
    """이 사업연도에 결산배당이 있다고 볼 근거(문장) — 작년 결산배당, 회사 정책(배당을 할지 검토 중이면 그렇다고 붙임 — 가능성도 버리지 않음), 연간 컨센 DPS. 없으면 """""
    last, pol, c = dps_of(ctx, fy - 1, 4), policy(ctx, fy), cons_of(ctx, fy, "dps")
    p = max(pol.values(), key=lambda p: p["date"]) if pol else None
    po = ctx["years"].get(fy - 1, {}).get("payout", 0)
    return (f"작년({fy - 1}) 결산배당 {last:,}원" if last else f"작년({fy - 1}) 배당함(연간 {annual_dps(ctx, fy - 1):,.0f}원 · 배당성향 {po:g}%)"
            if last is None and (annual_dps(ctx, fy - 1) or po > 0)
            else f"{iso(p['date'])} {p['title']}" + (" — 배당 실시 검토 중" if p.get("strength") == "검토" else "") if p else f"{iso(c['date'])} 연간 컨센 DPS {c['dps']:,}원" if c else "")

def cash_share(ctx, fy):
    """총주주환원(배당 + 자사주) 중 현금배당 비율 — 한 공시 안에서 그해 현금·자사주(또는 총환원·자사주) 금액을 나눠 밝혔을 때만
    그 비율(가장 최근 공시, 자사주는 처음 나온 금액 — 뒤 금액은 그 안의 나눔일 수 있음) → (비율, 근거, 그 공시 접수번호), 안 밝혔으면 (None, "", "")"""
    by_src = {}
    for p in ctx["policies"]:
        if p["fy"][0] <= fy <= p["fy"][1] and p["kind"] in ("cash", "budget", "buyback") and p["slot"] == "연간" and p["lo"]:
            by_src.setdefault(p["src"], {}).setdefault(p["kind"], p)
    for g in sorted(by_src.values(), key=lambda g: max(p["date"] for p in g.values()), reverse=True):
        bb = g.get("buyback")
        if bb and g.get("cash"):
            return g["cash"]["lo"] / (g["cash"]["lo"] + bb["lo"]), f"{iso(bb['date'])} 회사가 밝힌 {fy} 현금 {g['cash']['lo'] / 1e8:,.0f}억·자사주 {bb['lo'] / 1e8:,.0f}억", bb["src"]
        if bb and g.get("budget") and g["budget"]["lo"] > bb["lo"]:
            b = g["budget"]["lo"]
            return (b - bb["lo"]) / b, f"{iso(bb['date'])} 회사가 밝힌 총환원 {b / 1e8:,.0f}억 중 자사주 {bb['lo'] / 1e8:,.0f}억", bb["src"]
    return None, "", ""

def for_date(ctx, t, fy, q):
    """한 회차의 날짜 재료 — 이번 회차 공시(기준일 안내·공고), 같은 종류 지난 회차, 정관·결정기관, 주총, 실적발표 예정일"""
    g, qe = GROUP[t], quarter_end(fy, q, ctx["acc"])
    season_end = qe + datetime.timedelta(days=SEASON_DAYS[t])
    past = [r for r in ctx["rounds"] if r["type"] == t]
    last = past[-1] if past else None
    since = ctx["charter_since"].get(g)
    kinds = (t,) if t == "결산배당" else ("분기배당", "중간배당")   # 'N분기 배당' 안내는 그 분기의 분기·중간배당 회차 모두에 해당
    regular = [a for a in ctx["agms"] if a["regular"]] if t == "결산배당" else []
    pre = [to_date(e["expected_date"]) for e in ctx["earn"] if e.get("period_end") == qe.isoformat()]
    ir = [to_date(e["expected_date"]) for e in ctx["earn"] if e.get("src") == "IR" and qe < to_date(e["expected_date"]) <= qe + datetime.timedelta(days=100)]
    lo = qe - datetime.timedelta(days=31)
    v = {"t": t, "fy": fy, "q": q, "qe": qe, "season_end": season_end, "season_days": SEASON_DAYS[t],
         "notice": next((n for n in reversed(ctx["notices"]) if n["div_type"] in kinds and (n["fy"], n["q"]) == (fy, q)), None),
         "ann_rec": next((n for n in reversed(ctx["rec_notices"]) if n["div_type"] in ("", t) and qe <= n["record"] <= season_end), None),
         "last": last, "before": next((r for r in reversed(past) if (r["fy"], r["q"]) != (fy, q)), None),
         "same_q": next((r for r in reversed(past) if r["q"] == q), None),
         "case": next((r for r in reversed(past) if since and r["record"] > since), None),
         "charter": ctx["charter"].get(g), "since": since, "pending": ctx["charter_pending"],
         "pend": (ctx["charter_pending"].get("block") or {}).get(g) == "O",
         "organ": ctx["organ"].get(g, ""), "report": ctx["policy_report"],
         "agm": next((a for a in reversed(regular) if a["fy"] == fy), None),
         "prev_agm": next((a for a in reversed(regular) if last and a["fy"] == last["fy"]), None),
         "announce": min(pre) if pre else min(ir) if ir else None,
         "div_rec": any(lo < n["date"] <= qe for n in ctx["rec_notices"]), "agm_rec": any(lo < d <= qe for d in ctx["agm_records"]),
         "group": ctx["group"], "group_cases": sorted((r for r in ctx["group_cases"] if r["type"] == t), key=lambda r: r["record"])}
    on = lambda r: (f"{r['fy']} Q{r['q']} 기준일 {iso(r['record'])} — {'결산기말·분기말' if r['fixed'] else '이사회가 따로 정함'}" if r else "",
                    "있음" if r else "없음", (DART_VIEW + r["rcept_no"] if r["rcept_no"] else r["src"]) if r else "")
    day = lambda d: (iso(d), "있음") if d else ("", "없음")
    ch, n, a = v["charter"], v["notice"], v["ann_rec"]
    rows = [("결산월", f"{ctx['acc']}월", "있음" if ctx["acc_known"] else "모름", "" if ctx["acc_known"] else "결산월 조회 실패 — 12월로 가정"),
            ("정관 기준일", ("이사회가 정할 수 있음" if ch["v"] == "O" else "결산기말·분기말 고정" if ch["v"] == "X" else ch["v"][:80]) if ch else "",
             "있음" if ch else "없음", ch["src"] if ch else ""),
            ("선진화 정관 시점", *day(since), ""),
            ("정관 기준일 변경 안건", f"{v['pending']['date']} 주총" if v["pending"] else "", "있음" if v["pending"] else "없음", ""),
            ("배당 결정기관", v["organ"], "있음" if v["organ"] else "없음", v["report"]),
            ("기준일 안내 자율공시", (iso(n["date"]) + (f" · {n['hint']} 이후" if n["hint"] else "")) if n else "", "있음" if n else "없음",
             DART_VIEW + n["rcept_no"] if n else ""),
            ("기준일 공고", f"기준일 {iso(a['record'])}" if a else "", "있음" if a else "없음", f"{iso(a['date'])} 공고" if a else ""),
            ("직전 같은 배당", *on(last)),
            ("작년 같은 분기", *on(v["same_q"])),
            ("정관 바꾼 뒤 같은 배당", *on(v["case"])),
            ("그룹 계열사 정관 바꾼 뒤 첫 같은 배당", " · ".join(f"{r['name']} {iso(r['record'])}({'기말' if r['fixed'] else '이사회 지정'})" for r in v["group_cases"]),
             "있음" if v["group_cases"] else "없음", f"공정위 기업집단 {v['group']}" if v["group"] else "공정위 공시대상기업집단 아님"),
            ("실적발표 예정일", *day(v["announce"]), "결산실적 예고·IR")]
    if t == "결산배당":
        rows += [("이번 회차 정기주총", *day(v["agm"] and v["agm"]["date"]), ""), ("직전 회차 정기주총", *day(v["prev_agm"] and v["prev_agm"]["date"]), ""),
                 ("기말 직전 한 달 명부폐쇄", f"배당 기준일 공고 {'있음' if v['div_rec'] else '없음'} · 주총 명부폐쇄 {'있음' if v['agm_rec'] else '없음'}", "있음", "")]
    return {"v": v, "table": [{"item": i, "value": val, "status": st, "check": "자동", "src": src, "sig": f"{i}|{val}"} for i, val, st, src in rows]}

def for_year(ctx, fy, today):
    """회사 × 사업연도 금액 재료 — 회차(예상 기준일)와 상관없는 것만, 종목·사업연도마다 한 번. 재무 숫자는 네이버 기업분석.
    habit = 배당 이력 방식(불규칙·고정·이익 연동·유지, 문서 2부 이력 방식 표) — 특별배당을 뺀 연간 DPS(KIND, 사업연도 말 주식 기준 분할 보정 — 비율만 봄)·지배순이익 이력으로 정함"""
    cons = ctx["nfin"].get("컨센", {}).get("v", {})
    pol = policy(ctx, fy)
    share, share_txt, share_src = cash_share(ctx, fy)
    now = {}
    for k, r in pol.items():   # 자회사 배당수입 연동 총환원 — 수입 중 올해(사업연도 안에 자회사가 정한 배당) 들어온 몫 = 자회사 올해 정한 배당 총액 ÷ 자회사가 밝힌 올해 현금배당 총액
        s = ctx["subs"].get(r.get("sub"))
        aim = s and max((q for q in s["cash"] if q["fy"] == [fy, fy]), key=lambda q: q["said"][-1][0], default=None)
        if aim:
            got = sum(x["total"] for x in s["rounds"] if x["fy"] == fy and x["decided"].year == fy)
            now[k] = {"now": min(got / aim["lo"], 1), "now_txt": f"{s['name']} {fy}년 안에 정한 배당 {got / 1e12:,.1f}조 ÷ 밝힌 {fy} 현금 {aim['lo'] / 1e12:,.1f}조"}
    c_dps = cons_of(ctx, fy, "dps")
    p, p_txt = paid(ctx, fy)
    h = {f: regular_dps(ctx, f) / share_factor(ctx["splits"], quarter_end(f, 4, ctx["acc"]), quarter_end(fy, 4, ctx["acc"])) for f in range(fy - 6, fy)}
    ni_by = {f: owner_ni(ctx, f)[0] for f in range(fy - 6, fy)}
    last3 = [h[y] for y in range(fy - 3, fy)]
    up = [y for y in range(fy - 5, fy) if (ni_by.get(y) or 0) > 0 and (ni_by.get(y - 1) or 0) > 0 and ni_by[y] > LINK_UP * ni_by[y - 1]]
    habit = ({"method": "불규칙"} if not all(h[y] for y in range(fy - 4, fy)) else {"method": "고정"} if max(last3) <= min(last3) * FIXED_BAND
             else {"method": "이익 연동"} if len(up) >= LINK_TIMES and sum(h[y] > h[y - 1] for y in up) >= LINK_SHARE * len(up) else {"method": "유지"})
    hd = ctx["high_div"].get(fy - 1)
    said = max((p for p in ctx["policies"] if p["kind"] == "hd_keep" and p["fy"][0] <= fy <= p["fy"][1]), key=lambda p: p["date"], default=None)   # 회사가 올해 고배당 요건을 지킬지 밝힌 말(리서치·사람 줄)
    last_total = (ctx["years"].get(fy - 1) or {}).get("total")   # 작년 현금배당 총액(KIND, 특별 포함) — 10% 증가 요건은 총액 기준(2025 지정 474곳 중 444곳이 총액 증가율과 일치, 주당은 256곳)
    return {"hd": {**hd, "total": last_total} if hd and hd["known"] <= today and last_total else None, "hd_said": said and {"on": said["on"], "sig": said["sig"], "check": said["check"], "grade": said.get("title", ""), "why": f"{iso(said['date'])} {said.get('title', '')} — {(said.get('text') or '')[:90]}"}, "fy": fy, "pol": pol, "now": now, "ni_by": ni_by, "habit": habit,
            "sep": net_income(ctx, fy, "별도"), "cons": cons, "cons_n": cons.get("기관수", 0),
            "cons_dps": c_dps, "cons_q": [x for x in ctx["cons"] if "quarter" in x],
            "share": share, "share_txt": share_txt, "share_src": share_src,
            "last_final": dps_of(ctx, fy - 1, 4), "paid": p or 0, "paid_known": p is not None,
            "paid_txt": p_txt, "paid_reg": (p or 0) - sum(r["special"] for r in ctx["rounds"] if r["fy"] == fy and r["type"] != "결산배당"),   # 이미 정한 배당 중 정규 몫 — 정규 기준 값(이력)에서 뺌
            "special_seen": any(r["special"] for r in ctx["rounds"]),
            "evidence": evidence(ctx, fy), "asof": today}

def for_amount(ctx, t, fy, rec, today, year):
    """한 회차의 금액 재료 = 사업연도 재료(year = for_year) + 회차 재료(주식 수·분할 보정은 예상 기준일 rec 기준). 회차 원본은 넘기지 않고 쓸 사실만 여기서 정함.
    순이익은 지배순이익(ni, facts.owner_ni) 하나 — EPS 는 ni ÷ 주식 수(사람이 고친 값 반영 뒤).
    시장 재료(m — 배당 컨센·선물 스프레드)는 우리 배당 재료(v)에 안 넣음 — 회차 나누기에 필요한 칸(ROUND_KEYS)만 둘이 같이 가짐"""
    sh, sh_txt = shares(ctx, rec)
    ni, ni_txt, ni_guess = owner_ni(ctx, fy, sh)
    (sep, sep_txt, _, sep_guess), cons, pol = year["sep"], year["cons"], year["pol"]
    ahead = [m for m in ctx["treasury"] if today < m["date"] <= rec]   # 예상 기준일까지 남은 자사주 신고 수량(기간 끝에 넣음)
    rounds = [{**r, "adj": share_factor(ctx["splits"], r["record"], rec)} for r in ctx["rounds"]]
    ex_of = lambda record: to_date(t_minus(iso(record), 1))
    exp = lambda ym: expiry_of(int(ym[:4]), int(ym[4:]))
    ex = ex_of(rec)
    code, sq = next(((c, q) for c, q in ctx["spreads"].items() if q["spot"] and q["rate"] is not None), (None, None))   # 차월물 − 근월물 스프레드(종목마다 하나)
    qt = sq["quote"] if sq else {}
    price, how = (qt["price"], "체결가") if qt.get("volume") else (qt["ask"], "매도호가") if qt.get("ask_qty") else (None, "")
    spread = None
    if price is not None:
        day = to_date(sq["date"])
        spread = {"code": code, "near": sq["near"], "far": sq["far"], "date": sq["date"], "at": sq["at"], "volume": qt.get("volume") or 0,
                  "price": price, "how": how, "spot": sq["spot"], "rate": sq["rate"], "rate_day": sq["rate_day"], "inside": exp(sq["near"]) < ex <= exp(sq["far"]),
                  "days_near": (exp(sq["near"]) - day).days, "days_far": (exp(sq["far"]) - day).days, "days_ex": (ex - day).days,
                  "others": sum(int(r["dps"]) for r in rounds if r["dps"] and r["record"] != rec and exp(sq["near"]) < ex_of(r["record"]) <= exp(sq["far"]))}
    regular = [{**r, "dps": int(r["dps"]) - r["special"]} for r in rounds if r["dps"] and int(r["dps"]) > r["special"]]   # 회차의 정규 몫
    now_reg = [r for r in regular if r["fy"] == fy and r["type"] != "결산배당"]
    reg_last = next((r for r in reversed(regular) if r["type"] == t), None)
    last_adj = share_factor(ctx["splits"], quarter_end(fy - 1, 4, ctx["acc"]), rec)
    reg_now = max(now_reg, key=lambda r: r["q"], default=None)
    done = max((r["q"] for r in rounds if r["fy"] == fy and r["dps"]), default=0)
    v = {**{k: x for k, x in year.items() if k not in MARKET}, "t": t, "sep": sep, "sep_txt": sep_txt, "ni": ni, "ni_txt": ni_txt,
         "prev_adj": last_annual(ctx, fy, rec), "last_adj": last_adj,
         "reg_now": reg_now, "reg_last": reg_last,
         "left": max(len({q for q in {r["q"] for r in rounds if r["fy"] == fy - 1 and r["dps"]} | {4}
                          | ({1, 2, 3} if any(r["fy"] == fy and r["q"] == 1 and r["dps"] and r["type"] != "결산배당" for r in rounds) else set())
                          if q > done}), 1),   # 남은 회차 = 작년 회차 + 올해 1분기부터 시작한 분기배당(2·3분기) 중 아직 안 정한 것
         "last_dps": next((int(r["dps"]) for r in reversed(rounds) if r["dps"]), 0), "shares": sh,
         "q_next": next((int(r["dps"]) / r["adj"] for r in reversed(regular) if r["type"] != "결산배당"), 0),   # 남은 분기·중간 예상 = 직전 분기·중간 정규 금액 유지
         "policy": {k: {**r, "adj": (a := share_factor(ctx["splits"], r["date"], rec)), **({"lo": r["lo"] and r["lo"] / a, "hi": r["hi"] and r["hi"] / a} if k[0] == "dps" else {}),
                        **year["now"].get(k, {})} for k, r in pol.items()}}   # 주당 금액 정책은 그 뒤 분할·병합을 여기서 한 번 보정
    m = {**{k: year[k] for k in MARKET}, "spread": spread}
    fixed = {item: val for (f, item), val in ctx["overrides"].items() if f == fy}
    for item, val in fixed.items():   # 사람이 확인 목록에서 고친 값이 자동 값을 대신함
        for k in OVERRIDE[item]:
            (m if k in m else v)[k] = {"date": datetime.date.today(), "dps": val} if k == "cons_dps" else val
    if "현금 몫(총환원 중 배당)" in fixed:
        v["share_src"], v["share_txt"] = "사람", "사람(확인 목록)"
    m.update({k: v[k] for k in ROUND_KEYS})
    v["eps"] = v["ni"] / v["shares"] if v["ni"] is not None and v["shares"] else 0
    v["sep_eps"] = v["sep"] / v["shares"] if v["sep"] and v["sep"] > 0 and v["shares"] else 0
    v["eps_txt"] = f"{v['ni_txt'] or '사람이 고친 값'} ÷ {v['shares'] / 1e8:,.2f}억주" if v["eps"] else ""
    v["guess"] = {item: why for item, why in (   # 재료 중 아직 확정이 아닌 것(예상분) — 이 재료에 기댄 금액은 [예상]
        ("올해 지배순이익", ni_guess), ("올해 별도 순이익", sep_guess),
        ("주식 수", f"예상 기준일까지 남은 자사주 신고 {abs(sum(a['delta'] for a in ahead)):,.0f}주를 기간 끝에 넣음" if ahead else "")) if why and item not in fixed}
    def row(item, value, status, src="", check="자동", sig=""):
        sig = sig or f"{item}|{value}"   # 값이 바뀌면 열쇠도 바뀌어 다시 확인
        man = item in fixed or sig in ctx["human_sigs"]
        return {"item": item, "value": value, "status": "있음" if item in fixed else status, "check": "사람 확인" if man else check,
                "src": "사람(확인 목록)" if item in fixed else src, "sig": sig}
    c_dps, ni, eps, sh, share, known_p = m["cons_dps"], v["ni"], v["eps"], v["shares"], v["share"], year["paid_known"]
    table = [
        row("올해 지배순이익", f"{ni / 1e8:,.0f}억" + (f"(주당 {eps:,.0f}원)" if eps else "") if ni is not None else "", "있음" if ni is not None else "모름", ni_txt),
        row("올해 별도 순이익", f"{sep / 1e8:,.0f}억" if sep is not None else "", "있음" if sep is not None else "모름", sep_txt),
        row("작년 연간 DPS", f"{v['prev_adj']:,.0f}원" if v["prev_adj"] else "", "있음" if v["prev_adj"] else "없음", "KIND 배당정보·공시 회차"),
        row("작년 고배당기업", f"{fy - 1} 지정(배당성향 {v['hd']['payout']:g}%·증가 {v['hd']['growth']:g}%) · {fy - 1} 현금배당 총액 {v['hd']['total'] / 1e8:,.0f}억"
            if v["hd"] else "", "있음" if v["hd"] else "없음", "KIND 고배당기업 현황 · KIND 배당정보(특별 포함 총액)"),
    ] + ([row("회사가 밝힌 고배당 유지", ("유지" if v["hd_said"]["on"] else "포기") if v["hd_said"] else "근거 없음", "있음", v["hd_said"]["why"] if v["hd_said"] else "리서치 — 유지 의지를 밝힌 공시·발언 못 찾음",
              v["hd_said"]["check"] if v["hd_said"] else "자동", v["hd_said"]["sig"] if v["hd_said"] else "")] if v["hd"] else []) + [
        row("작년 결산 몫", f"{v['last_final']:,.0f}원" if v["last_final"] else "", "있음" if v["last_final"] else "안 함" if v["last_final"] == 0 else "모름",
            "결산 공시 회차·KIND 배당정보"),
        row("올해 이미 정한 배당", f"{v['paid']:,.0f}원" if known_p else "", "있음" if known_p else "모름", year["paid_txt"]),
        row("주식 수", f"{sh / 1e8:,.2f}억주" if sh else "", "있음" if sh else "없음", sh_txt),
    ]
    mtable = [
        row("스프레드 시세", f"{spread['near'][2:]}-{spread['far'][2:]} {spread['how']} {spread['price']:,.0f}원 · 거래 {spread['volume']:,.0f}계약 · 기초자산 {spread['spot']:,.0f}원 · 금리 {spread['rate']:g}%"
            if spread else "", "있음" if spread else "없음", f"시세 허브 {spread['date']} {spread['at']} · 금리 고시 {spread['rate_day']}" if spread
            else "배당락일이 근월물·차월물 만기 사이가 아님" if not sq else "차월물 − 근월물 스프레드에 오늘 체결·양쪽 호가 없음"),
        row("연간 컨센 DPS", f"{c_dps['dps']:,.0f}원" if c_dps else "", "있음" if c_dps else "없음", f"네이버 {iso(c_dps['date'])}" if c_dps else "네이버"),
        row("컨센 기관 수", f"{m['cons_n']}곳" if cons else "", "있음" if cons else "없음", f"네이버 기업분석 {cons['기준일']}" if cons else "네이버 기업분석"),
    ]
    if any(k[0] in ("return", "budget") for k in pol):
        table.append(row("현금 몫(총환원 중 배당)", f"{share:.0%}" if share is not None else "", "있음" if share is not None else "없음", v["share_txt"]))
    for r in pol.values():
        fx = r.get("fix") and {k: r["fix"][k] for k in ("kind", "slot", "lo", "hi", "fy")}   # 판독자가 고쳐 읽은 값
        table.append({**row("회사 정책", policy_text([r]), "의심" if r["check"] == "판독자 다름" else "있음",
                            f"{iso(r['date'])} {r.get('title', '')} — {r.get('text', '')[:80]}", r["check"], r["sig"]),
                      **({"fix": fx, "fix_text": policy_text([fx])} if fx else {})})
    for r in table:
        r.update({"guess": v["guess"][r["item"]]} if r["item"] in v["guess"] else {})
    return {"v": v, "table": table, "m": m, "mtable": mtable}

def to_round(x, value, regular=False):
    """연간 값 → 이번 회차 금액(회차 나누기, 이미 정한 배당을 빼는 유일한 곳). 결산 = 연간 − 올해 이미 정한 배당 − 남은 분기·중간 예상(직전 분기·중간 금액 유지),
    분기·중간 = (연간 − 이미 정한 배당) ÷ 남은 회차 수. regular = 정규 기준 값(성향)이라 이미 정한 배당 중 정규 몫만 뺌, 아니면 특별 포함 총액"""
    paid = x["paid_reg"] if regular else x["paid"]
    return value - paid - (x["left"] - 1) * x["q_next"] if x["t"] == "결산배당" else (value - paid) / x["left"]
