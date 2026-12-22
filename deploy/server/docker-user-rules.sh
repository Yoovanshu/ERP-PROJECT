#!/usr/bin/env bash
# docker-user-rules.sh: let only ports 80 and 443 reach the Docker containers from outside.
#
# WHY THIS EXISTS
#   Docker publishes a container's port with its own firewall rules, and those rules are checked
#   BEFORE the rules that ufw manages. So "ufw deny 5432" does not stop a published port: the
#   container stays reachable. Docker keeps one chain for our own rules, called DOCKER-USER,
#   and checks it first for all traffic that goes to containers. This script puts a small,
#   named chain of ours (FCB-DOCKER-FILTER) into DOCKER-USER.
#
#   Only Caddy publishes ports (80 and 443, see compose.prod.yaml). PostgreSQL and Redis do not
#   publish any port and must stay that way. This script is the second lock: even if somebody
#   adds a "ports:" line to the database by mistake, the database is still not reachable
#   from outside.
#
# WHAT THE RULES SAY (in this order, for traffic that is forwarded to containers)
#   1. Answers to connections that already exist (including connections that a container opened
#      to the outside, for example to send e-mail): let Docker's own rules decide.
#   2. Traffic that comes from a Docker bridge (container to container, container to outside):
#      let Docker's own rules decide.
#   3. A new connection from outside whose ORIGINAL destination port was 80 or 443 (TCP):
#      let Docker's own rules decide.
#   4. Everything else from outside: write a rate-limited line to the system log, then drop it.
#   "Let Docker's own rules decide" is RETURN: it goes back to DOCKER-USER and on to Docker's
#   rules. Nothing here accepts traffic by itself; it only removes traffic.
#
#   Docker rewrites the destination address and port (NAT) BEFORE the packet reaches DOCKER-USER.
#   So a plain "--dport 443" would see the container's port, not the port the visitor used. The
#   rules therefore use "conntrack --ctorigdstport", which is the original port.
#
# USAGE (from anywhere; the script needs no project folder)
#   bash docker-user-rules.sh              show what it would do, change nothing
#   sudo bash docker-user-rules.sh --apply put the rules in place now (safe to repeat)
#   sudo bash docker-user-rules.sh --status show the rules that are in place
#   The systemd unit systemd/fcb-docker-user.service runs "--apply" at every boot and every Docker restart.
#
# OPTION: WEB_ALLOWED_SOURCES
#   Normally anyone may open ports 80 and 443. If DUCC puts its own web application firewall or
#   reverse proxy in front of this server (waf/README.md, option B), only that device should reach
#   them. List its address or network, for example:
#       WEB_ALLOWED_SOURCES="203.0.113.10/32"       (several: separate with commas or spaces)
#   For the boot-time unit, put it in the unit with "Environment=WEB_ALLOWED_SOURCES=..." (see the
#   notes in systemd/fcb-docker-user.service). IPv4 entries go into the IPv4 rules and IPv6 entries
#   into the IPv6 rules. If you list only IPv4 addresses, IPv6 web traffic is not let through.
#
# SAFETY
#   - Idempotent: running it twice gives the same result, with one copy of each rule.
#   - It only touches its own chain FCB-DOCKER-FILTER and one jump to it from DOCKER-USER. It never
#     touches ufw, Docker's chains, data, volumes or logs. Emptying its own chain before it is
#     filled again replaces rules; it deletes no data.
#   - It cannot cut off SSH: DOCKER-USER only sees traffic that is forwarded to containers.
#   - It needs Docker to be running (Docker creates DOCKER-USER). IPv6 is handled only when Docker
#     has created an IPv6 DOCKER-USER chain; otherwise the script says so and carries on.
#   - This host is not a router: any other forwarded traffic from outside is dropped. If DUCC runs
#     other forwarding on this machine (virtual machines, a VPN gateway), tell the project team first.
#
# EXIT CODES: 0 done, 2 wrong usage, 3 not run as root, 4 Docker is not running.

set -euo pipefail

CHAIN="FCB-DOCKER-FILTER"
MODE="plan"

# Print the comment block at the top of this file as the help text.
usage() {
  awk 'NR > 1 && /^#/ { sub(/^# ?/, ""); print; next } NR > 1 { exit }' "$0"
}

for arg in "$@"; do
  case "$arg" in
    --apply)  MODE="apply" ;;
    --status) MODE="status" ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $arg" >&2; echo "Try: bash $0 --help" >&2; exit 2 ;;
  esac
done

# Optional: only these source networks may reach ports 80 and 443 (see the header).
raw_sources="${WEB_ALLOWED_SOURCES:-}"
raw_sources="${raw_sources//,/ }"
WEB_SOURCES=()
for item in $raw_sources; do
  WEB_SOURCES+=("$item")
done
if [ "${#WEB_SOURCES[@]}" -gt 0 ]; then
  if ! command -v python3 >/dev/null 2>&1; then
    echo "python3 is needed to check WEB_ALLOWED_SOURCES (sudo apt install python3)." >&2
    exit 2
  fi
  for item in "${WEB_SOURCES[@]}"; do
    if ! python3 -c 'import ipaddress, sys; ipaddress.ip_network(sys.argv[1], strict=False)' "$item" >/dev/null 2>&1; then
      echo "WEB_ALLOWED_SOURCES has an entry that is not a network: $item" >&2
      exit 2
    fi
  done
fi

# Print a command as one readable line.
show() {
  echo "  $*"
}

# In plan mode: print the command. In apply mode: print it, then run it.
run() {
  if [ "$MODE" = "apply" ]; then
    show "$@"
    "$@"
  else
    echo "would run: $*"
  fi
}

# Add the rules for ports 80 and 443. $1 is iptables or ip6tables, $2 is a source network or empty (anyone).
add_web_rules() {
  local ipt="$1" src="$2" port
  for port in 80 443; do
    if [ -n "$src" ]; then
      run "$ipt" -w -A "$CHAIN" -s "$src" -p tcp -m conntrack --ctorigdstport "$port" --ctdir ORIGINAL -j RETURN
    else
      run "$ipt" -w -A "$CHAIN" -p tcp -m conntrack --ctorigdstport "$port" --ctdir ORIGINAL -j RETURN
    fi
  done
}

# Put our rules into one address family. $1 is iptables or ip6tables.
apply_family() {
  local ipt="$1"

  if [ "$MODE" = "apply" ]; then
    if ! "$ipt" -w -n -L DOCKER-USER >/dev/null 2>&1; then
      if [ "$ipt" = "iptables" ]; then
        echo "The DOCKER-USER chain does not exist. Is Docker running? (sudo systemctl status docker)" >&2
        exit 4
      fi
      echo "No IPv6 DOCKER-USER chain (Docker is not using IPv6 firewall rules): skipping $ipt."
      return 0
    fi
  fi

  echo
  echo "== $ipt =="

  # 1. Make sure our chain exists and DOCKER-USER jumps to it (first rule), without a second copy.
  if [ "$MODE" = "apply" ]; then
    "$ipt" -w -n -L "$CHAIN" >/dev/null 2>&1 || run "$ipt" -w -N "$CHAIN"
    "$ipt" -w -C DOCKER-USER -j "$CHAIN" 2>/dev/null || run "$ipt" -w -I DOCKER-USER 1 -j "$CHAIN"
  else
    run "$ipt" -w -N "$CHAIN"
    run "$ipt" -w -I DOCKER-USER 1 -j "$CHAIN"
  fi

  # 2. Fill our own chain: empty it, then add the rules in order.
  run "$ipt" -w -F "$CHAIN"
  run "$ipt" -w -A "$CHAIN" -m conntrack --ctstate RELATED,ESTABLISHED -j RETURN
  run "$ipt" -w -A "$CHAIN" -i docker0 -j RETURN
  run "$ipt" -w -A "$CHAIN" -i 'br-+' -j RETURN
  if [ "${#WEB_SOURCES[@]}" -eq 0 ]; then
    add_web_rules "$ipt" ""
  else
    local src
    for src in "${WEB_SOURCES[@]}"; do
      case "$src" in
        *:*) if [ "$ipt" = "ip6tables" ]; then add_web_rules "$ipt" "$src"; fi ;;
        *)   if [ "$ipt" = "iptables" ]; then add_web_rules "$ipt" "$src"; fi ;;
      esac
    done
  fi
  run "$ipt" -w -A "$CHAIN" -m limit --limit 6/min --limit-burst 10 -j LOG --log-prefix FCB-DOCKER-DROP: --log-level 4
  run "$ipt" -w -A "$CHAIN" -j DROP
}

if [ "$MODE" = "status" ]; then
  for ipt in iptables ip6tables; do
    echo "== $ipt: DOCKER-USER =="
    "$ipt" -w -S DOCKER-USER 2>&1 || true
    echo "== $ipt: $CHAIN =="
    "$ipt" -w -S "$CHAIN" 2>&1 || true
    echo
  done
  exit 0
fi

if [ "$MODE" = "apply" ] && [ "$(id -u)" -ne 0 ]; then
  echo "Run this with sudo: sudo bash $0 --apply" >&2
  exit 3
fi

if [ "$MODE" = "plan" ]; then
  echo "PLAN ONLY. Nothing is changed. Run with --apply (as root) to put these rules in place."
fi
if [ "${#WEB_SOURCES[@]}" -gt 0 ]; then
  echo "Ports 80 and 443 will be open only to: ${WEB_SOURCES[*]}"
else
  echo "Ports 80 and 443 will be open to everyone."
fi

apply_family iptables
apply_family ip6tables

echo
if [ "$MODE" = "apply" ]; then
  echo "Done. Check from OUTSIDE the server (another computer):  nmap -Pn -p- <server address>"
  echo "Only 80 and 443 (and 22 from the administration network) may show as open."
else
  echo "That was the plan. Nothing was changed."
fi
