#!/usr/bin/env bash
# firewall.sh: set up the server's own firewall (ufw) for FCB Digital Campus.
#
# WHAT IT SETS
#   Incoming traffic: denied by default.     Outgoing traffic: allowed by default.
#   80/tcp and 443/tcp: open to everyone (the website; port 80 only redirects to HTTPS).
#   22/tcp (SSH): open only to ADMIN_SSH_NETWORK, a list of networks in CIDR form such as
#       203.0.113.0/28 (separate several with commas or spaces).
#       If ADMIN_SSH_NETWORK is NOT set, SSH is open to everyone but rate-limited ("ufw limit",
#       which refuses an address that tries six or more connections in 30 seconds), and a
#       warning is printed. Set it as soon as DUCC has told you its administration network.
#
#   OPTION: WEB_ALLOWED_SOURCES. Normally anyone may open ports 80 and 443. If DUCC puts its own
#   web application firewall or reverse proxy in front of this server (waf/README.md, option B),
#   list only that device here, for example WEB_ALLOWED_SOURCES="203.0.113.10/32". Use the same
#   value for docker-user-rules.sh.
#
# THIS SCRIPT DOES NOT FILTER DOCKER'S PUBLISHED PORTS. Docker bypasses ufw for them. That is
# what docker-user-rules.sh is for: run both.
#
# USAGE
#   ADMIN_SSH_NETWORK="203.0.113.0/28" bash firewall.sh               show the plan, change nothing
#   sudo ADMIN_SSH_NETWORK="203.0.113.0/28" bash firewall.sh --apply  do it
#   bash firewall.sh --help                                           this text
#   Without --apply nothing is changed, and root is not needed.
#
# SAFETY (read this before --apply)
#   - It will not lock you out. With --apply it refuses to continue when you are connected over
#     SSH and your own address is not covered by the SSH rule it is about to add. It also
#     refuses to switch the firewall on unless an SSH rule is visible in ufw first.
#     It adds the SSH rule BEFORE it sets the default "deny incoming".
#   - If it cannot tell which address you are connecting from (sudo can hide it) but SSH sessions
#     exist, it refuses and tells you how to pass the address on.
#   - It never removes a ufw rule. If an older rule already opens SSH to everyone, it tells you
#     the command to remove it AFTER you have tested the new rule from a second session.
#   - Safe to run again: ufw skips rules that already exist.
#   - Do it with a second SSH session open, and keep it open until the first test passes.
#
# EXIT CODES: 0 done or plan shown, 2 wrong usage, 3 refused to protect your SSH access,
#             4 ufw is not installed, 5 not run as root, 6 a network in ADMIN_SSH_NETWORK is not valid.

set -euo pipefail

MODE="plan"

# Print the comment block at the top of this file as the help text.
usage() {
  awk 'NR > 1 && /^#/ { sub(/^# ?/, ""); print; next } NR > 1 { exit }' "$0"
}

for arg in "$@"; do
  case "$arg" in
    --apply) MODE="apply" ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $arg" >&2; echo "Try: bash $0 --help" >&2; exit 2 ;;
  esac
done

# Print a command on one line, putting quotes around any argument that holds a space.
format_command() {
  local out="" arg
  for arg in "$@"; do
    case "$arg" in
      *[[:space:]]*) out="$out '$arg'" ;;
      *) out="$out $arg" ;;
    esac
  done
  echo "${out# }"
}

# In plan mode: print the command. In apply mode: print it, then run it.
run() {
  if [ "$MODE" = "apply" ]; then
    echo "+ $(format_command "$@")"
    "$@"
  else
    echo "would run: $(format_command "$@")"
  fi
}

# --- the networks that may use SSH ------------------------------------------------------------

raw_networks="${ADMIN_SSH_NETWORK:-}"
raw_networks="${raw_networks//,/ }"
SSH_NETWORKS=()
for item in $raw_networks; do
  SSH_NETWORKS+=("$item")
done

have_python() { command -v python3 >/dev/null 2>&1; }

valid_network() {
  python3 -c 'import ipaddress, sys; ipaddress.ip_network(sys.argv[1], strict=False)' "$1" >/dev/null 2>&1
}

# Is the address $1 inside the network $2 ?
address_in_network() {
  python3 -c 'import ipaddress, sys; sys.exit(0 if ipaddress.ip_address(sys.argv[1]) in ipaddress.ip_network(sys.argv[2], strict=False) else 1)' "$1" "$2" >/dev/null 2>&1
}

valid_address() {
  python3 -c 'import ipaddress, sys; ipaddress.ip_address(sys.argv[1])' "$1" >/dev/null 2>&1
}

raw_sources="${WEB_ALLOWED_SOURCES:-}"
raw_sources="${raw_sources//,/ }"
WEB_SOURCES=()
for item in $raw_sources; do
  WEB_SOURCES+=("$item")
done

if [ "${#SSH_NETWORKS[@]}" -gt 0 ] || [ "${#WEB_SOURCES[@]}" -gt 0 ]; then
  if ! have_python; then
    echo "python3 is needed to check ADMIN_SSH_NETWORK and WEB_ALLOWED_SOURCES (sudo apt install python3)." >&2
    exit 6
  fi
  for net in "${SSH_NETWORKS[@]}"; do
    if ! valid_network "$net"; then
      echo "ADMIN_SSH_NETWORK has an entry that is not a network: $net" >&2
      echo "Write networks like 203.0.113.0/28 or a single address like 198.51.100.10/32." >&2
      exit 6
    fi
  done
  for net in "${WEB_SOURCES[@]}"; do
    if ! valid_network "$net"; then
      echo "WEB_ALLOWED_SOURCES has an entry that is not a network: $net" >&2
      exit 6
    fi
  done
fi

# --- who is connected over SSH right now ---------------------------------------------------------

# Print the address of the SSH client that this terminal is connected from, or nothing.
detect_client_address() {
  local found=""
  if [ -n "${SSH_CONNECTION:-}" ]; then
    found="${SSH_CONNECTION%% *}"
  elif [ -n "${SSH_CLIENT:-}" ]; then
    found="${SSH_CLIENT%% *}"
  fi
  if [ -z "$found" ] && command -v who >/dev/null 2>&1; then
    # "who -m" shows the login of this terminal, with the client address in brackets.
    found="$(who -m 2>/dev/null | sed -n 's/.*(\(.*\)).*/\1/p' | head -n 1)" || found=""
  fi
  found="${found#::ffff:}"
  if [ -n "$found" ] && have_python && valid_address "$found"; then
    echo "$found"
  fi
}

# How many SSH sessions are open right now (any address)?
count_ssh_sessions() {
  if command -v ss >/dev/null 2>&1; then
    ss -Htn state established '( sport = :22 )' 2>/dev/null | wc -l | tr -d ' '
  else
    echo 0
  fi
}

CLIENT="$(detect_client_address || true)"
SESSIONS="$(count_ssh_sessions || echo 0)"

# Will the SSH rule we are about to add cover the client? Prints "yes", "no" or "unknown".
client_is_covered() {
  if [ -z "$CLIENT" ]; then
    echo "unknown"
    return
  fi
  if [ "${#SSH_NETWORKS[@]}" -eq 0 ]; then
    echo "yes"   # SSH is opened to everyone (rate-limited)
    return
  fi
  local net
  for net in "${SSH_NETWORKS[@]}"; do
    if address_in_network "$CLIENT" "$net"; then
      echo "yes"
      return
    fi
  done
  echo "no"
}

COVERED="$(client_is_covered)"

echo "FCB Digital Campus: host firewall (ufw)"
echo
if [ "${#SSH_NETWORKS[@]}" -gt 0 ]; then
  echo "SSH (22/tcp) will be allowed only from: ${SSH_NETWORKS[*]}"
else
  echo "WARNING: ADMIN_SSH_NETWORK is not set."
  echo "         SSH (22/tcp) will be open to everyone, rate-limited. Ask DUCC for the administration"
  echo "         network and run this script again with ADMIN_SSH_NETWORK set."
fi
if [ "${#WEB_SOURCES[@]}" -gt 0 ]; then
  echo "Web ports 80 and 443 will be allowed only from: ${WEB_SOURCES[*]}"
else
  echo "Web ports 80 and 443 will be allowed from everyone."
fi
if [ -n "$CLIENT" ]; then
  echo "You are connected over SSH from $CLIENT. Covered by the SSH rule: $COVERED."
else
  echo "Could not tell which SSH address you are connecting from. Open SSH sessions: $SESSIONS."
fi
echo

# --- safety checks before we change anything ---------------------------------------------------

if [ "$MODE" = "apply" ]; then
  if [ "$(id -u)" -ne 0 ]; then
    echo "Run this with sudo, for example: sudo ADMIN_SSH_NETWORK=... bash $0 --apply" >&2
    exit 5
  fi
  if ! command -v ufw >/dev/null 2>&1; then
    echo "ufw is not installed. Install it first:  sudo apt install ufw" >&2
    exit 4
  fi
  if [ "$COVERED" = "no" ]; then
    echo "REFUSING TO APPLY. You are connected from $CLIENT, which is not inside ADMIN_SSH_NETWORK." >&2
    echo "Applying this would cut your own connection. Add your address to ADMIN_SSH_NETWORK, or" >&2
    echo "run this from the server's console instead." >&2
    exit 3
  fi
  if [ "$COVERED" = "unknown" ] && [ "${SESSIONS:-0}" -gt 0 ]; then
    echo "REFUSING TO APPLY. SSH sessions exist, but I cannot see which address you are connecting from" >&2
    echo "(sudo hides it). Pass it on, then run again:" >&2
    echo "  sudo --preserve-env=SSH_CONNECTION,ADMIN_SSH_NETWORK bash $0 --apply" >&2
    exit 3
  fi
else
  echo "PLAN ONLY. Nothing is changed. Run again with --apply (as root) to do it."
  echo
fi

# --- the plan --------------------------------------------------------------------------------------

if [ "$MODE" = "apply" ]; then
  echo "Applying."
fi

# 1. Allow what must stay reachable. SSH comes first, before any "deny" is set.
if [ "${#SSH_NETWORKS[@]}" -gt 0 ]; then
  for net in "${SSH_NETWORKS[@]}"; do
    run ufw allow from "$net" to any port 22 proto tcp comment 'FCB administration SSH'
  done
else
  run ufw limit 22/tcp comment 'FCB SSH from anywhere, rate-limited'
fi
if [ "${#WEB_SOURCES[@]}" -gt 0 ]; then
  for net in "${WEB_SOURCES[@]}"; do
    run ufw allow from "$net" to any port 80 proto tcp comment 'FCB website HTTP, from the front device only'
    run ufw allow from "$net" to any port 443 proto tcp comment 'FCB website HTTPS, from the front device only'
  done
else
  run ufw allow 80/tcp comment 'FCB website HTTP, redirects to HTTPS'
  run ufw allow 443/tcp comment 'FCB website HTTPS'
fi

# 2. Refuse to switch the firewall on unless an SSH rule is really there.
if [ "$MODE" = "apply" ]; then
  if ! ufw show added 2>/dev/null | grep -Eq 'port 22 |22/tcp|OpenSSH'; then
    echo "REFUSING TO SWITCH THE FIREWALL ON. I cannot see an SSH rule in ufw." >&2
    exit 3
  fi
  echo "Check passed: an SSH rule is present."
else
  echo "would check: an SSH rule is visible in 'ufw show added' before the firewall is switched on"
fi

# 3. Defaults and logging, then switch on.
run ufw default deny incoming
run ufw default allow outgoing
run ufw default deny routed
run ufw logging low
run ufw --force enable

# --- notes after the run ---------------------------------------------------------------------------

if [ -r /etc/default/ufw ] && ! grep -Eq '^IPV6=yes' /etc/default/ufw; then
  echo
  echo "NOTE: IPV6 is not set to yes in /etc/default/ufw, so these rules cover IPv4 only."
fi

if [ "$MODE" = "apply" ]; then
  if [ "${#SSH_NETWORKS[@]}" -gt 0 ] && ufw status 2>/dev/null | grep -Eq '^(22(/tcp)?|OpenSSH)[[:space:]]+(ALLOW|LIMIT)[[:space:]]+(IN[[:space:]]+)?Anywhere'; then
    echo
    echo "NOTE: an older rule still opens SSH to everyone. This script does not remove rules."
    echo "      After you have logged in again from a SECOND session, remove it with the command"
    echo "      that matches the line you see in 'sudo ufw status numbered', for example:"
    echo "        sudo ufw delete allow 22/tcp        (or: sudo ufw delete limit 22/tcp)"
  fi
  echo
  ufw status verbose
  echo
  echo "Done. Next: sudo bash docker-user-rules.sh --apply  (Docker ignores ufw for published ports)."
  echo "Test from another computer:  nmap -Pn -p- <server address>   (only 80 and 443, and 22 from the admin network)"
else
  echo
  echo "That was the plan. Nothing was changed."
fi
