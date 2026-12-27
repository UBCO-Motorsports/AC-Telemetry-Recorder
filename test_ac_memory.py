import mmap
import os
import struct
import unittest
import uuid
from contextlib import ExitStack
from unittest.mock import patch

import ac_memory


def pages():
    static, graphics, physics = bytearray(684), bytearray(296), bytearray(800)
    for offset, text in [(0, '1.7'), (30, '1.16.4'), (68, 'test_car'), (134, 'test_track'), (524, 'gp')]:
        raw = text.encode('utf-16-le')
        static[offset:offset + len(raw)] = raw
    struct.pack_into('<iii', graphics, 0, 15, 2, 0)
    for offset, value in [(132, 1), (140, 1300), (144, 52000), (160, 0)]:
        struct.pack_into('<i', graphics, offset, value)
    struct.pack_into('<4f', graphics, 248, .25, 8, 9, 10)
    struct.pack_into('<iff', physics, 0, 35, .75, .125)
    struct.pack_into('<f', physics, 28, 99.5)
    return static, graphics, physics


class PageTests(unittest.TestCase):
    def test_bad_physics(self):
        s, g, p = pages()
        struct.pack_into('<f', p, 28, float('nan'))
        with self.assertRaises(ValueError):
            ac_memory.decode(s, g, p, 0, 0)

    @unittest.skipUnless(os.name == 'nt', 'Windows named file mappings')
    def test_windows_pages_disappear_and_reconnect(self):
        names = ['test_' + uuid.uuid4().hex for _ in range(3)]
        reader = ac_memory.SharedMemory()
        with patch.object(ac_memory, 'MAP_NAMES', names):
            self.assertIsNone(reader.sample())
            for _ in range(2):
                with ExitStack() as stack:
                    for name, page in zip(names, pages()):
                        mapping = stack.enter_context(mmap.mmap(-1, len(page), tagname=name))
                        mapping[:] = page
                    self.assertEqual(reader.frame(), ('test_track', 'gp', 2, 0, 15, 35))
                    row = reader.sample()
                    self.assertEqual(row.identity, ('test_track', 'gp', 'test_car', 0, '1.16.4', '1.7'))
                    self.assertEqual((row.laps, row.current_ms, row.last_ms, row.in_pit), (1, 1300, 52000, 0))
                    self.assertEqual((row.speed, row.gas, row.brake), (99.5, .75, .125))
                    self.assertEqual((row.spline, row.x, row.y, row.z), (.25, 8, 9, 10))
                self.assertIsNone(reader.sample())
