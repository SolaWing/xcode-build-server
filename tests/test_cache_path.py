"""Tests for the configurable cache root.

run with:
    python3 -m unittest discover -s tests -v
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from config import ServerConfig, resolve_cache_root
import server

ENV_KEYS = ("XBS_CACHE_PATH", "XDG_CACHE_HOME")
DEFAULT_CACHE_ROOT = os.path.expanduser("~/Library/Caches/xcode-build-server")


class CacheRootTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        # isolate from the real environment, restored on tearDown
        self.env_patch = mock.patch.dict(os.environ, {}, clear=False)
        self.env_patch.start()
        for key in ENV_KEYS:
            os.environ.pop(key, None)

    def tearDown(self):
        self.env_patch.stop()
        self.tmp.cleanup()

    def write_config(self, **data):
        path = os.path.join(self.root, "buildServer.json")
        with open(path, "w") as f:
            json.dump(data, f)
        return path

    def run_config(self, *args):
        cmd = [sys.executable, os.path.join(ROOT, "xcode-build-server"), "config", *args]
        return subprocess.run(cmd, cwd=self.root, capture_output=True, text=True)

    def cli_cache_path(self, name="./custom-cache"):
        # the subprocess resolves cwd physically (e.g. /var -> /private/var on macOS)
        return os.path.realpath(os.path.join(self.root, name))

    # ---- resolve_cache_root priority ----

    def test_default_when_nothing_configured(self):
        self.assertEqual(resolve_cache_root(self.root), DEFAULT_CACHE_ROOT)

    def test_xdg_cache_home(self):
        xdg = os.path.join(self.root, "xdg")
        os.environ["XDG_CACHE_HOME"] = xdg
        self.assertEqual(
            resolve_cache_root(self.root), os.path.join(xdg, "xcode-build-server")
        )

    def test_relative_xdg_cache_home_is_ignored(self):
        os.environ["XDG_CACHE_HOME"] = "relative/cache"
        self.assertEqual(resolve_cache_root(self.root), DEFAULT_CACHE_ROOT)

    def test_config_cache_path(self):
        cache = os.path.join(self.root, "from-config")
        self.write_config(cache_path=cache)
        self.assertEqual(resolve_cache_root(self.root), cache)

    def test_config_wins_over_xdg(self):
        cache = os.path.join(self.root, "from-config")
        self.write_config(cache_path=cache)
        os.environ["XDG_CACHE_HOME"] = os.path.join(self.root, "xdg")
        self.assertEqual(resolve_cache_root(self.root), cache)

    def test_env_wins_over_config_and_xdg(self):
        self.write_config(cache_path=os.path.join(self.root, "from-config"))
        os.environ["XDG_CACHE_HOME"] = os.path.join(self.root, "xdg")
        cache = os.path.join(self.root, "from-env")
        os.environ["XBS_CACHE_PATH"] = cache
        self.assertEqual(resolve_cache_root(self.root), cache)

    def test_env_expands_user(self):
        os.environ["XBS_CACHE_PATH"] = "~/xbs-cache"
        self.assertEqual(
            resolve_cache_root(self.root), os.path.expanduser("~/xbs-cache")
        )

    def test_empty_config_falls_back_to_xdg(self):
        self.write_config(workspace="/tmp/workspace")
        xdg = os.path.join(self.root, "xdg")
        os.environ["XDG_CACHE_HOME"] = xdg
        self.assertEqual(
            resolve_cache_root(self.root), os.path.join(xdg, "xcode-build-server")
        )

    # ---- config reuse ----

    def test_provided_config_is_not_reloaded(self):
        path = self.write_config(cache_path=os.path.join(self.root, "first"))
        config = ServerConfig(path)
        # rewrite on disk; the already loaded config must keep the old value
        self.write_config(cache_path=os.path.join(self.root, "second"))

        self.assertEqual(
            resolve_cache_root(self.root, config), os.path.join(self.root, "first")
        )
        self.assertEqual(
            resolve_cache_root(self.root), os.path.join(self.root, "second")
        )

    def test_state_reuses_provided_config(self):
        path = self.write_config(cache_path=os.path.join(self.root, "cache"))
        config = ServerConfig(path)
        cache_path = os.path.join(self.root, "cache", "project")

        state = server.State(self.root, cache_path, new_version=True, config=config)

        self.assertIs(state.config, config)
        self.assertEqual(state.cache_path, cache_path)

    def test_state_loads_config_when_not_provided(self):
        path = self.write_config(cache_path=os.path.join(self.root, "cache"))
        cache_path = os.path.join(self.root, "cache", "project")

        state = server.State(self.root, cache_path, new_version=True)

        self.assertEqual(state.config.path, os.path.abspath(path))
        self.assertEqual(state.config.cache_path, os.path.join(self.root, "cache"))

    def test_build_initialize_uses_cache_root(self):
        cache_root = os.path.join(self.root, "cache-root")
        self.write_config(cache_path=cache_root)
        expected = os.path.join(cache_root, self.root.replace("/", "-"))

        try:
            response = server.dispatch["build_initialize"](
                {
                    "id": 1,
                    "params": {
                        "rootUri": Path(self.root).as_uri(),
                        "bspVersion": "2.2.0",
                    },
                }
            )

            data = response["result"]["data"]
            self.assertTrue(data["indexStorePath"].startswith(expected))
            self.assertTrue(data["indexDatabasePath"].startswith(expected))
            self.assertEqual(server.shared_state.cache_path, expected)
            self.assertEqual(server.shared_state.config.cache_path, cache_root)
        finally:
            server.shared_state = None

    # ---- config command ----

    def test_cli_cache_path_alone(self):
        result = self.run_config("--cache_path", "./custom-cache")
        self.assertEqual(result.returncode, 0, result.stderr)

        with open(os.path.join(self.root, "buildServer.json")) as f:
            data = json.load(f)
        self.assertEqual(data["cache_path"], self.cli_cache_path())
        # only updates cache path, does not bind a workspace
        self.assertNotIn("kind", data)

    def test_cli_cache_path_alias(self):
        result = self.run_config("--cache-path", "./custom-cache")
        self.assertEqual(result.returncode, 0, result.stderr)

        with open(os.path.join(self.root, "buildServer.json")) as f:
            data = json.load(f)
        self.assertEqual(data["cache_path"], self.cli_cache_path())

    def test_cli_cache_path_preserves_existing_binding(self):
        self.write_config(
            workspace="/tmp/workspace",
            scheme="App",
            build_root="/tmp/build",
            kind="xcode",
        )

        result = self.run_config("--cache_path", "./custom-cache")
        self.assertEqual(result.returncode, 0, result.stderr)

        with open(os.path.join(self.root, "buildServer.json")) as f:
            data = json.load(f)
        self.assertEqual(data["cache_path"], self.cli_cache_path())
        self.assertEqual(data["workspace"], "/tmp/workspace")
        self.assertEqual(data["scheme"], "App")
        self.assertEqual(data["build_root"], "/tmp/build")
        self.assertEqual(data["kind"], "xcode")

    def test_cli_cache_path_with_build_root(self):
        result = self.run_config(
            "--build_root", "/tmp/build", "--cache_path", "./custom-cache"
        )
        self.assertEqual(result.returncode, 0, result.stderr)

        with open(os.path.join(self.root, "buildServer.json")) as f:
            data = json.load(f)
        self.assertEqual(data["build_root"], "/tmp/build")
        self.assertEqual(data["cache_path"], self.cli_cache_path())
        self.assertEqual(data["kind"], "xcode")


if __name__ == "__main__":
    unittest.main()
