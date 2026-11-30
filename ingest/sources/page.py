# -*- coding: utf-8 -*-
"""받은 HTML 다루기 — 평문(text)·표(table). 접속(sources)·수집기(feeds)가 같이 씀"""
import re, html


def text(s):
    """HTML 조각 → 평문(태그·문자 참조 지우고 공백 하나로)"""
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", s or "")).split())

def table(t, cell="td"):
    """HTML → [(줄 원문, [칸 평문])]. cell = 칸 태그 이름(정규식, "t[dh]" 면 머리칸도)"""
    return [(tr, [text(c) for c in re.findall(rf"<{cell}[^>]*>(.*?)</{cell}>", tr, re.S | re.I)]) for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", t, re.S | re.I)]
