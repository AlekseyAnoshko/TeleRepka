import sys
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"voice"))
from gateway_client import command_key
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
    def test_invalid_operation(self):
        with patch.object(m,"run") as run:
            with self.assertRaises(ValueError):m.execute("shell")
            run.assert_not_called()

if __name__=="__main__":unittest.main()
