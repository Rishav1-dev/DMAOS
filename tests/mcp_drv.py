"""Test driver for setup/mcp_server.py: sends JSON-RPC requests over stdio, prints one JSON response per line.
   python3 tests/mcp_drv.py '[{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}, ...]'
Environment: DRV_PREFIX (e.g. "runuser -u nobody --") runs the server as another user; everything else is passed on."""
import json
import os
import shlex
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SERVER = os.path.join(os.path.dirname(HERE), "setup", "mcp_server.py")

reqs = json.loads(sys.argv[1])
cmd = shlex.split(os.environ.get("DRV_PREFIX", "")) + (shlex.split(os.environ["DRV_CMD"]) if os.environ.get("DRV_CMD")
                                                      else [sys.executable, SERVER])
p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
for r in reqs:
    p.stdin.write(json.dumps(r) + "\n")
    p.stdin.flush()
    if "id" in r:
        line = p.stdout.readline()
        print(line.strip() if line else '{"drv":"no response"}')
p.stdin.close()
p.wait(timeout=30)
