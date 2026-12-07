# -*- coding: utf-8 -*-
"""타법인 출자현황 — 정기보고서마다 회사가 가진 다른 회사 주식(DART 정기보고서 주요정보 API). 자회사 배당수입 = 보유 주식 수 × 자회사 주당 배당금.
store holdings = {종목코드: {"YYYY|보고서코드": {"rcept_no", "known" 접수일 YYYYMMDD, "end" 기준 분기말 YYYY.MM,
                                                  "rows": [{"name" 피출자 회사, "stock" 상장 종목코드(비상장 ""), "qty" 기말 주식 수}]}}}
받을 보고서 = 정기보고서 저장본(charter_table)에 있는 것 중 아직 안 받은 것(분기보고서는 대개 표가 없어 빈 줄). DART 호출은 1초 간격(몰아 받으면 IP 차단).
피출자 회사 → 종목코드는 상장사 이름(DART 고유번호 표) 또는 수집대상 회사의 정식 명칭(store corp_legal = {종목코드: 정식 명칭}, "삼성생명보험(주)")으로 — 표가 늘면 저장된 줄도 다시 맞춤"""
import re, time
from core import store, universe
from ingest.sources import dart

REPORT = {"사업보고서": "11011", "반기보고서": "11012", "분기보고서03": "11013", "분기보고서09": "11014"}
GAP = 1.0


def report_of(title):
    """정기보고서 제목('분기보고서 (2026.09)') → (사업연도, 보고서코드, 기준 분기말) 또는 None"""
    m = re.search(r"(사업|반기|분기)보고서\s*\((\d{4})\.(\d{2})\)", title)
    if not m:
        return None
    kind, y, mm = m.groups()
    code = REPORT.get(f"{kind}보고서" + (mm if kind == "분기" else ""))
    return code and (y, code, f"{y}.{mm}")


def run():
    legal = store.load("corp_legal")
    for code in sorted(universe.div() - set(legal)):
        legal[code] = dart.legal_name(code)
        time.sleep(GAP)
    store.save("corp_legal", legal)
    by_legal = {dart.corp_name(n): c for c, n in legal.items() if n}
    have = store.load("holdings")
    todo = {}
    for no, e in sorted(store.load("charter_table").items()):   # 같은 기간 정정본은 마지막 것
        got = report_of(e.get("title", ""))
        if got and f"{got[0]}|{got[1]}" not in have.get(e["code"], {}):
            todo[(e["code"], got[0], got[1])] = (no, got[2])
    n = 0
    for (code, y, rc), (no, end) in sorted(todo.items()):
        corp = dart.corp_code(code)
        if not corp:
            continue
        j = dart.api({"crtfc_key": dart.KEY, "corp_code": corp, "bsns_year": y, "reprt_code": rc}, "otrCprInvstmntSttus")
        time.sleep(GAP)
        if j.get("status") not in ("000", "013"):   # 013 = 그 보고서에 표 없음 — 빈 표로 저장(다시 안 물음)
            print(f"타법인 출자현황 실패 {code} {y} {rc}: {j.get('message')}")
            continue
        rows = [{"name": r["inv_prm"], "stock": "", "qty": int(q.replace(",", ""))}
                for r in j.get("list", []) if (q := r.get("trmend_blce_qy", "-").strip()).replace(",", "").isdigit() and int(q.replace(",", ""))]
        have.setdefault(code, {})[f"{y}|{rc}"] = {"rcept_no": no, "known": no[:8], "end": end, "rows": rows}
        n += 1
        if n % 50 == 0:
            store.save("holdings", have)
    moved = 0
    for reports in have.values():
        for h in reports.values():
            for r in h["rows"]:
                code = dart.listed_code(r["name"], by_legal)
                if code != r["stock"]:
                    r["stock"], moved = code, moved + 1
    if n or moved:
        store.save("holdings", have)
    return bool(n or moved)
