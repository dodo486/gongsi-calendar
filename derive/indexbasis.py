# -*- coding: utf-8 -*-
"""지수차 베이시스 — 지수선물 근월물 − 현물 지수 → data/out/indexbasis.json (화면: 배당 페이지 지수배당포인트 카드)

현물 지수
- KRX 가 체결하는 동안(정규장·마감 동시호가·선물 마감까지)은 KRX 지수.
- 그 밖(NXT 프리·애프터마켓, 밤)은 추정 지수 = 기준 지수 × (1 + Σ 비중 × 종목 등락).
  기준 = KRX 마지막 값(지수·종목) — 프리마켓엔 전일 종가, 애프터마켓엔 오늘 종가. 비중 = PDF 수량 × 기준가.
  종목 등락 = NXT 에서 오늘 체결된 종목은 NXT 현재가 ÷ 기준가 − 1,
  아닌 종목(NXT 미거래 등)은 같은 인더스트리 묶음에서 NXT 체결된 종목들의 평균 등락,
  묶음이 없거나 묶음에 NXT 체결 종목이 MIN_LIVE 개 미만이면 그 지수의 NXT 체결분 등락(비중 가중).
선물 = 근월물(만기가 지난 분기월은 다음 분기월). 주간 개장(08:45)부터 야간 개장(18:00) 전까지는 주간(F),
그 밖은 야간(CM) — 장이 닫힌 동안은 마지막 값을 쓰고 live=False.

  python -m derive.indexbasis   # 1회 받아서 갱신
"""
import os, datetime
from core import market as md_feed, universe
from core.expiries import expiry_of
from core.krx_cal import is_business_day, minutes
from core.paths import save_json, load_json, stamp, OUT_DIR
from derive.industry import GROUPS_PATH

INDEXBASIS_PATH = os.path.join(OUT_DIR, "indexbasis.json")
NAME = "지수차 베이시스"
KRX_LIVE = (md_feed.REGULAR, md_feed.AUCTION, md_feed.FUT_CLOSE)   # 현물을 KRX 지수로 보는 시간대
DAY_OPEN, DAY_CLOSE, NIGHT_OPEN = "0845", "1545", "1800"   # 지수선물 주간·야간 장 시간 (야간 끝은 md_feed.NIGHT_END)
MIN_LIVE = 2
LIVE_SECONDS = 4    # 바라는 신선도 — NXT 종목·지수·지수선물
BASE_SECONDS = 60   # KRX 종목 — 비중·기준가라 느려도 된다(KRX 종가는 허브가 선물 마감 때 한 번 받는다)
ONE_DAY = datetime.timedelta(days=1)
INDICES = [cfg for cfg in universe.INDICES if cfg.get("fut")]
_now = {"day": None, "pdf": {}, "groups": [], "codes": [], "feeds": None}


def _front(cfg, after):
    """만기가 after 뒤인 첫 분기월 지수선물 코드"""
    y, m = next((after.year + k // 12, k % 12 + 1) for k in range(after.month - 1, after.month + 12)
                if (k % 12 + 1) % 3 == 0 and expiry_of(after.year + k // 12, k % 12 + 1) > after)
    return f"A{cfg['fut']}{y % 10}{m:02d}"


def _session(now):
    """지금 볼 지수선물 장 (피드, 이름, 체결 중인가, 근월물을 고르는 날 — 만기가 이날 뒤)"""
    t, d = now.hour * 60 + now.minute, now.date()
    if minutes(DAY_OPEN) <= t < minutes(NIGHT_OPEN):
        return md_feed.KRX_IDX_FUT, "주간", is_business_day(d) and t < minutes(DAY_CLOSE), d - ONE_DAY
    day = d if t >= minutes(NIGHT_OPEN) else d - ONE_DAY   # 이 야간장이 붙은 거래일
    return md_feed.KRX_NIGHT_FUT, "야간", is_business_day(day) and (t >= minutes(NIGHT_OPEN) or t < minutes(md_feed.NIGHT_END)), day


def subscribe(now):
    """지수 구성종목·그 종목들이 든 인더스트리 묶음 종목·지수·지금 장의 근월물을 시세 허브에 구독한다. 날이 바뀌면 PDF·묶음을 다시 읽는다."""
    if _now["day"] != now.date():
        pdf = load_json(universe.PDF_PATH, {}).get("indices", {})
        members = {r["code"] for cfg in INDICES for r in pdf.get(cfg["key"], {}).get("rows", [])}
        groups = [g for g in load_json(GROUPS_PATH, {}).get("groups", []) if members & set(g["codes"])]
        _now.update(day=now.date(), pdf=pdf, groups=groups, codes=sorted(members | {c for g in groups for c in g["codes"]}), feeds=None)
    feed, _, _, after = _session(now)
    feeds = {md_feed.KRX_STOCK: (_now["codes"], BASE_SECONDS), md_feed.NXT_STOCK: (_now["codes"], LIVE_SECONDS),
             md_feed.KRX_INDEX: ([cfg["quote_code"] for cfg in INDICES], LIVE_SECONDS), feed: ([_front(cfg, after) for cfg in INDICES], LIVE_SECONDS)}
    if feeds != _now["feeds"]:
        md_feed.watch(NAME, on_tick, feeds)
        _now["feeds"] = feeds
    md_feed.get(NAME, {f: codes for f, (codes, _) in feeds.items()})   # 이 시간대에 허브가 안 받는 기준값(KRX 종가·지수)은 아직 없는 것만 그 자리에서


def on_tick(phase, now):
    subscribe(now)
    build(phase, now)


def build(phase, now):
    krx, nxt, idx = (md_feed.latest(f) for f in (md_feed.KRX_STOCK, md_feed.NXT_STOCK, md_feed.KRX_INDEX))
    feed, session, live, after = _session(now)
    futs = md_feed.latest(feed)
    moves = {c: nxt[c]["price"] / krx[c]["price"] - 1 for c in _now["codes"]
             if krx.get(c, {}).get("price") and nxt.get(c, {}).get("price") and nxt[c].get("volume")}
    group_of = {c: g["name"] for g in _now["groups"] for c in g["codes"]}
    group_move = {g["name"]: sum(ms) / len(ms) for g in _now["groups"]
                  if len(ms := [moves[c] for c in g["codes"] if c in moves]) >= MIN_LIVE}
    out = []
    for cfg in INDICES:
        rows = [r for r in _now["pdf"].get(cfg["key"], {}).get("rows", []) if r.get("qty")]
        value = {r["code"]: r["qty"] * (krx.get(r["code"], {}).get("price") or r["value"] / r["qty"]) for r in rows}
        total = sum(value.values())
        live_value = sum(v for c, v in value.items() if c in moves)
        market = sum(v * moves[c] for c, v in value.items() if c in moves) / live_value if live_value else 0.0
        share, est, items = {"NXT": 0.0, "묶음": 0.0, "시장": 0.0}, 0.0, []
        for r in rows:
            c, w = r["code"], value[r["code"]] / total
            if c in moves:
                kind, mv = "NXT", moves[c]
            elif group_of.get(c) in group_move:
                kind, mv = "묶음", group_move[group_of[c]]
            else:
                kind, mv = "시장", market
            share[kind] += w
            est += w * mv
            if kind != "NXT":
                items.append({"code": c, "name": r["name"], "weight": round(w * 100, 2), "kind": kind,
                              "group": group_of.get(c, ""), "move": round(mv * 100, 2)})
        base = idx.get(cfg["quote_code"], {}).get("price")
        spot = base if phase in KRX_LIVE else base and base * (1 + est)
        f = futs.get(_front(cfg, after), {})
        out.append({"key": cfg["key"], "name": cfg["name"], "spot_kind": "KRX 지수" if phase in KRX_LIVE else "NXT 추정",
                    "spot": spot and round(spot, 2), "base": base, "base_rate": idx.get(cfg["quote_code"], {}).get("rate"),
                    "est_points": base and round(base * sum(i["weight"] * i["move"] for i in items) / 1e4, 2),
                    "share": {k: round(v * 100, 1) for k, v in share.items()},
                    "fut": {"code": _front(cfg, after), "name": f.get("name"), "price": f.get("price"), "prev_close": f.get("prev_close")},
                    "basis": spot and f.get("price") and round(f["price"] - spot, 2),
                    "items": sorted(items, key=lambda i: -i["weight"])})
    save_json(INDEXBASIS_PATH, {"generated_at": stamp(now), "phase": phase or "장 밖", "session": session, "live": live, "indices": out})


def start():
    """앱이 부른다 — 구독하고 한 번 계산(장 밖이면 허브가 깨우지 않으므로), 그 뒤로는 허브가 받을 때마다."""
    now = datetime.datetime.now()
    subscribe(now)
    build(md_feed.phase_of(now), now)


if __name__ == "__main__":
    start()
    for ix in load_json(INDEXBASIS_PATH, {}).get("indices", []):
        print(f"{ix['name']}: 선물 {ix['fut']['code']} {ix['fut']['price']} − 현물 {ix['spot']}({ix['spot_kind']}) = {ix['basis']}"
              f" · 비중 {ix['share']} · 추정 {ix['est_points']}pt")
