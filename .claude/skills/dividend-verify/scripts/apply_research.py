# -*- coding: utf-8 -*-
"""정책 해석 리서치 결과(_workspace/05_research_*.json) → div_checked.json 리서치 판정 + div_policy.json 리서치 줄.
줄마다: 판정(맞음·틀림·해석 둘·데이터 필요)을 by "리서치" 로(같은 열쇠의 옛 리서치 판정은 바꿈, 사람 판정은 그대로),
rows 는 정책 장부에 by "리서치(하네스)" 줄로(근거는 note) — 틀림·해석 둘은 원래 줄 대신, 맞음은 원래 줄에 더해. 계산은 사람 > 리서치 > 자동 순.

  PYTHONPATH=. PYTHONIOENCODING=utf-8 python .claude/skills/dividend-verify/scripts/apply_research.py
"""
import datetime, glob, json, os
from core.paths import DIV_CHECKED_PATH, DIV_POLICY_PATH, load_json, save_json
from derive.dividend.facts import POLICY_YEARS

today = datetime.date.today().isoformat()
items = list({(it["code"], it["sig"]): it for f in sorted(glob.glob("_workspace/05_research_*.json"), key=os.path.getmtime)
              for it in json.load(open(f, encoding="utf-8"))["items"]}.values())   # 같은 줄을 여러 번 리서치했으면 나중 리서치가 이김
quote = {(x["code"], x["sig"]): x["quote"] for f in glob.glob("_workspace/05_queue_*.json") for x in json.load(open(f, encoding="utf-8"))["items"]}   # 원문 — 계산이 원문을 읽는 규칙(배당수입 연동 등)도 그대로 돌게
checked, policy = load_json(DIV_CHECKED_PATH, {"decisions": []}), load_json(DIV_POLICY_PATH, {"rows": []})
keys = {(it["code"], it["sig"]) for it in items}
checked["decisions"] = [d for d in checked["decisions"] if not (d["by"] == "리서치" and (d["code"], d["sig"]) in keys)]
policy["rows"] = [r for r in policy["rows"] if not (r.get("by", "").startswith("리서치") and (r["code"], r.get("from_sig")) in keys)]
count = {}
for it in items:
    note = f"{it['reason']} — 근거: " + " / ".join(it.get("evidence", []))
    checked["decisions"].append({"code": it["code"], "fy": None, "item": "회사 정책", "sig": it["sig"], "src": it["src"],
                                 "verdict": "틀림" if it["verdict"] in ("틀림", "해석 둘") else it["verdict"], "by": "리서치", "date": today, "note": note})
    for r in it.get("rows", []):   # 틀림·해석 둘 = 대신할 줄, 맞음 = 그대로 두고 더하는 줄(공격 해석 등)
        fy = [r["fy"][0], r["fy"][1] or r["fy"][0] + POLICY_YEARS - 1]   # 끝 해를 안 밝힌 줄 — 판독기와 같은 규칙(facts.policy_fy)
        policy["rows"].append({"code": it["code"], "name": it["name"], **{k: r.get(k) for k in ("kind", "slot", "lo", "hi", "base", "strength")}, "fy": fy,
                               **({"views": r["views"]} if r.get("views") else {}), "src": r.get("src") or it["src"],   # 줄의 실제 출처 공시(리서처가 다른 공시에서 찾았으면 그것)
                               "date": r.get("date") or it.get("date") or (f"{s[:4]}-{s[4:6]}-{s[6:8]}" if (s := r.get("src") or it["src"])[:8].isdigit() else s[:10] if s[:4].isdigit() and s[4:5] == "-" else today),   # 출처 공시일(접수번호 앞 8자리·"날짜 제목") — 리서치한 날이 아님
                              
                               "title": "리서치", "text": r.get("text") or quote.get((it["code"], it["sig"]), ""), "by": "리서치(하네스)", "updated": today, "note": note, "from_sig": it["sig"]})
    count[it["verdict"]] = count.get(it["verdict"], 0) + 1
save_json(DIV_CHECKED_PATH, checked)
save_json(DIV_POLICY_PATH, policy)
print(len(items), count)
