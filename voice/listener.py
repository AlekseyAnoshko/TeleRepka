#!/usr/bin/env python3
"""Local keyword listener. Only the bounded question after the audible cue reaches IIT."""
import argparse
import logging
import time
from vosk import Model, SetLogLevel

import wake_probe
import fast_commands
from gateway_client import (
    Gateway, acknowledgement_tone, capture_wav, command_key,
    local_action, play_hdmi, private_value,
)

LOG = logging.getLogger("telerepka-voice")
NAVIGATION = {"открой совещания", "открой протоколы совещаний",
              "вернись на главный экран", "на главный экран"}
PROTOCOL = {"выгрузить протокол", "выгрузи протокол"}


def answer_question(client, text):
    command = command_key(text)
    if command in PROTOCOL:
        # A wake word is not proof of a user's identity. Keep mail disabled
        # in always-on mode until speaker authorization and SMTP are ready.
        return "Выдача протокола пока требует подтверждения пользователя."
    if command in fast_commands.COMMANDS:
        return fast_commands.navigate(fast_commands.COMMANDS[command])
    return client.answer(text)


def run(device, sink, seconds):
    SetLogLevel(-1)
    model = Model(str(wake_probe.DEFAULT_MODEL))
    if any(model.vosk_model_find_word(w) < 0 for w in wake_probe.WAKE):
        raise RuntimeError("Wake phrase missing from Vosk vocabulary")
    client = Gateway()
    LOG.info("LISTENING_LOCAL_WAKE")
    while True:
        try:
            hit, _ = fast_commands.listen(device, model, 15, wake=True)
            if not hit:
                continue
        except (OSError, RuntimeError) as e:
            LOG.warning("MIC_UNAVAILABLE %s; retrying", type(e).__name__)
            time.sleep(5)
            continue
        LOG.info("WAKE_DETECTED")
        try:
            # The wake reader has closed before playing the cue and cannot
            # hear the reply. Never retain PCM or transcripts on disk.
            if hit != "wake":
                fast_commands.navigate(hit)
                LOG.info("LOCAL_COMMAND_OK %s",hit)
                play_hdmi(acknowledgement_tone("success"), sink)
                continue
            play_hdmi(acknowledgement_tone(), sink)
            time.sleep(0.05)
            command, raw = fast_commands.listen(device, model, seconds, wake=False)
            if command:
                fast_commands.navigate(command)
                LOG.info("LOCAL_COMMAND_OK %s",command)
                play_hdmi(acknowledgement_tone("success"), sink)
                continue
            from gateway_client import check_wav
            LOG.info("QUESTION_CAPTURED %.2fs", check_wav(raw))
            question = client.transcribe(raw)
            del raw
            LOG.info("QUESTION_TRANSCRIBED")
            answer = answer_question(client, question)
            del question
            speech = client.speech(answer, private_value("voice-id"))
            play_hdmi(speech, sink)
            del speech, answer
            LOG.info("VOICE_CYCLE_OK")
        except Exception as e:
            # Do not log questions, responses, tokens or exception bodies.
            LOG.warning("VOICE_CYCLE_FAILED %s", type(e).__name__)
            try:
                play_hdmi(acknowledgement_tone("error"), sink)
            except Exception:
                pass
        finally:
            time.sleep(0.8)
            LOG.info("LISTENING_LOCAL_WAKE")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--device", required=True, help="Explicit USB microphone PulseAudio source")
    p.add_argument("--sink", default="alsa_output.platform-sound_hdmi.stereo-fallback")
    p.add_argument("--seconds", type=int, choices=range(3, 16), default=7)
    a = p.parse_args()
    if a.device.endswith(".monitor"):
        p.error("Monitor sources are not microphones")
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    run(a.device, a.sink, a.seconds)
