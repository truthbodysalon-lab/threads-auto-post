#!/usr/bin/env python3
"""git_push_safe / image_post.to_landscape のテスト（使い捨ての bare リポジトリ。ネットワーク・投稿なし）

再現する条件（2026-12-24 に頭痛Threadsの図解が文字だけになった原因）: 浅い clone・名前の設定なし・ほかの push と重なる
"""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import git_push_safe as G

SEED = ["-c", "user.name=o", "-c", "user.email=o@example.com"]


def g(d, *a):
    return subprocess.run(["git", "-C", str(d), *a], capture_output=True, text=True, check=True).stdout.strip()


class GitBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.t = t = Path(self.tmp.name)
        (t / "home").mkdir()
        self.env = dict(os.environ)
        for k in [k for k in os.environ if k.startswith("GIT_")]:
            del os.environ[k]
        os.environ.update(HOME=str(t / "home"), XDG_CONFIG_HOME=str(t / "home"), GIT_CONFIG_NOSYSTEM="1",
                          GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="user.useConfigOnly", GIT_CONFIG_VALUE_0="true")
        g(t, "init", "-q", "--bare", "-b", "main", "o.git")
        url = (t / "o.git").as_uri()
        g(t, "clone", "-q", url, "seed")
        for i in (1, 2):
            self.other_push(f"s{i}", "x")
        g(t, "clone", "-q", "--depth", "1", url, "act")
        self.act = t / "act"
        self.logs = []

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.env)
        self.tmp.cleanup()

    def other_push(self, name, body):
        p = self.t / "seed" / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body)
        g(self.t / "seed", "add", ".")
        g(self.t / "seed", *SEED, "commit", "-qm", name)
        g(self.t / "seed", "push", "-q", "origin", "HEAD:main")

    def new_file(self, name="images/a.png", body="png"):
        f = self.act / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(body)
        return f

    def assert_clean(self):
        self.assertEqual(g(self.act, "rev-parse", "--abbrev-ref", "HEAD"), "main")
        self.assertFalse((self.act / ".git" / "rebase-merge").exists())


class TestPush(GitBase):
    def test_no_identity_and_concurrent_push(self):
        self.other_push("other", "y")
        f = self.new_file()
        self.assertTrue(G.commit_and_push(self.act, [f], "fig", self.logs.append, ("origin", "main"), force_bot=True))
        self.assert_clean()
        self.assertEqual(g(self.t / "o.git", "show", "main:images/a.png"), "png")

    def test_identity_fallback_for_image_post(self):
        self.other_push("other", "y")
        self.assertTrue(G.commit_and_push(self.act, [self.new_file()], "img", self.logs.append))
        self.assert_clean()

    def test_conflict_aborts_and_logs(self):
        self.other_push("same", "theirs")
        f = self.new_file("same", "mine")
        self.assertFalse(G.commit_and_push(self.act, [f], "c", self.logs.append, ("origin", "main")))
        self.assert_clean()
        self.assertEqual(f.read_text(), "mine")
        self.assertTrue(any("pull --rebase 失敗" in x for x in self.logs), self.logs)

    def test_image_post_uses_it(self):
        import image_post as ip
        base, log = ip.BASE, ip.log
        ip.BASE, ip.log = self.act, self.logs.append
        try:
            self.other_push("other", "y")
            self.assertTrue(ip.git_push([self.new_file()], "img"))
        finally:
            ip.BASE, ip.log = base, log
        self.assert_clean()

    def test_redact(self):
        s = G.redact("fatal: https://x-access-token:ghp_abc123@github.com/o/r failed\nAuthorization: Bearer zzz")
        self.assertNotIn("ghp_abc123", s)
        self.assertNotIn("zzz", s)
        self.assertIn("github.com", s)


class TestLandscape(unittest.TestCase):
    def make(self, size, color=(10, 120, 200)):
        from PIL import Image
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = Path(self.tmp.name) / "a.jpg"
        Image.new("RGB", size, color).save(p, "JPEG", quality=95)
        return p

    def run_on(self, size):
        from PIL import Image
        import image_post as ip
        p = self.make(size)
        changed = ip.to_landscape(p)
        with Image.open(p) as im:
            return changed, im.size, im.convert("RGB").getpixel((5, 5))

    def test_portrait_and_square_are_matted_without_crop(self):
        for size in ((1440, 1920), (1440, 1440), (1200, 1000)):
            changed, out, corner = self.run_on(size)
            self.assertTrue(changed)
            self.assertEqual(out, (1600, 900))
            self.assertTrue(all(abs(a - b) <= 4 for a, b in zip(corner, (10, 120, 200))), corner)

    def test_whole_picture_is_kept(self):
        from PIL import Image, ImageDraw
        import image_post as ip
        p = self.make((900, 1600), (255, 255, 255))
        with Image.open(p) as im:
            im = im.convert("RGB")
        d = ImageDraw.Draw(im)
        d.rectangle([0, 0, 899, 79], fill=(255, 0, 0))
        d.rectangle([0, 1520, 899, 1599], fill=(0, 0, 255))
        im.save(p, "JPEG", quality=95)
        ip.to_landscape(p)
        with Image.open(p) as out:
            out = out.convert("RGB")
        top, bottom = out.getpixel((800, 10)), out.getpixel((800, 889))
        self.assertTrue(top[0] > 200 and top[2] < 60, top)
        self.assertTrue(bottom[2] > 200 and bottom[0] < 60, bottom)

    def test_landscape_untouched(self):
        for size in ((1440, 1080), (1600, 900)):
            changed, out, _ = self.run_on(size)
            self.assertFalse(changed)
            self.assertEqual(out, size)

    def test_prepare_image(self):
        from PIL import Image
        import image_post as ip
        src = self.make((600, 800))
        repo, log = ip.REPO_IMG, ip.log
        ip.REPO_IMG, ip.log = Path(self.tmp.name) / "images", lambda m: None
        try:
            dst = ip.prepare_image(src, "truth")
        finally:
            ip.REPO_IMG, ip.log = repo, log
        with Image.open(dst) as im:
            self.assertEqual(im.size, (1600, 900))


if __name__ == "__main__":
    unittest.main()
