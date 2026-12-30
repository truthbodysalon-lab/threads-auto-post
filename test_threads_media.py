#!/usr/bin/env python3
"""画像つき投稿（threads_media.py / reel_deck.py / reel_decks.json）のテスト。通信・投稿はしない"""
import json
import os
import tempfile
import unittest
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

os.environ["THREADS_MEDIA"] = "1"
import auto_post as ap
import reel_deck as rd
import reel_deck_add
import threads_media as tm

AT = lambda h, d=30: datetime(2026, 12, d, h, 5, tzinfo=tm.JST)  # noqa: E731
LOG = lambda m: None  # noqa: E731
_rows = tm.rows


class T(unittest.TestCase):
    def setUp(self):
        self.led = {}
        self._render, rd.render = rd.render, lambda e, d, stem: [d / f"{stem}_1.jpg"]   # 描画は test_render だけで確かめる（遅いため）
        tm.rows = lambda a, tail=700: self.led.get(a, [])
        tm._tries.clear()
        os.environ["THREADS_MEDIA"] = "1"

    def tearDown(self):
        tm.rows = _rows
        rd.render = self._render

    def test_bank(self):
        """在庫の全部が、字数・写真・各アカウントの検品を通る。公開の場所なので再生数は書かない"""
        bank = rd.bank()
        self.assertEqual(max(Counter(e["id"] for e in bank).values()), 1)
        self.assertEqual({e["acct"] for e in bank}, set(tm.REEL))
        for e in bank:
            with self.subTest(e["id"]):
                self.assertEqual(reel_deck_add.problems(e), [])

    def test_render(self):
        from PIL import Image
        for a in tm.REEL:
            e = rd.bank(a)[0]
            fs = self._render(e, Path(tempfile.mkdtemp()), a)
            self.assertEqual(len(fs), len(e["pages"]) + 2)
            self.assertLessEqual(len(fs), 20)
            for f in fs:
                with Image.open(f) as im:
                    self.assertEqual(im.size, (1600, 1200))   # Threadsの複数枚は4:3の枠に切られる

    def test_reel_schedule(self):
        for a, (lo, hi, gap) in tm.REEL.items():
            self.led = {}
            tm._tries.clear()
            self.assertIsNone(tm.reel(a, AT(lo - 1), LOG))
            m = tm.reel(a, AT(lo), LOG)
            self.assertEqual((m["kind"], bool(m["text"])), ("reel", True))
            m["used"] = "reel"
            row = {"date": "2026-12-30", **tm.ledger_fields(m, AT(lo))}
            self.assertEqual(row["deck"], m["deck"])
            self.led = {a: [row]}
            tm._tries.clear()
            self.assertIsNone(tm.reel(a, AT(lo), LOG))                      # 同じ日にもう1本は出さない
            nxt = tm.reel(a, AT(lo) + timedelta(days=gap), LOG)
            self.assertNotEqual(nxt["deck"], m["deck"])                      # 次は別の中身
            self.led = {a: [dict(row, deck=e["id"]) for e in rd.bank(a)]}
            tm._tries.clear()
            self.assertIsNone(tm.reel(a, AT(lo) + timedelta(days=10), LOG))  # 14日たつまで同じものは出さない
            self.assertTrue(tm.reel(a, AT(lo) + timedelta(days=14), LOG))
        os.environ["THREADS_MEDIA"] = "0"
        self.assertIsNone(tm.reel("truth", AT(19), LOG))

    def test_reel_order_by_score(self):
        """2回目以降は反応が良かったものから。反応が悪いものは長く休ませる。まだ出していないものが最優先"""
        ids = [e["id"] for e in rd.bank("truth")]
        old, tm.scores = tm.scores, lambda: {ids[2]: {"n": 2, "x": 2.5}, ids[0]: {"n": 2, "x": 0.4}}
        try:
            row = lambda i: {"date": "2026-12-01", "media": "reel", "deck": i}  # noqa: E731
            self.led = {"truth": [row(i) for i in ids]}
            self.assertEqual(tm.reel("truth", AT(19), LOG)["deck"], ids[2])
            tm._tries.clear()
            self.led = {"truth": [row(i) for i in ids[:-1]]}
            self.assertEqual(tm.reel("truth", AT(19), LOG)["deck"], ids[-1])
            tm._tries.clear()
            self.led = {"truth": [row(ids[0])] + [dict(row(i), date="2026-12-29") for i in ids[1:]]}
            self.assertIsNone(tm.reel("truth", AT(19), LOG))
        finally:
            tm.scores = old

    def test_learn(self):
        """反応の集計: 解説画像は同じころのふだんの投稿とくらべ、使い済みの投稿は候補に出さない"""
        import reel_deck_learn as L
        P = lambda i, v, t="本文": {"id": i, "text": t + i, "timestamp": "2026-12-20T10:00:00+0000", "m": {"views": v}}  # noqa: E731
        ps = [P(f"n{k}", 10) for k in range(9)] + [P("big", 90, "当たり"), P("used", 80, "使った"), P("d1", 30, "画像")]
        cand, decks, kinds = L.analyze("truth", ps, [{"post_id": "d1", "media": "reel", "deck": "t-x"}], {"used"})
        self.assertEqual([c["id"] for c in cand], ["big"])
        self.assertEqual((decks, kinds), ({"t-x": [3.0]}, {"reel": [3.0]}))
        self.assertEqual(L.score([3.0]), 1.67)
        self.assertLess(L.score([0.1, 0.1]), tm.WEAK)

    def test_photo(self):
        meta = json.loads((tm.BASE / "assets/photos.json").read_text())
        self.assertTrue(all((tm.PHOTOS / f"{p['id']}.jpg").exists() and set(p["tags"]) <= set(tm.TAG_WORDS) for p in meta))
        p = tm.plan("truth", "首がつらい夕方", AT(10), LOG)
        self.assertEqual(p["kind"], "photo")
        row = {"date": "2026-12-30", "media": "photo", "mh": 10, "photo": p["photo"]}
        self.led["truth"] = [row]
        self.assertIsNone(tm.plan("truth", "首がつらい夕方", AT(16), LOG))     # 画像の投稿は続けない
        self.led["truth"] = [row, {"date": "2026-12-30"}]
        self.assertIsNone(tm.plan("truth", "首がつらい夕方", AT(11), LOG))
        self.assertNotEqual(tm.plan("truth", "首がつらい夕方", AT(16), LOG)["photo"], p["photo"])   # 7日は同じ写真を使わない
        self.assertIsNone(tm.plan("masa", "首がつらい夕方", AT(10), LOG))
        self.assertIsNone(tm.pick_photo("truth", "玄関に小さな腰掛けを置く", AT(9)))
        self.led["zutsu"] = [{"ts": "2026-12-30T08:00", "photo": p["id"]} for p in meta]
        self.assertIsNone(tm.pick_photo("truth", "首がつらい", AT(9)))          # ほかのアカウントが今日使った写真は避ける

    def test_photo_content(self):
        """写真の中身と本文が食い違わない（2026-12-29 院長指示「画像の内容ちゃんと把握して」）"""
        meta = json.loads((tm.BASE / "assets/photos.json").read_text())
        self.assertTrue(all(len(p["shows"]) >= 8 and p["kind"] in ("悩み", "施術", "相談", "人", "場所") and p["who"] in ("", "男", "女") for p in meta))
        ok = lambda t: {p["id"] for p in meta if tm.fit(p, t)}  # noqa: E731
        kinds = lambda t: {p["kind"] for p in meta if p["id"] in ok(t)}  # noqa: E731
        self.assertEqual(ok("肩こりがある日の味噌汁は、わかめと豆腐を足してみて。"), set())
        self.assertEqual(ok("当院は、強く揉んだり骨を鳴らしたりする施術はしていません。") & {p["id"] for p in meta if p["kind"] == "施術"}, set())
        self.assertEqual(kinds("首こりで揉みに行って、3日で戻る。"), {"悩み"})
        self.assertFalse({"neck_m1", "neck_m2", "arm_w1"} & ok("肩こりに悩んでいる50代の女性必見"))
        self.assertEqual(ok("雪の日も通いやすいように、院の前に専用駐車場があります。"), {"entrance"})
        self.assertEqual(ok("頭痛と肩こり、どこがいい？\n長岡駅から車で5分"), {"entrance"})
        self.assertTrue(all("腰" in p["tags"] for p in meta if p["id"] in ok("腰がつらい人いませんか？\n肩も張ります")))
        self.assertEqual(ok("手首が疲れる人へ"), set())
        self.assertEqual(ok("年末の予定を入れる前に、まず休む半日を先に決めてみて。"), set())
        self.assertTrue(ok("長岡市でお客さま対応を終えると\nあごや肩が疲れる人いませんか？"))

    def test_container(self):
        calls = []

        def http(u, d):
            calls.append((u, d))
            return {"status": "FINISHED"} if d is None else {"id": f"c{len(calls)}"}
        self.assertTrue(tm.container("u", "tok", "本文", ["a", "b"], http, sleeper=lambda s: None, extra={"topic_tag": "x"}))
        parent = [d for _, d in calls if d and d.get("media_type") == "CAROUSEL"][0]
        self.assertEqual((parent["text"], len(parent["children"].split(",")), parent["topic_tag"]), ("本文", 2, "x"))
        self.assertFalse(any("threads_publish" in u for u, _ in calls))

    def test_post_reel(self):
        """頭痛・ダイエットの枠: 成功=台帳の行／画像を置けない=いつもの投稿へ／公開で失敗=その枠はもう出さない"""
        def run(fail="", recent=(), dry=False):
            tm._tries.clear()

            def http(u, d, method):
                if fail and fail in u:
                    raise RuntimeError("だめ")
                return {"status": "FINISHED"} if method == "GET" else {"id": "9"}
            return tm.post_reel("zutsu", "20:15", AT(20), "u", "t", [], list(recent), http, LOG, dry, lambda s: False)
        old, tm.host = tm.host, lambda a, fs, log: ["http://x"] * len(fs)
        try:
            ok = run()
            self.assertEqual((ok["media"], ok["id"], ok["slot"]), ("reel", "9", "20:15"))
            self.assertIn("error", run("threads_publish"))
            self.assertIsNone(run(recent=[{"text": ok["text"]}]))
            self.assertEqual(run(dry=True), {})
            tm.host = lambda *a: (_ for _ in ()).throw(RuntimeError("push失敗"))
            self.assertIsNone(run())
        finally:
            tm.host = old

    def test_auto_post_reel_needs_image(self):
        """解説画像を付けられない時は、文だけで出さずに見送る（次の回はいつもの投稿）"""
        old = (tm.prepare, ap._recently_posted_on_threads, ap.api_request)
        os.environ.setdefault(ap.ACCOUNTS["truth"]["token_key"], "t"), os.environ.setdefault(ap.ACCOUNTS["truth"]["uid_key"], "u")
        tm.prepare, ap._recently_posted_on_threads = lambda *a, **k: None, lambda *a: False
        ap.api_request = lambda *a: self.fail("文だけで投稿しようとした")
        try:
            with self.assertRaises(ap._DuplicatePost):
                ap.post_to_threads("truth", "本文", skip_dup=True, media={"kind": "reel", "files": []})
        finally:
            tm.prepare, ap._recently_posted_on_threads, ap.api_request = old


if __name__ == "__main__":
    unittest.main()
