"""Prints the first free local port at or after the one given (default 8000). Used by scripts/app.sh.

    python scripts/lib/free_port.py 8000

Exits with code 1, printing nothing, if none of the next 30 ports is free.
"""
import socket
import sys


def in_use(port):
    """True if something already answers on the port, or the port cannot be bound."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.3)
        if probe.connect_ex(("127.0.0.1", port)) == 0:
            return True  # something is listening (even if it listens on every address, not just this one)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # a port that only just closed counts as free
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            return True
    return False


if __name__ == "__main__":
    first = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
    for candidate in range(first, first + 30):
        if not in_use(candidate):
            print(candidate)
            sys.exit(0)
    sys.exit(1)
