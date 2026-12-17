# Smart Bass protocol v1

The audio clock on the XIAO is the single timeline. The computer synthesizes a short reply, resamples it to 16 kHz mono, pads both ends, and measures RMS energy every 20 ms. It picks strong syllable peaks at least 240 ms apart, advances each mouth opening by the configured lead and reserves at least 100 ms for the spring to return. It asks for longer body pulses at phrase starts and occasional loud accents. This approximates jaw motion from sound, without speech recognition or a microphone.

## BLE service

The computer is the BLE central. The board advertises as `Bass-C6`. The firmware requests bonding, authenticated pairing with a passkey displayed over USB, and link encryption. The sender remembers the selected address in `.bass-address`. The OS and board hold the Bluetooth keys. Only the compressed audio and cues cross this link, never the Codex prompt, transcript, or account credentials.

| Attribute | UUID | Access |
| --- | --- | --- |
| Service | `e377a001-8af6-4fb9-aa90-336bd40b0a39` | Advertised |
| Control and status | `e377a002-8af6-4fb9-aa90-336bd40b0a39` | Read and write with response |
| Audio | `e377a003-8af6-4fb9-aa90-336bd40b0a39` | Write without response |

Numbers are little-endian. Each clip starts at sequence number zero.

| Message | Byte layout |
| --- | --- |
| Stop / reset | One byte `0`. Discards partial and queued frames. |
| Start | `1, version:u8, total:u16, volume:u8, prefill:u8`. Total 1–2250 frames. Volume 0–35. Prefill 1–180. |
| Status read | `version:u8, state:u8, error:u8, received:u16, played:u16, capacity:u16, mtu:u16, pauses:u16` |
| Audio write | `sequence:u16, byte_offset:u8, frame_fragment`. Each fragment must continue the preceding one exactly. |
| Complete frame | 164 bytes. `motion:u8, initial_predictor:i16, initial_index:u8`, then 160 bytes of high-nibble-first IMA ADPCM. |

Motion bit 0 requests the mouth, bit 1 the body. Other bits must be zero. The index must be 0–88. Each frame decodes to exactly 320 samples. The predictor precedes the first sample. The board scales both copies of each sample by volume / 100 and sends 16-bit stereo over standard Philips I²S.

## Flow, errors and safety

1. Reset, read status and start. A whole packet fits an ATT MTU of 170 or more. Lower write limits use ordered fragments. The sender uses the smaller of the board's negotiated payload and [Bleak's write limit](https://bleak.readthedocs.io/en/latest/api/client.html). A full-size link carries about 8.35 kB/s of attribute data during continuous speech.
2. Send at most 16 frames and at most 32 writes between status reads. Wait for receipt before advancing. Never send more than `capacity` frames ahead of `played`. The device stores 180 frames (3.6 seconds). A typical transfer starts playing after 35 frames or the whole clip, whichever comes first. Fragmented transfers request a deeper buffer.
3. The audio task consumes one frame per 20 ms I²S write. On underrun it produces zeros, releases the motors and buffers again. The receiver reports completion only after a final silence block has drained queued sound. The sender stays connected until completion.
4. States in order from zero are idle, filling, playing, draining, done and failed. Errors from one through six are bad command, bad packet, overflow, input timeout, driver fault and audio failure. A stopped refill times out after 2.5 seconds. An interruption requests stop. The BLE disconnect callback also clears the queue.
5. The motor task samples requests and the driver fault line every 5 ms. A cue older than 65 ms cannot keep a motor on. A sustained high request is cut off at 180 ms for the jaw or 400 ms for the body and must go low before retriggering. Minimum rest times are 70 and 900 ms respectively. Allow for task scheduling delay. These software limits supplement the driver, current-limited supply and physical cutoff.

## Testing without the board

`tests/receiver.cpp` exposes the firmware's actual stream parser, pulse guards and decoder to Python. Tests drive them with a simulated I²S clock. They check both stereo channels sample for sample against the Python decoder, motion flags, small MTUs, full queues, stalls, missing packets, interrupts, malformed input and timer rollover. Other tests exercise Piper, HTML escaping, hook isolation and configuration changes. Run `.venv/bin/python -m unittest discover -s tests -v` after `./bass setup`.

The local Codex CLI was also exercised against a temporary localhost endpoint with a canned response. Both the one-shot output file and the interactive Stop hook produced spoken previews. These tests do not measure the actual radio, amplifier, driver, supply or fish.

## Adding a microphone later

For a microphone on the computer, pipe a speech-to-text program's transcript into `./bass ask`. For a microphone inside the fish, D4/GPIO22 and D5/GPIO23 are unassigned. One could carry digital microphone data and the other a push-to-talk signal. The [ESP32-C6 has one I²S controller](https://docs.espressif.com/projects/esp-idf/en/stable/esp32c6/api-reference/peripherals/i2s.html). A digital mic sharing BCLK and WS needs compatible slot widths and clocks, or separate capture and playback phases. Plan a return BLE characteristic, PC transcription and muting during playback to avoid self-triggering. None of that input path is required for this version.

## Build components

The firmware uses the [Arduino ESP32 core 3.3.13](https://github.com/espressif/arduino-esp32/tree/3.3.13), its bundled ESP-IDF libraries, and [NimBLE-Arduino 2.6.0](https://github.com/h2zero/NimBLE-Arduino/tree/2.6.0). See [firmware notices](../firmware/notices/) and the individual upstream sources. The setup and build commands in the README let you rebuild from the sketch and these dependencies. Host libraries and the Piper voice are downloaded separately by `./bass setup`.
