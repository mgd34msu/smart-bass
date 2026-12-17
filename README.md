# Smart Bass

Turn a Big Mouth Billy Bass into a voice for Codex. Ask a question in a terminal, or opt in to hearing replies from an ordinary Codex CLI session. Your computer generates speech locally with Piper and sends it over Bluetooth Low Energy with movement cues. The XIAO ESP32-C6 plays the reply through the fish’s speaker and moves its mouth and body in time with the words.

**[Try the playback preview](#try-it-now)** to hear a sample and see the motor timing without hardware. When you open the fish, use the [parts list and wiring guide](docs/hardware.md) and [wiring map](docs/wiring.svg).

The ESP32-C6 supports [Bluetooth LE only](https://docs.espressif.com/projects/esp-idf/en/stable/esp32c6/api-guides/ble/overview.html). The bridge connects directly to `Bass-C6`. It will not appear as a conventional Bluetooth speaker. No microphone, Wi-Fi connection on the fish, or separate speech API key is needed. The PC needs its usual connection and login for Codex.

## Try it now

Run from this directory on Linux. The setup uses a project-local Python environment, a local [Joe voice model](https://huggingface.co/rhasspy/piper-voices/blob/main/en/en_US/joe/medium/MODEL_CARD) and no global Python packages. It requires Python 3.11+ with venv. For Bluetooth, use a working BlueZ adapter.

```bash
./bass setup                        # once per checkout
./bass demo --preview               # local, no Codex or Bluetooth
xdg-open preview/index.html
./bass say "Testing the waters." --preview
./bass ask "Why do fish have a lateral line?" --preview
```

Each preview replaces `preview/index.html` and `preview/speech.wav`. Refresh the page after generating another one, or add `--out-dir ~/my-preview`. The page works offline. Press Play, then click or scrub through the waveform. It uses the decoded audio and the exact motor requests, before physical speaker gain and mechanical lag. Preview files contain the text and audio. Remove them if the reply is private.

## Build and pair

1. **Keep the fish unplugged for now.** Start with the bare XIAO and a USB-C data cable. The amplifier and driver are required for the actual speaker and motors. Read [the bench guide](docs/hardware.md) before connecting them.
2. Use the included XIAO ESP32-C6 firmware after `./bass setup`. Check its hashes, pick the correct serial port and flash. **Flashing replaces the board's existing sketch.** The helper uses [esptool](https://docs.espressif.com/projects/esptool/en/latest/esp32c6/esptool/basic-commands.html) with the offsets from the Arduino build. No Arduino installation is needed to flash this version.

   ```bash
   tools/board verify
   tools/board ports
   tools/board flash /dev/ttyACM0   # use your actual port
   tools/board monitor /dev/ttyACM0 # Ctrl+] exits this monitor
   ```

3. Keep the USB serial monitor open. In another terminal, run the following commands. Enter the fresh six-digit code printed by the XIAO in your computer's Bluetooth pairing dialog. In a terminal-only session see [pairing help](docs/hardware.md#pairing-help).

   ```bash
   ./bass scan
   ./bass pair                      # or ./bass pair AA:BB:CC:DD:EE:FF
   ./bass demo --still              # checks the data link even with no amplifier
   ```

4. Follow [the staged power-up tests](docs/hardware.md#first-power-up) for the speaker and each motor. After successful tests, try `./bass demo` and then `./bass ask "Tell me one fish joke."`

## Two ways to use Codex

### One question

```bash
./bass ask "Why don't lakes freeze solid?"
./bass ask "What is BLE?" --still --volume 8
printf '%s\n' "How deep is Lake Michigan?" | ./bass ask
```

The command sends a short spoken-answer instruction and your question to [`codex exec`](https://developers.openai.com/codex/noninteractive/). It uses a temporary working directory, read-only sandbox, ephemeral session, and `--ignore-user-config`. The installed CLI must support these flags. It uses your existing login, without project context or a previous conversation. Only the final message file goes to speech. The full answer prints in the terminal.

### Your normal Codex CLI, per session

```bash
./bass hook show                    # inspect the exact command
./bass hook install                 # one-time opt-in, updates $CODEX_HOME/hooks.json
./bass codex --preview              # launches the CLI, no Bluetooth
```

In Codex, review the new hook at startup or open `/hooks`. Select `Stop`, check the path ends in `/bass hook run`, and trust just that hook. Check that it is active. Then send a prompt. Leave the session open while the asynchronous hook runs. Reload the preview page after the reply. Once paired, use the following from this or another project.

```bash
./bass codex                         # normal Codex CLI, voice enabled
SMART_BASS=1 codex resume            # works from other directories after hook install
codex                                # ordinary launch stays quiet
./bass hook remove                   # remove just this project's hook
```

The [Stop hook](https://developers.openai.com/codex/hooks/) uses `last_assistant_message`. It does not search transcripts or send a second prompt. Regular sessions are opt-in through the launcher or the `SMART_BASS` environment variable. The hook skips inactive sessions, other event types and hook-triggered retries. Run the installer only if you want this integration. Review again after moving the directory or changing the hook. Existing hooks are preserved. If your organization manages hooks or you already use TOML hooks, review `./bass hook show` before registering anything.

**Privacy**

Anyone nearby can hear replies in an enabled session. The bridge filters code blocks and link destinations for readability. Private content can still be spoken aloud. Use ordinary `codex` for sensitive work. A busy fish skips a competing request instead of mixing two voices.

## Tuning

Edit [bass.toml](bass.toml) to save speaker volume, mouth lead, voice path or audio-only mode for both Codex workflows. Command flags override the file for one reply. Explicit motor tests work even when speech motion is disabled.

| Goal | Command or setting |
| --- | --- |
| Speak arbitrary text locally | `./bass say "Hello from the lake."` |
| Hear speech with no motion | `./bass demo --still` |
| Change the physical speaker level | `./bass demo --volume 5` · default 10, allowed 1–35 |
| Start the jaw earlier | `./bass demo --lead-ms 60` · default 40, range 0–120 in 20 ms steps |
| Compare another Piper voice | `./bass demo --voice /path/to/model.onnx --preview` · keep the matching .onnx.json beside it |
| Check one motor after wiring | `./bass test mouth` or `./bass test body` |
| Stop a foreground transfer | Ctrl-C. Use a physical motor power switch for an immediate cutoff. |

Speech is a short excerpt of up to about 360 characters. A clip longer than 45 seconds is rejected. The two motors must be independent and return when released. With three motors the separate tail stays disconnected. Mouth timing follows speech energy, with a brief lead to compensate for the mechanism. Body motion marks phrase starts and occasional strong beats. Physical timing, motor power, polarity and speaker limits still need bench calibration.

## Verification and extension

To modify the sketch, install the compiler with `tools/board setup` once. It uses the Seeed XIAO ESP32-C6 target, Arduino-ESP32 3.3.13 and NimBLE-Arduino 2.6.0. The helper can fetch Arduino CLI on Linux x86-64. Allow several GB for `.tools/`. Rebuild after changing firmware source. The flash helper checks the source and image hashes to catch stale binaries.

```bash
.venv/bin/python -m unittest discover -s tests -v   # requires a C++17 compiler
tools/board setup                                  # optional compiler toolchain
tools/board build                                  # regenerates firmware/bin
tools/board verify
```

[Protocol and timing notes](docs/protocol.md) explain the buffer, shutoffs, tests and where to add a microphone later. No board or fish was attached during development. The firmware was compiled for the target, and the bridge was exercised against the C++ receiver on Linux. Real BLE pairing, radio throughput, physical movement and sound still need verification on your hardware.
