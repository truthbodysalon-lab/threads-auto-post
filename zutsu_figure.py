#!/usr/bin/env python3
"""頭痛Threads(@truth_nagaoka_zutsuu)の「画像の解説」投稿用の図解カードを描く（2026-11-11 masa指示
「Thredsの投稿を1日10投稿を目標に その際に画像の解説も取り入れて投稿するようにして」）。

AIで絵を生成しない（画像生成はCodex経由のみのルール）。文字と図形だけを Pillow で並べた図解カード。
figure = {"title": "16字まで", "points": ["18字まで" x 2〜4], "foot": "20字まで(任意)"}
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

W, H = 1600, 900           # 横向き16:9（2026-12-24 masa指示「画像投稿はThreadsに合わせて横向き画像を作って」）
BAND = 90                  # 下の店名の帯の高さ
BG = (250, 246, 238)        # 生成り
NAVY = (31, 52, 92)
ACCENT = (232, 170, 66)     # 黄
CARD = (255, 255, 255)
TEXT = (40, 40, 48)
SUB = (110, 110, 120)
FOOTER = "頭痛改善専門｜整体院トゥルース"

FONT_CANDIDATES = [
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",          # GitHub Actions(ubuntu, fonts-noto-cjk)
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/System/Library/Fonts/ヒラギノ角ゴシック W6.ttc",                  # Mac
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
]


def _font(size: int) -> ImageFont.FreeTypeFont:
    for p in FONT_CANDIDATES:
        if Path(p).exists():
            return ImageFont.truetype(p, size)
    raise FileNotFoundError("日本語フォントが見つからない（fonts-noto-cjk を入れる）")


_HEAD_NG = "、。，．」』）］｝！？!?…ー・々ゃゅょっんをぁぃぅぇぉャュョッァィゥェォ"   # 行の頭に置かない
_TAIL_NG = "「『（［｛"                                                          # 行の末尾に置かない
_PARTICLES = "のとをにがはでもへや、。！？・」』）"


def _kind(ch: str) -> str:
    if ch.isascii() and ch.isalnum() or ch in ":.%〜":
        return "a"
    if "ぁ" <= ch <= "ゖ":
        return "h"
    if "ァ" <= ch <= "ヺ" or ch == "ー":
        return "k"
    if "一" <= ch <= "鿿" or ch == "々":
        return "j"
    return "o"


def _break_cost(text: str, i: int) -> float:
    """text[i] の手前で折ることの悪さ（0がいちばん自然）"""
    prev, nxt = text[i - 1], text[i]
    if nxt in _HEAD_NG or prev in _TAIL_NG:
        return 10000.0
    if nxt in "「『（":
        return 0.0
    a, b = _kind(prev), _kind(nxt)
    if a == b == "a":
        return 5000.0
    if prev in "おご" and b != "o" and (i < 2 or _kind(text[i - 2]) != "j"):   # 「お会計」「ご希望」の頭だけを行の終わりに残さない
        return 900.0
    if nxt in "らりるれろう" or prev == "っ" or (prev in "きしちみりい" and nxt in "出合重込始続上直"):   # 「もら／える」「書き／出す」「積み／重なる」
        return 700.0
    if prev in "」』）" and nxt in "はがをもへにでと":            # 閉じかっこの直後の助詞は前の行に残す
        return 500.0
    if prev in "、。！？」』）":
        return 0.0
    if a == b == "k":
        return 800.0
    if nxt in "型式性的感量" and a != "h":       # 「締めつけ型」「根本的」の後ろ側だけを次の行へ送らない
        return 600.0
    if nxt == "型" or (nxt == "方" and prev in "しえりいみきびち"):   # 「締めつけ型」「過ごし方」
        return 600.0
    if a == b == "j":
        return 300.0
    if a in "jka" and b == "h":               # 送りがなや助詞の手前
        return 650.0
    if prev in "をはがもへ":
        return 5.0 if b != "h" else 60.0
    if prev in "のとにでや":
        return 50.0 if b != "h" else 150.0
    if a == "h" and b in "jka":
        return 20.0
    if a == b == "h":
        return 700.0
    return 100.0


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, width: int) -> list[str]:
    """幅に収まる行に分ける。行数は少なく、長さをそろえ、言葉の切れ目で折る。
    行頭の句読点・1文字だけの行は作らない（どうしても無理な幅のときだけ許す）"""
    if "\n" in text:                          # 決まった文は、書き手が入れた改行で折る
        return [line for part in text.split("\n") for line in _wrap(draw, part, font, width)]
    n = len(text)
    if not n or draw.textlength(text, font=font) <= width:
        return [text] if n else []
    memo: dict = {}

    def best(start: int, k: int):
        """text[start:] を k 行にする最小コストと行。作れなければ None"""
        key = (start, k)
        if key in memo:
            return memo[key]
        res = None
        ends = [n] if k == 1 else range(start + 1, n - k + 2)
        for end in ends:
            line = text[start:end]
            w = draw.textlength(line, font=font)
            if w > width:
                if k > 1:
                    break
                continue
            cost = ((width - w) / width) ** 2 * 100 + (3000 if len(line) == 1 else 0)
            rest = []
            if k > 1:
                sub = best(end, k - 1)
                if sub is None:
                    continue
                cost += sub[0] + _break_cost(text, end)
                rest = sub[1]
            if res is None or cost < res[0]:
                res = (cost, [line] + rest)
        memo[key] = res
        return res

    first = None
    for k in range(2, n + 1):
        r = best(0, k)
        if r is None:
            continue
        if first is None:
            first = r
        if r[0] < 300:                        # 自然に折れた
            return r[1]
        if k >= len(first[1]) + 1:            # 行を1つ増やしても不自然なら、そこで良い方を使う
            return min(first, r)[1]
    return first[1] if first else [text]


def _cost_of(lines: list[str]) -> float:
    text, pos, total = "".join(lines), 0, 0.0
    for line in lines[:-1]:
        pos += len(line)
        total = max(total, _break_cost(text, pos))
    return total


def fit_text(draw, text: str, width: int, height: int, sizes, max_lines: int, leading: float = 1.3):
    """sizes（大きい順）の全部で折ってみて、言葉の切れ目が自然で大きい物を選ぶ。戻り値=(font, lines, 行の高さ)"""
    best = fallback = None
    for size in sizes:
        font = _font(size)
        lines = _wrap(draw, text, font, width)
        lh = int(size * leading)
        fallback = (font, lines, lh)
        if len(lines) > max_lines or lh * len(lines) > height:
            continue
        score = _cost_of(lines) + (sizes[0] - size) * 3 + len(lines) * 10
        score += sum(60 for x in lines if len(lines) > 1 and len(x) <= 3)   # 極端に短い行
        if best is None or score < best[0]:
            best = (score, (font, lines, lh))
    return best[1] if best else fallback


def draw_lines(draw, x: int, cy: int, lines, font, lh: int, fill) -> None:
    """lines を cy を中心に左そろえで描く"""
    y = cy - lh * (len(lines) - 1) / 2
    for line in lines:
        draw.text((x, y), line, font=font, fill=fill, anchor="lm")
        y += lh


def draw_point_cards(draw, points: list[str], x0: int, x1: int, top: int, bottom: int, marks: list[str]) -> None:
    """右側の要点カードを縦に並べる（文字の大きさは全カードでそろえる）"""
    n = len(points)
    gap = 22
    ch = min((bottom - top - gap * (n - 1)) // n, 260)
    y = top + (bottom - top - (ch * n + gap * (n - 1))) // 2
    tx = x0 + 144
    sizes = range(60, 43, -2)
    size = min(fit_text(draw, p, x1 - 30 - tx, ch - 16, sizes, 2)[0].size for p in points)
    pf, nf = _font(size), _font(46)
    for i, p in enumerate(points):
        y0 = y + i * (ch + gap)
        cy = y0 + ch // 2
        draw.rounded_rectangle([x0, y0, x1, y0 + ch], radius=28, fill=CARD, outline=(226, 220, 208), width=3)
        cx = x0 + 74
        draw.ellipse([cx - 42, cy - 42, cx + 42, cy + 42], fill=ACCENT)
        draw.text((cx, cy), marks[i], font=nf, fill=NAVY, anchor="mm")
        draw_lines(draw, tx, cy, _wrap(draw, p, pf, x1 - 30 - tx), pf, int(size * 1.3), TEXT)


def draw_band(draw, name: str) -> None:
    """下の店名の帯"""
    draw.rectangle([0, H - BAND, W, H], fill=NAVY)
    draw.rectangle([0, H - BAND, W, H - BAND + 5], fill=ACCENT)
    draw.text((W // 2, H - BAND // 2 + 2), name, font=_font(38), fill=(255, 255, 255), anchor="mm")


def validate_figure(fig) -> list[str]:
    errs = []
    if not isinstance(fig, dict):
        return ["figure が無い"]
    title = str(fig.get("title") or "").strip()
    points = [str(p).strip() for p in (fig.get("points") or []) if str(p).strip()]
    if not title:
        errs.append("figure.title が空")
    elif len(title) > 18:
        errs.append(f"figure.title が長い({len(title)}字・16字まで)")
    if not 2 <= len(points) <= 4:
        errs.append(f"figure.points は2〜4個({len(points)}個)")
    for p in points:
        if len(p) > 22:
            errs.append(f"figure.points「{p[:10]}…」が長い({len(p)}字・18字まで)")
    if len(str(fig.get("foot") or "")) > 24:
        errs.append("figure.foot が長い(20字まで)")
    return errs


def figure_text(fig) -> str:
    """検品用に図の文字を1本の文字列にする"""
    if not isinstance(fig, dict):
        return ""
    return "\n".join([str(fig.get("title") or "")] + [str(p) for p in (fig.get("points") or [])]
                     + [str(fig.get("foot") or "")])


LEFT = 600                 # 左の見出し面の幅


def render(fig: dict, out: Path) -> Path:
    """左に見出し、右に要点を並べた 1600x900 の図解"""
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, LEFT, H - BAND], fill=NAVY)
    title = str(fig["title"]).strip()
    tf, tl, lh = fit_text(d, title, LEFT - 100, 560, range(96, 79, -2), 4, 1.34)
    cy = (H - BAND) // 2 + 20
    bar_y = cy - lh * len(tl) // 2 - 40
    d.rectangle([54, bar_y, 184, bar_y + 14], fill=ACCENT)
    draw_lines(d, 50, cy, tl, tf, lh, (255, 255, 255))

    points = [str(p).strip() for p in fig.get("points") or [] if str(p).strip()][:4]
    foot = str(fig.get("foot") or "").strip()
    x0, x1 = LEFT + 40, W - 40
    bottom = H - BAND - (100 if foot else 36)
    draw_point_cards(d, points, x0, x1, 36, bottom, [str(i + 1) for i in range(len(points))])
    if foot:
        ff, fl, flh = fit_text(d, foot, x1 - x0, 76, range(40, 29, -2), 1)
        draw_lines(d, int((x0 + x1 - d.textlength(fl[0], font=ff)) / 2), H - BAND - 50, fl, ff, flh, SUB)
    draw_band(d, FOOTER)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, "PNG", optimize=True)
    return out


if __name__ == "__main__":
    import sys
    p = render({"title": "締めつけ型の頭痛と画面の位置",
                "points": ["画面は目線のやや下に置く", "20分ごとに20秒、遠くを見る", "首の後ろをホットタオルで温める"],
                "foot": "デスクワークの日の目安"}, Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/zutsu_fig.png"))
    print(p)
