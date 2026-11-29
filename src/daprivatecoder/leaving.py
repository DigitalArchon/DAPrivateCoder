"""Ending a process whose work is done, whatever is still under way in it.

As it exits, Python waits for every thread that isn't a daemon: asyncio.to_thread's workers above all (the window's
server and each session's proxy hand their blocking work to them), each for as long as what it waits on takes (a
keyring, a share, an attestation), for good where that never answers; and asyncio.run first gives its executor 300
seconds. Quit then closed DA Private Coder only to the eye: the window gone, the process still there, holding its
single-instance name (every launch after it said it was running already) and, until it ended, the lock its sessions
ask about (gate.py); a session's proxy whose Claude Code had gone stayed on with its session's files (until Nov 2026).

Here a loop's executor is let go of as the loop ends (`run`), and once a process's own work is done, threads still at
work in it are given a moment and then left: its exit handlers run, what it printed is flushed, and it ends (`leave`).
Nothing they bring back later is used: there is nothing left to use it. After DA Media Browser's gui/app.py _leave."""

from __future__ import annotations

import asyncio
import atexit
import concurrent.futures
import os
import sys
import threading
import time

# what was still running as a loop ended is given this long to end once cancelled
TASKS_SECONDS = 2.0
# threads that aren't daemons are given this long to end on their own (an idle worker does at once) before the
# process ends without them
THREADS_SECONDS = 1.0



def run(main, *, tasks_seconds: float = TASKS_SECONDS):
    """What the coroutine `main` returns, run on an event loop of its own as asyncio.run runs it, but the loop's default
    executor (asyncio.to_thread's workers) is let go of as the loop ends, not waited for: a worker still at work is
    left to `leave`. Tasks still running then are cancelled and given `tasks_seconds` to end."""
    loop = asyncio.new_event_loop()
    executor = concurrent.futures.ThreadPoolExecutor(thread_name_prefix="daprivatecoder-worker")
    loop.set_default_executor(executor)
    try:
        return loop.run_until_complete(main)
    finally:
        try:
            tasks = [t for t in asyncio.all_tasks(loop) if not t.done()]
            for task in tasks:
                task.cancel()
            if tasks:
                loop.run_until_complete(asyncio.wait(tasks, timeout=tasks_seconds))
            for task in tasks:
                if task.done() and not task.cancelled():
                    task.exception()            # seen: never "exception was never retrieved"
            loop.run_until_complete(asyncio.wait([loop.create_task(loop.shutdown_asyncgens())],
                                                 timeout=tasks_seconds))
        finally:
            executor.shutdown(wait=False, cancel_futures=True)
            loop.close()


def at_work() -> list[threading.Thread]:
    """The threads, but this one, that Python would wait for as it exits: those that aren't daemons, and every worker
    of a pool (concurrent.futures, asyncio.to_thread's), which it waits for daemon or not (its _python_exit). A pool's
    workers are daemons where the thread that made them was one: the window's server's are."""
    from concurrent.futures import thread as pools
    here, main = threading.current_thread(), threading.main_thread()
    workers = set(getattr(pools, "_threads_queues", {}) or {})
    return [t for t in threading.enumerate() if t.is_alive() and t is not here and t is not main
            and (not t.daemon or t in workers)]


def leave(code: int = 0, seconds: float | None = None) -> None:
    """End the process now if threads that aren't daemons are still at work after `seconds` (THREADS_SECONDS when not
    said), its exit handlers run and what it printed flushed first; return (nothing to wait for) otherwise."""
    deadline = time.monotonic() + (THREADS_SECONDS if seconds is None else seconds)
    for thread in at_work():
        thread.join(max(0.0, deadline - time.monotonic()))
    if not at_work():
        return
    _end(code)


def _exit_now(code: int) -> None:
    """The process's end: its exit handlers, what it printed flushed, and then os._exit, which waits for no thread."""
    try:
        atexit._run_exitfuncs()
    except Exception:  # noqa: BLE001 - ending all the same
        pass
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except Exception:  # noqa: BLE001 - closed or gone: nothing to flush
            pass
    os._exit(code)


# how the process ends (tests stand in for it: it would end the test run)
_end = _exit_now
