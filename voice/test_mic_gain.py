import audioop,struct,unittest
from mic_gain import MicGain
class GainTests(unittest.TestCase):
    def test_quiet_background(self):
        raw=struct.pack("<h",200)*1600
        self.assertEqual(MicGain().process(raw),raw)
    def test_quiet_speech_boost(self):
        raw=struct.pack("<h",1000)*1600
        g=MicGain();out=raw
        for _ in range(5):out=g.process(raw)
        self.assertGreater(audioop.rms(out,2),2500)
        self.assertLessEqual(audioop.rms(out,2),3000)
    def test_avoid_clipping(self):
        raw=struct.pack("<h",32000)*1600
        self.assertLessEqual(audioop.max(MicGain().process(raw),2),29500)
if __name__=="__main__":unittest.main()
