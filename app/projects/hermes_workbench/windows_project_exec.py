"""Run a Windows project command with the provisioned Leto AppContainer identity.

This is a local launcher. Its caller supplies one JSON request on stdin.
"""
import ctypes
from ctypes import wintypes
import json
import msvcrt
import os
from pathlib import Path
import sys
import subprocess
import threading


DRIVE_ROOT = Path("D:/")
DEFAULT_WORKSPACE = DRIVE_ROOT / "projects"
PROFILE = "Leto.ProjectExec"
MAX_OUTPUT = 96 * 1024
DWORD = wintypes.DWORD
HANDLE = wintypes.HANDLE
POINTER = ctypes.c_void_p


class StartupInfo(ctypes.Structure):
    _fields_ = [
        ("cb", DWORD), ("reserved", wintypes.LPWSTR), ("desktop", wintypes.LPWSTR), ("title", wintypes.LPWSTR),
        *[(field, DWORD) for field in ("x", "y", "width", "height", "chars_x", "chars_y", "fill", "flags")],
        ("show", wintypes.WORD), ("reserved_size", wintypes.WORD), ("reserved_data", POINTER),
        ("stdin", HANDLE), ("stdout", HANDLE), ("stderr", HANDLE),
    ]


class StartupInfoEx(ctypes.Structure):
    _fields_ = [("startup", StartupInfo), ("attributes", POINTER)]


class SecurityCapabilities(ctypes.Structure):
    _fields_ = [("sid", POINTER), ("capabilities", POINTER), ("count", DWORD), ("reserved", DWORD)]


class ProcessInfo(ctypes.Structure):
    _fields_ = [("process", HANDLE), ("thread", HANDLE), ("process_id", DWORD), ("thread_id", DWORD)]


class JobLimits(ctypes.Structure):
    _fields_ = [
        ("process_time", ctypes.c_int64), ("job_time", ctypes.c_int64), ("flags", DWORD),
        ("min_memory", ctypes.c_size_t), ("max_memory", ctypes.c_size_t),
        ("active_processes", DWORD), ("affinity", ctypes.c_size_t),
        ("priority", DWORD), ("schedule", DWORD),
    ]


class ExtendedJobLimits(ctypes.Structure):
    _fields_ = [
        ("limits", JobLimits), ("io_counters", ctypes.c_uint64 * 6),
        ("process_memory", ctypes.c_size_t), ("job_memory", ctypes.c_size_t),
        ("peak_process_memory", ctypes.c_size_t), ("peak_job_memory", ctypes.c_size_t),
    ]


def api(dll, name, result, *params):
    function = getattr(dll, name)
    function.restype = result
    function.argtypes = params
    return function


def check(result):
    if not result:
        raise ctypes.WinError(ctypes.get_last_error())
    return result


def run(command, cwd, timeout, engine):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    userenv = ctypes.WinDLL("userenv", use_last_error=True)
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    bool_type = wintypes.BOOL
    str_type = wintypes.LPCWSTR
    size_type = ctypes.c_size_t
    close = api(kernel, "CloseHandle", bool_type, HANDLE)
    update = api(kernel, "UpdateProcThreadAttribute", bool_type, POINTER, DWORD, size_type,
                 POINTER, size_type, POINTER, POINTER)
    init = api(kernel, "InitializeProcThreadAttributeList", bool_type, POINTER, DWORD, DWORD,
               ctypes.POINTER(size_type))
    delete = api(kernel, "DeleteProcThreadAttributeList", None, POINTER)
    derive = api(userenv, "DeriveAppContainerSidFromAppContainerName", ctypes.c_long,
                 str_type, ctypes.POINTER(POINTER))
    start = api(kernel, "CreateProcessW", bool_type, str_type, wintypes.LPWSTR, POINTER, POINTER,
                bool_type, DWORD, POINTER, str_type, POINTER, ctypes.POINTER(ProcessInfo))
    make_job = api(kernel, "CreateJobObjectW", HANDLE, POINTER, str_type)
    set_job = api(kernel, "SetInformationJobObject", bool_type, HANDLE, ctypes.c_int, POINTER, DWORD)
    assign_job = api(kernel, "AssignProcessToJobObject", bool_type, HANDLE, HANDLE)
    end_process = api(kernel, "TerminateProcess", bool_type, HANDLE, DWORD)
    resume = api(kernel, "ResumeThread", DWORD, HANDLE)
    wait = api(kernel, "WaitForSingleObject", DWORD, HANDLE, DWORD)
    exit_code = api(kernel, "GetExitCodeProcess", bool_type, HANDLE, ctypes.POINTER(DWORD))

    profile_sid = POINTER()
    if derive(PROFILE, ctypes.byref(profile_sid)):
        raise RuntimeError("Could not derive the configured Leto execution identity")
    length = size_type()
    init(None, 2, 0, ctypes.byref(length))
    attributes = ctypes.create_string_buffer(length.value)
    check(init(attributes, 2, 0, ctypes.byref(length)))
    with open(os.devnull, "rb") as null_input:
        output_read, output_write = os.pipe()
        error_read, error_write = os.pipe()
        output, errors = bytearray(), bytearray()
        truncated = False

        def drain(fd, destination, limit):
            nonlocal truncated
            with os.fdopen(fd, "rb") as stream:
                while data := stream.read(4096):
                    remaining = limit - len(destination)
                    destination.extend(data[:remaining])
                    if len(data) > remaining:
                        truncated = True

        readers = [
            threading.Thread(target=drain, args=(output_read, output, MAX_OUTPUT), name="windows-command-output"),
            threading.Thread(target=drain, args=(error_read, errors, 8 * 1024), name="windows-command-errors"),
        ]
        for reader in readers:
            reader.start()
        process = ProcessInfo()
        job = None
        try:
            input_handle = msvcrt.get_osfhandle(null_input.fileno())
            output_handle = msvcrt.get_osfhandle(output_write)
            error_handle = msvcrt.get_osfhandle(error_write)
            for handle in (input_handle, output_handle, error_handle):
                os.set_handle_inheritable(handle, True)
            handles = (HANDLE * 3)(input_handle, output_handle, error_handle)
            caps = SecurityCapabilities(profile_sid, None, 0, 0)
            check(update(attributes, 0, 0x20002, handles, ctypes.sizeof(handles), None, None))
            check(update(attributes, 0, 0x20009, ctypes.byref(caps), ctypes.sizeof(caps), None, None))
            info = StartupInfoEx()
            info.startup.cb = ctypes.sizeof(info)
            info.startup.flags = 0x100  # STARTF_USESTDHANDLES
            info.startup.stdin = input_handle
            info.startup.stdout = output_handle
            info.startup.stderr = error_handle
            info.attributes = ctypes.cast(attributes, POINTER)

            job = check(make_job(None, None))
            limits = ExtendedJobLimits()
            limits.limits.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            check(set_job(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)))
            system = Path(os.environ["SystemRoot"])
            shell = str(system / "System32" / "cmd.exe")
            if engine == "python":
                exe = str(Path(__file__).parent / "python" / "python.exe")
                arguments = subprocess.list2cmdline([exe, "-I", "-B", "-X", "utf8", "-c", command])
            else:
                exe = shell
                arguments = f'"{exe}" /d /s /c "{command}"'
            command_line = ctypes.create_unicode_buffer(arguments)
            inherited = ("APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "PROGRAMFILES",
                         "SYSTEMDRIVE", "USERNAME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH")
            environment = {key: os.environ[key] for key in inherited if key in os.environ}
            environment.update(ComSpec=shell, Path=f"{system / 'System32'};{system}",
                               PATHEXT=".COM;.EXE;.BAT;.CMD", SystemRoot=str(system),
                               TEMP=str(cwd), TMP=str(cwd), WINDIR=str(system))
            entries = [f"{key}={value}" for key, value in sorted(environment.items(), key=lambda pair: pair[0].casefold())]
            env = ctypes.create_unicode_buffer("\0".join(entries) + "\0\0")
            # Start suspended so no child can run before the job owns it.
            flags = 0x08080000 | 0x00000400 | 0x00000004
            check(start(exe, command_line, None, None, True, flags, env, str(cwd),
                        ctypes.byref(info), ctypes.byref(process)))
            if not assign_job(job, process.process):
                error = ctypes.WinError(ctypes.get_last_error())
                end_process(process.process, 1)
                raise error
            if resume(process.thread) == 0xFFFFFFFF:
                raise ctypes.WinError(ctypes.get_last_error())
            waited = wait(process.process, timeout * 1000)
            if waited not in {0, 258}:
                raise ctypes.WinError(ctypes.get_last_error())
            code = DWORD()
            if waited == 0:
                check(exit_code(process.process, ctypes.byref(code)))
        finally:
            if job:
                close(job)
            if process.process:
                close(process.process)
                close(process.thread)
            os.close(output_write)
            os.close(error_write)
            for reader in readers:
                reader.join()
            delete(attributes)
            api(advapi, "FreeSid", POINTER, POINTER)(profile_sid)
    encoding = "utf-8" if engine == "python" else f"cp{api(kernel, 'GetOEMCP', DWORD)()}"
    return {"exit_code": code.value if waited == 0 else None, "timed_out": waited == 258,
            "output": output.decode(encoding, errors="replace"), "stderr": errors.decode(encoding, errors="replace"),
            "truncated": truncated}


def main():
    data = sys.stdin.buffer.read(16 * 1024 + 1)
    if len(data) > 16 * 1024:
        raise ValueError("Command request exceeds the size limit")
    request = json.loads(data)
    if not isinstance(request, dict) or set(request) - {"command", "cwd", "timeout", "engine"}:
        raise ValueError("Invalid command request")
    command = request["command"]
    if (not isinstance(command, str) or not command.strip() or "\0" in command or
            len(command.encode("utf-16-le")) > 12000):
        raise ValueError("Invalid or oversized command")
    timeout = request.get("timeout", 60)
    if type(timeout) is not int or not 1 <= timeout <= 900:
        raise ValueError("Timeout must be 1–900 seconds")
    root = DRIVE_ROOT.resolve(strict=True)
    cwd = (DEFAULT_WORKSPACE / request.get("cwd", ".")).resolve(strict=True)
    if not cwd.is_relative_to(root) or not cwd.is_dir():
        raise ValueError("Working directory must be inside D:/")
    engine = request.get("engine", "cmd")
    if engine not in ("cmd", "python"):
        raise ValueError("Engine must be cmd or python")
    print(json.dumps(run(command, cwd, timeout, engine), ensure_ascii=True), flush=True)


if __name__ == "__main__":
    try:
        main()
    except (KeyError, OSError, RuntimeError, TypeError, ValueError) as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=True), flush=True)
        raise SystemExit(1)
