"""A folder of the user's, looked at without waiting on a network share that has gone.

The folder to work in may be on a share (NFS, SMB, or FUSE: gvfs, sshfs, rclone), and a look at one whose server has
gone (whether it is a folder, where it really is) waits in the kernel for as long as the share does: for good, on a
thread nothing can end, and the app could then never quit. So a user's folder is looked at by a Python of its own,
which is ended if it hasn't answered in SHARE_SECONDS (a share that is there answers in a fraction of a second: one
that hasn't in 10 is taken as gone, the author's rule, Nov 2026), and not waited for once it is ended: a process stuck
on a share can't go until the share answers, and it is left to go then. Which mount a path is on is read from
/proc/self/mountinfo, which the kernel answers itself, never the share (`remote`). After DA Media Browser's
core/disk.py and core/procs.py."""

from __future__ import annotations

import json
import os
import sys
# by name, as they are now: a test standing in for subprocess.Popen (the terminal it would open) stands in for
# nothing here
from subprocess import DEVNULL, PIPE, Popen, TimeoutExpired

# a share that hasn't answered in this long is taken as gone
SHARE_SECONDS = 10.0
# a look that was ended (killed) is waited for this long at most, then left to go when it can
END_SECONDS = 2.0

# Filesystems that reach over the network, or through a program (FUSE) that may: a look at them can wait. fuseblk is
# a local disk through FUSE (NTFS).
_REMOTE = {"cifs", "smb3", "smbfs", "nfs", "nfs4", "9p", "ceph", "glusterfs", "afs", "davfs", "ncpfs", "autofs",
           "fuse", "sshfs"}

# the look itself, in a Python of its own: whether the path is a folder, and its real path. A folder is also asked
# statvfs, which goes to the share's server itself: right after a share has gone, its client answers isdir and
# realpath from what it has cached (a CIFS folder looked at shortly before still answered, seen in the lab), and
# statvfs waits while the server is gone, so the look is ended as it should be (a finding of DA Privacy Kit's lab
# checks, Nov 2026). On a local disk it answers at once; an error from it is no answer about the folder.
_LOOK = """\
import json, os, sys
path = sys.argv[1]
is_dir, real = os.path.isdir(path), os.path.realpath(path)
if is_dir:
    try:
        os.statvfs(real)
    except OSError:
        pass
print(json.dumps([is_dir, real]))
"""


class Gone(Exception):
    """The folder didn't answer in time: taken as on a share that has gone."""

    def __init__(self, folder: str, seconds: float, said: str = ""):
        super().__init__(said or f"{folder} didn't answer in {seconds:g} seconds: it may be on a network share that "
                                 "has gone.")


def end(proc: Popen) -> None:
    """Kill `proc` and wait for it to go, END_SECONDS at most: one stuck on a share that has gone can't go until the
    share answers, and is left to (Popen reaps it then)."""
    try:
        proc.kill()
    except OSError:
        pass
    try:
        proc.wait(END_SECONDS)
    except TimeoutExpired:
        pass
    for stream in (proc.stdout, proc.stderr):
        if stream is not None:
            try:
                stream.close()
            except OSError:
                pass


def look(folder: str, timeout: float | None = None) -> tuple[bool, str]:
    """(whether `folder` is a folder, its real path as os.path.realpath has it), asked by a Python of its own, which is
    ended if it hasn't answered in `timeout` seconds (SHARE_SECONDS when not said): Gone then."""
    timeout = SHARE_SECONDS if timeout is None else timeout
    folder = str(folder)
    if not folder or "\0" in folder:
        return False, folder
    try:
        proc = Popen([sys.executable, "-I", "-S", "-X", "utf8", "-c", _LOOK, folder], stdin=DEVNULL, stdout=PIPE,
                     stderr=DEVNULL)
    except OSError as e:
        raise Gone(folder, 0, f"{folder} couldn't be looked at ({e.strerror or e}).") from None
    try:
        out, _ = proc.communicate(timeout=timeout)
    except TimeoutExpired:
        end(proc)
        raise Gone(folder, timeout) from None
    except BaseException:
        end(proc)
        raise
    try:
        is_dir, real = json.loads(out)
    except (ValueError, TypeError):
        return False, folder
    return bool(is_dir), str(real)


def _unescape(field: str) -> str:
    # mountinfo writes a space, tab, newline and backslash as octal escapes
    return field.replace("\\040", " ").replace("\\011", "\t").replace("\\012", "\n").replace("\\134", "\\")


def remote(path: str, mountinfo: str | None = None) -> bool:
    """Whether `path` is on a network share (or a FUSE one), by the mount it is under as the kernel's table has it,
    never asked of the disk. Its words as written: a link elsewhere isn't followed."""
    if mountinfo is None:
        try:
            with open("/proc/self/mountinfo", encoding="utf-8", errors="replace") as f:
                mountinfo = f.read()
        except OSError:
            return False
    path = os.path.normpath(os.path.abspath(str(path)))
    best, kind = "", ""
    for line in mountinfo.splitlines():
        fields = line.split(" ")
        try:
            dash = fields.index("-")
        except ValueError:
            continue
        if len(fields) <= dash + 1 or len(fields) <= 4:
            continue
        point = _unescape(fields[4])
        if (path == point or path.startswith(point.rstrip("/") + "/")) and len(point) >= len(best):
            best, kind = point, fields[dash + 1]
    family = kind.split(".", 1)[0]
    return kind != "fuseblk" and (kind in _REMOTE or family in _REMOTE)
