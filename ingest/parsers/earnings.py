# -*- coding: utf-8 -*-
"""실적 공시 원문 파서 (접속 없음) — 잠정실적(공정공시)·매출액또는손익구조변경.
facts = 실적 사실 [기준(연결·별도), 기간 시작, 기간 끝, 항목, 억원] — 두 공시가 같은 모양으로 냄. 기간 날짜가 없는 옛 서식은 [기준, 분기 라벨(2024.4Q), 분기 수, 항목, 억원]"""
import re
from core.fmt import num

_UNIT = {"백만원": 0.01, "억원": 1.0, "천원": 1e-5, "원": 1e-8}
NI_ITEMS = {"지배기업 소유주지분 순이익": "지배순이익", "당기순이익": "순이익"}   # 실적 사실 항목 — 원문 이름 → 사실 이름
PERIOD = r"\s*(\d{4}-\d{2}-\d{2})\s*~\s*(\d{4}-\d{2}-\d{2})"

def parse_actual(t):
    """잠정실적(공정공시) 원문 → 당기 실적(억원) + QoQ/YoY 증감율 + 투자판단 중요사항
    원문 행 구조: <항목> 당해실적 당기 전기 전기대비% 흑전여부 전년동기 전년동기대비% 흑전여부
    """
    um = re.search(r"단위\s*:\s*(백만원|억원|천원|원)", t)
    mul = _UNIT.get(um.group(1) if um else "백만원", 0.01)
    # 분기 라벨 — 표기 변형 대응: (2026.2Q) / 2026년 2분기 / 실패 시 당기 누적기간 종료월로 추론
    label = ""
    m = re.search(r"(\d{4})\s*[.년]\s*([1-4])\s*(?:Q|분기)", t)
    if m:
        label = f"{m.group(1)}.{m.group(2)}Q"
    else:
        pe = re.search(r"~\s*(\d{4})-(\d{2})-\d{2}", t)   # 당기 누적기간 종료월 (03/06/09/12)
        if pe:
            q = {"03": "1", "06": "2", "09": "3", "12": "4"}.get(pe.group(2))
            if q:
                label = f"{pe.group(1)}.{q}Q"


    def row(name):
        m = re.search(name + r"\s*당해실적((?:\s+\S+){7})", t)
        if not m:
            return None
        tok = m.group(1).split()
        amt = lambda v: (None if num(v) is None else round(num(v) * mul))
        flag = lambda v: ("" if v in ("-", "") else v)
        return {"cur": amt(tok[0]), "prev": amt(tok[1]), "prev_yr": amt(tok[4]),
                "qoq": num(tok[2]), "qoq_flag": flag(tok[3]),
                "yoy": num(tok[5]), "yoy_flag": flag(tok[6])}

    rs, ro, rn = row("매출액"), row("영업이익"), row("당기순이익")
    if rs is None and ro is None:
        return {}
    fmt = lambda v: "-" if v is None else f"{v:,}"
    nm = re.search(r"투자판단과\s*관련한\s*중요사항\s*[-:.\s]*(.+)$", t)
    notes = (nm.group(1).strip()[:400] if nm else "")
    basis = "연결" if re.search(r"연결\s*실적\s*내용", t) else "별도"
    spans = [(p.group(1), p.group(2)) if (p := re.search(head + PERIOD, t)) else label and (label, n) for head, n in (("당기실적", 1), ("당기누계실적", int(label[-2:-1] or 0)))]   # 기간 날짜, 옛 서식(날짜 없음)은 (분기 라벨, 분기 수)
    cells = {name: re.search(name + r"\s*당해실적\s+(\S+)(?:(?:\s+\S+){4,6}?\s+누계실적\s+(\S+))?", t) for name in NI_ITEMS}   # 옛 서식은 흑자전환 칸이 없어 당해·누계 사이 4칸
    out = {"label": label,
           "sales": fmt(rs["cur"] if rs else None),
           "op": fmt(ro["cur"] if ro else None),
           "np": fmt(rn["cur"] if rn else None),
           "growth": {"sales": rs, "op": ro, "np": rn},
           "notes": notes,
           "facts": [[basis, *p, item, num(v) * mul] for name, item in NI_ITEMS.items() if (m := cells[name])
                     for p, v in zip(spans, m.groups()) if p and num(v) is not None]}
    return out

def parse_pnl(t):
    """매출액또는손익구조변경 원문 → 실적 사실(당해·직전 사업연도 순이익). 정정 공시는 뒤에 붙은 원 서식(마지막 '재무제표의 종류')을 읽음"""
    t = t[t.rfind("재무제표의 종류"):]
    basis = re.search(r"재무제표의 종류\s*(연결|별도)", t)
    per = re.search(r"시작일\s*(\S+)\s+(\S+)\s*-?\s*종료일\s*(\S+)\s+(\S+)", t)
    um = re.search(r"단위\s*:\s*(백만원|억원|천원|원)", t)
    ni = re.search(r"당기순이익\s+(\S+)\s+(\S+)", t)
    if not (basis and per and um and ni):
        return {}
    return {"facts": [[basis[1], per[1 + i], per[3 + i], NI_ITEMS["당기순이익"], num(ni[1 + i]) * _UNIT[um[1]]] for i in (0, 1) if num(ni[1 + i]) is not None]}
