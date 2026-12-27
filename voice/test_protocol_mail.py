import io
import unittest
import zipfile
from unittest.mock import patch
import protocol_mail as p

class ProtocolTests(unittest.TestCase):
    def setUp(self):
        self.config = patch.multiple(p, SMTP_HOST="smtp.example.invalid",
                                     SENDER="sender@example.invalid",
                                     RECIPIENT="recipient@example.invalid")
        self.config.start()
        self.addCleanup(self.config.stop)
        buf=io.BytesIO()
        with zipfile.ZipFile(buf,"w") as z:
            z.writestr("[Content_Types].xml","<Types/>")
            z.writestr("word/document.xml","<document/>")
        self.raw=buf.getvalue()

    def test_command_allowlist(self):
        for text in ("Телерепка, выгрузи протокол!", "выгрузить протокол",
                     "теле репка, выгрузи протокол"):
            self.assertTrue(p.is_export_command(text))
        for text in ("не выгрузи протокол","выгрузи протокол на другую почту","удали протокол"):
            self.assertFalse(p.is_export_command(text))

    def test_selected_meeting(self):
        self.assertEqual(p.meeting_id(p.BASE+"#meeting/test-id"),"test-id")
        for url in ("https://example.invalid/aux/#meeting/test-id",p.BASE,p.BASE+"#meeting/../../etc/passwd"):
            with self.assertRaises(ValueError):
                p.meeting_id(url)

    def test_mime_envelope(self):
        mail=p.build_message("synthetic",self.raw)
        self.assertEqual(str(mail["From"]),p.SENDER)
        self.assertEqual(str(mail["To"]),p.RECIPIENT)
        self.assertEqual(list(mail.iter_attachments())[0].get_payload(decode=True),self.raw)

    def test_invalid_docx(self):
        with self.assertRaises(ValueError):
            p.build_message("synthetic",b"<html>Login</html>")

    def test_unconfigured_mail(self):
        with patch.object(p,"RECIPIENT",""):
            with self.assertRaises(ValueError):
                p.build_message("synthetic",self.raw)

    def test_export_mocked(self):
        with patch.object(p,"fetch_current_protocol",return_value=("synthetic",self.raw)), patch.object(p,"send_message") as send:
            self.assertIn("отправлен",p.export_protocol("Телерепка, выгрузи протокол"))
            self.assertEqual(send.call_count,1)
            with self.assertRaises(ValueError):
                p.export_protocol("выгрузи протокол на другую почту")
            self.assertEqual(send.call_count,1)

if __name__=="__main__":
    unittest.main()
