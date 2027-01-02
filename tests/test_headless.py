import importlib.util
import json
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SKILL_DIR = ROOT / "skills" / "headless"
SCRIPTS_DIR = SKILL_DIR / "scripts"
VALIDATOR_PATH = ROOT / "skills" / "skill-creator" / "scripts" / "quick_validate.py"


def _load_validator():
    spec = importlib.util.spec_from_file_location("quick_validate", VALIDATOR_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


QUICK_VALIDATE = _load_validator()


class HeadlessSkillTests(unittest.TestCase):
    def test_skill_passes_quick_validate(self):
        valid, message = QUICK_VALIDATE.validate_skill(SKILL_DIR)
        self.assertTrue(valid, message)

    def test_all_shell_scripts_pass_bash_syntax_check(self):
        scripts = sorted(SCRIPTS_DIR.rglob("*.sh"))
        self.assertGreater(len(scripts), 10)
        for script in scripts:
            proc = subprocess.run(
                ["bash", "-n", str(script)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                proc.returncode,
                0,
                f"bash -n failed for {script.relative_to(ROOT)}: {proc.stderr}",
            )

    def test_secret_run_cmd_pipes_secret_without_exposing_args(self):
        proc = subprocess.run(
            [
                str(SCRIPTS_DIR / "secret-run.sh"),
                "cmd:printf 'top-secret-value'",
                "--",
                "/bin/sh",
                "-c",
                "cat <&3",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, "top-secret-value")

    def test_secret_run_refuses_ua_ref_in_local_shell(self):
        proc = subprocess.run(
            [
                str(SCRIPTS_DIR / "secret-run.sh"),
                "ua:headless_box_admin",
                "--",
                "true",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("Universal Agents broker", proc.stderr)

    def test_new_config_defaults_tailscale_on_and_writes_headless_conf(self):
        pubkey = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMypJnmwSE7hhkQADVWGRLHsEeA6BU2Sj/TxykcHxHcP test@example.com"
        for platform in ("mac", "linux", "windows"):
            with self.subTest(platform=platform), tempfile.TemporaryDirectory() as tmp:
                cfg_dir = Path(tmp) / f"box-{platform}"
                proc = subprocess.run(
                    [
                        str(SCRIPTS_DIR / platform / "new-config.sh"),
                        str(cfg_dir),
                        "--address",
                        "192.0.2.20",
                        "--login",
                        "exampleuser",
                        "--password-ref",
                        "op:op://Private/Box/password",
                        "--ssh-key-ref",
                        "op:op://Private/Box/ssh-key",
                        "--ssh-pubkey",
                        pubkey,
                    ],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertTrue((cfg_dir / "headless.conf").is_file())
                self.assertFalse((cfg_dir / "headless.env").exists())
                self.assertTrue((cfg_dir / "authorized_key.pub").is_file())
                settings = json.loads((cfg_dir / "settings.json").read_text(encoding="utf-8"))
                self.assertTrue(settings["tailscale"]["enable"])
                self.assertEqual(settings["sshKeys"], [pubkey])
                conf = (cfg_dir / "headless.conf").read_text(encoding="utf-8")
                self.assertIn("SSH_KEY_REF=op:op://Private/Box/ssh-key", conf)
                self.assertIn("SSH_PUBKEY=authorized_key.pub", conf)

    def test_new_config_honors_no_tailscale_and_ssh_agent_pubkey(self):
        pubkey = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMypJnmwSE7hhkQADVWGRLHsEeA6BU2Sj/TxykcHxHcP test@example.com"
        with tempfile.TemporaryDirectory() as tmp:
            cfg_dir = Path(tmp) / "box"
            proc = subprocess.run(
                [
                    str(SCRIPTS_DIR / "linux" / "new-config.sh"),
                    str(cfg_dir),
                    "--address",
                    "192.0.2.20",
                    "--login",
                    "exampleuser",
                    "--password-ref",
                    "av:BOX_PW",
                    "--ssh-agent-pubkey",
                    pubkey,
                    "--no-tailscale",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            settings = json.loads((cfg_dir / "settings.json").read_text(encoding="utf-8"))
            self.assertFalse(settings["tailscale"]["enable"])
            conf = (cfg_dir / "headless.conf").read_text(encoding="utf-8")
            self.assertIn("SSH_AGENT_PUBKEY=authorized_key.pub", conf)

    def test_new_config_rejects_env_file_inside_config_folder(self):
        pubkey = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMypJnmwSE7hhkQADVWGRLHsEeA6BU2Sj/TxykcHxHcP test@example.com"
        with tempfile.TemporaryDirectory() as tmp:
            cfg_dir = Path(tmp) / "box"
            cfg_dir.mkdir()
            secret_file = cfg_dir / "secret.env"
            secret_file.write_text("PW=test\n", encoding="utf-8")
            os.chmod(secret_file, 0o600)
            proc = subprocess.run(
                [
                    str(SCRIPTS_DIR / "linux" / "new-config.sh"),
                    str(cfg_dir),
                    "--address",
                    "192.0.2.20",
                    "--login",
                    "exampleuser",
                    "--password-ref",
                    f"env:{secret_file}:PW",
                    "--ssh-agent-pubkey",
                    pubkey,
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("outside the config folder", proc.stderr)

    def test_load_config_materializes_and_cleans_ssh_key_ref_with_passphrase(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            raw_key = tmp_path / "source_key"
            subprocess.run(
                [
                    "ssh-keygen",
                    "-t",
                    "ed25519",
                    "-N",
                    "test-passphrase-123",
                    "-f",
                    str(raw_key),
                    "-q",
                ],
                check=True,
            )
            cfg_dir = tmp_path / "box"
            proc = subprocess.run(
                [
                    str(SCRIPTS_DIR / "linux" / "new-config.sh"),
                    str(cfg_dir),
                    "--address",
                    "192.0.2.20",
                    "--login",
                    "exampleuser",
                    "--password-ref",
                    "cmd:printf dummy",
                    "--ssh-key-ref",
                    f"cmd:cat '{raw_key}'",
                    "--ssh-passphrase-ref",
                    "cmd:printf 'test-passphrase-123'",
                    "--ssh-pubkey",
                    str(raw_key.with_suffix(".pub")),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)

            # Verify load_config unlocks key into private ephemeral ssh-agent and cleans up on exit
            probe = f"""
set -euo pipefail
. "{SCRIPTS_DIR / 'mac' / 'lib.sh'}"
load_config "{cfg_dir}"
printf 'MODE=%s\\n' "$SSH_AUTH_MODE"
printf 'TEMP_DIR=%s\\n' "${{_HEADLESS_TEMP_DIRS[0]}}"
printf 'AGENT_PID=%s\\n' "$_HEADLESS_AGENT_PID"
ssh-add -L | grep -qF "$(cut -d' ' -f2 < "$SSH_PUBKEY_FILE")"
printf 'AGENT_LOADED=yes\\n'
"""
            run = subprocess.run(
                ["bash", "-c", probe],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertIn("MODE=store", run.stdout)
            self.assertIn("AGENT_LOADED=yes", run.stdout)
            temp_dir_line = [
                line.split("=", 1)[1]
                for line in run.stdout.splitlines()
                if line.startswith("TEMP_DIR=")
            ][0]
            self.assertFalse(
                Path(temp_dir_line).exists(),
                f"Ephemeral SSH temp directory was not cleaned up: {temp_dir_line}",
            )

    def test_load_config_materializes_unencrypted_ssh_key_ref_0600_and_cleans_up(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            raw_key = tmp_path / "source_key"
            subprocess.run(
                ["ssh-keygen", "-t", "ed25519", "-N", "", "-f", str(raw_key), "-q"],
                check=True,
            )
            cfg_dir = tmp_path / "box"
            subprocess.run(
                [
                    str(SCRIPTS_DIR / "linux" / "new-config.sh"),
                    str(cfg_dir),
                    "--address",
                    "192.0.2.20",
                    "--login",
                    "exampleuser",
                    "--password-ref",
                    "cmd:printf dummy",
                    "--ssh-key-ref",
                    f"cmd:cat '{raw_key}'",
                    "--ssh-pubkey",
                    str(raw_key.with_suffix(".pub")),
                ],
                check=True,
                capture_output=True,
                text=True,
            )

            probe = f"""
set -euo pipefail
. "{SCRIPTS_DIR / 'mac' / 'lib.sh'}"
load_config "{cfg_dir}"
printf 'KEY_PATH=%s\\n' "$SSH_KEY"
stat -c '%a' "$SSH_KEY"
"""
            run = subprocess.run(
                ["bash", "-c", probe],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(run.returncode, 0, run.stderr)
            lines = run.stdout.strip().splitlines()
            key_path = Path(lines[0].split("=", 1)[1])
            self.assertEqual(lines[1].strip(), "600")
            self.assertFalse(key_path.exists())
            self.assertFalse(key_path.parent.exists())

    def test_t3_scripts_reject_invalid_options(self):
        for script_name, args in (
            ("install-fleet.sh", ["/tmp", "--platform", "bogus"]),
            ("install-fleet.sh", ["/tmp", "--platform", "linux", "--clis", "badcli"]),
            ("link-fleet.sh", ["/tmp", "--platform", "linux", "--access", "bogus"]),
            ("verify-fleet.sh", ["/tmp", "--platform", "bogus"]),
        ):
            with self.subTest(script=script_name, args=args):
                proc = subprocess.run(
                    [str(SCRIPTS_DIR / "t3" / script_name), *args],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertNotEqual(proc.returncode, 0)

    def test_windows_tailscale_cleans_up_ephemeral_ssh_key_before_reexec(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            raw_key = tmp_path / "source_key"
            subprocess.run(
                ["ssh-keygen", "-t", "ed25519", "-N", "", "-f", str(raw_key), "-q"],
                check=True,
            )
            cfg_dir = tmp_path / "box-win"
            subprocess.run(
                [
                    str(SCRIPTS_DIR / "windows" / "new-config.sh"),
                    str(cfg_dir),
                    "--address",
                    "192.0.2.20",
                    "--login",
                    "exampleuser",
                    "--password-ref",
                    "cmd:printf dummy",
                    "--ssh-key-ref",
                    f"cmd:cat '{raw_key}'",
                    "--ssh-pubkey",
                    str(raw_key.with_suffix(".pub")),
                    "--tailscale-key-ref",
                    "cmd:printf 'tskey-auth-dummy'",
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            (cfg_dir / "known_hosts").write_text(
                "192.0.2.20 ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMypJnmwSE7hhkQADVWGRLHsEeA6BU2Sj/TxykcHxHcP\n",
                encoding="utf-8",
            )

            stub_bin = tmp_path / "bin"
            stub_bin.mkdir()
            mktemp_log = tmp_path / "mktemp.log"
            state_counter = tmp_path / "state.count"
            real_mktemp = subprocess.run(
                ["which", "mktemp"], check=True, capture_output=True, text=True
            ).stdout.strip()

            mktemp_stub = stub_bin / "mktemp"
            mktemp_stub.write_text(
                f"""#!/bin/bash
out="$("{real_mktemp}" "$@")"
printf '%s\\n' "$out" >> "{mktemp_log}"
printf '%s\\n' "$out"
""",
                encoding="utf-8",
            )
            mktemp_stub.chmod(0o755)

            ssh_stub = stub_bin / "ssh"
            ssh_stub.write_text(
                f"""#!/bin/bash
cmd="${{@: -1}}"
case "$cmd" in
  *"-Mode state"*)
    n=0
    [ -f "{state_counter}" ] && n="$(cat "{state_counter}")"
    n=$((n + 1))
    printf '%s' "$n" > "{state_counter}"
    if [ "$n" -le 2 ]; then
      echo "NeedsLogin -"
    else
      echo "Running 100.64.0.10"
    fi
    ;;
  *"-Mode key"*)
    cat > /dev/null
    ;;
  *"tar -xf"*)
    cat > /dev/null
    ;;
esac
exit 0
""",
                encoding="utf-8",
            )
            ssh_stub.chmod(0o755)

            env = os.environ.copy()
            env["PATH"] = f"{stub_bin}:{env['PATH']}"
            proc = subprocess.run(
                [str(SCRIPTS_DIR / "windows" / "tailscale.sh"), str(cfg_dir)],
                capture_output=True,
                text=True,
                env=env,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            created_dirs = [
                Path(line)
                for line in mktemp_log.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            self.assertGreaterEqual(
                len(created_dirs),
                2,
                "Expected load_config to materialize an SSH temp dir before and after re-exec",
            )
            leaked = [str(path) for path in created_dirs if path.exists()]
            self.assertEqual(
                leaked,
                [],
                f"Ephemeral SSH key directory leaked across re-exec: {leaked}",
            )

    def test_install_nixos_preserves_headless_cleanup_trap(self):
        script_text = (SCRIPTS_DIR / "linux" / "install-nixos.sh").read_text(encoding="utf-8")
        self.assertNotIn("trap 'rm -rf", script_text)
        self.assertIn("_headless_mktemp_dir", script_text)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            raw_key = tmp_path / "source_key"
            subprocess.run(
                ["ssh-keygen", "-t", "ed25519", "-N", "", "-f", str(raw_key), "-q"],
                check=True,
            )
            cfg_dir = tmp_path / "box-linux"
            subprocess.run(
                [
                    str(SCRIPTS_DIR / "linux" / "new-config.sh"),
                    str(cfg_dir),
                    "--address",
                    "192.0.2.20",
                    "--login",
                    "exampleuser",
                    "--password-ref",
                    "cmd:printf dummy",
                    "--ssh-key-ref",
                    f"cmd:cat '{raw_key}'",
                    "--ssh-pubkey",
                    str(raw_key.with_suffix(".pub")),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            probe = f"""
set -euo pipefail
. "{SCRIPTS_DIR / 'linux' / 'lib.sh'}"
load_config "{cfg_dir}"
_headless_mktemp_dir
extra="$_HEADLESS_LAST_TMP"
printf '%s\\n' "${{_HEADLESS_TEMP_DIRS[@]}}"
"""
            run = subprocess.run(
                ["bash", "-c", probe],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(run.returncode, 0, run.stderr)
            dirs = [Path(line) for line in run.stdout.splitlines() if line.strip()]
            self.assertEqual(len(dirs), 2)
            for path in dirs:
                self.assertFalse(path.exists(), f"Temp directory was not cleaned up: {path}")

    def test_linux_settings_env_rejects_newline_injection_in_ssh_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_dir = Path(tmp) / "box-linux"
            cfg_dir.mkdir()
            (cfg_dir / "settings.json").write_text(
                json.dumps(
                    {
                        "user": "exampleuser",
                        "hostName": "example-host",
                        "sshKeys": [
                            "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMypJnmwSE7hhkQADVWGRLHsEeA6BU2Sj/TxykcHxHcP test\nKEY_ONLY=false"
                        ],
                        "keyOnlySsh": True,
                        "autoLogin": True,
                        "tailscale": {"enable": False},
                        "extras": {"neverSleep": True, "autoUpdates": True},
                    }
                ),
                encoding="utf-8",
            )
            probe = f"""
set -euo pipefail
. "{SCRIPTS_DIR / 'linux' / 'lib.sh'}"
CONFIG="{cfg_dir}"
settings_env
"""
            run = subprocess.run(["bash", "-c", probe], capture_output=True, text=True, check=False)
            self.assertNotEqual(run.returncode, 0, f"Newline injection unexpectedly succeeded:\n{run.stdout}")

    def test_load_config_validates_tailscale_login_server_and_non_empty_agent_pubkey(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg_dir = tmp_path / "box"
            cfg_dir.mkdir()
            (cfg_dir / "authorized_key.pub").write_text(
                "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMypJnmwSE7hhkQADVWGRLHsEeA6BU2Sj/TxykcHxHcP test@example.com\n",
                encoding="utf-8",
            )
            (cfg_dir / "headless.conf").write_text(
                "\n".join(
                    [
                        "ADDRESS=192.0.2.20",
                        "LOGIN=exampleuser",
                        "PASSWORD_REF=cmd:printf dummy",
                        "SSH_KEY_REF=cmd:printf dummy",
                        "SSH_PUBKEY=authorized_key.pub",
                        "TAILSCALE_LOGIN_SERVER=https://ts.example.com;id",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            probe = f"""
set -euo pipefail
. "{SCRIPTS_DIR / 'mac' / 'lib.sh'}"
load_config "{cfg_dir}"
"""
            run = subprocess.run(["bash", "-c", probe], capture_output=True, text=True, check=False)
            self.assertNotEqual(run.returncode, 0)
            self.assertIn("TAILSCALE_LOGIN_SERVER", run.stderr)

            # Empty authorized_key.pub must NOT match ssh-add -L via empty grep pattern
            empty_cfg = tmp_path / "box-agent"
            empty_cfg.mkdir()
            (empty_cfg / "authorized_key.pub").write_text("\n", encoding="utf-8")
            (empty_cfg / "headless.conf").write_text(
                "\n".join(
                    [
                        "ADDRESS=192.0.2.20",
                        "LOGIN=exampleuser",
                        "PASSWORD_REF=cmd:printf dummy",
                        "SSH_AGENT_PUBKEY=authorized_key.pub",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            stub_bin = tmp_path / "bin"
            stub_bin.mkdir()
            ssh_add = stub_bin / "ssh-add"
            ssh_add.write_text("#!/bin/sh\necho 'ssh-ed25519 AAAAOTHER other@example.com'\n", encoding="utf-8")
            ssh_add.chmod(0o755)
            env = os.environ.copy()
            env["PATH"] = f"{stub_bin}:{env['PATH']}"
            env["SSH_AUTH_SOCK"] = "/tmp/fake-agent.sock"
            probe_agent = f"""
set -euo pipefail
. "{SCRIPTS_DIR / 'mac' / 'lib.sh'}"
load_config "{empty_cfg}"
"""
            run = subprocess.run(["bash", "-c", probe_agent], capture_output=True, text=True, env=env, check=False)
            self.assertNotEqual(run.returncode, 0)

    def test_new_config_rejects_nested_nonexistent_env_ref_crlf_and_conf_injection(self):
        pubkey = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMypJnmwSE7hhkQADVWGRLHsEeA6BU2Sj/TxykcHxHcP test@example.com"
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg_dir = tmp_path / "box"
            # Non-existent subdir inside config dir must still be rejected for env: refs
            proc = subprocess.run(
                [
                    str(SCRIPTS_DIR / "linux" / "new-config.sh"),
                    str(cfg_dir),
                    "--address",
                    "192.0.2.20",
                    "--login",
                    "exampleuser",
                    "--password-ref",
                    f"env:{cfg_dir / 'sub' / 'secret.env'}:PW",
                    "--ssh-agent-pubkey",
                    pubkey,
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("outside the config folder", proc.stderr)

            # Newline in PASSWORD_REF must not inject extra headless.conf lines
            proc = subprocess.run(
                [
                    str(SCRIPTS_DIR / "linux" / "new-config.sh"),
                    str(tmp_path / "box-nl"),
                    "--address",
                    "192.0.2.20",
                    "--login",
                    "exampleuser",
                    "--password-ref",
                    "op:op://Private/Box/pw\nADDRESS=198.51.100.99",
                    "--ssh-agent-pubkey",
                    pubkey,
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(proc.returncode, 0)

            # CRLF .pub file must produce valid JSON settings.json
            crlf_pub = tmp_path / "id_ed25519.pub"
            crlf_pub.write_bytes((pubkey + "\r\n").encode("utf-8"))
            cfg_crlf = tmp_path / "box-crlf"
            proc = subprocess.run(
                [
                    str(SCRIPTS_DIR / "linux" / "new-config.sh"),
                    str(cfg_crlf),
                    "--address",
                    "192.0.2.20",
                    "--login",
                    "exampleuser",
                    "--password-ref",
                    "op:op://Private/Box/pw",
                    "--ssh-agent-pubkey",
                    str(crlf_pub),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            parsed = json.loads((cfg_crlf / "settings.json").read_text(encoding="utf-8"))
            self.assertEqual(parsed["sshKeys"], [pubkey])

    def test_secret_run_env_rejects_symlinks_and_handles_dash_filename(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            secret = tmp_path / "real.env"
            secret.write_text("PW=s3cr3t\n", encoding="utf-8")
            os.chmod(secret, 0o600)
            link = tmp_path / "link.env"
            link.symlink_to(secret)

            proc = subprocess.run(
                [
                    str(SCRIPTS_DIR / "secret-run.sh"),
                    f"env:{link}:PW",
                    "--",
                    "/bin/sh",
                    "-c",
                    "cat <&3",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("symlink", proc.stderr)

            dash_file = tmp_path / "-secret.env"
            dash_file.write_text("PW=dashval\n", encoding="utf-8")
            os.chmod(dash_file, 0o600)
            proc = subprocess.run(
                [
                    str(SCRIPTS_DIR / "secret-run.sh"),
                    "env:-secret.env:PW",
                    "--",
                    "/bin/sh",
                    "-c",
                    "cat <&3",
                ],
                cwd=tmp_path,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(proc.stdout, "dashval")

            # bw-field must read piped JSON from stdin via python3 without clobbering stdin
            stub_bin = tmp_path / "bin"
            stub_bin.mkdir()
            (stub_bin / "bw").write_text(
                '#!/bin/sh\nprintf "%s" \'{"fields":[{"name":"api_token","value":"line1\\nline2"}]}\'\n',
                encoding="utf-8",
            )
            (stub_bin / "bw").chmod(0o755)
            env = os.environ.copy()
            env["PATH"] = f"{stub_bin}:{env['PATH']}"
            proc = subprocess.run(
                [
                    str(SCRIPTS_DIR / "secret-run.sh"),
                    "bw-field:my-item:api_token",
                    "--",
                    "/bin/sh",
                    "-c",
                    "cat <&3",
                ],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(proc.stdout, "line1\nline2")

    def test_link_fleet_sanitizes_hostname_quotes_and_rejects_newline_in_pair_token(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            raw_key = tmp_path / "source_key"
            subprocess.run(
                ["ssh-keygen", "-t", "ed25519", "-N", "", "-f", str(raw_key), "-q"],
                check=True,
            )
            cfg_dir = tmp_path / "box-linux"
            subprocess.run(
                [
                    str(SCRIPTS_DIR / "linux" / "new-config.sh"),
                    str(cfg_dir),
                    "--address",
                    "192.0.2.20",
                    "--login",
                    "exampleuser",
                    "--password-ref",
                    "cmd:printf dummy",
                    "--ssh-key-ref",
                    f"cmd:cat '{raw_key}'",
                    "--ssh-pubkey",
                    str(raw_key.with_suffix(".pub")),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            (cfg_dir / "known_hosts").write_text(
                "192.0.2.20 ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMypJnmwSE7hhkQADVWGRLHsEeA6BU2Sj/TxykcHxHcP\n",
                encoding="utf-8",
            )

            stub_bin = tmp_path / "bin"
            stub_bin.mkdir()
            ssh_log = tmp_path / "ssh.log"
            t3_stdin = tmp_path / "t3.stdin"

            (stub_bin / "hostname").write_text("#!/bin/sh\necho \"Alice's-Mac;id\"\n", encoding="utf-8")
            (stub_bin / "hostname").chmod(0o755)
            (stub_bin / "t3").write_text(
                f"#!/bin/sh\ncat > '{t3_stdin}'\n",
                encoding="utf-8",
            )
            (stub_bin / "t3").chmod(0o755)
            (stub_bin / "ssh").write_text(
                f"""#!/bin/bash
cmd="${{@: -1}}"
printf '%s\\n' "$cmd" >> "{ssh_log}"
case "$cmd" in
  *"t3 pair"*)
    echo "https://box.example.ts.net/#token=validtoken123"
    ;;
esac
exit 0
""",
                encoding="utf-8",
            )
            (stub_bin / "ssh").chmod(0o755)

            env = os.environ.copy()
            env["PATH"] = f"{stub_bin}:{env['PATH']}"
            proc = subprocess.run(
                [
                    str(SCRIPTS_DIR / "t3" / "link-fleet.sh"),
                    str(cfg_dir),
                    "--platform",
                    "linux",
                    "--direction",
                    "remote-to-local",
                ],
                capture_output=True,
                text=True,
                env=env,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            logged = ssh_log.read_text(encoding="utf-8")
            self.assertNotIn(";id", logged)
            self.assertNotIn("Alice's", logged)
            self.assertEqual(
                t3_stdin.read_text(encoding="utf-8").strip(),
                "https://box.example.ts.net validtoken123",
            )

            # URL-encoded newline in pairing token must be rejected
            (stub_bin / "ssh").write_text(
                """#!/bin/bash
cmd="${@: -1}"
case "$cmd" in
  *"t3 pair"*)
    echo "https://box.example.ts.net/#token=abc%0Aevil"
    ;;
esac
exit 0
""",
                encoding="utf-8",
            )
            proc = subprocess.run(
                [
                    str(SCRIPTS_DIR / "t3" / "link-fleet.sh"),
                    str(cfg_dir),
                    "--platform",
                    "linux",
                    "--direction",
                    "remote-to-local",
                ],
                capture_output=True,
                text=True,
                env=env,
                check=False,
            )
            self.assertNotEqual(proc.returncode, 0)

    def test_restart_scripts_validate_timeout_and_reject_unknown_options(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            raw_key = tmp_path / "source_key"
            subprocess.run(
                ["ssh-keygen", "-t", "ed25519", "-N", "", "-f", str(raw_key), "-q"],
                check=True,
            )
            for platform in ("mac", "linux", "windows"):
                cfg_dir = tmp_path / f"box-{platform}"
                subprocess.run(
                    [
                        str(SCRIPTS_DIR / platform / "new-config.sh"),
                        str(cfg_dir),
                        "--address",
                        "192.0.2.20",
                        "--login",
                        "exampleuser",
                        "--password-ref",
                        "cmd:printf dummy",
                        "--ssh-key-ref",
                        f"cmd:cat '{raw_key}'",
                        "--ssh-pubkey",
                        str(raw_key.with_suffix(".pub")),
                    ],
                    check=True,
                    capture_output=True,
                    text=True,
                )
                for bad_args in (["--timeout", "abc"], ["--timeout", "0"], ["--bogus"]):
                    with self.subTest(platform=platform, args=bad_args):
                        proc = subprocess.run(
                            [str(SCRIPTS_DIR / platform / "restart.sh"), str(cfg_dir), *bad_args],
                            capture_output=True,
                            text=True,
                            check=False,
                        )
                        self.assertNotEqual(proc.returncode, 0)
                        self.assertNotIn("key sign-in", proc.stderr)


if __name__ == "__main__":
    unittest.main()
