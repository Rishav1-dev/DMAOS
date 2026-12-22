"""netguard - agents and checks cannot open internet sockets.  MIT License (see LICENSE).

2026-12-17 (prompt-injection gap 1): a hijacked agent, or agent-written code run as a check, could send the project
out over the internet. lock() installs a seccomp filter in the calling process: from then on socket() for IPv4,
IPv6, raw packets and vsock fails with EACCES (Permission denied), and io_uring cannot be set up (it could open
sockets around the filter). Unix sockets (the board, the shell helper) still work. The filter is kept across fork
and exec and can never be removed, so everything an agent or a check starts is locked too.

No capability is needed: the process sets no_new_privs first (the container already runs with it). Loopback is
blocked as well (seccomp cannot see addresses); the owner allows the network with AGENT_NETWORK=on in board.env.
"""
import ctypes
import os
import platform
import struct

# per architecture: (AUDIT_ARCH, socket, io_uring_setup)
ARCHES = {"x86_64": (0xC000003E, 41, 425), "aarch64": (0xC00000B7, 198, 425)}
BLOCKED_FAMILIES = (2, 10, 17, 40)  # AF_INET, AF_INET6, AF_PACKET, AF_VSOCK
EACCES = 13
RET_ALLOW, RET_KILL, RET_ERRNO = 0x7FFF0000, 0x80000000, 0x00050000
LD_W_ABS, JEQ_K, JGE_K, RET_K = 0x20, 0x15, 0x35, 0x06
PR_SET_NO_NEW_PRIVS, PR_SET_SECCOMP, SECCOMP_MODE_FILTER = 38, 22, 2


def wanted(conf):
    """True unless the owner allowed the network (AGENT_NETWORK=on in board.env)."""
    return str((conf or {}).get("AGENT_NETWORK", "off")).strip().lower() not in ("on", "yes", "1", "true")


def program(machine=None):
    arch, nr_socket, nr_uring = ARCHES[machine or platform.machine()]
    deny = RET_ERRNO | EACCES
    p = [(LD_W_ABS, 0, 0, 4),            # 0  arch
         (JEQ_K, 1, 0, arch),            # 1  native -> 3
         (RET_K, 0, 0, RET_KILL),        # 2  another ABI (i386 socketcall): never
         (LD_W_ABS, 0, 0, 0),            # 3  syscall number
         (JGE_K, 0, 1, 0x40000000),      # 4  x32 numbers -> 5
         (RET_K, 0, 0, RET_KILL),        # 5
         (JEQ_K, 0, 1, nr_uring),        # 6  io_uring_setup -> 7
         (RET_K, 0, 0, deny),            # 7
         (JEQ_K, 1, 0, nr_socket),       # 8  socket -> 10
         (RET_K, 0, 0, RET_ALLOW),       # 9
         (LD_W_ABS, 0, 0, 16)]           # 10 args[0] (the family; low 32 bits)
    n = len(BLOCKED_FAMILIES)
    for i, fam in enumerate(BLOCKED_FAMILIES):
        p.append((JEQ_K, n - i, 0, fam))  # -> the deny at the end
    p += [(RET_K, 0, 0, RET_ALLOW), (RET_K, 0, 0, deny)]
    return p


def lock():
    """Lock the calling process (and all it starts) out of the network. Raises OSError when that fails."""
    install(program())


def mark():
    """The network stays open, but the process still carries a filter: the tripwire knows an agent's programs by it."""
    install([(RET_K, 0, 0, RET_ALLOW)])


def install(insns):
    buf = ctypes.create_string_buffer(b"".join(struct.pack("=HBBI", *i) for i in insns))

    class Fprog(ctypes.Structure):
        _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.c_void_p)]
    prog = Fprog(len(insns), ctypes.cast(buf, ctypes.c_void_p))
    libc = ctypes.CDLL(None, use_errno=True)
    libc.prctl.argtypes = [ctypes.c_int, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong]
    if libc.prctl(PR_SET_NO_NEW_PRIVS, 1, None, 0, 0) != 0 or \
            libc.prctl(PR_SET_SECCOMP, SECCOMP_MODE_FILTER, ctypes.byref(prog), 0, 0) != 0:
        e = ctypes.get_errno()
        raise OSError(e, "netguard: could not lock the network: %s" % os.strerror(e))
