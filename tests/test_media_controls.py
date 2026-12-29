import sys
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"voice"))
from gateway_client import command_key, Gateway
from whisper_listener import decode, make_wav, is_stop, play_interruptible
from unittest.mock import Mock
from fast_commands import COMMANDS
import media_controls as m

class TestCommands(unittest.TestCase):
    def test_bilingual(self):
        for text in ("Включи Yandex Music", "Яндекс музыку", "Открой Яндекс.Музыку, пожалуйста", "Переключи на Яндекс Музыку"):
            self.assertEqual(COMMANDS.get(command_key(text)),"music",text)
        self.assertEqual(COMMANDS.get(command_key("Запусти YouTube")),"youtube")
    def test_unknown_not_command(self):
        for text in ("не включай Yandex Music","не включи яндекс музыку","как включить Яндекс Музыку","don't включи Яндекс Музыку","включи Яндекс Музыку затем выключи экран","включи Яндекс Музыку 55"):
            self.assertNotIn(command_key(text),COMMANDS,text)
    def test_media_phrases(self):
        self.assertEqual(m.COMMANDS[command_key("Следующий трек")],"next")
        self.assertEqual(m.COMMANDS[command_key("Остановись")],"pause")
        self.assertEqual(m.COMMANDS[command_key("Музыку тише")],"down")
    def test_media_fail_closed(self):
        with patch.object(m,"music_is_current",return_value=False),patch.object(m,"run") as run:
            with self.assertRaises(RuntimeError):m.execute("next")
            run.assert_not_called()
    def test_next(self):
        with patch.object(m,"music_is_current",return_value=True),patch.object(m,"run",side_effect=["org.mpris.MediaPlayer2.chromium.instance1 1 chrome","b true",""]) as run:
            self.assertTrue(m.execute("next"))
            self.assertEqual(run.call_args.args[-1],"Next")
    def test_volume_cap(self):
        rows='[{"index":7,"properties":{"application.process.binary":"chrome"},"volume":{"front-left":{"value_percent":"97%"},"front-right":{"value_percent":"92%"}}}]'
        with patch.object(m,"music_is_current",return_value=True),patch.object(m,"run",side_effect=[rows,""]) as run:
            self.assertTrue(m.execute("up"))
            self.assertEqual(run.call_args.args,("pactl","set-sink-input-volume","7","100%","100%"))
    def test_volume_never_touches_other_stream(self):
        rows='[{"index":7,"properties":{"application.process.binary":"pacat"},"volume":{}}]'
        with patch.object(m,"music_is_current",return_value=True),patch.object(m,"run",return_value=rows) as run:
            with self.assertRaises(RuntimeError):m.execute("down")
            self.assertEqual(run.call_count,1)
    def test_wake_phase_is_separate(self):
        client=Mock()
        client.transcribe.return_value="Телерепка"
        frames=[bytes(640)]*50
        self.assertEqual(decode(client,frames,False,wake=True),"Телерепка")
        self.assertTrue(client.transcribe.call_args.kwargs["wake"])
        decode(client,frames,False)
        self.assertFalse(client.transcribe.call_args.kwargs["wake"])
        gateway=Gateway(token="dummy-test-token")
        gateway.call=Mock()
        gateway.call.return_value.json.return_value={"text":"Телерепка"}
        wav=make_wav(frames)
        gateway.transcribe(wav,wake=True)
        self.assertEqual(gateway.call.call_args.kwargs["data"]["phase"],"wake")
        gateway.transcribe(wav)
        self.assertNotIn("phase",gateway.call.call_args.kwargs["data"])
    def test_one_phrase_stop(self):
        for phrase in ("Телерепка, стоп!", "теле репка стоп", "Телерепка-стоп"):
            self.assertTrue(is_stop(phrase))
        for phrase in ("стоп","Телерепка","скажи Телерепка стоп","Телерепка стоп музыка"):
            self.assertFalse(is_stop(phrase))
    def test_stop_interrupts_only_output_process(self):
        p=Mock()
        p.poll.return_value=None
        def terminate():
            p.poll.return_value=-15
            p.returncode=-15
        p.terminate.side_effect=terminate
        frames=[bytes(640)]*50
        with patch("whisper_listener.subprocess.Popen",return_value=p),patch("whisper_listener.capture",return_value=(frames,30,False)),patch("whisper_listener.decode",return_value="Телерепка, стоп"):
            self.assertTrue(play_interruptible(make_wav(frames),"fake-sink","fake-mic",Mock(),480))
        p.terminate.assert_called_once()
    def test_invalid_operation(self):
        with patch.object(m,"run") as run:
            with self.assertRaises(ValueError):m.execute("shell")
            run.assert_not_called()

if __name__=="__main__":unittest.main()
