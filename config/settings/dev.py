"""Local development: debug on, emails printed to the terminal."""
from .base import *  # noqa: F401,F403
from .base import FCB, env_bool, env_list

DEBUG = True
# Only this computer, by name or address. "*" would answer to any Host header, which lets a web page in the person's browser reach the development
# server through a name that points at 127.0.0.1 (DNS rebinding). To open the development site from another computer on purpose, set
# ALLOWED_HOSTS in .env, for example ALLOWED_HOSTS=localhost,127.0.0.1,192.168.1.20 .
ALLOWED_HOSTS = env_list("ALLOWED_HOSTS", "localhost,127.0.0.1,[::1]")
FCB["DEMO_MODE"] = env_bool("DEMO_MODE", True)
