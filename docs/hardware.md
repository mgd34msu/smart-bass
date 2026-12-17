# Bench guide

**Remove the batteries and unplug the toy, USB cable and external supplies before opening the case or changing wiring.** Leave the original controller unpowered. This build bypasses its songs, motion sensor and pushbutton. Keep the original connectors and board so you can reverse the modification. Keep fingers clear of the gears and give yourself a physical motor power switch.

## Check the fish before ordering parts

1. Photograph the inside and label connectors. Trace wires to each load. Wire colors and motor positions vary. A [two-motor build](https://github.com/morganwilliscloud/billai-bass/blob/main/README.md) and a [three-motor build](https://www.hackster.io/ben-eagan/big-mouth-billy-bass-alexa-820481) illustrate the difference.
2. Find the two speaker leads. Read its nominal impedance and wattage from the magnet or part documentation. The selected amp needs a moving-coil speaker rated **4 Ω or higher**. A multimeter can check continuity with the driver disconnected, but DC resistance does not establish the nominal impedance or power rating. If unknown, use a known compatible test speaker until you identify the original.
3. Find the mouth motor and head-turn motor. This build expects two independent, two-wire brushed DC motors with mechanical return when power is released. On a two-motor model one polarity of the body motor may move the tail. Use the direction that raises the head. On a three-motor model use the mouth and head only. Insulate the tail leads separately. If a mechanism requires powered reversal, limit switches, or shares a motor lead, pause here and adapt the driver circuit and code to that mechanism.
4. Verify each motor's allowed voltage and current from its markings, part data or the original circuit's drive conditions. **The battery compartment voltage alone does not identify a motor rating.** Both channels on this breakout share one motor rail. Only use a voltage acceptable to both motors. If no common setting works or either motor needs more current than this board can safely supply, use separately rated drivers. Do not bypass the current limit or deliberately hold a motor stalled.

## Parts

| Qty | Part | Selection notes |
| --- | --- | --- |
| 1 | Seeed Studio XIAO ESP32-C6 and USB-C data cable | Use USB for power, flashing and reading the pairing code. |
| 1 | [Adafruit MAX98357A mono I²S amplifier, #3006](https://www.adafruit.com/product/3006) | Use the A variant for standard I²S. Reuse the fish's verified speaker. |
| 1 | [Adafruit DRV8833 dual motor driver, #3297](https://www.adafruit.com/product/3297) | Exposes SLP and FLT. Factory sense resistors set about 1 A per channel. A particular motor may require a lower limit. |
| 1 | Regulated 5 V supply for the amp | Allow at least 1 A. Use a certified low-voltage supply. |
| 1 | Adjustable, current-limited DC motor supply and switch | Begin with a bench supply within both motor ratings and the driver's 2.7–10.8 V range. Account for simultaneous starts. |
| 2 + 1 | 10 kΩ resistors and one 100 kΩ resistor | Driver sleep, fault pull-up and low amplifier gain. |
| 2 + 1 | 100 nF non-polar ceramic capacitors and one 470 µF electrolytic | Motor suppression and a starting value for bulk capacitance. Use a voltage rating with margin, for example 25 V on the motor supply. |
| — | Insulated wire, suitable connectors, heat shrink, mounting hardware, multimeter | Keep loose wires away from linkages. Use connections rated for the motor current. |

A single separate 5 V supply for both breakouts can work **only if** both motors are verified for that rail and the supply and wiring are sized for the combined peak draw. Use separate branches from the supply and check for audio noise and voltage dips. Keep the XIAO on USB. Do not inject an external positive rail into the XIAO's 5V, 3V3 or battery pins in this setup.

## Connect by label

![Functional wiring for the XIAO, I²S amplifier and DRV8833](wiring.svg)

Use the [XIAO ESP32-C6 pin table](https://wiki.seeedstudio.com/xiao_esp32c6_getting_started/) for physical placement. The drawing is a connection map. A board labeled only with GPIO numbers uses the middle column below.

| XIAO pad | GPIO | Destination |
| --- | ---: | --- |
| D8 | 19 | Amp BCLK |
| D9 | 20 | Amp LRC / WS |
| D10 | 18 | Amp DIN |
| D0 | 0 | DRV8833 AIN1, mouth PWM |
| D1 | 1 | DRV8833 BIN1, head/body PWM |
| D2 | 2 | DRV8833 SLP / nSLEEP, plus 10 kΩ to GND |
| D3 | 21 | DRV8833 FLT / nFAULT, plus 10 kΩ to XIAO 3V3 |
| GND | — | Common power ground for both breakouts and both external supply negatives |

- **Amplifier.** VIN to regulated 5 V. Connect GAIN to VIN through 100 kΩ for 3 dB gain. Leave SD open on the specified breakout, which has its own bias. The sketch duplicates mono into both channels. Disconnect both original speaker leads from the factory board. Run them to SPK+ and SPK− only. **Neither speaker terminal goes to ground.** Both are driven. See the [amplifier pinout](https://learn.adafruit.com/adafruit-max98357-i2s-class-d-mono-amp/pinouts).
- **Driver.** Use the protected VMotor + terminal for the current-limited motor supply. Wire AIN2 and BIN2 to GND for one-direction drive with coast on release. Put both mouth wires on OUT A and both head/body wires on OUT B. Isolate all four leads from the factory board and from ground. Pull FLT up only to 3.3 V. Check other breakout designs for hard-wired SLP pull-ups before substituting them. See the [driver pinout](https://learn.adafruit.com/adafruit-drv8833-dc-stepper-motor-driver-breakout-board/pinouts) and [TI control table and power guidance](https://www.ti.com/lit/ds/symlink/drv8833.pdf).
- **Noise control.** Keep motor return current out of the XIAO and speaker wiring. Bring the supply negatives and logic grounds together at a shared ground point. Place the 470 µF capacitor near the driver across motor supply + and GND, with its negative stripe toward GND. If missing, place one 100 nF ceramic directly across each motor's terminals. Twist each motor pair and route it away from I²S and the antenna. See [Pololu's motor noise guide](https://www.pololu.com/docs/0J15/9).

## First power-up

Disconnect power each time you change a connection. Start with the motor supply switched off.

| Stage | Command | Expected result |
| --- | --- | --- |
| Bare XIAO | [Flash and pair](../README.md#build-and-pair), then `./bass demo --still` | Playback completes with no sound or motion on the bare board. |
| Speaker only | `./bass demo --still --volume 3` | A quiet voice. Increase gradually within the speaker's rating. The software volume cap is not a wattage guarantee. |
| Only the mouth motor attached | `./bass test mouth` | One 80 ms pulse. The mouth opens and returns freely. |
| Only the body motor attached | `./bass test body` | One 140 ms pulse. The head starts to turn, then releases. |
| Both verified | `./bass say "Hello. Testing the waters." --volume 5` | The jaw follows syllables. The body moves less often. |
| Conversation | `./bass ask "What makes a fish buoyant?"` | A short spoken answer. |

Start at the low end of the verified motor range with a conservative current limit. Check supply current and movement on each brief pulse. If the tail moves instead of the head, or the jaw pulls shut, power down and swap just that motor's two output wires. If a motor buzzes without moving, heats up or fails to return, cut motor power and inspect polarity, gears, springs, drive voltage and current. Do not keep repeating pulses against a stop.

The [sketch](../firmware/SmartBass/SmartBass.ino) starts at 115/255 mouth and 140/255 body PWM duty. Tune one at a time in small steps, rebuild with `tools/board build`, reflash and retest if necessary. PWM duty controls drive, not the peak supply voltage. For a sluggish jaw, try `--lead-ms 60` or `80`. For a jaw that leads too much, use `20` or `0`. Compare a slow-motion phone recording with the [local timing preview](../README.md#try-it-now) if useful.

## Pairing help

- **No serial port.** Use a data cable and check device permissions. If the sketch will not boot, [Seeed's bootloader procedure](https://wiki.seeedstudio.com/xiao_esp32c6_getting_started/) is to hold BOOT while connecting USB, then release it and reflash. Close the serial monitor before flashing.
- **No passkey dialog.** Leave the XIAO serial monitor running. In an interactive `bluetoothctl` session, select `agent KeyboardDisplay`, then `default-agent`. If it already registered an agent, run `agent off` first. Leave that terminal open for code entry and run `./bass pair` from another terminal. For an existing OS pairing, rerun `./bass pair` to save the address here. See the [BlueZ commands](https://man.archlinux.org/man/bluetoothctl.1.en).
- **Stale pairing.** With motor power off, remove only this device with `bluetoothctl remove ADDRESS`. Reset the XIAO with BOOT released, then press BOOT within the first second after reset and hold it for four seconds. That clears all Bluetooth bonds on the XIAO. Holding BOOT during reset instead enters the [serial bootloader](https://docs.espressif.com/projects/esptool/en/latest/esp32c6/advanced-topics/boot-mode-selection.html). Pair again.
- **Stutter or disconnections.** Check the reported rebuffer count. Move closer, make sure the antenna has clearance, and compare `--still` against motor operation. Check power rails and grounding if the link drops during movement. Only one central should connect at a time.
