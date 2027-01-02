# Threads投稿停止 障害台帳

## 運用ルール（必読）
投稿停止障害を直したら、**同じcommitで (1) 再発を捕まえる検査を `verify_system.py` に追加 (2) この台帳に1行追記**する。
**検査IDの無い修正は完了扱いにしない。** 検査IDは `verify_system.py` の `CHECK_REGISTRY`（C番号→実コードのid接頭辞）に登録し、
C20（台帳整合）が「台帳の検査IDが実コードに実在するか」を毎日突合する（無ければFAIL）。
毎朝の検証D（daily-marketing-automation）は C18/C19/C20 のFAIL・WARNを最優先で原因特定→修正→本台帳追記まで行う。

表の書式: 行は `| 発生日(YYYY-MM-DD) | 症状 | 根本原因 | 修正commit | 再発防止の検査ID | 検知までの時間 |`。5列目のIDは `C16` のように `C+数字`。

## 台帳

| 発生日 | 症状（何時間・どのアカウント） | 根本原因 | 修正commit | 再発防止の検査ID | 検知までの時間 |
|---|---|---|---|---|---|
| 2026-12-31 | 【対象: Threads ダイエット】12/31 20:03〜1/2 12:06の約40時間、全枠0本（workflowは「成功」・失敗通知なし） | ツリー3つ目で、下書きの作成2秒後の公開が「Media Not Found」(HTTP 400 / code 24 / 4279009)。エラー文の OAuthException で制限扱いになり停止ファイルができた。解除は本人の返事待ちで止まり、毎日の検査にも停止を見る項目が無かった | 55a257d6（公開前の待ち）・本commit（threads_ready.py: 頭痛と解説画像にも適用／この間違いだけは同じ下書きの公開をやり直し、だめでも停止しない／止まったままなら1日1回🙋通知） | C43 | 12/31 20:14に自動処置が検知・再開は約40時間後 |
| 2026-11-21 | 【対象: Threads nagaoka】11/21夕方から自前投稿0本（11/26 10:45の検証時点も継続。C8/C10 FAIL・外形APIはHTTP 400） | Threadsのセキュリティ確認（checkpoint・code 190）。本人がログインして確認を終えるまでコードでは直せない | 01d78117（停止の検知・60分おきの試し直し・🙋を1日1回通知）。復旧は本人の手動操作待ち | C8, C10 | 約30時間（11/23に判明） |
| 2026-10-14 | 【対象: Threads truth】診断アンカー「自分の頭痛のタイプ、答えられますか？」が 10/14・10/15・10/20・10/23 に同日再選択。047538d6(10/14 10:23)以前は19時台に同日二重投稿、以後は投稿直前の同日チェックで見送りループ（10/23 19:08〜23:00 0本・40/50本、まとめて回復も同じ候補で停止） | 台帳textはclean_text（URL・CTAラベル行除去＋「ですか。→？」）でキュー原文の照合キーと一致せず already_posted_ever/7日ガードが空振り。唯一のガードがAPI直近12h窓で、朝7:08の投稿は19:08に窓外。まとめて回復は同じ候補を連続選択して連続3回失敗で打ち切り | 本commit（auto_post.py: mark_postedが照合キーpkを併記・get_posted_texts/_today_ledger_pkeys で照合（pk無しの旧エントリーは従来どおり）／API重複窓=max(本日0:00 JST,12h)＋ページ送り(_api_dedup_cutoff/_api_posts_since)／_run_account_batch で不成立候補を同一バッチ内で再選択しない(_batch_note_attempt)） | C42 | 約9日（10/23の40本割れ調査で発覚） |
| 2026-10-21 | 【対象: Threads masa】前半50本のInstagramテーマが9〜12本（基準32本以上）。投稿数は変わらず主テーマだけが崩れる静かな不具合（10/17以降） | 10/17のuplink型作り直し(5704455a)で組合せ投稿5型のうち3型の1行目が同じ`{hook}`になり、1行目の種類が120→78に減少。台帳(segment_registry)の重複キー=1行目＋7日再投入禁止で補充候補(固定80+組合せ)が枯渇。さらに1日2回以上の再生成が別の候補を選び消費が倍増、組合せはランダム60回試行のため残りを取りこぼした | 本commit（masa_insta_content.py 7型・1行目を型ごとに別／generate_remix.py `_fill_insta_theme_posts` 当日登録分を優先・全件走査／verify閾値を32本へ） | C27 | 約4日（テスト失敗で発覚） |
| 2026-10-20 | 【対象: Threads truth/nagaoka/masa】毎朝生成するヒーロー投稿が実質0本しか投稿されない（10/14〜10/20の生成30本/アカに対し実投稿0本。10/13のみtruth6・masa7〜9本）。投稿は継続しておりstallは出ない静かな取りこぼし | ヒーローは朝6:47の生成バッチの後にpush→generate_remix再実行で追加バッチとして積まれる。get_next_postは全バッチを先着順に並べて先頭から選ぶため、ヒーローは最初のバッチ(約100本)の後ろに回り1日50本では届かない。加えて翌日にヒーローファイルが上書きされ未投稿分が消える | 本commit（auto_post.py `_hero_priority_order`・generate_remix.py `_load_hero_posts` 3日猶予+carry・hero_carry.py） | C26 | 約7日（オーナー指摘で発覚） |
| 2026-10-07 | 【対象: Threads全3アカ】10/03(全3アカ50本)・10/04(truth/masa32・nagaoka23)・10/06(truth41)の投稿台帳(log_*_posted.jsonl)が欠落し、重複ガードが効かず同文が6〜9時間後に再投稿（truth6組/nagaoka4組/masa2組）。9/25 21:04の並走で秒差二重投稿(truth2組・masa5組) | 台帳commit全失敗(10/03・d1de7c30で修正済み)と並走run(10/07修正済み)。台帳欠落を検知する検査自体が無かった | 本commit: verify_system.py C25 ledger_gap（API実投稿数と台帳行数の突合） | C25, C24 | 約4日（監査で発覚） |
| 2026-10-07 | 【対象: Instagram(masa リール)】`v0703_reel_04.mp4` が08:06:56と08:08:19に二重公開（media_id 18029372639916743/17887746264653239） | IG Reels が workflow_dispatch で2本同時起動。concurrencyで直列化されても後発runは起動時SHAをcheckoutするため先発のposted.jsonl更新を見ずalready_posted()が空振り（13本の投稿WFは実行前pullなし） | ig-autopost-cloud d91e3bf: 全13WFにmain同期step追加・already_posted()を対象日でも判定 | C24（IG版=ig_verify.py 4b同日重複検知） | 約1日（監査） |
| 2026-10-07 | 【対象: uplink(@uplink0117)】同日再投稿572件・全文一致10分以内4組(91〜122秒差) | テンプレ枯渇(ユニーク1行目203種)でDEDUP_LOOKBACK=80を超え、15回重複で最終フォールバックが重複チェック無しで出力(14日で1034件)。並走の証拠なし | ~/threads-uplink threads_auto_post.py: 最終フォールバックで本日投稿済みを避ける＋flock排他、status.pyに同日同文表示（※テンプレ素材追加と同文許容はmasa判断） | C24（uplink版=status.py「同日同文の重複」） | 長期（監査で発覚） |
| 2026-10-07 | masa「インスタで『機械が苦手』と…」が06:05に3秒差で2本（同日重複） | 常駐runのsingle-keeper判定で、in_progress照会が失敗→空を『旧run無し』と誤判定し2本目が起動、2本の常駐runが並走して同じ候補を同時投稿 | auto_post.yml: 照会失敗時は起動しない＋毎サイクル古いrunがいれば降りる | C24 | 約1日（ユーザー指摘） |
| 2026-10-06 | 12:34〜13:44の約70分、CIの台帳commit/pullが全失敗・uplink追加枠がJSONDecodeError停止（truth 13:05分3本が台帳欠落）／truth診断アンカー「頭痛改善の第一歩は…」が06:09と13:05に同日二重投稿 | ①手元から uplink_repost_pool.json をpush→常駐runの旧ymlはこのファイルをcommit対象外で未コミット保持→autostash復元が競合し未解決(U)のまま残り以後のcommit/pullが全滅 ②_shindan_anchor_okが台帳text(URL抽出後)に_is_shindanを掛けており当日同一テンプレ判定が8/18以降一度も効いていなかった（台帳失敗とは独立・8/27〜多数） | auto_post.yml safe_pull（U自動解消）＋auto_post.py 1文目一致判定（本commit） | C23 | 約70分（ログ）／二重投稿は約1.5か月未検知 |
| 2026-10-03 | 全アカウントの投稿ログpushが約16時間停滞（10/02 18:04以降。投稿自体は継続・ログ/重複ガード/集計が古い） | 常駐runのpull --rebaseが未コミット変更（unstaged）で毎回失敗しpush rejectedが続いた | auto_post.yml `pull --rebase --autostash`（本commit） | C21 | 約16時間（検証D） |
| 2026-10-02 | 全アカウント約5.5時間0本（6:06/9:43/15:17の3回しか起動せず） | GitHub Actionsのschedule(cron)が混雑時に1日3回へ間引かれた。runはsuccessで気付けず | ea3bdceb / 9a7e231f / 0c9457ca（常駐ループ化＋keeper連鎖＋ローカルwatchdogのdispatch起動） | C18, C19 | 約5.5時間（人が気付くまで） |
| 2026-09-29 | truth 約4時間0本 | 重複で弾かれたLINE候補を同一実行内で再選択し続け、3連続失敗で毎ラン諦めた（疑問符正規化の漏れも併発） | 01487898 / 392087dd（実行内ブロックリスト） | C17 | 約4時間 |
| 2026-09-23 | masa 約24時間0本（9/23 08:50〜） | `_listin_last_used_order` 未定義のNameErrorで処理全体が落ち、最後のmasaに到達しなかった（アカウント処理が非隔離） | a71f8111 / 12b2ede9 / 19bbc9e4（アカウント隔離＋次候補スモーク） | C16 | 約24時間 |
| 2026-09-21 | masa 44/50本（日次の取りこぼし） | 本文がURL抽出で全消滅する候補を再選択し続け、バースト予算(n+6)を消費 | 0fd6300e / 85d7ac09 | C8 | 翌朝の検証（約1日） |
| 2026-09-12 | masa AI活用系投稿が実質0本（日単位） | AI活用系テンプレの全期間dedup枯渇／LINEリストイン7日重複ガードのURL抽出後判定バグ | 9830abda / 1d6daef4 | C10 | 翌日の検証（約1日） |
| 2026-08-27 | CIが打切りでfailureとなり遅れバースト時に投稿・ログ消失 | auto_post CIのtimeout 15分が遅れ時のバースト投稿に不足 | a4ec9864 / 8785b27f | C10 | 不明（検証で発覚） |
| 2026-08-21 | nagaoka LINE導線が3日停止 | LINEリストインのプール枯渇→先頭固定→API重複→未投稿のまま枠消化 | 0f1c6b45（プール16本化・LRU・API重複事前回避） | C14 | 3日 |
| 2026-08-03 | masa cta_profile(診断導線)が約2週間0本（〜08-17） | 全期間dedupで全テンプレが枯渇（アンカー投稿の永久ブロック） | e818403c | C8 | 約2週間（検証D・08-17） |
| 2026-07-21 | 全アカウント47/50本（21:45以降に実行なし） | 終盤(21〜23時)にcronが発火せず取りこぼし（100%到達時刻が22時で遅すぎた） | 45a53051（21時100%按分・終盤cron追加） | C10 | 翌朝（約半日） |
| 2026-07-16 | truth 5本で停止／HPB CTAが同日重複ブロックを再選択し続け1日停止 | 通常投稿・CTA候補の無限再選択ループ＋ログ同期ラグ | 2427fd36 / ce465192 | C17 | 約1日 |
| 2026-07-10 | masa 50本を12:56に使い切り午後無音／truth LINE重複の無限再選択で16本のまま夜まで全停止 | ペースフロアバグ（固め打ち）＋LINE重複ループ | 5d98bb2c / d00d8885（watchdog常駐＋配分検査） | C10, C11 | 数時間〜半日 |
| 2026-06-26 | nagaoka 約1週間0本（〜07上旬） | テンプレ約9種が7日ガードで全滅し候補が尽きた | （auto_post.py「テンプレ約9種が7日ガードで全滅」の修正・commit特定不能） | C8 | 約1週間 |

## 検査IDの意味（verify_system.py）
- C8 `exec:daily50` / C10 `exec:pacing` … 昨日の実投稿数（外形API）が50本・40本を下回らないか
- C11 `exec:watchdog` … 見張り番(watchdog-ci)の死活
- C14 `exec:imagepost` … 画像投稿パイプラインの停止
- C16 `next_post` … get_next_post が3アカウントとも例外なく動く（NameError系の全停止）
- C17 `dup_reselect` … 重複で弾かれた候補を同一実行内で再選択しない
- C18 `exec:chain_gap` … 常駐連鎖(auto_post.yml)の24h最大空白（30分WARN/90分FAIL・in_progress0本はFAIL）
- C19 `exec:post_interval` … 昨日6-23時の最大投稿間隔（90分WARN/180分FAIL・外部ツール投稿は除外）
- C21 `exec:log_sync` … 投稿ログpushの停滞（7-23時に90分WARN/180分FAIL）
- C25 `ledger_gap` … 昨日のAPI実投稿数に対し台帳(log_*_posted.jsonl)が欠けていないか（0行/半数未満でFAIL）
- C24 `dup_sameday` … 同日に同じ投稿が2回以上（外形API）。常駐run並走の検知
- C23 `same_day_anchor` … 診断アンカーの同日同一テンプレ拒否＋auto_post.ymlのautostash競合自動解消
- C20 `ledger` … 本台帳の検査IDが実コードに実在するか
- C42 `dedup_key` … 台帳の照合キーpkで同日同一原稿を再選択しない・API重複窓が本日0:00 JSTまで届く・まとめて回復が不成立候補を連続で選ばない（模擬）

- 2026-10-04追記: 上記ログ停滞の副作用で10/03分の台帳(log_*_posted.jsonl)が欠落（API実投稿は50/55/50本）。10/04分は10:23のpushから復旧済み。C19 `exec:post_interval` は10/03を見るため、10/04 JSTの翌日判定でPASSに戻る見込み（欠落分は復元不能・修正は d1de7c30 で済み）。

- 2026-10-09追記: C19 `exec:post_interval:nagaoka` が10/08 06:00〜9:07の187分でFAIL。実投稿は53本(API)で停止ではなく、外部ツール投稿(約20本/日)がペース計算に算入され自前投稿の開始が遅れる設計のため（誤検知）。nagaokaのみ外部ツール分を含む全投稿で間隔判定するよう verify_system.py を修正。

- 2026-10-13追記: truth診断アンカー「自分の頭痛のタイプ、答えられますか？」が10/01・10/02・10/07・10/12に同日2回投稿（C24 dup_sameday FAIL）。原因=`_recent_api_firstlines` / `_recently_posted_on_threads` のAPI取得が limit=25 で、返信(コメント)も数えるため直近数時間分しか見えず、12h窓の重複ガードが9時間前(10/12 07:03→16:02)の投稿を検出できなかった。修正=両関数を limit=100 に拡大。検知は既存C24。

- 2026-10-20追記(ヒーロー照合キーの誤判定と取りこぼし): 「全てのヒーローを投稿する」修正(8171981)の後も、(1)照合キーが正規化1行目だったため通常テンプレの1行目がヒーローと同じだとテンプレがヒーロー扱いで先に出てヒーロー本体が捨てられる、(2)投稿台帳の `index` を「最終バッチの位置」と読む旧形式互換(`old_posted_keys`)が text 付きエントリーにも効いて、無関係な最終バッチ原稿(前半に差し込まれたヒーロー)が投稿済み扱いで飛ばされる(模擬でtruthのヒーロー4/17・nagaokaの1/19が50本内に出ず)、(3)masaのヒーローが検品(僕は始まり)・LINE言及キャップで投稿直前に黙って弾かれる、の3経路でヒーローが落ちた。対策=照合キーを本文全体のsha1(`generate_remix._hero_key`)にして台帳へ `hk` を併記(hk無しの旧エントリーは最初の段落で照合)・旧index互換は text 無しの真の旧エントリーに限定・最初の段落がヒーローと同じテンプレは未投稿ヒーローがある間は走査から外す・`hero_check.py` で保存前に落ちるヒーローを洗い出す(SKILL.mdのヒーロー手順に配線)。検査=verify C26(`hero_posted`)。

- 2026-10-24追記(truth 10/23 が40/50本): 朝(約06時台)に投稿済みの診断アンカー「自分の頭痛のタイプ、答えられますか」が、台帳text(URL除去・「？」補正後)とキュー原文(「。」・URL付き)で正規化が一致せず `already_posted_ever` がFalseのまま、API直近12h窓(`_recent_api_firstlines`)の失効する19:08から毎サイクル同じ候補として再選択された。投稿直前の同日チェックで毎回「見送り」→return（再選択ブロックなし）→3回連続失敗で諦める、を22:57まで約4時間繰り返し(watchdogは常駐中のためkick見送りのみ)、40本で終了。修正: get_next_post が本日台帳の1文目キー(`_today_ledger_firstline_keys`)と一致するアンカー系候補を選択段階で除外、投稿直前の同日見送りも `_RUN_BLOCKED_FIRSTLINES` に登録。検査: verify_system C40 `stuck_anchor:truth`（模擬テスト・修正前FAIL/修正後PASS）。 再発防止（見張りの弱点・2026-10-24）: 常駐run稼働中でも『無投稿60分＋ペース5本遅れ』で通知・90分で常駐を再起動（watchdog.py/watchdog_ci.py）、投稿側の自己検知（不足なのに3サイクル連続0本で通知・同じ1文目が1時間3回見送られたら当日除外＝auto_post.py）。検査: verify_system C41 `alive_stall:<acct>`（昨日の常駐稼働中90分以上無投稿）、模擬テスト test_selfwatch.py。

- 2026-11-12追記: C19 `exec:post_interval:masa` が11/11 14:13〜18:12の238分でFAIL。実投稿は41本(API)で停止ではなく、Buffer等の外部投稿(約10枠/日)がペース計算に算入され自前投稿が間引かれる設計（nagaokaの10/09と同型）。全投稿で判定する対象にmasaを追加（verify_system.py）。

- 2026-11-25追記: C19 `exec:post_interval:truth` が11/24 07:38〜10:16の157分でWARN（10本は投稿済み・停止ではない）。原因=11/23に入れた空白の穴埋め `MAX_GAP_MIN=150` が注意しきい値150分と同じで、常駐ループ(10分毎)の分だけ必ず超える。修正: auto_post.py の既定値を135分に変更（1日10本の上限・最小45分間隔は不変）。検査: C19, C41。

- 2026-11-15追記(1日10本化後の検査しきい値ずれ): 11/14に全アカウント1日10本へ統一したが、C19 `exec:post_interval`・C41 `alive_stall`（90分WARN/180分FAIL＝50〜30本/日前提）とC25 `ledger_gap:masa`（API半数未満でFAIL）が旧前提のまま、truth/masaに正常運転のWARN・FAILが出た（10本/日の最大間隔は約120〜135分が正常・masaは外部uplink約10本/日がAPI合計に数えられ上限到達で自前2本になる設計）。修正: verify_system.py に GAP_WARN_MIN/GAP_FAIL_MIN（1日20本未満は150/240分）を追加しC19/C41へ適用、C25のmasaをnagaoka同様「台帳0行のみFAIL」に緩和。検査: C19, C41, C25。

- 2026-11-26追記: C19 `exec:post_interval:truth` / C41 が11/25 06:02〜の155分でWARN（10本は投稿済み・停止ではない）。発生は上記11/25追記の修正（commit 0c4be60a・11/25 10:47、MAX_GAP_MIN 150→135）より前の時間帯。追加の修正はせず、11/27朝の検証で11/26分を確認する。検査: C19, C41。

- 2026-11-27追記: ①C19 `exec:post_interval:truth` は11/26分が最大69分でPASS（上記11/25・11/26追記の確認完了）。②verify `nagaoka_filler:truth` が11/26 17:44のクラウド検品でFAIL（1本・位置26）。原因=11/25の指示で `_ensure_nagaoka` は外したが、固定テンプレに直接書かれた決まり文句（「長岡市で整体院を兄妹で運営しています。」等と`{nagaoka}`）が残り、模擬60回中10回で前半30本に混入。投稿停止ではない。修正: generate_remix.py `_drop_nagaoka_phrases` を truth の通常テンプレ・追加テンプレに適用（修正後の模擬60回で混入0）。検査: verify `nagaoka_filler:truth`。

- 2026-11-28追記: ①C19 `exec:post_interval:nagaoka` / C41 `alive_stall:nagaoka` が11/27分でFAIL（06:00〜663分）。原因=11/23の行の停止（Threadsのセキュリティ確認 code=190）が11/27 16:53の実行まで続き、17:03の投稿成功で解除（account_block_state.json は空・11/28は10:24までに7本）。停止中の検知・通知は11/23の対策が動いていたため追加の修正なし。検査: C19, C41。②`exec:daily50:truth` が11/27分で29/30本。原因=1日30本のアカウントも累計目標の満了が22時台（PACE_FULL_HOUR=22）で、常駐ループ10分毎＋25分空け（実際は30分に1本）だと30本目が23時を過ぎる（模擬200回すべて29本）。修正: auto_post.py に PACE_FULL_HOUR_30=21（1日30本以上のアカウントだけ21時台に満了。上限・25分空け・masaは不変。模擬200回すべて30本）。検査: exec:daily50。

- 2026-11-29追記: ①verify `nagaoka_store_local` がWARN（地域ネタ型0本・生成のたびに「出せる原稿が足りず 0/5 本」）。原因=11/26追加の使い回し防止が segment_registry の created（投稿ではなく生成のたびに付く）を使用済みと数えており、1日に何度も生成するため3日で11月の原稿40本を使い切った（台帳登録40本・実投稿は一部だけ）。放置すると11/30以降の生成で地域ネタが0本になる状態。修正: generate_remix.py `_insert_nagaoka_store_local_posts` の使用済み・話題の間隔の判定を投稿台帳（実投稿）に変更。検査: verify `nagaoka_store_local`・test_nagaoka_store_local.py。②verify `exec:line_listin:truth` がFAIL（直近3日0件）は誤検知（実投稿は毎日あり台帳 is_line=true）。原因=11/25にtruthのLINEリストインを専用テンプレへ差し替えたが、検査は共通テンプレの1文目だけを照合していた。修正: verify_system.py でアカウント別プールも照合。③同テンプレと頭痛CTAの「〜ませんか。」3件が句点のままだったため「？」に変更（投稿直前の補正は「ませんか」を対象にしない）。
- 2026-12-04追記: verify `nagaoka_local:truth` がWARN（前半30本中5〜7本・目安10本）。原因=truthの長岡市の投稿 `_insert_nagaoka_local_posts` が segment_registry の created（生成のたびに付く）を使用済みと数えており、地域ネタは49本中47本・院長型は10本中9本が「使用済み」になっていた（実投稿は25本・5本）。11/29の店舗側と同じ原因の直し漏れ。修正: 使用済みの判定を投稿台帳（実投稿・全期間。auto_post が投稿済み原稿を二度と出さないのに合わせる）に変更。検査: verify `nagaoka_local:truth`・test_nagaoka_local.py に「生成を繰り返しても台帳登録だけでは原稿が減らない」検査を追加。

- 2026-12-05追記: C26 `hero_posted:masa` がWARN（12/04のヒーロー1本が未投稿）。原因=書き下ろしの原稿「公式LINEで『時短ガイド』と送ると…」が固定テンプレではないため `_masa_line_subject` で付随的なLINE言及扱い（上限1本）になり、同日にLINE導線が1本出た後の12/04 20:20に投稿直前で見送られた（shared_posted_guard に PENDING が残る）。11/26指示の「はっきりした導線は1日3本まで」と食い違い。修正: auto_post.py に `_is_clear_present_cta`（本文の『公式LINEで『順番表のキーワード』と送ると』）を追加し導線として数える。見送りで残ったPENDINGは台帳を触らない。検査: verify C26(`hero_posted`)・test_masa_line_cta.py。

- 2026-12-06追記: HPB予約案内・頭痛タイプ診断が1日2本出ていた（12/02〜12/04 truth 診断2本、12/05 nagaoka HPB2本・診断2本。予備位置の原稿まで投稿）。原因=当日重複の判定が「同じ1文目」だけで、別の原稿は通った。`auto_post._guide_done_today` で truth/nagaoka は種類ごとに1日1本にし（2026-11-25/26の本人指示「案内は各1日1本」）、台帳に is_hpb を記録。検査=test_guide_daily.py。

- 2026-12-15追記: C19 `exec:post_interval:masa`（165分）・C41 `alive_stall:masa` がWARN、C26 `hero_posted` が3アカともWARN（12/14のヒーロー計7本が未投稿）。原因=12/14 13:20〜15:10ごろThreads APIが一時エラー(code=1/2)を返し続けた（Actions run 49204660340）。投稿前に書くPENDINGが残るため、失敗した原稿は7日間の重複ガードで再投稿されない（二重投稿防止の仕様。APIエラーでも公開される場合があるためガードは変えない）。外部要因で15:17以降は投稿再開。対処=C26の表示に「重複ガード記録済み」の本数を追加、C11 `exec:watchdog` はstateコミットが無くてもhealth_check.ymlの直近成功でPASSにした（誤WARN）。

- 2026-12-24追記: ①店舗(@truth_nagaoka)の地元の話題（1日5本）が12/6以降ほぼ0本（12/10の1本だけ）。原因=12月に使える原稿42本のうち41本を投稿済みで、auto_post は投稿済みの原稿を二度と出さないのに、generate_remix は「8日あければ再使用可」としてキューに入れていた。verify `nagaoka_store_local` はキューだけを見てPASSにしていた。修正: 使用済みの判定を全期間の投稿台帳に変更（12/04のtruth側と同じ）、新しい原稿91本を追加、検査 `nagaoka_store_local_posted`（昨日の実投稿）と `nagaoka_store_local_stock`（未投稿の残り。7日分を切ったらFAIL）を新設。検査: 左記・test_nagaoka_store_local.py。②ダイエットThreadsの短文が479本中4本。原因=APIで取れるのはツリーの1つ目（40字以内）だけで、`classify_format` が全部を短文と数え「同じ形3連続禁止」で短文の重みが毎回0になっていた。修正: 形をログの fmt で判定し、割合は半々に固定。検査: test_diet_threads.py。
- 2026-12-24追記(2): 院長(@truth_body_salon)の長岡市の投稿も原稿切れ（未投稿は周辺の市の40本だけ・test_nagaoka_local.py が10本中4本でNG）。修正: 地域ネタ110本・院長型28本を追加、呼びかけ型に「目の疲れ」を追加（周辺の市80本・長岡市20本）。検査 `nagaoka_local_stock:truth`（種類ごとの未投稿の残り。7日分を切ったらFAIL）を新設。検査: 左記・test_nagaoka_local.py。
