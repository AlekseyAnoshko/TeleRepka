import os
import sys
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError
from urllib.parse import parse_qs, urlsplit
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"voice"))
import weather

class WeatherTest(unittest.TestCase):
    def setUp(self):
        weather._cache = None
        self.now = datetime(2026,12,29,12,0,tzinfo=weather.UTC_LOCAL)
        self.data = {"timezone":"Asia/Irkutsk","current":{"time":"2026-12-29T11:45",
                    "temperature_2m":-19.4,"apparent_temperature":-23,"weather_code":3},
                    "daily":{"time":["2026-12-29","2026-12-30"],
                    "temperature_2m_min":[-24,-26],"temperature_2m_max":[-15,-17],
                    "weather_code":[3,71]}}
    def test_intents(self):
        self.assertEqual(weather.intent("Какая погода?"),"now")
        self.assertEqual(weather.intent("Какая погода в Иркутске завтра"),"tomorrow")
        self.assertEqual(weather.intent("погода сегодня в Иркутске"),"today")
        self.assertEqual(weather.intent("Погода в Москве"),"other")
        self.assertEqual(weather.intent("погода на неделю"),"unsupported")
        self.assertIsNone(weather.intent("Что такое ИРНИТУ"))
        self.assertIsNone(weather.intent("Температура в кабинете"))
    def test_format_current(self):
        r=weather._format(self.data,"now",self.now)
        self.assertIn("минус девятнадцать градусов", r)
        self.assertIn("минус двадцать три градуса", r)
        self.assertIn("пасмурно",r.lower())
    def test_format_tomorrow(self):
        r=weather._format(self.data,"tomorrow",self.now)
        self.assertIn("минимум минус двадцать шесть градусов, максимум минус семнадцать градусов. Снег",r)
    def test_spoken_integer_and_units(self):
        for value, expected in [(0,"ноль градусов"),(1,"плюс один градус"),(-2.2,"минус два градуса"),
                                (21,"плюс двадцать один градус"),(-11,"минус одиннадцать градусов"),
                                (-100,"минус сто градусов")]:
            self.assertEqual(weather._temp(value),expected)
            self.assertFalse(any(c.isdigit() for c in weather._temp(value)))
    def test_stale(self):
        self.data["current"]["time"]="2026-12-28T11:45"
        with self.assertRaises(ValueError): weather._format(self.data,"now",self.now)
    def test_invalid(self):
        self.data["current"]["weather_code"]=9999
        with self.assertRaises(ValueError): weather._format(self.data,"now",self.now)
    @patch("weather._fetch",side_effect=URLError("test"))
    def test_failure_does_not_invent(self,f):
        self.assertEqual(weather.answer("погода"),weather.UNAVAILABLE)
        self.assertIsNone(weather.answer("Кто ты?"))
        self.assertEqual(f.call_count,1)
    @patch("weather._fetch")
    def test_cache(self,f):
        f.return_value=self.data
        self.assertEqual(weather._get(),weather._get())
        self.assertEqual(f.call_count,1)
    def test_optin_and_fixed_parameters(self):
        with patch.dict(os.environ,{},clear=True):
            with self.assertRaises(ValueError): weather._fetch()
        with patch.dict(os.environ,{"TELEREPKA_WEATHER_PROXY":"http://proxy.example:4444"},clear=True),patch("weather.build_opener") as op:
            op.return_value.open.return_value.__enter__.return_value.read.return_value=b'{"current":{}}'
            self.assertEqual(weather._fetch(),{"current":{}})
            url=op.return_value.open.call_args.args[0]
            self.assertEqual(urlsplit(url).hostname,"api.open-meteo.com")
            self.assertEqual(parse_qs(urlsplit(url).query)["latitude"],["52.29"])
            self.assertEqual(parse_qs(urlsplit(url).query)["longitude"],["104.28"])
    @patch("weather._fetch")
    def test_other_no_lookup(self,f):
        self.assertIn("только для Иркутска",weather.answer("погода в Москве"))
        self.assertIn("сегодня или завтра",weather.answer("погода на неделю"))
        f.assert_not_called()


class GatewayWeatherTest(unittest.TestCase):
    def test_gateway_routes_weather_and_general(self):
        # The target service already has requests; no network needed for the test.
        from types import SimpleNamespace
        with patch.dict(sys.modules, {"requests": SimpleNamespace()}):
            import gateway_client
            client=gateway_client.Gateway.__new__(gateway_client.Gateway)
            with patch.object(client,"call") as call, patch("weather.answer",return_value="Погода из источника"):
                self.assertEqual(client.answer("погода"),"Погода из источника")
                call.assert_not_called()
            with patch.object(client,"call") as call, patch("weather.answer",return_value=None):
                call.return_value.json.return_value={"choices":[{"message":{"content":"Я Телерепка."}}]}
                self.assertEqual(client.answer("Кто ты?"),"Я Телерепка.")
                self.assertEqual(call.call_args.args,("POST","/chat/completions"))

if __name__=="__main__": unittest.main()
