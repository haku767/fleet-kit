import importlib.machinery
import importlib.util
import os
import pathlib
import tempfile
import types
import unittest

DATA = pathlib.Path(__file__).resolve().parent.parent / "src" / "fleet_kit" / "data" / "fleet-box"


def load():
    spec = importlib.util.spec_from_loader("fleet_box", importlib.machinery.SourceFileLoader("fleet_box", str(DATA)))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def value_of(args, flag):
    """Every value that follows `flag` in a command line."""
    return [args[i + 1] for i, a in enumerate(args) if a == flag]


class BoxTests(unittest.TestCase):
    def setUp(self):
        self.fb = load()
        self.tmp = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    def tools(self, etc=("ssl", "fonts"), share=("zoneinfo",)):
        t = self.tmp / "tools"
        (t / "bin").mkdir(parents=True, exist_ok=True)
        for name in etc:
            (t / "etc" / name).mkdir(parents=True, exist_ok=True)
        for name in share:
            (t / "share" / name).mkdir(parents=True, exist_ok=True)
        return t

    def args(self, argv, env=None, **kw):
        o = self.fb.parse(argv)
        return self.fb.podman_args(o, pathlib.Path("/work/clone"), env or {}, root=pathlib.Path("/state/root"), **kw)

    # ---- what the command may reach -------------------------------------------------------------

    def test_the_proxy_on_the_loopback_is_the_one_forwarded_port(self):
        a = self.args(["--", "true"], env={"https_proxy": "http://127.0.0.1:3128"})
        self.assertEqual(value_of(a, "--network"), ["pasta:-T,3128"])
        self.assertIn("https_proxy=http://127.0.0.1:3128", value_of(a, "--env"))

    def test_named_ports_join_the_proxy_once_each(self):
        a = self.args(["--port", "8188", "--port", "3128", "--", "true"], env={"HTTPS_PROXY": "http://localhost:3128"})
        self.assertEqual(value_of(a, "--network"), ["pasta:-T,3128,-T,8188"])

    def test_without_a_proxy_nothing_of_the_host_is_forwarded(self):
        a = self.args(["--", "true"])
        self.assertEqual(value_of(a, "--network"), ["pasta"])
        self.assertFalse([e for e in value_of(a, "--env") if "proxy" in e.lower()])

    def test_a_proxy_on_another_host_needs_no_port(self):
        self.assertIsNone(self.fb.proxy_port({"https_proxy": "http://proxy.example:3128"}))
        self.assertEqual(self.fb.proxy_port({"http_proxy": "127.0.0.1:8080"}), 8080)

    # ---- what the command sees ------------------------------------------------------------------

    def test_only_the_clone_and_the_caches_are_writable(self):
        a = self.args(["--cache", "/data/c", "--ro", "/data/models", "--", "make"])
        mounts = value_of(a, "-v")
        self.assertEqual([m for m in mounts if m.endswith(":rw")], ["/work/clone:/work/clone:rw", "/data/c:/data/c:rw"])
        self.assertIn("/data/models:/data/models:ro", mounts)
        self.assertIn("/nix/store:/nix/store:ro", mounts)
        self.assertIn("--read-only", a)
        self.assertIn("--cap-drop=all", a)
        self.assertIn("HOME=/home/box", value_of(a, "--env"))
        self.assertEqual(a[-3:], ["--rootfs", "/state/root:O", "make"])

    def test_nothing_of_the_callers_environment_comes_along_unasked(self):
        a = self.args(["-e", "CARGO_HOME=/data/c/cargo", "--", "true"], env={"GH_TOKEN": "secret", "HOME": "/srv/bot"})
        self.assertFalse([x for x in a if "secret" in x or "/srv/bot" in x])
        self.assertIn("CARGO_HOME=/data/c/cargo", value_of(a, "--env"))

    def test_a_linked_work_tree_gets_its_repository_read_only(self):
        a = self.args(["--", "true"], gitdir=pathlib.Path("/work/repo/.git"))
        self.assertIn("/work/repo/.git:/work/repo/.git:ro", value_of(a, "-v"))

    def test_an_environment_file_is_sourced_inside_before_the_command(self):
        a = self.args(["--env-file", "/x/env.sh", "--", "cargo", "test"], env_file=pathlib.Path("/x/env.sh"))
        self.assertIn("/x/env.sh:/run/fleet-box/env.sh:ro", value_of(a, "-v"))
        self.assertEqual(a[-6:], ["/bin/bash", "-c", '. /run/fleet-box/env.sh; exec "$@"', "fleet-box", "cargo", "test"])

    def test_an_image_replaces_the_tools_tree(self):
        a = self.args(["--image", "localhost/stack", "--gpu", "--timeout", "600", "--", "pytest"])
        self.assertEqual(a[-2:], ["localhost/stack", "pytest"])
        self.assertNotIn("--rootfs", a)
        self.assertNotIn("/nix/store:/nix/store:ro", value_of(a, "-v"))
        self.assertEqual(value_of(a, "--device"), ["nvidia.com/gpu=all"])
        self.assertEqual(value_of(a, "--timeout"), ["600"])

    def test_the_command_keeps_its_own_options(self):
        o = self.fb.parse(["--gpu", "--", "cargo", "test", "--", "--ignored"])
        self.assertEqual(o.command, ["cargo", "test", "--", "--ignored"])
        self.assertTrue(o.gpu)

    # ---- the clone ------------------------------------------------------------------------------

    def test_the_home_and_what_holds_it_are_no_clone(self):
        home = self.tmp / "srv" / "bot"
        (home / "work" / "7").mkdir(parents=True)
        for bad in (home, home.parent, pathlib.Path("/")):
            with self.assertRaises(self.fb.Refused):
                self.fb.check_clone(bad, home)
        self.assertEqual(self.fb.check_clone(home / "work" / "7", home), home / "work" / "7")
        with self.assertRaises(self.fb.Refused):
            self.fb.check_clone(home / "missing", home)

    # ---- the root -------------------------------------------------------------------------------

    def test_the_root_links_what_the_tools_tree_holds(self):
        t = self.tools()
        root = self.fb.make_root(t, state=self.tmp / "state")
        self.assertEqual(os.readlink(root / "bin"), str(t / "bin"))
        self.assertEqual(os.readlink(root / "usr/bin/env"), str(t / "bin/env"))
        self.assertEqual(os.readlink(root / "etc/fonts"), str(t / "etc/fonts"))
        self.assertEqual(os.readlink(root / "usr/share/zoneinfo"), str(t / "share/zoneinfo"))
        self.assertFalse((root / "etc").is_symlink())      # podman adds hosts and resolv.conf there
        for d in ("tmp", "proc", "dev", "nix/store", "home/box"):
            self.assertTrue((root / d).is_dir(), d)

    def test_a_tools_tree_behind_a_link_is_linked_by_its_real_path(self):
        t = self.tools()
        (self.tmp / "etc-link").symlink_to(t)
        root = self.fb.make_root(self.tmp / "etc-link", state=self.tmp / "state")
        self.assertEqual(os.readlink(root / "bin"), str(t / "bin"))
        self.assertEqual(os.readlink(root / "etc/ssl"), str(t / "etc/ssl"))

    def test_the_root_follows_a_changed_tools_tree(self):
        t = self.tools()
        root = self.fb.make_root(t, state=self.tmp / "state")
        (t / "etc" / "fonts").rmdir()
        (t / "etc" / "zoneinfo").mkdir()
        self.fb.make_root(t, state=self.tmp / "state")
        self.assertFalse((root / "etc/fonts").is_symlink())
        self.assertTrue((root / "etc/zoneinfo").is_symlink())

    def test_no_tools_tree_is_said_plainly(self):
        with self.assertRaises(self.fb.Refused) as e:
            self.fb.make_root(self.tmp / "nothing", state=self.tmp / "state")
        self.assertIn("FLEET_BOX_TOOLS", str(e.exception))

    # ---- the dev shell --------------------------------------------------------------------------

    def test_the_dev_shell_is_made_once_per_flake(self):
        clone = self.tmp / "clone"
        clone.mkdir()
        (clone / "flake.nix").write_text("{ }")
        calls = []

        def run(cmd, **kw):
            calls.append(cmd)
            return types.SimpleNamespace(returncode=0, stdout="export A=1\n", stderr="")

        env = self.fb.dev_shell(clone, state=self.tmp / "state", run=run)
        self.assertEqual(env.read_text(), "export A=1\n")
        self.assertEqual(calls[0][:3], ["nix", "print-dev-env", "--profile"])
        self.assertEqual(self.fb.dev_shell(clone, state=self.tmp / "state", run=run), env)
        self.assertEqual(len(calls), 1)
        (clone / "flake.lock").write_text("{}")
        self.assertNotEqual(self.fb.dev_shell(clone, state=self.tmp / "state", run=run), env)
        self.assertEqual(len(calls), 2)

    def test_a_failed_dev_shell_leaves_nothing_to_source(self):
        clone = self.tmp / "clone"
        clone.mkdir()
        with self.assertRaises(self.fb.Refused):
            self.fb.dev_shell(clone, state=self.tmp / "state")
        (clone / "flake.nix").write_text("{ }")
        run = lambda cmd, **kw: types.SimpleNamespace(returncode=1, stdout="", stderr="error: boom")
        with self.assertRaises(self.fb.Refused) as e:
            self.fb.dev_shell(clone, state=self.tmp / "state", run=run)
        self.assertIn("boom", str(e.exception))
        self.assertFalse(list((self.tmp / "state").rglob("env.sh")))


if __name__ == "__main__":
    unittest.main()
