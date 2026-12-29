"""Opt-in IIT Whisper wake listener; bounded in-memory VAD clips, no transcript logs.

The server hears VAD-selected speech BEFORE a wake name can be verified.
Only deploy with explicit permission for the room. Keep local listener.py
as the alternate privacy-preserving wake mode.
"""
import argparse
import audioop
from collections import deque
import io
import logging
import os
import re
import selectors
import subprocess
import time
import wave

from gateway_client import Gateway, acknowledgement_tone, command_key, play_hdmi, private_value
from listener import answer_question
import fast_commands
import media_controls
import requests
from speech_endpoint import WebRtcDetector, FRAME_BYTES, RATE

LOG = logging.getLogger("telerepka-whisper")
WAKE = re.compile(r"\s*теле\s*репка[\s,.!?;:—-]*", re.I)
MAX_FRAMES = 350

def is_wake(text):
    """Only the isolated wake name enables the question stage."""
    return isinstance(text,str) and WAKE.fullmatch(text) is not None

def eligible_wake(frames, voiced, capped):
    # Reject long speech and very brief noises before contacting Whisper.
    return bool(frames) and not capped and 23 <= voiced <= 150 and len(frames) <= 225


class Segment:
    def __init__(self, threshold=480, silence_ms=700):
        self.threshold = threshold
        self.quiet_limit = (silence_ms + 19) // 20
        self.reset()

    def reset(self):
        self.pre = deque(maxlen=18)
        self.recent = deque(maxlen=6)
        self.frames = []
        self.speech = self.quiet = 0

    def feed(self, frame, voiced):
        voiced = bool(voiced and audioop.rms(frame, 2) >= self.threshold)
        if not self.frames:
            self.pre.append(frame)
            self.recent.append(voiced)
            if len(self.recent) == 6 and sum(self.recent) >= 4:
                self.frames = list(self.pre)
                self.speech = sum(self.recent)
            return None
        self.frames.append(frame)
        self.speech += int(voiced)
        self.quiet = 0 if voiced else self.quiet + 1
        if self.quiet >= self.quiet_limit:
            if self.speech >= 14:
                return self.frames, self.speech, False
            self.reset()
        elif len(self.frames) >= MAX_FRAMES:
            return self.frames, self.speech, True
        return None

def capture(device, seconds, threshold=480):
    detector = WebRtcDetector(2)
    segment = Segment(threshold)
    pending = bytearray()
    p = None
    sel = selectors.DefaultSelector()
    deadline = time.monotonic() + seconds
    try:
        p = subprocess.Popen(
            ["parec", "--device="+device, "--raw", "--format=s16le", "--rate=16000",
             "--channels=1", "--latency-msec=100"], stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL)
        sel.register(p.stdout, selectors.EVENT_READ)
        while time.monotonic() < deadline:
            if not sel.select(min(.20, max(0, deadline-time.monotonic()))):
                continue
            chunk = os.read(p.stdout.fileno(), 3200)
            if not chunk:
                raise RuntimeError("Audio source closed")
            pending.extend(chunk)
            while len(pending) >= FRAME_BYTES:
                x = bytes(pending[:FRAME_BYTES])
                del pending[:FRAME_BYTES]
                result = segment.feed(x, detector.is_speech(x))
                if result is not None:
                    return result
        return [], 0, False
    finally:
        detector.close()
        sel.close()
        if p is not None:
            p.terminate()
            try:
                p.wait(2)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()

def make_wav(frames):
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(b"".join(frames))
    return b.getvalue()

def decode(client, frames, capped, *, wake=False):
    if not frames or capped:
        return None
    try:
        return client.transcribe(make_wav(frames), wake=wake)
    except ValueError:
        return None

def run(device, sink, wake_window, question_window, wake_threshold, question_threshold):
    client = Gateway()
    LOG.info("LISTENING_WHISPER_WAKE")
    while True:
        try:
            frames, voiced, capped = capture(device, wake_window, wake_threshold)
            if not eligible_wake(frames, voiced, capped):
                del frames
                continue
            text = decode(client, frames, capped, wake=True)
            del frames
            activated = is_wake(text)
            del text
            if not activated:
                # Ordinary speech ignored, no text or PCM written.
                time.sleep(.5)
                continue
            LOG.info("WAKE_DETECTED")
            play_hdmi(acknowledgement_tone(), sink)
            frames, _, capped = capture(device, question_window, question_threshold)
            question = decode(client, frames, capped)
            del frames
            if not question or is_wake(question):
                LOG.info("QUESTION_NOT_RECOGNIZED")
                continue
            key = command_key(question)
            if key in fast_commands.COMMANDS:
                fast_commands.navigate(fast_commands.COMMANDS[key])
                play_hdmi(acknowledgement_tone("success"), sink)
                LOG.info("LOCAL_COMMAND_OK %s", fast_commands.COMMANDS[key])
            elif key in media_controls.COMMANDS:
                action = media_controls.COMMANDS[key]
                try:
                    media_controls.execute(action)
                    play_hdmi(acknowledgement_tone("success"), sink)
                    LOG.info("MEDIA_COMMAND_OK %s", action)
                except (RuntimeError, ValueError, OSError, subprocess.SubprocessError, requests.RequestException):
                    play_hdmi(acknowledgement_tone("error"), sink)
                    LOG.info("MEDIA_COMMAND_UNAVAILABLE %s", action)
            else:
                answer = answer_question(client, question)
                speech = client.speech(answer, private_value("voice-id"))
                play_hdmi(speech, sink)
                del answer, speech
                LOG.info("VOICE_CYCLE_OK")
            del question
            time.sleep(.8)
        except Exception as e:
            LOG.warning("WHISPER_CYCLE_FAILED %s", type(e).__name__)
            # Do not keep microphone open during network failures or playback.
            time.sleep(3)

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--device", required=True)
    p.add_argument("--sink", default="alsa_output.platform-sound_hdmi.stereo-fallback")
    p.add_argument("--wake-window", type=int, default=30)
    p.add_argument("--question-window", type=int, default=16)
    p.add_argument("--wake-threshold", type=int, default=480)
    p.add_argument("--question-threshold", type=int, default=400)
    a = p.parse_args()
    if a.device.endswith(".monitor") or not 1 <= a.wake_window <= 60 or not 1 <= a.question_window <= 30 or not (1 <= a.wake_threshold <= 32767 and 1 <= a.question_threshold <= 32767):
        p.error("Invalid microphone or capture configuration")
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    run(a.device, a.sink, a.wake_window, a.question_window, a.wake_threshold, a.question_threshold)
if __name__ == "__main__":
    main()
