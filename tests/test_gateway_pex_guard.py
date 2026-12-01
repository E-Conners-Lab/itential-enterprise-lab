"""ADR 0090: gateway5-pex-guard puts the Gateway 5 netsdk pex key right between runs of the gateway play.

The server and the runner both write gateway/<cluster>/netsdk/v1/metadata/pexFilename, last writer wins, and the server
rewrites it with its own musl pex every time it reconnects to Gateway Manager. The guard on iag-01 reads the key every
minute and restarts the runner when it names any other pex. These tests pin the script, its units and the play that
installs them, and run the rendered script against a fake `docker` to prove what it does: a second sighting before the
first restart, a doubling wait between restarts, a stop after three, nothing while terraform runs, nothing on a key it
cannot read. No lab access.
"""

from __future__ import annotations

import os
import stat
import subprocess
import time
from pathlib import Path

import jinja2
import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
HA2 = yaml.safe_load((ROOT / "itential" / "ha2" / "versions.yaml").read_text())
SCRIPT = ROOT / "itential" / "ha2" / "gateway5-pex-guard.sh.j2"
COMPOSE = (ROOT / "itential" / "ha2" / "gateway.compose.yml.j2").read_text()
PLAY_PATH = ROOT / "ansible" / "playbooks" / "platform-ha2-gateway.yml"
PLAY = PLAY_PATH.read_text()
RUNBOOK = (ROOT / "docs" / "runbooks" / "08-production-ha2-and-migration.md").read_text()
VERIFY = (ROOT / "verify" / "test-08-platform-ha2.sh").read_text()
ADR = ROOT / "docs" / "adr" / "0090-a-guard-restarts-the-gateway-runner-when-the-store-names-the-servers-pex.md"

KEY = "gateway/lab/netsdk/v1/metadata/pexFilename"
RUNNER_PEX = "netsdk-glibc-linux-amd64.pex"
SERVER_PEX = "netsdk-musl-linux-amd64.pex"
RETRY_AFTER = 300


def _render() -> str:
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, keep_trailing_newline=True)
    return env.from_string(SCRIPT.read_text()).render(gateway=HA2["gateway"])


def _gateway_play_tasks() -> list[dict]:
    return yaml.safe_load(PLAY)[0]["tasks"]


def _task(name_start: str) -> dict:
    return next(t for t in _gateway_play_tasks() if t["name"].startswith(name_start))


# --- the oracle and the rendered script -------------------------------------------------------------------------------


def test_the_runner_pex_is_the_glibc_one_the_runner_image_carries() -> None:
    assert HA2["gateway"]["runner_pex"] == RUNNER_PEX
    assert HA2["gateway"]["cluster_id"] == "lab"


def test_the_script_reads_the_clusters_pex_key_from_its_own_etcd() -> None:
    text = _render()
    assert f"KEY='{KEY}'" in text
    assert f"RUNNER_PEX='{RUNNER_PEX}'" in text
    assert f"ENDPOINT='127.0.0.1:{HA2['gateway']['etcd_port']}'" in text
    # the container names the compose file gives them
    assert "ETCD=etcd" in text and "container_name: etcd" in COMPOSE
    assert "RUNNER=gateway5-runner" in text and "container_name: gateway5-runner" in COMPOSE


def test_the_script_only_reads_the_store_and_only_restarts_the_runner() -> None:
    text = _render()
    docker = [ln.strip() for ln in text.splitlines() if "docker " in ln and not ln.lstrip().startswith("#")]
    verbs = sorted({ln.split("docker ", 1)[1].split()[0] for ln in docker})
    assert verbs == ["exec", "restart", "top"], docker
    assert 'get --print-value-only "$KEY"' in text
    for write in ("etcdctl put", " put ", " del ", "compact", "defrag"):
        assert write not in text, f"the guard must never write the store ({write!r})"
    assert 'docker restart "$RUNNER"' in text
    assert "docker restart gateway5" not in text and "compose" not in text.split("set -euo pipefail", 1)[1]


def test_the_script_holds_no_secret_and_takes_none_from_the_environment() -> None:
    text = _render()
    code = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))
    for marker in ("--user", "--password", "TOKEN", "PASSWORD", ".env", "vault", "VAULT"):
        assert marker not in code, marker
    # the only variable it takes from the environment is systemd's StateDirectory
    assert '"${STATE_DIRECTORY:-/var/lib/gateway5-pex-guard}"' in text


def test_the_back_off_constants_are_the_adrs() -> None:
    text = _render()
    assert f"RETRY_AFTER={RETRY_AFTER}" in text and "MAX_RESTARTS=3" in text
    assert "wait=$((RETRY_AFTER * (1 << (n - 1))))" in text


def test_the_script_is_bash_with_errexit() -> None:
    text = _render()
    assert text.startswith("#!/usr/bin/env bash\n")
    assert "set -euo pipefail" in text
    subprocess.run(["bash", "-n"], input=text, text=True, check=True)


# --- the units and the play -------------------------------------------------------------------------------------------


def test_the_service_is_a_oneshot_bound_to_docker_with_its_own_state_directory() -> None:
    unit = _task("Netsdk pex guard service")["ansible.builtin.copy"]
    assert unit["dest"] == "/etc/systemd/system/gateway5-pex-guard.service"
    body = unit["content"]
    for line in (
        "Type=oneshot",
        "ExecStart=/usr/local/sbin/gateway5-pex-guard.sh",
        "StateDirectory=gateway5-pex-guard",
        "SyslogIdentifier=gateway5-pex-guard",
        "After=docker.service",
        "Requisite=docker.service",  # never starts Docker itself
        "NoNewPrivileges=yes",
    ):
        assert line in body.splitlines(), line
    # the timer is what runs it: no Restart= loop and no [Install] of its own
    assert "Restart=" not in body and "[Install]" not in body


def test_the_timer_runs_the_guard_every_minute_from_boot() -> None:
    unit = _task("Netsdk pex guard timer (every minute)")["ansible.builtin.copy"]
    assert unit["dest"] == "/etc/systemd/system/gateway5-pex-guard.timer"
    body = unit["content"].splitlines()
    assert "OnCalendar=minutely" in body and "WantedBy=timers.target" in body


def test_the_play_installs_the_script_where_the_service_runs_it() -> None:
    script = _task("Netsdk pex guard script")["ansible.builtin.template"]
    assert script["src"] == "../../itential/ha2/gateway5-pex-guard.sh.j2"
    assert script["dest"] == "/usr/local/sbin/gateway5-pex-guard.sh" and script["mode"] == "0755"
    timer = _task("Netsdk pex guard timer enabled")["ansible.builtin.systemd"]
    assert timer["name"] == "gateway5-pex-guard.timer" and timer["enabled"] is True
    assert "pex_guard_timer is changed" in timer["state"] and "pex_guard_service is changed" in timer["daemon_reload"]
    once = _task("The guard reads the key now")["ansible.builtin.systemd"]
    assert once == {"name": "gateway5-pex-guard.service", "state": "started"}


def test_the_guard_is_installed_after_the_runner_registered_and_the_play_still_restarts_the_runner() -> None:
    names = [t["name"] for t in _gateway_play_tasks()]
    restart = names.index("Runner re-registers its netsdk services after the server (the store keeps the last writer's paths)")
    registered = names.index("Runner registered in the cluster store (the server hands every execution to it)")
    script = next(i for i, n in enumerate(names) if n.startswith("Netsdk pex guard script"))
    once = next(i for i, n in enumerate(names) if n.startswith("The guard reads the key now"))
    assert restart < registered < script < once
    assert _gateway_play_tasks()[restart]["ansible.builtin.command"]["cmd"] == "docker compose restart gateway5-runner"


def test_the_verify_checks_the_timer_and_the_docs_name_the_guard() -> None:
    assert '"systemctl is-active gateway5-pex-guard.timer"' in VERIFY
    assert "gateway5-pex-guard" in RUNBOOK and "ADR 0090" in RUNBOOK
    assert ADR.exists(), ADR
    assert "gateway5-pex-guard" in ADR.read_text()


# --- the rendered script against a fake docker ------------------------------------------------------------------------

FAKE_DOCKER = """#!/bin/sh
echo "$*" >> "$FAKE/calls"
case "$1" in
  exec) [ -f "$FAKE/exec_fail" ] && exit 1; cat "$FAKE/value" 2>/dev/null; exit 0 ;;
  top) [ -f "$FAKE/top" ] || exit 1; cat "$FAKE/top" ;;
  restart) [ -f "$FAKE/restart_fail" ] && exit 1; echo "$2" ;;
  *) exit 2 ;;
esac
"""
TOP_IDLE = "PID COMMAND\n1234 iagctl\n"
TOP_TERRAFORM = "PID COMMAND\n1234 iagctl\n2345 python3\n3456 terraform\n"


class Guard:
    def __init__(self, tmp: Path) -> None:
        self.bin, self.fake, self.state = tmp / "bin", tmp / "fake", tmp / "state"
        for d in (self.bin, self.fake, self.state):
            d.mkdir()
        docker = self.bin / "docker"
        docker.write_text(FAKE_DOCKER)
        docker.chmod(docker.stat().st_mode | stat.S_IXUSR)
        self.script = tmp / "gateway5-pex-guard.sh"
        self.script.write_text(_render())
        (self.fake / "top").write_text(TOP_IDLE)

    def key(self, value: str) -> None:
        (self.fake / "value").write_text(value)

    def run(self) -> subprocess.CompletedProcess[str]:
        env = {
            "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
            "STATE_DIRECTORY": str(self.state),
            "FAKE": str(self.fake),
        }
        return subprocess.run(["bash", str(self.script)], env=env, capture_output=True, text=True, timeout=30)

    def calls(self) -> list[str]:
        f = self.fake / "calls"
        return f.read_text().splitlines() if f.exists() else []

    def restarts(self) -> list[str]:
        return [c for c in self.calls() if c.startswith("restart ")]

    def tried(self) -> list[int]:
        f = self.state / "restarts"
        return [int(x) for x in f.read_text().split()] if f.exists() else []

    def tried_ago(self, *ages: int) -> None:
        """A flip already seen, with restarts tried `ages` seconds ago (oldest first)."""
        now = int(time.time())
        (self.state / "seen").write_text(f"{now - 3600}\n")
        (self.state / "restarts").write_text("".join(f"{now - a}\n" for a in ages))


@pytest.fixture
def guard(tmp_path: Path) -> Guard:
    return Guard(tmp_path)


@pytest.mark.parametrize(
    "value",
    [
        f"{RUNNER_PEX}\n",
        f"/var/lib/gateway/netsdk/{RUNNER_PEX}\n",
        f'"{RUNNER_PEX}"\n',
        f'"/var/lib/gateway/netsdk/{RUNNER_PEX}"\r\n',
    ],
)
def test_the_runners_pex_changes_nothing(guard: Guard, value: str) -> None:
    guard.key(value)
    r = guard.run()
    assert r.returncode == 0, r.stderr
    assert guard.restarts() == [] and r.stdout == ""
    assert not any(guard.state.iterdir())


def test_the_key_is_read_from_etcd_with_a_get_and_nothing_else(guard: Guard) -> None:
    guard.key(f"{RUNNER_PEX}\n")
    guard.run()
    (call,) = guard.calls()
    assert call.startswith("exec etcd etcdctl --endpoints=127.0.0.1:2379 ")
    assert call.endswith(f"get --print-value-only {KEY}")


def test_the_first_sighting_restarts_nothing_and_the_second_restarts_the_runner(guard: Guard) -> None:
    guard.key(f"/opt/gateway/{SERVER_PEX}\n")
    first = guard.run()
    assert first.returncode == 0 and guard.restarts() == []
    assert (guard.state / "seen").exists()
    assert first.stdout.startswith(f"<4>{KEY} names {SERVER_PEX}, not the runner's {RUNNER_PEX}")

    second = guard.run()
    assert second.returncode == 0, second.stdout + second.stderr
    assert guard.restarts() == ["restart gateway5-runner"]
    assert len(guard.tried()) == 1
    assert second.stdout.startswith("<4>restarted gateway5-runner")
    assert "restart 1 of 3" in second.stdout


def test_a_fix_clears_the_state(guard: Guard) -> None:
    guard.tried_ago(120)
    guard.key(f"{RUNNER_PEX}\n")
    r = guard.run()
    assert r.returncode == 0
    assert r.stdout.startswith(f"<5>{KEY} names the runner's {RUNNER_PEX} again after 1 restart(s)")
    assert not any(guard.state.iterdir())


@pytest.mark.parametrize(
    ("ages", "restarts"),
    [
        ((RETRY_AFTER - 60,), False),  # one tried 4 min ago: the second waits 5
        ((RETRY_AFTER + 60,), True),
        ((2000, 2 * RETRY_AFTER - 60), False),  # two tried: the third waits 10 min after the second
        ((2000, 2 * RETRY_AFTER + 60), True),
    ],
)
def test_each_further_restart_waits_twice_as_long(guard: Guard, ages: tuple[int, ...], restarts: bool) -> None:
    guard.tried_ago(*ages)
    guard.key(f"{SERVER_PEX}\n")
    r = guard.run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert bool(guard.restarts()) is restarts
    assert len(guard.tried()) == len(ages) + restarts
    if not restarts:
        assert r.stdout.startswith(f"<6>{KEY} still names {SERVER_PEX}; restart {len(ages) + 1} of 3 in ")


def test_after_three_restarts_it_stops_and_fails_loudly(guard: Guard) -> None:
    guard.tried_ago(7200, 7000, 6000)
    guard.key(f"{SERVER_PEX}\n")
    r = guard.run()
    assert r.returncode == 1
    assert guard.restarts() == [] and len(guard.tried()) == 3
    assert r.stdout.startswith(f"<3>{KEY} still names {SERVER_PEX} after 3 restarts of gateway5-runner")


def test_nothing_restarts_while_terraform_runs_in_the_runner(guard: Guard) -> None:
    guard.tried_ago()
    (guard.fake / "top").write_text(TOP_TERRAFORM)
    guard.key(f"{SERVER_PEX}\n")
    r = guard.run()
    assert r.returncode == 0
    assert guard.restarts() == [] and guard.tried() == []
    assert "terraform is running in gateway5-runner" in r.stdout


def test_a_runner_docker_top_cannot_read_is_restarted(guard: Guard) -> None:
    guard.tried_ago()
    (guard.fake / "top").unlink()  # docker top fails: a stopped runner runs no terraform
    guard.key(f"{SERVER_PEX}\n")
    assert guard.run().returncode == 0
    assert guard.restarts() == ["restart gateway5-runner"]


def test_a_key_it_cannot_read_changes_nothing_and_fails(guard: Guard) -> None:
    guard.tried_ago(120)
    before = sorted(p.read_text() for p in guard.state.iterdir())
    (guard.fake / "exec_fail").touch()
    r = guard.run()
    assert r.returncode == 1 and r.stdout.startswith("<3>cannot read")
    assert guard.restarts() == []
    assert sorted(p.read_text() for p in guard.state.iterdir()) == before


def test_an_empty_key_changes_nothing(guard: Guard) -> None:
    guard.key("")
    r = guard.run()
    assert r.returncode == 0 and r.stdout.startswith("<5>")
    assert guard.restarts() == [] and not any(guard.state.iterdir())


def test_a_failed_restart_still_counts_toward_the_back_off(guard: Guard) -> None:
    guard.tried_ago()
    (guard.fake / "restart_fail").touch()
    guard.key(f"{SERVER_PEX}\n")
    r = guard.run()
    assert r.returncode == 1 and r.stdout.startswith("<3>docker restart gateway5-runner failed")
    assert len(guard.tried()) == 1
    # the next check waits RETRY_AFTER instead of trying again at once
    (guard.fake / "restart_fail").unlink()
    assert guard.run().returncode == 0
    assert guard.restarts() == ["restart gateway5-runner"]  # only the failed attempt
