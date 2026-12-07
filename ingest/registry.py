# -*- coding: utf-8 -*-
"""들여오기 등록표 — 공시 종류(DOCS)와 주기 원천(FEEDS). 새 공시·새 원천은 여기 한 줄 + 파서·원천 파일 하나"""
import os, json
from dataclasses import dataclass
from typing import Callable, Optional
from core import universe, store
from ingest.parsers import dividend as dv, earn_sched as es, earnings as er, capital as cap, corporate as co, kind as kd
from ingest.feeds import acc_mt, naver_cons, kind_highdiv, kind_dividend, index_pdf, naver_fin, kind_treasury, rate, mktcap, group, holdings
from ingest import coverage
from ingest.parsers import policy_llm


@dataclass(frozen=True)
class Doc:
    kind: str                       # 저장소 이름
    lists: tuple                    # DART 목록 I 거래소공시 · A 정기공시 · B 주요사항 / KIND 당일공시 K1 유가 · K2 코스닥 · K3 파생
    days: int                       # 목록을 며칠치 보나 (0 = 오늘만)
    match: Callable[[str, dict], bool]   # (공백 뺀 제목, 목록 행) → 이 종류인가 (같은 목록 안에서는 위에 있는 종류가 먼저)
    parse: Optional[Callable]       # 원문 → 값. None 이면 원문을 안 받고 목록 정보만
    version: int = 1                # 올리면 저장된 공시를 다시 읽음
    stocks: Optional[Callable[[], set]] = universe.div   # DART 종목 거르기. KIND 는 회사명뿐이라 None(계산에서 거름)


@dataclass(frozen=True)
class Feed:
    name: str
    every: str                      # "pass" 매 바퀴(할 일 없으면 바로 끝남) · "day" 하루 한 번
    run: Callable[[], bool]         # 받아서 저장소에 씀 → 바뀌었나
    after_docs: bool = False        # 공시를 다 받은 뒤에 (들여오기 점검)


def _own(*words):
    return lambda c, r=None: "자회사" not in c and any(w in c for w in words)

def _has(*words):
    return lambda c, r=None: any(w in c for w in words)

DOCS = [
    Doc("decision", ("I",), 800, _own("현금ㆍ현물배당결정"), dv.parse_decision, 4),
    Doc("record", ("I",), 800, lambda c, r: _own("주주명부폐쇄")(c) and "배당" in c, dv.parse_record),
    Doc("agm_record", ("I",), 800, _own("주주명부폐쇄"), None),
    Doc("notice", ("I",), 800, lambda c, r: _own("기타경영사항")(c) and ("배당" in c or "기준일" in c or c.endswith("기타경영사항(자율공시)"))
        or _own("기타안내사항")(c) and "배당" in c,
        dv.parse_notice, 5),
    Doc("split", ("I",), 800, _own("주식분할결정", "주식병합결정"), lambda t: {**dv.parse_split(t), **co.parse_relist(t)}, 2),
    Doc("agm_call", ("I",), 800, _own("주주총회소집결의"), dv.parse_agm, 2),
    Doc("agm_result", ("I",), 800, _own("주주총회결과"), dv.parse_agm, 2),
    Doc("plan", ("I",), 800, _own("기업가치제고계획", "지배구조보고서"), dv.parse_plan, 13),
    Doc("return_plan", ("I",), 800, _own("수시공시의무관련사항"), dv.parse_return, 8),
    Doc("stock_div", ("I",), 800, _own("주식배당결정"), dv.parse_stock_div),
    Doc("exdiv", ("I",), 800, lambda c, r: _own("배당락", "권배락")(c), dv.parse_exdiv),
    Doc("prelim", ("I",), 800, _own("영업(잠정)실적"), er.parse_actual, 2),
    Doc("pnl_change", ("I",), 800, _own("손익구조"), er.parse_pnl),
    Doc("earn_notice", ("I",), 45, _has("결산실적공시예고"), es.parse_sched),
    Doc("ir", ("I",), 14, _has("기업설명회"), es.parse_ir),
    Doc("cap_mixed", ("B",), 365, _has("유무상증자결정"), lambda t: cap.parse_cap(t, "유무상증자결정"), stocks=universe.watch),
    Doc("cap_rights", ("B",), 365, _has("유상증자결정"), lambda t: cap.parse_cap(t, "유상증자결정"), stocks=universe.watch),
    Doc("cap_bonus", ("B",), 365, _has("무상증자결정"), lambda t: cap.parse_cap(t, "무상증자결정"), stocks=universe.watch),
    Doc("reduction", ("B",), 150, _has("감자결정", "회사분할결정"), co.parse_relist, stocks=universe.watch),
    Doc("buyback", ("B",), 1100, _own("자기주식취득결정", "자기주식취득신탁계약체결결정"), None),   # 자사주를 사기로 한 결정(직접·신탁·공개매수) — 환원을 현금만 했나(목록 정보만)
    Doc("charter_table", ("A",), 400, _has("사업보고서", "반기보고서", "분기보고서"), dv.parse_policy),
    Doc("kind_halt", ("K1", "K2"), 50, _has("매매거래정지"), kd.parse_halt, stocks=None),
    Doc("kind_action", ("K1", "K2"), 0, lambda c, r: "시장본부" in r["submitter"] or "거래소" in r["submitter"], None, stocks=None),
    Doc("kind_limit", ("K3",), 0, _has("가격제한폭확대요건도달"), kd.parse_limit, stocks=None),
]

def _index_pdf():
    before = os.path.getmtime(universe.PDF_PATH) if os.path.exists(universe.PDF_PATH) else None
    index_pdf.ensure()
    return os.path.exists(universe.PDF_PATH) and os.path.getmtime(universe.PDF_PATH) != before

def _policy_read():
    """배당 대상 종목의 계획서·주주환원 공시 + 정답 묶음 글을 LLM 이 읽고(안 읽은 것만) 공시 저장본의 정책 줄(policy)로 붙임 — 파서 줄(rows: 고배당 표)은 그대로"""
    div = universe.div()
    got = {kind: store.load(kind) for kind in ("plan", "return_plan")}
    docs = [(f"공시: {e.get('name', '')} · 접수일 {e['rcept_dt']} · 제목 {e.get('subject') or e.get('title', '')}", policy_llm.text_of(kind, e))
            for kind, st in got.items() for e in st.values() if e.get("code") in div]
    policy_llm.read_all(docs + [("정답 묶음", g["text"]) for g in json.load(open(coverage.GOLD_PATH, encoding="utf-8"))])
    changed = False
    for kind, st in got.items():
        st = dict(st)
        for no, e in st.items():
            rows = policy_llm.rows_of(policy_llm.text_of(kind, e)) if e.get("code") in div else None
            rows = rows is not None and [{**r, "text": r.get("quote", "")} for r in rows]
            hd = [r for r in e.get("rows", []) if r.get("kind") == "high_div"]   # 파서 줄은 고배당 표만(옛 판독 줄이 섞여 있던 저장본도 여기서 정리)
            if rows is False or rows == e.get("policy") and hd == e.get("rows"):
                continue
            st[no] = {**e, "policy": rows, "rows": hd}
            changed = True
        if changed:
            store.save(kind, st)
    return changed

FEEDS = [
    Feed("index_pdf", "pass", _index_pdf),       # 배당 대상 종목을 정하므로 맨 앞
    Feed("acc_mt", "pass", acc_mt.run),
    Feed("consensus", "day", naver_cons.run),
    Feed("naver_fin", "day", naver_fin.run),
    Feed("kind_treasury", "day", kind_treasury.run),
    Feed("kind_highdiv", "day", kind_highdiv.run),
    Feed("kind_dividend", "day", kind_dividend.run),
    Feed("rates", "day", rate.run),
    Feed("mktcap", "day", mktcap.run),
    Feed("policy_read", "pass", _policy_read, after_docs=True),   # 계획서·주주환원 공시 정책 줄 LLM 판독 — 새 글만
    Feed("group", "day", group.run, after_docs=True),
    Feed("holdings", "day", holdings.run, after_docs=True),   # 타법인 출자현황 — 정기보고서마다 가진 다른 회사 주식(자회사 배당수입 재료)   # 기업집단 — 공정위 소속회사 명단 × DART 법인등록번호
    Feed("doc_coverage", "pass", lambda: coverage.run(DOCS), after_docs=True),   # 빠뜨린 공시·못 읽은 숫자·정답 묶음 — 공시를 다 받은 뒤
]

KINDS = [d.kind for d in DOCS] + [f.name for f in FEEDS]
assert len(KINDS) == len(set(KINDS)), "등록표에 같은 종류가 두 번"
