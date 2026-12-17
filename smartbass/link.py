"""Paired BLE central and credit-limited sender for the SmartBass sketch."""

import asyncio
import contextlib
import math
import struct
from dataclasses import dataclass
from enum import IntEnum
from pathlib import Path

from bleak import BleakClient, BleakScanner

from .speech import BLOCK_BYTES, MAX_BLOCKS

SERVICE = "e377a001-8af6-4fb9-aa90-336bd40b0a39"
CONTROL = "e377a002-8af6-4fb9-aa90-336bd40b0a39"
AUDIO = "e377a003-8af6-4fb9-aa90-336bd40b0a39"
PAIR_FILE = Path(__file__).resolve().parents[1] / ".bass-address"
VERSION = 1
MAX_VOLUME = 35
STATUS = struct.Struct("<BBBHHHHH")
ERRORS = {
    1: "invalid start command",
    2: "missing, out-of-order or malformed audio",
    3: "receiver queue full",
    4: "audio transfer stalled",
    5: "motor driver fault. Disconnect motor power and check wiring and current",
    6: "I2S write failed",
}


class State(IntEnum):
    IDLE, FILLING, PLAYING, DRAINING, DONE, FAILED = range(6)


@dataclass(frozen=True)
class Status:
    state: State
    received: int
    played: int
    capacity: int
    mtu: int
    pauses: int

    @classmethod
    async def read(cls, client: BleakClient) -> "Status":
        data = await client.read_gatt_char(CONTROL)
        if len(data) != STATUS.size or data[0] != VERSION:
            raise RuntimeError("Smart Bass protocol mismatch. Check the firmware version.")
        _, state, error, received, played, capacity, mtu, pauses = STATUS.unpack(data)
        if state == State.FAILED or error:
            raise RuntimeError(f"Bass stopped: {ERRORS.get(error, 'unknown error')}.")
        if not (played <= received <= played + capacity and capacity and mtu >= 23):
            raise RuntimeError("Invalid counters or MTU from the bass.")
        return cls(State(state), received, played, capacity, mtu, pauses)


async def scan() -> list:
    results = await BleakScanner.discover(timeout=4, return_adv=True, service_uuids=[SERVICE])
    return [d for d, adv in results.values() if SERVICE in adv.service_uuids]


async def find(address: str):
    device = await BleakScanner.find_device_by_filter(
        lambda d, adv: d.address.casefold() == address.casefold() and SERVICE in adv.service_uuids,
        service_uuids=[SERVICE],
        timeout=6,
    )
    if not device:
        raise RuntimeError("Paired bass not found. Check power and run ./bass scan.")
    return device


async def pair(address: str | None) -> str:
    if address:
        device = await find(address)
    else:
        devices = await scan()
        if not devices:
            raise RuntimeError("No bass found. Check power, firmware and Bluetooth.")
        if len(devices) != 1:
            raise RuntimeError("Multiple fish found. Use ./bass scan and ./bass pair ADDRESS.")
        device = devices[0]
    print(f"Pairing {device.address}. Enter the USB serial passkey when prompted.", flush=True)
    async with BleakClient(device, pair=True, timeout=60) as client:
        await Status.read(client)
        paired = client.address
    PAIR_FILE.write_text(paired + "\n")
    return paired


def saved_address() -> str:
    address = PAIR_FILE.read_text().strip() if PAIR_FILE.is_file() else ""
    if not address:
        raise RuntimeError("No bass paired. Run ./bass pair, or use --preview without hardware.")
    return address


def packets(index: int, block: bytes, max_write: int):
    """Fit either one full block or offset-labelled fragments in the ATT payload."""
    if len(block) != BLOCK_BYTES or max_write < 20:
        raise ValueError("Invalid block size or Bluetooth write limit.")
    chunk = max_write - 3
    for offset in range(0, len(block), chunk):
        yield struct.pack("<HB", index, offset) + block[offset : offset + chunk]


async def transfer(client: BleakClient, blocks: list[bytes], volume: int) -> Status:
    if not 1 <= len(blocks) <= MAX_BLOCKS or not 0 <= volume <= MAX_VOLUME:
        raise ValueError("Invalid clip length or volume.")
    audio = client.services.get_characteristic(AUDIO)
    if audio is None:
        raise RuntimeError("No Smart Bass audio characteristic. Check the firmware.")
    # A previous interrupted transfer can leave a latched error. Clear it first.
    await client.write_gatt_char(CONTROL, b"\0", response=True)
    initial = await Status.read(client)
    max_write = min(initial.mtu - 3, audio.max_write_without_response_size)
    if max_write < 20:
        raise RuntimeError("Bluetooth stack reports an unusable write size.")
    # Bound both the number of blocks on the board and writes queued in BlueZ.
    fragments = math.ceil(BLOCK_BYTES / (max_write - 3))
    burst = min(16, 32 // fragments)
    prefill = min(initial.capacity, 35 if fragments == 1 else 150)
    start = struct.pack("<BBHBB", 1, VERSION, len(blocks), volume, prefill)
    try:
        await client.write_gatt_char(CONTROL, start, response=True)
        sent = 0
        while True:
            # A fresh read fences each burst. Do not reuse a slot before playback.
            status = await Status.read(client)
            if status.state == State.IDLE or status.received > sent:
                raise RuntimeError("Bass reset during playback.")
            if status.state == State.DONE:
                if status.played != len(blocks):
                    raise RuntimeError("Bass reported incomplete playback.")
                return status
            if status.received < sent:
                # A read may overtake write-without-response packets on some hosts.
                await asyncio.sleep(0.02)
                continue
            free = status.capacity - (sent - status.played)
            remaining = len(blocks) - sent
            if not remaining or free < min(10, burst, remaining, status.capacity):
                await asyncio.sleep(0.08)
                continue
            for _ in range(min(burst, free, remaining)):
                for packet in packets(sent, blocks[sent], max_write):
                    await client.write_gatt_char(audio, packet, response=False)
                sent += 1
    except BaseException:
        # Best effort for Ctrl-C as well. The receiver also stops on disconnect.
        with contextlib.suppress(Exception):
            await asyncio.wait_for(client.write_gatt_char(CONTROL, b"\0", response=True), 1)
        raise


async def play(blocks: list[bytes], volume: int) -> Status:
    device = await find(saved_address())
    try:
        async with BleakClient(device, timeout=12) as client:
            async with asyncio.timeout(12 + len(blocks) * 0.08):
                return await transfer(client, blocks, volume)
    except TimeoutError as exc:
        raise RuntimeError("Bluetooth timed out. Check power, signal and pairing.") from exc
