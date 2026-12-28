"""Local WebRTC VAD using the installed libwebrtc_audio_processing ABI.

This library is shipped on the Repka image; no audio is written or sent here.
Fallback to the existing Vosk endpoint if the library cannot be loaded.
"""
import ctypes
from collections import deque

RATE = 16000
FRAME_SAMPLES = 320
FRAME_BYTES = FRAME_SAMPLES * 2

class WebRtcDetector:
    def __init__(self, mode=2):
        self.lib = ctypes.CDLL("libwebrtc_audio_processing.so.1")
        self.lib.WebRtcVad_Create.argtypes = []
        self.lib.WebRtcVad_Create.restype = ctypes.c_void_p
        self.lib.WebRtcVad_Free.argtypes = [ctypes.c_void_p]
        self.lib.WebRtcVad_Free.restype = None
        self.lib.WebRtcVad_Init.argtypes = [ctypes.c_void_p]
        self.lib.WebRtcVad_Init.restype = ctypes.c_int
        self.lib.WebRtcVad_set_mode.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self.lib.WebRtcVad_set_mode.restype = ctypes.c_int
        self.lib.WebRtcVad_Process.argtypes = [
            ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(ctypes.c_int16), ctypes.c_size_t
        ]
        self.lib.WebRtcVad_Process.restype = ctypes.c_int
        self.handle = self.lib.WebRtcVad_Create()
        if not self.handle:
            raise RuntimeError("WebRTC VAD allocation failed")
        if self.lib.WebRtcVad_Init(self.handle) != 0 or self.lib.WebRtcVad_set_mode(self.handle,mode)!=0:
            self.close()
            raise RuntimeError("WebRTC VAD init failed")
    def is_speech(self, frame):
        if len(frame)!=FRAME_BYTES:raise ValueError("Expected 20ms PCM")
        samples=(ctypes.c_int16*FRAME_SAMPLES).from_buffer_copy(frame)
        response=self.lib.WebRtcVad_Process(self.handle,RATE,samples,FRAME_SAMPLES)
        if response not in (0,1):raise RuntimeError("WebRTC VAD frame failed")
        return response==1
    def close(self):
        if self.handle:
            self.lib.WebRtcVad_Free(self.handle)
            self.handle=None

class SpeechEndpoint:
    def __init__(self, detector=None, silence_ms=700):
        self.detector=detector or WebRtcDetector()
        self.quiet_limit=(silence_ms+19)//20
        self.buffer=bytearray()
        self.recent=deque(maxlen=5)
        self.started=False
        self.voiced=0
        self.quiet=0
        self.finished=False
    def feed(self, pcm):
        self.buffer.extend(pcm)
        while len(self.buffer)>=FRAME_BYTES and not self.finished:
            frame=bytes(self.buffer[:FRAME_BYTES]);del self.buffer[:FRAME_BYTES]
            voiced=self.detector.is_speech(frame)
            if not self.started:
                self.recent.append(voiced)
                if len(self.recent)==5 and sum(self.recent)>=3:
                    self.started=True
                    self.voiced=sum(self.recent)
                    self.quiet=0
            elif voiced:
                self.voiced+=1
                self.quiet=0
            else:
                self.quiet+=1
                if self.voiced>=10 and self.quiet>=self.quiet_limit:self.finished=True
                elif self.voiced<10 and self.quiet>=self.quiet_limit:
                    self.started=False
                    self.voiced=0
                    self.quiet=0
                    self.recent.clear()
        return self.finished
    def close(self):
        self.detector.close()
