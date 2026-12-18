import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
PLUGIN = REPO_ROOT / "openstack.plugin.zsh"
DEMO_CLOUDS = REPO_ROOT / "demo" / "clouds.yaml"


def run_zsh(script, env_overrides=None, timeout=5):
    env = os.environ.copy()
    env.pop("OS_CLOUD", None)
    env.pop("VIRTUAL_ENV", None)
    env.pop("OPENSTACK_PLUGIN_VENV", None)
    if env_overrides:
        env.update(env_overrides)
    return subprocess.run(
        ["zsh", "-c", script],
        capture_output=True,
        text=True,
        env=env,
        timeout=timeout,
        check=False,
    )


class TestOpenstackZshPlugin(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)
        self.base_env = {
            "XDG_CACHE_HOME": str(self.tmp_path / "cache"),
            "OS_CLIENT_CONFIG_FILE": str(DEMO_CLOUDS),
            "HOME": str(self.tmp_path / "home"),
        }
        (self.tmp_path / "home").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_ops_ssh_missing_flag_value_does_not_hang(self):
        for flag in ("-i", "-p"):
            script = f"""
                source "{PLUGIN}"
                OS_CLOUD=demo-prod
                ops-ssh {flag}
            """
            res = run_zsh(script, env_overrides=self.base_env, timeout=3)
            self.assertNotEqual(res.returncode, 0, f"ops-ssh {flag} should fail")
            self.assertIn("requires an argument", res.stdout + res.stderr)

    def test_openv_works_without_venv_when_openstack_on_path(self):
        fake_bin = self.tmp_path / "bin"
        fake_bin.mkdir()
        fake_os = fake_bin / "openstack"
        fake_os.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        fake_os.chmod(0o755)

        env = {
            **self.base_env,
            "PATH": f"{fake_bin}:{os.environ.get('PATH', '')}",
        }
        script = f"""
            source "{PLUGIN}"
            openv demo-prod
            echo "CLOUD=$OS_CLOUD"
        """
        res = run_zsh(script, env_overrides=env)
        self.assertEqual(res.returncode, 0, f"stdout={res.stdout}\nstderr={res.stderr}")
        self.assertIn("CLOUD=demo-prod", res.stdout)

    def test_opexit_does_not_deactivate_unrelated_venv(self):
        script = f"""
            source "{PLUGIN}"
            OS_CLOUD=demo-prod
            VIRTUAL_ENV="/tmp/some-other-project/.venv"
            DEACTIVATED=0
            deactivate() {{ DEACTIVATED=1; unset VIRTUAL_ENV; }}
            opexit
            echo "CLOUD=${{OS_CLOUD:-UNSET}} DEACTIVATED=$DEACTIVATED VENV=$VIRTUAL_ENV"
        """
        res = run_zsh(script, env_overrides=self.base_env)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("CLOUD=UNSET DEACTIVATED=0 VENV=/tmp/some-other-project/.venv", res.stdout)

    def test_openv_and_opexit_do_not_leak_virtual_env_disable_prompt(self):
        venv_dir = self.tmp_path / "home" / ".config" / "openstack" / ".venv"
        (venv_dir / "bin").mkdir(parents=True)
        (venv_dir / "bin" / "activate").write_text(
            f'export VIRTUAL_ENV="{venv_dir}"\n'
            "deactivate() { unset VIRTUAL_ENV; }\n",
            encoding="utf-8",
        )
        script = f"""
            unset VIRTUAL_ENV_DISABLE_PROMPT
            source "{PLUGIN}"
            openv demo-prod >/dev/null
            opexit >/dev/null
            if (( $+VIRTUAL_ENV_DISABLE_PROMPT )); then
                echo "LEAKED=$VIRTUAL_ENV_DISABLE_PROMPT"
            else
                echo "CLEAN"
            fi
        """
        res = run_zsh(script, env_overrides=self.base_env)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("CLEAN", res.stdout)

    def test_invalid_clouds_yaml_error_is_surfaced(self):
        bad_yaml = self.tmp_path / "bad_clouds.yaml"
        bad_yaml.write_text("clouds:\n  broken: [unclosed\n", encoding="utf-8")
        env = {**self.base_env, "OS_CLIENT_CONFIG_FILE": str(bad_yaml)}

        script = f"""
            source "{PLUGIN}"
            opls
        """
        res = run_zsh(script, env_overrides=env)
        self.assertIn("Failed to read", res.stderr)

    def test_ops_ssh_selects_public_ip_and_passes_flags(self):
        script = f"""
            source "{PLUGIN}"
            OS_CLOUD=demo-prod
            openstack() {{
                echo '[{{"Name":"web-01","Status":"ACTIVE","Networks":"internal=10.0.0.15, external=203.0.113.42"}}]'
                return 0
            }}
            fzf() {{ head -n 1; }}
            ssh() {{ echo "SSH_ARGS:$*"; }}
            ops-ssh admin -i /tmp/key.pem -p 2222
        """
        res = run_zsh(script, env_overrides=self.base_env)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn(
            "SSH_ARGS:-i /tmp/key.pem -o IdentitiesOnly=yes -p 2222 admin@203.0.113.42",
            res.stdout,
        )

    def _setup_venv_only_pyyaml_env(self):
        """Creates a fake system python3 without PyYAML and a venv python3 with PyYAML."""
        sys_bin = self.tmp_path / "sys_bin"
        sys_bin.mkdir()
        no_yaml_py = sys_bin / "python3"
        # `-S` skips site-packages, simulating system python3 without PyYAML
        no_yaml_py.write_text(f'#!/bin/sh\nexec "{sys.executable}" -S "$@"\n', encoding="utf-8")
        no_yaml_py.chmod(0o755)

        venv_dir = self.tmp_path / "home" / ".config" / "openstack" / ".venv"
        venv_bin = venv_dir / "bin"
        venv_bin.mkdir(parents=True)
        venv_py = venv_bin / "python3"
        venv_py.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n', encoding="utf-8")
        venv_py.chmod(0o755)

        (venv_bin / "activate").write_text(
            f'export _OLD_PATH="$PATH"\n'
            f'export VIRTUAL_ENV="{venv_dir}"\n'
            f'export PATH="{venv_bin}:$PATH"\n'
            'deactivate() { export PATH="$_OLD_PATH"; unset VIRTUAL_ENV _OLD_PATH; }\n',
            encoding="utf-8",
        )

        return {
            **self.base_env,
            "PATH": f"{sys_bin}:{os.environ.get('PATH', '')}",
        }

    def test_startup_pyyaml_check_uses_venv_python(self):
        env = self._setup_venv_only_pyyaml_env()
        res = run_zsh(f'source "{PLUGIN}"', env_overrides=env)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertNotIn("PyYAML not installed", res.stderr)

    def test_openv_works_when_pyyaml_only_in_venv(self):
        env = self._setup_venv_only_pyyaml_env()
        script = f"""
            source "{PLUGIN}"
            openv demo-prod
            echo "CLOUD=$OS_CLOUD VENV=$VIRTUAL_ENV"
        """
        res = run_zsh(script, env_overrides=env)
        self.assertEqual(res.returncode, 0, f"stdout={res.stdout}\nstderr={res.stderr}")
        self.assertIn("CLOUD=demo-prod", res.stdout)
        self.assertIn(".config/openstack/.venv", res.stdout)

    def test_opls_works_when_pyyaml_only_in_venv(self):
        env = self._setup_venv_only_pyyaml_env()
        script = f"""
            source "{PLUGIN}"
            opls
        """
        res = run_zsh(script, env_overrides=env)
        self.assertEqual(res.returncode, 0, f"stdout={res.stdout}\nstderr={res.stderr}")
        self.assertIn("demo-prod", res.stdout)

    def test_openv_cancel_rolls_back_newly_activated_venv(self):
        env = self._setup_venv_only_pyyaml_env()
        script = f"""
            source "{PLUGIN}"
            fzf() {{ return 130; }}
            openv
            echo "VENV=${{VIRTUAL_ENV:-NONE}} CLOUD=${{OS_CLOUD:-NONE}}"
        """
        res = run_zsh(script, env_overrides=env)
        self.assertEqual(res.returncode, 0, f"stdout={res.stdout}\nstderr={res.stderr}")
        self.assertIn("Canceled.", res.stdout)
        self.assertIn("VENV=NONE CLOUD=NONE", res.stdout)


if __name__ == "__main__":
    unittest.main()
