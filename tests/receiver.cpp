// Desktop shim around the actual firmware receiver and decoder, driven by Python.
#include "BassAudio.h"

using namespace bass;

static Stream receiver;
static PulseGuard mouth(180, 70), body(400, 900);

extern "C" {
void reset() { receiver.stop(); }

void command(const uint8_t *bytes, size_t n, uint32_t ms) {
  receiver.command(bytes, n, ms);
}

void packet(const uint8_t *bytes, size_t n, uint32_t ms) {
  receiver.packet(bytes, n, ms);
}

void status(uint8_t *bytes, uint16_t mtu) { receiver.status(bytes, mtu); }

int nextBlock(uint32_t ms, int16_t *pcm) {
  Block block;
  uint8_t volume;
  if (!receiver.next(ms, block, volume)) return -1;
  decodeStereo(block, volume, pcm);
  return block.motion();
}

int drive(int flags, uint32_t ms) {
  return (mouth.drive(flags & kMouth, ms) ? kMouth : 0) |
         (body.drive(flags & kBody, ms) ? kBody : 0);
}
}
