"""Offline wake + fixed kiosk commands; never execute arbitrary URLs or shell."""
import io
import json
import selectors
import subprocess
import time
import urllib.parse
import wave
import requests
from vosk import KaldiRecognizer
from websockets.sync.client import connect
from wake_probe import RATE, detected
from mic_gain import MicGain
from speech_endpoint import SpeechEndpoint

COMMANDS = {
    "совещание": "meetings", "совещания": "meetings",
    "начинаем совещание": "meetings", "открой совещания": "meetings",
    "открой совещание": "meetings", "открой протоколы совещаний": "meetings",
    "ютуб": "youtube", "ютюб": "youtube", "ютьюб": "youtube",
    "открой ютуб": "youtube", "открой ютюб": "youtube",
    "яндекс музыка": "music", "яндекс музыки": "music", "яндекс музыку": "music",
    "открой яндекс музыка": "music", "включи яндекс музыка": "music",
    "запусти яндекс музыка": "music", "переключи на яндекс музыку": "music",
    "переключись на яндекс музыку": "music", "покажи яндекс музыку": "music",
    "открой яндекс музыку": "music", "открыть яндекс музыку": "music",
    "включи яндекс музыку": "music", "включить яндекс музыку": "music",
    "запусти яндекс музыку": "music", "запустить яндекс музыку": "music",
    "включи ютуб": "youtube", "включить ютуб": "youtube",
    "запусти ютуб": "youtube", "запустить ютуб": "youtube",
    "включи ютюб": "youtube", "включи ютьюб": "youtube",
    "на главный экран": "home", "вернись на главный экран": "home",
    "вернуть главный экран": "home", "верни главный экран": "home",
    "вернуть на главный экран": "home", "верни на главный экран": "home",
    "главный экран": "home", "основной экран": "home",
    "на основной экран": "home", "вернуть основной экран": "home",
    "верни основной экран": "home", "вернись на основной экран": "home",
    "вернуть на основной экран": "home", "верни на основной экран": "home",
}
MEDIA = {"youtube": "https://www.youtube.com", "music": "https://music.yandex.ru"}
PATHS = {"meetings": "/tv/open-meetings", "home": "/tv/go-home"}
LABELS = {"meetings": "Открываю совещания.", "youtube": "Открываю Ютуб.",
          "music": "Открываю Яндекс Музыку.", "home": "Возвращаюсь на главный экран."}
WAKE = "теле репка"

def make_recognizer(model, wake=False):
    phrases = [p for p in COMMANDS if all(model.vosk_model_find_word(w)>=0 for w in p.split())]
    grammar = ([WAKE, "теле", "репка", "телевизор", "телеграм"] +
               [WAKE+" "+p for p in phrases] if wake else phrases)
    rec = KaldiRecognizer(model, RATE, json.dumps(grammar+["[unk]"], ensure_ascii=False))
    rec.SetWords(True)
    return rec

def event(result, wake=False):
    obj = json.loads(result)
    text = obj.get("text", "").strip()
    if wake:
        if not detected(result): return None
        if text == WAKE: return "wake"
        if text.startswith(WAKE + " "): text = text[len(WAKE)+1:]
        else: return None
    words = obj.get("result",[])
    if text in COMMANDS and all(w.get("conf",0)>=0.85 for w in words) and len(words) >= (len(text.split()) + (2 if wake else 0)):
        # A long pause after the wake name means a separate question, not
        # a forced guess of a command by the restricted grammar.
        if wake and words[2]["start"] - words[1]["end"] > 0.50:
            return "wake"
        return COMMANDS[text]
    if wake: return "wake"
    return None

def question_endpoint(result, received):
    """Vosk has emitted an endpoint after a real utterance, not initial silence."""
    if received < int(RATE * 2 * 1.2):
        return False
    obj = json.loads(result)
    words = obj.get("result", [])
    return bool(obj.get("text", "").strip()) and sum(
        max(0, w.get("end", 0) - w.get("start", 0)) for w in words
    ) >= 0.30

def listen(device, model, seconds, wake):
    rec = make_recognizer(model,wake)
    gain = MicGain()
    endpoint = None
    if not wake:
        try:
            endpoint = SpeechEndpoint()
        except (OSError, AttributeError, RuntimeError):
            endpoint = None
    proc = subprocess.Popen(
        ["parec","--device="+device,"--raw","--format=s16le","--rate=16000","--channels=1","--latency-msec=100"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )
    sel = selectors.DefaultSelector(); sel.register(proc.stdout,selectors.EVENT_READ)
    deadline=time.monotonic()+seconds
    chunks=[]; received=0; limit=RATE*2*seconds
    try:
        while time.monotonic()<deadline and (wake or received<limit):
            if not sel.select(timeout=min(.25,max(0,deadline-time.monotonic()))):continue
            chunk=proc.stdout.read1(3200)
            if not chunk:raise RuntimeError("Audio source closed")
            if not wake:
                chunk=chunk[:limit-received];chunks.append(chunk);received+=len(chunk)
            if rec.AcceptWaveform(gain.process(chunk)):
                result=rec.Result()
                hit=event(result,wake)
                if hit:return hit,None
                if endpoint is None and not wake and question_endpoint(result,received):
                    break
            if endpoint is not None and endpoint.feed(chunk):
                break
        hit=event(rec.FinalResult(),wake)
        if hit:return hit,None
    finally:
        if endpoint is not None: endpoint.close()
        sel.close();proc.terminate()
        try:proc.wait(timeout=2)
        except subprocess.TimeoutExpired:proc.kill();proc.wait()
    if wake:return None,None
    raw=b"".join(chunks);raw=raw[:len(raw)//2*2]
    if len(raw)<3200:raise ValueError("No mic signal")
    buf=io.BytesIO()
    with wave.open(buf,"wb") as w:
        w.setnchannels(1);w.setsampwidth(2);w.setframerate(RATE);w.writeframes(raw)
    return None,buf.getvalue()

def navigate(command):
    with requests.Session() as session:
        session.trust_env=False
        if command in PATHS:
            r=session.post("http://127.0.0.1:5000"+PATHS[command],timeout=(3,8),allow_redirects=False)
            if r.status_code!=200 or r.json().get("ok") is not True:raise RuntimeError("Kiosk refused")
            return LABELS[command]
        url=MEDIA[command]  # only fixed, whitelisted destinations
        r=session.get("http://127.0.0.1:9222/json",timeout=3,allow_redirects=False)
        r.raise_for_status()
        tabs=[t for t in r.json() if t.get("type")=="page"]
        if not tabs:raise RuntimeError("No kiosk page")
        ws_url=tabs[0].get("webSocketDebuggerUrl","")
        u=urllib.parse.urlsplit(ws_url)
        if u.scheme!="ws" or u.hostname not in ("127.0.0.1","localhost") or u.port!=9222 or not u.path.startswith("/devtools/page/") or u.username or u.password or u.query or u.fragment:
            raise RuntimeError("Invalid local CDP endpoint")
        with connect(ws_url,proxy=None,open_timeout=3,close_timeout=1) as ws:
            ws.send(json.dumps({"id":1,"method":"Page.navigate","params":{"url":url}}))
            end=time.monotonic()+5
            while time.monotonic()<end:
                data=json.loads(ws.recv(timeout=max(.1,end-time.monotonic())))
                if data.get("id")==1:
                    if "error" in data or data.get("result",{}).get("errorText"):
                        raise RuntimeError("Navigation failed")
                    return LABELS[command]
        raise RuntimeError("Navigation timeout")
