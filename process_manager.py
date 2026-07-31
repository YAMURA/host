"""
Handles the actual OS-level running of user scripts.

IMPORTANT: This applies a *safety net* (CPU/memory rlimits) to catch runaway
or buggy scripts. It is NOT a security sandbox. A malicious script can still
read/write the filesystem, open sockets, etc. Only let approved/trusted users
run scripts, or put this behind a real container sandbox (Docker/gVisor/
firejail) before exposing it more broadly.
"""
import os
import signal
import subprocess
import sys

from config import ALLOWED_EXTENSIONS, CPU_TIME_LIMIT_SEC, MEM_LIMIT_MB

# Keep references to Popen objects we spawned this session so we can reap
# them properly (poll()/wait()) instead of leaving zombies around. Without
# this, os.kill(pid, 0) can report a finished-but-unreaped child as "alive".
_processes: dict[int, subprocess.Popen] = {}


def _limit_resources():
    """Runs inside the child process (Unix only) right before exec."""
    if os.name == "nt":
        return
    import resource
    try:
        resource.setrlimit(resource.RLIMIT_CPU, (CPU_TIME_LIMIT_SEC, CPU_TIME_LIMIT_SEC))
        mem_bytes = MEM_LIMIT_MB * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (mem_bytes, mem_bytes))
    except Exception:
        pass  # best effort; some hosts restrict rlimit changes
    # Put the child in its own process group so we can kill it and any
    # children it spawns as a unit.
    os.setpgrp()


def interpreter_for(language: str) -> str:
    for ext, interp in ALLOWED_EXTENSIONS.items():
        if ALLOWED_EXTENSIONS[ext] == language or ext.lstrip(".") == language:
            return interp
    # language stored is already the interpreter name in our schema
    return language


def start_process(script_path: str, language: str, log_path: str) -> int:
    """Launch the script, return its PID. Raises on failure to spawn."""
    interpreter = language  # we store the interpreter binary directly as 'language'
    log_file = open(log_path, "a", buffering=1)
    log_file.write(f"\n----- started -----\n")
    kwargs = dict(
        stdout=log_file,
        stderr=subprocess.STDOUT,
        cwd=os.path.dirname(script_path),
    )
    if os.name != "nt":
        kwargs["preexec_fn"] = _limit_resources
    else:
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP

    proc = subprocess.Popen([interpreter, script_path], **kwargs)
    _processes[proc.pid] = proc
    return proc.pid


def is_running(pid: int) -> bool:
    if not pid:
        return False

    # Preferred path: we spawned this process ourselves this session, so we
    # have the Popen object. poll() reaps it properly (no zombie) and gives
    # an authoritative answer.
    proc = _processes.get(pid)
    if proc is not None:
        if proc.poll() is None:
            return True
        _processes.pop(pid, None)
        return False

    # Fallback path: pid we don't have a Popen for (e.g. loaded from the DB
    # after a bot restart). Try a non-blocking reap in case it's an orphaned
    # zombie child of ours, then fall back to a plain existence check.
    if os.name == "nt":
        try:
            import ctypes
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if handle:
                ctypes.windll.kernel32.CloseHandle(handle)
                return True
            return False
        except Exception:
            return False

    try:
        reaped_pid, _status = os.waitpid(pid, os.WNOHANG)
        if reaped_pid == pid:
            return False  # it had already exited; we just reaped it
    except ChildProcessError:
        pass  # not our child (e.g. spawned before a restart) -- fall through

    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def stop_process(pid: int) -> bool:
    if not pid:
        return False

    proc = _processes.get(pid)
    if proc is not None:
        try:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        except Exception:
            return False
        finally:
            _processes.pop(pid, None)
        return True

    # No Popen reference (e.g. after a bot restart) -- fall back to signaling
    # the process group directly.
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
        else:
            try:
                os.killpg(pid, signal.SIGTERM)
            except ProcessLookupError:
                return False
        return True
    except Exception:
        return False


def tail_log(log_path: str, n_lines: int) -> str:
    if not os.path.exists(log_path):
        return "(no log output yet)"
    try:
        with open(log_path, "r", errors="replace") as f:
            lines = f.readlines()
        tail = lines[-n_lines:]
        text = "".join(tail).strip()
        return text if text else "(no log output yet)"
    except Exception as e:
        return f"(could not read log: {e})"
