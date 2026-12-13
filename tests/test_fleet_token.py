import importlib.machinery
import importlib.util
import io
import json
import pathlib
import unittest
import urllib.error
from unittest import mock

DATA = pathlib.Path(__file__).resolve().parent.parent / "src" / "fleet_kit" / "data" / "fleet-token"


def load():
    spec = importlib.util.spec_from_loader("fleet_token", importlib.machinery.SourceFileLoader("fleet_token", str(DATA)))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Answer(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class RetryTests(unittest.TestCase):
    def setUp(self):
        self.ft = load()

    def test_timeouts_are_retried_then_answered(self):
        calls = []

        def urlopen(req, timeout=0):
            calls.append(req.full_url)
            if len(calls) < 3:
                raise urllib.error.URLError("_ssl.c:1064: The handshake operation timed out")
            return Answer(json.dumps({"ok": True}).encode())

        with mock.patch.object(self.ft.urllib.request, "urlopen", urlopen), mock.patch.object(self.ft.time, "sleep") as sleep:
            self.assertEqual(self.ft.api("GET", "/app", "Bearer x"), {"ok": True})
        self.assertEqual(len(calls), 3)
        self.assertEqual([c.args[0] for c in sleep.call_args_list], [2, 5])

    def test_gives_up_after_three(self):
        def urlopen(req, timeout=0):
            raise urllib.error.URLError("timed out")

        with mock.patch.object(self.ft.urllib.request, "urlopen", urlopen), mock.patch.object(self.ft.time, "sleep"):
            with self.assertRaises(urllib.error.URLError):
                self.ft.api("GET", "/app", "Bearer x")

    def test_a_4xx_is_not_retried(self):
        calls = []

        def urlopen(req, timeout=0):
            calls.append(1)
            raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, None)

        with mock.patch.object(self.ft.urllib.request, "urlopen", urlopen), mock.patch.object(self.ft.time, "sleep") as sleep:
            with self.assertRaises(urllib.error.HTTPError):
                self.ft.api("GET", "/app", "Bearer x")
        self.assertEqual(len(calls), 1)
        sleep.assert_not_called()

    def test_a_5xx_is_retried(self):
        calls = []

        def urlopen(req, timeout=0):
            calls.append(1)
            if len(calls) == 1:
                raise urllib.error.HTTPError(req.full_url, 502, "Bad Gateway", {}, None)
            return Answer(b'{"token": "t"}')

        with mock.patch.object(self.ft.urllib.request, "urlopen", urlopen), mock.patch.object(self.ft.time, "sleep"):
            self.assertEqual(self.ft.api("POST", "/x", "Bearer x", b""), {"token": "t"})
        self.assertEqual(len(calls), 2)



class ServiceWaitTests(unittest.TestCase):
    """An account without keys waits for a token service that is restarting."""

    def setUp(self):
        import pathlib as _p, tempfile
        self.ft = load()
        self.conf = _p.Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_the_service_comes_back_after_a_few_seconds(self):
        answers = [None, None, {"token": "t"}]
        slept = []
        served = self.ft.wait_for_service(None, None, self.conf, sleep=slept.append, ask=lambda a, s: answers.pop(0))
        self.assertEqual(served, {"token": "t"})
        self.assertEqual(slept, [1, 1, 1])

    def test_an_account_with_keys_does_not_wait(self):
        (self.conf / "app-id").write_text("1")
        slept = []
        self.assertIsNone(self.ft.wait_for_service(None, None, self.conf, sleep=slept.append, ask=lambda a, s: None))
        self.assertEqual(slept, [])

    def test_a_service_that_stays_away_is_named_in_the_error(self):
        slept = []
        with self.assertRaises(SystemExit) as e:
            self.ft.wait_for_service(None, None, self.conf, wait=5, sleep=slept.append, ask=lambda a, s: None)
        self.assertEqual(len(slept), 5)
        self.assertIn("did not answer for 5 s", str(e.exception))
        self.assertIn("app-id is missing", str(e.exception))

    def test_token_takes_the_answer_of_the_waited_for_service(self):
        with mock.patch.object(self.ft, "from_service", return_value=None), \
             mock.patch.object(self.ft, "wait_for_service", return_value={"token": "late"}):
            self.assertEqual(self.ft.token(), "late")


if __name__ == "__main__":
    unittest.main()
