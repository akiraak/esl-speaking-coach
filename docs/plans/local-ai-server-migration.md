# STT / TTS / 文章生成を local-ai-server へ移す

2027-01-01 作成。実装プラン（Phase 0 は調査）。

## 目的・背景

いまは 7 つの課金経路すべてがクラウド API（OpenAI STT / Gemini TTS / Claude）を直に叩いている。
家の GPU マシンで動かしている **local-ai-server**（別リポジトリ・非公開）が STT・TTS・文章の LLM を
HTTP で出しているので、アプリの AI 呼び出しをそちらへ移す。

| # | 経路 | いま | 移行先（local-ai-server の口） |
| --- | --- | --- | --- |
| 1 | 音声認識 (STT) | OpenAI `gpt-live-transcribe` | 音声マシンの流し込み文字起こし（WebSocket）。モデルは Cohere Transcribe 2 |
| 2 | 会話ターン | `claude-sonnet-5`（SSE） | LLM マシンの OpenAI 互換 chat completions（SSE） |
| 3 | 読み上げ (TTS) | Gemini 3.1 Flash TTS | 音声マシンの読み上げ（文ごとに WAV）。モデルは Irodori-TTS（既定）か Qwen3-TTS |
| 4〜7 | トピック生成 / フィードバック / 記憶更新 / 翻訳 | Claude（structured outputs） | 同じ chat completions + `response_format` の JSON schema |

単語帳（esl.chobi.me）はサーバ側の別プロジェクトなので対象外。

### このリポジトリは public、local-ai-server は private

- **ホスト名・IP・鍵・ネットワーク構成はこのリポジトリに書かない**（コード・文書・コミットとも）。
  接続先 URL は設定（UserDefaults）、鍵は Keychain、開発時は `.secrets/`（git 管理外）から流し込む
- 口の細かい仕様（頼み方・返りの形・既定値）は local-ai-server 側のコードの頭の説明が正
  （`server.py` / `localai/voicehttp.py` / `localai/listen.py`）。このプランには要点だけ書き、写さない
- 下の数字は local-ai-server 側の結果文書から引いた要点。実装前に自分の経路で測り直す

## 調べて分かった前提（2027-01-01）

**構成**

- マシンが 2 台に分かれている。**STT と TTS は音声マシン、文章の LLM は LLM マシン**。
  接続先 URL と鍵（Bearer）はそれぞれ別に持つ必要がある
- 待ち受けは家の LAN 内の **平文 HTTP / ws**。インターネットには出していない
  → **家の Wi-Fi の外では使えない**。クラウド経路は消さずに残す（このプロジェクトの従来どおり）
- LLM マシンの口は、今日この開発機から LAN 経由では届かなかった（音声マシンは届いた）。
  iPhone から届くかは未確認 → **Phase 0 で確認。届かなければ local-ai-server 側の対応が要る**
- 音声マシンはゲーム中などにモデルを降ろして 503 を返すことがある（読み上げは断られ、
  流し込みの文字起こしは続く）。GPU はほかのアプリと分け合っていて、頼みは順番待ちになる

**LLM**

- 既定モデル（Glimmer）は**考えるのを切れず、最初の文字まで中央 8 秒台**。会話ターンには使えない
- **Gemma 4 26B**（`model: "gemma4"`。考えない設定）は最初の文字まで 0.2 秒・約 58 tok/s。
  会話ターンはこちら一択。文脈は 32,768 トークン
- 載せるモデルは 1 度に 1 つ・答えるのも 1 度に 1 つ。モデルが違えば載せ替えに約 5 秒。
  → **全経路で `gemma4` を明示して揃える**（経路ごとにモデルを変えると毎回載せ替えになる）。
  ほかの利用者が既定モデルを使っていると、こちらの 1 発目に載せ替えが乗る
- JSON schema で出力を縛る `response_format` は使える（local-ai-server 側で実績あり）

**STT**

- 流し込みの口は **16 kHz mono PCM16 のバイナリを送り、サーバ側 VAD（無音 600ms）で区切って
  `partial` / `segment` を返す**形。**明示の commit が無い**（「音が来なくなって N 秒」で区切る
  `idle-flush` はある。既定 1.5 秒・クエリで変更可）
- 録音まるごとを送る口（1 発話 0.15 秒ほど）もあるが、途中経過（partial）が出ない
- Cohere Transcribe 2 は言いよどみ（um 等）を取って書く。言語は `lang=en` で固定できる

**TTS**

- 文ごとに頼むと 24 kHz の WAV が返る（短い文 1 つ 0.1 秒ほど）。アプリの再生系は 24 kHz PCM16 前提なのでそのまま合う
- **声が日本語の手本 1 種類しか無い**（朗読向けの派生を含めて 2 つ。どちらも同じ手本）。
  Chobi / Naruko の 2 キャラを聞き分けられない
- 既定の Irodori-TTS は**日本語のモデル**（英語も読める、という位置づけ）。
  英語学習の聞き取り教材として発音・抑揚が足りるかは**耳で確かめる必要がある**
- 英語が本職の Qwen3-TTS も載せられるが、**サーバ全体でどちらか 1 つ**。切り替えるとほかのアプリの声も変わる

## 対応方針

**既存の差し替え境界に「local-ai-server」を 1 つ足す。クラウド経路は消さない。**
全経路を管理画面から選べる状態にして実機で比べ、最後に既定（`STTModel.default` /
`TTSProvider.default` / `ClaudeRoute.defaultModel`）を切り替えるかを決める。

### Phase 0: 前提の確認と決定（コードを書く前）

curl とスクリプトだけで済ませる。ここで止まる項目が出たら以降の設計が変わる。

1. **到達性**: 家の Wi-Fi の iPhone から音声マシン・LLM マシンの口へ届くか。
   届かないなら local-ai-server 側で通す（作者判断。あちらの決まりで、待ち受けを広げるときは都度確認）
2. **英語の読み上げの質**: 会話の実例文（Chobi / Naruko の台詞 10 本ほど）を Irodori と Qwen3-TTS で作り、
   いまの Gemini と聞き比べる。音は `.gitignore` 済みの作業場所へ（実会話を含めない合成文で）
3. **2 キャラの声**: 英語の手本の声を 2 つ用意して local-ai-server の声の一覧へ足す（あちら側の作業）
4. **LLM の質**: `tools/model-eval/` の合成 fixture で `gemma4` を回す（会話 / 単語 / クイズの台本形式・
   `[end]`・CJK 混入・発話数、フィードバック、記憶ノートの行数予算）。sonnet-5 とのブラインド比較まで
5. **レイテンシの当たり**: LLM の最初の文字まで、STT の partial / 確定まで、TTS の 1 文を LAN 内で測る

### Phase 1: 共通基盤（接続設定）

- `LocalAIServerSettings`: 音声用・LLM 用のベース URL（UserDefaults）と鍵（Keychain に 2 アカウント追加）
- `.secrets/` に 4 ファイル（URL 2 つ・鍵 2 つ）→ `-seed-*` 起動引数で流し込む（`run-*.sh` / `DebugLaunchArguments`）。
  **URL も `.secrets/` 経由にしてソースへ書かない**
- **ATS の例外**: 平文 HTTP / ws を通す設定と、ローカルネットワーク利用の説明文が要る。
  `project.yml` は `INFOPLIST_KEY_*` だけでは辞書を書けないので、Info.plist の持ち方を変える。
  ローカル向けの緩和（`NSAllowsLocalNetworking`）で実際のホスト名が通るかは**未確認**。
  通らなければドメイン例外になるが、その場合ホスト名が plist（= リポジトリ）に載るので、持ち方を先に決める
- 管理画面「モデル」に接続欄（URL・鍵の有無・疎通確認ボタン = `/health` と状態取得）
- `AIUsageEvent.Provider` に `.localAI`、`AIPricing` は $0（回数・秒数・トークンは記録する）

### Phase 2: TTS（いちばん小さい。`SentenceTTSClient` の実装を 1 つ足す）

- `LocalAITTSClient`: 1 文を読み上げの口へ POST（`lang: "en"`）→ WAV ヘッダを**解析して**外し、
  PCM を 1 チャンクで流す。サンプルレートが 24 kHz でなければエラーにする（黙って早回しにしない）
- `TTSProvider.localAI` を追加。キャラ → 声の名前は Qwen と同じく **写像表**で持ち、
  `ChatCharacter.speechStyle` は触らない。スタイル前置文は送らない（話し方はサーバ側の声の定義が持つ）
- 頭の無音の扱い（1 文目だけ切る / 2 文目以降は間として残す）は実聴で決める
- 503（モデルを降ろしている）を「読み上げ失敗」と区別して表示する

### Phase 3: 文章生成（OpenAI 互換クライアント + 5 経路）

いまは 5 つのクライアントが Anthropic の URL・ヘッダ・ボディ・SSE を各自で持っている。

- **送受信を 1 段くくり出す**: プロバイダ非依存のリクエスト（system / messages / max_tokens / JSON schema / stream）
  → エンコーダ 2 種（Anthropic Messages / OpenAI chat completions）と SSE パーサ 2 種。
  イベントは既存の `ClaudeStreamEvent`（textDelta / stopped / usage）へ揃える
- 対応表

  | Claude | OpenAI 互換（llama-server） |
  | --- | --- |
  | `system`（+ `cache_control`） | `messages[0]` の `role: system`（キャッシュ指定は無い。送らない） |
  | `output_config.effort` | 送らない |
  | `output_config.format` | `response_format: {type: json_schema, ...}` |
  | `content_block_delta.text_delta` | `choices[0].delta.content`（`reasoning_content` は読まない） |
  | `stop_reason` | `finish_reason`（`length` = 途中切れ。refusal は無い） |
  | `usage`（message_start / delta） | `stream_options.include_usage` の最終チャンク |

- モデル選択: `ClaudeModel` にローカルの選択肢を足すか、型を一般化するかは実装時に決める
  （足すだけだと名前が嘘になる。`supportsEffort` / `cacheMinimumPromptTokens` / `turnMaxTokens` の
  3 つがモデル依存の判定点）
- **順番待ちに注意**: 答えるのは 1 度に 1 つ。会話中の翻訳や、前セッションの記憶更新が走っていると
  会話ターンが待たされる。翻訳だけクラウドに残す選択肢を残す（経路ごとに選べる形を保つ）
- セッション開始時に軽い 1 発を投げてモデルを載せておく（載せ替え 5 秒を最初のターンに乗せない）
- 3a: 会話ターン（ストリーミング）→ 3b: structured outputs の 4 経路、の順

### Phase 4: STT（`StreamingSpeechTranscriber` の実装を 1 つ足す）

- `LocalAITranscriptionStream`: ws で接続、マイクは 16 kHz（Qwen ASR 経路のダウンサンプルを流用）、
  `partial` → delta（累積テキスト）、`segment` → completed へ写像
- **いちばんの設計点は「手動 commit」との噛み合わせ**。いまの live 経路はクライアント VAD が
  区切りを決め 1 commit = 1 確定だが、この口はサーバ VAD が区切りを決める（区切りの数が合わない・
  短い声は捨てられる）。案は 3 つ。Phase 0-5 の測りで決める
  - **A. 送信ゲートのまま流し、commit は「送るのを止める」+ `idle-flush` を短く**（サーバ変更なし。
    ネットワークの揺れで発話が途中で割れうる。割れても「ターン全文」で繋ぐ既存の作りには合う）
  - **B. local-ai-server に「ここで区切れ」の合図を足してもらう**（いちばん素直。あちらの口の追加は作者判断）
  - **C. 途中経過だけ流し込みの口から取り、確定は録音まるごとの口へ POST**（1 commit = 1 応答で確実。
    GPU の仕事は二重）
- 途中で窓を閉じたときの破棄（`clearClientBuffer`）は対応する口が無い → 返ってきた区切りを
  クライアント側で捨てる形にする
- 割り込みの遅延確定は partial の速さに依存する（いまは初回 delta 中央値 0.90 秒）。
  partial の間隔はクエリで縮められるので、実測して合わせる
- 言いよどみが落ちるので `BackchannelFilter` / `startsSentence` の効き方が変わる。
  プロンプトエコーの判定（OpenAI 固有）はこの経路では掛けない
- `STTModel.localAI` を追加。`keychainAccount` と「クライアント VAD か」の派生を持たせる

### Phase 5: 実機総合確認 → 既定の切替 → ドキュメント

- 家の Wi-Fi で 1 セッション通す（会話 / 単語 / クイズ、割り込み、フィードバック、記憶更新、翻訳）
- クラウド構成とレイテンシを並べる（発話終端 → 最初の音、割り込み確定まで）
- **既定を切り替えるかは作者判断**（下の未決 1）。切り替えるなら既定の 3 箇所だけを変える
- `AGENTS.md`（技術スタック表・音声レイヤの方針・Claude API 規約の適用範囲・セキュリティ）、
  `docs/specs/ai-cost-map.md` を更新

## 未決事項（作者に決めてもらうこと）

1. **既定をローカルにするか**。ローカルは家の中でしか動かない。案: (a) 既定はクラウドのまま、管理画面で
   「全部ローカル / 全部クラウド」を 1 タップで切替 (b) 既定をローカルにし、届かなければ起動時に案内
   (c) 届かなければ自動でクラウドへ落とす。**おすすめは (a) から始めて、安定したら (b)**。
   (c) は「黙って課金が発生する」ので勧めない
2. **TTS のモデル**。Irodori の英語で足りるか、Qwen3-TTS にするか（サーバ全体の切替でほかのアプリに響く）。
   Phase 0-2 の聞き比べで決める
3. **会話相手が Claude でなくなる**。2026-07-25 に「会話相手を Claude に保てること」を決め手に
   いまの構成を選んでいる。Gemma 4 の会話の質が足りなければ、**音声（STT / TTS）だけローカル・
   会話は Claude** の折衷もある（経路ごとに選べる形にするので、どちらにも倒せる）
4. **local-ai-server 側に頼む作業**: LLM マシンへの到達、英語の手本の声 2 つ、（案 B なら）区切りの合図
5. **public リポジトリに local-ai-server の口の形が載ること**（クライアントコードを書く以上は避けられない）。
   気になるなら、クライアント実装を別の非公開パッケージへ出す手もある

## 影響範囲

- 追加: `Voice/CloudPipeline/` に TTS・STT クライアント各 1、`Claude/` に送受信の共通層と OpenAI 互換の
  エンコーダ / パーサ、`Settings/` に接続設定
- 変更: `STTModel` / `TTSProvider` / `ClaudeModel`・`ClaudeRoute`、5 つの Claude クライアント（送受信の差し替え）、
  `TurnBasedVoiceSession`（STT の生成分岐）、`ChatRoomStore`（鍵の読み出し・構成の組み立て）、
  `ModelSettingsStore` / `ModelSettingsView`、`AIUsage` / `AIPricing`、`KeychainStore`、
  `DebugLaunchArguments`、`project.yml`（Info.plist）、`run-*.sh`
- 変えない: `VoiceSession` 境界より上（UI・会話ロジック）、`ChatCharacter`、クラウド経路の挙動、保存データの形
- セキュリティの前提が変わる: 音声と会話本文が**家の LAN を平文で**流れる（鍵も LAN 内では見えうる）

## テスト方針

- **単体テスト**（既存の `CloudPipelineProtocolTests` / `ClaudeMessagesClientTests` と同じ流儀）:
  OpenAI 互換のリクエストボディ・SSE パース（`reasoning_content` を読まない / `finish_reason` / usage /
  割れた行）、流し込み文字起こしのイベント写像、WAV ヘッダ解析（24 kHz 以外を弾く）、
  モデル選択の保存と既定への追従、$0 の料金計算
- **既存テストが通ること**（クラウド経路のボディが 1 バイトも変わらないことを、共通層へくくり出す前後で比べる）
- **ビルド**: `xcodebuild` は Mac で。このプランを書いた環境は Linux（WSL2）でビルドできないので、
  実装は Mac のセッションで行う
- **実機でしか分からないこと**: ATS とローカルネットワーク許可、レイテンシ、エコー・割り込みの効き、
  読み上げの聞こえ。未確認のまま完了にしない
- **LLM の質**: `tools/model-eval/` の機械チェック + ブラインド比較（Phase 0-4）
