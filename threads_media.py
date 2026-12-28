#!/usr/bin/env python3
"""Threadsの自動投稿に、院の写真や「文章を解説するスライド」を付ける共通部品（2026-12-29 masa指示
「写真を使ったり 文章を解説するようなスライド画像を投稿するようにして」）。

- 本数は増やさない。もともと出す投稿の一部に画像を付けるだけ（PLAN）。
- スライドの文は投稿文（と渡した題材）にあることだけ。free_llm（Gemini無料枠）で要約し、各アカウントの検品も通す。
- 画像の置き場は本体と別の枝 threads-media-<acct>（毎回その回の画像だけ＝mainの履歴は太らない）。
- うまくいかない時は必ず文字だけの投稿に戻る（画像のために投稿を落とさない）。公開は1回だけ＝二重投稿しない。
- 動くのは環境変数 THREADS_MEDIA=1 の時だけ（ワークフローが付ける。0にすれば全部止まる）。
"""
from __future__ import annotations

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

BASE = Path(__file__).parent
JST = timezone(timedelta(hours=9))
API = "https://graph.threads.net/v1.0"
RAW = "https://raw.githubusercontent.com/truthbodysalon-lab/threads-auto-post"
PHOTOS = BASE / "assets" / "photos"
LEDGERS = {"truth": "log_truth_posted.jsonl", "nagaoka": "log_nagaoka_posted.jsonl", "masa": "log_masa_posted.jsonl",
           "zutsu": "log_zutsu_posted.jsonl", "diet": "log_diet_posted.jsonl"}
PHOTO_REST_DAYS = 7      # 同じアカウントで同じ写真を使うのは7日以上あけてから（空かなければ写真なし）
OTHER_ACCT_DAYS = 1      # ほかのアカウントが今日・昨日使った写真も避ける

# 時間帯（始, 終）ごとに1本。写真の時間帯はスライドが済んでから見る
PLAN = {
    "truth": {"slides": [(7, 11), (12, 16), (18, 22)], "photo": [(9, 15), (16, 22)]},
    "nagaoka": {"slides": [(7, 11), (12, 16), (18, 22)], "photo": [(9, 15), (16, 22)]},
    "masa": {"slides": [(8, 15), (16, 23)], "photo": []},
}
MAX_TRIES = 3            # 1つの時間帯でスライド作りを試す回数（1回の実行の間）
_tries: dict[tuple, int] = {}

# 写真の印 → 本文にこの言葉があれば合う
TAG_WORDS = {
    "首": r"首|枕|スマホ|うなじ", "肩": r"肩|猫背|腕", "頭": r"頭痛|頭が|頭の|こめかみ|目の疲れ|眼精", "腰": r"腰(?!掛)",
    "背中": r"背中|姿勢|背もたれ", "相談": r"相談|カウンセリング|話を聞|伺", "施術": r"施術|整体師|整体で|揉",
    "院": r"当院|うちの院|整体院|院内|入口|入り口", "僕": r"僕",
}
# スライドには書かない言葉（各アカウントの検品に足す分）
NG = re.compile(r"治る|治す|完治|治療|絶対|必ず|劇的|根本改善|根本から|改善率|共通点|\d[\d,]*人|無料|割引|円|クーポン|%|％|LINE|https?:|予約|"
                r"プロフィール|口コミ|お客様|患者|コメント|フォロー|保存")
NG_COMMON = re.compile(r"絶対|必ず|劇的|無料|割引|円|LINE|https?:")   # masa（集客の話）は「予約」「プロフィール」等が中身なので許す
NG_MASA = re.compile(r"整体|トゥルース|長岡|肩こり|頭痛|施術")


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


def pick_photo(acct: str, text: str, now: datetime, need_match: bool = True) -> dict | None:
    """本文に合う写真を1枚。合うものの中で、休ませた時間が長い順。無ければ None"""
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
        hits = sum(1 for t in p["tags"] if re.search(TAG_WORDS[t], text))
        if hits or not need_match:
            cand.append((-hits, last.get(p["id"], ""), random.random(), p))
    return min(cand, key=lambda c: c[:3])[3] if cand else None


# ── スライドの中身 ────────────────────────────────

SYSTEM = """あなたはSNSの図解スライドの編集者。渡されたThreadsの投稿文を、読んだ人がすぐ分かる解説スライドにまとめ直す。
守ること:
- 使ってよいのは【投稿文】と【補足】に書いてあることだけ。書いていない事実・数字・理由・効果・やり方・体験談は足さない。言葉もなるべく投稿文のものを使う
- 原因と結果の向きを変えない（「AだとBになる」を「BだとAになる」にしない）。字数を埋めるための文は書かない
- 気持ちや宣言だけの文、体験談だけの文は解説にしない
- 書いてある内容だけで points を2つ以上作れない時は {"skip": true} だけを返す
- 投稿文の丸写しにせず、短く分かりやすい言葉に直す。話し言葉の「です・ます」で、中学生でも分かる言葉
- 体の不調の話は言い切らない（「〜のことがあります」「〜しやすいです」）。やることは「〜しましょう」「〜してみてください」と書く（「回すことがあります」のような変な日本語にしない）。文の終わりには「。」を付ける。治る・必ず・絶対などの約束や、数字の実績、料金、予約・LINE・プロフィールの案内は書かない
- 絵文字・記号の飾り・改行は使わない
出力はJSONオブジェクト1つだけ:
{"title": "表紙の見出し。何の話か一目で分かる 10〜18字。意味の切れ目に / を入れて2〜3行にする（1行は8字まで。例: 夕方の首こり/画面の高さから）", "points": [{"head": "読むだけで中身が分かる要点 5〜12字（例: 画面を目の高さに。「対策」「理由」だけの見出しは不可）", "body": "その説明 18〜45字"}], "action": "今日ひとつだけやること 10〜30字"}
points は2〜3個で、それぞれ違う内容にする。action は投稿文にある行動から選ぶ"""


# 頭痛・ダイエットの文章づくりが先に使うモデル（3.6・3-flash-preview）の無料枠を食わないよう、別のモデルだけを使う
MODELS = "gemini-3.1-flash-lite,gemini-2.5-flash,gemini-3.5-flash"


def _llm(system: str, user: str, log) -> str | None:
    import free_llm
    # ほかの処理の動きを変えないよう、キーとモデルの指定はこの呼び出しの間だけ
    new = {"GEMINI_MODELS": MODELS}
    if os.environ.get("THREADS_SLIDE_GEMINI_KEY", "").strip():
        new["GEMINI_API_KEY"] = os.environ["THREADS_SLIDE_GEMINI_KEY"].strip()
    old = {k: os.environ.get(k) for k in new}
    os.environ.update(new)
    try:
        return free_llm.generate(system, user, temperature=0.4, max_tokens=1200, log=log)
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def _numbers(t: str) -> set[str]:
    return set(re.findall(r"\d+(?:\.\d+)?", t.translate(str.maketrans("０１２３４５６７８９①②③④⑤", "012345678912345"))))


_STOP = {"大切", "対策", "方法", "理由", "原因", "場合", "時間", "習慣", "姿勢", "必要", "意識", "一度", "最初", "自分", "毎日", "今日", "無理", "コツ", "ポイント", "ラク", "スマホ", "スマートフォン"}


def new_words(body: str, source: str) -> list[str]:
    """投稿文に無い漢字2字以上・カタカナ3字以上の語（話を足していないかの目安）"""
    ws = re.findall(r"[一-鿿々]{2,}|[ァ-ヺー]{3,}", body)
    return sorted({w for w in ws if w not in source and w not in _STOP
                   and not all(w[i:i + 2] in source for i in range(len(w) - 1))})


def make_deck(acct: str, text: str, inspect, log, extra: str = "", llm=None) -> dict | None:
    """投稿文 → スライドの中身。inspect(str)->[不合格の理由]。だめなら None"""
    from slide_deck import deck_text, validate
    source, feedback = text + "\n" + extra, ""
    for _ in range(3):
        user = f"【投稿文】\n{text}\n" + (f"\n【補足】\n{extra}\n" if extra else "") + (f"\n前回の不合格の理由（直すこと）: {feedback}\n" if feedback else "")
        raw = (llm or _llm)(SYSTEM, user, log)
        m = re.search(r"\{.*\}", raw or "", re.S)
        if not m:
            return None
        try:
            deck = json.loads(m.group(0))
        except Exception:
            feedback = "JSONとして読めない"
            continue
        if deck.get("skip"):
            log("スライド: 投稿文だけでは解説にできない")
            return None
        errs = validate(deck)
        if not errs:
            body = deck_text(deck)
            errs = [f"使わない言葉「{x}」" for x in (NG_COMMON if acct == "masa" else NG).findall(body)]
            added = new_words(body, source)
            if len(added) > 2:
                errs.append("投稿文に無い言葉が多い（話を足さず、投稿文の言葉で書く）: " + "・".join(added[:8]))
            if acct == "masa":
                errs += [f"使わない言葉「{x}」" for x in NG_MASA.findall(body)]
            errs += [f"投稿文に無い数字「{n}」" for n in sorted(_numbers(body) - _numbers(source))]
            heads = [p["head"].strip() for p in deck["points"]]
            errs += ["points の見出しが重複"] if len(set(heads)) < len(heads) else []
            errs += list(inspect(body))
        if not errs:
            return deck
        feedback = " / ".join(errs)[:300]
        log(f"スライドの検品NG: {feedback[:160]}")
    return None


def build_slides(acct: str, text: str, now: datetime, inspect, log, extra: str = "", picture: Path | None = None,
                 use_photo: bool = False, llm=None) -> dict | None:
    """{"kind":"slides","files":[...],"photo":id,"deck":…}。作れなければ None"""
    from slide_deck import render
    deck = make_deck(acct, text, inspect, log, extra, llm)
    if not deck:
        return None
    ph = pick_photo(acct, text, now) if use_photo and not picture else None
    files = render(deck, acct, Path(tempfile.mkdtemp(prefix="slides_")), f"{acct}_{now:%m%d_%H%M}",
                   picture or (PHOTOS / f"{ph['id']}.jpg" if ph else None), ph["focus"] if ph else 0.5,
                   pose=("present", "point", "idea", "greet")[now.toordinal() * 3 % 4 if now.hour < 12 else (now.toordinal() + now.hour) % 4])
    return {"kind": "slides", "files": files, "photo": ph["id"] if ph else None, "deck": deck}


# ── どの投稿に付けるか（truth / nagaoka / masa） ──────────

def _window(ws, hour: int):
    return next((w for w in ws if w[0] <= hour < w[1]), None)


def plan(acct: str, text: str, comments: list[str], now: datetime, inspect, log, llm=None) -> dict | None:
    """この投稿に付ける画像。付けない時は None。例外は出さない"""
    if not enabled() or acct not in PLAN:
        return None
    try:
        today = [e for e in rows(acct) if _date(e) == now.strftime("%Y-%m-%d")]
        if today and (today[-1].get("media") or today[-1].get("kind") == "image"):
            return None   # 画像の投稿は続けない
        whole = "\n".join([text] + comments)
        done = lambda kind, w: any(e.get("media") == kind and w[0] <= int(e.get("mh", -1)) < w[1] for e in today)  # noqa: E731
        w = _window(PLAN[acct]["slides"], now.hour)
        key = (acct, now.strftime("%Y-%m-%d"), w)
        if w and not done("slides", w) and len(whole) >= 80 and _tries.get(key, 0) < MAX_TRIES:
            _tries[key] = _tries.get(key, 0) + 1
            # 写真の表紙は1日1本（最初の時間帯）。残りはキャラクター＝同じ写真ばかりにしない
            got = build_slides(acct, whole, now, inspect, log, use_photo=acct != "masa" and w == PLAN[acct]["slides"][0], llm=llm)
            if got:
                return got
        w = _window(PLAN[acct]["photo"], now.hour)
        if w and not done("photo", w):
            ph = pick_photo(acct, text, now)
            if ph:
                from slide_deck import photo_page
                f = photo_page(PHOTOS / f"{ph['id']}.jpg", Path(tempfile.mkdtemp(prefix="photo_")) / f"{acct}_{now:%m%d_%H%M}.jpg")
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
        out["deck_title"] = media["deck"]["title"].replace("/", "")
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


def slides_due(entries: list[dict], now: datetime) -> bool:
    """ダイエット用: 朝・昼・夜の時間帯に1本ずつ（枠が見送られても次の枠で出せるよう、時刻は固定しない）"""
    w = _window([(7, 11), (12, 16), (18, 22)], now.hour)
    return bool(enabled() and w and not any(
        e.get("media") and _date(e) == now.strftime("%Y-%m-%d") and w[0] <= int(e.get("mh", -1)) < w[1] for e in entries))


def slot_media(acct: str, text: str, now: datetime, inspect, log, extra: str = "", picture: Path | None = None,
               use_photo: bool = False, llm=None) -> dict | None:
    """頭痛・ダイエットの決まった枠用。例外は出さない"""
    if not enabled():
        return None
    try:
        return build_slides(acct, text, now, inspect, log, extra, picture, use_photo, llm)
    except Exception as e:
        log(f"スライドの準備に失敗({type(e).__name__}: {str(e)[:120]})")
        return None
