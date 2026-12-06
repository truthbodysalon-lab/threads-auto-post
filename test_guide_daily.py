#!/usr/bin/env python3
"""truth/nagaoka の HPB予約案内・頭痛タイプ診断が各1日1本に収まるか（2026-12-06）。通信なし。"""
import json, tempfile
from pathlib import Path
import auto_post as ap

hpb1 = "一つ目の予約案内です。\n▶ 予約はこちら\nhttps://beauty.hotpepper.jp/x"
hpb2 = "二つ目の予約案内です。\n▶ 予約はこちら\nhttps://beauty.hotpepper.jp/y"
dg1 = "一つ目の診断です。\n" + ap._SHINDAN_URL
dg2 = "二つ目の診断です。\n" + ap._SHINDAN_URL
q = [hpb1, hpb2, dg1, dg2, "ふつうの投稿です。"]
orig = ap.ACCOUNTS["truth"]["posted"]
try:
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "p.jsonl"
        ap.ACCOUNTS["truth"]["posted"] = f
        f.write_text("")
        assert not any(ap._guide_done_today("truth", "2099-01-01", t, q) for t in q)
        ap.mark_posted("truth", "2099-01-01", 0, "x", "一つ目の予約案内です。", orig_text=hpb1)
        assert ap._guide_done_today("truth", "2099-01-01", hpb2, q)
        assert ap._guide_done_today("truth", "2099-01-01", hpb2, [hpb2])  # キュー再生成後も印で判定
        assert not ap._guide_done_today("truth", "2099-01-01", dg1, q)
        assert not ap._guide_done_today("truth", "2099-01-02", hpb2, q)
        # 印の無い旧形式の行はキューの1文目で照合
        f.write_text(json.dumps({"date": "2099-01-01", "text": "一つ目の診断です。"}, ensure_ascii=False) + "\n")
        assert ap._guide_done_today("truth", "2099-01-01", dg2, q)
        assert not ap._guide_done_today("truth", "2099-01-01", "ふつうの投稿です。", q)
        assert not ap._guide_done_today("masa", "2099-01-01", dg2, q)
finally:
    ap.ACCOUNTS["truth"]["posted"] = orig
print("OK test_guide_daily")
