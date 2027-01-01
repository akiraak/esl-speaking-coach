#!/usr/bin/env python3
"""local-ai-server の読み上げで、会話の例文を音にして、かかった時間を測る（docs/plans/local-ai-server-migration.md Phase 0）。

宛先と鍵は環境変数からだけ読む（このリポジトリは public なのでホスト名を書かない）:
    LOCAL_AI_VOICE_URL    音声マシンの窓口（例: http://<host>:<port>）
    LOCAL_AI_VOICE_TOKEN  窓口の鍵

    python3 tts_samples.py <出力フォルダ> [--voice 名前]

例文は合成（実会話ではない）。アプリと同じく 1 文ずつ頼む（`lang: "en"`、1 文目だけ `trim_head`）。
"""
import argparse, io, json, os, statistics, sys, time, urllib.request, wave
from pathlib import Path

# 2 キャラ台本の典型（Chobi = 進行役 / Naruko = 仲間の生徒）。1 要素 = アプリが TTS に渡す 1 文。
LINES = [
    ("chobi", "Hi there! It's so good to see you again."),
    ("chobi", "Last time you told me about your weekend cooking disaster."),
    ("naruko", "Oh no, I forgot the rice too, just last week!"),
    ("chobi", "So, what did you end up eating that night?"),
    ("naruko", "Wait, really? You make an omelette every single morning?"),
    ("chobi", "That sounds like a lovely routine with your son."),
    ("chobi", "The phrasal verb for today is \"put off\", which means to delay something."),
    ("naruko", "I always put off doing my homework until Sunday night."),
    ("chobi", "If your company allowed remote work forever, where would you live?"),
    ("naruko", "Hmm, I think I'd move somewhere near the ocean, maybe Okinawa."),
    ("chobi", "Thanks for chatting today. See you next time!"),
    ("naruko", "Bye! Good luck with your presentation on Thursday."),
]


def speak(base, token, text, voice, trim_head):
    body = {"text": text, "lang": "en", "trim_head": trim_head}
    if voice:
        body["voice"] = voice
    req = urllib.request.Request(base + "/api/speak", data=json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    t0 = time.monotonic()
    with urllib.request.urlopen(req, timeout=120) as res:
        first = time.monotonic() - t0  # ヘッダが返るまで（音はまるごと 1 つで返る）
        data = res.read()
        headers = dict(res.headers)
    return data, first, time.monotonic() - t0, headers


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--voice", default=None)
    args = ap.parse_args()
    base, token = os.environ["LOCAL_AI_VOICE_URL"].rstrip("/"), os.environ["LOCAL_AI_VOICE_TOKEN"]
    out = Path(args.out); out.mkdir(parents=True, exist_ok=True)
    rows = []
    for n, (who, text) in enumerate(LINES, 1):
        # 窓口は同じ頼みの音をしばらく取っておく（X-Prepared: 1）。取ってあった音の時間は、作る速さではないので分けて数える
        data, first, total, headers = speak(base, token, text, args.voice, trim_head=(n == 1))
        (out / f"{n:02d}-{who}.wav").write_bytes(data)
        with wave.open(io.BytesIO(data)) as w:
            rate, ch, width, seconds = w.getframerate(), w.getnchannels(), w.getsampwidth(), w.getnframes() / w.getframerate()
        extra = {k: v for k, v in headers.items() if k.lower().startswith("x-")}
        cached = extra.get("X-Prepared") == "1"
        row = {"n": n, "who": who, "text": text, "chars": len(text), "rate": rate, "channels": ch, "bits": width * 8,
               "audio_seconds": round(seconds, 2), "total_ms": round(total * 1000), "cached": cached, "headers": extra}
        rows.append(row)
        print(f"{n:02d} {who:6s} {row['total_ms']:5d} ms{'(取ってあった)' if cached else ''}  音 {seconds:5.2f} 秒  {rate} Hz/{ch}ch/{width*8}bit  {text}")
    (out / "tts.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1))
    ms = [r["total_ms"] for r in rows if not r["cached"]] or [0]
    words = sum(len(r["text"].split()) for r in rows); secs = sum(r["audio_seconds"] for r in rows)
    print(f"\n1 文を返すまで: 中央 {statistics.median(ms):.0f} ms / 最大 {max(ms)} ms。話す速さ {words / secs:.2f} words/sec")


if __name__ == "__main__":
    main()
