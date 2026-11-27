# -*- coding: utf-8 -*-
"""연간 배당 수집 — KIND 상장법인상세정보 > 배당정보(거래소가 주식배당결정·정기주총 결과 공시로 만든 표), 2010 사업연도부터.
행 = 회사 · 사업연도 · 결산월 · 기말주식수 · 주당배당금(연간, 분기·중간 포함) · 배당성향(배당금총액 ÷ 연결 당기순이익, sep = * 표시라 별도 기준) · 총배당금액 · 시가배당률.
받은 사업연도는 다시 안 받고 지난해만 매일 → store kind_dividend = {"종목|사업연도": {...}}"""
import re, html, datetime
from core import store
from ingest.sources.kind import get

URL = "https://kind.krx.co.kr/disclosureinfo/dividendinfo.do"
FIRST_YEAR = 2010
SPAN = 3   # KIND 가 한 번에 주는 해 수(기준연도부터 거슬러)
PAGE = 3000
WAIT = 180   # KIND 배당정보는 줄 수와 상관없이 한 번에 20~40초
TRIES = 3


def rows(year, market):
    """기준연도 year 부터 SPAN 해 · 시장(1 유가, 2 코스닥) 목록 전부 → [{code, name, fy, acc, shares, dps, payout, sep, total, yield}]"""
    out, page = [], 1
    num = lambda s: float(s.replace(",", "")) if re.fullmatch(r"-?[\d,]*\.?\d+", s.replace(",", "")) else None
    while True:
        for left in range(TRIES, 0, -1):
            try:
                t = get(URL, [("method", "searchDividendInfoSub"), ("currentPageSize", PAGE), ("pageIndex", page), ("orderMode", "0"), ("orderStat", "A"),
                              ("searchCodeType", ""), ("searchCorpName", ""), ("repIsuSrtCd", ""), ("chkOrgData", ""), ("forward", "dividendinfo_sub"),
                              ("marketType", market), ("settlementMonth", ""), ("searchCorpNameTmp", ""), ("selYear", year), ("selYearCnt", SPAN)],
                        ref=URL + "?method=searchDividendInfoMain", timeout=WAIT)
                break
            except (TimeoutError, OSError):
                if left == 1:
                    raise
        got, code, name = [], None, ""
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", t, re.S):
            isur = re.search(r"companysummary_open\('(\w+)'\)", tr)
            tds = [html.unescape(re.sub(r"<[^>]+>", "", td)).strip() for td in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
            if isur:
                code, name, tds = isur[1] + "0", tds[0], tds[1:]
            if code and len(tds) == 11 and tds[0].isdigit():
                got.append({"code": code, "name": name, "market": market, "fy": int(tds[0]), "acc": int(tds[1]), "shares": num(tds[6]), "dps": num(tds[7]),
                            "payout": num(tds[8].rstrip("* ")), "sep": "*" in tds[8], "total": num(tds[9]), "yield": num(tds[10])})
        out += got
        if len(got) < PAGE:
            return out
        page += 1

def run():
    data = dict(store.load("kind_dividend"))
    last = datetime.date.today().year - 1
    have = {(r["fy"], r.get("market")) for r in data.values()}
    changed = False
    for y, m in [(y, m) for y in range(last, FIRST_YEAR - 1, -SPAN) for m in ("1", "2") if y == last or not {(f, m) for f in range(y - SPAN + 1, y + 1)} <= have]:   # 시장마다 — 한쪽만 빈 응답이 오는 때가 있음
        new = {f"{r['code']}|{r['fy']}": r for r in rows(y, m) if r["fy"] >= FIRST_YEAR}
        changed |= any(data.get(k) != r for k, r in new.items())
        data.update(new)
        store.save("kind_dividend", data)
    return changed
