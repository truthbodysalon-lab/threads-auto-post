#!/usr/bin/env python3
"""Threadsの自動投稿に、反応が良かったリールの解説画像と院の写真を付ける共通部品（2026-12-29 masa指示
「リール投稿で反応良かったやつを解説画像で解説するようにして」「最後アカウントのフォロー誘導をCTAに」）。

- 解説画像は横1600x1200（4:3）。Threadsは3枚以上の投稿の横長画像を4:3の枠に切って見せる（16:9だと左右が欠ける・2026-12-31）。写真1枚は16:9のまま。
- 本数は増やさない。解説画像はいつもの投稿1本と入れ替え（REEL）、写真はもともと出す投稿に付けるだけ（PHOTO）。
- 解説画像の中身は reel_decks.json（人とClaudeが書いて検品したもの）。その場でAIに書かせない。描くのは reel_deck.py。
- 画像の置き場は本体と別の枝 threads-media-<acct>（毎回その回の画像だけ＝mainの履歴は太らない）。
- 画像が用意できない時は、いつもの投稿に戻る（投稿を落とさない）。公開は1回だけ＝二重投稿しない。
- 動くのは環境変数 THREADS_MEDIA=1 の時だけ（ワークフローが付ける。0にすれば全部止まる）。
"""
from __future__ import annotations

import hashlib
import json
import os
import random
import re
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import threads_ready

BASE = Path(__file__).parent
JST = timezone(timedelta(hours=9))
API = "https://graph.threads.net/v1.0"
RAW = "https://raw.githubusercontent.com/truthbodysalon-lab/threads-auto-post"
PHOTOS = BASE / "assets" / "photos"
LEDGERS = {"truth": "log_truth_posted.jsonl", "nagaoka": "log_nagaoka_posted.jsonl", "masa": "log_masa_posted.jsonl",
           "zutsu": "log_zutsu_posted.jsonl", "diet": "log_diet_posted.jsonl"}
PHOTO_REST_DAYS = 7      # 同じアカウントで同じ写真を使うのは7日以上あけてから（空かなければ写真なし）
OTHER_ACCT_DAYS = 1      # ほかのアカウントが今日・昨日使った写真も避ける

REEL_REST_DAYS = 14      # 同じ解説画像をまた出すのは14日以上あけてから
WEAK, WEAK_REST_DAYS = 0.7, 60   # 2回以上出して、ふだんの投稿の0.7倍に届かないものは60日休ませる（成績は reel_deck_learn.py が毎週書く）

# 反応が良かったリールの解説画像: (始, 終, 何日に1回)。その時間帯の最初の1本を、いつもの投稿の代わりに出す＝本数は増えない
REEL = {"truth": (18, 22, 1), "nagaoka": (11, 16, 1), "masa": (17, 22, 1), "zutsu": (20, 21, 2), "diet": (18, 22, 2)}
# 写真1枚: 時間帯（始, 終）ごとに1本
PHOTO = {"truth": [(9, 15), (15, 18)], "nagaoka": [(8, 11), (16, 22)]}
MAX_TRIES = 2            # 1日に試す回数（画像の置き場の不調などで出せなかった時）
_tries: dict[tuple, int] = {}

# 写真に写っているもの（assets/photos.json の shows・tags）→ 本文にこの言葉があれば合う。
# 写真を足す時は、必ず画像を開いて見てから shows に書く（2026-12-29 院長指示「画像の内容ちゃんと把握して」）
PARTS = {
    "首": r"(?<![足手])首|うなじ", "肩": r"肩|猫背", "頭": r"頭痛|頭が|頭の(?!位置)|頭を重|こめかみ|目の疲れ|目の奥|眼精",
    "腰": r"腰(?!掛)", "背中": r"背中|背骨", "脚": r"股関節|膝|太もも|足を組",
}
SCENES = {
    "外": r"院の前|駐車場|駅から車|入口|入り口", "兄妹": r"兄妹", "相談": r"相談|カウンセリング|話を聞|伺",
    "僕": r"^(実は|じつは)?僕(は|も|が|に)", "院内": r"院内|当院|うちの院",
}
TAG_WORDS = {**PARTS, **SCENES}
# 体の写真を付けると話と食い違う文（食べ物・飲み物の話）
FOOD = r"食(?!いしば)|ごはん|ご飯|おにぎり|味噌汁|納豆|さば|レバー|あさり|小魚|おやつ|間食|マグネシウム|鉄の|鉄分|カルシウム|水を|水分|脂っこ|脂の|胃"
# 「揉んでも戻る」「強く揉みません」「触られるのが心配」に、体を押している写真は付けない
NO_TREAT = r"揉|もみ|もん(で|だ)|鳴ら|強く|触られ|痛くない"
WOMAN, MAN = r"女性|ママ|主婦|お母さん|産後", r"男性|パパ|お父さん"
WORRY = r"人(、)?い(ませんか|ますか)|つらい|重い|悩|張る|疲れ|こり"


def fit(p: dict, text: str) -> int | None:
    """写真 p が本文に合う度合い（大きいほど合う）。食い違う時は None"""
    has = lambda r, t=text: re.search(r, t, re.M) is not None  # noqa: E731
    if has(FOOD) or (p["kind"] == "施術" and has(NO_TREAT)):
        return None
    if p["who"] == "男" and has(WOMAN) or p["who"] == "女" and has(MAN):
        return None
    if has(SCENES["外"]):                       # 駐車場・通いやすさの話は、入口の写真だけ
        return 5 if "外" in p["tags"] else None
    lead = text.strip().splitlines()[0] if text.strip() else ""
    want = [k for k, r in PARTS.items() if has(r, lead)] or [k for k, r in PARTS.items() if has(r)]
    if want:                                    # 体の話には、その部位が写っている写真だけ（1行目の部位を優先）
        n = len(set(want) & set(p["tags"]))
        return None if not n else 2 * n + (p["kind"] == "悩み" and has(WORRY))
    want = next((k for k, r in SCENES.items() if has(r)), None)
    return 1 if want and want in p["tags"] else None


def enabled() -> bool:
    return os.environ.get("THREADS_MEDIA", "") == "1"


def rows(acct: str, tail: int = 700) -> list[dict]:
    p = BASE / LEDGERS[acct]
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines()[-tail:]:
        try:
            out.append(json.loads(line))
        except Exception:
            continue
    return out


def _date(e: dict) -> str:
    return str(e.get("date") or e.get("ts") or "")[:10]


def scores() -> dict:
    """解説画像ごとの成績 {id: {"n": 回数, "x": ふだんの投稿の何倍}}。読めなければ空＝登録順に出す"""
    try:
        return json.loads((BASE / "reel_deck_scores.json").read_text(encoding="utf-8"))
    except Exception:
        return {}


def pick_photo(acct: str, text: str, now: datetime) -> dict | None:
    """本文に合う写真を1枚（fit）。いちばん合うものの中で、休ませた時間が長い順。無ければ None"""
    last: dict[str, str] = {}
    for e in rows(acct):
        if e.get("photo"):
            last[e["photo"]] = max(last.get(e["photo"], ""), _date(e))
    near = (now - timedelta(days=OTHER_ACCT_DAYS)).strftime("%Y-%m-%d")
    others = {e["photo"] for a in LEDGERS if a != acct for e in rows(a, 120) if e.get("photo") and _date(e) >= near}
    limit = (now - timedelta(days=PHOTO_REST_DAYS)).strftime("%Y-%m-%d")
    cand = []
    for p in json.loads((BASE / "assets" / "photos.json").read_text(encoding="utf-8")):
        if acct not in p["accts"] or p["id"] in others or last.get(p["id"], "") > limit:
            continue
        hits = fit(p, text)
        if hits:
            cand.append((-hits, last.get(p["id"], ""), random.random(), p))
    return min(cand, key=lambda c: c[:3])[3] if cand else None


# ── 反応が良かったリールの解説画像 ─────────────────────

def reel(acct: str, now: datetime, log, past: list[dict] | None = None) -> dict | None:
    """今この枠で出す解説画像。{"kind":"reel","text":投稿文,"files":[...],"deck":id}。出さない時は None。例外は出さない"""
    if not enabled():
        return None
    try:
        lo, hi, gap = REEL[acct]
        today = now.strftime("%Y-%m-%d")
        if not lo <= now.hour < hi or _tries.get((acct, today), 0) >= MAX_TRIES:
            return None
        used: dict[str, str] = {}
        for e in past if past is not None else rows(acct, 3000):
            if e.get("media") == "reel":
                used[e.get("deck", "")] = max(used.get(e.get("deck", ""), ""), _date(e))
        if used and max(used.values()) > (now - timedelta(days=gap)).strftime("%Y-%m-%d"):
            return None
        import reel_deck
        sc = scores()

        def rested(e):   # 反応が悪かったものは長く休ませる
            weak = sc.get(e["id"], {}).get("n", 0) >= 2 and sc[e["id"]]["x"] < WEAK
            return used.get(e["id"], "") <= (now - timedelta(days=WEAK_REST_DAYS if weak else REEL_REST_DAYS)).strftime("%Y-%m-%d")
        cand = [e for e in reel_deck.bank(acct) if rested(e) and now.month in e.get("months", [now.month])]
        if not cand:
            return None
        _tries[(acct, today)] = _tries.get((acct, today), 0) + 1
        # まだ出していないもの（登録順）→ 2回目以降は反応が良かったものから（同じなら間が空いたもの）
        e = min(cand, key=lambda x: (x["id"] in used, -sc.get(x["id"], {}).get("x", 1.0) if x["id"] in used else 0, used.get(x["id"], "")))
        errs = reel_deck.validate(e)
        if errs:
            log(f"解説画像の中身が不備: {e['id']} {errs[:2]}")
            return None
        files = reel_deck.render(e, Path(tempfile.mkdtemp(prefix="reel_")), f"{acct}_{now:%m%d_%H%M}")
        return {"kind": "reel", "text": e["post"], "files": files, "deck": e["id"], "photo": None}
    except Exception as x:
        log(f"解説画像の準備に失敗({type(x).__name__}: {str(x)[:120]})。いつもの投稿にする")
        return None


# ── 写真1枚を付ける（truth / nagaoka） ─────────────────

def plan(acct: str, text: str, now: datetime, log) -> dict | None:
    """この投稿に付ける院の写真。付けない時は None。例外は出さない"""
    if not enabled() or acct not in PHOTO:
        return None
    try:
        today = [e for e in rows(acct) if _date(e) == now.strftime("%Y-%m-%d")]
        if today and (today[-1].get("media") or today[-1].get("kind") == "image"):
            return None   # 画像の投稿は続けない
        w = next((w for w in PHOTO[acct] if w[0] <= now.hour < w[1]), None)
        if w and not any(e.get("media") == "photo" and w[0] <= int(e.get("mh", -1)) < w[1] for e in today):
            ph = pick_photo(acct, text, now)
            if ph:
                from slide_deck import photo_page
                f = photo_page(PHOTOS / f"{ph['id']}.jpg", Path(tempfile.mkdtemp(prefix="photo_")) / f"{acct}_{now:%m%d_%H%M}.jpg", ph["y"])
                log(f"写真を付ける: {ph['id']}（{ph['shows']}）")
                return {"kind": "photo", "files": [f], "photo": ph["id"]}
    except Exception as e:
        log(f"画像の準備に失敗({type(e).__name__}: {str(e)[:120]})。文字だけで投稿する")
    return None


def ledger_fields(media: dict | None, now: datetime | None = None) -> dict:
    """台帳に残す分（閲覧数の比較・写真の使い回し防止に使う）"""
    if not media or not media.get("used"):
        return {}
    out = {"media": media["used"], "mh": (now or datetime.now(JST)).hour}
    if media.get("photo"):
        out["photo"] = media["photo"]
    if media.get("deck"):
        out["deck"] = media["deck"]
    return out


# ── 置き場と投稿 ─────────────────────────────────

def host(acct: str, files: list[Path], log, reachable=None) -> list[str]:
    """その回の画像だけを threads-media-<acct> の枝に置き、読めるURLを返す"""
    def git(*a, data=None):
        env = dict(os.environ, GIT_AUTHOR_NAME="github-actions[bot]", GIT_COMMITTER_NAME="github-actions[bot]",
                   GIT_AUTHOR_EMAIL="github-actions[bot]@users.noreply.github.com",
                   GIT_COMMITTER_EMAIL="github-actions[bot]@users.noreply.github.com")
        r = subprocess.run(["git", "-C", str(BASE), *a], input=data, capture_output=True, text=True, timeout=120, env=env)
        if r.returncode:
            from git_push_safe import redact
            raise RuntimeError(f"git {a[0]}: {redact(r.stderr)[:120]}")
        return r.stdout.strip()

    tree = "".join(f"100644 blob {git('hash-object', '-w', str(f))}\t{f.name}\n" for f in files)
    sha = git("commit-tree", git("mktree", data=tree), "-m", f"threads media {acct} [skip ci]")
    git("push", "-q", "--force", "origin", f"{sha}:refs/heads/threads-media-{acct}")
    urls = [f"{RAW}/{sha}/{urllib.parse.quote(f.name)}" for f in files]

    def ok(u):
        try:
            with urllib.request.urlopen(urllib.request.Request(u, method="HEAD"), timeout=15) as r:
                return r.status == 200
        except Exception:
            return False
    for _ in range(8):
        if all((reachable or ok)(u) for u in urls):
            return urls
        time.sleep(5)
    raise RuntimeError("画像のURLが読めない")


def container(uid: str, token: str, text: str, urls: list[str], http, sleeper=time.sleep, extra: dict | None = None) -> str:
    """公開の手前まで（コンテナ作成と処理待ち）。http(url, data|None)->dict。失敗は例外＝まだ何も公開されていない"""
    def create(**d):
        return http(f"{API}/{uid}/threads", {**d, "access_token": token})["id"]

    def ready(cid):
        for _ in range(20):
            st = http(f"{API}/{cid}?" + urllib.parse.urlencode({"fields": "status,error_message", "access_token": token}), None)
            if st.get("status") == "FINISHED":
                return cid
            if st.get("status") in ("ERROR", "EXPIRED"):
                raise RuntimeError(f"画像の処理に失敗: {st.get('error_message')}")
            sleeper(4)
        raise RuntimeError("画像の処理が終わらない")

    if len(urls) == 1:
        return ready(create(media_type="IMAGE", image_url=urls[0], text=text, **(extra or {})))
    kids = [create(media_type="IMAGE", image_url=u, is_carousel_item="true") for u in urls]
    for k in kids:
        ready(k)
    return ready(create(media_type="CAROUSEL", children=",".join(kids), text=text, **(extra or {})))


def prepare(acct: str, uid: str, token: str, text: str, media: dict | None, http, log, is_fatal=lambda e: False,
            extra: dict | None = None, sleeper=time.sleep) -> str | None:
    """公開できるコンテナのID。だめなら None（呼び出し側は文字だけで出す）。is_fatal の例外はそのまま上げる"""
    if not media:
        return None
    try:
        cid = container(uid or "me", token, text, host(acct, media["files"], log), http, sleeper, extra)
        media["used"] = media["kind"]
        return cid
    except Exception as e:
        if is_fatal(e):
            raise
        log(f"画像つきにできない({type(e).__name__}: {str(getattr(e, 'threads_body', '') or e)[:160]})。別の形で投稿する")
        return None


def post_reel(acct: str, slot: str, now: datetime, uid: str, token: str, entries: list[dict], recent: list[dict], http, log,
              dry_run: bool, is_pause, extra: dict | None = None) -> dict | None:
    """頭痛・ダイエットの枠用: 解説画像を1本出して台帳の1行を返す。None=出さなかった（いつもの投稿へ進む）。
    公開の呼び出しで失敗した時は、出ている可能性があるので {"error"} / {"pause"} を返す（その枠はもう出さない＝二重投稿しない）"""
    media = reel(acct, now, log, entries)
    if not media:
        return None
    if any((p.get("text") or "").strip()[:30] == media["text"][:30] for p in recent):
        log(f"解説画像 {media['deck']} は最近出ている。いつもの投稿にする")
        return None
    if dry_run:
        print(f"----- DRY_RUN 解説画像 [枠 {slot}] {media['deck']} -----\n{media['text']}\n{[str(f) for f in media['files']]}")
        if os.environ.get("GITHUB_ACTIONS"):   # クラウドの字体での見え方を確かめる用（投稿はしない）
            print("[画像] " + " ".join(host(acct, media["files"], log)))
        return {}
    call = lambda u, d: http(u, d, "POST" if d else "GET")  # noqa: E731
    try:
        cid = prepare(acct, uid, token, media["text"], media, call, log, lambda e: is_pause(str(e)), extra)
    except Exception as e:
        return {"pause": str(e)}
    if not cid:
        return None
    try:
        pid = threads_ready.publish(http, API, uid or "me", cid, token, is_pause, wait=False)   # 準備待ちは container() で済んでいる
    except Exception as e:
        log(f"解説画像の投稿失敗: {e}")
        return {"pause" if is_pause(str(e)) else "error": str(e)}
    log(f"解説画像を投稿: {media['deck']} → {pid}")
    return {"ts": now.isoformat(timespec="seconds"), "slot": slot, "id": pid, "type": "リール解説", "theme": "リール解説", "has_cta": False,
            "text": media["text"], "fmt": "reel", "cta_id": "", "text_hash": hashlib.sha256(media["text"].encode()).hexdigest()[:16],
            **ledger_fields(media, now)}
