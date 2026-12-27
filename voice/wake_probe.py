#!/usr/bin/env python3
"""Offline, non-persistent Telerepka wake-word probe. File or explicit mic."""
import argparse
import json
import os
import pathlib
import resource
import subprocess
import time
import wave
from vosk import Model, KaldiRecognizer, SetLogLevel

DEFAULT_MODEL = pathlib.Path(os.environ.get("XDG_DATA_HOME", pathlib.Path.home()/".local/share"))/"telerepka-voice-lab"/"vosk-model-small-ru-0.22"
WAKE = ("теле", "репка")
RATE = 16000
FRAME = 1600

def new_recognizer(model):
    rec = KaldiRecognizer(model, RATE, json.dumps(["теле репка", "теле", "репка", "телевизор", "телеграм", "[unk]"], ensure_ascii=False))
    rec.SetWords(True)
    return rec

def detected(result):
    obj = json.loads(result)
    tokens = obj.get("text", "").split()
    if tuple(tokens[:2]) != WAKE:
        return False
    words = obj.get("result", [])
    if len(words) < 2:
        return False
    if any(w.get("conf", 0) < 0.85 for w in words[:2]):
        return False
    return 0 <= words[1]["start"] - words[0]["end"] <= 0.2

def read_wav(path, rec):
    hits = []
    with wave.open(str(path), "rb") as wav:
        if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) != (1, 2, RATE):
            raise ValueError("Expected PCM 16 kHz, mono, signed 16-bit")
        while chunk := wav.readframes(FRAME):
            if rec.AcceptWaveform(chunk):
                hits.append(detected(rec.Result()))
    hits.append(detected(rec.FinalResult()))
    return any(hits)

def read_mic(device, seconds, rec):
    # No audio or recognized speech is written to disk, log or network.
    import selectors
    proc = subprocess.Popen(
        ["parec", "--device="+device, "--raw", "--format=s16le",
         "--rate=16000", "--channels=1", "--latency-msec=100"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )
    sel = selectors.DefaultSelector()
    sel.register(proc.stdout, selectors.EVENT_READ)
    deadline = time.monotonic() + seconds
    try:
        while time.monotonic() < deadline:
            if not sel.select(timeout=min(0.25, max(0,deadline-time.monotonic()))):
                continue
            data = proc.stdout.read1(FRAME * 2)
            if not data:
                raise RuntimeError("Audio source closed")
            if rec.AcceptWaveform(data) and detected(rec.Result()):
                return True
        return detected(rec.FinalResult())
    finally:
        sel.close()
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="*", type=pathlib.Path)
    parser.add_argument("--model", type=pathlib.Path, default=DEFAULT_MODEL)
    parser.add_argument("--mic", action="store_true", help="Explicitly enable short local microphone test.")
    parser.add_argument("--seconds", type=int, choices=range(1,31), default=15)
    parser.add_argument("--device", default="@DEFAULT_SOURCE@")
    args = parser.parse_args()
    if bool(args.files) == args.mic:
        parser.error("Choose WAV file(s) or explicit --mic")
    SetLogLevel(-1)
    model = Model(str(args.model))
    if any(model.vosk_model_find_word(w) < 0 for w in WAKE):
        raise SystemExit("Wake phrase missing from vocabulary")
    if args.mic:
        print("LOCAL_MIC_TEST", flush=True)
        print("WAKE" if read_mic(args.device, args.seconds, new_recognizer(model)) else "NO_WAKE")
    else:
        for path in args.files:
            start = time.monotonic()
            hit = read_wav(path, new_recognizer(model))
            print(path.name, "WAKE" if hit else "NO_WAKE", "decode_seconds", round(time.monotonic()-start,2))
    print("peak_rss_mib", round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024,1))
if __name__ == "__main__":
    main()
