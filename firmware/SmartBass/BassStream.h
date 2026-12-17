#pragma once

#include <stddef.h>
#include <stdint.h>
#include <string.h>

// Platform-independent receiver. The BLE and audio tasks serialize access.
namespace bass {
constexpr uint8_t kVersion = 1;
constexpr size_t kSamples = 320;  // 20 ms at 16 kHz
constexpr size_t kBlockBytes = 4 + kSamples / 2;
constexpr size_t kPacketBytes = 3 + kBlockBytes;
constexpr uint16_t kCapacity = 180;
constexpr uint16_t kMaxFrames = 2250;
constexpr uint8_t kMaxVolume = 35;
constexpr uint8_t kMouth = 1, kBody = 2;
constexpr size_t kStatusBytes = 13;

enum class State : uint8_t { Idle, Filling, Playing, Draining, Done, Failed };
enum class Error : uint8_t { None, Command, Packet, Overflow, Timeout, Driver, Audio };

inline uint16_t read16(const uint8_t *p) { return p[0] | (uint16_t(p[1]) << 8); }
inline void write16(uint8_t *p, uint16_t value) {
  p[0] = value & 255;
  p[1] = value >> 8;
}

struct Block {
  uint8_t bytes[kBlockBytes];
  uint8_t motion() const { return bytes[0]; }
  // Each block carries its own initial IMA predictor and step index.
  bool valid() const { return motion() <= (kMouth | kBody) && bytes[3] <= 88; }
};

class Stream {
 public:
  State state() const { return state_; }
  bool active() const {
    return state_ == State::Filling || state_ == State::Playing || state_ == State::Draining;
  }

  void stop() {
    state_ = State::Idle;
    error_ = Error::None;
    received_ = played_ = total_ = pauses_ = offset_ = 0;
  }

  void fail(Error why) {
    if (state_ != State::Failed) {
      state_ = State::Failed;
      error_ = why;
    }
  }

  void command(const uint8_t *p, size_t n, uint32_t now) {
    if (n == 1 && p[0] == 0) {
      stop();
      return;
    }
    if (active() || n != 6 || p[0] != 1 || p[1] != kVersion ||
        read16(p + 2) == 0 || read16(p + 2) > kMaxFrames ||
        p[4] > kMaxVolume || p[5] == 0 || p[5] > kCapacity) {
      fail(Error::Command);
      return;
    }
    stop();
    total_ = read16(p + 2);
    volume_ = p[4];
    prefill_ = p[5];
    lastData_ = now;
    state_ = State::Filling;
  }

  void packet(const uint8_t *p, size_t n, uint32_t now) {
    if ((state_ != State::Filling && state_ != State::Playing) ||
        n <= 3 || n > kPacketBytes || read16(p) != received_ ||
        received_ >= total_ || p[2] != offset_ || offset_ + n - 3 > kBlockBytes) {
      fail(Error::Packet);
      return;
    }
    if (received_ - played_ >= kCapacity) {
      fail(Error::Overflow);
      return;
    }
    Block &slot = ring_[received_ % kCapacity];
    memcpy(slot.bytes + offset_, p + 3, n - 3);
    offset_ += n - 3;
    if (offset_ == kBlockBytes) {
      if (!slot.valid()) {
        fail(Error::Packet);
        return;
      }
      offset_ = 0;
      ++received_;
      lastData_ = now;
    }
  }

  // Called exactly once per audio block. False means silence and both motors off.
  bool next(uint32_t now, Block &out, uint8_t &volume) {
    if (!active()) return false;
    if (state_ == State::Draining) {
      // Run a silent block through I2S before reporting completion to the sender.
      if (drained_) state_ = State::Done;
      drained_ = true;
      return false;
    }
    if (played_ == received_) {
      if (now - lastData_ >= 2500) fail(Error::Timeout);
      else if (state_ == State::Playing) {
        state_ = State::Filling;
        ++pauses_;
      }
      return false;
    }
    if (state_ == State::Filling && received_ < total_ && received_ - played_ < prefill_) {
      if (now - lastData_ >= 2500) fail(Error::Timeout);
      return false;
    }
    state_ = State::Playing;
    out = ring_[played_++ % kCapacity];
    volume = volume_;
    if (played_ == total_) {
      state_ = State::Draining;
      drained_ = false;
    }
    return true;
  }

  void status(uint8_t *p, uint16_t mtu) const {
    p[0] = kVersion;
    p[1] = static_cast<uint8_t>(state_);
    p[2] = static_cast<uint8_t>(error_);
    write16(p + 3, received_);
    write16(p + 5, played_);
    write16(p + 7, kCapacity);
    write16(p + 9, mtu);
    write16(p + 11, pauses_);
  }

 private:
  Block ring_[kCapacity];
  State state_ = State::Idle;
  Error error_ = Error::None;
  uint16_t total_ = 0, received_ = 0, played_ = 0, pauses_ = 0;
  uint8_t offset_ = 0, volume_ = 0, prefill_ = 0;
  uint32_t lastData_ = 0;
  bool drained_ = false;
};

// Independent, wall-clock pulse and rest limits, even for a bad sender.
// A continuously asserted request cannot retrigger until it goes low.
class PulseGuard {
 public:
  PulseGuard(uint16_t onLimit, uint16_t minRest)
      : onLimit_(onLimit), minRest_(minRest) {}

  bool drive(bool request, uint32_t now) {
    if (on_ && (!request || now - changed_ >= onLimit_)) {
      on_ = false;
      cooling_ = true;
      changed_ = now;
      waitForLow_ = request;
    }
    if (!request) waitForLow_ = false;
    if (cooling_ && now - changed_ >= minRest_) cooling_ = false;
    if (request && !on_ && !cooling_ && !waitForLow_) {
      on_ = true;
      changed_ = now;
    }
    return on_;
  }

 private:
  const uint16_t onLimit_, minRest_;
  uint32_t changed_ = 0;
  bool on_ = false, cooling_ = false, waitForLow_ = false;
};
}  // namespace bass
