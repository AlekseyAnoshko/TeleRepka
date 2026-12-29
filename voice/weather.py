"""Opt-in, bounded Irkutsk weather facts. No user text leaves the lab."""
from datetime import datetime, timedelta
import json
import math
import os
import re
import time
from urllib.parse import urlencode, urlsplit
from urllib.request import build_opener, ProxyHandler, HTTPRedirectHandler
from zoneinfo import ZoneInfo

UTC_LOCAL = ZoneInfo("Asia/Irkutsk")
ENDPOINT = "https://api.open-meteo.com/v1/forecast"
PARAMS = {
    "latitude": "52.29", "longitude": "104.28",
    "current": "temperature_2m,apparent_temperature,weather_code",
    "daily": "temperature_2m_min,temperature_2m_max,weather_code",
    "timezone": "Asia/Irkutsk", "forecast_days": "2",
    "temperature_unit": "celsius",
}
TIMEOUT = 4
TTL = 600
MAX_BYTES = 64 * 1024
UNAVAILABLE = "Не смогла получить свежие данные о погоде в Иркутске."
_cache = None

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

def intent(text):
    text = " ".join(text.lower().replace("ё", "е").split())
    if not re.search(r"\b(?:погод\w*|прогноз\s+погод\w*|на\s+улице|мороз\w*)\b", text):
        return None
    if re.search(r"\b(?:послезавтра|вчера|недел\w*|месяц\w*|прошл\w*|через\s+\d+)\b", text):
        return "unsupported"
    # Never answer for another named location using the fixed Irkutsk data.
    for location in re.findall(r"\b(?:в|для)\s+([а-я-]+)", text):
        if not re.fullmatch(r"иркутск\w*|городе|данный|ближайшие|это|этом|настоящий", location):
            return "other"
    return "tomorrow" if re.search(r"\bзавтра\b", text) else (
        "today" if re.search(r"\b(?:сегодня|днем|вечером)\b", text) and not re.search(r"\bсейчас\b",text) else "now")

def _fetch():
    proxy = os.environ.get("TELEREPKA_WEATHER_PROXY", "")
    if not proxy:
        raise ValueError("Weather source not configured")
    if proxy == "direct":
        proxies = {}
    else:
        p = urlsplit(proxy)
        if p.scheme != "http" or not p.hostname or not p.port or p.username or p.password or p.query or p.fragment or p.path not in ("","/"):
            raise ValueError("Invalid configured weather proxy")
        proxies = {"https": proxy}
    opener = build_opener(ProxyHandler(proxies), NoRedirect())
    with opener.open(ENDPOINT + "?" + urlencode(PARAMS), timeout=TIMEOUT) as response:
        payload = response.read(MAX_BYTES + 1)
    if len(payload) > MAX_BYTES:
        raise ValueError("Weather response too large")
    result = json.loads(payload)
    if not isinstance(result, dict):
        raise ValueError("Unexpected weather response")
    return result

def _get():
    global _cache
    stamp = time.monotonic()
    if _cache is not None and stamp - _cache[0] < TTL:
        return _cache[1]
    result = _fetch()
    _cache = (stamp, result)
    return result

def _temp(value):
    if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value) or not -100 <= value <= 70:
        raise ValueError("Invalid temperature")
    n = round(value)
    a = abs(n)
    small = ("ноль", "один", "два", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять",
             "десять", "одиннадцать", "двенадцать", "тринадцать", "четырнадцать", "пятнадцать",
             "шестнадцать", "семнадцать", "восемнадцать", "девятнадцать")
    tens = ("", "", "двадцать", "тридцать", "сорок", "пятьдесят", "шестьдесят",
            "семьдесят", "восемьдесят", "девяносто")
    if a < 20:
        words = small[a]
    elif a == 100:
        words = "сто"
    else:
        words = tens[a // 10] + (" " + small[a % 10] if a % 10 else "")
    unit = "градусов" if 11 <= a % 100 <= 14 else (
        "градус" if a % 10 == 1 else "градуса" if a % 10 in (2,3,4) else "градусов")
    sign = "минус " if n < 0 else "плюс " if n > 0 else ""
    return sign + words + " " + unit

def _condition(code):
    if isinstance(code, bool) or not isinstance(code, (int, float)) or not math.isfinite(code) or int(code) != code:
        raise ValueError("Invalid weather code")
    code = int(code)
    if code == 0: return "ясно"
    if code in (1, 2): return "переменная облачность"
    if code == 3: return "пасмурно"
    if code in (45, 48): return "туман"
    if code in (51, 53, 55): return "морось"
    if code in (56, 57, 66, 67): return "переохлаждённые осадки"
    if code in (61, 63, 65, 80, 81, 82): return "дождь"
    if code in (71, 73, 75, 77, 85, 86): return "снег"
    if code in (95, 96, 99): return "гроза"
    raise ValueError("Unrecognized weather code")

def _format(data, period, now):
    if data.get("timezone") != "Asia/Irkutsk":
        raise ValueError("Invalid forecast timezone")
    if period == "now":
        c = data["current"]
        ts = datetime.fromisoformat(c["time"])
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=UTC_LOCAL)
        if not timedelta(minutes=-15) <= now - ts <= timedelta(minutes=90):
            raise ValueError("Current values are stale")
        return (f"В Иркутске сейчас {_temp(c['temperature_2m'])}. "
                f"Ощущается как {_temp(c['apparent_temperature'])}. {_condition(c['weather_code']).capitalize()}.")
    day = now.date() + timedelta(days=period == "tomorrow")
    data = data["daily"]
    i = data["time"].index(day.isoformat())
    low, high = data["temperature_2m_min"][i], data["temperature_2m_max"][i]
    if low > high:
        raise ValueError("Invalid temperature interval")
    label = "завтра" if period == "tomorrow" else "сегодня"
    return (f"В Иркутске {label} минимум {_temp(low)}, максимум {_temp(high)}. "
            f"{_condition(data['weather_code'][i]).capitalize()}.")

def answer(text):
    period = intent(text)
    if period is None:
        return None  # ordinary questions go to Qwen as before
    if period == "unsupported":
        return "Могу сообщить погоду в Иркутске сейчас, на сегодня или завтра."
    if period == "other":
        return "Сейчас у меня есть источник прогноза только для Иркутска."
    try:
        # The provider is only enabled by an explicit local proxy setting.
        return _format(_get(), period, datetime.now(UTC_LOCAL))
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError):
        return UNAVAILABLE
