import io
import unittest
import wave
from unittest.mock import patch, MagicMock
import gateway_client as g

def test_wav():
    f=io.BytesIO()
    with wave.open(f,"wb") as w:
        w.setnchannels(1);w.setsampwidth(2);w.setframerate(16000);w.writeframes(bytes(3200))
    return f.getvalue()

class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.client=g.Gateway(token="test-token")
        self.raw=test_wav()

    def test_loopback_only(self):
        with self.assertRaises(ValueError):g.Gateway("https://example.invalid/v1",token="test-token")
        self.assertFalse(self.client.session.trust_env)
        self.assertEqual(self.client.session.headers["Authorization"],"Bearer test-token")

    def test_asr(self):
        r=MagicMock()
        r.json.return_value={"text":"Что такое VLAN?"}
        with patch.object(self.client,"call",return_value=r) as call:
            self.assertEqual(self.client.transcribe(self.raw),"Что такое VLAN?")
            self.assertEqual(call.call_args.args,("POST","/audio/transcriptions"))
            self.assertEqual(call.call_args.kwargs["data"]["language"],"ru")

    def test_answer(self):
        r=MagicMock()
        r.json.return_value={"choices":[{"message":{"content":"<think>private</think>Виртуальная сеть."}}]}
        with patch.object(self.client,"call",return_value=r) as call:
            self.assertEqual(self.client.answer("Что такое VLAN?"),"Виртуальная сеть.")
            self.assertEqual(call.call_args.kwargs["json"]["model"],g.MODEL)
            self.assertIn("в женском роде",call.call_args.kwargs["json"]["messages"][0]["content"])

    def test_speech(self):
        r=MagicMock();r.iter_content.return_value=[self.raw]
        with patch.object(self.client,"call",return_value=r) as call:
            self.assertEqual(self.client.speech("Здравствуйте","female-operator"),self.raw)
            self.assertEqual(call.call_args.kwargs["json"]["voice"],"female-operator")
            r.close.assert_called_once()

    def test_reject_invalid_audio(self):
        with self.assertRaises(ValueError):g.check_wav(b"<html>error</html>")

    def test_commands_not_executed_by_default(self):
        with patch("requests.Session.post") as post:
            self.assertIn("отключено",g.local_action("Телерепка, открой совещания"))
            self.assertIsNone(g.local_action("выполни произвольную команду"))
            post.assert_not_called()

    def test_hdmi_mock(self):
        with patch("subprocess.run") as run:
            g.play_hdmi(self.raw)
            self.assertIn("--device=alsa_output.platform-sound_hdmi.stereo-fallback",run.call_args.args[0])
            self.assertEqual(len(run.call_args.kwargs["input"]),3200)

if __name__=="__main__":unittest.main()
