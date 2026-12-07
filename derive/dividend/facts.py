# -*- coding: utf-8 -*-
"""배당 사실 — 저장소 → 종목별 사실(공시 회차·분할·정관 이력·주총·예고·실적발표 예정·회사 말·연간 배당(KIND)·재무제표). 공시 원문 그대로, 사람 판정·추정 없음"""
import datetime, calendar, statistics, re
from core import store, universe, futures
from core.krx_cal import to_date, iso, ymd, days_ago, days_between
from derive import earn_sched

# ── 회차 — 배당 하나 = 종목 · 배당종류 · 사업연도 · 분기 ──
TYPE_QUARTERS = {"분기배당": (1, 2, 3), "중간배당": (2,), "결산배당": (4,)}
GROUP = {"결산배당": "결산", "중간배당": "분기중간", "분기배당": "분기중간"}   # 정관 기준일 표의 칸
SEASON_DAYS = {"결산배당": 123, "중간배당": 92, "분기배당": 92}   # 결산기말·분기말 뒤 이만큼 안에 그 회차 공시가 나옴

def quarter_end(fy, q, acc):
    m, y = acc - 3 * (4 - q), fy
    if m <= 0:
        m, y = m + 12, y - 1
    return datetime.date(y, m, calendar.monthrange(y, m)[1])

def slot_of(t, ref, acc, record=None, upcoming=False):
    """배당 한 건이 몇 사업연도 몇 분기 몫인지 — 기준일이 그 종류의 분기말이면 그 분기. 예고(upcoming)는 ref 뒤 첫 분기말.
    아니면 결산은 ref 직전 결산기말(지난 사업연도 몫), 분기·중간은 ref 가 든 사업연도에서 ref 직전 분기말(아직 없으면 그 해 첫 분기 —
    이사회가 반기말 전에 중간배당을 정하면 그 해 몫, 3분기보고서 누적도 그렇게 셈). ref = 결의일(없으면 기준일)·공고일 등"""
    cands = [(fy, q, quarter_end(fy, q, acc)) for fy in range(ref.year - 1, ref.year + 2) for q in TYPE_QUARTERS[t]]
    same = [c for c in cands if c[2] == record]
    if same:
        return same[0]
    if upcoming:
        return min((c for c in cands if c[2] >= ref), key=lambda c: c[2])
    if t == "결산배당":
        return max((c for c in cands if c[2] < ref), key=lambda c: c[2])
    fy = next(fy for fy in range(ref.year - 1, ref.year + 2) if ref <= quarter_end(fy, 4, acc))
    mine = [c for c in cands if c[0] == fy]
    return max((c for c in mine if c[2] <= ref), key=lambda c: c[2], default=min(mine, key=lambda c: c[2]))

SAME_ROUND_GAP = 31

def assemble(entries, acc):
    """배당결정·기준일 공고 → 공시 회차. 접수 순으로 돌아 같은 회차는 나중 공시(정정)가 이긴다.
    같은 회차 = 같은 배당종류·사업연도·분기(정정으로 기준일이 바뀌어도 한 건). 배당종류를 못 읽은 공시는 같은 기준일 회차에 붙인다.
    반환: 회차마다 {code, name, market, div_type, record_date, per_share, pay_date,
    decided(첫 배당결정 접수일 ISO, 없으면 ""), rcept_no(최근 배당결정, 없으면 기준일 공고), rcept_dt(최근 접수일),
    note(「기타 투자판단」 정책 문장), total(배당금총액 원)}"""
    merged = {}
    def key_of(e, decided):
        t, rec = e["div_type"], e["record_date"]
        if t not in TYPE_QUARTERS:
            same = [k for k, r in merged.items() if r["record_date"] == rec]
            if len(same) == 1:
                return same[0]
        if t not in TYPE_QUARTERS or not rec:
            return (t, rec)
        rd, dec = to_date(rec), to_date(decided)
        fy, q, _ = slot_of(t, dec if dec and dec < rd else rd, acc, rd)
        old = merged.get((t, fy, q), {}).get("record_date")
        if old and days_between(old, rec) > SAME_ROUND_GAP:
            return (t, rec)   # 배당종류를 잘못 읽은 다른 회차 — 정정은 기준일을 한 달 넘게 옮기지 않음
        return (t, fy, q)
    order = sorted(entries, key=lambda e: (e["kind"] != "decision", e["rcept_dt"], e["rcept_no"]))
    for e in order:
        if e["kind"] == "record" and not e.get("record_date"):
            continue
        dec = e["kind"] == "decision"
        r = merged.setdefault(key_of(e, iso(e["rcept_dt"]) if dec else None),
                              {"code": e["code"], "name": e["name"], "market": e["market"], "div_type": "",
                               "per_share": "", "record_date": "", "pay_date": "", "decided": "", "rcept_no": e["rcept_no"], "rcept_dt": "",
                               "note": [], "total": 0, "in_kind": False})
        r["div_type"] = e["div_type"] if e.get("div_type") in TYPE_QUARTERS else r["div_type"] or e.get("div_type") or ""
        r["rcept_dt"] = max(r["rcept_dt"], e["rcept_dt"])
        if e.get("record_date"):
            r["record_date"] = e["record_date"]
        if dec:
            r["per_share"] = e.get("per_share") or r["per_share"]
            r["pay_date"] = e.get("pay_date") or r["pay_date"]
            r["note"] = e.get("note") or r["note"]
            r["total"] = e.get("total") or r["total"]
            r["in_kind"] = e.get("in_kind", False)
            r["decided"] = r["decided"] or iso(e["rcept_dt"])
            r["rcept_no"] = e["rcept_no"]
    return [r for r in merged.values() if r["record_date"]]

DOC_KINDS = ("decision", "record", "notice", "split", "stock_div", "exdiv", "agm_call", "agm_result", "plan", "return_plan")
RESULT_KINDS = {"prelim": "잠정실적 공시", "pnl_change": "손익구조 변경 공시"}   # 실적 사실(facts)을 내는 공시 종류 — ingest/parsers/earnings
DAY = datetime.timedelta(days=1)
POLICY_DAYS = 400
POLICY_YEARS = 3   # 사업연도를 안 밝힌 정책 줄 = 공시한 해부터 3개 사업연도 (밸류업·중기 정책 기간)

NOTICE_LOOKBACK_DAYS = 45
SPECIAL_MULT = 2
AGM_DAYS = 90   # 상법상 정기주총 기한(결산 뒤 3개월) — 연간 배당 공개일을 모를 때

def spiked(prior, v):
    """튄 값인가 — 그 전 값들 중앙의 SPECIAL_MULT 배 넘음 (특별배당·일회성 이익 판정 한 곳)"""
    return bool(prior) and v > SPECIAL_MULT * statistics.median(prior)

def share_factor(splits, a, b):
    """a 날짜 주식 1주가 b 날짜에 몇 주인지 — 그 사이 효력이 난 분할·병합 배수의 곱"""
    f = 1.0
    for x in splits:
        if a < x["effective"] <= b:
            f *= x["factor"]
    return f

def context(stock, entries, policy, acc, agm_records):
    """한 종목의 회차·정관·결정기관·예고·주총·계획을 판정에 쓰는 모양으로"""
    acc_known = acc is not None
    acc = acc or 12
    corp = market = ""
    rec_notices, notices, agms, statements, splits, exdivs = [], [], [], [], [], []
    for e in sorted(entries, key=lambda x: (x["rcept_dt"], x["rcept_no"])):
        corp, market = e.get("name") or corp, e.get("market") or market
        k, rd = e["kind"], to_date(e["rcept_dt"])
        if k in ("split", "stock_div") and e.get("effective"):   # 주식배당도 주식 수 배수(분할과 같은 모양)
            sp = {"date": rd, "effective": to_date(e["effective"]), "factor": e["factor"]}
            splits = [x for x in splits if not (x["factor"] == sp["factor"] and abs((x["effective"] - sp["effective"]).days) <= 120)] + [sp]
        elif k == "exdiv" and e.get("ex_date"):
            exdivs.append({"date": rd, "ex_date": e["ex_date"], "reason": e.get("reason", ""), "rcept_no": e["rcept_no"]})
        elif k == "record" and e.get("record_date"):
            rec_notices.append({"date": rd, "record": to_date(e["record_date"]), "div_type": e.get("div_type", "")})
        elif k == "notice" and e.get("is_div"):
            t = e["div_type"]
            fy, q = e.get("fyq") or slot_of(t, rd - datetime.timedelta(days=NOTICE_LOOKBACK_DAYS), acc, upcoming=True)[:2]
            hint = next((m for m in e.get("months", []) if m > rd.strftime("%Y-%m")), "")
            notices.append({"date": rd, "div_type": t, "fy": fy, "q": q, "hint": hint, "title": e.get("title", ""), "rcept_no": e["rcept_no"]})
        elif k in ("agm_call", "agm_result") and e.get("agm_date"):
            agms.append({"date": to_date(e["agm_date"]), "kind": k, "rcept": rd, "charter": e.get("charter"),
                         "regular": e.get("regular", False), "rejected": e.get("rejected", False)})
        elif k in ("plan", "return_plan") and (e.get("lines") or e.get("rows") or e.get("policy") or e.get("text")):
            statements.append({"date": rd, "kind": k, "title": e.get("subject") or e.get("title", ""), "rcept_no": e["rcept_no"],
                               "lines": e.get("lines", []), "text": e.get("text", ""),
                               "rows": [{**r, "regular": REGULAR.get(r.get("regular"), r.get("regular"))} for r in e.get("policy", [])],
                               "high_div": [r for r in e.get("rows", []) if r.get("kind") == "high_div"]})

    filings = assemble([{**e, "div_type": e.get("div_type") or ""} for e in entries if e["kind"] in ("decision", "record")], acc)
    rounds = []

    def add(t, record, decided, **rest):
        fy, q, qe = slot_of(t, decided if decided and decided < record else record, acc, record)
        rounds.append({"type": t, "fy": fy, "q": q, "qe": qe, "record": record, "decided": decided, **rest})
    for r in filings:
        if not r["decided"] or r["div_type"] not in TYPE_QUARTERS or r["in_kind"]:   # 현물배당은 현금배당 회차가 아님(지수에서 배당락으로 안 빠짐)
            continue
        add(r["div_type"], to_date(r["record_date"]), to_date(r["decided"]), dps=r["per_share"], pay=to_date(r["pay_date"]), src="공시", rcept_no=r["rcept_no"],
            note=r["note"], total=r["total"])
    seen = {(r["type"], r["record"]) for r in rounds}
    for t, decided, record in (policy or {}).get("rows", []):
        record, decided = to_date(record), to_date(decided)
        if decided and record and decided < record - datetime.timedelta(days=180):
            continue   # 회사 표 오기(확정일이 기준일보다 반년 넘게 앞섬 — 예: 2025-02-06 → 2026-02-28) — 어느 날짜가 틀렸는지 모름
        if record and (t, record) not in seen:
            add(t, record, decided, dps="", pay=None, src="정기보고서 표", rcept_no="", note=[], total=0)
            seen.add((t, record))
    rounds.sort(key=lambda r: r["record"])
    tells = {(row["fy"][0], row["slot"], row["what"], row["lo"]): (st["date"], row) for st in statements for row in st["rows"]
             if row["what"] in ("총액", "주당") and row["cash"] == "배당" and row["regular"] == "특별" and row.get("lo") and row["fy"][0]}   # 회사가 밝힌 특별 몫 금액(같은 내용 여러 공시는 하나) — 정규를 합친 금액(합계)은 몫을 몰라 안 씀
    for r in rounds:
        r["fixed"] = r["record"] == r["qe"]
        r["amount_first"] = bool(r["decided"] and r["decided"] < r["record"])
        prior = list((int(x["dps"]) - x["special"]) / share_factor(splits, x["record"], r["record"]) for x in rounds
                       if x["type"] == r["type"] and x["record"] < r["record"] and x["dps"])   # 같은 종류 지난 회차의 정규 몫
        dps = int(r["dps"]) if r["dps"] else 0
        said = next((int(m.group(1).replace(",", "")) for n in r["note"] if (m := re.search(r"([\d,]+)원\)?\s*이\s*특별배당", n))), None)
        tell = dps and next((k for k, (d, row) in tells.items() if k[0] == r["fy"] and (r["type"].startswith(row["slot"]) or row["slot"] == "연간") and d <= (r["decided"] or r["record"])), None)
        row = tell and tells.pop(tell)[1]
        stated = min(dps, said if said is not None else dps if any("특별배당" in n for n in r["note"]) else row["lo"] if row and row["what"] == "주당"
                     else row["lo"] * dps / r["total"] if row and r["total"] else 0)   # 회사가 밝힌 주당 특별배당 — 비고의 금액 > 비고가 회차 전부라 함 > 계획 공시의 특별 몫
        r["special"] = max(stated, dps - prior[-1]) if r["type"] != "결산배당" and spiked(prior, dps - stated) else stated   # 남은 몫이 분기·중간 패턴을 벗어나면 직전 정규 몫을 넘는 만큼 특별(결산 큰 인상은 2024 결산 2배 인상 24회 중 17회 다음 해 유지라 정규)
    for a in agms:
        a["fy"] = slot_of("결산배당", a["date"], acc)[0]

    charter_cands = {"결산": [], "분기중간": []}
    seen_v = {"결산": [], "분기중간": []}
    for h in (policy or {}).get("charter_hist", []):
        for g, v in h["charter"].items():
            if v in ("O", "X"):
                seen_v[g].append((to_date(h["date"]), v))
    if policy and policy.get("charter"):
        for g, v in policy["charter"].items():
            if v in ("O", "X"):
                charter_cands[g].append({"v": v, "date": to_date(policy["rcept_dt"]), "src": f"정기보고서 표 · {policy['title']}"})
    elif policy and policy.get("charter_text"):
        charter_cands["결산"].append({"v": policy["charter_text"], "date": to_date(policy["rcept_dt"]),
                                     "src": f"정관 전문 · {policy['title']}"})
    pending = {}
    for a in agms:
        block = a["charter"] or next((c["charter"] for c in agms if c["kind"] == "agm_call" and c["date"] == a["date"] and c["charter"]), None)
        if not block:
            continue
        if a["kind"] == "agm_result" and not a["rejected"]:
            for g, v in block.items():
                charter_cands[g].append({"v": v, "date": a["date"], "src": f"주총결과 정관상 기준일 표 · {a['date']}"})
                seen_v[g].append((a["date"], v))
        elif a["kind"] == "agm_call" and not any(c["kind"] == "agm_result" and c["date"] == a["date"] for c in agms):
            pending = {"date": iso(a["date"]), "block": block}
    charter = {g: max(c, key=lambda x: x["date"]) for g, c in charter_cands.items() if c}
    since = {}
    agm_days = sorted(a["date"] for a in agms if a["kind"] == "agm_result" and not a["rejected"])
    for g, vs in seen_v.items():
        last_x = max((d for d, v in vs if v == "X"), default=None)
        o = min((d for d, v in vs if v == "O" and (last_x is None or d > last_x)), default=None)
        if o:
            since[g] = max((d for d in agm_days if d <= o and (last_x is None or d > last_x)), default=o)
    return {"code": stock, "name": corp, "market": market, "acc": acc, "acc_known": acc_known,
            "filings": filings, "rounds": rounds, "rec_notices": rec_notices, "notices": notices, "agms": agms, "statements": statements, "exdivs": exdivs,
            "agm_records": sorted(agm_records or []), "charter": charter, "charter_since": since, "charter_pending": pending, "splits": splits,
            "organ": (policy or {}).get("organ") or {}, "policy_report": (policy or {}).get("title", "")}

def quarter_owner(rounds):
    """분기 → 그 분기를 맡는 배당 종류 (분기·중간이 겹치면 최근 회차가 있는 쪽)"""
    by_type = {}
    for r in rounds:
        by_type.setdefault(r["type"], []).append(r)
    owner = {}
    for t, rs in by_type.items():
        qs = {r["q"] for r in rs}
        if t == "분기배당" and len(qs) >= 2:
            qs |= {1, 2, 3}
        for q in qs:
            if q not in owner or rs[-1]["record"] > by_type[owner[q]][-1]["record"]:
                owner[q] = t
    return by_type, owner

def pattern(owner):
    by_t = {}
    for q in sorted(owner):
        by_t.setdefault(owner[q], []).append(f"Q{q}")
    return " + ".join(f"{t} {'·'.join(qs)}" for t, qs in by_t.items()) + f" (연 {len(owner)}회)"

def contexts():
    """저장소 → 배당 대상 종목마다 사실 묶음"""
    stocks = universe.div()
    by, agm_records, pol = {}, {}, {}
    for k in DOC_KINDS:
        for no, e in store.load(k).items():
            if e["code"] in stocks:
                by.setdefault(e["code"], []).append({**e, "rcept_no": no})
    for e in store.load("agm_record").values():
        if e["code"] in stocks:
            agm_records.setdefault(e["code"], []).append(to_date(e["rcept_dt"]))
    cut = ymd(days_ago(POLICY_DAYS))
    for no, p in sorted(store.load("charter_table").items(), reverse=True):   # 최신 보고서부터
        if p["code"] in stocks and p["rcept_dt"] >= cut:
            pol.setdefault(p["code"], []).append(p)
    for st, got in pol.items():   # 최신 정기보고서 배당 표(없으면 정관 전문) + 기간 안 보고서들의 정관 이력
        latest = next((p for p in got if p.get("charter")), None) or next((p for p in got if p.get("charter_text")), None)
        pol[st] = latest and {**latest, "charter_hist": [{"date": p["rcept_dt"], "charter": p.get("charter") or {"결산": p["charter_text"]}}
                                                         for p in got if p.get("charter") or p.get("charter_text")]}
    acc = {s: int(m) for s, m in store.load("acc_mt").items() if str(m).isdigit()}
    cons, nfin, tr, dart_sh = store.load("consensus"), store.load("naver_fin"), store.load("kind_treasury"), store.load("shares")
    trades, moves = {}, {}
    for x in tr.get("trd", {}).values():
        trades.setdefault((x["code"], x["name"]), []).append((to_date(x["date"]), x["how"], x["qty"]))
    for d in tr.get("decl", {}).values():   # 자사주 신고마다: 체결된 만큼은 체결일에, 날짜 모르는 체결과 아직 남은 신고 수량은 기간 끝에 (취득 −, 처분 +)
        sign, start, end, known = (1 if d["how"].endswith("처분") else -1), to_date(d["start"]), to_date(d["end"]), to_date(d["date"])
        if d["code"] not in stocks or not start or not end:
            continue
        dated = [(day, q) for day, how, q in trades.get((d["code"], d["name"]), []) if how == d["how"] and start <= day <= end]
        rest = d["done"] - sum(q for _, q in dated) + (d["qty"] - d["done"] if end > datetime.date.today() else 0)
        moves.setdefault(d["code"], []).extend([{"date": day, "known": day, "delta": sign * q} for day, q in dated]
                                               + ([{"date": end, "known": known, "delta": sign * rest}] if rest > 0 else []))
    hd, kd = {}, {}
    for r in store.load("kind_highdiv").values():
        if "gone" not in r:
            hd.setdefault(r["code"], {})[r["fy"]] = {"payout": r["payout"], "growth": r["growth"], "rcept_no": r["rcept_no"], "known": to_date(r["rcept_no"][:8])}
    for r in store.load("kind_dividend").values():
        if r["code"] in stocks:
            kd.setdefault(r["code"], {})[r["fy"]] = r
    earn, filed = {}, {}
    for e in earn_sched.collect(watch=stocks):
        earn.setdefault(e["code"], []).append(e)
    for kind, name in RESULT_KINDS.items():
        for e in store.load(kind).values():
            if e["code"] in stocks:
                filed.setdefault(e["code"], []).append((name, e))
    since = to_date(min((e["rcept_dt"] for e in store.load("decision").values()), default="99991231"))
    sq, rates, hold, cap = store.load("spread_quotes"), store.load("rates"), store.load("holdings"), store.load("mktcap").get("cap", {})
    bought = {}
    for e in store.load("buyback").values():   # 자사주 취득 결정 공시(DART 주요사항 — 직접·신탁·공개매수)
        bought.setdefault(e["code"], []).append(to_date(e["rcept_dt"]))
    spreads, day = {}, max(sq, default=None)   # 종목: {스프레드 코드: 가장 최근 날의 시세 + 그날까지 고시된 금리 + days 날마다(기초자산 가격을 받은 날)} — ingest/feeds/spread·rate
    rate_of = lambda d: max((x for x in rates if x <= d and futures.RATE in rates[x]), default=None)
    for code, q in (sq[day] if day else {}).items():
        spreads.setdefault(q["underlying"], {})[code] = {**q, "date": day, "rate": rates[rate_of(day)][futures.RATE] if rate_of(day) else None, "rate_day": rate_of(day),
                                                         "days": [{**sq[d][code], "date": d, "rate": rates[rate_of(d)][futures.RATE]} for d in sorted(sq)
                                                                  if code in sq[d] and sq[d][code].get("spot") and rate_of(d)]}
    out, groups = [], store.load("group").get("stocks", {})
    for s in sorted(stocks):
        c, ys = context(s, by.get(s, []), pol.get(s), acc.get(s), agm_records.get(s)), kd.get(s, {})
        agm = {a["fy"]: a["rcept"] for a in c["agms"] if a["kind"] == "agm_result" and a["regular"]}
        known = {fy: agm.get(fy, quarter_end(fy, 4, c["acc"]) + datetime.timedelta(days=AGM_DAYS)) for fy in ys}   # 그 결산 정기주총 결과 공시일, 없으면 법정 기한
        counts = {**{to_date(d): {"n": x["n"], "dt": to_date(x["dt"]), "src": "정기보고서 유통주식 수(DART)"} for d, x in dart_sh.get(s, {}).get("dates", {}).items()},
                  **{quarter_end(fy, 4, c["acc"]): {"n": r["total"] / r["dps"], "dt": known[fy], "src": "결산 총배당금액 ÷ 주당(KIND 배당정보)"}
                     for fy, r in ys.items() if r["total"] and r["dps"]}}   # 같은 날이면 KIND 배당 기준
        seen_n = sorted([(d, x["n"]) for d, x in counts.items()] + [(r["record"], r["total"] / int(r["dps"])) for r in c["rounds"] if r["total"] and r["dps"] and int(r["dps"])])
        c["splits"] = [x for x in c["splits"] if not (max(x["factor"], 1 / x["factor"]) >= 2 and (b := [n for d, n in seen_n if d < x["effective"]])
                                                      and (a := [n for d, n in seen_n if d > x["effective"]])
                                                      and (a[0] / b[-1]) ** (1 if x["factor"] > 1 else -1) < max(x["factor"], 1 / x["factor"]) ** 0.5)]   # 분할·병합 뒤 주식 수가 안 바뀌었으면 실행 안 됨(철회)
        span = lambda a, b: (to_date(a), to_date(b)) if isinstance(b, str) else (quarter_end(int(a[:4]), int(a[5]) - b, c["acc"]) + DAY, quarter_end(int(a[:4]), int(a[5]), c["acc"]))   # 공시 기간 — 날짜, 옛 서식은 (분기 라벨, 분기 수)
        results = [   # 실현 순이익 사실(억원) — 공시 · 네이버 실적 칸(기간 끝 달 YYYY/MM, 알게 된 날 = 처음 본 날) · KIND 연간 배당 역산(정기주총 뒤)
            {"basis": basis, **dict(zip(("start", "end"), span(a, b))), "item": item, "v": v, "known": to_date(e["rcept_dt"]), "src": f"{name} {iso(e['rcept_dt'])}"}
            for name, e in filed.get(s, []) for basis, a, b, item, v in e.get("facts", [])] + [
            {"basis": basis, "start": quarter_end(int(ym[:4]), 4 - PERIOD_QUARTERS[freq], int(ym[5:])) + DAY, "end": quarter_end(int(ym[:4]), 4, int(ym[5:])),
             "item": OWN_ITEMS[basis][0], "v": r["v"][NI_ITEM[basis]], "known": to_date(r["seen"]), "src": "네이버 실적"}
            for k, r in nfin.get(s, {}).items() if k.count("|") == 2 and not r["est"] for basis, freq, ym in [k.split("|")] if NI_ITEM[basis] in r["v"]] + [
            {"basis": "별도" if r["sep"] else "연결", "start": quarter_end(fy, 0, c["acc"]) + DAY, "end": quarter_end(fy, 4, c["acc"]), "item": "순이익",
             "v": r["total"] / r["payout"] * 100 / 1e8, "known": known[fy], "src": "KIND 총배당금액 ÷ 배당성향"} for fy, r in ys.items() if r["total"] and (r["payout"] or 0) > 0]
        out.append({**c, "filed_since": since, "results": sorted(results, key=lambda x: x["known"]),
                    "cons": [{**x, "date": to_date(x["date"])} for x in cons.get(s, [])],
                    "years": {fy: {"dps": r["dps"] or 0, **{k: r[k] for k in ("payout", "total") if r[k] is not None}} for fy, r in ys.items()},
                    "years_known": known,
                    "share_counts": counts,
                    "earn": earn.get(s, []), "high_div": hd.get(s, {}),
                    "nfin": {k: {**r, "seen": to_date(r["seen"])} for k, r in nfin.get(s, {}).items()},
                    "treasury": sorted(moves.get(s, []), key=lambda m: m["date"]),
                    "spreads": spreads.get(s, {}), "group": groups.get(s, {}).get("group", ""),
                    "holdings": sorted(({**h, "known": to_date(h["known"])} for h in hold.get(s, {}).values()), key=lambda h: h["end"]),   # 가진 다른 회사 주식(정기보고서마다)
                    "mktcap": cap.get(s), "buybacks": sorted(bought.get(s, []))})
    return out

REGULAR = {True: "정규", False: "특별", None: "정규"}   # 판독 regular — 옛 판(참·거짓)과 새 판(정규·특별·합계)
RATIO_INCOME = ("연결", "별도")   # 비율의 기준 중 순이익 — 기준을 안 밝힌 비율("배당성향 30%")은 둘 다로 읽음(모든 해석)
CASH_NAME = {"배당": "현금배당", "배당+자사주": "주주환원(배당+자사주)", "자사주": "자사주 매입", "모름": "주주환원(배당만인지 모름)"}
BASE_NAME = {"연결": "연결 지배순이익", "별도": "별도 순이익", "조정": "조정 순이익", "FCF": "잉여현금흐름(FCF)", "배당수입": "자회사 배당수입",
             "영업이익": "영업이익", "EBITDA-CAPEX": "EBITDA−CAPEX", "시가총액": "시가총액", "작년DPS": "작년 주당배당금", "작년총액": "작년 현금배당 총액",
             "기준해DPS": "기준해 주당배당금", "사건금액": "사건 금액", "기타": "기타 값", None: "순이익(연결·별도 안 밝힘)"}

def said_bases(rows):
    """회사가 비율마다 밝힌 순이익 기준 {(what, cash): 연결·별도·조정} — 오래된 것부터 받은 정책 줄에서 마지막으로 밝힌 것(기준 안 적은 같은 비율 줄이 물려받음)"""
    return {(r["what"], r["cash"]): r["base"] for r in rows if r.get("what") == "비율" and r.get("base") in RATIO_INCOME + ("조정",)}

def _base(p, said):
    """정책 기준 — 비율만: 판독이 읽은 기준 > 그 회사가 같은 비율에 밝힌 순이익 기준(said_bases) > 없음(연결·별도 둘 다로 읽음)"""
    if p["what"] != "비율":
        return None
    return p.get("base") or said.get((p["what"], p["cash"]))

def policy_sig(p):
    """정책 사실 열쇠 — 무엇·기준·돈·칸·하한·상한·사업연도(출처 공시는 빼고: 여러 공시가 같은 말을 하면 한 사실). 값이 바뀌면 열쇠도 바뀌어 다시 확인 목록에"""
    f = lambda v: float(v) if v is not None else None
    return f"{p['what']}|{p['base']}|{p['cash']}|{p['slot']}|{f(p.get('lo'))}|{f(p.get('hi'))}|{p['fy'][0]}-{p['fy'][1]}"

def fact_of(r, date):
    """공시 원문의 정책 줄 → 정책 사실 (공시일 기준). 사업연도 채움(_fys, 원문이 밝힌 사업연도는 fy_said), 기간 합 금액은 해마다로
    (per 기간 → (합 − 이미 집행한 done) ÷ 남은 해 수 — 비율의 기간 합("기간 누적 FCF의 50%")은 해마다로 못 나눠 per 기간 그대로), 이미 배당을 정한 사업연도만 말하면 지난 실적이라 None —
    공시 전 해는 1~3월(결산 배당 정하기 전)까지만 정책"""
    fy = [date.year, date.year + r["years"] - 1] if r.get("years") and not r["fy"][0] else _fys(r["fy"], date)   # "3년간 300억원" — 공시한 해부터
    if fy[1] < date.year - (1 if date.month <= 3 else 0):
        return None
    if r.get("per") == "기간" and r["what"] != "비율" and fy[1] > fy[0]:
        start = max(fy[0], date.year) if r.get("done") else fy[0]
        n, d = fy[1] - start + 1, r.get("done") or 0
        part = lambda v: v and max(v - d, 0) / n
        return {**r, "fy": [start, fy[1]], "fy_said": r["fy"], "per": "해", "lo": part(r.get("lo")), "hi": part(r.get("hi")), "total": (r.get("lo"), r.get("hi"), d, n)}
    return {**r, "fy": fy, "fy_said": r["fy"], "per": "기간" if r.get("per") == "기간" and r["what"] == "비율" and fy[1] > fy[0] else "해"}

def _fys(fy, date):
    """정책 줄의 사업연도 [첫, 끝] — 안 밝힌 첫 해는 공시한 해, 안 밝힌 끝은 첫 해부터 POLICY_YEARS 개"""
    a = fy[0] or date.year
    return [a, fy[1] or a + POLICY_YEARS - 1]

def policy_text(rows):
    """정책 줄 → 사람이 읽는 한 줄 (재료표·확인 목록·참고 공시 탭·화면)"""
    out = []
    for r in rows or []:
        if r.get("kind") == "high_div":
            out.append(f"고배당기업 {'해당' if r['on'] else '미해당'}")
            continue
        if r.get("kind") == "hd_keep":
            out.append(f"고배당 요건 {'유지' if r['on'] else '포기'}를 밝힘 ({r['fy'][0]})")
            continue
        pct = r["what"] == "비율"
        v = lambda x: f"{x:,g}%" if pct else f"{x:,g}원" if r["what"] == "주당" else f"{x / 1e12:,g}조원" if x >= 1e12 else f"{x / 1e8:,.0f}억원"
        rng = (f"{v(r['lo'])}" if r["lo"] == r["hi"] else f"{v(r['lo'])} 이상" if r["hi"] is None else f"{v(r['hi'])} 이하" if r["lo"] is None
               else f"{v(r['lo'])}~{v(r['hi'])}")
        what = (f"{CASH_NAME[r['cash']]} = {str(r['avg']) + '개년 평균 ' if (r.get('avg') or 1) > 1 else ''}{BASE_NAME.get(r.get('base'), r.get('base'))}" + (f"({r['base_year']})" if r.get("base_year") else "")
                + (f"({r['event']})" if r.get("event") else "") + " ×" if pct else f"{'주당 ' if r['what'] == '주당' else ''}{CASH_NAME[r['cash']]}{' 총액' if r['what'] == '총액' else ''}")
        fy = r["fy"] if isinstance(r.get("fy"), list) else [None, None]
        t = r.get("total")
        total = t and f" ({t[3]}년 몫: 합 {v(t[0] or t[1])}" + (f" − 집행 {v(t[2])}" if t[2] else "") + f" ÷ {t[3]})"
        out.append(f"{'' if r['slot'] == '연간' else r['slot'] + ' '}{what} {rng}{total or ''}" + {"특별": " [특별]", "합계": " [정규+특별 합계]"}.get(r.get("regular"), "")
                   + ("" if not any(fy) else f" ({fy[0]})" if fy[0] == fy[1] else f" ({fy[0] or ''}~{fy[1] or ''})")
                   + (f" [{r['strength']}]" if r.get("strength") in ("목표", "검토") else ""))
    return " · ".join(out)

# ── 사실 조회 — 재료(inputs)는 장부·시장 사실을 여기서만 읽는다 ──
def seen(ctx, fy, q):
    """사업연도 fy 의 q 분기 배당 결정 시기를 공시로 다 봤나 — 공시 수집 시작일(filed_since) 뒤면 회차가 없으면 정말 안 한 것"""
    return quarter_end(fy, q, ctx["acc"]) >= ctx["filed_since"]

def paid(ctx, fy):
    """이 사업연도에 이미 정한 결산 말고의 배당(주당) → (원, 쓴 원천) — 배당결정 회차 합. 그해 공시를 다 못 본 해(수집 시작 전)는 (None, 사유)"""
    if not seen(ctx, fy, 1):
        return None, f"{fy} 분기·중간 배당 공시 수집 전 — 모름"
    rs = [r for r in ctx["rounds"] if r["fy"] == fy and r["type"] != "결산배당" and r["dps"]]
    return sum(int(r["dps"]) for r in rs), " + ".join(f"Q{r['q']} {int(r['dps']):,}원({iso(r['decided'])} 배당결정)" for r in rs) or "올해 정한 배당 없음"

def annual_dps(ctx, fy):
    """사업연도 연간 주당배당금 — KIND 배당정보, 없으면 공시로 다 본 해만 회차 합 (일부만 수집된 해의 합은 틀린 값이라 0)"""
    return ctx["years"].get(fy, {}).get("dps") or (sum(int(r["dps"]) for r in ctx["rounds"] if r["fy"] == fy and r["dps"]) if seen(ctx, fy, 1) else 0)

def regular_dps(ctx, fy):
    """사업연도 정규 연간 주당배당금 — 연간(annual_dps)에서 특별배당 몫을 뺌"""
    return annual_dps(ctx, fy) - sum(r["special"] for r in ctx["rounds"] if r["fy"] == fy)

def last_annual(ctx, fy, rec):
    """작년 정규 연간 주당배당금을 기준일 rec 주식 기준으로(그 사이 분할·병합 보정)"""
    return regular_dps(ctx, fy - 1) / share_factor(ctx["splits"], quarter_end(fy - 1, 4, ctx["acc"]), rec)

def dps_of(ctx, fy, q):
    """사업연도 fy 의 q 분기 배당(주당) — 그 회차 공시, 없으면 결산 몫(4분기)은 KIND 연간 − 그해 분기·중간(공시로 다 본 해만),
    분기·중간은 공시로 다 본 분기면 안 함. 0 = 안 함, None = 모름"""
    r = next((r for r in ctx["rounds"] if (r["fy"], r["q"]) == (fy, q) and r["dps"]), None)
    if r:
        return int(r["dps"])
    if q != 4:
        return 0 if seen(ctx, fy, q) else None
    y, p = ctx["years"].get(fy, {}), paid(ctx, fy)[0]
    if "dps" in y and not y["dps"]:
        return 0
    return round(y["dps"] - p) if y.get("dps") and p is not None and y["dps"] > p else None

def shares(ctx, rec):
    """기준일 rec 의 배당대상주식수(자사주 빠짐, 보통+종류) → (주, 쓴 원천) — 기준점 = 최근 배당결정(배당금총액 ÷ 주당 — 총액은 결정일 주식 수로 셈이라
    결정이 기준일보다 앞선 선진화 회차는 결정일 기준)과 KIND 연간 총배당금액 ÷ 주당·DART 정기보고서 유통주식 수 중 더 최근 것,
    그 뒤 분할·병합·주식배당 배수, 그 뒤 rec 까지 자사주 변동(KIND 신고마다 체결된 수량은 체결일, 남은 신고 수량은 기간 끝 — 취득 −·처분 +). 소각은 이미 빠진 주식이라 안 봄. 모르면 0"""
    last = next((r for r in reversed(ctx["rounds"]) if r["total"] and r["dps"] and int(r["dps"])), None)
    known = ([(min(d for d in (last["record"], last["decided"]) if d), last["total"] / int(last["dps"]), f"{iso(last['decided'])} 배당결정 총액 {last['total'] / 1e8:,.0f}억 ÷ 주당 {int(last['dps']):,}원")] if last else [])         + [(d, x["n"], f"{iso(d)} {x['src']}") for d, x in ctx["share_counts"].items()]
    if not known:
        return 0, ""
    d, n, src = max(known, key=lambda k: k[0])
    k = share_factor(ctx["splits"], d, rec)
    moves = [x for x in ctx["treasury"] if d < x["date"] <= rec]
    net = sum(x["delta"] * share_factor(ctx["splits"], x["date"], rec) for x in moves)
    return (n * k + net, f"{n / 1e8:,.2f}억주({src})" + (f" × 분할·병합 {k:g}" if k != 1 else "")
            + (f" {'+' if net > 0 else '−'} 자사주 {abs(net):,.0f}주(KIND 신고·체결 {len(moves)}건)" if moves else ""))

def cons_of(ctx, fy, key):
    """사업연도 fy 의 최신 네이버 연간 컨센(key: dps·eps) — 네이버 연도 = 사업연도인 12월 결산만"""
    return next((x for x in reversed(ctx["cons"]) if x.get("fy") == str(fy) and x.get(key)), None) if int(ctx["acc"]) == 12 else None

def nf(ctx, basis, freq, fy, q, item):
    """네이버 기업분석 값 → (값, 추정인가), 없으면 (None, False). 기간 = 사업연도 fy 의 q 분기말 끝 달(연간 Y 는 q=4). 단위 그대로(금액 억원)"""
    r = ctx["nfin"].get(f"{basis}|{freq}|{quarter_end(fy, q, ctx['acc']).strftime('%Y/%m')}")
    v = r and r["v"].get(item)
    return (v, r["est"]) if v is not None else (None, False)

NI_ITEM = {"연결": "당기순이익(지배)", "별도": "당기순이익"}   # 네이버 기업분석 칸
OWN_ITEMS = {"연결": ("지배순이익", "순이익"), "별도": ("순이익",)}   # 실적 사실 항목 — 앞 것부터(연결은 지배, 없으면 비지배 포함)
PERIOD_QUARTERS = {"Q": 1, "Y": 4}   # 네이버 기간 칸이 덮는 분기 수

def realized(ctx, basis, start, end):
    """실적 사실(ctx results) 한 기간 → (억원, 출처), 없으면 None — 항목은 OWN_ITEMS 앞 것부터, 같은 기간·항목은 나중에 안 값(정정·확정)"""
    for item in OWN_ITEMS[basis]:
        got = [x for x in ctx["results"] if (x["basis"], x["start"], x["end"], x["item"]) == (basis, start, end, item)]
        if got:
            return got[-1]["v"], got[-1]["src"]
    return None

def quarter_ni(ctx, basis, fy, q):
    """사업연도 fy 의 q 분기 실적 순이익 → (억원, 출처) — 그 분기 사실, 아니면 누계 차(사업연도 처음부터 q 분기까지 − q−1 분기까지), 없으면 None"""
    acc = ctx["acc"]
    begin = quarter_end(fy, 0, acc) + DAY
    one = realized(ctx, basis, quarter_end(fy, q - 1, acc) + DAY, quarter_end(fy, q, acc))
    now, before = realized(ctx, basis, begin, quarter_end(fy, q, acc)), realized(ctx, basis, begin, quarter_end(fy, q - 1, acc)) if q > 1 else (0, "")
    return one or now and before and (now[0] - before[0], now[1])

def net_income(ctx, fy, basis):
    """사업연도 순이익(원, 연결은 지배) → (값, 근거, 실적·분기·추정, 예상분) — 실현 값은 실적 사실(results)만. 연간 실적 > 분기 합(실적이 하나라도 있으면:
    실적 + 남은 분기 네이버 추정, 추정 없는 분기는 작년 같은 분기 실적 — 지주사처럼 분기마다 이익이 다른 회사도 작년 모양을 따름) > 네이버 연간 추정.
    예상분 = 값 중 아직 실적이 아닌 몫의 설명("" 이면 전부 실적 = 확정). 모르면 (None, "", "", "")"""
    year = realized(ctx, basis, quarter_end(fy, 0, ctx["acc"]) + DAY, quarter_end(fy, 4, ctx["acc"]))
    if year:
        return year[0] * 1e8, f"{fy} {basis} 순이익 실적 {year[0]:,.0f}억({year[1]})", "실적", ""
    qs = [quarter_ni(ctx, basis, fy, q) for q in (1, 2, 3, 4)]
    if any(qs):
        parts = []
        for q, x in zip((1, 2, 3, 4), qs):
            e, est = nf(ctx, basis, "Q", fy, q, NI_ITEM[basis])
            last = quarter_ni(ctx, basis, fy - 1, q)
            cands = [(x and x[0], "실적"), (e if est else None, "추정"), (last and last[0], "작년 같은 분기")]
            parts.append(next(((v, how) for v, how in cands if v is not None), (None, "")))
        if all(v is not None for v, _ in parts):
            by = {}
            for q, (v, how) in zip((1, 2, 3, 4), parts):
                by.setdefault(how, []).append((q, v))
            return (sum(v for v, _ in parts) * 1e8, f"{fy} {basis} 분기 순이익 " + " + ".join(f"{how} {len(xs)}개 {sum(v for _, v in xs):,.0f}억" for how, xs in by.items()),
                    "분기", " · ".join(f"{q}분기 {how} {v:,.0f}억" for how, xs in by.items() if how != "실적" for q, v in xs))
    v, est = nf(ctx, basis, "Y", fy, 4, NI_ITEM[basis])
    if v is not None and est:
        return v * 1e8, f"{fy} {basis} {NI_ITEM[basis]} 추정 {v:,.0f}억(네이버)", "추정", f"{fy} 연간 추정"
    return None, "", "", ""

def owner_ni(ctx, fy, sh=0):
    """사업연도 지배순이익(원) → (값, 근거, 예상분) — 금액 재료가 쓰는 순이익은 이것 하나(EPS 는 이 값 ÷ 배당대상 주식 수).
    연결(net_income: 실적 > 분기 합 > 추정) > 별도(연결이 없는 회사) > 네이버 컨센 EPS × 주식 수. 예상분 "" = 확정(실적). 모르면 (None, "", "")"""
    v, txt, _, guess = net_income(ctx, fy, "연결")
    if v is not None:
        return v, txt, guess
    v, txt, _, guess = net_income(ctx, fy, "별도")
    if v is not None:
        return v, txt, guess
    c = cons_of(ctx, fy, "eps")
    return (c["eps"] * sh, f"{iso(c['date'])} 네이버 컨센 EPS {c['eps']:,}원 × {sh / 1e8:,.2f}억주", "네이버 컨센 EPS") if c and sh else (None, "", "")
