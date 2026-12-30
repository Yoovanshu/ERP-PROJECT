# Server files

Settings for the Linux machine under the containers. They are examples for Ubuntu 24.04. Read each file before using it, because a wrong firewall rule can lock you out.

| Path | What it does |
|---|---|
| `server/firewall.sh` | Opens the web ports and limits SSH. Shows its plan first, and changes nothing without `--apply` |
| `server/docker-user-rules.sh` | The same limits for Docker, which goes around the normal firewall |
| `server/sshd_config.d/` | Safer SSH settings |
| `server/fail2ban/` | Blocks addresses that keep failing to sign in |
| `server/apt/` | Automatic security updates |
| `server/sysctl/` | Network settings of the system |
| `server/journald/` | How long logs are kept |
| `server/timesyncd/` | Keeps the clock right, which two-step codes depend on |
| `server/daemon.json` | Docker's own settings |
| `server/waf/` | An optional web application firewall in front of the site |

These have not been used on a live university server.
