"""What the EVE-NG restart of 2026-12-02 (ADR 0094 Part B) showed the verify scripts lacked.

1. The scripts called whatever `python3` came first on PATH. On the Mac Mini that one had no PyYAML, so test-04's
   S3.1-S3.3 and S3.8 failed with ModuleNotFoundError, and lab.firewalls silently read as true, which turned S3.4 and
   S3.6 into checks of firewalls that are not built. Every script that runs python3 on this machine now puts the
   repo's .venv first on PATH, and test-04 stops when it cannot read lab.firewalls.
2. Three C8000v came back with an empty licence level (runbook 04: the crypto commands are hidden, the IPsec lines do
   not take effect, the tunnels run as plain GRE), and S3.4 failed without saying why. S3.2c now checks the level on
   every router whose rendered config carries IPsec and names the push-configs fix. No lab access.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
VERIFY = ROOT / "verify"
VENV_LINE = '[ -x .venv/bin/python3 ] || { echo "missing .venv/bin/python3: make bootstrap"; exit 1; }; PATH="$PWD/.venv/bin:$PATH"'
LOCAL_PY = re.compile(r"(?<![/\w.])python3\b")


def _local_python3_lines(text: str) -> list[int]:
    """Line numbers that run python3 on this machine (not inside a pod or over ssh, not the venv's own path)."""
    return [i for i, line in enumerate(text.splitlines(), 1)
            if LOCAL_PY.search(line) and "kubectl" not in line and not line.lstrip().startswith("#")]


def test_every_verify_script_that_runs_python3_here_runs_the_repos_venv() -> None:
    users = []
    for script in sorted(VERIFY.glob("test-*.sh")):
        text = script.read_text()
        uses = _local_python3_lines(text)
        if not uses:
            continue
        users.append(script.name)
        lines = text.splitlines()
        cd = next(i for i, line in enumerate(lines, 1) if line.strip() == 'cd "$(dirname "$0")/.."')
        venv = next((i for i, line in enumerate(lines, 1) if line.strip() == VENV_LINE), None)
        assert venv is not None, f"{script.name} runs python3 without the repo's .venv first on PATH"
        assert cd < venv < min(uses), f"{script.name}: the .venv line must follow the cd and precede every python3"
    assert {"test-02-oob.sh", "test-03-platform.sh", "test-04-topology.sh"} <= set(users)


def test_test04_stops_when_it_cannot_read_lab_firewalls() -> None:
    text = (VERIFY / "test-04-topology.sh").read_text()
    line = next(line for line in text.splitlines() if line.startswith("FIREWALLS="))
    assert "|| echo true" not in line, "a YAML that cannot be read must not turn the firewall checks on"
    assert "cannot read lab.firewalls" in line and "exit 1" in line


def _ipsec_routers() -> set[str]:
    topo = yaml.safe_load((ROOT / "topology" / "enterprise.yaml").read_text())
    return {name for name, node in topo["nodes"].items() if node["platform"] == "c8000v"
            and "tunnel protection" in (ROOT / "topology" / "generated" / "configs" / f"{name}.cfg").read_text()}


def test_s3_2c_checks_the_licence_on_every_router_that_carries_ipsec() -> None:
    assert _ipsec_routers() == {"dc1-wan01", "dc1-wan02", "br1-wan01", "br2-wan01"}, "isp-core01 carries no IPsec"
    text = (VERIFY / "test-04-topology.sh").read_text()
    assert re.search(r'^check "S3\.2c [^"]*licence[^"]*" c2c$', text, re.M)
    body = text[text.index("c2c() {"):text.index('check "S3.2c ')]
    for needle in ('"tunnel protection" in open', "show version | include License Level",
                   "License Level: network-advantage", "eve/build.py push-configs --only"):
        assert needle in body, needle
    assert text.index('check "S3.2c ') < text.index('check "S3.4 '), "the cause is reported before its symptom"


def test_the_runbook_and_adr_0094_name_the_check_and_the_fix() -> None:
    runbook = (ROOT / "docs" / "runbooks" / "04-eve-ng-topology.md").read_text()
    assert "S3.2c" in runbook and "push-configs --only" in runbook
    adr = next((ROOT / "docs" / "adr").glob("0094-*.md")).read_text()
    part_b = adr[adr.index("### Part B"):]
    assert "S3.2c" in part_b and "push-configs --only" in part_b
