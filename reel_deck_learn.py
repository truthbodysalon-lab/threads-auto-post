#!/usr/bin/env python3
"""Threadsの反応を見て、次に解説画像（スライド）にする投稿と、出す順番を決める（2026-12-29 masa指示
「閲覧などの反応を見て投稿をスライドにしたりするようにして」）。Macの毎週のタスク threads-reel-deck-weekly が最初に動かす。

1. 5アカウントの直近30日の投稿の閲覧・いいね・返信を取る（投稿から48時間たったものだけ＝新しい投稿が損をしない）
2. ふだんの投稿の中央値の2倍以上見られた投稿を「スライドにする候補」として、続き（自分の返信）と一緒に手元のメモへ書く
3. 出した解説画像が、同じころ・同じ時間帯のふだんの投稿の何倍見られたかを reel_deck_scores.json に残す
   （threads_media.reel が読む: 2回目以降は成績の良いものから・悪いものは長く休ませる）
閲覧数そのものは手元（~/.threads-decks/）だけに置く。公開の場所には倍率だけ。投稿はしない。
"""
from __future__ import annotations

import json
import statistics as st
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

import own_winners as W
import reel_deck as rd
import threads_media as tm

HOME = Path.home() / ".threads-decks"
SCORES = Path(__file__).parent / "reel_deck_scores.json"
API = "https://graph.threads.net/v1.0"
DAYS, MATURE_H, REFRESH_D, WIN, TOP = 30, 48, 14, 2.0, 25


def when(p: dict) -> datetime:
    return datetime.strptime(p["timestamp"], "%Y-%m-%dT%H:%M:%S%z").astimezone(tm.JST)


def baseline(p: dict, normal: list[dict]) -> float:
    """同じころ（前後7日）・近い時間帯（前後2時間）のふだんの投稿の中央値。少なければ全体の中央値"""
    t = when(p)
    near = [q["m"]["views"] for q in normal if abs(when(q) - t) <= timedelta(days=7) and abs(when(q).hour - t.hour) <= 2]
    return max(1.0, st.median(near if len(near) >= 5 else [q["m"]["views"] for q in normal] or [1]))


def score(mults: list[float]) -> float:
    """本数が少ないうちは1倍（ふつう）に寄せる。1回だけの大当たりに引っぱられないよう1本は4倍までで数える"""
    return round((sum(min(x, 4.0) for x in mults) + 2) / (len(mults) + 2), 2)


def analyze(acct: str, posts: list[dict], ledger: list[dict], used: set[str]) -> tuple[list[dict], dict, dict]:
    """(候補, 解説画像ごとの倍率, 形ごとの倍率)"""
    media = {str(r.get("post_id") or r.get("id")): r for r in ledger if r.get("media")}
    ps = [p for p in posts if (p.get("m") or {}).get("views") is not None]
    normal = [p for p in ps if p["id"] not in media]
    decks: dict[str, list[float]] = {}
    kinds: dict[str, list[float]] = {}
    for p in ps:
        r = media.get(p["id"])
        if r:
            x = p["m"]["views"] / baseline(p, normal)
            kinds.setdefault(r["media"], []).append(x)
            if r.get("deck"):
                decks.setdefault(r["deck"], []).append(x)
    med = max(1.0, st.median([p["m"]["views"] for p in normal] or [1]))
    cand, seen = [], set()
    for p in sorted(normal, key=lambda p: -p["m"]["views"]):
        k = p["text"][:20]
        if p["m"]["views"] < med * WIN or len(cand) >= TOP:
            break
        if k in seen or p["id"] in used:
            continue
        seen.add(k)
        cand.append(dict(p, x=round(p["m"]["views"] / med, 1)))
    return cand, decks, kinds


def main() -> int:
    HOME.mkdir(exist_ok=True)
    env, now, s = W.load_env(), datetime.now(timezone.utc), requests.Session()
    s.mount("https://", requests.adapters.HTTPAdapter(pool_maxsize=20))
    cachef = HOME / "views.json"
    cache = json.loads(cachef.read_text()) if cachef.exists() else {}
    tok = {a: env.get(f"THREADS_ACCESS_TOKEN_{a.upper()}") for a in tm.REEL}

    def get(a, path, **q):
        return s.get(f"{API}/{path}", params={**q, "access_token": tok[a]}, timeout=15).json()

    def posts(a):
        try:
            return a, [p for p in W.fetch_posts(env.get(f"THREADS_USER_ID_{a.upper()}") or "me", tok[a], DAYS, time.time() + 90)
                       if p.get("text") and not p.get("is_reply") and now - when(p) >= timedelta(hours=MATURE_H)]
        except Exception as e:
            print(f"取得失敗: {a}（{type(e).__name__}）")   # 例外の文には鍵が混ざることがあるので出さない
            return a, []

    def views(job):
        a, p = job
        if p["id"] in cache and now - when(p) > timedelta(days=REFRESH_D):
            p["m"] = cache[p["id"]]
            return
        try:
            p["m"] = {m["name"]: m["values"][0]["value"] for m in
                      get(a, f"{p['id']}/insights", metric="views,likes,replies,reposts,quotes").get("data", [])}
        except Exception:
            p["m"] = cache.get(p["id"], {})

    def thread(job):
        a, p = job
        try:
            d = get(a, f"{p['id']}/conversation", fields="text,is_reply_owned_by_me", reverse="false").get("data", [])
            p["more"] = [r["text"] for r in d if r.get("is_reply_owned_by_me") and r.get("text")][:4]
        except Exception:
            p["more"] = []

    with ThreadPoolExecutor(20) as ex:
        P = dict(ex.map(posts, tm.REEL))
        list(ex.map(views, [(a, p) for a, ps in P.items() for p in ps]))
        used = {i for e in rd.bank() for i in e.get("from", [])}
        R = {a: analyze(a, ps, tm.rows(a, 6000), used) for a, ps in P.items()}
        list(ex.map(thread, [(a, p) for a, (c, _, _) in R.items() for p in c]))
    cachef.write_text(json.dumps({p["id"]: p["m"] for ps in P.values() for p in ps if p.get("m")}))

    old = json.loads(SCORES.read_text()) if SCORES.exists() else {}
    for a, (cand, decks, kinds) in R.items():
        if not P[a]:
            continue
        old.update({d: {"n": len(x), "x": score(x)} for d, x in decks.items()})
        L = [f"# {a} よく見られた投稿（{datetime.now(tm.JST):%Y-%m-%d}・直近{DAYS}日・48時間以上たったもの{len(P[a])}本）",
             "倍率は、ふだんの投稿の中央値の何倍見られたか。数字は手元だけ（公開の場所に書かない）", ""]
        for p in cand:
            m = p["m"]
            L.append(f"## {p['x']}倍 {when(p):%Y-%m-%d} id={p['id']}（返信{m.get('replies', 0)}・いいね{m.get('likes', 0)}・{p.get('media_type')}）\n{p['text']}")
            L += [f"→ 続き: {t}" for t in p["more"]]
            L.append("")
        (HOME / f"伸びた投稿_{a}.md").write_text("\n".join(L), encoding="utf-8")
        name = {"reel": "解説画像", "photo": "写真"}
        print(f"■ {a}: 候補{len(cand)}本 → {HOME}/伸びた投稿_{a}.md")
        for k, x in kinds.items():
            print(f"  {name.get(k, k)} {len(x)}本: ふだんの投稿の{st.median(x):.1f}倍（中央値）")
        for d, x in sorted(decks.items(), key=lambda t: -score(t[1])):
            print(f"  ・{d} {len(x)}回 {st.mean(x):.1f}倍")
    SCORES.write_text(json.dumps(old, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return 0 if all(P.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
