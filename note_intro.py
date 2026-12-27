#!/usr/bin/env python3
"""
整体note(@truth_nagaoka)の記事紹介（2026-12-27 masa指示: noteがほぼ読まれていないので導線を足す）

- Threads @truth_nagaoka: 1日1本。本文は読み物の導入だけ（URLなし）・noteのURLは返信欄（auto_post._run_note_intro）
- Threads @truth_body_salon / 頭痛 @truth_nagaoka_zutsuu: 同じ形で1日1本ずつ（2026-12-27 追加。開始は NOTE_INTRO_HOUR）
- X @truth_bodysalon: 1日1本。本文にURL（~/.x-autopost/plan.py がこのモジュールを読み込む）
どちらも投稿数の内数（置き換え）。記事の題名はそのまま出さず、話題ごとの固定の一言にする
（題名やnote本文には言い切りが混じるため、LLMにも作らせない）。

履歴は各チャンネルの投稿台帳（note_key・hook）そのもの。CIでも残るよう別ファイルにしない。

  python3 note_intro.py          … 次に出る内容を表示するだけ（投稿しない）
"""

from __future__ import annotations

import json
import re
import urllib.request
import zlib
from datetime import date, datetime, timedelta
from pathlib import Path

API = "https://note.com/api/v2/creators/truth_nagaoka/contents?kind=note&page={}"
KIND = "note_intro"
# アカウントごとの出し始める時刻（JST）。99＝止めている。始める・止めるはここだけ直して push する。
# truth は 16、頭痛(zutsu) は 20 にすると始まる（頭痛はこの時刻以降の NOTE_SLOTS の枠で出す）
NOTE_INTRO_HOUR = {"nagaoka": 12, "truth": 16, "zutsu": 20}
# 頭痛の枠: 案内(LP)の枠・図解の枠・地域の枠ではない遅い枠。22:30で出せなければ23:15
ZUTSU_NOTE_SLOTS = ("22:30", "23:15")
ZUTSU_TITLE = re.compile("頭痛|頭が重|片頭痛|偏頭痛")
LEDGERS = ("log_nagaoka_posted.jsonl", "log_truth_posted.jsonl", "log_zutsu_posted.jsonl")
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


# @truth_body_salon（院長が「僕」で話す）。院長の行動・考えを言う文は、素材にある「睡眠・冷え・水・関節の動き・原因をたどる」の範囲だけ。
TRUTH_HOOKS = {
    "マグネシウム": ["体の話になると、僕は食事のことも気になります。今回はマグネシウムです。",
               "毎日の食事、肩こりと分けて考えていませんか？マグネシウムの話です。"],
    "鉄分": ["肩の話なのに食事？と思うかもしれません。今回は鉄分です。",
           "疲れた体を見るとき、食事の中身も気になります。鉄分の話です。"],
    "たんぱく": ["体をつくるのは毎日の食事です。たんぱく質の話を置いておきます。",
             "昼を軽く済ませた日が続いている方へ。たんぱく質の話です。"],
    "水分": ["僕がお客様によく伝えているのが、水を飲むことです。"],
    "冷え": ["冷えも、僕が肩こりと一緒に気にしていることの1つです。",
           "足先が冷たい日は、肩にも力が入っていないでしょうか？"],
    "天気": ["雨の前の日の体の重さ、書き留めたことはありますか？",
           "天気が崩れる日の過ごし方、先に知っておくと慌てずにすみます。"],
    "睡眠": ["肩の相談でも、僕は眠れているかを気にします。",
           "朝起きた瞬間の首と肩は、どんな感じですか？"],
    "スマホ": ["首が重い方に聞きたいのは、画面を見ている時の姿勢です。",
            "寝る前のスマホ、首はどんな形になっていますか？"],
    "目の奥": ["目が重い日は、首のあたりも触ってみてほしいです。",
             "画面の仕事が長い方へ。目と首は一緒に気にしてみてください。"],
    "呼吸": ["深く息を吸うと、肩はどう動きますか？一度試してみてほしいです。"],
    "骨盤": ["肩がつらくても、僕は肩だけで終わらせたくありません。今回は腰まわりの話です。"],
    "肩甲骨": ["腕を上げた時、背中の動きは左右で同じですか？",
             "僕は硬さより、ちゃんと動くかどうかを見ています。今回は肩甲骨です。"],
    "PMS": ["体調に波がある時期の肩こり、ひとりで我慢していませんか？"],
    "姿勢": ["良い姿勢を頑張り続けるのは、しんどいですよね。僕は頑張らせない方がいいと思っています。"],
    "自律神経": ["力を抜こうとしても抜けない日に、読んでもらえたらと思います。"],
}
TRUTH_GENERIC = ["僕は痛い所だけを見て終わりにしません。考えるきっかけになればと思います。",
                 "一気に変えようとしなくて大丈夫です。気になる所から読んでみてください。",
                 "肩や首のことを、少し時間がある時に読んでもらえたらと思います。",
                 "肩こりとの付き合い方を考える材料になればと思います。",
                 "毎日の過ごし方に、体のヒントが残っていることがあります。"]

# 頭痛(@truth_nagaoka_zutsuu)。肩こりだけの一言は置かない。原因の言い切り・効果の言い方はしない（zutsu_threads.inspect_text）
ZUTSU_HOOKS = {
    "マグネシウム": ["頭痛の日の前後、何を食べていたか思い出せますか？マグネシウムの話です。"],
    "鉄分": ["頭の重い日が続く方へ。食事の中の鉄分という見方があります。"],
    "たんぱく": ["忙しくて食事が後回しの方へ。頭痛とあわせて、たんぱく質の話です。"],
    "水分": ["頭が重くなった時、最後に水を飲んだのはいつですか？"],
    "冷え": ["手足が冷たい日の頭の重さ。冬の過ごし方と一緒に考えました。"],
    "天気": ["雨の予報を見るだけで、頭痛が心配になる方へ。",
           "天気が崩れる前の日に、頭が重くなる方に読んでほしい話です。"],
    "睡眠": ["寝たのに朝から頭が重い。それでも休めない方へ。",
           "休みの日の朝に頭が痛くなる方へ。眠り方の話です。"],
    "スマホ": ["休憩のスマホのあと、頭が重くなる方へ。首の角度の話です。"],
    "目の奥": ["目の奥まで重い頭を抱えて、仕事を続けている方へ。",
             "画面を閉じても頭が重い夜に。目と首の話です。"],
    "呼吸": ["頭痛をこらえている時、息が浅くなっていないでしょうか？"],
    "骨盤": ["頭だけでなく、座り方まで振り返ってみる話です。"],
    "肩甲骨": ["頭痛の日は、背中まで固くなっていないでしょうか？"],
    "PMS": ["生理の前後の頭痛を、毎月ひとりでやり過ごしている方へ。"],
    "姿勢": ["座り仕事の終わりに頭が重くなる方へ。"],
    "自律神経": ["忙しさが一段落した日に頭が痛む方へ。"],
}
ZUTSU_GENERIC = ["頭痛で予定を変えた日のことを、責めないでほしいです。",
                 "頭痛を言い出せずに、仕事を続けた日がある方へ。",
                 "頭痛で休日を寝て過ごしたことがある方に、読んでほしい話です。",
                 "頭が重い夜、少し落ち着いたら読んでください。",
                 "何年も続く頭痛を、体質だからとあきらめかけている方へ。"]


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


def hooks_for(article: dict, style: str = "nagaoka") -> list[str]:
    """その記事に使える一言の候補。話題の候補を先に、汎用を後ろに。記事ごとに始まりをずらす"""
    def rotate(xs):
        i = zlib.crc32(article["key"].encode()) % len(xs)
        return xs[i:] + xs[:i]
    table, generic = {"truth": (TRUTH_HOOKS, TRUTH_GENERIC), "zutsu": (ZUTSU_HOOKS, ZUTSU_GENERIC)}.get(
        style, ({w[0]: h for w, h in TOPICS}, GENERIC))
    for words, _ in TOPICS:
        if any(w in article["title"] for w in words):
            return rotate(table[words[0]]) + rotate(generic)
    return rotate(generic)


def pick(used: list[dict], build, ok=lambda text: True, articles: list[dict] | None = None,
         today: date | None = None, style: str = "nagaoka", avoid_keys=frozenset()) -> dict | None:
    """used=台帳のnote紹介の行（date, note_key, hook）。build(hook, url)→投稿文。okがFalseの文は使わない。
    avoid_keys=今日ほかのアカウントが出した記事。style="zutsu" は題名が頭痛の話の記事だけ。"""
    today = today or date.today()
    articles = fetch_articles() if articles is None else articles
    articles = [a for a in articles if a["key"] not in avoid_keys
                and (style != "zutsu" or ZUTSU_TITLE.search(a["title"]))]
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
        for hook in hooks_for(a, style):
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


# @truth_body_salon / 頭痛の本文と返信（nagaokaと同じ文を使い回さない）
def truth_body(hook: str, url: str = "") -> str:
    return f"{hook}\n\n院のnoteに記事があります。返信欄に置いておきます。"


def truth_reply(url: str) -> str:
    return f"記事はここに置きます。\n{url}"


def zutsu_body(hook: str, url: str = "") -> str:
    return f"{hook}\n\n院のnoteの記事を、返信欄に置いておきます。"


def zutsu_reply(url: str) -> str:
    return f"noteの記事はここです。\n{url}"


BODY = {"nagaoka": threads_body, "truth": truth_body, "zutsu": zutsu_body}
REPLY = {"nagaoka": threads_reply, "truth": truth_reply, "zutsu": zutsu_reply}


def records(path) -> list[dict]:
    """台帳のnote紹介の行。date が無い台帳(頭痛)は ts の日付を入れる"""
    out = []
    path = Path(path)
    for line in (path.read_text(encoding="utf-8").splitlines() if path.exists() else []):
        try:
            e = json.loads(line)
        except Exception:
            continue
        if e.get("kind") == KIND:
            out.append({**e, "date": e.get("date") or (e.get("ts") or "")[:10]})
    return out


def used_today(day: str, base: Path | None = None) -> set:
    """今日どれかのThreadsアカウントが紹介した記事"""
    base = base or Path(__file__).parent
    return {e.get("note_key") for name in LEDGERS for e in records(base / name) if e["date"] == day}


def x_text(hook: str, url: str) -> str:
    return f"{hook}\nくわしくはnoteにまとめました。\n{url}"


if __name__ == "__main__":
    got = pick([], threads_body)
    if not got:
        raise SystemExit("note記事を取得できませんでした")
    print(f"記事: {got['title']}\n--- Threads本文 ---\n{got['text']}\n--- 返信 ---\n{threads_reply(got['url'])}")
    print(f"--- X ---\n{x_text(got['hook'], got['url'])}")
