"""Build deterministic, synthetic Practice exports. No game assets or driver data."""
from dataclasses import replace
import hashlib
import json
import math
from pathlib import Path
import struct
from tempfile import TemporaryDirectory

from ac_memory import Sample
from direct_capture import Capture, TRACK_ID
from direct_exports import encode

UTC = 1_798_243_200_000_000_000


def install_fixture(tracks):
    folder = tracks / TRACK_ID
    ai = folder / 'ai/fast_lane.ai'
    ai.parent.mkdir(parents=True)
    model = folder / 'example.kn5'
    model.write_bytes(b'Synthetic timing fixture')
    ai.write_bytes(struct.pack('<4i', 7, 117, 0, 0) + b''.join(
        struct.pack('<5f', x, 0, 0, 0, 0) for x in range(-10, 1151, 10)))
    path = folder / 'telemetry/course_profile.json'
    path.parent.mkdir()
    profile = {
        'schema_version': 1, 'track_id': TRACK_ID, 'layout_id': '',
        'track_release_version': '0.1', 'course_version': '1',
        'start_gate_xz': [[0, -5], [0, 5]], 'finish_gate_xz': [[1137.918, -5], [1137.918, 5]],
        'gate_source': 'synthetic', 'reported_length_m': 1137.918,
        'distance_basis': 'synthetic straight', 'ai_path': 'ai/fast_lane.ai',
        'timing_file_sha256': {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                               for p in (ai, model)}
    }
    path.write_text(json.dumps(profile), encoding='utf-8')
    return path


def frames(michigan=False):
    count = 160 if michigan else 320
    step_ms = 400
    for i in range(-1, count + 1):
        fraction = (i + .25) / count if michigan else (i / count) % 1
        angle = 2 * math.pi * fraction
        if michigan:
            x, z = 1137.918 * fraction, 0
        else:
            x, z = 700 * math.cos(angle), 700 * math.sin(angle)
        laps = int(i == count and not michigan)
        clock = max(0, i) * step_ms if michigan else i % count * step_ms
        tick = (i + 2) * step_ms * 1_000_000
        yield Sample('simulated', 'fixture', 'example_ev', TRACK_ID if michigan else 'imola', '',
                     i + 2, 2, 0, laps, clock, count * step_ms * laps, 0, fraction, x, 0, z,
                     3 * (i + 2), round(max(0, math.cos(angle)), 4),
                     round(max(0, -math.cos(angle)), 4), 64 if michigan else 123.7, UTC + tick, tick)


def replay(capture, samples):
    return [drive for sample in samples if (drive := capture.observe(sample))]


def generate(output):
    output.mkdir(exist_ok=True)
    with TemporaryDirectory() as directory:
        tracks = Path(directory)
        install_fixture(tracks)
        for number, name in enumerate(('imola', 'michigan18'), 1):
            drive, = replay(Capture(tracks), frames(number == 2))
            drive = replace(drive, session_id=str(number) * 32)
            stem = 'synthetic-' + name
            meta, data = encode(drive, stem, UTC + drive.finish_ns, synthetic=True)
            (output / (stem + '.csv')).write_bytes(data)
            (output / (stem + '.json')).write_bytes((json.dumps(meta, indent=2) + '\n').encode())


if __name__ == '__main__':
    generate(Path(__file__).parent / 'examples')
