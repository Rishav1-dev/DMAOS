"""An owner at a terminal: starts dmaos-setup on a real one and types each answer when its question is there.
python3 -c "$(cat typist.py)" ANSWERS COMMAND..."""
import os
import pty
import re
import select
import sys
import time

answers = sys.argv[1].split("\n") if sys.argv[1] else []
pid, fd = pty.fork()
if pid == 0:
    os.execvp("dmaos-setup", ["dmaos-setup"] + sys.argv[2:])
seen, end = "", time.time() + 100
while time.time() < end:
    if select.select([fd], [], [], 0.2)[0]:
        try:
            data = os.read(fd, 65536).decode("utf-8", "replace")
        except OSError:
            break
        if not data:
            break
        sys.stdout.write(data)
        seen += data
    elif answers and re.search(r"(\]|\)|name|email): $", seen):
        os.write(fd, (answers.pop(0) + "\n").encode())
        seen = ""
sys.stdout.flush()
sys.exit(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]))
