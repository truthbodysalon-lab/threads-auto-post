"""@truth_body_salon の Threads で院長本人が「僕」で話す原稿（人＝院長を前に出す）。

方向性: Obsidian AI運用ルール/2026-12-09_3アカウントの方向性（店・専門・人）.md
素材の正本: Mac の ~/ig_reels_zutsu/owner_words.md（このリポジトリは公開なので写しは置かない。
  ここには原稿と根拠にした項目ID(K1 等)だけを持つ）。

原稿の決まり（足すときも同じ）:
  - 素材に無い発言・経歴・体験・数字を作らない。意味を強めない。「」は素材の原文どおりの言葉だけ。
  - 一人称は「僕」。「当院」「私」は使わない。お客様個人の話・効果の断言・実績の数字・金額・
    脅し・他院の批判・伝聞・URL・予約の呼びかけは書かない。
  - 「なぜ肩こり・頭痛を専門にしたか」「どこで整体を学んだか」は記録が無いので書かない。
  - 本体(メイン投稿)は40〜120字。続きは [COMMENT] で分ける。空行は入れない
    （auto_post は [COMMENT] の無い空行を本文とコメントの境目として扱うため）。
  - 1行目は全原稿で別の文。
  - 迷う原稿は直すより外す。本数より「本人が言っていないことを書かない」を優先する。
  - 院長の確認が要る原稿は HOLD（差し込みの対象外）。
原文との照合: python3 test_truth_owner_voice.py （正本がある Mac でだけ「」を照合する）

差し込み: generate_remix.py の TRUTH_OWNER_VOICE_ENABLED が True のときだけ、
通常投稿（共通のひな形）を1日 PER_DAY 本まで置き換える。投稿済みの原稿は二度と使わない。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

try:
    from duplicate_guard import normalize_text as _normalize
except Exception:  # 読めなくても既存生成は止めない
    def _normalize(t):
        return (t or "").split("[COMMENT]")[0].strip()

def to_owner_voice(text: str, acct: str) -> str:
    """truth（院長の個人アカウント）の文だけ「当院」→「僕の院」（2026-12-24 masa決定: 一人称は僕・当院は使わない）。
    ほかのアカウントは変えない。何度通しても同じ結果。"""
    return (text or "").replace("当院", "僕の院") if acct == "truth" else text


PILLARS = ("考え方", "向き合い方", "人柄", "自分の経験")

# owner_words.md の項目ID（正本に項目が増えたらここも広げる。テストが正本と突き合わせる）
VALID_REF_IDS = frozenset(
    [f"K{i}" for i in range(1, 14)] + [f"H{i}" for i in range(1, 15)] + [f"J{i}" for i in range(1, 12)]
    + [f"G{i}" for i in range(1, 7)] + [f"F{i}" for i in range(1, 14)]
)

MAIN_MIN, MAIN_MAX = 40, 120
COMMENT_MAX = 150

_FORBID = re.compile(
    r"当院|弊院|私|と言われて|らしいです|と聞きます|http|www\.|lin\.ee|#|＃|%|％|\d+割|円|料金|価格|無料|"
    r"予約|LINE@|公式LINE|ホットペッパー|プロフィール|フォロー|こちら|お越し|ご来院|お申し込み|"
    r"治る|治り|治せ|治し|完治|良くなります|よくなります|良くなりますよ|改善します|改善できます|楽になります|解消|効果|必ず|絶対|"
    r"\d+人|\d+名|\d+件|改善率|実績|口コミ|"
    r"手遅れ|放っておくと|危険|一生|他院|他の整体|よその|"
    r"(様|さん)が|歳の|代の(女性|男性|方)|長岡駅"
)

# (id, 柱, 根拠ID, 本文)
class Draft(tuple):
    """(id, 柱, 根拠ID, 本文)。hold=True は院長の確認が取れるまで差し込まない原稿。"""
    hold = False


# 公開してよいか院長の確認が要る原稿に付ける（体調の体験の一部・お断りの話）。確認が取れたら HOLD を外す
HOLD = dict(hold=True)

_RAW: list[Draft] = []


def _add(pillar: str, items: list[tuple]) -> None:
    for oid, refs, text, *opt in items:
        draft = Draft((oid, pillar, refs, text))
        draft.hold = bool(opt and opt[0].get("hold"))
        _RAW.append(draft)


_add("考え方", [
    ("OV-K01", ("K1",),
     "肩こりの方の体を、僕は硬いか柔らかいかでは見ていません。\n見ているのは、関節が動くか、動かないかです。"),
    ("OV-K02", ("K1",),
     "体が硬いから肩がこる、と思っている方へ。\n僕の見方は少し違って、まず関節がちゃんと動いているかを確かめます。\n[COMMENT]\n"
     "「結局シンプルで、ちゃんと関節動くような状態に整えていきましょう。」\nお客様にも、僕はこう話しています。"),
    ("OV-K03", ("K2",),
     "首が痛いとき、僕は首だけを見て終わりにしません。\n背骨や骨盤、重心のずれ、毎日の過ごし方までたどります。"),
    ("OV-K05", ("K3",),
     "長く続いた肩こりは、一気には変わらないと僕は考えています。\n体には、元の状態に戻ろうとする働きがあるからです。"),
    ("OV-K07", ("K4",),
     "僕はお客様に、水を飲む話をすることがあります。\n"
     "飲んで、出して、体の中の循環を良くしてほしいからです。"),
    ("OV-K08", ("K5",),
     "肩がこる原因を探すとき、僕は内臓の疲れも気にします。\n冷えや睡眠も、肩や首と一緒に見ています。"),
    ("OV-K09", ("K5",),
     "背中の張りが、首や肩に出てくることもあります。\n"
     "だから肩こりの相談でも、僕は背中まで含めて体全体を見ます。\n"
     "[COMMENT]\n"
     "眠れているか、体が冷えていないか。\n"
     "そういう毎日のことも、僕は聞かせてもらいます。"),
    ("OV-K10", ("K6",),
     "昔のけがを、今の肩こりと関係ないと思っている方へ。\n時間がたってから不調として出ることもある、と僕は考えています。"),
    ("OV-K12", ("K7",),
     "肩こりのセルフケアを、頑張りすぎなくて大丈夫です。\n僕はお客様に「むしろ頑張んなくていいです。」と伝えることもあります。"),
    ("OV-K13", ("K7",),
     "運動が続かなくて、肩こりは仕方ないと思っている方へ。\n僕のおすすめは、できる長さから始めることです。\n[COMMENT]\n"
     "お客様には「10分でもいいんで、ちょっと歩いてほしい。」とお話ししています。\n時間が取れない日は、もっと短くてかまいません。"),
    ("OV-K14", ("K8",),
     "休むことに後ろめたさがある方へ。\n"
     "僕にとっては、休むことも大事な体づくりのひとつです。"),
    ("OV-K15", ("K8",),
     "お昼寝ができる日は、僕は15分ほど休むことをすすめています。\n"
     "休む時間も、体のために取ってほしいです。"),
    ("OV-K16", ("K9",),
     "施術の前と後で、僕は同じ動きをしてもらいます。\n"
     "動き方の違いを、一緒に確かめるためです。"),
    ("OV-K17", ("K10",),
     "肩こりがなくなったら何をしたいか、考えたことはありますか？\n僕はお客様に、その先の話も聞くようにしています。\n[COMMENT]\n"
     "「今のこのお悩みが解決したら、どうなっていたいのかな」\n痛みの話だけでなく、ここを一緒に考えたいです。"),
    ("OV-K18", ("K11",),
     "体を任せる相手を探している方へ。\n"
     "僕が思うプロの条件は、結果、安全、適切なアドバイスの3つです。"),
    ("OV-K19", ("K12",),
     "施術を受けてもらうことだけがベストではない、と僕は考えています。\n"
     "施術を受けない時間のためのアドバイスもします。\n"
     "[COMMENT]\n"
     "「施術を受けない時間でもお体にとってベストな状態でいられるような適切なアドバイスをさせていただきます。」\n"
     "僕が前に書いた言葉です。"),
    ("OV-K20", ("K13",),
     "言われたケアができなくても、自分を根性なしと思わないでください。\nやりたいと思える伝え方をするのは、僕の役目でもあります。"),
])

_add("向き合い方", [
    ("OV-H02", ("H2",),
     "体を整えるのにかかりそうな期間を、僕は正直にお話しします。\n"
     "「僕の見立てでは」と、考えていることをそのまま伝えます。"),
    ("OV-H04", ("H3",),
     "あなたの頭痛がどれくらい辛いのか、その感覚は僕にはわかりません。\nだから、言葉で教えてほしいです。\n[COMMENT]\n"
     "お客様にも「どれくらい辛いかっていう感覚って僕わからないんで」と話しています。\n見られる体の動きと、聞かせてもらう感覚の両方が大事です。"),
    ("OV-H05", ("H4",),
     "一度受けたら通い続けないといけないのでは、と心配な方へ。\n僕は通うことを押しつけるつもりはありません。\n[COMMENT]\n"
     "「受けたからといって、ずっとこれを受けてくださいっていうつもりもないので」\nお客様には、こうお伝えしています。"),
    ("OV-H06", ("H5",),
     "忙しくて体のケアを後に回している方へ。\n"
     "体のことを思うなら、僕はなるべく優先順位を少し上げてほしいです。"),
    ("OV-H08", ("H6",),
     "毎週は通えないから整体は無理、と思っている方へ。\n通える間隔は、僕と一緒に相談して決めましょう。"),
    ("OV-H09", ("H7",),
     "僕には、頭痛の診断はできません。\n"
     "だから、痛くなる場面を丁寧に聞かせてもらいます。\n"
     "[COMMENT]\n"
     "どんな時に頭痛が出るのか、ゆっくり聞かせてください。\n"
     "病院を受診したほうがよいと思う場合は、僕からそうお伝えします。"),
    ("OV-H10", ("H12",),
     "頭痛で病院に行くのを迷っている方へ。\n診断は病院でしかできないので、僕は受診も大事にしてほしいです。\n[COMMENT]\n"
     "「病院で何も問題なければそれはそれで安心です。でも正しい診断は病院じゃないとできない。」\n僕が前に書いた言葉です。"),
    ("OV-H11", ("H8",),
     "僕が目指しているのは、不調のために通うだけではない場所です。\n"
     "体にとってプラスになるから通いたい、と思っていただける場所にしたいです。"),
    ("OV-H12", ("H9",),
     "もう施術が必要ないと感じた方には、僕は卒業も提案しています。\n"
     "体の不調が少しでも解決して、趣味や仕事、家庭の負担が減ればと思って施術をしているからです。"),
    ("OV-H13", ("H10",),
     "肩こりの施術の前に、僕は悩みや生活の状況をしっかり聞きます。\nそこがわからないまま体にさわることは、僕にはできません。"),
    ("OV-H14", ("H11",),
     "揉んでほしいだけ、という方のご希望には、僕は応えられません。\n"
     "そういう方には、ほかの所をおすすめしています。\n"
     "[COMMENT]\n"
     "僕では対応できないことを、先に正直にお伝えしたいです。\n"
     "自分に合う場所を選んでもらうためです。"),
    ("OV-H15", ("H13",),
     "体の勉強を、僕はここで終わりにするつもりがありません。\n「これからも学び続け考え続け伝え続けていきます。」と書いたとおりです。"),
    ("OV-H17", ("G6",),
     "僕が健康の発信を続けているのには、理由があります。\n肩こりや頭痛のある方に、少しでも体に興味を持ってほしいからです。"),
])

_add("人柄", [
    ("OV-J01", ("J1",),
     "体のずれの話を僕がするのは、あなたを責めたいからではありません。\nいまの状態を、一緒に知っておきたいだけです。\n[COMMENT]\n"
     "お客様には「決していじめてるわけではないんですけど」と前置きすることもあります。"),
    ("OV-J02", ("J2",),
     "肩こりの悩みを丁寧に書いてくださる方に、僕はまずお礼を伝えたいです。\n"
     "「ご丁寧に細かく書いていただきありがとうございます。」"),
    ("OV-J03", ("J3",),
     "実は僕は、油を取りすぎると太りやすい体質です。\n筋肉もつきにくいので、ちゃんと運動しないといけないと思っています。"),
    ("OV-J04", ("J3",),
     "実は僕、脂っこいものが好きです。\n"
     "でも少し多く食べると、すぐに胃もたれしてしまう体質なんです。\n"
     "[COMMENT]\n"
     "肩こりや頭痛の相談を聞いている僕にも、こういう体のくせがあります。"),
    ("OV-J05", ("J4", "F5"),
     "僕は富山から長岡に引っ越した、まさにその日に開業しました。\n"
     "準備はゼロで、我ながらアホですよね。"),
    ("OV-J08", ("J7",),
     "今こうして発信している僕は、もともと人前で話すのが苦手でした。\n自分に自信も持てないほうでした。\n[COMMENT]\n"
     "だから、相談するのが苦手な方もそのままで大丈夫です。\nうまく話せなくても、僕から少しずつ聞かせてもらいます。"),
    ("OV-J09", ("J8", "K7"),
     "新しいことを始めるのがおっくうな方へ。\n以前の僕も、変化することがとても苦手でした。\n[COMMENT]\n"
     "「以前の僕は変化をする事にとても億劫でした。」\nだから体の習慣も、できる範囲からでいいと思っています。"),
    ("OV-J11", ("J9",),
     "開業したころの僕は、伝えたいことをうまく言葉にできませんでした。\n施術を受ける大切さを、伝えられていなかったと思います。"),
    ("OV-J12", ("J11",),
     "僕も、はじめから何でもできたわけではありません。\n最初は自信も知識もなく、行動にも移せませんでした。"),
    ("OV-J15", ("F2", "F12"),
     "僕は大学まで、ずっと野球を続けてきました。\n"
     "高校は野球をするために県外へ出て、寮生活を送りました。"),
    ("OV-J16", ("F1",),
     "静岡で育った僕にとって、長岡は母の実家がある町です。\nこの町で、肩こりや頭痛の相談を聞いています。"),
])

_add("自分の経験", [
    ("OV-G01", ("G1",),
     "長く続く不調を抱えている方へ。\n"
     "僕もあなたと同じように、長年の不調に悩まされてきました。\n"
     "だから、そのつらさは分かります。"),
    ("OV-G02", ("G2",),
     "僕が体の勉強をした背景には、自分の不調があります。\nいろんな不調を経験して、解決する方法を探して学びました。"),
    ("OV-G03", ("G3",),
     "僕は、ぎっくり腰を3回経験したことがあります。\n"
     "最初の1回は、まだ高校2年生のときでした。\n"
     "[COMMENT]\n"
     "なぜ繰り返すのかを考えて、僕は体のゆがみに目を向けるようになりました。"),
    ("OV-G04", ("G4",),
     "僕にも、自律神経の乱れで頭痛があった時期があります。\n"
     "ストレスで眠れないことも経験しました。"),
    ("OV-G05", ("G4",),
     "体がつらくても仕事を休めない方へ。\n"
     "僕も、不調を抱えたまま何とか仕事をしていこうとした時期があります。\n"
     "[COMMENT]\n"
     "急な動悸や過呼吸、暴飲暴食もありました。\n"
     "あのころの僕は、かなりつらかったです。"),
    ("OV-G06", ("G4",),
     "いろいろ試しても体の不調が変わらない、という方へ。\n僕も病院や整体に行きながら、ほかの方法を探し続けた経験があります。"),
    ("OV-G07", ("G4",),
     "僕が何も気づかずにあきらめていたら、まだ体の不調に悩んでいたかもしれません。\n"
     "仕事もしていなかったかもしれません。"),
    ("OV-G08", ("G4",),
     "僕が今の施術に出会ったのは、自分の不調を何とかしたくて方法を探していた時です。\n"
     "そこから、体の健康をさらに学びました。"),
    ("OV-G09", ("G5",),
     "僕が体についての発信をするのは、自分にも辛い経験があったからです。\n肩こりや頭痛を我慢している方に、届いてほしいと思っています。\n[COMMENT]\n"
     "体がなぜ不調になるのかを、僕は身をもって経験しています。\n今こうして仕事ができているのも、その経験があるからだと思っています。"),
    ("OV-G11", ("G1",),
     "長く続く不調を経験した僕には、忘れられないことがあります。\n"
     "体が良くなった時の感動です。"),
    ("OV-G13", ("F4", "F9"),
     "整体の仕事の前、20代の僕は介護施設の管理者でした。\n採用や入居される方のこと、急な対応まで担当していました。"),
    ("OV-G14", ("F13",),
     "介護施設にいたころ、僕は決めて動く経験を何度も重ねました。\n"
     "逃げずに相手のことを考えて行動するうちに、仕事をしっかり回せるようになりました。"),
    ("OV-G15", ("F12",),
     "僕は東京で就職して、富山へ転職し、それから長岡に来ました。\n自分の店を持とうと思って選んだのが、母の出身地の長岡です。"),
    ("OV-G16", ("F8", "F2"),
     "富山にいたころの僕は、野球の選手の体を支える仕事をしていました。\n中学生の硬式チームで、トレーナー兼コーチもしました。"),
])


def _interleave() -> list[tuple[str, str, tuple[str, ...], str]]:
    """柱を順番に混ぜた並び（使う順）。同じ柱が続かないようにする。"""
    groups = {p: [r for r in _RAW if r[1] == p] for p in PILLARS}
    out = []
    while any(groups.values()):
        for p in PILLARS:
            if groups[p]:
                out.append(groups[p].pop(0))
    return out


DRAFTS = _interleave()


# ── 検品 ──────────────────────────────────────────────

def split_parts(text: str) -> list[str]:
    return [s.strip() for s in text.split("[COMMENT]")]


def first_line(text: str) -> str:
    return split_parts(text)[0].split("\n")[0].strip()


def quotes(text: str) -> list[str]:
    return re.findall(r"「([^」]*)」", text) + re.findall(r"『([^』]*)』", text)


def parse_source(source: str) -> dict[str, str]:
    """owner_words.md を {項目ID: その項目の行（次の項目・見出しの手前まで）} に分ける。"""
    items: dict[str, str] = {}
    cur = None
    for line in source.split("\n"):
        m = re.match(r"- ([KHJGF]\d+) (.*)", line)
        if m:
            cur = m.group(1)
            items[cur] = m.group(2)
        elif line.startswith("## "):
            cur = None
        elif cur:
            items[cur] += "\n" + line
    return items


def validate(oid: str, pillar: str, refs, text: str, source: dict[str, str] | None = None) -> list[str]:
    """1本の原稿の不合格理由（合格なら空）。source は parse_source の結果（正本がある時だけ渡す）。"""
    bad = []
    parts = split_parts(text)
    main = parts[0]
    if pillar not in PILLARS:
        bad.append("柱の名前が違う")
    if not refs or any(r not in VALID_REF_IDS for r in refs):
        bad.append(f"根拠IDが不正: {refs}")
    if "僕" not in main:
        bad.append("本文に僕がない")
    m = _FORBID.search(re.sub(r"「[^」]*」", "", text))
    if m:
        bad.append(f"禁止語: {m.group()}")
    n = len(main.replace("\n", ""))
    if not MAIN_MIN <= n <= MAIN_MAX:
        bad.append(f"本文の字数 {n}")
    if any(not p for p in parts):
        bad.append("空のコメント")
    if any(len(p.replace("\n", "")) > COMMENT_MAX for p in parts[1:]):
        bad.append("コメントが長い")
    if "\n\n" in text or "【続き】" in text:
        bad.append("空行・続きマーカーは使わない")
    if "ですか。" in text:
        bad.append("「ですか。」は？にする")
    if source is not None:
        for r in refs:
            if r not in source:
                bad.append(f"正本に無い項目: {r}")
        for q in quotes(text):
            if not any(q in source.get(r, "") for r in refs):
                bad.append(f"「」が原文と一致しない: {q}")
    return bad


def check_all(source_path: Path | None = None, drafts=None) -> list[str]:
    """全原稿の検品。正本(owner_words.md)があれば「」と項目IDも照合する。"""
    drafts = DRAFTS if drafts is None else drafts
    source = None
    if source_path is not None and Path(source_path).exists():
        source = parse_source(Path(source_path).read_text(encoding="utf-8"))
    fails, ids, firsts = [], set(), {}
    for oid, pillar, refs, text in drafts:
        fails += [f"{oid}: {r}" for r in validate(oid, pillar, refs, text, source)]
        if oid in ids:
            fails.append(f"{oid}: ID重複")
        ids.add(oid)
        f = first_line(text)
        if f in firsts:
            fails.append(f"{oid}: 1行目が {firsts[f]} と同じ")
        firsts[f] = oid
    for a, b in zip(drafts, drafts[1:]):
        if first_line(a[3])[:5] == first_line(b[3])[:5]:
            fails.append(f"{a[0]}/{b[0]}: 書き出しが続けて同じ形")
        if split_parts(a[3])[-1][-7:] == split_parts(b[3])[-1][-7:]:
            fails.append(f"{a[0]}/{b[0]}: 締めが続けて同じ形")
    return fails


# ── 使用済みの判定と選び方 ──────────────────────────────

def ledger_state(ledger: Path, today: str, drafts=None) -> tuple[set[str], int]:
    """投稿台帳(log_truth_posted.jsonl)から (投稿済みの原稿ID, うち今日投稿した本数) を返す。読むだけ。"""
    drafts = DRAFTS if drafts is None else drafts
    by_key: dict[str, str] = {}
    for oid, _, _, text in drafts:
        by_key[_normalize(text)] = oid
        by_key["1:" + first_line(text)] = oid
    used: set[str] = set()
    today_ids: set[str] = set()
    if not Path(ledger).exists():
        return used, 0
    for line in Path(ledger).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            e = json.loads(line)
        except Exception:
            continue
        t = e.get("text") or ""
        oid = (by_key.get(e.get("pk") or "") or by_key.get(_normalize(t) if t else "")
               or by_key.get("1:" + t.split("\n")[0].strip()))
        if oid:
            used.add(oid)
            if str(e.get("date") or "")[:10] == today:
                today_ids.add(oid)
    return used, len(today_ids)


def pick(ledger: Path, today: str, per_day: int, ok=None, drafts=None) -> list[tuple]:
    """今日キューに入れる原稿（未投稿を並び順に）。今日すでに投稿した分は本数から引く。
    並び順が固定なので、同じ日に何度生成しても同じ原稿になり、合計は per_day を超えない。"""
    drafts = DRAFTS if drafts is None else drafts
    used, done_today = ledger_state(ledger, today, drafts)
    out = []
    for d in drafts:
        if len(out) >= per_day - done_today:
            break
        if getattr(d, "hold", False) or d[0] in used or (ok is not None and not ok(d[3])):
            continue
        out.append(d)
    return out


def remaining(ledger: Path, today: str) -> int:
    used, _ = ledger_state(ledger, today)
    return sum(1 for d in DRAFTS if not d.hold and d[0] not in used)
