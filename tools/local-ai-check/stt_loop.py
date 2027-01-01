#!/usr/bin/env python3
"""local-ai-server の流し込み文字起こしに、読み上げで作った英語の音を実時間で流し、途中経過と確定までの時間を測る
（docs/plans/local-ai-server-migration.md Phase 0。STT の「手動 commit」との噛み合わせ = 案 A / C の当たりを付ける）。

宛先と鍵は環境変数からだけ読む: LOCAL_AI_VOICE_URL（http://<host>:<port>）/ LOCAL_AI_VOICE_TOKEN

    python3 stt_loop.py <tts_samples.py の出力フォルダ> [--tail 0.8] [--idle-flush 0.3] [--partial-every 0.5]

アプリの live 経路をまねる: 発話のあいだだけ音を送り、発話のあと `--tail` 秒の無音まで送って（クライアント VAD の
発話終端 = 無音 800ms）、そこで送るのを止める（= commit）。1 本のつなぎで、発話を間を空けて順に流す。

注意: 読み上げの音はマイクの声よりきれいなので、**認識の正しさは甘く出る**。ここで見るのは時間と区切られ方。
要るもの: ffmpeg、Python の websockets。
"""
import argparse, asyncio, json, os, re, statistics, subprocess, sys, time, urllib.request
from pathlib import Path

import websockets

RATE = 16000
CHUNK = 0.1  # 送る 1 回の長さ（秒）


def pcm16k(path: Path) -> bytes:
    return subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"],
                          check=True, capture_output=True).stdout


def norm(text: str) -> list[str]:
    return re.sub(r"[^a-z0-9' ]", " ", text.lower().replace("’", "'")).split()


def word_errors(ref: list[str], hyp: list[str]) -> int:
    d = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        prev, d[0] = d[0], i
        for j, h in enumerate(hyp, 1):
            prev, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, prev + (r != h))
    return d[-1]


async def run(args):
    base, token = os.environ["LOCAL_AI_VOICE_URL"].rstrip("/"), os.environ["LOCAL_AI_VOICE_TOKEN"]
    folder = Path(args.samples)
    rows = json.loads((folder / "tts.json").read_text())
    query = f"lang=en&partial-every={args.partial_every}&idle-flush={args.idle_flush}"
    uri = base.replace("http://", "ws://") + "/api/listen?" + query
    events: list[tuple[float, dict]] = []
    async with websockets.connect(uri, additional_headers={"Authorization": f"Bearer {token}"}, max_size=None) as ws:
        async def reader():
            async for msg in ws:
                if isinstance(msg, str):
                    events.append((time.monotonic(), json.loads(msg)))

        task = asyncio.create_task(reader())
        t0 = time.monotonic()
        while not any(e["type"] == "ready" for _, e in events):
            await asyncio.sleep(0.02)
        print(f"ready まで {time.monotonic() - t0:.2f} 秒")
        results = []
        for row in rows:
            pcm = pcm16k(folder / f"{row['n']:02d}-{row['who']}.wav")
            speech_seconds = len(pcm) / 2 / RATE
            pcm += b"\0" * int(args.tail * RATE) * 2
            mark = len(events)
            began = time.monotonic()
            step = int(CHUNK * RATE) * 2
            for n, i in enumerate(range(0, len(pcm), step)):
                await ws.send(pcm[i:i + step])
                await asyncio.sleep(max(0.0, began + (n + 1) * CHUNK - time.monotonic()))
            commit = time.monotonic()  # ここで送るのを止める
            speech_end = began + speech_seconds
            # この発話の segment が出そろうのを待つ（最後の行から --settle 秒なにも来なければ終わり）
            deadline = commit + args.wait
            while time.monotonic() < deadline:
                await asyncio.sleep(0.05)
                mine = events[mark:]
                segs = [t for t, e in mine if e["type"] == "segment"]
                if segs and time.monotonic() - max(t for t, _ in mine) > args.settle:
                    break
            mine = events[mark:]
            partials = [(t, e) for t, e in mine if e["type"] == "partial" and e.get("text", "").strip()]
            segments = [(t, e) for t, e in mine if e["type"] == "segment"]
            text = " ".join(e["text"].strip() for _, e in segments)
            ref, hyp = norm(row["text"]), norm(text)
            results.append({
                "n": row["n"], "ref": row["text"], "text": text, "segments": len(segments), "partials": len(partials),
                "speech_seconds": round(speech_seconds, 2),
                "first_partial": round(partials[0][0] - began, 2) if partials else None,
                "final_after_speech": round(segments[-1][0] - speech_end, 2) if segments else None,
                "final_after_commit": round(segments[-1][0] - commit, 2) if segments else None,
                "errors": word_errors(ref, hyp), "words": len(ref),
                "first_partial_text": partials[0][1]["text"].strip() if partials else None,
            })
            r = results[-1]
            print(f"{r['n']:02d} 区切り {r['segments']} 途中 {r['partials']:2d}  途中の 1 つ目 {r['first_partial']} 秒  "
                  f"確定: 声の終わり +{r['final_after_speech']} 秒 / commit {r['final_after_commit']:+} 秒  "
                  f"誤り {r['errors']}/{r['words']}  {text!r}" if segments else f"{r['n']:02d} 確定が来ない（{args.wait} 秒待った）")
            await asyncio.sleep(args.gap)
        await ws.send(json.dumps({"type": "end"}))
        await asyncio.sleep(0.5)
        task.cancel()
    return results


def transcribe_once(folder: Path, rows):
    """録った音まるごとの口（案 C の確定）。1 発話ずつ POST して時間を測る。"""
    base, token = os.environ["LOCAL_AI_VOICE_URL"].rstrip("/"), os.environ["LOCAL_AI_VOICE_TOKEN"]
    out = []
    for row in rows:
        data = (folder / f"{row['n']:02d}-{row['who']}.wav").read_bytes()
        req = urllib.request.Request(base + "/api/transcribe?lang=en", data=data, headers={"Authorization": f"Bearer {token}"})
        t0 = time.monotonic()
        with urllib.request.urlopen(req, timeout=60) as res:
            body = json.loads(res.read())
        out.append({"n": row["n"], "ms": round((time.monotonic() - t0) * 1000), "model_ms": round(body["modelSeconds"] * 1000),
                    "errors": word_errors(norm(row["text"]), norm(body["text"])), "words": len(norm(row["text"])), "text": body["text"]})
    return out


def med(xs):
    xs = [x for x in xs if x is not None]
    return round(statistics.median(xs), 2) if xs else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("samples")
    ap.add_argument("--tail", type=float, default=0.8, help="発話のあとに送る無音（秒）。クライアント VAD の発話終端")
    ap.add_argument("--idle-flush", type=float, default=0.3)
    ap.add_argument("--partial-every", type=float, default=0.5)
    ap.add_argument("--gap", type=float, default=1.0, help="発話と発話のあいだ、何も送らない秒")
    ap.add_argument("--wait", type=float, default=8.0)
    ap.add_argument("--settle", type=float, default=1.0)
    ap.add_argument("--out", default=None)
    ap.add_argument("--transcribe", action="store_true", help="録った音まるごとの口も測る")
    args = ap.parse_args()
    results = asyncio.run(run(args))
    print(f"\n流し込み（tail {args.tail} / idle-flush {args.idle_flush} / partial-every {args.partial_every}）: "
          f"途中の 1 つ目 中央 {med([r['first_partial'] for r in results])} 秒、"
          f"確定 声の終わりから 中央 {med([r['final_after_speech'] for r in results])} 秒 / commit から 中央 {med([r['final_after_commit'] for r in results])} 秒"
          f"（最大 {max((r['final_after_commit'] for r in results if r['final_after_commit'] is not None), default=None)}）、"
          f"区切りが 1 つでない発話 {sum(r['segments'] != 1 for r in results)}/{len(results)}、"
          f"語の誤り {sum(r['errors'] for r in results)}/{sum(r['words'] for r in results)}")
    summary = {"options": vars(args), "listen": results}
    if args.transcribe:
        rows = json.loads((Path(args.samples) / "tts.json").read_text())
        t = transcribe_once(Path(args.samples), rows)
        summary["transcribe"] = t
        print(f"まるごとの口: 中央 {med([x['ms'] for x in t])} ms（モデル {med([x['model_ms'] for x in t])} ms）、"
              f"最大 {max(x['ms'] for x in t)} ms、語の誤り {sum(x['errors'] for x in t)}/{sum(x['words'] for x in t)}")
    if args.out:
        Path(args.out).write_text(json.dumps(summary, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
