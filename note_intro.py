#!/usr/bin/env python3
"""
整体note(@truth_nagaoka)の記事紹介（2026-12-27 masa指示: noteがほぼ読まれていないので導線を足す）

- Threads @truth_nagaoka: 1日1本。本文は読み物の導入だけ（URLなし）・noteのURLは返信欄（auto_post._run_note_intro）
- X @truth_bodysalon: 1日1本。本文にURL（~/.x-autopost/plan.py がこのモジュールを読み込む）
どちらも投稿数の内数（置き換え）。記事の題名はそのまま出さず、話題ごとの固定の一言にする
（題名やnote本文には言い切りが混じるため、LLMにも作らせない）。

履歴は各チャンネルの投稿台帳（note_key・hook）そのもの。CIでも残るよう別ファイルにしない。

  python3 note_intro.py          … 次に出る内容を表示するだけ（投稿しない）
"""

from __future__ import annotations

import json
import urllib.request
import zlib
from datetime import date, datetime, timedelta

API = "https://note.com/api/v2/creators/truth_nagaoka/contents?kind=note&page={}"
KIND = "note_intro"
ARTICLE_REUSE_DAYS = 30   # 同じ記事を再び出すまでの日数
HOOK_REUSE_DAYS = 14      # 同じ一言を再び出すまでの日数（Threadsの7日重複ガードより長く）

# (題名に含まれる言葉, 一言の候補)。上から順に最初に当たったものを使う＝具体的な話題を上に置く。
TOPICS = [
    (["マグネシウム"], ["肩こりが気になる方の食事の話。マグネシウム、足りていますか？",
                    "体をほぐすだけでなく、食べるものも見直したい方へ。今回はマグネシウムの話です。",
                    "こわばりが気になる日の食卓を、少し振り返ってみませんか？"]),
    (["鉄分", "貧血"], ["休んでも首や肩が重い方へ。食事の中の鉄分、意識していますか？",
                    "肩や頭の重さを考えるとき、鉄分という見方もあります。",
                    "疲れが抜けにくいと感じる方へ、鉄分と体の話です。"]),
    (["たんぱく", "タンパク"], ["体を支える筋肉の材料、毎日の食事で足りていますか？",
                          "肩こりが気になる方の、たんぱく質のとり方の話です。",
                          "朝ごはんを軽く済ませがちな方に、読んでほしい話があります。"]),
    (["水分", "脱水"], ["忙しい日ほど、水を飲むのを忘れていませんか？体の重さとの関係を考えました。"]),
    (["冷え", "むくみ"], ["手足の冷えと首や肩の重さ、両方ある方に読んでほしい話です。",
                     "夕方のむくみと肩のこわばりが気になる方へ。",
                     "冬だから仕方ない、と流している冷えのこと。肩まわりとあわせて考えました。"]),
    (["天気", "気圧", "雨"], ["雨の前になると頭や肩が重くなる方へ。過ごし方のヒントをまとめました。",
                        "天気で調子が変わる気がする。そんな方に読んでほしい話です。",
                        "空模様が崩れる日の、首と肩のいたわり方を考えました。"]),
    (["睡眠", "眠り", "眠れ", "寝"], ["寝たはずなのに、朝から肩が重い。そんな方へ。",
                              "眠りが浅いと感じる方の、首と肩の話です。",
                              "寝る前の過ごし方、肩こりとあわせて見直してみませんか？"]),
    (["スマホ", "ストレートネック"], ["スマホを見たあと、首の後ろが重くなりませんか？",
                             "下を向く時間が長い方の、首のいたわり方の話です。",
                             "画面を見る高さ、気にしたことはありますか？首と肩の話です。"]),
    (["目の奥", "眼精疲労", "目の疲れ"], ["目の奥が重い日は、首も固まっていませんか？",
                               "パソコン仕事で目と肩が同時につらくなる方へ。",
                               "目の疲れと首のこり。分けて考えなくていいかもしれません。"]),
    (["呼吸", "肋骨"], ["肩をほぐしても戻る方へ。呼吸の浅さという見方もあります。",
                    "息を吐ききれているか、肩こりが気になる方は一度確かめてみてください。"]),
    (["骨盤", "腰"], ["首や肩だけでなく、腰まわりの座り方まで見直してみる話です。",
                  "立ち上がるときに腰が重い方へ。土台の整え方を考えました。"]),
    (["肩甲骨", "背中"], ["背中まで張ってくる肩こりの方へ。肩甲骨まわりの話です。",
                     "腕を後ろに回しにくい日が増えた方に、読んでほしい話があります。"]),
    (["PMS", "更年期", "生理", "ホルモン"], ["体調の波と肩こりや頭の重さが重なる方へ。",
                                   "月の中で肩や頭の重さが変わる気がする方に読んでほしい話です。"]),
    (["姿勢", "座り方", "猫背"], ["姿勢を正そうとすると、かえって疲れる方へ。",
                          "座りっぱなしの日の、肩と首の逃がし方を考えました。"]),
    (["自律神経"], ["気が張った日のあと、肩がなかなか抜けない方へ。",
                "休んでいるのに休めた気がしない。そんな方の体の話です。"]),
]
GENERIC = ["肩こりを肩だけの話にしない。そんな読み物を書きました。",
           "マッサージのあと、数日で戻ってしまう方に読んでほしい話です。",
           "夕方になると肩や頭が重い方へ。家で見直せることをまとめました。",
           "首や肩のことで気になる点がある方へ、整体院からの読み物です。",
           "いつもの肩こり、生活の中のどこで強くなるか考えたことはありますか？"]


def fetch_articles(pages: int = 4) -> list[dict]:
    """公開中の無料記事を新しい順で返す。取れなければ空（呼び出し側はその回を見送る）"""
    items: list[dict] = []
    for page in range(1, pages + 1):
        try:
            req = urllib.request.Request(API.format(page), headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=20) as r:
                data = json.loads(r.read())["data"]
        except Exception:
            break
        for c in data.get("contents", []):
            if (c.get("key") and c.get("noteUrl") and c.get("name") and c.get("status") == "published"
                    and not c.get("price") and not c.get("isLimited")):
                items.append({"key": c["key"], "url": c["noteUrl"], "title": c["name"],
                              "published": c.get("publishAt") or ""})
        if data.get("isLastPage"):
            break
    return sorted(items, key=lambda a: a["published"], reverse=True)


def hooks_for(article: dict) -> list[str]:
    """その記事に使える一言の候補。話題の候補を先に、汎用を後ろに。記事ごとに始まりをずらす"""
    def rotate(xs):
        i = zlib.crc32(article["key"].encode()) % len(xs)
        return xs[i:] + xs[:i]
    for words, hooks in TOPICS:
        if any(w in article["title"] for w in words):
            return rotate(hooks) + rotate(GENERIC)
    return rotate(GENERIC)


def pick(used: list[dict], build, ok=lambda text: True, articles: list[dict] | None = None,
         today: date | None = None) -> dict | None:
    """used=台帳のnote紹介の行（date, note_key, hook）。build(hook, url)→投稿文。okがFalseの文は使わない。"""
    today = today or date.today()
    articles = fetch_articles() if articles is None else articles
    last_use: dict[str, str] = {}
    for r in used:
        k = r.get("note_key")
        if k:
            last_use[k] = max(last_use.get(k, ""), r.get("date", ""))
    cutoff = (today - timedelta(days=ARTICLE_REUSE_DAYS)).isoformat()
    hook_cutoff = (today - timedelta(days=HOOK_REUSE_DAYS)).isoformat()
    recent_hooks = {r.get("hook") for r in used if r.get("date", "") > hook_cutoff}
    fresh = [a for a in articles if a["key"] not in last_use]                       # 未紹介を新しい順
    again = sorted((a for a in articles if last_use.get(a["key"], "9") <= cutoff),  # 出し尽くしたら古く使った順
                   key=lambda a: last_use[a["key"]])
    for a in fresh + again:
        for hook in hooks_for(a):
            if hook in recent_hooks:
                continue
            text = build(hook, a["url"])
            if ok(text):
                return {**a, "hook": hook, "text": text}
    return None


def threads_body(hook: str, url: str = "") -> str:
    return f"{hook}\n\nくわしくはnoteにまとめました。返信欄からどうぞ。"


def threads_reply(url: str) -> str:
    return f"noteの記事はこちら 👇\n{url}"


def x_text(hook: str, url: str) -> str:
    return f"{hook}\nくわしくはnoteにまとめました。\n{url}"


if __name__ == "__main__":
    got = pick([], threads_body)
    if not got:
        raise SystemExit("note記事を取得できませんでした")
    print(f"記事: {got['title']}\n--- Threads本文 ---\n{got['text']}\n--- 返信 ---\n{threads_reply(got['url'])}")
    print(f"--- X ---\n{x_text(got['hook'], got['url'])}")
