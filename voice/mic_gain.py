"""Bounded local speech-level normalization, not a substitute for good SNR."""
import audioop

class MicGain:
    def __init__(self):
        self.gain = 1.0
    def process(self, pcm):
        if not pcm:return pcm
        pcm=pcm[:len(pcm)//2*2]
        rms=audioop.rms(pcm,2)
        peak=audioop.max(pcm,2)
        # Keep the room noise floor unamplified. Quiet voiced speech can get
        # up to +9.5 dB; hardware already runs at its normal maximum.
        desired=min(3.0,max(1.0,3000/max(rms,1))) if rms>=400 else 1.0
        self.gain=0.35*self.gain+0.65*desired
        gain=min(self.gain,29500/max(peak,1))
        return audioop.mul(pcm,2,gain)
