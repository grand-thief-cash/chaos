"""Start the native terminal shell with access to its own job workspace."""
import ctypes
import errno
import os
from pathlib import Path
import signal
import sys

LIBC = ctypes.CDLL(None, use_errno=True)
EXECUTE, WRITE, READ, READ_DIR = 1, 2, 4, 8
FS_ACTIONS = (1 << 13) - 1
FS_TRUNCATE = 1 << 14
CREATE_RULESET, ADD_RULE, RESTRICT_SELF = 444, 445, 446


class PathRule(ctypes.Structure):
    _layout_ = "ms"  # Packed kernel ABI, with no trailing padding.
    _pack_ = 1
    _fields_ = [("allowed_access", ctypes.c_uint64), ("parent_fd", ctypes.c_int32)]


class ArgumentRule(ctypes.Structure):
    _fields_ = [("arg", ctypes.c_uint), ("op", ctypes.c_int),
                ("datum_a", ctypes.c_uint64), ("datum_b", ctypes.c_uint64)]


def checked(result):
    if result < 0:
        raise OSError(ctypes.get_errno(), "could not enable task filesystem isolation")
    return result


def restrict_files(workspace, references):
    abi = checked(LIBC.syscall(CREATE_RULESET, 0, 0, 1))
    rights = FS_ACTIONS | (FS_TRUNCATE if abi >= 3 else 0)
    attr = ctypes.c_uint64(rights)
    rules = checked(LIBC.syscall(CREATE_RULESET, ctypes.byref(attr), ctypes.sizeof(attr), 0))
    paths = {workspace: rights, "/dev/null": READ | WRITE, "/dev/urandom": READ, "/dev/random": READ,
             "/etc/localtime": READ, "/etc/ld.so.cache": READ, "/etc/passwd": READ, "/etc/nsswitch.conf": READ,
             "/etc/profile": READ, "/etc/profile.d": READ | READ_DIR}
    if references != workspace:
        paths[references] = READ | READ_DIR
    for path in ("/usr", "/bin", "/sbin", "/lib", "/lib64", "/opt/hermes"):
        paths[path] = READ | READ_DIR | EXECUTE
    try:
        for path, access in paths.items():
            if not os.path.exists(path):
                continue
            fd = os.open(path, os.O_PATH | os.O_CLOEXEC)
            try:
                rule = PathRule(access, fd)
                checked(LIBC.syscall(ADD_RULE, rules, 1, ctypes.byref(rule), 0))
            finally:
                os.close(fd)
        checked(LIBC.prctl(38, 1, 0, 0, 0))  # PR_SET_NO_NEW_PRIVS
        checked(LIBC.syscall(RESTRICT_SELF, rules, 0))
    finally:
        os.close(rules)
    return abi


def restrict_syscalls(abi):
    seccomp = ctypes.CDLL("libseccomp.so.2")
    seccomp.seccomp_init.restype = ctypes.c_void_p
    seccomp.seccomp_rule_add_array.argtypes = (ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int,
                                              ctypes.c_uint, ctypes.POINTER(ArgumentRule))
    seccomp.seccomp_load.argtypes = (ctypes.c_void_p,)
    seccomp.seccomp_release.argtypes = (ctypes.c_void_p,)
    seccomp.seccomp_syscall_resolve_name.argtypes = (ctypes.c_char_p,)
    allow, deny = 0x7fff0000, 0x00050000 | errno.EPERM
    rules = seccomp.seccomp_init(allow)
    if not rules:
        raise RuntimeError("could not initialize the terminal syscall filter")
    try:
        def block(name, argument=None):
            number = seccomp.seccomp_syscall_resolve_name(name.encode("ascii"))
            if number >= 0 and seccomp.seccomp_rule_add_array(
                rules, deny, number, int(argument is not None), ctypes.byref(argument) if argument else None
            ) != 0:
                raise RuntimeError(f"could not restrict terminal syscall {name}")

        # Dotfiles, service files and other tasks cannot be reached through processes or sockets.
        for name in ("socket", "socketcall", "ptrace", "process_vm_readv", "process_vm_writev", "pidfd_getfd",
                     "pidfd_open", "pidfd_send_signal", "kill", "tkill", "tgkill", "rt_sigqueueinfo",
                     "rt_tgsigqueueinfo", "chown", "lchown", "fchown", "fchownat", "chmod", "fchmod",
                     "fchmodat", "fchmodat2", "setxattr", "lsetxattr", "fsetxattr", "removexattr",
                     "lremovexattr", "fremovexattr", "utime", "utimes", "utimensat", "futimesat",
                     "io_uring_setup", "setsid", "setpgid", "prctl"):
            block(name)
        if abi < 3:
            block("truncate")
            block("openat2")
            # On older kernels, O_RDONLY|O_TRUNC can truncate without the write check.
            read_truncate = os.O_ACCMODE | os.O_TRUNC
            for name, index in (("open", 1), ("openat", 2)):
                block(name, ArgumentRule(index, 7, read_truncate, os.O_TRUNC))  # SCMP_CMP_MASKED_EQ
        if seccomp.seccomp_load(rules) != 0:
            raise RuntimeError("could not enable the terminal syscall filter")
    finally:
        seccomp.seccomp_release(rules)


def main():
    workspace = Path(sys.argv[1]).resolve(strict=True)
    if not Path.cwd().resolve().is_relative_to(workspace):
        os.chdir(workspace)
    temp = workspace / ".terminal-tmp"
    temp.mkdir(mode=0o700, exist_ok=True)
    checked(LIBC.prctl(1, signal.SIGKILL, 0, 0, 0))  # PR_SET_PDEATHSIG
    references = Path(sys.argv[2]).resolve(strict=True)
    if not workspace.is_relative_to(references):
        raise ValueError("invalid task reference directory")
    restrict_syscalls(restrict_files(str(workspace), str(references)))
    env = {key: os.environ[key] for key in ("PATH", "LANG", "LC_ALL", "TZ", "TERM") if key in os.environ}
    env.update(HOME=str(workspace), TMPDIR=str(temp), PYTHONDONTWRITEBYTECODE="1")
    os.execve("/bin/bash", ["/bin/bash", *sys.argv[3:]], env)


if __name__ == "__main__":
    main()
