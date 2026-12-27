"""Standalone Windows pilot. stdin is owned solely by the parent Recorder window."""
from dataclasses import asdict
import json
import os
from pathlib import Path
import struct
import sys
from threading import Event, Thread
import time

from ac_memory import SharedMemory, UnstableFrame
from direct_capture import Capture
from direct_exports import Live, Outbox, Writer


def report(kind, text):
    try:
        print(json.dumps({'event': kind, 'text': text}), flush=True)
    except (BrokenPipeError, OSError):
        pass  # A closing window cannot cancel completed exports.


def record(home, game, destination, correction, stop, reader=None, notify=report):
    reader = reader or SharedMemory()
    capture = Capture(game / 'content' / 'tracks', correction)
    outbox = Outbox(home, destination)
    writer = Writer(outbox, notify)
    live = Live(home)
    previous_status = None
    next_live = 0
    last_advance = time.monotonic()
    try:
        while not stop.is_set():
            now = time.monotonic()
            frame = None
            prior_rows = capture.rows
            drive = None
            try:
                frame = reader.sample()
                previous = capture.previous
                drive = capture.observe(frame)
                if drive:
                    writer.queue.put(drive)
                if capture.previous is not previous:
                    last_advance = now
            except UnstableFrame:
                frame = capture.previous
            except (OSError, ValueError, KeyError, TypeError, OverflowError, struct.error) as error:
                capture.reset('Check AC or the installed profile: ' + str(error))
                frame = None
                stop.wait(.5)
            if capture.previous and now - last_advance > .75:
                capture.reset('Waiting for advancing telemetry')
            if prior_rows is not capture.rows and drive is None:
                writer.recover(prior_rows)
            if capture.status != previous_status:
                notify('status', capture.status)
                previous_status = capture.status
            if now >= next_live:
                state = ('recording' if capture.rows else 'ready' if capture.status.startswith('Ready')
                         else 'waiting' if frame else 'disconnected')
                live.update(state, capture.session_id, asdict(frame) if frame else None)
                next_live = now + .1
            stop.wait(max(0, 1 / 60 - (time.monotonic() - now)))
    finally:
        writer.recover(capture.rows)
        live.close()
        writer.close()


def main():
    game, destination, correction = sys.argv[1:]
    stop = Event()

    def wait_for_stop():
        try:
            sys.stdin.readline()
        finally:
            stop.set()

    Thread(target=wait_for_stop, daemon=True).start()
    record(Path(os.environ['MICHIGAN_APP_DIR']), Path(game), Path(destination),
           correction == 'correct', stop)


if __name__ == '__main__':
    main()
