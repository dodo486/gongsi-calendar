# -*- coding: utf-8 -*-
"""기업집단(그룹) — 공정위 기업집단포털 OpenAPI(공공데이터포털, ftc_key.txt) 최신 지정년월의 소속회사 명단을
OpenDART 회사정보 법인등록번호(jurir_no)로 종목에 붙임. 공시대상기업집단에 안 든 회사는 그룹 "".
store group = {"ym": 지정년월, "stocks": {종목: {"jurir": 법인등록번호, "group": 기업집단명}}} — 법인등록번호는 한 번 받으면 다시 안 물음"""
import os, urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from core import store, universe
from core.paths import BASE
from ingest.sources.dart import api, KEY, corp_code

FTC = "https://apis.data.go.kr/1130000/{0}/{0}Api?ServiceKey={1}&pageNo={2}&numOfRows=1000"
ROWS = 1000

def _ftc(service, key, page, more=""):
    with urllib.request.urlopen(FTC.format(service, key, page) + more, timeout=40) as r:
        return ET.fromstring(r.read())

def run():
    path = os.path.join(BASE, "ftc_key.txt")
    if not os.path.exists(path):
        return False
    key = open(path, encoding="utf-8").read().strip()
    old = store.load("group")
    ym = max(x.text for x in _ftc("publicYmList", key, 1, "&jobSeCode=0001").iter("othbcYm"))
    stocks = dict(old.get("stocks", {}))
    def jurir(s):
        try:
            cc = corp_code(s)
            j = api({"crtfc_key": KEY, "corp_code": cc}, "company") if cc else {"status": "000"}
        except Exception:
            return s, None
        return s, (j.get("jurir_no") or "") if j.get("status") == "000" else None   # 한도 초과 등은 다음에 다시
    missing = sorted(s for s in universe.div() if s not in stocks)
    if ym == old.get("ym") and not missing:
        return False
    with ThreadPoolExecutor(2) as ex:
        stocks.update({s: {"jurir": j} for s, j in ex.map(jurir, missing) if j is not None})
    members, page = {}, 1
    while True:
        t = _ftc("affiliationCompSttusList", key, page, f"&presentnYear={ym}")
        members.update({x.findtext("jurirno"): x.findtext("unityGrupNm") for x in t.iter("affiliationCompSttus")})
        if page * ROWS >= int(t.findtext("totalCount")):
            break
        page += 1
    store.save("group", {"ym": ym, "stocks": {s: {**x, "group": members.get(x["jurir"], "")} for s, x in stocks.items()}})
    return True
