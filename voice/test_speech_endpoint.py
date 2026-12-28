import unittest
from speech_endpoint import WebRtcDetector,SpeechEndpoint,FRAME_BYTES
class Fake:
    def __init__(self, flags):self.flags=iter(flags)
    def is_speech(self,frame):return next(self.flags)
    def close(self):pass
class EndpointTests(unittest.TestCase):
    def test_silence_only_does_not_finish(self):
        ep=SpeechEndpoint(Fake([False]*60))
        self.assertFalse(ep.feed(bytes(FRAME_BYTES*60)))
    def test_ends_after_700ms(self):
        ep=SpeechEndpoint(Fake([False]*10+[True]*25+[False]*35))
        self.assertFalse(ep.feed(bytes(FRAME_BYTES*69)))
        self.assertTrue(ep.feed(bytes(FRAME_BYTES)))
    def test_short_pause_does_not_end(self):
        ep=SpeechEndpoint(Fake([True]*20+[False]*25+[True]*15+[False]*35))
        self.assertFalse(ep.feed(bytes(FRAME_BYTES*60)))
        self.assertTrue(ep.feed(bytes(FRAME_BYTES*35)))
    def test_real_native_silence(self):
        try:d=WebRtcDetector()
        except OSError:self.skipTest("system WebRTC library unavailable")
        try:self.assertFalse(any(d.is_speech(bytes(FRAME_BYTES)) for _ in range(10)))
        finally:d.close()
if __name__=="__main__":unittest.main()
