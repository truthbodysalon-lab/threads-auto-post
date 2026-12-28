#!/usr/bin/env python3
"""「不安に答える」画像つき投稿の検査（python3 test_image_anxiety.py）。2026-12-05

見るもの:
- 原稿（anxiety_relief_templates.py）が既存の検品を通る
- カード画像を描ける（1600x900）
- image_post.py が 不安_<id>.png に同じidの本文を付ける（別の質問の文を付けない）
- 不安カードを2日続けない
投稿・通信・状態ファイルへの書き込みはしない。
"""
import os
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

os.environ.setdefault("SEGMENT_REGISTRY_DRY", "1")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import anxiety_relief_templates as art
import generate_remix as g
import image_post as ip
import inspector

fails = []


def check(cond, msg):
    if not cond:
        fails.append(msg)


# 1. 原稿の形と内容
check(not art.validate(), f"validate: {art.validate()}")
for acct, posts in art.ANXIETY_POSTS.items():
    check(len(posts) >= 12, f"{acct}: 原稿が12本未満（{len(posts)}本）")
    for pid, p in posts.items():
        t = p["text"]
        tag = f"{acct}/{pid}"
        check(not g._is_ng(t), f"{tag}: _is_ng")
        check(not g._is_seitai_reserve_violation(t), f"{tag}: 予約誘導ルール違反")
        res = inspector.inspect_post(t, acct)
        ok = res[0] if isinstance(res, tuple) else bool(res)   # inspect_post は (合否, 理由の一覧) を返す
        check(ok, f"{tag}: inspector NG {res}")
        check("http" not in t, f"{tag}: URLが入っている")
        # 確認が取れていない運用（支払い・キャンセル・設備・着替えの中身）は書かない
        # 2026-12-05 masa回答で、子連れ（来院できる）・着替え（用意がある）・当日予約（枠が空いていれば）は書いてよくなった
        for w in ("クレジット", "PayPay", "キャンセル料", "返金", "分割", "キッズスペース", "おもちゃ", "ベビーカー", "託児",
                  "手ぶら", "無料で貸"):
            check(w not in t and all(w not in x for x in p["points"]), f"{tag}: 未確認の内容「{w}」")
        # 当日の予約は「枠が空いていれば」を必ず付ける（いつでも当日に入れる、と読める書き方をしない）
        blob = t + " " + " ".join(p["points"])
        if "当日" in blob:
            check("空いていれば" in t and any("空いていれば" in x for x in p["points"]), f"{tag}: 当日予約に「空いていれば」が無い")
            check("お断り" in t, f"{tag}: 当日予約の原稿に「その場しのぎはお断り」が無い")
        # 効果を約束しない
        for w in ("必ず治", "完治", "絶対に", "100%", "治ります"):
            check(w not in t and w not in p["q"] and all(w not in x for x in p["points"]), f"{tag}: 効果の約束「{w}」")

# 2. カードを描ける
with tempfile.TemporaryDirectory() as td:
    from PIL import Image
    for acct in ("truth", "nagaoka"):
        pid, p = next(iter(art.ANXIETY_POSTS[acct].items()))
        out = art.render_card(p, Path(td) / f"不安_{pid}.png")
        check(out.exists() and Image.open(out).size == (1600, 900), f"{acct}: カードの大きさ")

# 3. 本文はカードと同じid
check(ip.category_of("不安_t01.png") == "不安", "category_of が不安を見分けない")
check(ip.pick_recycle_category("不安", "不安") == "不安", "不安が汎用に振り替えられる")
for acct, posts in art.ANXIETY_POSTS.items():
    for pid, p in posts.items():
        check(ip.pick_caption(acct, "不安", f"不安_{pid}.png") == p["text"], f"{acct}/{pid}: 本文がカードと合わない")
check(ip.pick_caption("truth", "不安", "不安_zz99.png") in ip.CAPTIONS["不安"], "台帳に無いidの予備文")

# 4. 不安カードを2日続けない（一時フォルダで確かめる）
with tempfile.TemporaryDirectory() as td:
    root = Path(td)
    orig = ip.SRC
    ip.SRC = root
    try:
        new = root / "truth"
        used = root / "使用済み" / "truth"
        new.mkdir(parents=True)
        used.mkdir(parents=True)
        for n in ("不安_t01.png", "不安_t02.png"):
            (new / n).write_bytes(b"x")
        for n in ("天気_雨_t01.png", "外観_o.jpg", "不安_t03.png"):
            (used / n).write_bytes(b"x")
        now = datetime.now()

        def st_with(last_name):
            return {"used_log": {"truth": {
                "天気_雨_t01.png": {"used_at": (now - timedelta(days=90)).isoformat(), "category": "天気"},
                "外観_o.jpg": {"used_at": (now - timedelta(days=20)).isoformat(), "category": "外観"},
                "不安_t03.png": {"used_at": (now - timedelta(days=8)).isoformat(), "category": "不安"},
                last_name: {"used_at": (now - timedelta(days=1)).isoformat(),
                            "category": ip.category_of(last_name)},
            }}}

        imgs = sorted(new.iterdir())
        # 直前が不安以外 → 新しい不安カードを出す
        src, recycled, _ = ip.choose_source(st_with("外観_a.jpg"), "truth", imgs)
        check(src.name == "不安_t01.png" and not recycled, f"直前が写真の日: {src.name}")
        # 直前が不安 → 使用済みの不安以外を出す（天気は休み。2026-12-29）
        src, recycled, _ = ip.choose_source(st_with("不安_t09.png"), "truth", imgs)
        check(src.name == "外観_o.jpg" and recycled, f"直前が不安の日: {src.name}")
        # 直前が不安・新規に写真あり → その写真を出す
        (new / "内装_new.jpg").write_bytes(b"x")
        src, recycled, _ = ip.choose_source(st_with("不安_t09.png"), "truth", sorted(new.iterdir()))
        check(src.name == "内装_new.jpg" and not recycled, f"新しい写真を優先: {src.name}")
        (new / "内装_new.jpg").unlink()
        # 不安しか残っていなければその日は休み、次の日に不安を出す（2026-12-29）
        (used / "外観_o.jpg").unlink()
        st = st_with("不安_t09.png")
        check(ip.choose_source(st, "truth", imgs) is None, "不安を2日続けて出している")
        st["used_log"]["truth"]["不安_t09.png"]["used_at"] = (now - timedelta(days=2)).isoformat()
        src, recycled, _ = ip.choose_source(st, "truth", imgs)
        check(src.name == "不安_t01.png", f"不安しか無い日の翌日: {src.name}")
        # 新規が空・使用済みだけ（直前が不安）→ 不安以外があればそれ
        for p in new.iterdir():
            p.unlink()
        (used / "外観_b.jpg").write_bytes(b"x")
        st = st_with("不安_t09.png")
        st["used_log"]["truth"]["外観_b.jpg"] = {"used_at": (now - timedelta(days=15)).isoformat(), "category": "外観"}
        src, recycled, _ = ip.choose_source(st, "truth", [])
        check(src.name == "外観_b.jpg" and recycled, f"使用済みだけの日: {src.name}")
        # 14日たっていない画像は使い回さない
        st["used_log"]["truth"]["外観_b.jpg"]["used_at"] = (now - timedelta(days=10)).isoformat()
        check(ip.choose_source(st, "truth", []) is None, "14日たたずに使い回している")
        # 何も無ければ None
        for p in used.iterdir():
            p.unlink()
        check(ip.choose_source({}, "truth", []) is None, "画像なしで None にならない")
    finally:
        ip.SRC = orig

print("OK" if not fails else "\n".join(fails))
sys.exit(1 if fails else 0)
