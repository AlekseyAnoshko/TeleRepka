import unittest
from unittest.mock import Mock,patch
import listener

class ListenerTests(unittest.TestCase):
    def test_normal_question(self):
        client=Mock();client.answer.return_value="Ответ"
        self.assertEqual(listener.answer_question(client,"Что такое VLAN?"),"Ответ")
        client.answer.assert_called_once_with("Что такое VLAN?")
    def test_navigation(self):
        client=Mock()
        with patch.object(listener,'local_action',return_value="Открываю.") as action:
            self.assertEqual(listener.answer_question(client,"Телерепка, открой совещания"),"Открываю.")
            action.assert_called_once_with("Телерепка, открой совещания",enabled=True)
        client.answer.assert_not_called()
    def test_mail_is_denied_without_speaker_auth(self):
        client=Mock()
        with patch.object(listener,'local_action') as action:
            self.assertIn("подтверждения",listener.answer_question(client,"Выгрузи протокол"))
            action.assert_not_called()
        client.answer.assert_not_called()

if __name__=="__main__":unittest.main()
