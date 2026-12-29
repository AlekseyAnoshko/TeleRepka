"""IIT Gateway client for an explicit, local TeleRepka voice pilot."""
import argparse
import io
import json
import os
import pathlib
import re
import stat
import subprocess
import time
import urllib.parse
import wave
import requests

CONFIG=pathlib.Path(os.environ.get("XDG_CONFIG_HOME",pathlib.Path.home()/".config"))/"telerepka-voice"
MAX_AUDIO=10*1024*1024
MODEL="Qwen4-35B-A3B"

def private_value(name):
    """Only owner-readable regular config files; values are never logged."""
    path=CONFIG/name
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
    with os.fdopen(fd,"rb") as f:
        mode=os.fstat(f.fileno())
        if mode.st_uid!=os.getuid() or not stat.S_ISREG(mode.st_mode) or stat.S_IMODE(mode.st_mode)!=0o600:
            raise ValueError(f"{name}: expected owner-only mode 0600")
        value=f.read(4097)
    if len(value)>4096:raise ValueError(f"{name}: too long")
    value=value.decode().strip()
    if not value or any(c in value for c in "\r\n\x00"):
        raise ValueError(f"{name}: invalid value")
    return value

class Gateway:
    def __init__(self, base="http://127.0.0.1:17991/v1", token=None):
        p=urllib.parse.urlsplit(base)
        if p.scheme!="http" or p.hostname!="127.0.0.1" or not p.port or p.path!="/v1" or p.query or p.fragment or p.username or p.password:
            raise ValueError("Gateway must be the local SSH-tunnel HTTP endpoint")
        self.base=base
        self.session=requests.Session()
        self.session.trust_env=False
        secret=token if token is not None else private_value("gateway-token")
        if not secret or any(c.isspace() for c in secret):
            raise ValueError("Invalid Gateway token")
        self.session.headers.update({"Authorization":"Bearer "+secret})

    def call(self, method, path, **kwargs):
        if path not in {"/models","/audio/models","/audio/voices","/audio/transcriptions","/chat/completions","/audio/speech"}:
            raise ValueError("Route not allowed")
        started=time.monotonic()
        response=self.session.request(method,self.base+path,timeout=(4,180),allow_redirects=False,**kwargs)
        if not 200<=response.status_code<300:
            response.close()
            raise RuntimeError(f"IIT Gateway {path}: HTTP {response.status_code}")
        print(f"{path}: HTTP {response.status_code}, {time.monotonic()-started:.2f} s",flush=True)
        return response

    def voices(self):
        return self.call("GET","/audio/voices").json()

    def transcribe(self,wav,*,wake=False):
        check_wav(wav)
        fields={"model":os.environ.get("TELEREPKA_ASR_MODEL","whisper-small"),"language":"ru"}
        if wake:
            fields["phase"]="wake"
        response=self.call("POST","/audio/transcriptions",
            files={"file":("question.wav",wav,"audio/wav")},data=fields)
        text=response.json().get("text","")
        if not isinstance(text,str) or not text.strip():
            raise ValueError("Речь не распознана.")
        return text.strip()[:4000]

    def answer(self,prompt):
        prompt=prompt.strip()[:4000]
        if not prompt:raise ValueError("Empty question")
        # Weather is a narrow read-only fact skill, not an unrestricted tool.
        from weather import answer as weather_answer
        fact = weather_answer(prompt)
        if fact is not None:
            return fact
        response=self.call("POST","/chat/completions",json={
            "model":MODEL,
            "messages":[{"role":"system","content":"Ты Телерепка, голосовая помощница лаборатории с женским голосом. Всегда говори о себе в женском роде: «я поняла», «я готова», «я не смогла», «я не поняла запрос». Никогда не используй мужской род по отношению к себе. Отвечай ясным русским языком, прямо и без вступлений: обычно одно короткое предложение, не более 20 слов. Если нужно объяснение, максимум два коротких предложения. Не выдумывай расписание, показания датчиков и данные ИРНИТУ: если нет проверенной информации, скажи об этом. Не выполняй команды и не вызывай инструменты. Не произноси Markdown, ссылки и служебные теги."},{"role":"user","content":prompt}],
            "max_tokens":96,"temperature":0.3,"stream":False})
        text=response.json()["choices"][0]["message"]["content"]
        if not isinstance(text,str) or not text.strip():
            raise ValueError("Пустой ответ ИИ.")
        # Do not voice hidden/thinking sections or Markdown decorations.
        text=re.sub(r"<think>.*?</think>","",text,flags=re.S|re.I).strip()
        text=re.sub(r"[*#`]+","",text)
        if not text.strip():raise ValueError("Нет готового ответа ИИ.")
        return text[:1000]

    def speech(self,text,voice):
        # A local administrator chooses an approved neutral female voice ID.
        if isinstance(voice,str) and not re.fullmatch(r"[a-zA-Z0-9_.-]{1,100}",voice):
            raise ValueError("Invalid configured voice ID")
        if not isinstance(voice,(str,int)) or isinstance(voice,bool):raise ValueError("Invalid voice ID")
        response=self.call("POST","/audio/speech",json={"model":os.environ.get("TELEREPKA_TTS_MODEL","Qwen3-TTS"),
            "input":text[:1000],"voice":voice,"response_format":"wav"},stream=True)
        try:
            pieces=[];size=0
            for part in response.iter_content(65536):
                size+=len(part)
                if size>MAX_AUDIO:raise ValueError("TTS audio exceeds size limit")
                pieces.append(part)
            raw=b"".join(pieces)
        finally:response.close()
        check_wav(raw)
        return raw

def check_wav(raw):
    if not raw or len(raw)>MAX_AUDIO:raise ValueError("Invalid audio size")
    try:
        with wave.open(io.BytesIO(raw),"rb") as f:
            if f.getnchannels() not in (1,2) or f.getsampwidth()!=2 or not 8000<=f.getframerate()<=48000 or not f.getnframes():
                raise ValueError("Expected 16-bit PCM WAV")
            return f.getnframes()/f.getframerate()
    except (wave.Error,EOFError) as e:
        raise ValueError("Invalid PCM WAV") from e

def play_hdmi(raw,device="alsa_output.platform-sound_hdmi.stereo-fallback"):
    duration=check_wav(raw)
    with wave.open(io.BytesIO(raw),"rb") as f:
        cmd=["pacat","--playback","--raw","--format=s16le","--device="+device,
             "--rate="+str(f.getframerate()),"--channels="+str(f.getnchannels())]
        subprocess.run(cmd,input=f.readframes(f.getnframes()),check=True,timeout=duration+10)

def acknowledgement_tone(kind="ready"):
    """Distinct ready, command-success and error cues with HDMI wake-up lead-in."""
    import math, struct
    rate = 16000
    frames = bytearray(b"\x00\x00" * int(rate * 0.25))
    frequencies = {"ready": (740, 920), "success": (980,), "error": (740, 500)}[kind]
    for frequency in frequencies:
        n = int(rate * 0.18)
        ramp = int(rate * 0.018)
        for i in range(n):
            envelope = min(1, i / ramp, (n - 1 - i) / ramp)
            value = int(11000 * math.sin(2 * math.pi * frequency * i / rate) * envelope)
            frames.extend(struct.pack("<h", value))
        frames.extend(b"\x00\x00" * int(rate * 0.06))
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(frames)
    return out.getvalue()


def command_key(text):
    # Retain unknown words (including Latin ones) so they cannot silently
    # disappear and accidentally turn an unrelated sentence into a command.
    text=re.sub(r"[^а-яёa-z0-9\s]", " ", text.lower()).replace("ё","е")
    text=" ".join(text.split())
    for wake in ("телерепка ","теле репка "):
        if text.startswith(wake):text=text[len(wake):];break
    text=re.sub(r"\byandex\s+music\b", "яндекс музыку", text)
    text=re.sub(r"\byou\s*tube\b", "ютуб", text)
    text=re.sub(r"^пожалуйста\s+|\s+пожалуйста$", "", text)
    return text

def local_action(text,enabled=False):
    """No LLM-directed execution. Only explicit, narrowly listed commands."""
    command=command_key(text)
    mapping={"открой совещания":("/tv/open-meetings",None,"Открываю совещания."),
             "открой протоколы совещаний":("/tv/open-meetings",None,"Открываю совещания."),
             "вернись на главный экран":("/tv/go-home",None,"Возвращаюсь на главный экран."),
             "на главный экран":("/tv/go-home",None,"Возвращаюсь на главный экран.")}
    if command not in mapping and command not in {"выгрузить протокол","выгрузи протокол"}:return None
    if not enabled:return "Команда распознана. В тестовом режиме управление отключено."
    if command in {"выгрузить протокол","выгрузи протокол"}:
        import protocol_mail
        return protocol_mail.export_protocol(command)
    path,body,answer=mapping[command]
    with requests.Session() as session:
        session.trust_env=False
        r=session.post("http://127.0.0.1:5000"+path,json=body,timeout=(3,8),allow_redirects=False)
        if r.status_code!=200 or r.json().get("ok") is not True:
            raise RuntimeError("Киоск не подтвердил выполнение команды.")
    return answer

def capture_wav(device,seconds):
    # A finite read from PulseAudio, bounded by deadline; raw PCM kept in RAM.
    import selectors
    proc=subprocess.Popen(["parec","--raw","--format=s16le","--rate=16000","--channels=1","--device="+device],
                            stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
    sel=selectors.DefaultSelector();chunks=[];count=0;limit=16000*2*seconds
    end=time.monotonic()+seconds+2
    try:
        sel.register(proc.stdout,selectors.EVENT_READ)
        while count<limit and time.monotonic()<end:
            if not sel.select(timeout=min(.25,max(0,end-time.monotonic()))):continue
            chunk=os.read(proc.stdout.fileno(),min(4096,limit-count))
            if not chunk:break
            chunks.append(chunk);count+=len(chunk)
    finally:
        sel.close();proc.terminate()
        try:proc.wait(timeout=2)
        except subprocess.TimeoutExpired:proc.kill();proc.wait()
    raw=b"".join(chunks);raw=raw[:len(raw)//2*2]
    if len(raw)<3200:raise ValueError("Микрофон не вернул звук.")
    result=io.BytesIO()
    with wave.open(result,"wb") as w:
        w.setnchannels(1);w.setsampwidth(2);w.setframerate(16000);w.writeframes(raw)
    return result.getvalue()

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    modes=parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--voices",action="store_true")
    modes.add_argument("--check",action="store_true")
    modes.add_argument("--ask")
    modes.add_argument("--wav",type=pathlib.Path)
    modes.add_argument("--listen-once",action="store_true")
    parser.add_argument("--voice",help="Approved neutral female voice ID")
    parser.add_argument("--device",default="@DEFAULT_SOURCE@")
    parser.add_argument("--sink",default="alsa_output.platform-sound_hdmi.stereo-fallback")
    parser.add_argument("--seconds",type=int,choices=range(3,16),default=6)
    parser.add_argument("--play",action="store_true",help="Explicit HDMI playback")
    parser.add_argument("--allow-actions",action="store_true",help="Explicitly allow whitelisted kiosk actions")
    args=parser.parse_args()
    client=Gateway()
    if args.check:
        client.call("GET","/models");return
    if args.voices:
        payload=client.voices()
        # Display only short catalog identifiers and descriptive labels.
        rows=payload if isinstance(payload,list) else next((payload.get(k) for k in ("voices","data","items") if isinstance(payload.get(k),list)),[]) if isinstance(payload,dict) else []
        for row in rows:
            if isinstance(row,str):print(row[:100]);continue
            if isinstance(row,dict):
                safe={k:str(row[k])[:160] for k in ("id","voice","name","label","gender","language","description") if k in row}
                if safe:print(json.dumps(safe,ensure_ascii=False))
        if not rows: print("No structured operator catalog entries; inspect API schema.")
        return
    voice=args.voice or private_value("voice-id")
    if re.fullmatch(r"\d+",voice):voice=int(voice)
    if args.listen_once:
        import wake_probe
        from vosk import Model,SetLogLevel
        SetLogLevel(-1);model=Model(str(wake_probe.DEFAULT_MODEL))
        print("Ожидание обращения «Телерепка» (15 с).",flush=True)
        if not wake_probe.read_mic(args.device,15,wake_probe.new_recognizer(model)):
            print("NO_WAKE");return
        print("Слушаю вопрос (после сигнала).",flush=True)
        if args.play:play_hdmi(acknowledgement_tone(),args.sink)
        q=client.transcribe(capture_wav(args.device,args.seconds))
    elif args.wav:
        q=client.transcribe(args.wav.read_bytes())
    else:q=args.ask
    try:
        answer=local_action(q,args.allow_actions) or client.answer(q)
    except (ValueError,RuntimeError,requests.RequestException) as e:
        if command_key(q) not in {"выгрузить протокол","выгрузи протокол","открой совещания","открой протоколы совещаний","вернись на главный экран","на главный экран"}:raise
        answer="Не удалось выполнить команду. Проверьте доступность службы."
    wav=client.speech(answer,voice)
    if not args.listen_once: print("Ответ:",answer)
    print(f"Audio validated: {check_wav(wav):.2f} s, {len(wav)} bytes; playback={'yes' if args.play else 'no'}")
    if args.play:play_hdmi(wav,args.sink)

if __name__=="__main__":
    main()

