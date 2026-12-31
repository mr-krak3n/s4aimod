import json
import os
import unittest
from unittest import mock

from helpers import Base, FakeSystem

from s4aimod import cli, config, detect, workspace

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GAME_KEY = ("HKLM", r"SOFTWARE\Maxis\The Sims 4", "Install Dir")
DOCS_KEY = ("HKCU", detect.SHELL_FOLDERS, "Personal")


class Sandbox(Base):
    """Current folder, user configuration and machine, all temporary."""

    def setUp(self):
        super().setUp()
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.dir)
        self.system = FakeSystem(self.path("home"))
        self.ws = self.path("workspace")
        self.root_patch = mock.patch("s4aimod.workspace.ROOT", self.ws)
        for patch in (self.root_patch, mock.patch.dict(os.environ, {"S4AIMOD_CONFIG": self.cfg}),
                      mock.patch("s4aimod.detect.System", lambda: self.system),
                      mock.patch("s4aimod.config.is_python37", return_value=False)):
            patch.start()
            self.addCleanup(patch.stop)

    def run_cli(self, *argv):
        # without config_path: like the real CLI, with the workspace
        env, code = cli.run([str(a) for a in argv])
        json.dumps(env)
        return env, code

    def game(self, *parts):
        self.write(os.path.join(*parts, "Game", "Bin", "TS4_x64.exe"), b"")
        return self.path(*parts)

    def user(self):
        return json.loads(self.read(self.cfg)) if os.path.exists(self.cfg) else {}


class Settings(Sandbox):
    def test_explicit_config(self):
        other = self.write("otro.json", {"creator_name": "Otro"})
        self.ok("config", "set", "creator_name", "Usuario")
        self.assertEqual(self.ok("config", "get", "creator_name")["value"], "Usuario")
        jobs = self.write("jobs.json", [["config", "get", "creator_name"]])
        self.assertEqual(self.ok("batch", jobs)["results"][0]["data"]["value"], "Usuario")
        self.assertEqual(self.ok("batch", jobs, "--config", other)["results"][0]["data"]["value"], "Otro")

    def test_optional_tools(self):
        self.ok("workspace", "init", "--no-save")
        exe = self.write("bin/ffmpeg" + (".exe" if os.name == "nt" else ""), "")
        os.chmod(self.path(exe), 0o755)
        for folder, status in ((os.path.dirname(self.path(exe)), "ok"), ("bin", "missing"), ("", "missing")):
            # a relative PATH folder is not valid: it would depend on where it is run
            with mock.patch.dict(os.environ, {"PATH": folder}):
                checks = {c["name"]: c for c in self.ok("workspace", "status")["checks"]}
                found = self.ok("capabilities")["tools"]["ffmpeg"]["found"]
            self.assertEqual((checks["ffmpeg"]["status"], found), (status, status == "ok"))
        self.assertIn("winget install", checks["ffmpeg"]["fix"])
        self.assertEqual((checks["unpyc3"]["status"], checks["unpyc3"]["detail"]), ("ok", config.UNPYC3))
        self.assertEqual(config.tool({"unpyc3": "otro.py"}, "unpyc3"), "otro.py")

    def test_unset_key_of_older_version(self):
        self.write(self.cfg, {"ealayer3": "x"})
        self.ok("config", "unset", "ealayer3")
        self.assertEqual(self.user(), {})
        self.err("BAD_VALUE", "config", "unset", "ealayer3")

class Init(Sandbox):
    def test_location_is_the_repository(self):
        self.root_patch.stop()
        try:
            self.assertEqual(workspace.ROOT, os.path.join(REPO, "workspace"))
        finally:
            self.root_patch.start()

    def test_needs_the_repository(self):
        with mock.patch("s4aimod.workspace.REPO", self.dir):
            self.err("NOT_A_WORKSPACE", "workspace", "init")
        self.assertFalse(os.path.exists(self.ws))

    def test_init_is_idempotent_and_never_overwrites(self):
        got = self.ok("workspace", "init", "--dry-run")
        self.assertTrue(got["dry_run"])
        self.assertFalse(os.path.exists(self.ws))
        self.write("workspace/.gitignore", "mío")
        got = self.ok("workspace", "init")
        self.assertEqual((got["root"], self.read("workspace/.gitignore")), (self.ws, "mío".encode()))
        for rel in ("mods", "reference"):
            self.assertTrue(os.path.exists(os.path.join(self.ws, rel)), rel)
        self.assertIn('s4aimod-cli project init workspace/mods/MyMod --name "My Mod"', got["next_steps"])
        got = self.ok("workspace", "init")
        self.assertEqual(got["created"], [])

    def test_saves_only_unset_keys(self):
        game = self.game("juego")
        os.makedirs(self.path("docs", "Electronic Arts", "Los Sims 4", "Mods"))
        self.system.values = {GAME_KEY: game, DOCS_KEY: self.path("docs")}
        other = self.path("otra")
        os.makedirs(other)
        self.ok("config", "set", "mods_folder", other)
        got = self.ok("workspace", "init", "--no-save")
        self.assertEqual((got["saved"], sorted(self.user())), ([], ["mods_folder"]))
        got = self.ok("workspace", "init")
        self.assertEqual(self.user(), {"mods_folder": other, "game_folder": game})
        self.assertEqual([k["key"] for k in got["not_saved"]], ["mods_folder"])

    def test_creator_name_option(self):
        self.ok("workspace", "init", "--creator-name", "Uno")
        self.ok("workspace", "init", "--creator-name", "Dos", "--no-save")
        self.assertEqual(self.user()["creator_name"], "Dos")

    def test_refuses_game_folder(self):
        self.system.values = {GAME_KEY: self.game("juego")}
        inside = self.path("juego", "ws")
        with mock.patch("s4aimod.workspace.ROOT", inside):
            self.err("PROTECTED_PATH", "workspace", "init")
        self.assertFalse(os.path.exists(inside))

    def test_status(self):
        self.err("NOT_A_WORKSPACE", "workspace", "status", "--pretty")
        self.ok("workspace", "init", "--creator-name", "Yo")
        self.write("workspace/mods/uno/s4aimod.json", {"name": "Uno", "creator": "Yo"})
        got = self.ok("workspace", "status", "--pretty")
        self.assertEqual((got["root"], got["projects"]), (self.ws, ["workspace/mods/uno"]))
        checks = {c["name"]: c["status"] for c in got["checks"]}
        self.assertEqual((checks["creator_name"], checks["game_folder"]), ("ok", "missing"))


class Detection(Sandbox):
    def test_none(self):
        found, candidates, missing = detect.propose(system=self.system)
        self.assertEqual((found, candidates, missing), ({}, {}, ["game_folder", "mods_folder"]))
        with mock.patch("os.name", "posix"):
            system = detect.System()
        self.assertIsNone(system.registry(*GAME_KEY))       # outside Windows it is not queried

    def test_one(self):
        # Steam library declared in libraryfolders.vdf and Documents redirected
        game = self.game("lib", "steamapps", "common", "The Sims 4")
        self.write("steam/steamapps/libraryfolders.vdf",
                   '"libraryfolders"\n{\n "0"\n {\n  "path"  "%s"\n }\n}\n' % self.path("lib").replace("\\", "\\\\"))
        mods = self.path("u", "Docs", "Electronic Arts", "The Sims 4", "Mods")
        os.makedirs(mods)
        self.system.env = {"USERPROFILE": self.path("u")}
        self.system.values = {("HKCU", r"Software\Valve\Steam", "SteamPath"): self.path("steam"),
                              DOCS_KEY: os.path.join("%UserProfile%", "Docs")}
        found, candidates, missing = detect.propose(system=self.system)
        self.assertEqual((found, candidates, missing), ({"game_folder": game, "mods_folder": mods}, {}, []))

    def test_several(self):
        a, b = self.game("a"), self.game("pf", "EA Games", "The Sims 4")
        for name in ("The Sims 4", "Los Sims 4"):
            os.makedirs(self.path("home", "Documents", "Electronic Arts", name, "Mods"))
        self.system.values = {(*GAME_KEY, 32): a}
        self.system.env = {"ProgramFiles": self.path("pf")}
        env, _ = self.run_cli("config", "detect", "--save")
        got = env["data"]
        self.assertEqual(got["candidates"]["game_folder"], [a, b])
        self.assertEqual(len(got["candidates"]["mods_folder"]), 2)
        self.assertEqual((got["proposed"], got["saved"], self.user()), ({}, False, {}))
        self.assertEqual(len(env["warnings"]), 2)

    def test_save_and_force(self):
        game = self.game("juego")
        self.system.values = {GAME_KEY: game}
        previous = self.path("anterior")
        self.ok("config", "set", "game_folder", previous)
        got = self.ok("config", "detect", "--save")
        self.assertEqual((got["saved"], got["not_saved"][0]["detected"]), (False, game))
        self.assertEqual(self.user()["game_folder"], previous)
        self.assertTrue(self.ok("config", "detect", "--save", "--force")["saved"])
        self.assertEqual(self.user()["game_folder"], game)


if __name__ == "__main__":
    unittest.main()
