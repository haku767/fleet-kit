import importlib.machinery
import importlib.util
import io
import json
import pathlib
import subprocess
import tempfile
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


class GhWrapperTests(unittest.TestCase):
    """~/.local/bin/gh as `fleet-token setup` writes it, run with a fake fleet-token and a fake gh."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        t = pathlib.Path(self.tmp.name)
        self.own, self.sys1, self.sys2 = t / "home/.local/bin", t / "sys1", t / "sys2"
        for d in (self.own, self.sys1, self.sys2):
            d.mkdir(parents=True)
        self.token = t / "fleet-token"
        self.exe(self.token, '#!/bin/sh\n[ "$*" = "--app broken" ] && exit 1\necho "token[$*]"\n')
        self.exe(self.own / "gh", load().gh_wrapper(" --app dev", fleet_token=str(self.token)))

    def exe(self, path, text):
        path.write_text(text)
        path.chmod(0o755)

    def fake_gh(self, d, name):
        self.exe(d / "gh", f'#!/bin/sh\necho "{name} $GH_TOKEN $*"\n')

    def gh(self, *args, path=None, **env):
        path = path or [self.own, self.sys1, self.sys2]
        e = {"PATH": ":".join(map(str, path)), **env}   # nothing else: the wrapper needs no tool but sh
        return subprocess.run([str(self.own / "gh"), *args], env=e, capture_output=True, text=True, timeout=20)

    def test_the_app_of_the_setup_and_the_first_gh_outside_its_own_directory(self):
        self.fake_gh(self.sys2, "second")
        r = self.gh("pr", "list", "--json", "a b")
        self.assertEqual(r.stdout, "second token[--app dev] pr list --json a b\n")
        self.fake_gh(self.sys1, "first")   # gh moved: found at the next call, without a new setup
        self.assertEqual(self.gh("x").stdout, "first token[--app dev] x\n")

    def test_a_token_of_the_callers_is_not_kept(self):
        self.fake_gh(self.sys1, "gh")      # a round exports the token it started with; it lasts an hour
        self.assertEqual(self.gh("x", GH_TOKEN="old").stdout, "gh token[--app dev] x\n")

    def test_the_caller_chooses_the_app(self):
        self.fake_gh(self.sys1, "gh")
        self.assertEqual(self.gh("x", FLEET_TOKEN_APP="default").stdout, "gh token[] x\n")
        self.assertEqual(self.gh("x", FLEET_TOKEN_APP="").stdout, "gh token[] x\n")
        self.assertEqual(self.gh("x", FLEET_TOKEN_APP="other").stdout, "gh token[--app other] x\n")

    def test_no_token_and_no_gh(self):
        self.fake_gh(self.sys1, "gh")
        r = self.gh("x", FLEET_TOKEN_APP="broken")
        self.assertEqual((r.returncode, r.stdout), (1, ""))
        (self.sys1 / "gh").unlink()
        r = self.gh("x", path=[self.own, f"{self.own}/../bin", self.sys1])   # itself, under another spelling of its directory
        self.assertEqual(r.returncode, 127)
        self.assertIn("no gh on the PATH", r.stderr)

if __name__ == "__main__":
    unittest.main()
