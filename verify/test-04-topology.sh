#!/usr/bin/env bash
# Phase 4 verification: EVE-NG network topology (PID S3 criteria 1-7). Read-only.
# Intent: topology/enterprise.yaml + topology/ipam.yaml + docs/image-manifest.md.
# State: EVE-NG REST API, NetBox API, the devices themselves over SSH/eAPI/XML-API via oob-gw.
set -uo pipefail
cd "$(dirname "$0")/.."
# The repo's own Python first on PATH, so every python3 below has PyYAML (2026-12-02: the Mac Mini's python3 had
# none, and test-04 failed four checks and read lab.firewalls as true)
[ -x .venv/bin/python3 ] || { echo "missing .venv/bin/python3: make bootstrap"; exit 1; }; PATH="$PWD/.venv/bin:$PATH"
[ -f .env ] || { echo "missing .env"; exit 1; }
set -a; . ./.env; set +a
: "${EVE_HOST:?}" "${EVE_USERNAME:?}" "${EVE_PASSWORD:?}" "${NETBOX_URL:?}" "${NETBOX_TOKEN:?}" "${AUTOMATION_PASSWORD:?}"
LAB=${EVE_LAB:-/enterprise.unl}
SSH="ssh -o BatchMode=yes -o ConnectTimeout=8 -o StrictHostKeyChecking=accept-new"
ts=$(date -u +%Y%m%dT%H%M%SZ)
fail=0; pass=0; deferred=0
FIREWALLS=$(python3 -c "import yaml;print(str(yaml.safe_load(open('topology/enterprise.yaml'))['lab'].get('firewalls', True)).lower())") || { echo "cannot read lab.firewalls from topology/enterprise.yaml"; exit 1; }
defer(){ echo "DEFER $1 (lab.firewalls=false: firewalls not built yet)"; deferred=$((deferred+1)); }
ok()   { echo "PASS  $1"; pass=$((pass+1)); }
bad()  { echo "FAIL  $1"; fail=$((fail+1)); }
check(){ local name=$1; shift; if "$@" >/tmp/verify04.$$ 2>&1; then ok "$name"; else bad "$name"; sed 's/^/      /' /tmp/verify04.$$ | head -10; fi; }
nb()   { curl -s -m 20 -H "Authorization: Token ${NETBOX_TOKEN}" "${NETBOX_URL}/api/$1"; }
C=$(mktemp); trap 'rm -f "$C" /tmp/verify04.$$' EXIT
eve_login() { curl -sk -m 15 -c "$C" -H "Content-Type: application/json" -d "{\"username\":\"${EVE_USERNAME}\",\"password\":\"${EVE_PASSWORD}\",\"html5\":\"-1\"}" "https://${EVE_HOST}/api/auth/login" | python3 -c "import sys,json;sys.exit(0 if json.load(sys.stdin).get('status')=='success' else 1)"; }
eve()  { curl -sk -m 30 -b "$C" "https://${EVE_HOST}/api/labs${LAB}/$1"; }
mkdir -p verify/results; exec > >(tee "verify/results/${ts}-04-topology.log") 2>&1
echo "# test-04-topology ${ts}"
eve_login || { bad "EVE-NG login"; echo; echo "passed=0 failed=8"; exit 1; }
[ -f topology/enterprise.yaml ] || { bad "topology/enterprise.yaml missing"; echo; echo "passed=0 failed=8"; exit 1; }

# --- S3.1 lab exists; every YAML node exists in EVE-NG and is running ------------------------
c1() {
  local nodes; nodes=$(eve nodes) || return 1
  python3 - "$nodes" <<'PY'
import json, sys, yaml
t = yaml.safe_load(open("topology/enterprise.yaml"))
want = {n: v for n, v in t["nodes"].items() if t["lab"].get("firewalls", True) or v["role"] != "firewall"}
raw = json.loads(sys.argv[1])
if raw.get("status") != "success": print("EVE-NG:", raw.get("message")); sys.exit(1)
have = {n["name"]: n for n in raw["data"].values()}
missing = sorted(set(want) - set(have)); extra = sorted(set(have) - set(want))
notrun = sorted(n for n in want if n in have and have[n].get("status") != 2)
errs = []
if missing: errs.append(f"missing in EVE-NG: {missing}")
if extra: errs.append(f"unexpected in EVE-NG: {extra}")
if notrun: errs.append(f"not running: {notrun}")
if errs: print("\n".join(errs)); sys.exit(1)
print(f"{len(have)} nodes present and running")
PY
}
check "S3.1 every node in topology/enterprise.yaml exists in EVE-NG ${LAB} and is running" c1

# --- S3.2 every node answers SSH on its OOB address ---------------------------------------------
c2() {
  python3 - <<'PY' > /tmp/verify04-hosts.$$ || return 1
import yaml
t = yaml.safe_load(open("topology/enterprise.yaml"))
for n, v in t["nodes"].items():
    if v["role"] == "firewall" and not t["lab"].get("firewalls", True):
        continue
    print(n, v["mgmt_ip"], v["platform"])
PY
  local bad_hosts=""
  # bash scopes `local` dynamically: do not reuse check()'s `name` here or the label goes blank
  while read -r h_name h_ip h_plat; do
    case "$h_plat" in win11) nc -z -w 3 "$h_ip" 3389 >/dev/null 2>&1 || bad_hosts="$bad_hosts $h_name(rdp)";; *) nc -z -w 3 "$h_ip" 22 >/dev/null 2>&1 || bad_hosts="$bad_hosts $h_name(ssh)";; esac
  done < /tmp/verify04-hosts.$$
  rm -f /tmp/verify04-hosts.$$
  [ -z "$bad_hosts" ] || { echo "unreachable:$bad_hosts"; return 1; }
}
check "S3.2 every node answers on its management address (ssh, or rdp for Windows)" c2

# --- S3.2b the running hostname and NTP server of every C8000v and vEOS equal its rendered startup config ---------
# Issue #18: all five C8000v booted as `hostname Router` and without `ntp server vrf MGMT`, and nothing here noticed
# (the other checks reach devices by address). The expected lines come from topology/generated/configs, the committed
# rendering of the templates, so a rebuilt router that drops either line fails here instead of drifting silently.
c2b() {
  local errs="" dev=".venv/bin/python verify/devcmd.py" n_name n_ip n_plat want_ntp got
  while read -r n_name n_ip n_plat; do
    want_ntp=$(grep -m1 '^ntp server' "topology/generated/configs/${n_name}.cfg")
    got=$($dev "$n_ip" "show running-config | include ^hostname|^ntp server" 2>&1) || { errs="$errs ${n_name}(ssh)"; continue; }
    echo "$got" | grep -qx "hostname ${n_name}" || errs="$errs ${n_name}(hostname: $(echo "$got" | grep -m1 '^hostname' | tr -d '\r'))"
    echo "$got" | tr -d '\r' | grep -qxF "$want_ntp" || errs="$errs ${n_name}(ntp: want '${want_ntp}')"
  done < <(python3 -c '
import yaml
t = yaml.safe_load(open("topology/enterprise.yaml"))
for n, v in t["nodes"].items():
    if v["platform"] in ("c8000v", "veos"):
        print(n, v["mgmt_ip"], v["platform"])')
  [ -z "$errs" ] || { echo "drift:$errs"; return 1; }
  echo "hostname and NTP server as rendered on every C8000v and vEOS"
}
check "S3.2b every C8000v and vEOS runs the hostname and NTP server of its rendered startup config (issue #18)" c2b

# --- S3.2c every router that carries IPsec runs with its licence level (the crypto feature set) ----------------------
# The 17.13.01a image can boot with an empty licence level, which hides every crypto command: the IPsec lines do not
# take effect and the tunnels run as plain GRE (runbook 04). After the EVE-NG restart of 2026-12-02 (ADR 0094 Part B)
# dc1-wan01, dc1-wan02 and br2-wan01 came back that way, br1-wan01 did not, and its tunnels stayed down while S3.4 said
# only "tunnels=0/2". The routers are the C8000v whose rendered config has `tunnel protection` (isp-core01 has none).
c2c() {
  local empty="" unreachable="" dev=".venv/bin/python verify/devcmd.py" n_name n_ip got
  while read -r n_name n_ip; do
    got=$($dev "$n_ip" "show version | include License Level" 2>&1) || { unreachable="$unreachable $n_name"; continue; }
    echo "$got" | tr -d '\r' | grep -q "^License Level: network-advantage" || empty="$empty $n_name"
  done < <(python3 -c '
import yaml
t = yaml.safe_load(open("topology/enterprise.yaml"))
for n, v in t["nodes"].items():
    if v["platform"] == "c8000v" and "tunnel protection" in open(f"topology/generated/configs/{n}.cfg").read():
        print(n, v["mgmt_ip"])')
  [ -z "$unreachable" ] || echo "no answer:$unreachable"
  [ -z "$empty" ] || echo "licence level empty (IPsec is off):$empty; fix: .venv/bin/python eve/build.py push-configs --only$empty (runbook 04)"
  [ -z "$empty$unreachable" ] || return 1
  echo "licence level network-advantage on every router that carries IPsec"
}
check "S3.2c every router that carries IPsec runs with its licence level network-advantage (the crypto feature set, runbook 04)" c2c

# --- S3.3 NetBox devices/interfaces/cables/IPs equal the YAML; cable count equals EVE links ----
c3() {
  local links; links=$(eve networks) || return 1
  python3 - "$links" <<'PY'
import json, os, sys, urllib.request, yaml
t = yaml.safe_load(open("topology/enterprise.yaml"))
def get(path):
    req = urllib.request.Request(os.environ["NETBOX_URL"] + "/api/" + path, headers={"Authorization": "Token " + os.environ["NETBOX_TOKEN"]})
    return json.load(urllib.request.urlopen(req, timeout=20))
devs = {d["name"]: d for d in get("dcim/devices/?limit=500")["results"]}
errs = []
for n, v in t["nodes"].items():
    d = devs.get(n)
    if not d: errs.append(f"{n} missing in NetBox"); continue
    ip = (d.get("primary_ip4") or {}).get("address", "")
    if ip.split("/")[0] != v["mgmt_ip"]: errs.append(f"{n}: primary ip {ip} != {v['mgmt_ip']}")
cables = get("dcim/cables/?limit=500")["count"]
eve = json.loads(sys.argv[1])
bridges = [x for x in eve.get("data", {}).values() if x.get("type") == "bridge"]
fw = t["lab"].get("firewalls", True)
active = [lk for lk in t["links"] if not (lk.get("bypass") and fw)]  # bypass cables exist only while firewalls are deferred
circuits = [lk for lk in active if lk.get("circuit")]  # a circuit link is two cables (port <-> termination A, Z <-> port), ADR 0048
if cables != len(active) + len(circuits): errs.append(f"NetBox cables {cables} != active yaml links {len(active)} + circuit links {len(circuits)}")
if len(bridges) != len(active): errs.append(f"EVE-NG bridge networks {len(bridges)} != active yaml links {len(active)}")
if errs: print("\n".join(errs)); sys.exit(1)
print(f"NetBox: {len(t['nodes'])} devices, {cables} cables; EVE-NG: {len(bridges)} links")
PY
}
check "S3.3 NetBox devices, primary IPs and cable count equal the YAML; EVE-NG link count equals the YAML" c3

# --- S3.4 routing state --------------------------------------------------------------------------
c4() {
  local errs="" dev=".venv/bin/python verify/devcmd.py"
  # ISP: five BGP neighbours established (state column is a number when up)
  local est; est=$($dev 10.100.0.148 "show bgp summary" 2>/dev/null | awk '/^10\.103\./ && $NF ~ /^[0-9]+$/ {c++} END{print c+0}')
  [ "${est:-0}" -ge 4 ] || errs="$errs isp-bgp=${est:-0}/4"
  for b in 146 147; do local up; up=$($dev 10.100.0.$b "show ip interface brief | include Tunnel" 2>/dev/null | grep -c "up *up"); [ "${up:-0}" -ge 2 ] || errs="$errs br@.$b-tunnels=${up:-0}/2"; done
  for l in 162 163; do local ev; ev=$($dev 10.100.0.$l "show bgp evpn summary" 2>/dev/null | grep -c Estab); [ "${ev:-0}" -ge 2 ] || errs="$errs leaf@.$l-evpn=${ev:-0}/2"; $dev 10.100.0.$l "show mlag" 2>/dev/null | grep -qiE "^ *state *: *active" || errs="$errs leaf@.$l-mlag"; done
  if [ "$FIREWALLS" = true ]; then
    local ha1 ha2; ha1=$($dev 10.100.0.128 "show high-availability state" 2>/dev/null | grep -m1 -oiE "state: *(active|passive)"); ha2=$($dev 10.100.0.129 "show high-availability state" 2>/dev/null | grep -m1 -oiE "state: *(active|passive)")
    echo "$ha1" | grep -qi active || errs="$errs fw01=${ha1:-unreachable}"; echo "$ha2" | grep -qi passive || errs="$errs fw02=${ha2:-unreachable}"
  else
    # bypass in place of the firewalls: the DC edges must have BGP to the leaves
    for e in 144 145; do local lb; lb=$($dev 10.100.0.$e "show bgp summary" 2>/dev/null | awk '/^10\.101\.3\./ && $NF ~ /^[0-9]+$/ {c++} END{print c+0}'); [ "${lb:-0}" -ge 1 ] || errs="$errs edge@.$e-leaf-bgp=${lb:-0}/1"; done
  fi
  [ -z "$errs" ] || { echo "routing:$errs"; return 1; }
}
check "S3.4 ISP has 4 BGP peers; each branch 2 tunnels up; leaves 2 EVPN peers + MLAG active; firewalls HA (or bypass BGP while deferred)" c4

# --- S3.5 end-to-end path branch client -> DC server ---------------------------------------------
c5() {
  # capture first, grep after: with pipefail an early-exiting grep -q would fail the pipeline
  $SSH -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR "automation@10.100.0.195" "ping -c 3 -W 2 10.101.10.10 && traceroute -n -m 12 -w 2 10.101.10.10" >/tmp/verify04-trace.$$ 2>&1 || true
  grep -q " 0% packet loss" /tmp/verify04-trace.$$ || { cat /tmp/verify04-trace.$$; rm -f /tmp/verify04-trace.$$; return 1; }
  grep -E "^ *[0-9]+ " /tmp/verify04-trace.$$ | sed "s/^/      hop /"; rm -f /tmp/verify04-trace.$$
}
check "S3.5 br1-host01 reaches dc1-srv01 (10.101.10.10) through the branch edge -> IPsec tunnel -> DC edge -> fabric (via the firewalls when built, else the bypass)" c5

# --- S3.6 image versions equal the manifest ----------------------------------------------------
c6() {
  local errs="" dev=".venv/bin/python verify/devcmd.py"
  $dev 10.100.0.148 "show version | include Cisco IOS XE Software" 2>/dev/null | grep -q "17.13.01a" || errs="$errs c8000v"
  $dev 10.100.0.160 "show version | include Software image version" 2>/dev/null | grep -q "4.33.1.1F" || errs="$errs veos"
  if [ "$FIREWALLS" = true ]; then $dev 10.100.0.128 "show system info | match sw-version" 2>/dev/null | grep -q "11.1" || errs="$errs pa-vm"; fi
  [ -z "$errs" ] || { echo "version mismatch:$errs"; return 1; }
}
check "S3.6 show version on one node per vendor equals the manifest running version" c6

# --- S3.7 RAM inside EVE-NG within the budget ---------------------------------------------------
c7() {
  local nodes; nodes=$(eve nodes) || return 1
  python3 - "$nodes" <<'PY'
import json, sys
d = json.loads(sys.argv[1])["data"]
total = sum(int(n.get("ram", 0)) for n in d.values())
print(f"EVE-NG node RAM: {total/1024:.0f} GB (this repository's 115 GB share of the 155 GB ceiling, incl. 6 GB host)")
sys.exit(0 if total + 6*1024 <= 115*1024 else 1)
PY
}
check "S3.7 summed node RAM in EVE-NG within this repository's 115 GB share of the internal ceiling (ADR 0094)" c7

# --- S3.8 each internet port (ADR 0068) is cabled, forwards, and is seen from the far side ------------------------
# Three independent sources: EVE-NG's wiring (the cable), a ping from the port's VRF (the data plane), and the EVE-NG
# host's neighbour table on the cloud (the router's MAC from the other end: 50:00:00:<node id>:00:<interface index>).
c8() {
  local nets nodes; nets=$(eve networks) || return 1; nodes=$(eve nodes) || return 1
  python3 - "$nets" "$nodes" <<'PY' > /tmp/verify04-inet.$$ || { cat /tmp/verify04-inet.$$; rm -f /tmp/verify04-inet.$$; return 1; }
import json, sys, yaml
t = yaml.safe_load(open("topology/enterprise.yaml"))
nets = [{**n, "id": int(k)} for k, n in json.loads(sys.argv[1])["data"].items()]
nodes = {n["name"]: int(k) for k, n in json.loads(sys.argv[2])["data"].items()}
for p in t.get("internet_ports", []):
    node, iface = p["port"].split(":")
    # by type: the network's display name is free text in the EVE-NG UI (renamed "AWS" by 2026-10-04)
    clouds = [n for n in nets if n.get("type") == p["network"]]
    if len(clouds) != 1:
        print(f"EVE-NG has {len(clouds)} {p['network']} networks, want exactly one"); sys.exit(1)
    net = clouds[0]
    idx = int(iface.removeprefix("Gi")) - 1
    ip = t["nodes"][node]["mgmt_ip"]
    print(node, ip, p["vrf"], p["address"].split("/")[0], p["gateway"], nodes[node], idx, net["id"])
PY
  local errs="" dev=".venv/bin/python verify/devcmd.py" n ip vrf addr gw nid idx netid wired out mac
  while read -r n ip vrf addr gw nid idx netid; do
    wired=$(eve "nodes/${nid}/interfaces" | python3 -c "import json,sys;d=json.load(sys.stdin)['data']['ethernet'];e=d[${idx}] if isinstance(d,list) else d['${idx}'];print(e.get('network_id'))")
    [ "$wired" = "$netid" ] || { errs="$errs ${n}(not cabled to network ${netid}: ${wired})"; continue; }
    out=$($dev "$ip" "ping vrf ${vrf} ${gw} repeat 5" 2>&1)
    echo "$out" | grep -qE "Success rate is (100|[6-9][0-9]) percent" || errs="$errs ${n}(no ping to ${gw} in vrf ${vrf})"
    mac=$(printf '50:00:00:%02x:00:%02x' "$nid" "$idx")
    $SSH "root@${EVE_HOST}" "ip neigh show ${addr}" 2>/dev/null | grep -qi "lladdr ${mac}" || errs="$errs ${n}(EVE-NG host does not see ${mac} at ${addr})"
    out=$($dev "$ip" "ping vrf ${vrf} 8.8.8.8 repeat 5" 2>&1)
    echo "$out" | grep -qE "Success rate is (100|[6-9][0-9]) percent" || errs="$errs ${n}(no internet from vrf ${vrf})"
  done < /tmp/verify04-inet.$$
  rm -f /tmp/verify04-inet.$$
  [ -z "$errs" ] || { echo "internet port:$errs"; return 1; }
  echo "every internet port is cabled, reaches its gateway and the internet, and the EVE-NG host sees its MAC"
}
check "S3.8 each internet port (dc1-wan01 Gi7, ADR 0068) is cabled to its EVE-NG cloud, reaches the internet from its VRF, and the EVE-NG host sees it" c8

[ "$FIREWALLS" = true ] || defer "S3.4-fw HA active/passive, S3.6-fw PAN-OS version, S3.5 path via firewalls (bypass path checked instead)"
echo; echo "passed=${pass} failed=${fail} deferred=${deferred}"
[ "$fail" -eq 0 ]
