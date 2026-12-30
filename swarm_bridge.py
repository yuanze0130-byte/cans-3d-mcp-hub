"""Run with the installed 3dsmax-mcp interpreter. Accept only fixed Hub actions."""
from pathlib import Path
import sys

from maxmcp.core.max_client import MaxClient


def main(action):
    if action not in ("start", "stop", "preview"):
        raise ValueError("Unsupported Swarm action")
    path = Path(__file__).with_name("swarm_view.py").resolve()
    code = f"__import__('runpy').run_path({ascii(str(path))})['control']('{action}')"
    reply = MaxClient(transport="pipe", timeout=15).send_command(
        '(python.execute @"' + code.replace('"', '""') + '" as string)')
    if not reply.get("success") or str(reply.get("result")).lower() != "success":
        raise RuntimeError(reply.get("error") or reply.get("result") or "Max Python error")


if __name__ == "__main__":
    main(sys.argv[1])
