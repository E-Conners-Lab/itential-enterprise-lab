"""ADR 0094: EVE-NG grows for the separate design-lab project (VM 300 RAM 128 -> 168 GB, disk 200 -> 350 GB).

docs/resource-budget.md is the oracle and these tests hold its arithmetic. The node ceiling inside EVE-NG is 155 GB;
this repository's labs keep their 115 GB share (tests/test_topology.py and tests/test_skills_lab.py hold them to it),
design-lab gets the other 40 GB, and VM RAM minus ceiling stays 13 GB, the gap design-lab subtracts from EVE-NG's
reported total. The labs that run today plus design-lab's planned labs are checked against the ceiling, from the
topologies, not from prose. No lab access.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
BUDGET = (ROOT / "docs" / "resource-budget.md").read_text()
ENTERPRISE = yaml.safe_load((ROOT / "topology" / "enterprise.yaml").read_text())
SKILLS = yaml.safe_load((ROOT / "topology" / "skills-lab.yaml").read_text())
HOST_GB = 6  # EVE-NG host OS, Docker, KSM (section 3)
GAP_GB = 13  # VM RAM - ceiling: 128 - 115 before ADR 0094; design-lab's eve_reserved_gb
DESIGN_LAB_LABS_GB = {"walking skeleton": 16, "prototype-0": 36, "prototype-0 at 6 GB C8000v": 50}  # its spec 05


def _section(start: str, end: str) -> str:
    return BUDGET[BUDGET.index(start):BUDGET.index(end)]


def _eve_vm() -> tuple[int, int, int]:
    m = re.search(r"^\| 300 `eve-ng` \(existing\) \| - \| [^|]+ \| (\d+) \| (\d+) \| (\d+) \|", BUDGET, re.M)
    assert m, "VM 300's row is missing from section 2"
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def _sec3_value(label: str) -> int:
    m = re.search(rf"^\| {re.escape(label)} \| \| \| \| \| \| (\d+) \|$", _section("## 3. EVE-NG", "## 4."), re.M)
    assert m, f"section 3 has no '{label}' row"
    return int(m.group(1))


def _gb(nodes: dict) -> float:
    return sum(n["ram"] for n in nodes.values()) / 1024


def test_vm_300_is_168_gb_with_a_350_gb_disk() -> None:
    vcpu, ram, disk = _eve_vm()
    assert (vcpu, ram, disk) == (24, 168, 350), "350 GB since Part A measured 150 GB used (2026-12-01)"
    assert "## 3. EVE-NG internal budget (inside VM 300: 24 vCPU / 168 GB)" in BUDGET
    assert "| EVE-NG internal | 24 vCPU / 168 GB given to VM 300 | nodes sized so that summed RAM <= 155 GB" in BUDGET


def test_the_ceiling_is_the_two_shares_and_keeps_the_13_gb_gap() -> None:
    ceiling, ours, theirs = _sec3_value("Ceiling"), _sec3_value("This repository's share"), _sec3_value(
        "design-lab's share (section 3b)")
    assert (ceiling, ours, theirs) == (155, 115, 40)
    assert ours + theirs == ceiling
    assert _eve_vm()[1] - ceiling == GAP_GB, "design-lab subtracts this gap from EVE-NG's reported total"


def test_the_guards_keep_this_repositorys_labs_inside_their_share() -> None:
    for name in ("test_topology.py", "test_skills_lab.py"):
        assert "EVE_RAM_SHARE_MB = 115 * 1024" in (ROOT / "tests" / name).read_text(), name
    s37 = (ROOT / "verify" / "test-04-topology.sh").read_text()
    assert "sys.exit(0 if total + 6*1024 <= 115*1024 else 1)" in s37, "S3.7 checks the enterprise lab's share"


def test_design_labs_planned_labs_fit_beside_what_runs_today() -> None:
    """Today: the enterprise lab without firewalls and the skills lab's scratch routers (ADR 0084), plus the host."""
    running = _gb({k: v for k, v in ENTERPRISE["nodes"].items() if v["role"] != "firewall"}) + _gb(SKILLS["nodes"])
    assert round(running) == 91
    for lab, gb in DESIGN_LAB_LABS_GB.items():
        assert running + HOST_GB + gb <= _sec3_value("Ceiling"), f"design-lab's {lab} ({gb} GB) does not fit"
    assert running + HOST_GB + DESIGN_LAB_LABS_GB["prototype-0"] > 115, "without ADR 0094 Prototype-0 would not fit"


def test_with_the_firewalls_on_only_the_4_gb_prototype_fits() -> None:
    """The firewall track deletes the scratch lab first (ADR 0084): 105 GB of enterprise nodes + host."""
    full = _gb(ENTERPRISE["nodes"]) + HOST_GB
    assert round(full) == 111
    assert full + DESIGN_LAB_LABS_GB["prototype-0"] <= 155 < full + DESIGN_LAB_LABS_GB["prototype-0 at 6 GB C8000v"]
    sec3b = _section("### 3b. design-lab's share (ADR 0094)", "## 4.")
    assert "147 GB and still fits" in sec3b and "the 50 GB fallback does not (161)" in sec3b


def test_section_3b_states_the_numbers_the_tests_compute() -> None:
    sec3b = _section("### 3b. design-lab's share (ADR 0094)", "## 4.")
    for row in ("| Walking skeleton | 4 | 16 | 113 of 155 |",
                "| Prototype-0 (C8000v at 4 GB, assumed; its V-03) | 7 C8000v + 2 vEOS | 36 | 133 of 155 |",
                "| Prototype-0 at the 6 GB C8000v fallback | 7 C8000v + 2 vEOS | 50 | 147 of 155 |"):
        assert row in sec3b, row
    assert "200 -> 350 GB" in sec3b and "150 GB" in sec3b


def test_the_disk_total_adds_up_and_stays_under_the_allocation_ceiling() -> None:
    rows = re.findall(r"^\| (?:\d+ )?`[^`]+`[^|]*\| [^|]* \| [^|]+ \| \d+ \| \d+ \| (\d+) \|",
                      _section("## 2.", "## 3."), re.M)
    total = int(re.search(r"^\| \*\*Total\*\* \| \| \| \*\*\d+\*\* \| \*\*\d+\*\* \| \*\*([\d,]+)\*\* \|",
                          BUDGET, re.M).group(1).replace(",", ""))
    assert total == 1385 and total <= 1500
    assert rows and sum(int(r) for r in rows) == total, "section 2's disk column sums to its total"


def test_part_a_sizes_the_disk_for_150_gb_free_on_this_vms_layout() -> None:
    """Measured 2026-12-01: virtio0 200G, LVM on /dev/vda3, ext4 / 195G with 150G used; pool 31.46 %."""
    adr = next((ROOT / "docs" / "adr").glob("0094-*.md")).read_text()
    part_a = adr[adr.index("### Part A"):adr.index("### Part B")]
    for needle in ("qm resize 300 virtio0 350G", "growpart /dev/vda 3 && pvresize /dev/vda3 && lvextend -r -l +100%FREE",
                   "at most 175 GB used", "at least 150 GB available"):
        assert needle in part_a, needle
    assert "/dev/sda" not in adr, "this VM's disk is virtio (vda)"
    fs_gb = 350 - 2 - 5  # /boot and the 1M BIOS partition, then LVM and ext4 overhead (198G LV -> 195G here)
    assert fs_gb * 0.95 - 175 >= 150, "ext4 keeps 5 % for root: 175 GB used still leaves 150 GB available"
    assert 195 * 0.95 - 150 < 150, "the 300 GB that was planned is short at today's 150 GB used"


def test_the_first_lever_gives_design_labs_40_gb_back() -> None:
    levers = _section("## 5. Levers", "## 6.")
    assert "1. **Give design-lab's 40 GB back: EVE-NG 168 -> 128 GB** (ADR 0094" in levers


def test_the_pid_records_the_amendment_and_the_adr_the_procedure() -> None:
    pid = (ROOT / "docs" / "PID.md").read_text()
    assert re.search(r"^\| 1\.56 \| 2026-12-01 \| ADR 0094", pid, re.M)
    assert re.search(r"^\| 1\.57 \| 2026-12-01 \| ADR 0094.*350 GB", pid, re.M), "the measured disk size"
    assert pid.index("| 1.57 |") < pid.index("| 1.56 |"), "newest amendment first"
    assert pid.index("| 1.56 |") < pid.index("| 1.55 |"), "newest amendment first"
    adr = next((ROOT / "docs" / "adr").glob("0094-*.md")).read_text()
    assert re.search(r"^# 0094 — ", adr, re.M)
    for needle in ("qm set 300 --memory 172032", "qm resize 300", "owner's go", "eve/build.py stop",
                   "--topology topology/skills-lab.yaml stop", "Alertmanager", "df -BG /"):
        assert needle in adr, needle
    assert adr.index("eve/build.py stop") < adr.index("qm set 300 --memory 172032"), "every lab stops before the resize"
