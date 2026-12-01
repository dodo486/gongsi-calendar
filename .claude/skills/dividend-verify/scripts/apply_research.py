# -*- coding: utf-8 -*-
"""정책 해석 리서치 결과(_workspace/05_research_*.json) → div_checked.json 리서치 판정 + div_policy.json 리서치 줄.
줄마다: 판정(맞음·틀림·해석 둘·데이터 필요)을 by "리서치" 로(같은 열쇠의 옛 리서치 판정은 바꿈, 사람 판정은 그대로),
틀림·해석 둘이면 rows 를 정책 장부에 by "리서치(하네스)" 줄로(근거는 note). 계산은 사람 > 리서치 > 자동 순.

  PYTHONPATH=. PYTHONIOENCODING=utf-8 python .claude/skills/dividend-verify/scripts/apply_research.py
"""
import datetime, glob, json
from core.paths import DIV_CHECKED_PATH, DIV_POLICY_PATH, load_json, save_json
from derive.dividend.facts import POLICY_YEARS

today = datetime.date.today().isoformat()
items = [it for f in sorted(glob.glob("_workspace/05_research_*.json")) for it in json.load(open(f, encoding="utf-8"))["items"]]
checked, policy = load_json(DIV_CHECKED_PATH, {"decisions": []}), load_json(DIV_POLICY_PATH, {"rows": []})
keys = {(it["code"], it["sig"]) for it in items}
checked["decisions"] = [d for d in checked["decisions"] if not (d["by"] == "리서치" and (d["code"], d["sig"]) in keys)]
policy["rows"] = [r for r in policy["rows"] if not (r.get("by", "").startswith("리서치") and (r["code"], r.get("from_sig")) in keys)]
count = {}
for it in items:
    note = f"{it['reason']} — 근거: " + " / ".join(it.get("evidence", []))
    checked["decisions"].append({"code": it["code"], "fy": None, "item": "회사 정책", "sig": it["sig"], "src": it["src"],
                                 "verdict": "틀림" if it["verdict"] in ("틀림", "해석 둘") else it["verdict"], "by": "리서치", "date": today, "note": note})
    for r in it.get("rows", []) if it["verdict"] in ("틀림", "해석 둘") else []:
        fy = [r["fy"][0], r["fy"][1] or r["fy"][0] + POLICY_YEARS - 1]   # 끝 해를 안 밝힌 줄 — 판독기와 같은 규칙(facts.policy_fy)
        policy["rows"].append({"code": it["code"], "name": it["name"], **{k: r.get(k) for k in ("kind", "slot", "lo", "hi", "base", "strength")}, "fy": fy,
                               **({"views": r["views"]} if r.get("views") else {}), "date": r.get("date") or it.get("date") or today, "src": it["src"],
                               "title": "리서치", "text": r.get("text", ""), "by": "리서치(하네스)", "updated": today, "note": note, "from_sig": it["sig"]})
    count[it["verdict"]] = count.get(it["verdict"], 0) + 1
save_json(DIV_CHECKED_PATH, checked)
save_json(DIV_POLICY_PATH, policy)
print(len(items), count)
