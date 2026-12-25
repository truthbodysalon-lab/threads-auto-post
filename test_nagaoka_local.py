#!/usr/bin/env python3
"""長岡市の地域ネタ型(nagaoka_local_templates.py)の検査（python3 test_nagaoka_local.py）。2026-11-25"""
import os, sys, re
os.environ.setdefault("SEGMENT_REGISTRY_DRY", "1")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import generate_remix as g
import inspector
import nagaoka_local_templates as n
from daily_budget import front_n

fails = []
firsts = {}
ALL = [(k, vid, text) for k, items in n.KINDS.items() for vid, _, text in items]
for kind, vid, text in ALL:
    f = text.split("\n")[0]
    for r in n.validate(text, kind):
        fails.append(f"型NG {vid}: {r}")
    ok, why = inspector.inspect_post(text, "truth")
    if not ok:
        fails.append(f"検品NG {vid}: {why}")
    if g._is_ng(text) or g._is_seitai_reserve_violation(text):
        fails.append(f"既存ガードNG {vid}: {f}")
    if any(ph in text for ph in g.NAGAOKA_PHRASES):
        fails.append(f"決まり文句 {vid}: {f}")
    if re.search(r"\d+人以上|改善率|必ず|絶対", text):
        fails.append(f"実績・保証の表現 {vid}: {f}")
    if f in firsts:
        fails.append(f"1行目重複 {vid}: {f}（既出 {firsts[f]}）")
    firsts[f] = vid

# 3種類あわせて毎月1日10本を出せる。地域ネタ型は冬(12〜1月)6本、原稿が少ない月でも3本
for m in range(1, 13):
    per = len(n.eligible(m)) // g.NAGAOKA_LOCAL_REUSE_DAYS
    if per < 3 or (m in (12, 1) and per < 6):
        fails.append(f"{m}月の原稿不足: 1日{per}本ぶん")
    tot = sum(min(mx, len(n.eligible(m, k)) // g.NAGAOKA_LOCAL_REUSE_DAYS) for k, mx in g.NAGAOKA_LOCAL_KIND_MAX)
    if tot < 10:
        fails.append(f"{m}月は3種類あわせて1日{tot}本ぶんしかない")

# キューに入るか・決まり文句が残っていないか・導線が前半から押し出されていないか
g.TODAY = "2026-12-10"
import daily_budget
daily_budget._today_jst = lambda: "2026-12-10"   # 20本の日として測る（11/26から20本）
front = front_n("truth")
for _ in range(3):
    posts = g.generate_30_posts()[:front]
    local = [p for p in posts if n.is_local_post(p)]
    if len(local) < 10:
        fails.append(f"前半{front}本中の長岡市の投稿が{len(local)}本（10本のはず）")
    kinds = [n.kind_of(p) for p in local]
    near = [p.split("で")[0] for p in local if n.kind_of(p) == "near"]
    if sorted(near) != sorted(c for _, c in n.NEARBY_CITIES):
        fails.append(f"周辺の市向けが各市1本になっていない: {near}")
    if kinds.count("owner") != 1 or kinds.count("local") < 3:
        fails.append(f"種類の内訳がおかしい: {kinds}")
    who = [p.split("悩んでいる")[1].split("\n")[0] for p in local if n.kind_of(p) in ("target", "near")]
    who = [w.replace("必見", "").rstrip("へ") for w in who]
    if len(set(who)) != len(who):
        fails.append(f"呼びかけ型で同じ相手が1日に2回: {who}")
    plain = [p for p in posts if not n.is_local_post(p) and "長岡駅" not in p]
    if any(c in p for p in plain for c in ("見附", "小千谷", "柏崎", "三条")):
        fails.append("通常の投稿に周辺の市名が入っている")
    if any(ph in p for p in posts for ph in g.NAGAOKA_PHRASES):
        fails.append("truthに決まり文句の差し込みが残っている")
    if len({p.split(chr(10))[0] for p in posts}) != len(posts):
        fails.append("前半に1行目の重複")
    if not any("beauty.hotpepper.jp" in p for p in posts):
        fails.append("ホットペッパー予約の案内が前半から押し出された")
    if not any("lin.ee/qbRbPAm" in p for p in posts):
        fails.append("頭痛LINEの案内が前半から押し出された")
    if any("lin.ee/GwQ0FSx" in p for p in posts):
        fails.append("店舗の投稿が masa の経営コンサル用LINE(@730hexjk)を案内している")
    if not any("lin.ee/F34x8yz" in p for p in posts):
        fails.append("整体LINEの案内が前半から押し出された")
    if not any("zutsu-shindan" in p for p in posts):
        fails.append("頭痛タイプ診断の案内が前半から押し出された")
    if not any("長岡駅" in p for p in posts):
        fails.append("アクセスの案内が前半から押し出された")

# 台帳登録（生成のたびに付く created）は使用済みに数えない＝全原稿が登録済みでも10本出る（2026-12-04）
_orig_load = g._load_segment_registry
g._load_segment_registry = lambda: {g._segment_registry_key(t): {"segment": "NAGAOKA_LOCAL", "created": g.TODAY, "acct": "truth"}
                                    for _, _, t in ALL}
_n = sum(n.is_local_post(p) for p in g._insert_nagaoka_local_posts([], "truth", g.TODAY))
g._load_segment_registry = _orig_load
if _n < 10:
    fails.append(f"台帳登録だけで原稿が使用済みになっている: {_n}本")

# nagaoka アカウントは今回の変更の対象外（地域ネタ型を入れない）
if any(n.is_local_post(p) for p in g.generate_40_nagaoka_posts()):
    fails.append("nagaokaに地域ネタ型が入った（対象はtruthだけ）")

if fails:
    print("FAIL")
    for x in fails:
        print(" -", x)
    sys.exit(1)
print(f"OK: 長岡市の原稿 {len(ALL)}本（地域ネタ{len(n.NAGAOKA_LOCAL_TRUTH)}・院長{len(n.NAGAOKA_OWNER_TRUTH)}・呼びかけ{len(n.NAGAOKA_TARGET_TRUTH)}・周辺の市{len(n.NEARBY_TARGET_TRUTH)}）・全検査通過")
