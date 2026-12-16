"""Private, local character-terminal transport for the upstream JiraTUI."""
from __future__ import annotations

import asyncio
import errno
import os
import signal
import struct
import sys
from pathlib import Path

JIRATUI_VERSION = "1.21.0"
MAX_INPUT = 1024 * 1024


def data_root():
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "tui-platform" / "jiratui"


def config_path():
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "tui-platform" / "jiratui" / "config.yaml"


def executable():
    path = data_root() / JIRATUI_VERSION / "venv/bin/jiratui"
    return path if path.is_file() and os.access(path, os.X_OK) else None


# Establish a controlling terminal in the new child, not in a preexec_fn
# (which can deadlock a multi-threaded Textual parent).
CHILD_BOOTSTRAP = (
    "import os,sys,fcntl,termios;"
    "fcntl.ioctl(0,termios.TIOCSCTTY,0);os.umask(0o077);"
    "os.execv(sys.argv[1],sys.argv[1:])"
)


class PtySession:
    def __init__(self, output, exited):
        self.output = output
        self.exited = exited
        self.process = None
        self.fd = None
        self.loop = None
        self.waiter = None
        self.pending = bytearray()

    async def start(self, command, columns, rows, env):
        import fcntl
        import pty
        import termios
        self.loop = asyncio.get_running_loop()
        master, slave = pty.openpty()
        try:
            fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", rows, columns, 0, 0))
            self.process = await asyncio.create_subprocess_exec(
                sys.executable, "-c", CHILD_BOOTSTRAP, *map(str, command),
                stdin=slave, stdout=slave, stderr=slave, env=env,
                start_new_session=True,
            )
        except BaseException:
            os.close(master)
            raise
        finally:
            os.close(slave)
        self.fd = master
        os.set_blocking(master, False)
        self.loop.add_reader(master, self._read)
        self.waiter = asyncio.create_task(self._wait())

    def _read(self):
        if self.fd is None:
            return
        try:
            data = os.read(self.fd, 65536)
        except BlockingIOError:
            return
        except OSError as exc:
            if exc.errno not in (errno.EIO, errno.EBADF):
                self._signal(signal.SIGTERM)
            self._close_fd()
            return
        if data:
            self.output(data)
        else:
            self._close_fd()

    def send(self, data):
        if self.fd is None or not data or len(self.pending) + len(data) > MAX_INPUT:
            return False
        self.pending.extend(data)
        self._write()
        return True

    def _write(self):
        if self.fd is None:
            return
        try:
            if self.pending:
                count = os.write(self.fd, self.pending)
                del self.pending[:count]
        except BlockingIOError:
            pass
        except OSError:
            self._close_fd()
            return
        if self.pending:
            self.loop.add_writer(self.fd, self._write)
        else:
            self.loop.remove_writer(self.fd)

    def resize(self, columns, rows):
        if self.fd is not None:
            import fcntl
            import termios
            try:
                fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, columns, 0, 0))
            except OSError:
                pass

    def _close_fd(self):
        if self.fd is not None:
            self.loop.remove_reader(self.fd)
            self.loop.remove_writer(self.fd)
            os.close(self.fd)
            self.fd = None
        self.pending.clear()

    def _signal(self, sig):
        if self.process and self.process.returncode is None:
            try:
                os.killpg(self.process.pid, sig)
            except ProcessLookupError:
                pass

    async def _wait(self):
        code = await self.process.wait()
        # Drain the final frame before closing the descriptor.
        for _ in range(16):
            if self.fd is None:
                break
            self._read()
        self._close_fd()
        self.exited(code)

    async def stop(self):
        if self.process is None:
            return
        self._signal(signal.SIGTERM)
        if self.waiter is not None:
            try:
                await asyncio.wait_for(asyncio.shield(self.waiter), 2)
            except asyncio.TimeoutError:
                self._signal(signal.SIGKILL)
                await self.waiter
        self._close_fd()
