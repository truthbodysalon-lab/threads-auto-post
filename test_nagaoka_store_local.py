"""@truth_nagaoka の地域ネタ型（本業外の地元の話題・2026-11-26 masa指示「1日5本」）の検査。"""
import os
import sys

os.environ["SEGMENT_REGISTRY_DRY"] = "1"
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import inspector  # noqa: E402
import nagaoka_local_templates as truth_local  # noqa: E402
import nagaoka_store_local as m  # noqa: E402

fails = []


def check(cond, msg):
    if not cond:
        fails.append(msg)


firsts = [t.split("\n")[0] for _, _, _, t in m.NAGAOKA_STORE_LOCAL]
check(len(firsts) == len(set(firsts)), "1行目が重複している")
truth_firsts = {t.split("\n")[0] for items in truth_local.KINDS.values() for _, _, t in items}
check(not (set(firsts) & truth_firsts), "truthの長岡市の投稿と1行目が同じ原稿がある")
for vid, topic, months, text in m.NAGAOKA_STORE_LOCAL:
    r = m.validate(text)
    check(not r, f"{vid}: {r}")
    ok, reasons = inspector.inspect_post(text, "nagaoka")
    check(ok, f"{vid}: 検品NG {reasons}")
    for w in ("店名", "株式会社", "http", "予約"):
        check(w not in text, f"{vid}: {w} が入っている")
for month in range(1, 13):
    check(len(m.eligible(month)) >= 36, f"{month}月の原稿が{len(m.eligible(month))}本（36本以上ほしい）")

import generate_remix as g  # noqa: E402
from daily_budget import front_n  # noqa: E402

front = g.generate_40_nagaoka_posts()[:front_n("nagaoka")]
hits = [i for i, t in enumerate(front) if m.is_store_local_post(t)]
check(len(front) == 30, f"nagaokaの前半が{len(front)}本（30本のはず）")
done = len(set(firsts) & g._get_recent_first_lines("nagaoka", days=0))   # 本日投稿済みはキューに入らない
check(len(hits) + done >= g.NAGAOKA_STORE_LOCAL_PER_DAY - 1, f"前半30本に地域ネタ型が{len(hits)}本（本日投稿済み{done}本）")
# 生成しただけで投稿していない原稿は使用済みにしない（2026-11-29: 生成の繰り返しで40本を使い切り0本になった）
_orig_load = g._load_segment_registry
g._load_segment_registry = lambda: {g._segment_registry_key(t): {"segment": "NAGAOKA_STORE_LOCAL", "hook": tp, "created": g.TODAY}
                                    for _, tp, _, t in m.NAGAOKA_STORE_LOCAL}
again = g._insert_nagaoka_store_local_posts([], g.TODAY)
g._load_segment_registry = _orig_load
check(len(again) >= g.NAGAOKA_STORE_LOCAL_PER_DAY - done, f"台帳に全原稿がある状態で{len(again)}本しか出ない")
# 一度投稿した原稿は、8日を過ぎていてもキューに入れない（2026-12-24: 投稿側で全部はじかれ12/6から0本になった）
_orig_recent = g._get_recent_first_lines
_pool = [t.split("\n")[0].strip() for _, _, t in m.eligible(int(g.TODAY[5:7]))]
_old = set(_pool[:-3])   # 3本だけ残して、残りは昔投稿したことにする
g._get_recent_first_lines = lambda acct, days=4: _old if days > 30 else set()
left = g._insert_nagaoka_store_local_posts([], g.TODAY)
g._get_recent_first_lines = _orig_recent
check(left and not ({t.split("\n")[0].strip() for t in left} & _old), f"投稿済みの原稿がキューに入る（{len(left)}本）")
# 検査はキューではなく実際の投稿と残りの原稿を数える
from datetime import date  # noqa: E402
import verify_system as v  # noqa: E402
_led = [{"date": "2026-12-23", "text": m.NAGAOKA_STORE_LOCAL[0][3].split("[COMMENT]")[0].strip()}, {"date": "2026-12-23", "text": "別の投稿"}]
n_y, tot_y, stock = v.nagaoka_store_local_actual(_led, date(2026, 12, 24))
check((n_y, tot_y, stock) == (1, 2, len(m.eligible(12)) - 1), f"実投稿の数え方が違う {(n_y, tot_y, stock)}")
topics = [m.topic_of(front[i]) for i in hits]
check(len(topics) == len(set(topics)), f"同じ日に同じ話題が2本: {topics}")

if fails:
    print("FAIL")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print(f"PASS 地域ネタ型 {len(m.NAGAOKA_STORE_LOCAL)}本・前半30本中{len(hits)}本（位置{hits}）")
