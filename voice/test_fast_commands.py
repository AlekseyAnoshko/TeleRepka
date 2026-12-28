import json
import unittest
from unittest.mock import patch,Mock
import fast_commands as f

def result(text,conf=0.99):
    return json.dumps({"text":text,"result":[{"word":w,"conf":conf,"start":i*.2,"end":i*.2+.18} for i,w in enumerate(text.split())]})

class Commands(unittest.TestCase):
    def test_commands(self):
        for phrase,kind in [("совещание","meetings"),("ютюб","youtube"),("яндекс музыка","music"),("начинаем совещание","meetings"),("на главный экран","home"),("вернуть основной экран","home"),("верни основной экран","home")]:
            self.assertEqual(f.event(result(phrase)),kind)
            self.assertEqual(f.event(result("теле репка "+phrase),True),kind)
    def test_wake_only_and_unknown(self):
        self.assertEqual(f.event(result("теле репка"),True),"wake")
        self.assertIsNone(f.event(result("что такое совещание")))
        self.assertIsNone(f.event(result("ютуб [unk]")))
        self.assertIsNone(f.event(result("совещание",0.5)))
        self.assertIsNone(f.event(result("совещание"),True))
    def test_no_spurious_command_after_long_pause(self):
        obj=json.loads(result("теле репка ютюб"))
        obj["result"][2]["start"]=1.2
        obj["result"][2]["end"]=1.5
        self.assertEqual(f.event(json.dumps(obj),True),"wake")
    def test_question_endpoint(self):
        full=32000*2
        audible=json.dumps({"text":"[unk]","result":[{"word":"[unk]","start":0.4,"end":1.1}]})
        self.assertTrue(f.question_endpoint(audible,full))
        self.assertFalse(f.question_endpoint(audible,1000))
        self.assertFalse(f.question_endpoint('{"text":""}',full))
    def test_reject_arbitrary_urls(self):
        with self.assertRaises(KeyError):f.navigate("https://example.com")
    def test_meeting_route(self):
        with patch.object(f.requests,"Session") as s:
            sess=s.return_value.__enter__.return_value
            sess.post.return_value.status_code=200; sess.post.return_value.json.return_value={"ok":True}
            self.assertEqual(f.navigate("meetings"),f.LABELS["meetings"])
            sess.post.assert_called_once_with("http://127.0.0.1:5000/tv/open-meetings",timeout=(3,8),allow_redirects=False)
if __name__=="__main__":unittest.main()
