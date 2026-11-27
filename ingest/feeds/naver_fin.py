# -*- coding: utf-8 -*-
"""네이버 기업분석(WiseReport·FnGuide) 재무 요약 — 회사마다 연결·별도 × 연간·분기 표를 통째로(칸 이름 그대로).
연결 연간 = 최근 5년 실적 + 3년 추정(E), 연결 분기 = 최근 5분기 실적 + 3분기 추정, 별도는 실적만. 단위: 금액 억원, 주당 원, 비율 %.
기간 이름 "2026/12"·"2026/12(E)" 의 YYYY/MM = 그 기간 끝 달. 지금 모습만 보여 주므로 매일 받아 바뀐 날만 쌓음(값마다 처음 본 날 = 알게 된 날).
store naver_fin = {종목: {"연결|Y|2026/12": {"est": 추정인가, "seen": 처음 본 날, "v": {칸: 값}}, ..., "컨센": {"seen", "v": {"기관수", "기준일"}}}}
컨센 = 메인 화면의 투자의견 컨센서스 추정 기관 수와 그 기준일 — 컨센을 믿을지(몇 곳·언제) 판단"""
import re, html, datetime, http.cookiejar, urllib.request
from concurrent.futures import ThreadPoolExecutor
from core import store, universe

PAGE = "https://navercomp.wisereport.co.kr/v2/company/c1010001.aspx?cmp_cd={}"
AJAX = "https://navercomp.wisereport.co.kr/v2/company/ajax/cF1001.aspx?cmp_cd={}&fin_typ={}&freq_typ={}&encparam={}&id=gHeadCt1"
TABLES = (("연결", "0", "Y"), ("연결", "0", "Q"), ("별도", "3", "Y"), ("별도", "3", "Q"))


def _fetch(code):
    """종목 → {"연결|Y|2026/12": {"est", "v"}} (실패하면 None)"""
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    get = lambda url: op.open(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Referer": PAGE.format(code)}), timeout=30).read().decode("utf-8", "replace")
    try:
        page = get(PAGE.format(code))
        enc = re.search(r"encparam\s*[:=]\s*'([^']+)'", page)[1]
        txt = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"<script.*?</script>", " ", page, flags=re.S))).split())
        cons = re.search(r"\[기준:(\d{4})\.(\d{2})\.(\d{2})\] 투자의견컨센서스.*?추정기관수 \S+ \S+ \S+ \S+ (\d+)", txt)
        out = {"컨센": {"est": False, "v": {"기관수": int(cons[4]), "기준일": f"{cons[1]}-{cons[2]}-{cons[3]}"}}} if cons else {}
        for basis, ft, freq in TABLES:
            t = get(AJAX.format(code, ft, freq, enc))
            heads = [" ".join(html.unescape(re.sub(r"<[^>]+>", " ", h)).split()) for h in re.findall(r"<th[^>]*>(.*?)</th>", t, re.S)]
            periods = [(h[:7], "(E)" in h) for h in heads if re.match(r"\d{4}/\d{2}", h)]
            for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", t, re.S):
                th = re.search(r"<th[^>]*>(.*?)</th>", tr, re.S)
                tds = [" ".join(html.unescape(re.sub(r"<[^>]+>", " ", td)).split()).replace(",", "") for td in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
                name = th and " ".join(html.unescape(re.sub(r"<[^>]+>", " ", th[1])).split())
                if name and len(tds) == len(periods):
                    for (p, est), v in zip(periods, tds):
                        if re.fullmatch(r"-?\d+(\.\d+)?", v):
                            out.setdefault(f"{basis}|{freq}|{p}", {"est": est, "v": {}})["v"][name] = float(v)
        return code, out
    except Exception as ex:
        print(f"  [네이버 재무] {code} 실패 — 다음에 다시: {ex}")
        return code, None

def run():
    data, today, n = dict(store.load("naver_fin")), datetime.date.today().isoformat(), 0
    with ThreadPoolExecutor(4) as ex:
        for code, got in ex.map(_fetch, sorted(universe.div())):
            if got is None:
                continue
            d = data.setdefault(code, {})
            for k, r in got.items():
                if d.get(k, {}).get("v") != r["v"] or d.get(k, {}).get("est") != r["est"]:
                    d[k] = {**r, "seen": today}
                    n += 1
    if n:
        store.save("naver_fin", data)
    return bool(n)
