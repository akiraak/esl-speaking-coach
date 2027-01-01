# local-ai-check — local-ai-server の読み上げ・文字起こしを外から測る道具

docs/plans/local-ai-server-migration.md の Phase 0 で使った。アプリと同じ頼み方で、時間と区切られ方を見る。

- `tts_samples.py <出力フォルダ>` — 会話の例文（合成）を 1 文ずつ読み上げさせ、WAV と時間を残す
- `stt_loop.py <上の出力フォルダ> [--transcribe]` — その音を 16 kHz にして流し込みの文字起こしへ実時間で流し、
  途中経過の 1 つ目・確定が届くとき（発話の終わり / commit から）・区切りの数・語の誤りを出す

宛先と鍵は環境変数からだけ読む（**このリポジトリは public。ホスト名・鍵を書かない**）:
`LOCAL_AI_VOICE_URL`（`http://<host>:<port>`）/ `LOCAL_AI_VOICE_TOKEN`。
出力は `work/`（git 管理外）へ。要るもの: Python 3、ffmpeg、`websockets`。

読み上げの音はマイクの声よりきれいなので、認識の正しさは甘く出る。実機のマイクでの精度は別に見る。
