#!/usr/bin/env python3
"""写真・解説スライド（threads_media.py / slide_deck.py）のテスト。通信・投稿はしない"""
import json
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

os.environ["THREADS_MEDIA"] = "1"
import slide_deck as sd
import threads_media as tm

GOOD = {"title": "夕方の首こり/画面の高さから", "points": [{"head": "画面を目の高さに", "body": "画面を目の高さに近づけると、うつむく時間が短くなります。"},
        {"head": "遠くをながめる", "body": "1時間に1回、窓の外の遠くを20秒ながめましょう。"}], "action": "画面を目の高さに近づける"}
TEXT = "夕方の首こりがつらい方へ\n画面を目の高さに近づける。うつむく時間が短くなります。\n1時間に1回、窓の外の遠くを20秒ながめる。首の負担が集まりにくくなります。画面の前の時間が長い人ほど試してください。"
AT = lambda h: datetime(2026, 12, 30, h, 5, tzinfo=tm.JST)  # noqa: E731
llm = lambda d: (lambda s, u, log: json.dumps(d, ensure_ascii=False))  # noqa: E731


class T(unittest.TestCase):
    def setUp(self):
        self.led, self._rows = {}, tm.rows
        tm.rows = lambda a, tail=700: self.led.get(a, [])
        tm._tries.clear()
        os.environ["THREADS_MEDIA"] = "1"

    def tearDown(self):
        tm.rows = self._rows

    def deck(self, d, acct="truth"):
        return tm.make_deck(acct, TEXT, lambda t: [], lambda m: None, llm=llm(d))

    def test_deck(self):
        self.assertTrue(self.deck(GOOD))
        self.assertIsNone(self.deck({"skip": True}))
        self.assertIsNone(self.deck(dict(GOOD, action="必ず治るので画面を直す")))
        self.assertIsNone(self.deck(dict(GOOD, action="1日3回、画面を見直す")))               # 投稿文に無い数字
        self.assertIsNone(self.deck(dict(GOOD, action="骨盤と自律神経と血流を整える")))         # 話を足している
        self.assertIsNone(self.deck(dict(GOOD, points=GOOD["points"][:1])))
        self.assertIsNone(tm.make_deck("truth", TEXT, lambda t: ["だめ"], lambda m: None, llm=llm(GOOD)))   # 検品NG

    def test_masa_has_no_store(self):
        self.assertIsNone(self.deck(dict(GOOD, title="長岡の整体院/画面の高さから"), "masa"))

    def test_render(self):
        from PIL import Image
        for a in sd.THEMES:
            fs = sd.render(GOOD, a, Path(tempfile.mkdtemp()), a, tm.PHOTOS / "neck_w1.jpg" if a != "masa" else None)
            self.assertEqual(len(fs), 4)
            for f in fs:
                self.assertEqual(Image.open(f).size, (1600, 900))

    def test_plan(self):
        go = lambda h, text=TEXT, a="truth", d=GOOD: tm.plan(a, text, [], AT(h), lambda t: [], lambda m: None, llm=llm(d))  # noqa: E731
        m = go(9)
        self.assertEqual((m["kind"], bool(m["photo"])), ("slides", True))       # 朝は写真の表紙
        self.assertIsNone(go(13)["photo"])                                       # 昼はキャラクター
        day = {"date": "2026-12-30", "media": "slides", "mh": 9, "photo": m["photo"]}
        self.led["truth"] = [day]
        self.assertIsNone(go(9))                                                 # 画像の投稿は続けない
        self.led["truth"] = [day, {"date": "2026-12-30"}]
        p = go(10)
        self.assertEqual(p["kind"], "photo")
        self.assertNotEqual(p["photo"], m["photo"])                              # 7日は同じ写真を使わない
        self.led["truth"] = [day, dict(day, media="photo", mh=10), {"date": "2026-12-30"}]
        self.assertIsNone(go(10))
        self.led = {}
        self.assertIsNone(go(9, "年越しそばは何時に食べますか？"))                 # 合う写真も解説も無い
        self.assertIsNone(go(3))
        os.environ["THREADS_MEDIA"] = "0"
        self.assertIsNone(go(9))

    def test_photo_rules(self):
        meta = json.loads((tm.BASE / "assets/photos.json").read_text())
        self.assertTrue(all((tm.PHOTOS / f"{p['id']}.jpg").exists() and set(p["tags"]) <= set(tm.TAG_WORDS) for p in meta))
        self.assertIsNone(tm.pick_photo("truth", "玄関に小さな腰掛けを置く", AT(9)))
        for p in meta:
            self.led.setdefault("zutsu", []).append({"ts": "2026-12-30T08:00", "photo": p["id"]})
        self.assertIsNone(tm.pick_photo("truth", "首がつらい", AT(9)))           # ほかのアカウントが今日使った写真は避ける

    def test_container_and_fallback(self):
        calls = []

        def http(u, d):
            calls.append((u, d))
            return {"status": "FINISHED"} if d is None else {"id": f"c{len(calls)}"}
        cid = tm.container("u", "tok", "本文", ["a", "b"], http, sleeper=lambda s: None, extra={"topic_tag": "x"})
        parent = [d for _, d in calls if d and d.get("media_type") == "CAROUSEL"][0]
        self.assertEqual((parent["text"], len(parent["children"].split(",")), parent["topic_tag"]), ("本文", 2, "x"))
        self.assertFalse(any("threads_publish" in u for u, _ in calls))
        self.assertTrue(cid)
        old, tm.host = tm.host, lambda *a: (_ for _ in ()).throw(RuntimeError("push失敗"))
        try:
            m = {"kind": "slides", "files": []}
            self.assertIsNone(tm.prepare("truth", "u", "t", "本文", m, http, lambda x: None))
            self.assertEqual(tm.ledger_fields(m), {})
            with self.assertRaises(RuntimeError):
                tm.prepare("truth", "u", "t", "本文", m, http, lambda x: None, is_fatal=lambda e: True)
        finally:
            tm.host = old


if __name__ == "__main__":
    unittest.main()
