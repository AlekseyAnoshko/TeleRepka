"""Local Yandex Music controls; no arbitrary commands, URLs or content access."""
import json
import re
import subprocess
import urllib.parse
import requests

COMMANDS = {
    "следующий трек": "next", "следующая песня": "next", "переключи трек": "next",
    "предыдущий трек": "previous", "предыдущая песня": "previous",
    "пауза": "pause", "поставь музыку на паузу": "pause", "остановись": "pause",
    "останови музыку": "pause", "выключи музыку": "pause",
    "продолжи музыку": "play", "продолжи воспроизведение": "play",
    "музыку громче": "up", "громче музыку": "up", "сделай музыку громче": "up",
    "музыку тише": "down", "тише музыку": "down", "сделай музыку тише": "down",
    "сделай музыку потише": "down", "сделай музыку погромче": "up",
}
PLAYER = "org.mpris.MediaPlayer2.Player"
PATH = "/org/mpris/MediaPlayer2"
BROWSER = re.compile(r"org\.mpris\.MediaPlayer2\.chromium(?:\.instance[0-9]+)?\Z")
OPERATIONS = {
    "next": ("CanGoNext", "Next"), "previous": ("CanGoPrevious", "Previous"),
    "pause": ("CanPause", "Pause"), "play": ("CanPlay", "Play")
}

def run(*args):
    return subprocess.run(args, check=True, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True, timeout=4).stdout.strip()

def music_is_current():
    # A single page on the kiosk avoids affecting unrelated browser audio.
    with requests.Session() as s:
        s.trust_env=False
        r=s.get("http://127.0.0.1:9222/json",timeout=3,allow_redirects=False)
        r.raise_for_status()
        pages=[x for x in r.json() if x.get("type") == "page"]
    if len(pages)!=1:
        return False
    u=urllib.parse.urlsplit(pages[0].get("url",""))
    return u.scheme=="https" and u.hostname=="music.yandex.ru"

def find_player():
    rows=run("busctl","--user","list","--no-pager").splitlines()
    names=[row.split()[0] for row in rows if row.split() and BROWSER.fullmatch(row.split()[0])]
    if len(names)!=1:
        raise RuntimeError("No unique music player")
    return names[0]

def player_action(action):
    if action not in OPERATIONS:
        raise ValueError("Invalid media operation")
    name=find_player()
    prop,method=OPERATIONS[action]
    if run("busctl","--user","get-property",name,PATH,PLAYER,prop)!="b true":
        raise RuntimeError("Media operation unavailable")
    run("busctl","--user","call",name,PATH,PLAYER,method)
    return True

def volume_action(action):
    if action not in {"up","down"}:
        raise ValueError("Invalid volume operation")
    rows=json.loads(run("pactl","-f","json","list","sink-inputs"))
    streams=[r for r in rows if r.get("properties",{}).get("application.process.binary") in
             {"chrome","chromium","chromium-browser","yandex_browser","yandex-browser"}]
    if len(streams)!=1:
        raise RuntimeError("No unique browser audio stream")
    stream=streams[0]
    idx=stream.get("index")
    if type(idx)!=int or idx<0:
        raise RuntimeError("Invalid audio stream")
    chans=stream.get("volume",{})
    levels=[]
    for value in chans.values():
        level=value.get("value_percent") if isinstance(value,dict) else None
        if not isinstance(level,str) or not re.fullmatch(r"[0-9]+%",level):
            raise RuntimeError("Unexpected audio volume")
        levels.append(int(level[:-1]))
    if not levels or len(levels)>16:
        raise RuntimeError("Unknown audio volume")
    delta=10 if action=="up" else -10
    levels=[f"{min(100,max(0,v+delta))}%" for v in levels]
    run("pactl","set-sink-input-volume",str(idx),*levels)
    return True

def execute(action):
    if action not in set(OPERATIONS)|{"up","down"}:
        raise ValueError("Invalid media command")
    if not music_is_current():
        raise RuntimeError("Yandex Music is not on the kiosk screen")
    return volume_action(action) if action in {"up","down"} else player_action(action)
