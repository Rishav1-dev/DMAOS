"""execguard - every program the board's own users start is held by the kernel until root allows it.  MIT License.

The board (boardsvc) and its git users need two or three programs. If a bug ever lets someone make them start
anything else, that start is the break-in. Guard.lock() puts a seccomp filter on the new process: from then on each
execve() of it and of everything it starts waits in the kernel, and a thread of the root service (this file) reads
which program it is. A program on the list goes on. Any other one is refused before it has run a single instruction,
and `breach` is called first. The filter can never be removed again, not even by a process that became root.

    g = Guard(uid, gid, allowed, breach)
    subprocess.Popen([ABSOLUTE PATH, ...], preexec_fn=g.lock, user=uid, group=gid)

Needs Linux 5.5 or newer; supported() tells. No capability is needed.
"""
import ctypes
import fcntl
import os
import platform
import select
import socket
import struct
import threading

# per architecture: (AUDIT_ARCH, seccomp, execve, execveat)
ARCHES = {"x86_64": (0xC000003E, 317, 59, 322), "aarch64": (0xC00000B7, 277, 221, 281)}
RET_ALLOW, RET_KILL, RET_USER_NOTIF = 0x7FFF0000, 0x80000000, 0x7FC00000
LD_W_ABS, JEQ_K, JGE_K, RET_K = 0x20, 0x15, 0x35, 0x06
PR_SET_NO_NEW_PRIVS, SET_MODE_FILTER, NEW_LISTENER = 38, 1, 8
NOTIF_RECV, NOTIF_SEND = 0xC0502100, 0xC0182101
GO_ON, EPERM, ENOENT = 1, 1, 2


class Fprog(ctypes.Structure):
    _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.c_void_p)]


def libc():
    return ctypes.CDLL(None, use_errno=True)


def program(machine=None):
    arch, _, execve, execveat = ARCHES[machine or platform.machine()]
    return [(LD_W_ABS, 0, 0, 4), (JEQ_K, 1, 0, arch), (RET_K, 0, 0, RET_KILL),   # another ABI: never
            (LD_W_ABS, 0, 0, 0), (JGE_K, 0, 1, 0x40000000), (RET_K, 0, 0, RET_KILL),
            (JEQ_K, 1, 0, execve), (JEQ_K, 0, 1, execveat), (RET_K, 0, 0, RET_USER_NOTIF),
            (RET_K, 0, 0, RET_ALLOW)]


class Guard:
    def __init__(self, uid, gid, allowed, breach):
        self.uid, self.gid, self.allowed, self.breach = uid, gid, allowed, breach
        self.started = False
        self.libc = libc()
        insns = program()
        self.buf = ctypes.create_string_buffer(b"".join(struct.pack("=HBBI", *i) for i in insns))
        self.prog = Fprog(len(insns), ctypes.cast(self.buf, ctypes.c_void_p))
        self.mine, self.theirs = socket.socketpair()
        threading.Thread(target=self._judge, daemon=True).start()

    def lock(self):
        """In the new process, before its program starts (preexec_fn). Fails closed: no filter, no start."""
        nr = ARCHES[platform.machine()][1]
        self.libc.prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0)
        fd = self.libc.syscall(nr, SET_MODE_FILTER, NEW_LISTENER, ctypes.byref(self.prog))
        if fd < 0:
            raise OSError(ctypes.get_errno(), "execguard: no filter")
        socket.send_fds(self.theirs, [b"x"], [fd])
        os.close(fd)

    def _judge(self):
        try:
            fds = socket.recv_fds(self.mine, 1, 1)[1]
        except OSError:
            fds = []
        self.mine.close()
        self.theirs.close()
        if not fds:
            return
        fd, poll = fds[0], select.poll()
        poll.register(fd, select.POLLIN)
        try:
            while True:
                ev = poll.poll()
                if ev and ev[0][1] & (select.POLLHUP | select.POLLERR | select.POLLNVAL):
                    return  # everything under the filter has ended
                buf = bytearray(80)
                try:
                    fcntl.ioctl(fd, NOTIF_RECV, buf)
                except OSError:
                    continue  # it died while it waited
                nid, pid, _, nr, _, _, *args = struct.unpack("=QIIiIQ6Q", buf)
                no = self._ask(pid, nr, args)
                try:
                    fcntl.ioctl(fd, NOTIF_SEND, struct.pack("=QqiI", nid, 0, -no, 0 if no else GO_ON))
                except OSError:
                    pass
        finally:
            os.close(fd)  # without a judge every further start fails (ENOSYS)

    def _ask(self, pid, nr, args):
        """0: it may start; else the error the program gets instead."""
        if not self.started:  # the service's own start: an absolute path the service wrote
            self.started = True
            return 0
        try:
            path, argv = self._read(pid, nr, args)
        except (OSError, ValueError):
            path, argv = "?", []
        else:
            if path.startswith("/") and not os.path.lexists(path) and not os.path.realpath(path).startswith(("/proc/", "/dev/")):
                return ENOENT  # a search along PATH. A name in /proc or /dev means another file to that program than to us
        real = os.path.realpath(path) if path.startswith("/") else path
        if self.allowed(real, argv):
            return 0
        self.breach(pid, real, argv)
        return EPERM

    def _read(self, pid, nr, args):
        """The path and arguments the process passed, from its memory. As that user: root has no ptrace right here."""
        at = 1 if nr == ARCHES[platform.machine()][3] else 0
        self.libc.setfsgid(self.gid)
        self.libc.setfsuid(self.uid)  # of this thread only
        try:
            with open("/proc/%d/mem" % pid, "rb", 0) as m:
                def text(ptr):
                    out = b""
                    while b"\0" not in out and len(out) < 4096:
                        m.seek(ptr + len(out))
                        part = m.read(4096 - (ptr + len(out)) % 4096)  # never across a page that may be missing
                        if not part:
                            raise ValueError("no text")
                        out += part
                    return out.split(b"\0")[0].decode("utf-8", "replace")
                argv = []
                while args[at + 1] and len(argv) < 6:
                    m.seek(args[at + 1] + 8 * len(argv))
                    ptr = struct.unpack("=Q", m.read(8))[0]
                    if not ptr:
                        break
                    argv.append(text(ptr))
                return text(args[at]), argv
        finally:
            self.libc.setfsuid(0)
            self.libc.setfsgid(0)


def supported():
    """Can this kernel and container do it? Tried once in a child."""
    if platform.machine() not in ARCHES:
        return False
    pid = os.fork()
    if pid == 0:
        try:
            g = Guard(os.getuid(), os.getgid(), None, None)
            g.lock()
            os._exit(0)
        except BaseException:
            os._exit(1)
    return os.waitpid(pid, 0)[1] == 0
