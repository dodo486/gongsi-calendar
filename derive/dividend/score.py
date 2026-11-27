# -*- coding: utf-8 -*-
"""배당 금액 채점 — 과거 재현 대신 앞으로: 매일 장부의 예상 회차를 store div_pred 에 쌓고(바뀐 날만), 실제 배당결정 공시가 나온 회차마다
결정 직전 마지막 예상과 비교 → data/out/div_score.json. 우리 최종·컨센·신호마다 오차, 무리(컨센 기관 수·고른 경로·고배당·회사 정책)별 요약.
store div_pred = {날짜: {"종목|배당종류|사업연도|분기": {per_share, pick, route, signals{신호: 원}, cons_n, high_div, policy}}} — derive 가 쓰는 예측 기록

  python -m derive.dividend.score
"""
import datetime, statistics
from core import store
from core.paths import save_json, load_json, stamp, DIV_BOOK_PATH, DIV_SCORE_PATH


def _snapshot(rows):
    """장부 예상 회차 → 기록 한 장"""
    out = {}
    for r in rows:
        if r["kind"] != "est" or not r.get("per_share"):
            continue
        inp = {x["item"]: x["value"] for x in r.get("amount_inputs", [])}
        out[f"{r['code']}|{r['div_type']}|{r['fy']}|{r['q']}"] = {
            "per_share": int(r["per_share"]), "pick": r.get("amount_pick", ""), "route": r.get("amount_route", ""),
            "signals": {s["signal"]: s["value"] for s in r.get("amount_signals", [])},
            "cons_n": int((inp.get("컨센 기관 수") or "0곳").rstrip("곳") or 0),
            "high_div": any(k.startswith("고배당기업") and v.startswith("해당") for k, v in inp.items()),
            "policy": "회사 정책" in inp}
    return out

def _hits(errs):
    return {"회차": len(errs), "오차 중앙값(%)": round(statistics.median(errs), 1), "±5%": sum(e <= 5 for e in errs), "±20%": sum(e <= 20 for e in errs)} if errs else {}

def run():
    book, today = load_json(DIV_BOOK_PATH, {}), datetime.date.today().isoformat()
    log = dict(store.load("div_pred"))
    snap = _snapshot(book.get("rows", []))
    if snap and (not log or log[max(log)] != snap):
        log[today] = snap
        store.save("div_pred", log)
    rows = []
    for code, c in book.get("companies", {}).items():
        for r in c.get("rounds", []):
            if not r.get("per_share") or not r.get("decided") or not r["per_share"].isdigit():
                continue
            fy, q = r["quarter"].split(" Q")
            key = f"{code}|{r['div_type']}|{fy}|{q}"
            day = max((d for d in log if d < r["decided"] and key in log[d]), default=None)
            if not day:
                continue
            p, act = log[day][key], int(r["per_share"])
            err = lambda v: abs(v - act) / act * 100
            rows.append({"key": key, "name": c.get("name", ""), "decided": r["decided"], "pred_day": day, "actual": act, **p,
                         "err": err(p["per_share"]), "cons_err": err(p["signals"]["consensus_left"]) if "consensus_left" in p["signals"] else None,
                         "sig_err": {k: err(v) for k, v in p["signals"].items()}})
    by = lambda f: {k: _hits([x["err"] for x in rows if f(x) == k]) for k in sorted({f(x) for x in rows})}
    both = [x for x in rows if x["cons_err"] is not None]
    summary = {"채점 회차": len(rows), "우리": _hits([x["err"] for x in rows]).get("오차 중앙값(%)"),
               "컨센 있던 회차": len(both), "그 회차 우리": _hits([x["err"] for x in both]).get("오차 중앙값(%)"),
               "그 회차 컨센": _hits([x["cons_err"] for x in both]).get("오차 중앙값(%)"),
               "컨센 기관 수별": by(lambda x: "0곳" if not x["cons_n"] else "1~2곳" if x["cons_n"] < 3 else "3곳+"),
               "고른 경로별": by(lambda x: x["route"].split(" —")[0]), "고배당기업": by(lambda x: x["high_div"]), "회사 정책": by(lambda x: x["policy"]),
               "신호별": {s: _hits([x["sig_err"][s] for x in rows if s in x["sig_err"]]) for s in sorted({s for x in rows for s in x["sig_err"]})}}
    save_json(DIV_SCORE_PATH, {"generated_at": stamp(), "기록 날짜": len(log), "summary": summary, "rows": rows})
    return summary


if __name__ == "__main__":
    print(run())
