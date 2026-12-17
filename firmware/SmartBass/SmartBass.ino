// See README.md before powering a motor or attaching the original speaker.
#include <Arduino.h>
#include <NimBLEDevice.h>
#include <driver/i2s_std.h>
#include <esp_random.h>

#include "BassAudio.h"

#if !defined(ARDUINO_XIAO_ESP32C6)
#error Select the Seeed Studio XIAO_ESP32C6 board.
#endif

constexpr char SERVICE_ID[] = "e377a001-8af6-4fb9-aa90-336bd40b0a39";
constexpr char CONTROL_ID[] = "e377a002-8af6-4fb9-aa90-336bd40b0a39";
constexpr char AUDIO_ID[]   = "e377a003-8af6-4fb9-aa90-336bd40b0a39";

constexpr uint8_t MOUTH_PWM = D0, BODY_PWM = D1, SLEEP_N = D2, FAULT_N = D3;
// Start low. Calibrate with a current-limited supply and brief, isolated pulses.
constexpr uint8_t MOUTH_DUTY = 115, BODY_DUTY = 140;  // out of 255
constexpr uint8_t PAIR_RESET = 9;  // BOOT, active low

bass::Stream stream;
portMUX_TYPE lock = portMUX_INITIALIZER_UNLOCKED;
uint32_t cueTime = 0;
uint8_t requested = 0;
i2s_chan_handle_t tx;
NimBLECharacteristic *control;

class Connections : public NimBLEServerCallbacks {
  void onConnect(NimBLEServer *server, NimBLEConnInfo &peer) override {
    server->updateConnParams(peer.getConnHandle(), 9, 16, 0, 200);
    server->setDataLen(peer.getConnHandle(), 251);
  }

  void onMTUChange(uint16_t mtu, NimBLEConnInfo &) override {
    Serial.printf("BLE MTU: %u bytes\n", unsigned(mtu));
  }

  uint32_t onPassKeyDisplay() override {
    const uint32_t code = 100000 + esp_random() % 900000;
    Serial.printf("Enter this Bluetooth passkey on the computer: %06lu\n", (unsigned long)code);
    return code;
  }

  void onAuthenticationComplete(NimBLEConnInfo &peer) override {
    if (!peer.isEncrypted() || !peer.isAuthenticated()) {
      Serial.println("Bluetooth authentication failed.");
      NimBLEDevice::getServer()->disconnect(peer);
    } else {
      Serial.println("Bluetooth authenticated.");
    }
  }

  void onDisconnect(NimBLEServer *, NimBLEConnInfo &, int) override {
    portENTER_CRITICAL(&lock);
    stream.stop();
    requested = 0;
    portEXIT_CRITICAL(&lock);
  }
} connections;

class Requests : public NimBLECharacteristicCallbacks {
  void onRead(NimBLECharacteristic *c, NimBLEConnInfo &peer) override {
    uint8_t bytes[bass::kStatusBytes];
    const auto mtu = peer.getMTU();
    portENTER_CRITICAL(&lock);
    stream.status(bytes, mtu);
    portEXIT_CRITICAL(&lock);
    c->setValue(bytes, sizeof(bytes));
  }

  void onWrite(NimBLECharacteristic *c, NimBLEConnInfo &peer) override {
    if (!peer.isAuthenticated() || !peer.isEncrypted()) return;
    const auto data = c->getValue();
    const uint32_t now = millis();
    portENTER_CRITICAL(&lock);
    if (c == control) stream.command(data.data(), data.size(), now);
    else stream.packet(data.data(), data.size(), now);
    if (!stream.active()) requested = 0;
    portEXIT_CRITICAL(&lock);
  }
} requests;

void startBluetooth(bool forgetBonds) {
  if (!NimBLEDevice::init("Bass-C6")) abort();
  if (forgetBonds) {
    NimBLEDevice::deleteAllBonds();
    Serial.println("Forgot Bluetooth pairings.");
  }
  NimBLEDevice::setMTU(247);
  NimBLEDevice::setSecurityAuth(true, true, true);  // bond, MITM protection, secure connections
  NimBLEDevice::setSecurityIOCap(BLE_HS_IO_DISPLAY_ONLY);
  auto *server = NimBLEDevice::createServer();
  server->setCallbacks(&connections, false);
  server->advertiseOnDisconnect(true);
  auto *svc = server->createService(SERVICE_ID);
  const auto protectedWrites = NIMBLE_PROPERTY::WRITE_ENC | NIMBLE_PROPERTY::WRITE_AUTHEN;
  control = svc->createCharacteristic(
      CONTROL_ID, NIMBLE_PROPERTY::READ | NIMBLE_PROPERTY::READ_ENC | NIMBLE_PROPERTY::READ_AUTHEN |
                      NIMBLE_PROPERTY::WRITE | protectedWrites, bass::kStatusBytes);
  auto *audio = svc->createCharacteristic(
      AUDIO_ID, NIMBLE_PROPERTY::WRITE_NR | protectedWrites, bass::kPacketBytes);
  control->setCallbacks(&requests);
  audio->setCallbacks(&requests);
  auto *advert = NimBLEDevice::getAdvertising();
  if (!advert->addServiceUUID(SERVICE_ID) || !advert->setName("Bass-C6") || !advert->start()) {
    Serial.println("BLE advertising failed.");
    abort();
  }
}

// Separate from blocking I2S and BLE operations. No fresh cue for 65 ms -> off.
void runMotors(void *) {
  bass::PulseGuard mouth(180, 70), body(400, 900);
  uint8_t last = 0;
  for (;;) {
    const bool fault = digitalRead(FAULT_N) == LOW;
    portENTER_CRITICAL(&lock);
    const uint32_t now = millis();
    if (fault && stream.active() && requested) stream.fail(bass::Error::Driver);
    const uint8_t bits = !fault && stream.active() && now - cueTime < 65 ? requested : 0;
    portEXIT_CRITICAL(&lock);

    const bool open = mouth.drive(bits & bass::kMouth, now);
    const bool turn = body.drive(bits & bass::kBody, now);
    const uint8_t output = (open ? bass::kMouth : 0) | (turn ? bass::kBody : 0);
    if (output != last) {
      if (!output) digitalWrite(SLEEP_N, LOW);
      ledcWrite(MOUTH_PWM, open ? MOUTH_DUTY : 0);
      ledcWrite(BODY_PWM, turn ? BODY_DUTY : 0);
      if (output) digitalWrite(SLEEP_N, HIGH);
      last = output;
    }
    vTaskDelay(pdMS_TO_TICKS(5));
  }
}

void startAudio() {
  i2s_chan_config_t channel = I2S_CHANNEL_DEFAULT_CONFIG(I2S_NUM_0, I2S_ROLE_MASTER);
  channel.dma_desc_num = 3;
  channel.dma_frame_num = 80;  // 5 ms per descriptor
  channel.auto_clear = true;
  ESP_ERROR_CHECK(i2s_new_channel(&channel, &tx, nullptr));
  i2s_std_config_t config = {};
  config.clk_cfg = I2S_STD_CLK_DEFAULT_CONFIG(16000);
  config.slot_cfg = I2S_STD_PHILIPS_SLOT_DEFAULT_CONFIG(I2S_DATA_BIT_WIDTH_16BIT, I2S_SLOT_MODE_STEREO);
  config.gpio_cfg.mclk = I2S_GPIO_UNUSED;
  config.gpio_cfg.bclk = (gpio_num_t)D8;
  config.gpio_cfg.ws = (gpio_num_t)D9;
  config.gpio_cfg.dout = (gpio_num_t)D10;
  config.gpio_cfg.din = I2S_GPIO_UNUSED;
  ESP_ERROR_CHECK(i2s_channel_init_std_mode(tx, &config));
  ESP_ERROR_CHECK(i2s_channel_enable(tx));
}

void setup() {
  pinMode(SLEEP_N, OUTPUT);
  digitalWrite(SLEEP_N, LOW);
  pinMode(FAULT_N, INPUT_PULLUP);
  pinMode(PAIR_RESET, INPUT_PULLUP);
  pinMode(WIFI_ENABLE, OUTPUT);
  digitalWrite(WIFI_ENABLE, LOW);
  pinMode(WIFI_ANT_CONFIG, OUTPUT);
  digitalWrite(WIFI_ANT_CONFIG, LOW);  // onboard antenna
  Serial.begin(115200);
  if (!ledcAttach(MOUTH_PWM, 20000, 8) || !ledcAttach(BODY_PWM, 20000, 8)) abort();
  ledcWrite(MOUTH_PWM, 0);
  ledcWrite(BODY_PWM, 0);
  startAudio();

  // BOOT must be released at reset. Hold it during the following startup window.
  delay(1500);
  bool forget = digitalRead(PAIR_RESET) == LOW;
  if (forget) {
    delay(2000);
    forget = digitalRead(PAIR_RESET) == LOW;
  }
  if (xTaskCreate(runMotors, "motors", 3072, nullptr, 4, nullptr) != pdPASS) abort();
  startBluetooth(forget);
  Serial.println("Bass-C6 ready.");
}

void loop() {
  // Continuous stereo writes make the I2S clock the timeline, even during silence.
  bass::Block block;
  uint8_t volume = 0;
  int16_t pcm[2 * bass::kSamples] = {};
  portENTER_CRITICAL(&lock);
  cueTime = millis();
  const bool play = stream.next(cueTime, block, volume);
  requested = play ? block.motion() : 0;
  portEXIT_CRITICAL(&lock);
  if (play) bass::decodeStereo(block, volume, pcm);

  size_t written = 0;
  const esp_err_t result = i2s_channel_write(tx, pcm, sizeof(pcm), &written, 60);
  if (result != ESP_OK || written != sizeof(pcm)) {
    portENTER_CRITICAL(&lock);
    requested = 0;
    stream.fail(bass::Error::Audio);
    portEXIT_CRITICAL(&lock);
    delay(20);
  }
}
