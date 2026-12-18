import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
HELPER = REPO_ROOT / "op-helper.py"
DEMO_CLOUDS = REPO_ROOT / "demo" / "clouds.yaml"


def run_helper(*args, env_overrides=None, cwd=None):
    env = os.environ.copy()
    if env_overrides:
        env.update(env_overrides)
    return subprocess.run(
        [sys.executable, str(HELPER), *args],
        capture_output=True,
        text=True,
        env=env,
        cwd=cwd,
        check=False,
    )


class TestOpHelper(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)
        self.cache_home = self.tmp_path / "cache"
        self.base_env = {"XDG_CACHE_HOME": str(self.cache_home)}

    def tearDown(self):
        self.tmp.cleanup()

    def _write_clouds(self, content, filename="clouds.yaml"):
        path = self.tmp_path / filename
        path.write_text(content, encoding="utf-8")
        return path

    def test_empty_clouds_yaml_does_not_crash(self):
        clouds_file = self._write_clouds("# just a comment\n")
        env = {**self.base_env, "OS_CLIENT_CONFIG_FILE": str(clouds_file)}

        for cmd in (["list-keys"], ["check-key", "foo"], ["who", "foo"], ["list-table"]):
            res = run_helper(*cmd, env_overrides=env)
            self.assertEqual(res.returncode, 0, f"{cmd} failed: {res.stderr}")

    def test_null_clouds_key_does_not_crash(self):
        clouds_file = self._write_clouds("clouds:\n")
        env = {**self.base_env, "OS_CLIENT_CONFIG_FILE": str(clouds_file)}

        for cmd in (["list-keys"], ["check-key", "foo"], ["list-table"]):
            res = run_helper(*cmd, env_overrides=env)
            self.assertEqual(res.returncode, 0, f"{cmd} failed: {res.stderr}")

    def test_null_auth_and_null_fields_do_not_crash(self):
        clouds_file = self._write_clouds(
            "clouds:\n"
            "  broken-auth:\n"
            "    auth:\n"
            "  null-fields:\n"
            "    auth:\n"
            "      auth_url: null\n"
            "      username: null\n"
            "      project_name: null\n"
            "    region_name: null\n"
        )
        env = {**self.base_env, "OS_CLIENT_CONFIG_FILE": str(clouds_file)}

        for cmd in (
            ["preview", "broken-auth"],
            ["preview", "null-fields"],
            ["who", "broken-auth"],
            ["who", "null-fields"],
            ["list-table"],
        ):
            res = run_helper(*cmd, env_overrides=env)
            self.assertEqual(res.returncode, 0, f"{cmd} failed: {res.stderr}")

    def test_cache_does_not_store_secrets_and_has_strict_perms(self):
        clouds_file = self._write_clouds(
            "clouds:\n"
            "  prod:\n"
            "    auth:\n"
            "      auth_url: https://identity.example.invalid:5000/v3\n"
            "      username: alice\n"
            "      password: super-secret-password-123\n"
            "      project_name: core\n"
            "      application_credential_id: abcdef123456\n"
            "      application_credential_secret: top-secret-app-cred-456\n"
            "    region_name: EU-WEST-1\n"
        )
        env = {**self.base_env, "OS_CLIENT_CONFIG_FILE": str(clouds_file)}

        res = run_helper("list-keys", env_overrides=env)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout.strip(), "prod")

        cache_dir = self.cache_home / "openstack-zsh-plugin"
        cache_file = cache_dir / "clouds_cache.json"
        self.assertTrue(cache_file.is_file())

        dir_mode = stat.S_IMODE(cache_dir.stat().st_mode)
        file_mode = stat.S_IMODE(cache_file.stat().st_mode)
        self.assertEqual(dir_mode, 0o700)
        self.assertEqual(file_mode, 0o600)

        raw_cache = cache_file.read_text(encoding="utf-8")
        self.assertNotIn("super-secret-password-123", raw_cache)
        self.assertNotIn("top-secret-app-cred-456", raw_cache)
        self.assertNotIn('"password"', raw_cache)
        self.assertNotIn('"application_credential_secret"', raw_cache)

    def test_cache_distinguishes_relative_clouds_yaml_in_different_dirs(self):
        dir_a = self.tmp_path / "dir_a"
        dir_b = self.tmp_path / "dir_b"
        dir_a.mkdir()
        dir_b.mkdir()

        file_a = dir_a / "clouds.yaml"
        file_b = dir_b / "clouds.yaml"
        file_a.write_text("clouds:\n  cloud-a:\n    auth: {}\n", encoding="utf-8")
        file_b.write_text("clouds:\n  cloud-b:\n    auth: {}\n", encoding="utf-8")

        # Give both files the exact same mtime to test relative path ambiguity
        os.utime(file_a, (1700000000, 1700000000))
        os.utime(file_b, (1700000000, 1700000000))

        env = {**self.base_env}
        env.pop("OS_CLIENT_CONFIG_FILE", None)

        res_a = run_helper("list-keys", env_overrides=env, cwd=str(dir_a))
        self.assertEqual(res_a.returncode, 0, res_a.stderr)
        self.assertEqual(res_a.stdout.strip(), "cloud-a")

        cache_file = self.cache_home / "openstack-zsh-plugin" / "clouds_cache.json"
        cache_data = json.loads(cache_file.read_text(encoding="utf-8"))
        self.assertTrue(cache_data["source"])
        self.assertTrue(all(os.path.isabs(p) for p in cache_data["source"]))

        res_b = run_helper("list-keys", env_overrides=env, cwd=str(dir_b))
        self.assertEqual(res_b.returncode, 0, res_b.stderr)
        self.assertEqual(res_b.stdout.strip(), "cloud-b")

    def test_secure_yaml_merges_and_keeps_secrets_out_of_cache(self):
        clouds_file = self._write_clouds(
            "clouds:\n"
            "  prod:\n"
            "    auth:\n"
            "      auth_url: https://identity.example.invalid:5000/v3\n"
            "      project_name: base-proj\n"
            "    region_name: EU-WEST-1\n",
            filename="clouds.yaml",
        )
        secure_file = self._write_clouds(
            "clouds:\n"
            "  prod:\n"
            "    auth:\n"
            "      username: secure-user\n"
            "      password: secret-from-secure-yaml\n",
            filename="secure.yaml",
        )
        env = {
            **self.base_env,
            "OS_CLIENT_CONFIG_FILE": str(clouds_file),
            "OS_CLIENT_SECURE_FILE": str(secure_file),
        }

        res = run_helper("who", "prod", env_overrides=env)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("base-proj", res.stdout)
        self.assertIn("secure-user", res.stdout)

        cache_file = self.cache_home / "openstack-zsh-plugin" / "clouds_cache.json"
        self.assertNotIn("secret-from-secure-yaml", cache_file.read_text(encoding="utf-8"))

    def test_demo_clouds_operations(self):
        env = {**self.base_env, "OS_CLIENT_CONFIG_FILE": str(DEMO_CLOUDS)}

        res = run_helper("list-keys", env_overrides=env)
        self.assertEqual(res.returncode, 0)
        self.assertEqual(res.stdout.splitlines(), ["demo-prod", "demo-staging", "sandbox"])

        res = run_helper("check-key", "demo-prod", env_overrides=env)
        self.assertEqual(res.stdout.strip(), "True")

        res = run_helper("check-key", "nonexistent", env_overrides=env)
        self.assertEqual(res.stdout.strip(), "False")

        res = run_helper("preview", "demo-prod", env_overrides=env)
        self.assertEqual(res.returncode, 0)
        self.assertIn("demo-prod", res.stdout)
        self.assertNotIn("hunter2", res.stdout)

        res = run_helper("who", "sandbox", env_overrides=env)
        self.assertEqual(res.returncode, 0)
        self.assertIn("US-EAST-1", res.stdout)

        res = run_helper("list-table", env_overrides=env)
        self.assertEqual(res.returncode, 0)
        self.assertIn("demo-prod", res.stdout)
        self.assertIn("sandbox", res.stdout)


if __name__ == "__main__":
    unittest.main()
