# -*- coding: utf-8 -*-
"""배당 정책 판독 — 공시 원문을 LLM(Claude Code CLI)이 지시문(policy_prompt.md)대로 읽어 정책 줄 {kind, slot, lo, hi, fy, years, per, base,
strength, regular, decided, plan, quote}. 같은 글은 한 번만 읽음: store policy_read = {열쇠(지시문 판 + 글): {rows, ambiguous, at}}.
지시문을 바꾸면 판이 바뀌어 전부 다시 읽음 — 바꾸기 전에 아무도 안 본 공시 묶음으로 다시 잰다(_workspace/llm_test)."""
import os, json, hashlib, subprocess, datetime
from concurrent.futures import ThreadPoolExecutor
from core import store

PROMPT = os.path.join(os.path.dirname(__file__), "policy_prompt.md")
VERSION = hashlib.sha1(open(PROMPT, "rb").read()).hexdigest()[:8]
MODEL, WORKERS, SAVE_EVERY = "sonnet", 4, 20


def text_of(kind, e):
    """공시 저장본 → 판독할 글 — 계획서는 배당·환원 발췌, 주주환원 공시는 제목 + 내용"""
    return e.get("excerpt") or "" if kind == "plan" else f"{e.get('subject', '')} {e.get('text', '')}".strip() if e.get("text") else ""


def key_of(text):
    return hashlib.sha1(f"{VERSION}\n{text}".encode("utf-8")).hexdigest()


def rows_of(text):
    """읽어 둔 정책 줄 — 아직 안 읽었으면 None. 숫자 없는 줄은 정책 줄이 아님, 회차를 안 적었으면 연간"""
    got = store.load("policy_read").get(key_of(text))
    return got and [{**r, "slot": r.get("slot") or "연간"} for r in got["rows"] if r.get("lo") is not None or r.get("hi") is not None]


def _read(head, text):
    r = subprocess.run(["claude", "-p", "--model", MODEL, "--system-prompt-file", PROMPT, "--tools", "", "--no-session-persistence",
                        "--strict-mcp-config", "--setting-sources", "", "--output-format", "json"],
                       input=f"{head}\n\n원문:\n{text}", capture_output=True, text=True, encoding="utf-8", shell=os.name == "nt", timeout=600)
    out = json.loads(r.stdout)["result"].strip()
    if "{" not in out:
        raise ValueError(f"JSON 아님: {out[:200]}")
    got = json.JSONDecoder().raw_decode(out[out.index("{"):])[0]   # 답 뒤에 덧붙인 말은 버림
    return {"v": VERSION, "rows": got.get("rows", []), "ambiguous": got.get("ambiguous", []), "at": datetime.datetime.now().isoformat(timespec="seconds")}


def read_all(docs):
    """[(머리말, 글)] 중 안 읽은 것만 읽어 저장 → 새로 읽은 수. 실패한 글은 다음 바퀴에 다시. 옛 지시문 판으로 읽은 것은 지움"""
    old = store.load("policy_read")
    done = {k: v for k, v in old.items() if v.get("v") == VERSION}
    todo = list({key_of(t): (h, t) for h, t in docs if t and key_of(t) not in done}.items())
    n = 0
    with ThreadPoolExecutor(WORKERS) as ex:
        for (k, _), fut in zip(todo, [ex.submit(_read, h, t) for _, (h, t) in todo]):
            try:
                done[k] = fut.result()
            except Exception as err:
                print(f"정책 판독 실패 {k[:8]}: {str(err)[:120]}")
                continue
            n += 1
            if n % SAVE_EVERY == 0:
                store.save("policy_read", done)
    if n or len(done) != len(old):
        store.save("policy_read", done)
    return n
