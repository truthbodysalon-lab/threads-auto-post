"""threads_ready.py（公開前の待ち・やり直し・停止の知らせ）の検査。通信なし。"""
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import diet_threads as D
import threads_ready as R
import zutsu_threads as Z

JST = timezone(timedelta(hours=9))
# 2026-12-31 20:03 に実際に出たエラーの形
NOT_FOUND = ('HTTP 400: {"error":{"message":"The requested resource does not exist","code":24,"type":"OAuthException",'
             '"error_subcode":4279009,"is_transient":false,"error_user_msg":"The media with id 1817 cannot be found."}}')
LIMIT = 'HTTP 400: {"error":{"message":"Application request limit reached","type":"OAuthException","code":4}}'
AUTH = 'HTTP 400: {"error":{"message":"Invalid OAuth access token","type":"OAuthException","code":190}}'


class Api:
    """偽のAPI。公開は下書きごとに1回だけ成功する"""
    def __init__(self, statuses=("FINISHED",), publish_errors=()):
        self.statuses, self.errors = list(statuses), list(publish_errors)
        self.created, self.tried, self.out = [], [], []

    def __call__(self, url, data=None, method="GET"):
        if url.endswith("/threads_publish"):
            cid = data["creation_id"]; self.tried.append(cid)
            if self.errors:
                raise RuntimeError(self.errors.pop(0))
            assert cid not in self.out, "二重投稿"
            self.out.append(cid)
            return {"id": "P" + cid}
        if url.endswith("/threads"):
            self.created.append(data); return {"id": f"c{len(self.created)}"}
        st = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
        if st.startswith("HTTP"):
            raise RuntimeError(st)
        return {"status": st}


class TestPublish(unittest.TestCase):
    def go(self, api, **kw):
        self.slept = []
        return R.publish(api, "B", "u", "c1", "t", D.is_pause_error, self.slept.append, **kw)

    def test_waits_until_finished(self):
        api = Api(["IN_PROGRESS", NOT_FOUND, "FINISHED"])
        self.assertEqual(self.go(api), "Pc1"); self.assertEqual(api.tried, ["c1"]); self.assertEqual(self.slept, [3, 3])

    def test_not_found_retries_same_draft_once_published(self):
        api = Api(publish_errors=[NOT_FOUND, NOT_FOUND])
        self.assertEqual(self.go(api), "Pc1"); self.assertEqual(api.tried, ["c1"] * 3); self.assertEqual(api.out, ["c1"])

    def test_other_errors_never_retried(self):
        for e in (LIMIT, AUTH, "HTTP 500: x", "通信エラー: timed out"):
            api = Api(publish_errors=[e])
            with self.assertRaises(RuntimeError):
                self.go(api)
            self.assertEqual(api.tried, ["c1"], e)

    def test_broken_draft_is_not_published_and_not_pause(self):
        for st in ("ERROR", "EXPIRED"):
            api = Api([st])
            with self.assertRaises(RuntimeError) as c:
                self.go(api)
            self.assertEqual(api.tried, []); self.assertFalse(D.is_pause_error(str(c.exception)))

    def test_gives_up_after_three(self):
        api = Api(publish_errors=[NOT_FOUND] * 5)
        with self.assertRaises(RuntimeError):
            self.go(api)
        self.assertEqual(len(api.tried), 3)


class TestBothAccounts(unittest.TestCase):
    def setUp(self):
        self.keep = [(m, m._http, m.time.sleep) for m in (D, Z)]
        R_sleep = self.R_sleep = R.time.sleep
        R.time.sleep = lambda s: None
        self.addCleanup(lambda: setattr(R.time, "sleep", R_sleep))
        for m, h, _ in self.keep:
            self.addCleanup(setattr, m, "_http", h)

    def test_not_found_is_not_a_pause_but_limits_are(self):
        for m in (D, Z):
            self.assertFalse(m.is_pause_error(NOT_FOUND))
            for e in (LIMIT, AUTH, "HTTP 429: x", 'HTTP 400: {"error":{"code":368,"error_subcode":1}}'):
                self.assertTrue(m.is_pause_error(e), e)

    def test_every_publish_path_survives_the_1231_error(self):
        nosleep = lambda s: None
        paths = {"diet text": (D, lambda: D.publish_text("t", "u", "本文")),
                 "diet reply": (D, lambda: D.publish_text("t", "u", "続き", "p1")),
                 "zutsu text": (Z, lambda: Z.publish_text("t", "u", "本文")),
                 "zutsu reply": (Z, lambda: Z.publish_reply("t", "u", "続き", "p1", nosleep)),
                 "zutsu image": (Z, lambda: Z.publish_image("t", "u", "本文", "http://x/i.png", nosleep))}
        for name, (m, f) in paths.items():
            api = m._http = Api(["IN_PROGRESS", "FINISHED"], [NOT_FOUND])
            self.assertEqual(f(), "Pc1", name); self.assertEqual(len(api.created), 1, name); self.assertEqual(api.out, ["c1"], name)


class TestReminder(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.p = Path(t.name) / "pause.json"

    def write(self, **kw):
        self.p.write_text(json.dumps({"since": "2026-12-31T20:03:51+09:00", "reason": "理由X", "slot": "20:00", **kw}), encoding="utf-8")

    def at(self, d, h):
        return R.paused_reminder(self.p, datetime(2027 if d < 10 else 2026, 1 if d < 10 else 12, d, h, 0, tzinfo=JST), "ダイエット")

    def test_once_a_day_from_next_day_after_8(self):
        self.write()
        self.assertIsNone(self.at(31, 21)); self.assertIsNone(self.at(1, 6))
        msg = self.at(1, 8)
        self.assertTrue(msg.startswith("🙋手動操作のお願い")); self.assertIn("12/31 20:03", msg); self.assertIn("理由X", msg)
        self.assertIsNone(self.at(1, 9)); self.assertIsNotNone(self.at(2, 8))
        self.assertEqual(json.loads(self.p.read_text(encoding="utf-8"))["slot"], "20:00")

    def test_hand_made_pause_is_silent(self):
        self.p.write_text("{}", encoding="utf-8"); self.assertIsNone(self.at(2, 12))

    def test_run_notifies_while_paused_without_api(self):
        boom = lambda *a, **k: self.fail("停止中にAPIを呼んではいけない")
        for m, slot in ((D, "08:30"), (Z, "08:30")):
            self.write(); notes, orig = [], m.notify
            m.notify = notes.append
            try:
                for _ in range(2):
                    m.run(slot=slot, now=datetime(2027, 1, 2, 8, 30, tzinfo=JST), fetch=boom, publisher=boom, generator=boom, pause_path=self.p)
            finally:
                m.notify = orig
            self.assertEqual(len(notes), 1)


if __name__ == "__main__":
    unittest.main()
