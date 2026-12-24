"""State-directory ownership and the verified identity of its running service."""
import http.client
import json
import os
import time

from .scaffold import atomic_write

INSTANCE = "instance.json"
PROBE_HEADER = "X-MAS-Instance-Probe"
MATCH_HEADER = "X-MAS-Instance-Match"
HOSTS = ("127.0.0.1", "::1")
ATTACH_TIMEOUT = 10.0


class StateLocked(ValueError):
    """Another live process holds service.lock."""


class state_lock:
    def __init__(self, directory):
        self.directory = directory

    def __enter__(self):
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.stream = (self.directory / "service.lock").open("a+b")
        try:
            # Windows locks are mandatory: even reading the held byte fails.
            self.stream.seek(0)
            if not self.stream.read(1):
                self.stream.write(b"0")
                self.stream.flush()
            self.stream.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.stream.close()
            raise StateLocked(f"Another MAS service owns this state directory: {self.directory}") from None
        return self

    def __exit__(self, *args):
        self.stream.close()


def base_url(host, port):
    return f"http://{'[' + host + ']' if ':' in host else host}:{port}"


def write_instance(directory, host, port, instance_token):
    record = dict(pid=os.getpid(), host=host, port=port, token=instance_token, state_dir=str(directory))
    atomic_write(directory / INSTANCE, (json.dumps(record, indent=2) + "\n").encode())


def clear_instance(directory):
    """Best effort: service.lock, not this file, decides who owns the directory."""
    try:
        (directory / INSTANCE).unlink(missing_ok=True)
    except OSError:
        pass  # a concurrent `mas web` may be reading it on Windows


def matches(host, port, instance_token, timeout=2.0):
    """True only if the listener proves it is the instance that owns the token."""
    # http.client uses no proxy and follows no redirect.
    connection = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        connection.request("GET", "/api/v1/health", headers={PROBE_HEADER: instance_token})
        response = connection.getresponse()
        return response.status == 200 and response.getheader(MATCH_HEADER) == "true"
    except (OSError, ValueError, http.client.HTTPException):
        return False
    finally:
        connection.close()


def running_url(directory):
    """URL of the verified service holding this directory's lock, else None."""
    try:
        record = json.loads((directory / INSTANCE).read_text(encoding="utf-8"))
        host, port, instance_token = record["host"], record["port"], record["token"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if (host not in HOSTS or type(port) is not int or not 0 < port < 65536
            or not isinstance(instance_token, str) or not instance_token):
        return None
    return base_url(host, port) + "/" if matches(host, port, instance_token) else None


def wait_for_running(directory, timeout=None):
    """The lock holder may still be starting, so retry briefly before giving up."""
    deadline = time.monotonic() + (ATTACH_TIMEOUT if timeout is None else timeout)
    while True:
        if url := running_url(directory):
            return url
        if time.monotonic() >= deadline:
            return None
        time.sleep(0.2)
