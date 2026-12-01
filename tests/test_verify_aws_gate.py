"""verify/test-06-flowai.sh, the AWS VPN agent checks (S4d.5l cloud-status, 5m cloud-status-local, 5n/5o
tunnel-diagnostics and its twin). They need a deployment, which is up only between a Deploy and its Tear Down
(ADR 0068). With the VPN torn down on purpose (2026-11-27, 2026-12-01) they went red on a healthy platform: 5l/5m found
no strongSwan address and 5n's agent proposed a fix for a tunnel that did not exist. They are now opt-in like
test-13a: without AWS_VPN=1 they SKIP with the reason and read nothing; with it, terraform-run outputs are read once and
an empty state or an unreadable answer FAILs them. The skip depends on the flag, never on what a target answers
(verify/README.md). These run the script's own bash functions against canned terraform-run answers."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
VERIFY = ROOT / "verify" / "test-06-flowai.sh"
TEXT = VERIFY.read_text()
GATED = ("S4d.5l", "S4d.5m", "S4d.5n", "S4d.5o")
NAMES = {
    "S4d.5l": "S4d.5l cloud-status reports",
    "S4d.5m": "S4d.5m cloud-status-local names",
    "S4d.5n": "S4d.5n tunnel-diagnostics reads",
    "S4d.5o": "S4d.5o tunnel-diagnostics-local reads",
}
EIP = "198.51.100.20"
REASON = "needs a live AWS deployment; run with AWS_VPN=1"


def _answer(outputs, rc: int = 0) -> str:
    return json.dumps({"result": {"return_code": rc, "stdout_json": {"action": "outputs", "outputs": outputs}}})


DEPLOYED = _answer({"strongswan_eip": EIP, "strongswan_instance_id": "i-0abc"})
EMPTY = _answer({})


def _fn(name: str) -> str:
    """One function definition from the script, one line or many (closed by a `}` alone on its line)."""
    m = re.search(rf"^{name}\(\) *\{{(?:[^\n]*\}}$|.*?\n\}}$)", TEXT, re.M | re.S)
    assert m, f"verify 06 lacks {name}()"
    return m.group(0)


def _run(answer: str, *, aws_vpn: str = "1", only: str = "") -> tuple[str, int]:
    """The gate as the script runs it: a stub iap answers terraform-run and counts its calls; each check's function
    reports the address it was given, as c19/c20 take it. Returns (stdout, terraform-run calls)."""
    lines = [
        "set -uo pipefail",
        f"PY={sys.executable}",
        "PLATFORM=https://itential.example",
        "fail=0; pass=0",
        'CALLS=$(mktemp); trap \'rm -f "$CALLS" /tmp/verify06.$$\' EXIT',
        f"iap() {{ echo call >>\"$CALLS\"; cat <<'EOF'\n{answer}\nEOF\n}}",
        *(_fn(f) for f in ("ok", "bad", "selected", "check", "aws_vpn_state", "aws_check", "aws_eip")),
        'AWS_STATE=""',
        f"AWS_VPN='{aws_vpn}'",
        f"ONLY='{only}'",
        'probe() { local eip; eip=$(aws_eip) || { echo "$eip"; return 1; }; echo "ran with ${eip}"; }',
        *(f'aws_check "{NAMES[c]} (probe)" probe' for c in GATED),
        'echo "passed=${pass} failed=${fail} calls=$(wc -l <"$CALLS" | tr -d " ")"',
    ]
    run = subprocess.run(["bash", "-c", "\n".join(lines)], cwd=ROOT, capture_output=True, text=True, timeout=60,
                         check=True)
    calls = int(re.search(r"calls=(\d+)", run.stdout).group(1))
    return run.stdout, calls


@pytest.mark.parametrize("answer", [DEPLOYED, EMPTY, "not json"])
@pytest.mark.parametrize("flag", ["", "0", "yes"])
def test_without_aws_vpn_1_all_four_skip_with_the_reason_and_read_nothing(answer: str, flag: str) -> None:
    """Whatever terraform-run would say: the skip depends on the flag, never on a target."""
    out, calls = _run(answer, aws_vpn=flag)
    for c in GATED:
        assert f"SKIP  {NAMES[c]}" in out, out
    assert out.count(f"      {REASON}") == 4
    assert "ran with" not in out and "passed=0 failed=0" in out and calls == 0


def test_a_deployment_runs_them_with_its_address_reading_terraform_run_once() -> None:
    out, calls = _run(DEPLOYED)
    for c in GATED:
        assert f"PASS  {NAMES[c]}" in out, out
    assert out.count(f"ran with {EIP}") == 4 and "SKIP" not in out and "passed=4 failed=0" in out and calls == 1


def test_aws_vpn_1_with_nothing_deployed_fails_with_the_reason() -> None:
    out, calls = _run(EMPTY)
    assert "SKIP" not in out and "passed=0 failed=4" in out and calls == 1
    assert out.count("AWS_VPN=1 but terraform-run outputs say nothing is deployed") == 4


@pytest.mark.parametrize("answer", [_answer({}, rc=1), _answer(None), json.dumps({"result": {}}), "not json", ""])
def test_outputs_that_cannot_be_read_fail(answer: str) -> None:
    """A Gateway that does not answer is a fault, told apart from an empty state."""
    out, _ = _run(answer)
    assert "SKIP" not in out and "passed=0 failed=4" in out
    assert out.count("terraform-run outputs did not answer") == 4, out


def test_only_leaves_terraform_run_unread_when_no_aws_check_is_selected() -> None:
    out, calls = _run(DEPLOYED, only="S4c.2")
    assert calls == 0 and out.count("SKIP  ") == 4 and REASON not in out and "passed=0 failed=0" in out
    out, calls = _run(DEPLOYED, only="S4d.5m")
    assert calls == 1 and f"PASS  {NAMES['S4d.5m']}" in out and "passed=1 failed=0" in out


@pytest.mark.parametrize("c", GATED)
def test_each_aws_check_goes_through_the_gate(c: str) -> None:
    assert re.search(rf'^aws_check "{re.escape(NAMES[c])}', TEXT, re.M), f"{c} is not gated by aws_check"
    assert not re.search(rf'^check "{re.escape(c)} ', TEXT, re.M), f"{c} still runs through plain check"


def test_only_the_aws_checks_are_gated_and_the_readme_says_so() -> None:
    assert sorted(re.findall(r'^aws_check "(\S+) ', TEXT, re.M)) == sorted(GATED)
    readme = (ROOT / "verify" / "README.md").read_text()
    assert "test-06-flowai.sh" in readme and "S4d.5l-o" in readme and "AWS_VPN=1" in readme
    assert "never on whether a target answers" in readme


@pytest.mark.parametrize("fn", ["c21", "c22"])
def test_tunnel_checks_open_no_incident_without_a_deployment(fn: str) -> None:
    """5n/5o need a tunnel to be healthy: under AWS_VPN=1 with nothing deployed they fail before a PDI incident is
    opened or a session spends tokens."""
    body = _fn(fn)
    assert body.index("aws_eip") < body.index("td_setup")
    script = "\n".join([
        _fn("aws_eip"),
        'AWS_STATE=absent; MARK=""',
        'td_setup() { MARK=incident; }; run_agent() { MARK="${MARK} session"; }; td_judge() { :; }',
        body,
        f'{fn}; rc=$?; echo "rc=${{rc}} mark=${{MARK}}"',
    ])
    run = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30, check=True)
    assert "rc=1 mark=" in run.stdout and "incident" not in run.stdout and "session" not in run.stdout
