/*
 * ============================================================================
 * SMART AGRICULTURE: AUTOMATIC CHILI PLANT IRRIGATION SYSTEM
 * Tim: "Denger Azan Kok Lanjut Pidato"
 *
 * Board : LOLIN(WeMos) D1 R1 (ESP8266)
 * Kabel : Relay IN  -> SCL (D15/D3) = GPIO5
 *         DHT22 out -> SDA (D14/D4) = GPIO4
 *         Soil AOUT -> A0
 *
 * Cara kerja:
 * 1. ESP masuk ke Wi-Fi, lalu mencari laptop yang menjalankan server.
 * 2. Data sensor dikirim ke server tiap 2,5 detik.
 * 3. Perintah pompa (Manual / Jadwal) ditanyakan ke server tiap 1 detik.
 * 4. Pompa mati sendiri bila durasinya habis, Wi-Fi putus, atau server
 *    tidak menjawab selama 5 detik.
 *
 * Nama dan password Wi-Fi diisi di file wifi_rahasia.h
 * Serial Monitor: 115200 baud
 * ============================================================================
 */

#if defined(ESP8266)
  #include <ESP8266WiFi.h>
  #include <ESP8266HTTPClient.h>
  #define PIN_SOIL  A0
  #define PIN_DHT   4   // SDA (D14/D4)
  #define PIN_RELAY 5   // SCL (D15/D3)
  // Kalibrasi sensor tanah: lihat angka "ADC" di Serial Monitor
  const int ADC_KERING = 820;  // sensor di udara (0%)
  const int ADC_BASAH  = 390;  // sensor dicelup air (100%)
#elif defined(ESP32)
  #include <WiFi.h>
  #include <HTTPClient.h>
  #define PIN_SOIL  36
  #define PIN_DHT   4
  #define PIN_RELAY 5
  const int ADC_KERING = 3100;
  const int ADC_BASAH  = 1450;
#endif

#include <WiFiClient.h>
#include <WiFiUdp.h>
#include <DHT.h>

#if __has_include("wifi_rahasia.h")
  #include "wifi_rahasia.h"
#else
  #error "File wifi_rahasia.h belum ada. Salin wifi_rahasia_contoh.h jadi wifi_rahasia.h lalu isi Wi-Fi-nya."
#endif

const int SERVER_PORT = 8000;

const unsigned long KIRIM_SENSOR_MS   = 2500;
const unsigned long CEK_POMPA_MS      = 1000;
const unsigned long BATAS_TANPA_KABAR = 5000;  // server diam selama ini: pompa mati

DHT dht(PIN_DHT, DHT22);
WiFiUDP udp;

String serverIp = "";
bool pompaNyala = false;
unsigned long pompaMatiPada = 0;
unsigned long kabarTerakhir = 0;
unsigned long sensorTerakhir = 0;
unsigned long cekTerakhir = 0;
int gagalBeruntun = 0;

float suhu = 28.0;   // nilai cadangan sebelum DHT22 terbaca
float udara = 70.0;

// ---------------- POMPA ----------------
// Relay aktif LOW. Saat OFF pin dilepas (INPUT), karena sinyal HIGH 3,3V dari
// ESP8266 sering tidak cukup untuk mematikan relay 5V.
void pompaOn() {
  pinMode(PIN_RELAY, OUTPUT);
  digitalWrite(PIN_RELAY, LOW);
  if (!pompaNyala) Serial.println(">>> POMPA NYALA");
  pompaNyala = true;
}

void pompaOff(const char* alasan) {
  pinMode(PIN_RELAY, INPUT);
  if (pompaNyala) {
    Serial.print(">>> POMPA MATI: ");
    Serial.println(alasan);
  }
  pompaNyala = false;
}

void jagaPompa() {
  if (!pompaNyala) return;
  if ((long)(millis() - pompaMatiPada) >= 0) pompaOff("durasi habis");
  else if (WiFi.status() != WL_CONNECTED) pompaOff("Wi-Fi putus");
  else if (millis() - kabarTerakhir > BATAS_TANPA_KABAR) pompaOff("server tidak menjawab");
}

// ---------------- WI-FI ----------------
// Huruf besar/kecil pada nama Wi-Fi tidak dipermasalahkan: ESP memindai dulu,
// lalu memakai nama persis seperti yang dipancarkan hotspot.
void sambungWifi() {
  pompaOff("menyambung Wi-Fi");
  Serial.println("\nMencari Wi-Fi...");
  WiFi.mode(WIFI_STA);
  WiFi.disconnect();
  delay(100);

  String target = "";
  int jumlah = WiFi.scanNetworks();
  for (int i = 0; i < jumlah; i++) {
    String nama = WiFi.SSID(i);
    if (target == "" && nama.equalsIgnoreCase(WIFI_SSID)) target = nama;
  }
  if (target == "") {
    Serial.print("Wi-Fi \"");
    Serial.print(WIFI_SSID);
    Serial.println("\" tidak ditemukan. Nyalakan hotspot dan set ke 2,4 GHz.");
    Serial.println("Wi-Fi yang terlihat:");
    for (int i = 0; i < jumlah; i++) {
      Serial.print("  - ");
      Serial.println(WiFi.SSID(i));
    }
    WiFi.scanDelete();
    delay(3000);
    return;
  }
  WiFi.scanDelete();

  Serial.print("Menyambung ke \"" + target + "\" ");
  WiFi.begin(target.c_str(), WIFI_PASSWORD);
  for (int i = 0; i < 40 && WiFi.status() != WL_CONNECTED; i++) {
    delay(500);
    Serial.print(".");
  }
  Serial.println();
  if (WiFi.status() == WL_CONNECTED) {
    Serial.print("Terhubung ke Wi-Fi! IP ESP: ");
    Serial.println(WiFi.localIP());
    serverIp = "";
  } else {
    Serial.println("Gagal menyambung. Cek password di wifi_rahasia.h.");
  }
}

// ---------------- CARI SERVER ----------------
void cariServer() {
  if (String(SERVER_IP) != "") {
    serverIp = SERVER_IP;
    Serial.println("Server (diisi manual): " + serverIp);
    return;
  }

  Serial.print("Mencari server di laptop ");
  IPAddress ip = WiFi.localIP(), mask = WiFi.subnetMask(), siaran;
  for (int i = 0; i < 4; i++) siaran[i] = ip[i] | (uint8_t)~mask[i];

  udp.begin(SERVER_PORT);
  for (int coba = 0; coba < 6 && serverIp == ""; coba++) {
    udp.beginPacket(siaran, SERVER_PORT);
    udp.print("SMART_CHILI?");
    udp.endPacket();
    unsigned long mulai = millis();
    while (millis() - mulai < 500) {
      if (udp.parsePacket() > 0) {
        char isi[32];
        int n = udp.read(isi, sizeof(isi) - 1);
        isi[n > 0 ? n : 0] = '\0';
        if (strncmp(isi, "SMART_CHILI ", 12) == 0) {
          serverIp = udp.remoteIP().toString();
          break;
        }
      }
      delay(10);
    }
    Serial.print(".");
  }
  udp.stop();
  Serial.println();

  if (serverIp != "") {
    Serial.println("Server ketemu: " + serverIp);
  } else {
    Serial.println("Server tidak ketemu. Cek: laptop di Wi-Fi yang sama, server jalan,");
    Serial.println("Python diizinkan di Windows Firewall. Atau isi SERVER_IP di wifi_rahasia.h.");
    delay(2000);
  }
}

// ---------------- KOMUNIKASI SERVER ----------------
long ambilAngka(const String& json, const char* kunci) {
  int i = json.indexOf("\"" + String(kunci) + "\":");
  if (i < 0) return 0;
  return json.substring(json.indexOf(':', i) + 1).toInt();
}

void prosesBalasan(int kode, const String& balasan) {
  if (kode != 200) {
    gagalBeruntun++;
    Serial.printf("Server tidak menjawab (kode %d, gagal %dx)\n", kode, gagalBeruntun);
    if (gagalBeruntun >= 5) {  // IP laptop mungkin berubah, cari lagi
      pompaOff("server hilang");
      serverIp = "";
      gagalBeruntun = 0;
    }
    return;
  }
  gagalBeruntun = 0;
  kabarTerakhir = millis();

  bool nyala = balasan.indexOf("\"pump\": true") >= 0 || balasan.indexOf("\"pump\":true") >= 0;
  long sisaMs = ambilAngka(balasan, "left_ms");
  if (nyala && sisaMs > 0) {
    pompaMatiPada = millis() + sisaMs;
    pompaOn();
  } else {
    pompaOff("perintah server");
  }
}

void mintaKeServer(const char* jalur, const String& isi) {
  WiFiClient client;
  HTTPClient http;
  http.setTimeout(2000);
  if (!http.begin(client, "http://" + serverIp + ":" + String(SERVER_PORT) + jalur)) {
    prosesBalasan(-1, "");
    return;
  }
  int kode;
  if (isi == "") {
    kode = http.GET();
  } else {
    http.addHeader("Content-Type", "application/json");
    kode = http.POST(isi);
  }
  String balasan = kode > 0 ? http.getString() : String("");
  http.end();
  prosesBalasan(kode, balasan);
}

void kirimSensor() {
  long total = 0;
  for (int i = 0; i < 10; i++) {
    total += analogRead(PIN_SOIL);
    delay(5);
  }
  int adc = total / 10;
  float tanah = (float)(ADC_KERING - adc) * 100.0 / (ADC_KERING - ADC_BASAH);
  tanah = constrain(tanah, 0.0f, 100.0f);

  float t = dht.readTemperature();
  float h = dht.readHumidity();
  bool dhtOk = !isnan(t) && !isnan(h);
  if (dhtOk) {
    suhu = t;
    udara = h;
  }

  Serial.print("ADC " + String(adc) + " | Tanah " + String(tanah, 1) + "% | ");
  if (dhtOk) Serial.println("Suhu " + String(suhu, 1) + " C | Udara " + String(udara, 1) + "%");
  else Serial.println("DHT22 gagal dibaca, cek kabel SDA");

  mintaKeServer("/api/sensor/",
    "{\"soil\":" + String(tanah, 1) +
    ",\"temp\":" + String(suhu, 1) +
    ",\"rh\":" + String(udara, 1) +
    ",\"dht_ok\":" + (dhtOk ? "true" : "false") + "}");
}

// ---------------- PROGRAM UTAMA ----------------
void setup() {
  pompaOff("");  // pompa mati saat baru nyala
  Serial.begin(115200);
  delay(200);
  Serial.println("\n\n=== Smart Chili Irrigation ===");
  dht.begin();
  sambungWifi();
}

void loop() {
  jagaPompa();

  if (WiFi.status() != WL_CONNECTED) {
    sambungWifi();
    return;
  }
  if (serverIp == "") {
    cariServer();
    return;
  }

  if (sensorTerakhir == 0 || millis() - sensorTerakhir >= KIRIM_SENSOR_MS) {
    sensorTerakhir = cekTerakhir = millis();
    kirimSensor();
  } else if (millis() - cekTerakhir >= CEK_POMPA_MS) {
    cekTerakhir = millis();
    mintaKeServer("/api/pump/", "");
  }
  delay(10);
}
