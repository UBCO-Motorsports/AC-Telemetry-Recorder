"""Standalone Windows pilot. stdin is owned solely by the parent Recorder window."""
import base64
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


def record(home, game, destination, stop, reader=None, notify=report, *, context=None, force=None):
    reader = reader or SharedMemory()
    outbox = Outbox(home, destination)
    writer = Writer(outbox, notify)
    capture = Capture(game / 'content' / 'tracks', on_incomplete=writer.recover, context=context)
    live = Live(home)
    previous_status = None
    last_advance = time.monotonic()
    try:
        while not stop.is_set():
            now = time.monotonic()
            frame = None
            period = 1 / 60
            try:
                frame = reader.sample()
                previous = capture.previous
                previous_session = capture.session_id
                drive = capture.observe(frame)
                if capture.session_id and capture.session_id != previous_session:
                    notify('info', ('Gate timing - ' + capture.route.label if capture.route
                                    else 'Native AC timing - ' + frame.track))
                if drive:
                    writer.submit(drive)
                if capture.previous is not previous:
                    last_advance = now
            except UnstableFrame:
                capture.health = 'Dropped samples'
                frame = capture.previous
            except (OSError, ValueError, KeyError, TypeError, OverflowError, struct.error) as error:
                capture.reset('Check AC or the installed profile: ' + str(error), 'Could not read telemetry.')
                capture.health = 'Check AC or gate profile'
                period = .5
                frame = None
            if capture.previous and now - last_advance > .75:
                capture.reset('Waiting for advancing telemetry', 'Telemetry stopped updating.')
                capture.health = 'Dropped samples'
                frame = None
            if capture.status != previous_status:
                notify('status', capture.status)
                previous_status = capture.status
            state = ('recording' if capture.rows else 'ready' if capture.status.startswith('Ready')
                     else 'waiting' if frame else 'disconnected')
            sample = capture.previous
            live.update(state, capture.session_id, asdict(sample) if sample else None,
                        last_lap_s=capture.last_lap, best_lap_s=capture.best_lap,
                        live_delta_s=capture.delta, health=capture.health)
            stop.wait(max(0, period - (time.monotonic() - now)))
    finally:
        capture.interrupt('Recording stopped before the finish.')
        live.close()
        while not writer.close():
            # The window owns the decision. It keeps the pipe open while waiting.
            if force is None or force.is_set():
                writer.force_exit()
                break
    return not writer.stop.is_set()


def main():
    game, destination, *args = sys.argv[1:]
    context = json.loads(base64.b64decode(args[0])) if args else None
    stop, force = Event(), Event()

    def wait_for_stop():
        try:
            # Use an unbuffered read so a pending choice cannot lock stdin at interpreter exit.
            if os.read(sys.stdin.fileno(), 1):
                stop.set()
                os.read(sys.stdin.fileno(), 1)
        finally:
            stop.set()
            force.set()

    Thread(target=wait_for_stop, daemon=True).start()
    if not record(Path(os.environ['MICHIGAN_APP_DIR']), Path(game), Path(destination), stop,
                  context=context, force=force):
        sys.exit(2)


if __name__ == '__main__':
    main()
