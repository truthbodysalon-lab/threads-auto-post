#!/usr/bin/env python3
"""院長の声の原稿(truth_owner_voice.py)と差し込みの検査（python3 test_truth_owner_voice.py）。2026-12-24
台帳・registry は書きかえない。「」の原文照合は正本(~/ig_reels_zutsu/owner_words.md)がある Mac でだけ行う。"""
import os, sys, json, random, tempfile
from pathlib import Path
os.environ["SEGMENT_REGISTRY_DRY"] = "1"
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import generate_remix as g
import inspector
import truth_owner_voice as v
from daily_budget import front_n

fails = []
SOURCE = Path.home() / "ig_reels_zutsu" / "owner_words.md"

# ── 原稿 ──
fails += v.check_all(SOURCE)
active = [d for d in v.DRAFTS if not d.hold]
if len(active) < 50:   # 8本/日で約6日分。下回ったら補充する
    fails.append(f"差し込める原稿が50本未満: {len(active)}")
if any(d.hold for d in v.DRAFTS):   # G04・G05・H14 は 2026-12-24 に院長のOKで解除
    fails.append("院長確認待ち(hold)の原稿が残っている")
if not g.TRUTH_OWNER_VOICE_ENABLED:
    fails.append("本番のスイッチが False（2026-12-24 院長のOKで True が正しい）")
ratio = sum("[COMMENT]" in d[3] for d in v.DRAFTS) / len(v.DRAFTS)
if not 0.25 <= ratio <= 0.4:
    fails.append(f"ツリーの割合が約3割でない: {ratio:.2f}")
for oid, pillar, refs, text in v.DRAFTS:
    ok, why = inspector.inspect_post(text, "truth", log=False)
    if not ok:
        fails.append(f"検品NG {oid}: {why}")
    if g._is_ng(text) or g._is_seitai_reserve_violation(text) or g._is_funnel_post(text):
        fails.append(f"既存ガードNG/導線扱い {oid}")

# 検品が実際に落とすこと（故障注入）
base = "肩こりの方へ。\n僕は毎日の過ごし方も一緒に見ています。体の状態を一つずつ確かめていきます。"
src = {"K1": "体は「関節が動くか動かないか」で見る。"}
def bad(text, refs=("K1",), source=None):
    return v.validate("X", "考え方", refs, text, source)
if bad(base):
    fails.append(f"正常な文が落ちた: {bad(base)}")
for label, text, refs, source in [
    ("僕なし", base.replace("僕は", ""), ("K1",), None),
    ("当院", base + "当院では。", ("K1",), None),
    ("効果の断言", base + "これで良くなります。", ("K1",), None),
    ("伝聞", base + "効くと言われています。", ("K1",), None),
    ("URL", base + "http://example.com", ("K1",), None),
    ("金額", base + "3000円です。", ("K1",), None),
    ("根拠ID", base, ("Z9",), None),
    ("短い", "僕は見ます。", ("K1",), None),
    ("空行", base + "\n\n続き", ("K1",), None),
    ("原文と違う「」", base + "「関節が必ず大事」", ("K1",), src),
]:
    if not bad(text, refs, source):
        fails.append(f"検品が素通し: {label}")
if not v.check_all(drafts=[("a", "考え方", ("K1",), base), ("b", "考え方", ("K1",), base)]):
    fails.append("1行目の重複を検出できない")

# ── 台帳と選び方（一時ファイル）──
with tempfile.TemporaryDirectory() as td:
    led = Path(td) / "posted.jsonl"
    first = v.pick(led, "2026-12-25", 8)
    if [d[0] for d in first] != [d[0] for d in active[:8]]:
        fails.append("台帳が空のとき先頭から8本にならない")
    from duplicate_guard import normalize_text as nz
    rows = [{"date": "2026-12-25", "text": nz(d[3]), "pk": nz(d[3])} for d in first[:3]]
    led.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    same_day = v.pick(led, "2026-12-25", 8)
    if [d[0] for d in same_day] != [d[0] for d in first[3:]]:
        fails.append("同じ日の再生成で合計が8本を超える/投稿済みが再使用される")
    next_day = v.pick(led, "2026-12-26", 8)
    if len(next_day) != 8 or {d[0] for d in next_day} & {d[0] for d in first[:3]}:
        fails.append("翌日に投稿済みが再使用される")
    led.write_text("".join(json.dumps({"date": "2026-12-20", "text": nz(d[3])}, ensure_ascii=False) + "\n"
                           for d in active[:-3]), encoding="utf-8")
    if len(v.pick(led, "2026-12-26", 8)) != 3:
        fails.append("残り3本のときに3本にならない")

# ── キューへの差し込み ──
g.TODAY = "2026-12-25"
import daily_budget
daily_budget._today_jst = lambda: "2026-12-25"
front = front_n("truth")
owner = {d[3] for d in v.DRAFTS if not d.hold}
held = {d[3] for d in v.DRAFTS if d.hold}

def build(enabled, seed):
    g.TRUTH_OWNER_VOICE_ENABLED = enabled
    random.seed(seed)
    return g.generate_30_posts()

for seed in range(1, 9):
    off, on = build(False, seed), build(True, seed)
    # False のとき差し込みが無いのと同じ出力（差し込み関数を素通しに置き換えた結果と一致）
    real = g._replace_with_owner_voice
    g._replace_with_owner_voice = lambda posts, common, today: posts
    plain = build(False, seed)
    g._replace_with_owner_voice = real
    if off != plain:
        fails.append("スイッチ False で出力が変わる")
    if owner & set(off):
        fails.append("スイッチ False で院長原稿が混ざる")
    # 隣り合わないよう間をあけるので、空き枠が少ない日は1本少なくなる（長岡の原稿を補充した後は枠が減った）
    diff = [i for i, (a, b) in enumerate(zip(off, on)) if a != b]
    n = sum(p in owner for p in on)
    if len(off) != len(on) or not g.TRUTH_OWNER_VOICE_PER_DAY - 1 <= n <= g.TRUTH_OWNER_VOICE_PER_DAY or len(diff) != n or any(on[i] not in owner or i >= front for i in diff):
        fails.append(f"差し込みが想定外: 院長{n}本 差分{diff} 本数{len(off)}→{len(on)}")
    if held & set(on):
        fails.append("確認待ちの原稿がキューに入る")
    run = longest = 0
    for p in on[:front]:
        run = run + 1 if p in owner else 0
        longest = max(longest, run)
    if longest > 1:
        fails.append(f"院長の投稿が{longest}本続く")
    for p in (off[i] for i in diff):
        if any(k in p for k in ("lin.ee", "beauty.hotpepper", g.SHINDAN_URL, "長岡")):
            fails.append(f"案内・長岡の投稿を置き換えた: {p[:30]}")
    if any(p not in g._final_inspection_pass([p], "truth") for p in on if p in owner):
        fails.append("院長原稿が最終検品で落ちる")
g.TRUTH_OWNER_VOICE_ENABLED = False

if fails:
    print("NG", len(fails)); print("\n".join(fails)); sys.exit(1)
print(f"OK 原稿{len(v.DRAFTS)}本(差し込み対象{len(active)}本)・ツリー{ratio:.0%}・1日{g.TRUTH_OWNER_VOICE_PER_DAY}本・原文照合={'した' if SOURCE.exists() else 'していない(正本なし)'}")
