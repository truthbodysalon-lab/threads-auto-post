#!/usr/bin/env python3
"""masaのLINE導線の分類（2026-12-05）。書き下ろしのプレゼント導線が付随的な言及扱いになり、
投稿直前に見送られてヒーローが出なかった障害の再発防止。通信なし。"""
import auto_post as ap

clear = "手が止まらないAIへの頼み方は、これです。\n\n公式LINEで『時短ガイド』と送ると、指示文が届きます。プロフィールのリンクからどうぞ。\n[COMMENT]\n続き"
incidental = "お客様の質問は、LINEの返信から拾えます。"
comment_only = "返事の下書きは、AIが得意です。\nLINEの返事も同じです。\n[COMMENT]\n公式LINEで『時短ガイド』と送ると届きます。"
unknown_kw = "公式LINEで『無関係』と送ると届きます。"

assert ap._masa_line_subject(clear) is False
assert ap._masa_line_subject(incidental) is True
assert ap._masa_line_subject(comment_only) is True
assert ap._masa_line_subject(unknown_kw) is True
print("OK test_masa_line_cta")
