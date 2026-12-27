"""The worker pool: the file's side (kind pool, workers), what is rendered for a worker, the
token service's two new answers, the dispatcher's look, the worker's round."""
import importlib.machinery
import importlib.util
import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import tomllib
import unittest

from fleet_kit import accounts, model, render, rounds

HERE = pathlib.Path(__file__).resolve().parent
DATA = HERE.parent / "src" / "fleet_kit" / "data"
POOL = (HERE.parent / "examples" / "pool.toml").read_text()


def load(name):
    spec = importlib.util.spec_from_loader(name, importlib.machinery.SourceFileLoader(name, str(DATA / name.replace("_", "-"))))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def errors(text):
    return [str(f) for f in model.check(text, tomllib.loads(text)) if f.level == "error"]


PLAN = 'kind = "pool"\nstacks = ["python-uv"]\nci = "no"\nplan = { name = "myapp-plan", app = "example-fleet-plan", uid = 1220 }'
WITH_PLAN = POOL.replace('kind = "pool"\nstacks = ["python-uv"]\nci = "no"', PLAN, 1)


class PlanBesideThePoolTests(unittest.TestCase):
    """A pool project may have a plan bot: an account that plans in sessions and sets `ready`,
    with an App of its own (the workers hold the fleet's two)."""

    def test_the_file(self):
        self.assertEqual(errors(WITH_PLAN), [])
        for bad in ('plan = { name = "myapp-plan" }', 'plan = { name = "myapp-plan", app = "example-fleet-review" }',
                    'plan = { name = "myapp-plan", app = "example-fleet-dev" }'):
            e = errors(POOL.replace('kind = "pool"\nstacks = ["python-uv"]\nci = "no"', 'kind = "pool"\nstacks = ["python-uv"]\nci = "no"\n' + bad, 1))
            self.assertTrue(any("needs an App of its own" in x for x in e), (bad, e))

    def test_the_render(self):
        files = render.render(tomllib.loads(WITH_PLAN))
        self.assertIn("trusted='example example-fleet-plan[bot]'", files["bots/worker-1.myapp.dev.conf"])
        self.assertIn("trusted='example'", files["bots/worker-1.tools.dev.conf"])
        d = json.loads(files["machines/box/fleet.json"])
        acc = {a["account"]: a for a in d["accounts"]}
        self.assertEqual((acc["myapp-plan"]["kind"], acc["myapp-plan"]["app"], acc["myapp-plan"]["uid"]), ("plan", "example-fleet-plan", 1220))
        self.assertEqual([t for t in d["timers"] if t["account"] == "myapp-plan"], [])   # the pool reviews
        self.assertIn("review_bots=''", files["machines/box/lists.sh"])
        self.assertIn("reviewer='example-fleet-plan[bot]'", files["bots/myapp-plan.conf"])
        self.assertIn("app='example-fleet-dev'", files["bots/myapp-plan.conf"])

    def test_the_ready_label_names_the_pool(self):
        from fleet_kit import labels
        want = {l["name"]: l for l in labels.desired(tomllib.loads(WITH_PLAN), "myapp")}
        self.assertEqual(want["ready"]["description"], "Acceptance criteria set; the pool may build it")
        self.assertEqual(want["next"]["description"], "The ready issue to build first; set by myapp-plan")

    def test_the_token_is_its_own_apps(self):
        td = load("fleet_tokend")
        fleet = td.Fleet(tomllib.loads(WITH_PLAN), getpwnam=lambda n: {"myapp-plan": 1220}[n])
        self.assertEqual(fleet.grant(1220), ("example-fleet-plan", ["myapp"], td.REVIEW))


class FileTests(unittest.TestCase):
    def test_the_example_is_clean(self):
        self.assertEqual([str(f) for f in model.check(POOL, tomllib.loads(POOL))], [])
        self.assertIn("2 of the pool", model.summary(tomllib.loads(POOL)))
        self.assertIn("2 workers", model.summary(tomllib.loads(POOL)))

    def test_a_pool_project_has_no_bots_and_needs_workers_and_apps(self):
        e = errors(POOL.replace('kind = "pool"\nstacks = ["python-uv"]\nci = "no"', 'kind = "pool"\nstacks = ["python-uv"]\nci = "no"\ndev = { name = "myapp-dev" }'))
        self.assertTrue(any("kind pool has no dev bot of its own" in x for x in e), e)
        e = errors(POOL.replace("workers = 2 ", "workers = 0 "))
        self.assertTrue(any("needs a worker pool" in x and "machines.box" in x for x in e), e)
        e = errors(POOL.replace('review = "example-fleet-review"', "#"))
        self.assertTrue(any("needs [apps] dev and review" in x for x in e), e)

    def test_worker_uids_and_names_are_the_pools_own(self):
        e = errors(POOL.replace("worker_uid = 1210", "worker_uid = 999"))
        self.assertTrue(any("machines.box.worker_uid" in x for x in e), e)
        taken = POOL + '\n[guards.box-guard]\nmachine = "box"\napps = ["x"]\nuid = 1211\n'
        self.assertTrue(any("uid 1211 (worker-2)" in x for x in errors(taken)), errors(taken))
        named = POOL + '\n[agents.worker-1]\nmachine = "box"\naccount = "erik"\n'
        self.assertTrue(any("`worker-1` is a guard, an agent or the reviewer already" in x for x in errors(named)), errors(named))

    def test_dispatch_defaults_are_spans(self):
        self.assertTrue(any("defaults.dispatch.every" in x for x in errors(POOL.replace('every = "5m"', 'every = "often"'))))


class RenderTests(unittest.TestCase):
    def setUp(self):
        self.doc = tomllib.loads(POOL)
        self.files = render.render(self.doc)

    def test_a_conf_per_worker_project_and_role(self):
        names = sorted(k for k in self.files if k.startswith("bots/"))
        self.assertEqual(len(names), 2 * 2 * 2)
        dev = self.files["bots/worker-2.myapp.dev.conf"]
        self.assertIn("/etc/fleet/bots/worker-2.myapp.dev.conf", dev.splitlines()[0])
        for line in ("kind='dev'", "project='myapp'", "name='worker-2'", "dir='/srv/worker-2/myapp'", "app='example-fleet-dev'",
                     "trusted='example'"):
            self.assertIn(line, dev)
        # one account builds several projects: each has its own caches
        self.assertIn("UV_CACHE_DIR='/data/worker-2/myapp/uv-cache'", dev)
        self.assertIn("UV_CACHE_DIR='/data/worker-2/tools/uv-cache'", self.files["bots/worker-2.tools.dev.conf"])
        review = self.files["bots/worker-1.tools.review.conf"]
        for line in ("kind='review'", "app='example-fleet-dev'", "reviewer='example-fleet-review[bot]'"):
            self.assertIn(line, review)

    def test_a_fleet_with_a_reviewer_does_not_trust_its_app_in_the_pool(self):
        # a mixed fleet: the reviewer's App is the one a worker holds in the role review
        mixed = POOL.replace('owner = "example"', 'owner = "example"\nreviewer = { name = "fleet-review", machine = "box", uid = 1200 }', 1)
        files = render.render(tomllib.loads(mixed))
        self.assertIn("trusted='example'", files["bots/worker-2.myapp.dev.conf"])

    def test_fleet_json_carries_the_pool(self):
        d = json.loads(self.files["machines/box/fleet.json"])
        self.assertEqual(d["pool"]["workers"], ["worker-1", "worker-2"])
        self.assertEqual(d["pool"]["projects"], ["myapp", "tools"])
        self.assertEqual(d["pool"]["dispatcher"]["account"], "fleet")
        self.assertEqual(d["pool"]["dispatcher"]["every"], "5m")
        acc = {a["account"]: a for a in d["accounts"]}
        self.assertEqual((acc["worker-2"]["kind"], acc["worker-2"]["uid"], acc["worker-2"]["home"], acc["worker-2"]["scratch"]),
                         ("worker", 1211, "/srv/worker-2", "/data/worker-2"))
        self.assertIn({"unit": "worker-round@worker-1.timer", "account": "worker-1", "project": "*"}, d["timers"])
        self.assertIn("workers='worker-1 worker-2'", self.files["machines/box/lists.sh"])
        self.assertIn("pool_projects='myapp tools'", self.files["machines/box/lists.sh"])

    def test_a_machine_without_workers_has_no_pool(self):
        solo = tomllib.loads((HERE.parent / "examples" / "solo.toml").read_text())
        d = json.loads(render.render(solo)["machines/box/fleet.json"])
        self.assertIsNone(d["pool"])
        self.assertNotIn("workers=", render.render(solo)["machines/box/lists.sh"])


class FakeSystemctl:
    def __init__(self):
        self.calls = []

    def __call__(self, args):
        self.calls.append(list(args))
        return ""


class ApplyTests(unittest.TestCase):
    def setUp(self):
        self.doc = tomllib.loads(POOL.replace('family = "nixos"', 'family = "arch"'))
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)

    def test_rounds_installs_the_pool(self):
        sc = FakeSystemctl()
        rounds.apply(self.doc, "box", root=self.root, systemctl=sc)
        for s in ("worker-round", "fleet-dispatch"):
            self.assertEqual((self.root / "usr/local/bin" / s).stat().st_mode & 0o777, 0o755, s)
        timer = (self.root / "etc/systemd/system/fleet-dispatch.timer").read_text()
        self.assertIn("OnUnitActiveSec=5m", timer)
        unit = (self.root / "etc/systemd/system/fleet-dispatch.service").read_text()
        self.assertIn("ReadWritePaths=/var/lib/fleet /srv/agents/status", unit)
        self.assertNotIn("{", unit + timer + (self.root / "etc/systemd/system/worker-round@.service").read_text())
        for unit in ("worker-round@worker-1.timer", "worker-round@worker-2.timer", "fleet-dispatch.timer"):
            self.assertIn(["enable", unit], sc.calls)
        self.assertTrue((self.root / "srv/worker-1/review").is_dir())

    def test_accounts_and_inboxes_for_the_workers(self):
        calls = []
        accounts.apply_accounts(self.doc, "box", root=self.root, run=lambda argv: calls.append(argv),
                                user_exists=lambda u: False, group_exists=lambda g: True)
        add = [c for c in calls if c[0] == "useradd" and c[-1] == "worker-2"]
        self.assertEqual(len(add), 1)
        self.assertIn("1211", add[0])
        self.assertTrue((self.root / "data/worker-2").is_dir())
        acts = accounts.apply_inbox(self.doc, "box", root=self.root, run=lambda argv: None,
                                    user_exists=lambda u: True, group_exists=lambda g: True)
        self.assertTrue(any("inbox/worker-1 " in what for _, what in acts), acts)


class TokendTests(unittest.TestCase):
    def setUp(self):
        self.td = load("fleet_tokend")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = pathlib.Path(self.tmp.name) / "assignments"
        self.dir.mkdir(mode=0o700)
        self.uids = {"worker-1": 1401, "worker-2": 1402}
        self.fleet = self.td.Fleet(tomllib.loads(POOL), getpwnam=self.uids.__getitem__, assignments=self.dir, own_uid=949)

    def test_a_worker_asks_for_its_assignment(self):
        self.assertTrue(self.td.answer(self.fleet, None, 1401, {"what": "assignment"})["error"].startswith("no assignment"))
        a = {"worker": "worker-1", "project": "tools", "role": "review", "since": "2026-01-31T12:00:00Z"}
        (self.dir / "worker-1.json").write_text(json.dumps(a))
        (self.dir / "worker-1.json").chmod(0o600)
        self.assertEqual(self.td.answer(self.fleet, None, 1401, {"what": "assignment"}),
                         {"assignment": {"project": "tools", "role": "review", "since": "2026-01-31T12:00:00Z"}})
        # a dev assignment's item comes along; anything else in its place does not
        for item, out in ((["build", 12], ["build", 12]), (["fix", 9], ["fix", 9]), (["deploy", 1], None), (["build", "12"], None),
                          (["build", 0], None), (["fix", True], None), ("build 12", None), (["build", 12, "x"], None)):
            (self.dir / "worker-1.json").write_text(json.dumps(dict(a, role="dev", item=item, key="12")))
            got = self.td.answer(self.fleet, None, 1401, {"what": "assignment"})["assignment"]
            self.assertEqual(got, dict({"project": "tools", "role": "dev", "since": "2026-01-31T12:00:00Z"}, **({"item": out} if out else {})), item)
        # nobody else learns it, and another worker has none
        self.assertIn("no worker", self.td.answer(self.fleet, None, 4242, {"what": "assignment"})["error"])
        self.assertTrue(self.td.answer(self.fleet, None, 1402, {"what": "assignment"})["error"].startswith("no assignment"))

    def test_the_dispatcher_reads_the_pools_repositories_and_nothing_else(self):
        self.assertEqual(self.fleet.grant(949), ("example-fleet-review", ["myapp", "tools"], self.td.READ))
        self.assertEqual(self.fleet.grant(949, "dev"), ("example-fleet-review", ["myapp", "tools"], self.td.READ))   # no write token by asking
        d = tomllib.loads(POOL)
        d["projects"]["tools"]["paused"] = True
        f = self.td.Fleet(d, getpwnam=self.uids.__getitem__, own_uid=949)
        self.assertEqual(f.grant(949)[1], ["myapp"])
        solo = tomllib.loads((HERE.parent / "examples" / "solo.toml").read_text())
        f = self.td.Fleet(solo, getpwnam=self.uids.__getitem__, own_uid=949)
        self.assertIn("no project of kind pool", f.grant(949))


def issue(n, *labels):
    return {"number": n, "labels": {"nodes": [{"name": l} for l in labels]}}


def pr(n, head="h1", author="example-fleet-dev", closes=(1,), checks="SUCCESS", reviews=(), draft=False, closes_labels=(), mergeable="MERGEABLE"):
    return {"number": n, "isDraft": draft, "headRefOid": head, "mergeable": mergeable, "author": {"login": author},
            "closingIssuesReferences": {"nodes": [issue(i, "ready", *closes_labels) for i in closes]},
            "reviews": {"nodes": [{"databaseId": i, "state": s, "author": {"login": who}, "commit": {"oid": h}} for i, s, who, h in reviews]},
            "commits": {"nodes": [{"commit": {"statusCheckRollup": {"state": checks} if checks else None}}]}}


def repo(issues=(), prs=()):
    return {"issues": {"nodes": list(issues)}, "pullRequests": {"nodes": list(prs)}}


class DemandTests(unittest.TestCase):
    def setUp(self):
        self.fd = load("fleet_dispatch")
        self.demand = lambda r: self.fd.demand(r, "example-fleet-dev", "example-fleet-review")

    def test_a_ready_issue_is_dev_work_unless_marked_or_in_a_pull_request(self):
        d = self.demand(repo([issue(3, "ready"), issue(4, "ready", "live"), issue(5, "ready", "needs-haku"), issue(1, "ready")],
                             [pr(9, closes=(1,), reviews=[(70, "APPROVED", "example-fleet-review", "h1")])]))
        self.assertEqual(d, {"review": [], "dev": [["build", 3]]})

    def test_a_pull_request_without_a_verdict_on_its_head_is_review_work(self):
        d = self.demand(repo(prs=[pr(9)]))
        self.assertEqual(d, {"review": [["review", 9, "h1", "green", 0]], "dev": []})
        # an approval of an older head does not count, a comment on this one is no verdict
        old = [(70, "APPROVED", "example-fleet-review", "h0"), (71, "COMMENTED", "example-fleet-review", "h1")]
        self.assertEqual(self.demand(repo(prs=[pr(9, reviews=old)]))["review"], [["review", 9, "h1", "green", 71]])
        # not: checks running, a draft, another author's, one that closes no issue, another reviewer's approval alone
        for other in (pr(9, checks="PENDING"), pr(9, draft=True), pr(9, author="someone"), pr(9, closes=())):
            self.assertEqual(self.demand(repo(prs=[other]))["review"], [], other)
        self.assertEqual(len(self.demand(repo(prs=[pr(9, reviews=[(70, "APPROVED", "someone", "h1")])]))["review"]), 1)

    def test_red_checks_or_a_change_request_on_the_head_are_fix_work(self):
        self.assertEqual(self.demand(repo(prs=[pr(9, checks="FAILURE")]))["dev"], [["fix", 9, "h1", "red", 0]])
        asked = [(70, "CHANGES_REQUESTED", "example-fleet-review", "h1")]
        d = self.demand(repo(prs=[pr(9, reviews=asked)]))
        self.assertEqual(d, {"review": [], "dev": [["fix", 9, "h1", "green", 70]]})
        # a new head answers the request: the reviewer's turn again
        d = self.demand(repo(prs=[pr(9, head="h2", reviews=asked)]))
        self.assertEqual(d, {"review": [["review", 9, "h2", "green", 0]], "dev": []})
        # marked for the owner: nobody's work
        self.assertEqual(self.demand(repo(prs=[pr(9, checks="FAILURE", closes_labels=("needs-haku",))])), {"review": [], "dev": []})

    def test_a_conflict_with_the_main_branch_is_fix_work_even_when_approved(self):
        ok = [(70, "APPROVED", "example-fleet-review", "h1")]
        d = self.demand(repo(prs=[pr(9, reviews=ok, mergeable="CONFLICTING")]))
        self.assertEqual(d, {"review": [], "dev": [["fix", 9, "h1", "green", 70, "conflict"]]})
        # the same look again is the same item: a round that could not push is not repeated
        again = self.demand(repo(prs=[pr(9, reviews=ok, mergeable="CONFLICTING")]))
        self.assertEqual(self.fd.signature(d["dev"]), self.fd.signature(again["dev"]))
        # it merges, or GitHub does not know yet: no work
        for state in ("MERGEABLE", "UNKNOWN", None):
            self.assertEqual(self.demand(repo(prs=[pr(9, reviews=ok, mergeable=state)])), {"review": [], "dev": []}, state)
        # together with red checks or a change request it is one item
        asked = [(71, "CHANGES_REQUESTED", "example-fleet-review", "h1")]
        d = self.demand(repo(prs=[pr(9, checks="FAILURE", reviews=asked, mergeable="CONFLICTING")]))
        self.assertEqual(d["dev"], [["fix", 9, "h1", "red", 71, "conflict"]])
        # without a verdict on the head it is fix work and review work as before
        d = self.demand(repo(prs=[pr(9, mergeable="CONFLICTING")]))
        self.assertEqual(d, {"review": [["review", 9, "h1", "green", 0]], "dev": [["fix", 9, "h1", "green", 0, "conflict"]]})
        # not: another author's, one marked for the owner
        self.assertEqual(self.demand(repo(prs=[pr(9, author="someone", mergeable="CONFLICTING")]))["dev"], [])
        self.assertEqual(self.demand(repo(prs=[pr(9, reviews=ok, mergeable="CONFLICTING", closes_labels=("needs-haku",))])),
                         {"review": [], "dev": []})
        self.assertIn(" mergeable ", self.fd.QUERY)


class LookTests(unittest.TestCase):
    """One look of the dispatcher over a directory of assignments."""

    T0 = 1769860800   # 2026-01-31T12:00:00Z

    def setUp(self):
        self.fd = load("fleet_dispatch")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name
        self.pool = self.fd.Pool(tomllib.loads(POOL), "box")
        self.repos = {"myapp": repo(), "tools": repo()}
        self.status = {}
        self.state = {}
        self.said = []

    def look(self, at=0, dry_run=False):
        def fetch(project):
            r = self.repos[project]
            if isinstance(r, Exception):
                raise r
            return r
        held, self.state, self.summary = self.fd.look(self.pool, self.dir, self.state, fetch, self.status.get,
                                                      now=self.T0 + at, dry_run=dry_run, say=self.said.append)
        return {w: (a["project"], a["role"]) for w, a in held.items()}

    def file(self, worker):
        with open(os.path.join(self.dir, f"{worker}.json")) as f:
            return json.load(f)

    def end(self, worker, outcome):
        a = self.file(worker)
        self.status[worker] = dict(a, started=a["since"], ended=a["since"], outcome=outcome)

    def test_the_pool_reads_the_file(self):
        self.assertEqual(self.pool.workers, ["worker-1", "worker-2"])
        self.assertEqual(list(self.pool.projects), ["myapp", "tools"])
        self.assertEqual(self.pool.app_of("myapp"), (None, "example-fleet-dev", "example-fleet-review"))
        self.assertEqual(self.pool.stale, 3 * 3600)

    def test_nothing_to_do_nothing_written(self):
        self.assertEqual(self.look(), {})
        self.assertEqual(os.listdir(self.dir), [])
        self.assertEqual(self.summary["workers"], {"worker-1": None, "worker-2": None})

    def test_work_goes_to_free_workers_review_first(self):
        self.repos["myapp"] = repo([issue(3, "ready")], [pr(9)])
        self.assertEqual(self.look(), {"worker-1": ("myapp", "review"), "worker-2": ("myapp", "dev")})
        self.assertEqual(self.file("worker-2"), {"worker": "worker-2", "project": "myapp", "role": "dev", "since": "2026-01-31T12:00:00Z",
                                                 "item": ["build", 3], "key": "3"})
        self.assertEqual(self.summary["workers"]["worker-2"], {"project": "myapp", "role": "dev", "since": "2026-01-31T12:00:00Z", "item": ["build", 3]})
        a = self.file("worker-1")
        self.assertEqual(a, {"worker": "worker-1", "project": "myapp", "role": "review", "since": "2026-01-31T12:00:00Z"})
        self.assertEqual(os.stat(os.path.join(self.dir, "worker-1.json")).st_mode & 0o777, 0o600)
        self.assertEqual(sorted(os.listdir(self.dir)), ["worker-1.json", "worker-2.json"])   # no temporary file left
        # the same look again changes nothing: both are at work
        self.assertEqual(self.look(60), {"worker-1": ("myapp", "review"), "worker-2": ("myapp", "dev")})
        self.assertEqual(self.file("worker-1")["since"], "2026-01-31T12:00:00Z")

    def test_more_work_than_workers_waits(self):
        self.repos["myapp"] = repo([issue(3, "ready")], [pr(9)])
        self.repos["tools"] = repo([issue(1, "ready")])
        self.look()
        self.assertEqual(self.summary["waiting"], [{"project": "tools", "role": "dev", "items": 1}])
        # worker-2's round ends with a pull request: the assignment goes, the one that waited is next
        self.end("worker-2", "built")
        self.repos["myapp"] = repo([issue(3, "ready")], [pr(9), pr(10, closes=(3,), checks="PENDING")])
        self.assertEqual(self.look(600), {"worker-1": ("myapp", "review"), "worker-2": ("tools", "dev")})

    def test_an_assignment_is_one_round_and_idle_work_waits_for_news(self):
        self.repos["myapp"] = repo([issue(3, "ready")])
        self.assertEqual(self.look(), {"worker-1": ("myapp", "dev")})
        self.assertEqual(self.look(300), {"worker-1": ("myapp", "dev")})      # not ended: stays
        self.end("worker-1", "idle")                                           # the round found nothing it may build
        self.assertEqual(self.look(600), {})
        self.assertFalse(os.path.exists(os.path.join(self.dir, "worker-1.json")))
        self.assertTrue(any("nothing new since the round that ended idle" in s for s in self.said))
        self.assertEqual(self.look(900), {})
        self.repos["myapp"] = repo([issue(3, "ready"), issue(4, "ready")])     # something new on GitHub
        self.assertEqual(self.look(1200), {"worker-1": ("myapp", "dev"), "worker-2": ("myapp", "dev")})
        self.assertEqual((self.file("worker-1")["item"], self.file("worker-2")["item"]), (["build", 3], ["build", 4]))   # 3 again where it was

    def test_dev_work_is_handed_out_per_item(self):
        self.repos["myapp"] = repo([issue(3, "ready"), issue(4, "ready"), issue(5, "ready")])
        self.assertEqual(self.look(), {"worker-1": ("myapp", "dev"), "worker-2": ("myapp", "dev")})
        self.assertEqual((self.file("worker-1")["item"], self.file("worker-2")["item"]), (["build", 3], ["build", 4]))
        self.assertEqual(self.summary["waiting"], [{"project": "myapp", "role": "dev", "items": 1}])
        # the same look again: both at work, nothing handed out twice
        self.look(60)
        self.assertEqual((self.file("worker-1")["item"], self.file("worker-2")["item"]), (["build", 3], ["build", 4]))
        # worker-1 built 3: it gets the next item, 4 stays worker-2's
        self.end("worker-1", "built")
        self.repos["myapp"] = repo([issue(3, "ready"), issue(4, "ready"), issue(5, "ready")], [pr(10, closes=(3,), checks="PENDING")])
        self.look(300)
        self.assertEqual((self.file("worker-1")["item"], self.file("worker-2")["item"]), (["build", 5], ["build", 4]))

    def test_an_issue_is_never_two_workers_at_once(self):
        self.repos["myapp"] = repo([issue(3, "ready")])
        self.assertEqual(self.look(), {"worker-1": ("myapp", "dev")})
        # its pull request is there and red before the builder's round has ended: the fix waits for it
        self.repos["myapp"] = repo([issue(3, "ready")], [pr(10, closes=(3,), checks="FAILURE", draft=True)])
        self.assertEqual(self.look(60), {"worker-1": ("myapp", "dev")})
        self.end("worker-1", "built")
        self.assertEqual(self.look(300), {"worker-1": ("myapp", "dev")})        # and goes to the worker that built it
        self.assertEqual((self.file("worker-1")["item"], self.file("worker-1")["key"]), (["fix", 10], "3"))
        # two pull requests for one issue: one at a time
        self.end("worker-1", "fix-pushed")
        self.repos["myapp"] = repo([issue(3, "ready")], [pr(10, head="h2", closes=(3,), checks="FAILURE", draft=True),
                                                         pr(11, closes=(3,), checks="FAILURE", draft=True)])
        self.assertEqual(self.look(600), {"worker-1": ("myapp", "dev")})

    def test_fixes_before_builds_and_next_first(self):
        self.pool.workers.append("worker-3")
        self.repos["myapp"] = repo([issue(3, "ready"), issue(4, "ready", "next"), issue(5, "ready")],
                                   [pr(10, closes=(1,), checks="FAILURE", draft=True)])
        self.look()
        self.assertEqual([self.file(f"worker-{n}")["item"] for n in (1, 2, 3)], [["fix", 10], ["build", 4], ["build", 3]])
        self.assertEqual(self.summary["waiting"], [{"project": "myapp", "role": "dev", "items": 1}])

    def test_the_projects_take_turns(self):
        self.repos["myapp"] = repo([issue(3, "ready"), issue(4, "ready")])
        self.repos["tools"] = repo([issue(1, "ready")])
        self.assertEqual(self.look(), {"worker-1": ("myapp", "dev"), "worker-2": ("tools", "dev")})
        self.assertEqual(self.summary["waiting"], [{"project": "myapp", "role": "dev", "items": 1}])
        # what a project holds counts: with myapp's first item still in work, a free worker goes to tools
        self.end("worker-2", "built")
        self.repos["tools"] = repo([issue(1, "ready"), issue(2, "ready")], [pr(7, closes=(1,), checks="PENDING")])
        self.assertEqual(self.look(300), {"worker-1": ("myapp", "dev"), "worker-2": ("tools", "dev")})
        self.assertEqual(self.file("worker-2")["item"], ["build", 2])

    def test_an_item_whose_round_found_nothing_waits_while_the_others_go_on(self):
        self.repos["myapp"] = repo([issue(3, "ready"), issue(4, "ready")])
        self.look()
        self.end("worker-1", "idle")                                           # 3: its ready is not a trusted actor's, say
        self.assertEqual(self.look(300), {"worker-2": ("myapp", "dev")})
        self.assertTrue(any("myapp dev build 3: nothing new since the round that ended idle" in s for s in self.said))
        self.end("worker-2", "offline")                                        # 4 could not work: again, same worker
        self.assertEqual(self.look(600), {"worker-2": ("myapp", "dev")})
        self.assertEqual(self.file("worker-2")["item"], ["build", 4])

    def test_an_assignment_without_an_item_holds_the_projects_dev_work(self):
        self.repos["myapp"] = repo([issue(3, "ready"), issue(4, "ready")], [pr(9)])
        with open(os.path.join(self.dir, "worker-1.json"), "w") as f:         # an older dispatcher wrote it
            json.dump({"worker": "worker-1", "project": "myapp", "role": "dev", "since": "2026-01-31T11:55:00Z"}, f)
        self.assertEqual(self.look(), {"worker-1": ("myapp", "dev"), "worker-2": ("myapp", "review")})
        self.status["worker-1"] = dict(self.file("worker-1"), ended="2026-01-31T12:01:00Z", outcome="built")
        self.status["worker-2"] = dict(self.file("worker-2"), ended="2026-01-31T12:01:00Z", outcome="approved")
        self.repos["myapp"] = repo([issue(3, "ready"), issue(4, "ready")])
        self.assertEqual(self.look(300), {"worker-1": ("myapp", "dev"), "worker-2": ("myapp", "dev")})
        self.assertIn("item", self.file("worker-1"))
        # an item that is none: the file is no assignment
        with open(os.path.join(self.dir, "worker-2.json"), "w") as f:
            json.dump({"worker": "worker-2", "project": "myapp", "role": "dev", "since": "2026-01-31T12:05:00Z", "item": ["deploy", 4], "key": "4"}, f)
        self.look(360)
        self.assertEqual(self.file("worker-2")["item"], ["build", 4])
        self.assertEqual(self.file("worker-2")["since"], "2026-01-31T12:06:00Z")

    def test_an_issues_entry_is_forgotten_after_a_while(self):
        self.repos["myapp"] = repo([issue(3, "ready")])
        self.look()
        self.end("worker-1", "built")
        self.repos["myapp"] = repo()
        self.look(300)
        self.assertIn("myapp/dev#3", self.state["last"])
        self.look(300 + self.fd.FORGET + 1)
        self.assertNotIn("myapp/dev#3", self.state["last"])

    def test_work_the_owner_gives_back_after_a_mark_is_handed_out_again(self):
        self.repos["myapp"] = repo([issue(3, "ready")])
        self.assertEqual(self.look(), {"worker-1": ("myapp", "dev")})
        self.repos["myapp"] = repo([issue(3, "ready", "needs-haku")])           # the round marked it for the owner
        self.end("worker-1", "stuck")
        self.assertEqual(self.look(300), {})
        self.assertEqual(self.look(600), {})
        self.repos["myapp"] = repo([issue(3, "ready")])                         # the owner took the mark off
        self.assertEqual(self.look(900), {"worker-1": ("myapp", "dev")})

    def test_a_stuck_round_whose_mark_never_landed_is_not_repeated(self):
        self.repos["myapp"] = repo([issue(3, "ready")])
        self.assertEqual(self.look(), {"worker-1": ("myapp", "dev")})
        self.end("worker-1", "stuck")                                          # the label could not be set
        self.assertEqual(self.look(300), {})
        self.assertEqual(self.look(600), {})

    def test_a_round_that_could_not_work_is_tried_again_by_the_same_worker(self):
        self.repos["tools"] = repo([issue(1, "ready")])
        self.pool.workers.reverse()                                            # worker-2 is asked first
        self.assertEqual(self.look(), {"worker-2": ("tools", "dev")})
        self.pool.workers.reverse()
        self.end("worker-2", "offline")
        self.assertEqual(self.look(300), {"worker-2": ("tools", "dev")})       # its clone and worktrees are there
        self.assertEqual(self.file("worker-2")["since"], "2026-01-31T12:05:00Z")

    def test_a_review_goes_to_another_worker_than_the_builder(self):
        self.repos["myapp"] = repo([issue(3, "ready")])
        self.assertEqual(self.look(), {"worker-1": ("myapp", "dev")})
        self.end("worker-1", "built")
        self.repos["myapp"] = repo([issue(3, "ready")], [pr(10, closes=(3,))])
        self.assertEqual(self.look(300), {"worker-2": ("myapp", "review")})

    def test_stale_and_foreign_files_are_taken_back(self):
        self.repos["myapp"] = repo([issue(3, "ready")])
        self.look()
        with open(os.path.join(self.dir, "worker-9.json"), "w") as f:
            json.dump({"worker": "worker-9", "project": "myapp", "role": "dev", "since": "2026-01-31T12:00:00Z"}, f)
        self.assertEqual(self.look(3 * 3600 + 1), {"worker-1": ("myapp", "dev")})   # taken back, then handed out anew
        self.assertEqual(self.file("worker-1")["since"], "2026-01-31T15:00:01Z")
        self.assertFalse(os.path.exists(os.path.join(self.dir, "worker-9.json")))
        # a project that left the pool (paused): its worker is free again
        del self.pool.projects["myapp"]
        self.assertEqual(self.look(3 * 3600 + 60), {})

    def test_a_status_of_an_older_assignment_does_not_end_the_new_one(self):
        self.repos["myapp"] = repo([issue(3, "ready")])
        self.look()
        self.status["worker-1"] = {"worker": "worker-1", "project": "myapp", "role": "dev", "since": "2026-01-31T11:00:00Z",
                                   "ended": "2026-01-31T11:30:00Z", "outcome": "built"}
        self.assertEqual(self.look(300), {"worker-1": ("myapp", "dev")})
        self.assertEqual(self.file("worker-1")["since"], "2026-01-31T12:00:00Z")

    def test_github_down_for_one_project_leaves_the_others(self):
        self.repos["myapp"] = OSError("no route")
        self.repos["tools"] = repo([issue(1, "ready")])
        self.assertEqual(self.look(), {"worker-1": ("tools", "dev")})
        self.assertTrue(any(n.startswith("myapp: GitHub did not answer") for n in self.summary["notes"]))

    def test_dry_run_writes_nothing(self):
        self.repos["myapp"] = repo([issue(3, "ready")])
        self.assertEqual(self.look(dry_run=True), {"worker-1": ("myapp", "dev")})
        self.assertEqual(os.listdir(self.dir), [])


@unittest.skipUnless(shutil.which("jq"), "worker-round needs jq")
class WorkerRoundTests(unittest.TestCase):
    """worker-round with a home of its own: fleet-token, bot-round and bot-review are stand-ins
    in its ~/.local/bin, the first directory of the script's PATH."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        t = pathlib.Path(self.tmp.name)
        self.home, self.agents = t / "home", t / "agents"
        (self.home / ".local/bin").mkdir(parents=True)
        (self.agents / "status").mkdir(parents=True)
        self.calls = t / "calls"
        self.assignment = t / "assignment"
        fakes = {
            "fleet-token": f'echo "fleet-token $*" >> {self.calls}\n[ "$1" = assignment ] || exit 0\n[ -f {self.assignment} ] && cat {self.assignment} || {{ echo "no assignment" >&2; exit 1; }}\n',
            "bot-round": f'echo "bot-round $*" >> {self.calls}\nprintf \'{{"started":"9999","outcome":"built"}}\' > {self.agents}/status/worker-1-round.json\n',
            "bot-review": f'echo "bot-review $*" >> {self.calls}\nexit 7\n',
        }
        for name, body in fakes.items():
            f = self.home / ".local/bin" / name
            f.write_text("#!/bin/sh\n" + body)
            f.chmod(0o755)
        script = rounds.data("worker-round").replace("agents_dir=/srv/agents", f"agents_dir={self.agents}")
        self.script = f'id() {{ echo worker-1; }}\ngetent() {{ echo "worker-1:x:1:1::{self.home}:/bin/sh"; }}\n' + script

    def run_round(self, *args):
        return subprocess.run(["sh", "-c", self.script, "worker-round", *args], capture_output=True, text=True)

    def said(self):
        return self.calls.read_text().splitlines() if self.calls.exists() else []

    def status(self):
        return json.loads((self.agents / "status/worker-1-worker.json").read_text())

    def test_no_assignment_nothing_runs(self):
        r = self.run_round()
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))
        self.assertEqual(self.said(), ["fleet-token assignment"])
        self.assertFalse((self.agents / "status/worker-1-worker.json").exists())

    def test_a_dev_assignment_runs_one_round(self):
        self.assignment.write_text("myapp dev 2026-01-31T12:00:00Z\n")
        r = self.run_round()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.said(), ["fleet-token assignment", "fleet-token setup", "bot-round --project myapp"])
        st = self.status()
        self.assertEqual((st["worker"], st["project"], st["role"], st["since"], st["outcome"], st["rc"]),
                         ("worker-1", "myapp", "dev", "2026-01-31T12:00:00Z", "built", "0"))
        self.assertTrue(st["ended"] >= st["started"])
        # the timer fires again before the dispatcher looked: the same assignment is not worked twice
        self.run_round()
        self.assertEqual(self.said().count("bot-round --project myapp"), 1)
        # a new assignment of the same work (a later since) is a new round
        self.assignment.write_text("myapp dev 2026-01-31T12:10:00Z\n")
        self.run_round()
        self.assertEqual(self.said().count("bot-round --project myapp"), 2)

    def test_a_dev_assignment_with_an_item_runs_a_round_for_that_item(self):
        self.assignment.write_text("myapp dev 2026-01-31T12:00:00Z build 12\n")
        self.assertEqual(self.run_round().returncode, 0)
        self.assignment.write_text("myapp dev 2026-01-31T12:10:00Z fix 9\n")
        self.run_round()
        self.run_round()   # worked once
        self.assertEqual([c for c in self.said() if c.startswith("bot-round")],
                         ["bot-round --project myapp --only build 12", "bot-round --project myapp --only fix 9"])
        self.assertEqual(self.status()["outcome"], "built")
        for bad in ("deploy 3", "build", "build 3x", "fix -1"):
            self.assignment.write_text(f"myapp dev 2026-01-31T12:20:00Z {bad}\n")
            self.assertEqual(self.run_round().returncode, 2, bad)
        self.assertEqual(len([c for c in self.said() if c.startswith("bot-round")]), 2)

    def test_a_round_that_dies_ends_the_assignment_as_failed(self):
        self.assignment.write_text("tools review 2026-01-31T12:00:00Z\n")
        r = self.run_round()
        self.assertEqual(r.returncode, 7)
        self.assertIn("bot-review --project tools", self.said())
        st = self.status()
        self.assertEqual((st["role"], st["outcome"], st["rc"]), ("review", "failed", "7"))
        self.assertIn("ended", st)

    def test_a_round_that_dies_in_the_middle_of_its_work_is_failed_too(self):
        # the round wrote what it works on (`status_write now`) and was killed: no outcome follows
        for role, word, f in (("dev", "build", "worker-1-round.json"), ("dev", "fix", "worker-1-round.json"),
                              ("review", "review", "worker-1-myapp-review.json")):
            body = f'printf \'{{"started":"9999","outcome":"{word}"}}\' > {self.agents}/status/{f}\nkill -9 $$\n'
            for name in ("bot-round", "bot-review"):
                (self.home / ".local/bin" / name).write_text("#!/bin/sh\n" + body)
            self.assignment.write_text(f"myapp {role} 2026-01-31T12:0{len(word)}:00Z\n")   # a new assignment each time
            self.assertEqual(self.run_round().returncode, 137, word)
            st = self.status()
            self.assertEqual((st["role"], st["outcome"], st["rc"]), (role, "failed", "137"), word)

    def test_a_role_without_a_round_and_a_bad_project(self):
        self.assignment.write_text("myapp deploy 2026-01-31T12:00:00Z\n")
        r = self.run_round()
        self.assertEqual(r.returncode, 3)
        self.assertEqual(self.status()["outcome"], "failed")
        self.assignment.write_text("../x dev 2026-01-31T12:00:00Z\n")
        self.assertEqual(self.run_round().returncode, 2)

    def test_scripts_parse(self):
        for s in ("worker-round", "bot-round", "bot-review"):
            self.assertEqual(subprocess.run(["sh", "-n"], input=rounds.data(s), capture_output=True, text=True).returncode, 0, s)


@unittest.skipUnless(shutil.which("jq"), "bot-round needs jq")
class ResumeAfterMarkTests(unittest.TestCase):
    """Step 1c of bot-round on its own: the lines between its heading and step 2's, with gh as a
    stand-in that answers the issue's state and the timeline's last needs-haku event."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.t = pathlib.Path(self.tmp.name)
        (self.t / "work").mkdir()
        (self.t / "bin").mkdir()
        text = rounds.data("bot-round")
        self.step = text[text.index("# 1c. "):text.index("# 2. a first attempt")]
        self.assertIn("state_set $n attempts 0", self.step)

    def run_step(self, labels, events, state="attempts=1\nbranch=worker-1/issue-3\naborted=stuck\n", issue_state="OPEN"):
        (self.t / "work/3.state").write_text(state.replace("\\n", "\n"))
        view = json.dumps({"state": issue_state, "labels": [{"name": l} for l in labels]})
        timeline = json.dumps([[{"event": e, "label": {"name": "needs-haku"}, "actor": {"login": who}} for e, who in events]])
        (self.t / "view.json").write_text(view)
        (self.t / "timeline.json").write_text(timeline)
        gh = self.t / "bin/gh"
        gh.write_text(f"""#!/bin/sh
case "$1 $2" in
"issue view") while [ $# -gt 1 ]; do [ "$1" = --jq ] && exec jq -r "$2" {self.t}/view.json; shift; done ;;
"api repos/o/r/issues/3/timeline") exec cat {self.t}/timeline.json ;;
esac
exit 1
""")
        gh.chmod(0o755)
        head = f"""set -eu
PATH={self.t}/bin:$PATH work={self.t}/work repo=o/r logfile={self.t}/log trusted='owner example-fleet-review[bot]'
say() {{ echo "$*"; }}
state_get() {{ sed -n "s/^$2=//p" "$work/$1.state" 2>/dev/null | tail -1; }}
state_set() {{ printf '%s=%s\\n' "$2" "$3" >> "$work/$1.state"; }}
"""
        r = subprocess.run(["sh", "-c", head + self.step + 'echo "aborted=[$(state_get 3 aborted)] attempts=[$(state_get 3 attempts)]"'],
                           capture_output=True, text=True, cwd=self.t)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_the_owner_took_the_mark_off(self):
        out = self.run_step(["ready"], [("labeled", "example-fleet-dev[bot]"), ("unlabeled", "example-fleet-review[bot]")])
        self.assertIn("aborted=[] attempts=[0]", out)
        self.assertIn("took needs-haku off", out)

    def test_still_marked_or_not_ready_or_closed(self):
        marked = [("labeled", "example-fleet-dev[bot]")]
        off = marked + [("unlabeled", "owner")]
        self.assertIn("aborted=[stuck] attempts=[1]", self.run_step(["ready", "needs-haku"], marked))
        self.assertIn("aborted=[stuck] attempts=[1]", self.run_step([], off))
        self.assertIn("aborted=[stuck] attempts=[1]", self.run_step(["ready", "live"], off))
        self.assertIn("aborted=[stuck] attempts=[1]", self.run_step(["ready"], off, issue_state="CLOSED"))

    def test_a_mark_that_never_landed_or_a_stranger(self):
        self.assertIn("aborted=[stuck] attempts=[1]", self.run_step(["ready"], []))
        out = self.run_step(["ready"], [("labeled", "example-fleet-dev[bot]"), ("unlabeled", "someone")])
        self.assertIn("aborted=[stuck] attempts=[1]", out)
        self.assertIn("not trusted", out)

    def test_an_issue_with_a_pull_request_is_the_fix_rounds_business(self):
        out = self.run_step(["ready"], [("labeled", "x"), ("unlabeled", "owner")], state="attempts=1\naborted=stuck\npr=9\n")
        self.assertIn("aborted=[stuck] attempts=[1]", out)


@unittest.skipUnless(shutil.which("jq"), "bot-round needs jq")
class OnlyTests(unittest.TestCase):
    """bot-round --only: the tidy loop (which pull request gets the fix round) and the choice of
    the issue to build, each on its own with gh as a stand-in."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.t = pathlib.Path(self.tmp.name)
        (self.t / "work").mkdir()
        (self.t / "bin").mkdir()
        self.text = rounds.data("bot-round")
        timeline = json.dumps([[{"event": "labeled", "label": {"name": "ready"}, "actor": {"login": "owner"}}]])
        (self.t / "timeline.json").write_text(timeline)
        gh = self.t / "bin/gh"
        gh.write_text(f"""#!/bin/sh
case "$1 $2 $*" in
"pr view "*headRefOid*) echo "h1 APPROVED CONFLICTING" ;;
"pr view "*) echo OPEN ;;
"pr list "*) ;;
"issue list "*) printf '3\\n4\\n' ;;
"api repos/o/r/commits/"*) echo OK ;;
"api repos/o/r/issues/"*) cat {self.t}/timeline.json ;;
*) exit 1 ;;
esac
""")
        gh.chmod(0o755)
        self.head = f"""set -eu
PATH={self.t}/bin:$PATH work={self.t}/work repo=o/r logfile={self.t}/log log={self.t} trusted='owner' main=main max=2
for_project=myapp guard= inbox= owner=owner name=worker-1 outcome=running what=
say() {{ echo "$*"; }}
state_get() {{ sed -n "s/^$2=//p" "$work/$1.state" 2>/dev/null | tail -1; }}
state_set() {{ printf '%s=%s\\n' "$2" "$3" >> "$work/$1.state"; }}
"""

    def run_part(self, start, end, only, tail):
        part = self.text[self.text.index(start):self.text.index(end)]
        kind, _, n = only.partition(" ")
        r = subprocess.run(["sh", "-c", self.head + f"only={kind} only_n={n}\n" + part + tail], capture_output=True, text=True, cwd=self.t)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_the_arguments(self):
        for bad in (["--only"], ["--only", "deploy", "3"], ["--only", "build"], ["--only", "fix", "x"], ["--project", "p", "--only", "build", "3x"]):
            r = subprocess.run(["sh", "-c", self.text, "bot-round", *bad], capture_output=True, text=True)
            self.assertEqual(r.returncode, 2, bad)
            self.assertIn("--only", r.stderr, bad)

    def fix(self, only):
        for n, pr_n in ((3, 10), (5, 11)):
            (self.t / f"work/{n}.state").write_text(f"attempts=1\nbranch=worker-1/issue-{n}\npr={pr_n}\n")
        return self.run_part("# 1. tidy:", "# 1b. the fix round", only, 'echo "fixn=[$fixn] busy=[$(state_get 3 busy)$(state_get 5 busy)]"')

    def test_only_the_named_pull_request_gets_the_fix_round(self):
        self.assertIn("fixn=[3] busy=[yesyes]", self.fix(""))          # a dev bot's round: the first that needs one
        self.assertIn("fixn=[5] busy=[yesyes]", self.fix("fix 11"))
        self.assertIn("fixn=[3]", self.fix("fix 10"))
        self.assertIn("fixn=[] busy=[yesyes]", self.fix("fix 12"))      # not this account's, or gone
        self.assertIn("fixn=[] busy=[yesyes]", self.fix("build 4"))

    def test_a_round_for_a_fix_builds_nothing(self):
        out = self.run_part("# a round for one pull request that found nothing", "# 1c. ", "fix 11", "echo not-reached")
        self.assertIn("needs no fix round here", out)
        self.assertNotIn("not-reached", out)
        self.assertIn("not-reached", self.run_part("# a round for one pull request that found nothing", "# 1c. ", "build 4", "echo not-reached"))
        self.assertIn("not-reached", self.run_part("# a round for one pull request that found nothing", "# 1c. ", "", "echo not-reached"))

    def build(self, only, busy=0, state=None):
        for n in range(busy):   # worktrees whose pull request still needs a dev round: they hold a slot
            (self.t / f"work/{90 + n}").mkdir(exist_ok=True)
            (self.t / f"work/{90 + n}.state").write_text(f"attempts=1\npr={70 + n}\nbusy=yes\n")
        if state:
            (self.t / "work" / state[0]).write_text(state[1])
        return self.run_part("# 2. a first attempt", "n=$pick\nsize=", only, 'echo "pick=[$pick]"')

    def test_only_the_named_issue_is_built(self):
        self.assertIn("pick=[3]", self.build(""))
        self.assertIn("pick=[4]", self.build("build 4"))
        out = self.build("build 9")                                     # not ready any more
        self.assertIn("no ready issue to build (asked for #9", out)
        self.assertNotIn("pick=", out)

    def test_busy_worktrees_do_not_hold_an_assigned_item_back(self):
        self.assertIn("2 of 2 worktrees busy", self.build("", busy=2))
        self.assertIn("pick=[4]", self.build("build 4", busy=2))

    def test_a_second_attempt_only_of_the_named_issue(self):
        left = ("3.state", "attempts=1\nbranch=worker-1/issue-3\n")
        self.assertIn("pick=[3]", self.build("", state=left))
        self.assertIn("pick=[3]", self.build("build 3", state=left))
        self.assertIn("pick=[4]", self.build("build 4", state=left))


@unittest.skipUnless(shutil.which("jq"), "bot-round needs jq")
class ReviewWithoutDecisionTests(unittest.TestCase):
    """The tidy loop in a repository whose ruleset requires no review: GitHub's reviewDecision is
    empty there, the reviews themselves say whether one asks for changes."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.t = pathlib.Path(self.tmp.name)
        (self.t / "work").mkdir()
        (self.t / "bin").mkdir()
        text = rounds.data("bot-round")
        fn = text[text.index("asking_review() {"):]
        self.fn = fn[:fn.index("\n}\n") + 3]
        self.part = text[text.index("# 1. tidy:"):text.index("# 1b. the fix round")]

    def run_tidy(self, reviews, decision="NONE", state=""):
        """`reviews`: (id, who, state, commit) in GitHub's order, as two pages."""
        rows = [{"id": i, "user": {"login": who}, "state": st, "commit_id": c} for i, who, st, c in reviews]
        (self.t / "reviews.json").write_text(json.dumps([rows[:1], rows[1:]]))
        (self.t / "work/3.state").write_text("attempts=1\nbranch=worker-1/issue-3\npr=10\n" + state)
        gh = self.t / "bin/gh"
        gh.write_text(f"""#!/bin/sh
case "$1 $2 $*" in
"pr view "*headRefOid*) echo "h2 {decision} MERGEABLE" ;;
"pr view "*) echo OPEN ;;
"api repos/o/r/commits/"*) echo OK ;;
"api repos/o/r/pulls/10/reviews "*) cat {self.t}/reviews.json ;;
*) exit 1 ;;
esac
""")
        gh.chmod(0o755)
        head = f"""set -eu
PATH={self.t}/bin:$PATH work={self.t}/work repo=o/r logfile={self.t}/log log={self.t} main=main only=fix only_n=10
name=worker-1 outcome=running what=
say() {{ echo "$*"; }}
state_get() {{ sed -n "s/^$2=//p" "$work/$1.state" 2>/dev/null | tail -1; }}
state_set() {{ printf '%s=%s\\n' "$2" "$3" >> "$work/$1.state"; }}
{self.fn}"""
        r = subprocess.run(["sh", "-c", head + self.part + 'echo "fixn=[$fixn] fixreview=[$fixreview] why=[${fixwhy:-}]"'],
                           capture_output=True, text=True, cwd=self.t)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_a_review_asking_for_changes_gets_its_fix_round_without_a_decision(self):
        out = self.run_tidy([(7, "example-fleet-review[bot]", "CHANGES_REQUESTED", "h2")])
        self.assertIn("fixn=[3] fixreview=[7] why=[has a review asking for changes]", out)
        self.assertIn("the reviews say CHANGES_REQUESTED", out)
        # with the decision GitHub gives where a ruleset requires the review: the same round
        out = self.run_tidy([(7, "example-fleet-review[bot]", "CHANGES_REQUESTED", "h2")], decision="CHANGES_REQUESTED")
        self.assertIn("fixn=[3] fixreview=[7]", out)

    def test_answered_once_and_only_on_this_head(self):
        asked = [(7, "example-fleet-review[bot]", "CHANGES_REQUESTED", "h2")]
        self.assertIn("fixn=[] ", self.run_tidy(asked, state="fixed_review=7\n"))
        out = self.run_tidy([(7, "example-fleet-review[bot]", "CHANGES_REQUESTED", "h1")])   # the push that made h2 answered it
        self.assertIn("fixn=[] ", out)
        self.assertIn("7 on an older head", out)

    def test_each_reviewers_last_word(self):
        bot, owner = "example-fleet-review[bot]", "owner"
        # approved after asking, and a comment after that: nothing to fix
        self.assertIn("fixn=[] ", self.run_tidy([(7, bot, "CHANGES_REQUESTED", "h2"), (8, bot, "APPROVED", "h2"), (9, bot, "COMMENTED", "h2")]))
        # a comment after asking changes nothing; a dismissed review asks for nothing
        self.assertIn("fixreview=[7]", self.run_tidy([(7, bot, "CHANGES_REQUESTED", "h2"), (8, bot, "COMMENTED", "h2")]))
        self.assertIn("fixn=[] ", self.run_tidy([(7, bot, "DISMISSED", "h2")]))
        # one reviewer approved, another still asks; the later of two that ask
        self.assertIn("fixreview=[7]", self.run_tidy([(7, owner, "CHANGES_REQUESTED", "h2"), (8, bot, "APPROVED", "h2")]))
        self.assertIn("fixreview=[9]", self.run_tidy([(7, bot, "CHANGES_REQUESTED", "h2"), (9, owner, "CHANGES_REQUESTED", "h2"), (8, bot, "COMMENTED", "h2")]))
        self.assertIn("fixn=[] ", self.run_tidy([]))

    def test_an_approved_pull_request_is_not_asked_about(self):
        out = self.run_tidy([(7, "example-fleet-review[bot]", "CHANGES_REQUESTED", "h2")], decision="APPROVED")
        self.assertIn("fixn=[] ", out)


if __name__ == "__main__":
    unittest.main()
