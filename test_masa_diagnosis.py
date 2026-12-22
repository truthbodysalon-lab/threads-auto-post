#!/usr/bin/env python3
"""@masahide_takahashi_ 診断型(masa_diagnosis_templates.py)の検査（python3 test_masa_diagnosis.py）。2026-12-02
(1) 全原稿が validate / _hero_reject_reason / 検品ゲートを通る
(2) 挿入後もキューの長さが変わらず、導線アンカー投稿が全て同じ位置に残る（合成キュー・実生成の両方）
(3) 8日以内に使った原稿・直近8日の1行目と同じ原稿は出さない／足りない日は本数を減らす
ファイルは書かない（segment_registry はメモリ上の台帳に差し替え・検品ログは書かない）。"""
import os, sys
from datetime import date, timedelta
os.environ["SEGMENT_REGISTRY_DRY"] = "1"
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import generate_remix as g
import inspector
import masa_diagnosis_templates as m

inspector._log_ng = lambda *a, **k: None   # _final_inspection_pass(log=True) でも inspection_log.jsonl を書かない

fails = []
ALL = m.eligible()
DIAG_TEXTS = {t for _v, t in ALL}

# ── (1) 原稿の検品 ──
firsts = {}
for vid, text in ALL:
    if m.validate(text):
        fails.append(f"validate NG {vid}: {m.validate(text)}")
    r = g._hero_reject_reason(text, "masa")
    if r:
        fails.append(f"_hero_reject_reason NG {vid}: {r}")
    if g._is_ng(text):
        fails.append(f"_is_ng {vid}")
    for pn in ("masa_diagnosis", None):
        ok, why = inspector.inspect_post(text, "masa", pattern_name=pn, log=False)
        if not ok:
            fails.append(f"検品NG({pn}) {vid}: {why}")
    f = text.split("\n")[0]
    if f in firsts:   # 同じ1行目は台帳キーが同じ＝同じ8日間に片方しか出ない（失敗にはしない）
        print(f"注意: 1行目が同じ原稿 {firsts[f]} / {vid}（8日間に片方だけ出る）")
    firsts[f] = vid
usable = [t for _v, t in ALL if g._masa_diagnosis_ok(t)]
if len(g._final_inspection_pass(list(usable), "masa")) != len(usable):
    fails.append("_final_inspection_pass で落ちる診断型原稿がある")

# ── メモリ上の台帳 ──
REG = {}
g._load_segment_registry = lambda: dict(REG)
def _save(r):
    REG.clear(); REG.update(r)
g._save_segment_registry = _save
RECENT_FIRST = set()
g._get_recent_first_lines = lambda acct, days=4: set(RECENT_FIRST)


def synthetic_queue():
    """30本。0,4,7,10,13,20番目に導線（プロフィール診断・AI時短・セグメント等の代わり）。それ以外は通常枠。"""
    anchors = {i: f"アンカー{i}\nプロフィールのリンクから3問の診断へ" for i in (0, 4, 7, 10, 13, 20)}
    normal = [f"通常{i}\n本文です。" for i in range(30)]
    posts = [anchors.get(i, normal[i]) for i in range(30)]
    return posts, set(normal), anchors


# ── (2) 合成キュー: 長さ・アンカー位置・先頭12本だけ ──
posts, normal, anchors = synthetic_queue()
out = g._insert_masa_diagnosis_posts(list(posts), "2026-12-02", normal)
if len(out) != len(posts):
    fails.append(f"キューの長さが変わった {len(posts)}→{len(out)}")
for i, a in anchors.items():
    if out[i] != a:
        fails.append(f"導線アンカー{i}が動いた/消えた")
ins = [i for i, p in enumerate(out) if p in DIAG_TEXTS]
if len(ins) != g.MASA_DIAGNOSIS_PER_DAY:
    fails.append(f"診断型が{len(ins)}本（{g.MASA_DIAGNOSIS_PER_DAY}本のはず）")
if any(i >= g.MASA_DIAGNOSIS_HEAD for i in ins):
    fails.append(f"先頭{g.MASA_DIAGNOSIS_HEAD}本より後ろに入った: {ins}")
if any(out[i] == posts[i] for i in ins) or any(i in anchors for i in ins):
    fails.append("導線を置き換えた")
reg_diag = [e for e in REG.values() if e.get("segment") == "MASA_DIAGNOSIS"]
if len(reg_diag) != len(ins):
    fails.append(f"segment_registry の登録数が合わない {len(reg_diag)} vs {len(ins)}")
kinds = {e["hook"] for e in reg_diag}
if kinds != {"A", "B"}:
    fails.append(f"A/Bの両方が出ていない: {kinds}")

# ── (2t) テスト投稿は差し替えない（2026-12-22 本人指示） ──
REG.clear()
posts, normal, _a = synthetic_queue()
tests_at = {1: "insta_pain", 2: "insta_pain", 6: "repeat_close"}
for i, ax in tests_at.items():
    REG[g._segment_registry_key(posts[i])] = {"segment": "I01" if ax == "insta_pain" else "R01", "hook": "low",
                                              "created": "2026-12-02", "acct": "masa", "axis": ax}
out = g._insert_masa_diagnosis_posts(list(posts), "2026-12-02", normal)
for i in tests_at:
    if out[i] != posts[i]:
        fails.append(f"テスト投稿({i})を差し替えた")
_free = g.MASA_DIAGNOSIS_HEAD - sum(i < g.MASA_DIAGNOSIS_HEAD for i in anchors) - len(tests_at)   # 差し替えてよい枠
if sum(p in DIAG_TEXTS for p in out) != min(g.MASA_DIAGNOSIS_PER_DAY, _free):
    fails.append("テスト投稿以外の空き枠に診断型が入っていない")

# ── (3) 8日以内の再使用をしない／足りない日は減らす ──
REG.clear()
last_used = {}
counts = []
d0 = date(2026, 12, 2)
for day in range(20):
    today = (d0 + timedelta(days=day)).isoformat()
    posts, normal, _a = synthetic_queue()
    out = g._insert_masa_diagnosis_posts(list(posts), today, normal)
    if len(out) != len(posts):
        fails.append(f"{today}: キューの長さが変わった")
    got = [p for p in out if p in DIAG_TEXTS]
    counts.append(len(got))
    for t in got:
        k = g._segment_registry_key(t)
        if k in last_used and (date.fromisoformat(today) - last_used[k]).days < g.MASA_DIAGNOSIS_REUSE_DAYS:
            fails.append(f"{today}: {last_used[k]} に使った原稿を再使用 {t.splitlines()[0]}")
        last_used[k] = date.fromisoformat(today)
if max(counts) > g.MASA_DIAGNOSIS_PER_DAY:
    fails.append(f"1日の本数が上限超え: {counts}")
# 直近8日に投稿した1行目と同じ原稿は出さない
REG.clear()
RECENT_FIRST.update(t.split("\n")[0].strip() for t in usable)
posts, normal, _a = synthetic_queue()
if any(p in DIAG_TEXTS for p in g._insert_masa_diagnosis_posts(list(posts), "2026-12-02", normal)):
    fails.append("直近8日の1行目と同じ原稿を出した")
RECENT_FIRST.clear()
# 同じ日の作り直しは同じ原稿を選び直す（プールを減らさない）
REG.clear()
posts, normal, _a = synthetic_queue()
a1 = {p for p in g._insert_masa_diagnosis_posts(list(posts), "2026-12-02", normal) if p in DIAG_TEXTS}
a2 = {p for p in g._insert_masa_diagnosis_posts(list(posts), "2026-12-02", normal) if p in DIAG_TEXTS}
if a1 != a2:
    fails.append("同じ日の作り直しで別の原稿を選んだ")

# ── (2') 実生成: generate_30_masa_posts の中の挿入前後を比べる ──
REG.clear()
captured = {}
_orig = g._insert_masa_diagnosis_posts
def _spy(posts, today, base_normal):
    captured["before"] = list(posts)
    captured["normal"] = set(base_normal)
    res = _orig(posts, today, base_normal)
    captured["after"] = list(res)
    return res
g._insert_masa_diagnosis_posts = _spy
q = g.generate_30_masa_posts()
g._insert_masa_diagnosis_posts = _orig
b, a = captured.get("before", []), captured.get("after", [])
if len(q) != g.QUEUE_LEN or len(a) != len(b):
    fails.append(f"実生成: キューの長さ {len(b)}→{len(a)}（QUEUE_LEN={g.QUEUE_LEN}）")
changed = [i for i in range(len(b)) if b[i] != a[i]]
# 2026-12-02 本人指示で、先頭の旧ルールの投稿も置き換え対象。残すのは導線・ヒーロー・LINE言及だけ
_hero_first = {h.split("\n")[0].strip() for h in g._load_hero_posts("masa", include_posted=True)}
def _protected(p):
    return (g._is_anchor_post(p) or p.split("\n")[0].strip() in _hero_first
            or any(w in p for w in ("LINE", "ライン", "lin.ee", "プロフィールのリンク"))
            or g._is_masa_segment_test(p, REG))
for i in changed:
    if _protected(b[i]) or i >= g.MASA_DIAGNOSIS_HEAD:
        fails.append(f"実生成: 保護枠({i})を置き換えた: {b[i].splitlines()[0]}")
    if a[i] not in DIAG_TEXTS:
        fails.append(f"実生成: 診断型以外が入った({i})")
if len(g._final_inspection_pass(list(q), "masa")) != len(q):
    fails.append("実生成: _final_inspection_pass で落ちる投稿がある")
n_diag = len(changed)   # 今回の挿入で置き換えた本数（hero_masa.json 由来の同じ原稿は数えない）

if fails:
    print("FAIL")
    for x in fails:
        print(" -", x)
    sys.exit(1)
print(f"OK: 診断型 {len(ALL)}本（挿入に使える{len(usable)}本）・20日の本数推移 {counts}・"
      f"実生成で先頭{g.MASA_DIAGNOSIS_HEAD}本中{n_diag}本を診断型に置換・全検査通過")
