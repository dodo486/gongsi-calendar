# -*- coding: utf-8 -*-
"""자기주식 수집 — KIND 자사주취득/처분. 신고내역 = 결정마다 구분(직접·신탁·스톡옵션 / 취득·처분)·기간·신고 수량·누적 체결 수량·신고 금액(원),
체결내역 = 날마다 실제 체결 수량. 배당대상주식수 보정(실행된 만큼 = 체결, 남은 만큼 = 신고 − 체결)에 씀. 유가·코스닥 따로 요청.
store kind_treasury = {"decl": {"종목|이름|신고일|구분|기간": {...}}, "trd": {"종목|이름|체결일|구분": {...}}, "upto": 마지막으로 받은 날}
처음엔 SINCE 부터, 그 뒤엔 마지막 날 OVERLAP 일 전부터 다시 받음(진행 중인 신고의 체결 수량이 늘어남)"""
import re, html, datetime
from core import store
from ingest.sources.kind import get

URL = "https://kind.krx.co.kr/corpgeneral/treasurystk.do"
SINCE = "2024-01-01"
OVERLAP = 120   # 자사주 취득 기간은 보통 3개월 — 그만큼 다시 받아 누적 체결 수량을 갱신
PAGE = 100
METHOD = {"decl": "searchDeclOfTreasuryStkAcqDisp", "trd": "searchTrdOfTreasuryStkAcqDisp"}


def rows(kind, market, start, end):
    """신고내역(decl)·체결내역(trd) 한 시장의 기간 전부 → 칸 목록 (앞에 종목코드)"""
    out, page = [], 1
    while True:
        t = get(URL, [("method", METHOD[kind]), ("pageIndex", page), ("currentPageSize", PAGE), ("orderMode", "0"), ("orderStat", "D"), ("isurCd", ""),
                      ("repIsuSrtCd", ""), ("searchGubun", kind), ("marketType", market), ("trstkGubun", "all"), ("acqDispGubun", "all"),
                      ("fromDate", start), ("toDate", end), ("searchCorpName", ""), ("corpName", "")], ref=URL + "?method=loadInitPage")
        got = []
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", t, re.S):
            isur = re.search(r"companysummary_open\('(\w+)'\)", tr)
            tds = [" ".join(html.unescape(re.sub(r"<[^>]+>", " ", td)).split()) for td in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
            if isur and len(tds) >= 6:
                got.append([isur[1] + "0"] + tds)
        out += got
        if len(got) < PAGE:
            return out
        page += 1

def run():
    data = dict(store.load("kind_treasury")) or {"decl": {}, "trd": {}}
    today = datetime.date.today()
    start = (datetime.date.fromisoformat(data["upto"]) - datetime.timedelta(days=OVERLAP)).isoformat() if data.get("upto") else SINCE
    num = lambda s: int(s.replace(",", "")) if s.replace(",", "").isdigit() else 0
    n = 0
    for market in ("stock", "kosdaq"):
        for code, day, name, how, period, qty, done, _, amount, *_ in rows("decl", market, start, today.isoformat()):
            a, b = (period.split(" ~ ") + [""])[:2]
            data["decl"][f"{code}|{name}|{day}|{how}|{a}"] = {"code": code, "name": name, "date": day, "how": how, "start": a, "end": b, "qty": num(qty), "done": num(done),
                                                       "amount": num(amount)}
            n += 1
        for code, day, name, how, ask, done, *_ in rows("trd", market, start, today.isoformat()):
            data["trd"][f"{code}|{name}|{day}|{how}"] = {"code": code, "name": name, "date": day, "how": how, "qty": num(done)}
            n += 1
    data["upto"] = today.isoformat()
    store.save("kind_treasury", data)
    return bool(n)
