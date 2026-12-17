"""Drive the Arduino C++ receiver directly, including real Python BLE packetization."""

import asyncio
import ctypes as ct
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from smartbass import link, speech

ROOT = Path(__file__).resolve().parents[1]


def setUpModule():
    global rx
    build = tempfile.TemporaryDirectory()
    unittest.addModuleCleanup(build.cleanup)
    lib = Path(build.name) / "bass.so"
    subprocess.run(
        [
            "c++",
            "-std=c++17",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-fPIC",
            "-shared",
            f"-I{ROOT / 'firmware/SmartBass'}",
            ROOT / "tests/receiver.cpp",
            "-o",
            lib,
        ],
        check=True,
    )
    rx = ct.CDLL(str(lib))
    for method in (rx.command, rx.packet):
        method.argtypes = [ct.c_char_p, ct.c_size_t, ct.c_uint32]
    rx.status.argtypes = [ct.c_void_p, ct.c_uint16]
    rx.nextBlock.argtypes = [ct.c_uint32, ct.c_void_p]
    rx.drive.argtypes = [ct.c_int, ct.c_uint32]


def status(mtu=247):
    result = ct.create_string_buffer(link.STATUS.size)
    rx.status(result, mtu)
    return result.raw


def begin(n, prefill=1, now=0, volume=15):
    start = struct.pack("<BBHBB", 1, 1, n, volume, prefill)
    rx.command(start, len(start), now)


def send(i, block=bytes(164), now=1):
    for p in link.packets(i, block, 244):
        rx.packet(p, len(p), now)


def tick(now):
    return rx.nextBlock(now, ct.create_string_buffer(1280))


class Fish:
    """Model BLE reads, writes, and a 20 ms I2S clock, with no radio attached."""

    def __init__(self, mtu, ms_per_write=1):
        self.mtu = mtu
        self.services = self
        self.is_connected = True
        self.ms = 0
        self.ms_per_write = ms_per_write
        self.cues = []
        self.samples = []
        self.queue_peak = 0
        self.drop = None
        self.cancel = None
        self.next_tick = 20

    def advance(self, ms):
        self.ms += ms
        while self.next_tick <= self.ms:
            pcm = np.empty((320, 2), np.int16)
            flags = rx.nextBlock(self.next_tick, pcm.ctypes.data)
            self.next_tick += 20
            if flags >= 0:
                self.cues.append(flags)
                self.samples.append(pcm)

    def get_characteristic(self, uuid):
        assert uuid == link.AUDIO
        return SimpleNamespace(uuid=uuid, max_write_without_response_size=self.mtu - 3)

    async def read_gatt_char(self, uuid):
        assert uuid == link.CONTROL
        self.advance(25)
        result = status(self.mtu)
        _, _, _, received, played, capacity, _, _ = link.STATUS.unpack(result)
        self.queue_peak = max(received - played, self.queue_peak)
        assert self.queue_peak <= capacity
        return result

    async def write_gatt_char(self, uuid, data, *, response):
        assert len(data) <= self.mtu - 3
        if uuid == link.CONTROL:
            assert response
            rx.command(data, len(data), self.ms)
        else:
            assert uuid.uuid == link.AUDIO and not response
            self.advance(self.ms_per_write)
            (seq,) = struct.unpack_from("<H", data)
            if seq == self.cancel:
                raise asyncio.CancelledError()
            if seq != self.drop:
                rx.packet(data, len(data), self.ms)

    async def sleep(self, seconds):
        self.advance(round(seconds * 1000))


class Transport(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        rx.reset()

    async def transfer(self, fish, blocks, volume=19):
        with patch.object(link.asyncio, "sleep", fish.sleep):
            return await link.transfer(fish, blocks, volume)

    async def test_real_firmware_roundtrip(self):
        # Full-scale noise exercises clamping and every index of the IMA table.
        rng = np.random.default_rng(4)
        for mtu in (23, 80, 169, 170, 185, 247):
            with self.subTest(mtu=mtu):
                source = rng.integers(-32768, 32768, size=(470, 320), dtype=np.int16)
                flags = rng.integers(0, 4, len(source), dtype=np.uint8)
                blocks = speech.encode(source, flags)
                fish = Fish(mtu)
                end = await self.transfer(fish, blocks)
                self.assertEqual(end.state, link.State.DONE)
                self.assertEqual(end.pauses, 0)
                self.assertEqual(fish.cues, list(flags))
                expected = np.trunc(speech.decode(blocks).astype(float) * 19 / 100).astype(np.int16)
                actual = np.stack(fish.samples)
                np.testing.assert_array_equal(actual[:, :, 0], expected)
                np.testing.assert_array_equal(actual[:, :, 1], expected)
                self.assertLessEqual(fish.queue_peak, 180)

    async def test_slow_link_rebuffers_without_skipping(self):
        fish = Fish(247, ms_per_write=34)
        blocks = speech.test_pulse("body") * 8
        result = await self.transfer(fish, blocks)
        self.assertGreater(result.pauses, 0)
        self.assertEqual(fish.cues, [b[0] for b in blocks])

    async def test_last_and_middle_packets_lost(self):
        for drop in [2, 29]:
            fish = Fish(247)
            fish.drop = drop
            with self.assertRaisesRegex(RuntimeError, "missing|stalled"):
                await self.transfer(fish, speech.test_pulse("mouth"))
            self.assertEqual(status()[1], link.State.IDLE)

    async def test_interrupt_stops_receiver(self):
        fish = Fish(247)
        fish.cancel = 14
        with self.assertRaises(asyncio.CancelledError):
            await self.transfer(fish, speech.test_pulse("mouth"))
        self.assertEqual(status()[1], link.State.IDLE)
        self.assertEqual(tick(1000), -1)

    async def test_short_clip_and_silent_motors(self):
        fish = Fish(247)
        await self.transfer(fish, speech.test_pulse("mouth"), volume=0)
        self.assertEqual(sum(fish.cues), 4)
        self.assertFalse(np.any(fish.samples))

    async def test_max_length_and_capacity(self):
        fish = Fish(247, ms_per_write=0)
        end = await self.transfer(fish, [bytes(164)] * speech.MAX_BLOCKS)
        self.assertEqual(end.played, speech.MAX_BLOCKS)
        self.assertGreaterEqual(fish.queue_peak, 170)
        self.assertLessEqual(fish.queue_peak, 180)


class Safety(unittest.TestCase):
    def setUp(self):
        rx.reset()

    def test_limits(self):
        for n, fill, vol in [(0, 1, 10), (2251, 1, 10), (4, 181, 10), (9, 0, 10), (5, 4, 36)]:
            begin(n, fill, volume=vol)
            self.assertEqual(status()[1:3], bytes([link.State.FAILED, 1]))
            rx.reset()
        begin(181)
        for i in range(181):
            send(i)
        self.assertEqual(status()[2], 3)
        self.assertEqual(tick(20), -1)

    def test_malformed_packets(self):
        for packet in (
            b"",
            b"\0\0\0",
            bytes(168),
            bytes([1, 0, 0, 0]),
            bytes([0, 0, 8, 0]),
            bytes([0, 0, 0, 4]) + bytes(163),
            bytes(6) + bytes([89]) + bytes(160),
        ):
            rx.reset()
            begin(2)
            rx.packet(packet, len(packet), 20)
            self.assertEqual(status()[1:3], bytes([link.State.FAILED, 2]))
            self.assertEqual(tick(20), -1)

    def test_disconnect_clears_partial_and_buffered(self):
        begin(4)
        send(0)
        rx.packet(b"\1\0\0\1", 4, 1)
        rx.reset()
        self.assertEqual(tick(20), -1)
        begin(1)
        send(0)
        self.assertEqual(tick(40), 0)
        for t in (60, 80):
            self.assertEqual(tick(t), -1)
        self.assertEqual(status()[1], link.State.DONE)

    def test_input_timeout_and_wrap(self):
        begin(5, prefill=3, now=0xFFFFFFF0)
        send(0, now=0xFFFFFFF1)
        self.assertEqual(tick(5), -1)
        self.assertEqual(status()[1], link.State.FILLING)
        self.assertEqual(tick(2500), -1)
        self.assertEqual(status()[2], 4)

    def test_wall_clock_on_time_rest_and_stuck_high(self):
        self.assertEqual(rx.drive(3, 0), 3)
        self.assertEqual(rx.drive(3, 179), 3)
        self.assertEqual(rx.drive(3, 180), 2)
        self.assertEqual(rx.drive(3, 399), 2)
        self.assertEqual(rx.drive(3, 400), 0)
        self.assertEqual(rx.drive(3, 1400), 0)
        self.assertEqual(rx.drive(0, 1401), 0)
        self.assertEqual(rx.drive(3, 1402), 3)
        self.assertEqual(rx.drive(0, 1420), 0)
        self.assertEqual(rx.drive(3, 1489), 0)
        self.assertEqual(rx.drive(3, 1490), 1)
        self.assertEqual(rx.drive(3, 2320), 2)
