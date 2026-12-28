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


def record(home, game, destination, stop, reader=None, notify=report):
    reader = reader or SharedMemory()
    outbox = Outbox(home, destination)
    writer = Writer(outbox, notify)
    capture = Capture(game / 'content' / 'tracks', on_incomplete=writer.recover)
    live = Live(home)
    previous_status = None
    next_live = 0
    last_advance = time.monotonic()
    try:
        while not stop.is_set():
            now = time.monotonic()
            frame = None
            drive = None
            try:
                frame = reader.sample()
                previous = capture.previous
                previous_session = capture.session_id
                drive = capture.observe(frame)
                if capture.session_id and capture.session_id != previous_session:
                    notify('info', ('Gate timing - ' + capture.route.label if capture.route
                                    else 'Native AC timing - ' + frame.track))
                if drive:
                    writer.queue.put(drive)
                if capture.previous is not previous:
                    last_advance = now
            except UnstableFrame:
                frame = capture.previous
            except (OSError, ValueError, KeyError, TypeError, OverflowError, struct.error) as error:
                capture.reset('Check AC or the installed profile: ' + str(error), 'Could not read telemetry.')
                frame = None
                stop.wait(.5)
            if capture.previous and now - last_advance > .75:
                capture.reset('Waiting for advancing telemetry', 'Telemetry stopped updating.')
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
        capture.interrupt('Recording stopped before the finish.')
        live.close()
        writer.close()


def main():
    game, destination = sys.argv[1:]
    stop = Event()

    def wait_for_stop():
        try:
            sys.stdin.readline()
        finally:
            stop.set()

    Thread(target=wait_for_stop, daemon=True).start()
    record(Path(os.environ['MICHIGAN_APP_DIR']), Path(game), Path(destination), stop)


if __name__ == '__main__':
    main()
