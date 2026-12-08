# -*- coding: utf-8 -*-
"""인더스트리 액션 — 같이 움직이는 종목 묶음(굵은 묶음)과 오늘 그 묶음으로 몰린 돈.

묶기 (data/cache/industry_groups.json, REBUILD_DAYS 마다 직전 LOOKBACK 거래일 일봉으로 다시 만든다)
1. 소속표: 네이버 테마(md.themes)
2. 정제: 시장 베타를 뺀 일간 수익률이 같은 테마 나머지 평균과 상관 PRUNE 미만이면 그 테마에서 뺀다.
   3종목 미만으로 줄어든 테마는 버린다
3. 합치기: 테마 지수(정제 멤버 잔차 평균)끼리 평균연결 군집, 상관 MERGE 이상이면 한 묶음
4. 종목마다 잔차 상관(그 종목을 뺀 묶음 평균과)이 가장 높은 묶음 하나에만 넣는다. 3종목 미만 묶음은 버린다
묶음 품질 기준(2026-11 측정, 앞 1년으로 묶고 뒤 1년): 묶음 안 잔차 상관 0.25 / 밖 0.00,
한 묶음 2종목+ +5% 날 덜 오른 멤버의 다음 날 시장 대비 +0.08% (무작위 묶음 -0.04%).
가격 상관 묶음 (corr_groups, 화면 칩으로 전환): 위 묶음에 든 종목만 놓고 테마 없이 잔차 상관 평균연결 군집, CORR_CUT 이상이면
한 묶음(같은 종목이라 구독이 안 는다). 이름·세부 테마는 두 방식 다 _named 하나로.
2026-12 측정(같은 잣대): 무작위 대비 다음 날 +0.096%p(z 7.5) vs 테마 묶음 +0.053%p(z 7.4). 같은 범위에서 0.3 은 +0.002%p.

오늘 (data/out/industry_action.json): 묶음 종목을 시세 허브에 구독해 허브가 받을 때마다 묶음·세부 테마별
거래대금 합, 평균 등락, 상승 비율, 대장주(거래대금 1위). 등락률은 전일 종가 대비 — 시세는 SOURCE. 거래대금은 통합(KRX+NXT) 시세.
종목 추이 (data/out/industry_trend.json): KRX 정규장 동안 TREND_MINUTES 칸마다 그 칸 마지막 등락률. 켜져 있는 동안은 허브 시세로 적고,
켜기 전 빈 칸은 하루 한 번 KIS 1분봉 종가로 채운다(비어 있는 첫 칸부터 지금까지 — KIS 분봉은 지금부터 과거로만 받아진다).
시장 조합(MARKETS)마다 그 시장 종목만 남기고 집계한다(scopes) — 묶음 자체는 시장과 무관.
네이버 소속표 원본은 날마다 data/cache/theme_snapshots/YYYYMMDD.json 으로 남긴다(사후 편입 없는 재검증용).

  python -m derive.industry          # 오늘 집계 1회 (묶음 파일이 없거나 오래됐으면 먼저 다시 묶음)
  python -m derive.industry rebuild  # 묶음 강제 재구성
"""
import os, re, sys, datetime, threading
from itertools import combinations
import numpy as np
import pandas as pd
from scipy.cluster.hierarchy import linkage, fcluster
from scipy.spatial.distance import squareform
from core import market as md_feed, ops
from core.krx_cal import ymd, iso, days_ago, minutes, kst
from core.fmt import pct
from core.paths import save_json, load_json, stamp, CACHE_DIR, OUT_DIR

INDUSTRY_ACTION_PATH = os.path.join(OUT_DIR, "industry_action.json")   # 화면 web/tabs/industry.js
TREND_PATH = os.path.join(OUT_DIR, "industry_trend.json")
GROUPS_PATH = os.path.join(CACHE_DIR, "industry_groups.json")
SNAP_DIR = os.path.join(CACHE_DIR, "theme_snapshots")

LOOKBACK = 250      # 묶을 때 쓰는 거래일 수
REBUILD_DAYS = 30   # 묶음 재구성 주기(일)
PRUNE = 0.25        # 테마 정제: 나머지 평균과의 잔차 상관 하한
MERGE = 0.6         # 테마 합치기: 테마 지수 상관 하한
CORR_CUT = 0.2      # 가격 상관 묶음: 잔차 상관 하한
MIN_SIZE = 3
TREND_MINUTES = 5   # 종목 추이 간격
TREND_END = minutes(md_feed.KRX_CLOSE) - minutes(md_feed.KRX_OPEN)   # 추이 그래프 끝(개장부터 분)
UPKEEP_SECONDS = 60  # 하루 한 번 일(구독·소속표)을 챙기는 주기
LIVE_SECONDS = 10    # 시세 허브에 바라는 신선도 — 등락률(KRX·NXT)
VALUE_SECONDS = 20   # 거래대금(통합)
SOURCE = {md_feed.REGULAR: md_feed.KRX_STOCK, md_feed.AUCTION: md_feed.KRX_STOCK}   # 시간대: 등락률을 재는 시세 — KRX 가 체결하는 동안만 KRX, 그 밖엔 NXT
MARKETS = ("KOSPI", "KOSDAQ")   # 화면 시장 필터 — 켠 시장 조합마다 그 종목만으로 집계
WAYS = {"theme": "groups", "corr": "corr_groups"}   # 화면 묶는 방식 칩: 묶음 파일 칸


def _residual(R):
    m = R.mean(axis=1)
    beta = R.apply(lambda x: x.cov(m) / m[x.notna()].var())
    return R - np.outer(m, beta.fillna(1))


def snapshot_themes(themes):
    os.makedirs(SNAP_DIR, exist_ok=True)
    path = os.path.join(SNAP_DIR, ymd(datetime.date.today()) + ".json")
    if themes and not os.path.exists(path):
        save_json(path, themes)


def _cluster(C, cut):
    """상관 행렬 → 평균연결 군집, 상관 cut 이상끼리 [[칸 이름]]"""
    d = np.clip(1 - C.fillna(0).values, 0, None)
    np.fill_diagonal(d, 0)
    lab = fcluster(linkage(squareform(d, checks=False), "average"), t=1 - cut, criterion="distance")
    out = {}
    for n, l in zip(C.columns, lab):
        out.setdefault(l, []).append(n)
    return list(out.values())


def _by_theme(resid, pruned):
    """테마 묶음 — 정제 테마 지수끼리 상관 MERGE 이상이면 합치고, 종목은 (그 종목을 뺀) 묶음 평균과 상관이 가장 높은 하나에"""
    cand = [sorted({c for n in ns for c in pruned[n]})
            for ns in _cluster(pd.DataFrame({n: resid[m].mean(axis=1) for n, m in pruned.items()}).corr(), MERGE)]
    owner = {}
    for k, mem in enumerate(cand):
        total, count = resid[mem].sum(axis=1), resid[mem].notna().sum(axis=1)
        for c in mem:
            cr = resid[c].corr((total - resid[c].fillna(0)) / (count - resid[c].notna()), min_periods=60)
            if c not in owner or cr > owner[c][1]:
                owner[c] = (k, cr)
    out = {}
    for c, (k, _) in owner.items():
        out.setdefault(k, []).append(c)
    return list(out.values())


def _by_corr(resid, codes):
    """가격 상관 묶음 — 테마 없이 종목끼리 잔차 상관 CORR_CUT 이상"""
    return _cluster(resid[codes].corr(min_periods=60), CORR_CUT)


def _named(mem, pruned, lead):
    """종목 묶음 → 화면 묶음: 겹치는 정제 테마(2종목+, 많이 겹치는 순)가 세부 테마, 이름 = 첫 테마 · 대표 종목(lead, 기간 평균 거래대금 1위)"""
    ms = set(mem)
    subs = sorted(({"name": n, "codes": [c for c in cs if c in ms]} for n, cs in pruned.items()), key=lambda s: -len(s["codes"]))
    subs = [s for s in subs if len(s["codes"]) >= 2]
    label = [re.sub(r"\(.*?\)", "", s["name"]).strip() for s in subs[:1]] + [lead]
    return {"name": " · ".join(label), "themes": [s["name"] for s in subs], "subs": subs, "codes": sorted(mem)}


def build_groups():
    themes = md_feed.themes()
    if not themes:
        return None
    stock_names = {r["code"]: r["name"] for r in md_feed.market_snapshot() if r.get("kind") == "stock" and r["code"].isdigit()}
    start = ymd(days_ago(int(LOOKBACK * 1.5)))
    rows = md_feed.closes_values(list(stock_names), start)
    close = pd.DataFrame({c: {d: px for d, px, _ in r} for c, r in rows.items() if r}).sort_index()
    value = pd.DataFrame({c: {d: v for d, _, v in r} for c, r in rows.items() if r}).sort_index().tail(LOOKBACK).mean()
    R = (close.pct_change(fill_method=None) * 100).iloc[1:].tail(LOOKBACK)
    resid = _residual(R)
    live = set(R.columns[R.notna().sum() >= 60])

    pruned = {}
    for t in themes:
        mem = [c for c in dict.fromkeys(s["code"] for s in t["stocks"]) if c in live]
        if len(mem) < MIN_SIZE:
            continue
        sub = resid[mem]
        keep = [c for c in mem if sub[c].corr(sub.drop(columns=c).mean(axis=1), min_periods=60) >= PRUNE]
        if len(keep) >= MIN_SIZE:
            pruned[t["name"]] = keep
    named = lambda found: [_named(m, pruned, stock_names[max(m, key=value.get)]) for m in found if len(m) >= MIN_SIZE]
    groups = named(_by_theme(resid, pruned))
    corr_groups = named(_by_corr(resid, sorted({c for g in groups for c in g["codes"]})))
    payload = {"generated_at": stamp(),
               "window": [str(R.index[0]), str(R.index[-1])],
               "params": {"lookback": LOOKBACK, "prune": PRUNE, "merge": MERGE, "corr_cut": CORR_CUT},
               "theme_count": len(themes), "pruned_count": len(pruned), "groups": groups, "corr_groups": corr_groups}
    save_json(GROUPS_PATH, payload)
    return payload


def _load_groups():
    g = load_json(GROUPS_PATH, {})
    if not g.get("generated_at"):
        return None, True
    return g, (datetime.datetime.now() - datetime.datetime.strptime(g["generated_at"], "%Y-%m-%d %H:%M:%S")).days >= REBUILD_DAYS


def _agg(codes, snap):
    rs = [snap[c] for c in codes if c in snap]
    if not rs:
        return None
    rates = [r.get("rate") or 0 for r in rs]
    value = sum(r.get("value") or 0 for r in rs)
    lead = max(rs, key=lambda r: r.get("value") or 0)
    return {"value": value, "rate": round(sum(rates) / len(rates), 2),
            "up": sum(1 for x in rates if x > 0), "n": len(rs),
            "lead": {"code": lead["code"], "name": lead["name"], "rate": lead.get("rate"), "value": lead.get("value")}}


_now = {"groups": None, "names": {}, "day": None, "trend": None, "filled": None}   # 구독한 묶음, 종목 이름·시장, 구독한 날, 오늘 추이, 빈 칸 채운 날
_trend_lock = threading.Lock()   # 추이는 허브 구독(실시간)과 하루 일(빈 칸 채우기) 두 스레드가 쓴다


def subscribe():
    """묶음 종목을 시세 허브에 구독한다 — 묶음 파일이 없거나 오래됐으면 먼저 다시 묶는다. 구독한 {피드: 코드들}."""
    g, stale = _load_groups()
    if stale:
        g = build_groups() or g
    if not g:
        return {}
    codes = sorted({c for key in WAYS.values() for grp in g[key] for c in grp["codes"]})
    names = {r["code"]: {"code": r["code"], "name": r["name"], "market": r.get("market", ""), "mktcap": r.get("mktcap")}
             for r in md_feed.market_snapshot() if r["code"] in set(codes)}
    _now.update(groups=g, names=names, day=datetime.date.today())
    feeds = {md_feed.KRX_STOCK: (codes, LIVE_SECONDS), md_feed.NXT_STOCK: (codes, LIVE_SECONDS), md_feed.UN_STOCK: (codes, VALUE_SECONDS)}
    md_feed.watch("인더스트리", lambda phase, now: build_action(phase), feeds)
    return {f: codes for f, (codes, _) in feeds.items()}


def _action(groups, snap):
    out = []
    for grp in groups:
        a = _agg(grp["codes"], snap)
        if not a:
            continue
        subs = [{"name": s["name"], **x} for s in grp["subs"] if (x := _agg(s["codes"], snap))]
        ms = [snap[c] for c in grp["codes"] if c in snap]
        a.update(name=grp["name"], themes=grp["themes"], subs=sorted(subs, key=lambda s: -s["value"]),
                 members=sorted(ms, key=lambda m: -(m.get("value") or 0)))
        out.append(a)
    return sorted(out, key=lambda a: -a["value"])


def build_action(phase):
    g, names = _now["groups"], _now["names"]
    feed = SOURCE.get(phase, md_feed.NXT_STOCK)
    un = md_feed.latest(md_feed.UN_STOCK)
    snap = {c: {**names[c], "rate": pct(q["price"], q.get("prev_close")), "value": un.get(c, {}).get("value")}
            for c, q in md_feed.latest(feed).items() if c in names and q.get("price")}
    scopes = {way: {"+".join(ms): _action(g[key], {c: s for c, s in snap.items() if s["market"] in ms})
                    for n in range(1, len(MARKETS) + 1) for ms in combinations(MARKETS, n)}
              for way, key in WAYS.items()}
    payload = {"generated_at": stamp(), "source": f"{phase or '장 밖'} · {feed}",
               "groups_built_at": g["generated_at"], "window": g["window"], "scopes": scopes}
    save_json(INDUSTRY_ACTION_PATH, payload)
    _record_trend(snap)
    return payload


def _bucket(hhmm):
    """HHMM → 추이 칸(개장부터 분, 문자열). 정규장 밖이면 None"""
    m = minutes(hhmm) - minutes(md_feed.KRX_OPEN)
    return str(m // TREND_MINUTES * TREND_MINUTES) if 0 <= m <= TREND_END else None


def _trend():
    today = iso(datetime.date.today())
    if not _now["trend"] or _now["trend"]["date"] != today:
        t = load_json(TREND_PATH, {})
        _now["trend"] = t if t.get("date") == today else {"date": today, "end_min": TREND_END, "trend": {}}
    return _now["trend"]


def _record_trend(snap):
    k = _bucket(datetime.datetime.now().strftime("%H%M"))
    if k is None:
        return
    with _trend_lock:
        t = _trend()
        for c, s in snap.items():
            t["trend"].setdefault(c, {})[k] = s["rate"]
        if _now.get("trend_key") != k:
            _now["trend_key"] = k
            save_json(TREND_PATH, t)


def fill_trend():
    """켜기 전 빈 칸을 KIS 1분봉 종가로 채운다 — 이미 적힌 칸은 그대로. 채울 게 없거나 다 채웠으면 True,
    아직 못 하면(개장 전·허브에 전일 종가가 아직 없음) False."""
    now = datetime.datetime.now()
    last = min(minutes(now.strftime("%H%M")) - minutes(md_feed.KRX_OPEN), TREND_END)
    if last < 0:
        return False
    with _trend_lock:
        have = {k for v in _trend()["trend"].values() for k in v}
    first = next((m for m in range(0, last + 1, TREND_MINUTES) if str(m) not in have), None)
    if first is None:
        return True
    prev = {c: q["prev_close"] for f in (md_feed.NXT_STOCK, md_feed.KRX_STOCK)
            for c, q in md_feed.latest(f).items() if c in _now["names"] and q.get("prev_close")}
    if not prev:
        return False
    since = (datetime.datetime.strptime(md_feed.KRX_OPEN, "%H%M") + datetime.timedelta(minutes=first)).strftime("%H%M")
    got = {}
    for c, bars in md_feed.minute_bars_since(sorted(prev), since).items():
        for b in bars:
            k = _bucket(f"{kst(b['dt']):%H%M}")
            if k is not None and b["close"]:
                got.setdefault(c, {})[k] = pct(b["close"], prev[c])
    with _trend_lock:
        t = _trend()
        for c, ks in got.items():
            row = t["trend"].setdefault(c, {})
            for k, v in ks.items():
                row.setdefault(k, v)
        save_json(TREND_PATH, t)
    return True


def start():
    """앱이 부른다 — 하루 한 번 일을 챙기며 계속 돈다(시세는 허브 구독으로 들어온다)."""
    ops.every("인더스트리 묶음", UPKEEP_SECONDS, daily_upkeep)


def daily_upkeep():
    """하루 한 번: 시세 허브 구독(묶음이 오래됐으면 다시 묶고), 추이 빈 칸 채우기, 소속표 스냅샷."""
    if _now["day"] != datetime.date.today():
        subscribe()
    if _now["filled"] != datetime.date.today() and fill_trend():
        _now["filled"] = datetime.date.today()
    snapshot_themes(md_feed.themes())


if __name__ == "__main__":
    if sys.argv[1:] == ["rebuild"]:
        g = build_groups()
        print(f"{g['generated_at']} 테마 {g['theme_count']} → 정제 {g['pruned_count']} → 묶음 {len(g['groups'])} · 가격 상관 {len(g['corr_groups'])} "
              f"(일봉 {g['window'][0]}~{g['window'][1]})")
    md_feed.get("인더스트리(1회)", subscribe())
    p = build_action(md_feed.phase_of(datetime.datetime.now()))
    gs = p["scopes"]["theme"]["+".join(MARKETS)]
    print(f"{p['generated_at']} 묶음 {len(gs)}개 (묶은 날 {p['groups_built_at']})")
    for a in gs[:10]:
        print(f"  {a['name']:<20} {a['value'] / 1e8:>9,.0f}억 {a['rate']:+.2f}% 상승 {a['up']}/{a['n']} 대장 {a['lead']['name']}")
