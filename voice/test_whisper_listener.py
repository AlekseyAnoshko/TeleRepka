import struct
import unittest
from whisper_listener import Segment, is_wake, eligible_wake, make_wav, decode
from gateway_client import check_wav

class TestWhisperListener(unittest.TestCase):
    def test_exact_wake(self):
        for phrase in ("Телерепка!", "Теле репка", " телерепка. "):
            self.assertTrue(is_wake(phrase))
        for phrase in ("Телерепка, кто ты?", "Привет, Телерепка",
                       "Телерепками", "Сегодня хорошая погода", "Телерепка Телерепка", "", None):
            self.assertFalse(is_wake(phrase))
    def test_wake_duration_guard(self):
        self.assertTrue(eligible_wake([bytes(640)]*100,35,False))
        self.assertFalse(eligible_wake([bytes(640)]*250,35,False))
        self.assertFalse(eligible_wake([bytes(640)]*100,10,False))
        self.assertFalse(eligible_wake([bytes(640)]*100,35,True))
    def test_navigation_phrases(self):
        from gateway_client import command_key
        from fast_commands import COMMANDS
        for phrase in ("Телерепка, включи Яндекс.Музыку!", "Запусти Яндекс Музыку", "Открыть Яндекс Музыку"):
            self.assertEqual(COMMANDS.get(command_key(phrase)), "music")
        self.assertEqual(COMMANDS.get(command_key("Телерепка, включи ютюб")), "youtube")
        self.assertIsNone(COMMANDS.get(command_key("Почему не работает Яндекс Музыка?")))
    def test_vad(self):
        s=Segment()
        speech=struct.pack("<h",1000)*320
        silence=bytes(640)
        for _ in range(50):
            self.assertIsNone(s.feed(silence, True))
        for _ in range(40):
            self.assertIsNone(s.feed(speech, True))
        for _ in range(34):
            self.assertIsNone(s.feed(silence, False))
        frames,n,capped=s.feed(silence,False)
        self.assertGreaterEqual(n,14)
        self.assertFalse(capped)
        self.assertGreater(check_wav(make_wav(frames)),1)
    def test_cap_discard(self):
        class NoCall:
            def transcribe(self, wav):
                raise AssertionError("Capped audio must not be sent")
        self.assertIsNone(decode(NoCall(),[bytes(640)],True))
    def test_bounded(self):
        s=Segment()
        speech=struct.pack("<h",1000)*320
        result=None
        for _ in range(500):
            result=s.feed(speech,True)
            if result:break
        self.assertTrue(result[2])
        self.assertLessEqual(len(result[0]),350)

if __name__ == "__main__":
    unittest.main()
