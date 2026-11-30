"""
Repka Pi Lab Hub — центральный веб-сервис лаборатории.

Функции (всё на одном сайте, единый порт 127.0.0.1:5000, наружу отдаётся
через nginx по имени telerepka-k207.istu.int — см. nginx_telerepka.conf):
- "/" — главная страница для ТВ (kiosk), датчики + статус рамок
- "/broadcast" — страница сотрудника: трансляция экрана/камеры на ТВ (WebRTC)
- "/slideshow.jpg" — раздача следующего слайда для ESP32 PhotoFrame
- "/photoframe/<name>/<subpath>" — reverse-proxy на веб-интерфейс
  конкретной фоторамки

Управление ТВ без клавиатуры/мыши: все действия выполняет сотрудник, открыв тот же
адрес https://telerepka-k207.istu.int/ на своём компьютере. Кнопки RuTube/
YouTube/Яндекс.Музыки и «Вернуть дашборд на ТВ» — быстрые ярлыки: шлют
команду серверу (open-url-on-tv через Socket.IO / HTTP на /tv/go-home), который
управляет вкладкой ТВ через Chrome DevTools Protocol (CDP, порт 9222, см.
lab-hub-kiosk.service).

Полноценное интерактивное управление экраном ТВ — через CDP Screencast:
сервер держит одно постоянное CDP-соединение (класс ScreencastSession),
получает поток JPEG-кадров вкладки (Page.startScreencast) и ретранслирует
их всем подключённым браузерам сотрудников через Socket.IO. Клики/нажатия
сотрудника идут в обратную сторону через Input.dispatchMouseEvent/dispatchKeyEvent.

Фоновое видео логотипа: когда ТВ показывает сам дашборд (никто не открыл
RuTube/YouTube/Яндекс.Музыку) и нет WebRTC-трансляции с рабочих мест, в
области "Управление киоском" вместо живого CDP-скриншота крутится
/static/video-logo-lab.mp4. Различение состояния идёт по URL вкладки ТВ
через tv_active_url_loop. Последнее известное состояние кешируется в
_last_tv_active_state и рассылается новым клиентам сразу при подключении —
иначе браузер, открытый уже после того, как URL ТВ перестал меняться, никогда
не узнаёт, что на ТВ дашборд, и вместо idle-видео показывает live CDP-скриншот
самого дашборда (баг с "рекурсивным" отображением страницы).

Дополнительно: kiosk_ontop_watch_loop следит за появлением служебного окна
"Дисплей" (xfce4-display-settings), которое Xfce всплывает при HDMI hotplug
(включение/выключение ТВ), и закрывает его, чтобы оно не перекрывало киоск.

Запуск: python3 app.py. Слушает 127.0.0.1:5000 по HTTP, TLS и единая точка
входа — через nginx (см. nginx_telerepka.conf).
"""
import eventlet
eventlet.monkey_patch()

import eventlet.debug
eventlet.debug.hub_exceptions(False)

import itertools
import json
import os
import subprocess
import threading
import time
from pathlib import Path

import requests as _requests
from flask import Flask, Response, abort, render_template, request, send_file, jsonify
from flask_socketio import SocketIO, emit, join_room, leave_room

import sensors
from sensor_cache import FIELDS, read_snapshot
import photoframes

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"

DEFAULT_CONFIG = {
    "sensor_poll_interval_sec": 5,
    "photoframe_poll_interval_sec": 30,
    "photoframes": [
        {"name": "Фоторамка №1", "ip": "10.42.0.101"},
    ],
}


def load_config() -> dict:
    if CONFIG_PATH.exists():
        return {**DEFAULT_CONFIG, **json.loads(CONFIG_PATH.read_text(encoding="utf-8"))}
    return DEFAULT_CONFIG


config = load_config()

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("LAB_HUB_SECRET", "change-me")
socketio = SocketIO(app, cors_allowed_origins="*", async_mode="eventlet")

tv_clients: set[str] = set()
broadcasters: set[str] = set()
tv_screencast_viewers: set[str] = set()

ALLOWED_MEDIA_PREFIXES = (
    "https://rutube.ru",
    "https://www.youtube.com",
    "https://music.yandex.ru",
)


@app.route("/healthz")
def healthz():
    return Response("ok\n", mimetype="text/plain", headers={"Cache-Control": "no-store"})


@app.route("/")
def index():
    """Главная страница — показывается на телевизоре лаборатории (kiosk-режим)."""
    return render_template("index.html")



# --- Сотрудники лаборатории: просмотр расписаний ---
from employees import init_db, list_employees, get_employee
from schedule_parser import parse_schedule

init_db()


@app.route("/api/employees")
def employees_api():
    return jsonify(list_employees())


@app.route("/api/employees/<int:employee_id>/schedule")
def employee_schedule_api(employee_id):
    employee = get_employee(employee_id)
    if employee is None:
        return jsonify({"error": "Сотрудник не найден"}), 404

    if not employee.get("schedule_url"):
        return jsonify({
            "employee": employee,
            "days": [],
            "message": "Расписание пока не подключено",
        })

    try:
        response = _requests.get(
            employee["schedule_url"],
            timeout=15,
            headers={"User-Agent": "Mozilla/5.0"},
        )
        response.raise_for_status()
        days = parse_schedule(response.text)
    except (_requests.RequestException, ValueError) as exc:
        app.logger.warning("Ошибка получения расписания: %s", exc)
        return jsonify({
            "error": "Не удалось получить расписание ИРНИТУ"
        }), 502

    return jsonify({"employee": employee, "days": days})


@app.route("/broadcast")
def broadcast_page():
    """Страница сотрудника: трансляция экрана/камеры и звука на ТВ."""
    return render_template("broadcast.html")


@app.route("/photoframe/<name>/", defaults={"subpath": ""}, methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
@app.route("/photoframe/<name>/<path:subpath>", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
def photoframe_proxy(name: str, subpath: str):
    ip = photoframes.find_ip_by_name(config["photoframes"], name)
    if ip is None:
        abort(404, description=f"Фоторамка с именем '{name}' не найдена в config.json")

    upstream = photoframes.proxy_request(
        ip=ip,
        subpath=subpath,
        method=request.method,
        headers=dict(request.headers),
        data=request.get_data(),
        params=request.args,
    )

    excluded_headers = {"content-encoding", "content-length", "transfer-encoding", "connection"}
    response_headers = [
        (k, v) for k, v in upstream.raw.headers.items()
        if k.lower() not in excluded_headers
    ]
    return Response(upstream.content, upstream.status_code, response_headers)


SLIDESHOW_DIR = BASE_DIR / "pic_aaf"
ALLOWED_EXT = {".jpg", ".jpeg", ".png", ".bmp"}

_slideshow_lock = threading.Lock()
_slideshow_cycle = None
_slideshow_files_snapshot: list[Path] = []


def _refresh_slideshow_cycle() -> None:
    global _slideshow_cycle, _slideshow_files_snapshot
    files = sorted(
        p for p in SLIDESHOW_DIR.iterdir()
        if p.is_file() and p.suffix.lower() in ALLOWED_EXT
    )
    if files != _slideshow_files_snapshot:
        _slideshow_files_snapshot = files
        _slideshow_cycle = itertools.cycle(files) if files else None


@app.route("/slideshow.jpg")
def slideshow():
    with _slideshow_lock:
        _refresh_slideshow_cycle()
        if _slideshow_cycle is None:
            abort(404, description=f"Нет изображений в {SLIDESHOW_DIR}")
        next_file = next(_slideshow_cycle)
    return send_file(next_file)


_cached_sensors = dict.fromkeys(field for fields in FIELDS.values() for field in fields)
_use_sensor_workers = os.getenv("TELEREPKA_SENSOR_WORKERS") == "1"


def sensor_loop():
    global _cached_sensors
    while True:
        try:
            _cached_sensors = read_snapshot() if _use_sensor_workers else sensors.read_all()
            socketio.emit("sensor_data", _cached_sensors)
        except Exception as exc:  # noqa: BLE001
            socketio.emit("sensor_error", {"message": str(exc)})
        socketio.sleep(config["sensor_poll_interval_sec"])


def photoframe_loop():
    while True:
        statuses = [photoframes.poll(f["name"], f["ip"]) for f in config["photoframes"]]
        socketio.emit("photoframe_status", statuses)
        socketio.sleep(config["photoframe_poll_interval_sec"])


@socketio.on("connect")
def on_connect():
    emit("sensor_data", _cached_sensors)
    # Отправляем новому клиенту последнее известное состояние ТВ сразу же,
    # а не ждём следующего изменения URL — иначе клиент, подключившийся
    # после того, как URL ТВ стабилизировался, никогда не узнает текущее
    # состояние и по умолчанию покажет live CDP-скриншот вместо idle-видео.
    emit("tv_active_state", _last_tv_active_state)


@socketio.on("tv-join")
def tv_join():
    tv_clients.add(request.sid)
    join_room("tv")
    socketio.emit("tv-status", {"ready": True})


@socketio.on("tv-show-schedules")
def tv_show_schedules():
    socketio.emit("tv-show-schedules", room="tv")


@socketio.on("tv-schedule-select")
def tv_schedule_select(data):
    try:
        employee_id = int((data or {}).get("employee_id"))
    except (TypeError, ValueError):
        return
    if employee_id <= 0 or get_employee(employee_id) is None:
        return
    socketio.emit("tv-schedule-select", {"employee_id": employee_id}, room="tv")


@socketio.on("tv-schedule-back")
def tv_schedule_back():
    socketio.emit("tv-schedule-back", room="tv")


@socketio.on("tv-ready-check")
def tv_ready_check():
    emit("tv-status", {"ready": bool(tv_clients)})


@socketio.on("disconnect")
def on_disconnect():
    if request.sid in broadcasters:
        broadcaster_stop()
    if request.sid in tv_clients:
        tv_clients.discard(request.sid)
        socketio.emit("tv-status", {"ready": bool(tv_clients)})

    if request.sid in tv_screencast_viewers:
        tv_screencast_viewers.discard(request.sid)
        _screencast.remove_viewer(request.sid)


@socketio.on("broadcaster-offer")
def broadcaster_offer(data):
    broadcasters.add(request.sid)
    emit(
        "broadcaster-offer",
        {"sid": request.sid, "name": data["name"], "sdp": data["sdp"]},
        room="tv",
    )


@socketio.on("tv-answer")
def tv_answer(data):
    emit("tv-answer", {"sdp": data["sdp"]}, room=data["target_sid"])


@socketio.on("ice-candidate")
def ice_candidate(data):
    emit(
        "ice-candidate",
        {"sid": request.sid, "candidate": data["candidate"]},
        room=data["target_sid"],
    )


@socketio.on("broadcaster-stop")
def broadcaster_stop():
    broadcasters.discard(request.sid)
    emit("broadcaster-stop", {"sid": request.sid}, room="tv")


@socketio.on("open-url-on-tv")
def open_url_on_tv(data):
    url = (data or {}).get("url", "")
    if not url.startswith(ALLOWED_MEDIA_PREFIXES):
        return
    emit("open-url-on-tv", {"url": url}, room="tv")


CDP_HOST = "127.0.0.1"
CDP_PORT = 9222
DASHBOARD_URL = "http://localhost:5000/?kiosk=1"

# --- Закрытие служебного окна настройки дисплея ---------------------------
# При включении/выключении ТВ по HDMI Xfce всплывает окном "Дисплей"
# (xfce4-display-settings), которое перекрывает киоск. Мы его не используем,
# поэтому просто закрываем его при обнаружении, а не боремся за верхний слой.
# Признак WM_CLASS снят вживую: DISPLAY=:0 wmctrl -l -x
DISPLAY_SETTINGS_WM_CLASS_HINT = "xfce4-display-settings"
KIOSK_ONTOP_POLL_SEC = float(os.environ.get("KIOSK_ONTOP_POLL_SEC", "3"))
KIOSK_DISPLAY = os.environ.get("DISPLAY", ":0")

# Последнее известное состояние активной вкладки ТВ (URL + признак "это
# дашборд"). Обновляется в tv_active_url_loop на каждой итерации и
# рассылается новым клиентам сразу при подключении (см. on_connect).
_last_tv_active_state = {"url": "", "is_dashboard": True}

MEDIA_KEY_CODES = {
    "play_pause": ("MediaPlayPause", 179),
    "next":       ("MediaTrackNext", 176),
    "prev":       ("MediaTrackPrevious", 177),
    "vol_up":     ("AudioVolumeUp", 175),
    "vol_down":   ("AudioVolumeDown", 174),
    "mute":       ("AudioVolumeMute", 173),
}


def _cdp_tab_ws_url():
    try:
        tabs = _requests.get(f"http://{CDP_HOST}:{CDP_PORT}/json", timeout=3).json()
    except Exception:
        return None
    pages = [t for t in tabs if t.get("type") == "page"]
    if not pages:
        return None
    return pages[0].get("webSocketDebuggerUrl")


def _cdp_reply(ws, message_id, timeout):
    deadline = time.monotonic() + timeout
    while (remaining := deadline - time.monotonic()) > 0:
        ws.settimeout(remaining)
        raw = ws.recv()
        if not raw:
            break
        response = json.loads(raw)
        if response.get("id") == message_id:
            return "error" not in response
    return False


def _cdp_close(ws):
    if ws is not None:
        try:
            ws.close(timeout=1)
        except Exception:
            pass
        finally:
            ws.shutdown()


def _cdp_send(ws_url: str, method: str, params: dict) -> bool:
    ws = None
    try:
        import websocket
        ws = websocket.create_connection(ws_url, timeout=3)
        ws.send(json.dumps({"id": 1, "method": method, "params": params}))
        return _cdp_reply(ws, 1, 3)
    except Exception:
        return False
    finally:
        _cdp_close(ws)


def _cdp_navigate(url: str) -> bool:
    ws_url = _cdp_tab_ws_url()
    if not ws_url:
        return False
    return _cdp_send(ws_url, "Page.navigate", {"url": url})


def _cdp_media_key(action: str) -> bool:
    if action not in MEDIA_KEY_CODES:
        return False
    code, vk = MEDIA_KEY_CODES[action]
    ws_url = _cdp_tab_ws_url()
    if not ws_url:
        return False
    key_down = {"type": "keyDown", "code": code, "windowsVirtualKeyCode": vk, "key": code}
    key_up = {"type": "keyUp", "code": code, "windowsVirtualKeyCode": vk, "key": code}
    return _cdp_send(ws_url, "Input.dispatchKeyEvent", key_down) and \
        _cdp_send(ws_url, "Input.dispatchKeyEvent", key_up)


def _list_windows() -> list[tuple[str, str]]:
    """Возвращает список (win_id, wm_class) всех окон одним вызовом wmctrl."""
    env = {**os.environ, "DISPLAY": KIOSK_DISPLAY}
    try:
        out = subprocess.run(
            ["wmctrl", "-l", "-x"],
            capture_output=True, text=True, timeout=2, env=env,
        ).stdout
    except Exception:
        return []

    windows = []
    for line in out.splitlines():
        parts = line.split(None, 4)
        if len(parts) < 3:
            continue
        windows.append((parts[0], parts[2].lower()))
    return windows


def _close_display_settings_popups() -> int:
    """
    Закрывает все окна "Дисплей" (xfce4-display-settings), которые Xfce
    всплывает при HDMI hotplug. Иногда создаётся сразу два таких окна за
    одно событие — закрываем все найденные. Возвращает число закрытых окон.
    """
    windows = _list_windows()
    popups = [win_id for win_id, wm_class in windows
              if DISPLAY_SETTINGS_WM_CLASS_HINT in wm_class]

    env = {**os.environ, "DISPLAY": KIOSK_DISPLAY}
    closed = 0
    for win_id in popups:
        try:
            subprocess.run(
                ["wmctrl", "-i", "-c", win_id],
                capture_output=True, timeout=2, env=env,
            )
            closed += 1
        except Exception:
            pass
    return closed


@app.route("/tv/open-meetings", methods=["POST"])
def tv_open_meetings():
    ok = _cdp_navigate("https://cloud-b.istu.edu/aux/")
    return {"ok": ok}, (200 if ok else 502)


@app.route("/tv/go-home", methods=["POST"])
def tv_go_home_http():
    ok = _cdp_navigate(DASHBOARD_URL)
    return {"ok": ok}, (200 if ok else 502)


@app.route("/tv/media", methods=["POST"])
def tv_media_control():
    action = (request.get_json(silent=True) or {}).get("action", "")
    ok = _cdp_media_key(action)
    return {"ok": ok}, (200 if ok else 502)


class ScreencastSession:
    def __init__(self):
        self._ws = None
        self._lifecycle = threading.Lock()
        self._send_lock = threading.Lock()
        self._msg_id = itertools.count(1000)
        self._viewers = set()
        self._http_viewers = 0

    def add_viewer(self, sid=None):
        with self._lifecycle:
            if not self._ensure_started():
                return False
            if sid is None:
                self._http_viewers += 1
            else:
                self._viewers.add(sid)
            return True

    def remove_viewer(self, sid=None):
        with self._lifecycle:
            if sid is None:
                self._http_viewers = max(0, self._http_viewers - 1)
            else:
                self._viewers.discard(sid)
            if self._viewers or self._http_viewers or self._ws is None:
                return
            ws, self._ws = self._ws, None
            try:
                self._send(ws, "Page.stopScreencast", {})
            except Exception:
                pass
            finally:
                _cdp_close(ws)

    def _send(self, ws, method, params):
        with self._send_lock:
            message_id = next(self._msg_id)
            ws.send(json.dumps({"id": message_id, "method": method, "params": params}))
            return message_id

    def _ensure_started(self):
        if self._ws is not None:
            return True
        ws = None
        try:
            import websocket
            ws_url = _cdp_tab_ws_url()
            if not ws_url:
                return False
            ws = websocket.create_connection(ws_url, timeout=3)
            request_id = self._send(ws, "Page.startScreencast", {
                "format": "jpeg", "quality": 65,
                "maxWidth": 1600, "maxHeight": 900, "everyNthFrame": 2,
            })
            if not _cdp_reply(ws, request_id, 3):
                return False
            ws.settimeout(3)
            self._ws = ws
            socketio.start_background_task(self._read_loop, ws)
            return True
        except Exception:
            if self._ws is ws:
                self._ws = None
            return False
        finally:
            if ws is not self._ws:
                _cdp_close(ws)

    def _read_loop(self, ws):
        from websocket import WebSocketTimeoutException

        last_frame_sent = 0.0
        try:
            while self._ws is ws:
                try:
                    raw = ws.recv()
                except WebSocketTimeoutException:
                    continue  # A static page may produce no frames.
                if not raw or self._ws is not ws:
                    break
                msg = json.loads(raw)
                if msg.get("method") != "Page.screencastFrame":
                    continue
                params = msg.get("params", {})
                data = params.get("data")
                session_id = params.get("sessionId")
                now = time.monotonic()
                if session_id is not None:
                    self._send(ws, "Page.screencastFrameAck", {"sessionId": session_id})
                if data and now - last_frame_sent >= 0.5:
                    socketio.emit("tv_screencast_frame", {"jpeg": data}, room="tv-screencast-viewers")
                    last_frame_sent = now
        except Exception as exc:
            app.logger.warning("CDP screencast ended: %s", type(exc).__name__)
        finally:
            try:
                with self._lifecycle:
                    if self._ws is ws:
                        self._ws = None
                        socketio.emit("tv-screencast-status", {"ok": False}, room="tv-screencast-viewers")
            finally:
                _cdp_close(ws)

    def send_input(self, method, params):
        ws = self._ws
        if ws is None:
            return False
        try:
            self._send(ws, method, params)
            return True
        except Exception:
            return False


_screencast = ScreencastSession()


@socketio.on("tv-screencast-start")
def tv_screencast_start():
    sid = request.sid

    tv_screencast_viewers.add(sid)
    join_room("tv-screencast-viewers")
    ok = _screencast.add_viewer(sid)

    if not ok:
        tv_screencast_viewers.discard(sid)
        leave_room("tv-screencast-viewers")
        _screencast.remove_viewer(sid)

    emit("tv-screencast-status", {"ok": ok})


@socketio.on("tv-active-state-check")
def tv_active_state_check():
    emit("tv_active_state", _last_tv_active_state)


@socketio.on("tv-screencast-stop")
def tv_screencast_stop():
    sid = request.sid

    if sid in tv_screencast_viewers:
        tv_screencast_viewers.discard(sid)
        leave_room("tv-screencast-viewers")
        _screencast.remove_viewer(sid)

    emit("tv-screencast-status", {"ok": True})


@app.route("/tv/screencast/start", methods=["POST"])
def screencast_start():
    ok = _screencast.add_viewer()
    return {"ok": ok}, (200 if ok else 502)


@app.route("/tv/screencast/stop", methods=["POST"])
def screencast_stop():
    _screencast.remove_viewer()
    return {"ok": True}


@app.route("/tv/input/mouse", methods=["POST"])
def tv_input_mouse():
    import os
    import subprocess

    data = request.get_json(silent=True) or {}
    event_type = data.get("type")

    if event_type not in ("mouseMoved", "mousePressed", "mouseReleased"):
        return {"ok": False, "error": "Invalid mouse event"}, 400

    try:
        x = int(data["x"])
        y = int(data["y"])
    except (KeyError, TypeError, ValueError, OverflowError):
        return {"ok": False, "error": "Invalid coordinates"}, 400

    if not (0 <= x < 3840 and 0 <= y < 2160):
        return {"ok": False, "error": "Out of bounds"}, 400

    env = os.environ.copy()
    env["DISPLAY"] = KIOSK_DISPLAY
    env["XAUTHORITY"] = os.environ.get("XAUTHORITY", "/run/user/1000/gdm/Xauthority")

    try:
        subprocess.run(
            ["/usr/bin/xdotool", "mousemove", str(x), str(y)],
            env=env,
            check=True,
            timeout=2,
            capture_output=True,
        )

        if event_type == "mousePressed":
            action = "mousedown"
        elif event_type == "mouseReleased":
            action = "mouseup"
        else:
            action = None

        if action:
            subprocess.run(
                ["/usr/bin/xdotool", action, "1"],
                env=env,
                check=True,
                timeout=2,
                capture_output=True,
            )

    except (OSError, subprocess.SubprocessError) as exc:
        app.logger.error("X11 mouse input failed: %s", exc)
        return {"ok": False, "error": "X11 mouse input failed"}, 502

    return {"ok": True}


@app.route("/tv/input/key", methods=["POST"])
def tv_input_key():
    data = request.get_json(silent=True) or {}
    params = {
        "type": data.get("type", "keyDown"),
        "key": data.get("key", ""),
        "code": data.get("code", ""),
        "text": data.get("text", ""),
    }
    ok = _screencast.send_input("Input.dispatchKeyEvent", params)
    return {"ok": ok}, (200 if ok else 502)


def tv_active_url_loop():
    """
    Опрашивает CDP каждые 2 секунды, определяет, показывает ли ТВ сейчас
    дашборд (localhost:5000) или что-то другое (RuTube/YouTube/Музыка).
    Всегда обновляет _last_tv_active_state (кеш для новых клиентов),
    но рассылает событие tv_active_state по Socket.IO только при реальном
    изменении URL, чтобы не спамить клиентов лишними сообщениями.
    """
    global _last_tv_active_state
    last_url = None
    while True:
        try:
            tabs = _requests.get(f"http://{CDP_HOST}:{CDP_PORT}/json", timeout=3).json()
            pages = [t for t in tabs if t.get("type") == "page"]
            url = pages[0].get("url", "") if pages else ""
        except Exception:
            url = ""
        is_dashboard = url.startswith("http://localhost:5000")
        _last_tv_active_state = {"url": url, "is_dashboard": is_dashboard}
        if url != last_url:
            last_url = url
            socketio.emit("tv_active_state", _last_tv_active_state)
        socketio.sleep(2)


def kiosk_ontop_watch_loop():
    """
    Лёгкий сторож: раз в KIOSK_ONTOP_POLL_SEC секунд проверяет, не
    всплыло ли окно "Дисплей" (xfce4-display-settings) при HDMI hotplug,
    и если да — сразу закрывает его. В остальное время не делает ничего.
    """
    while True:
        try:
            _close_display_settings_popups()
        except Exception:
            pass
        socketio.sleep(KIOSK_ONTOP_POLL_SEC)


if __name__ == "__main__":
    SLIDESHOW_DIR.mkdir(exist_ok=True)
    socketio.start_background_task(sensor_loop)
    socketio.start_background_task(photoframe_loop)
    socketio.start_background_task(tv_active_url_loop)
    socketio.start_background_task(kiosk_ontop_watch_loop)
    socketio.run(app, host="127.0.0.1", port=5000)
