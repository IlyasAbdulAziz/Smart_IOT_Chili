// Salin file ini jadi "wifi_rahasia.h" di folder yang sama, lalu isi.
// wifi_rahasia.h sudah masuk .gitignore, jadi password tidak ikut ke GitHub.
#pragma once

const char* WIFI_SSID     = "NAMA_WIFI";
const char* WIFI_PASSWORD = "PASSWORD_WIFI";

// Kosongkan supaya ESP mencari laptop sendiri.
// Kalau tidak ketemu, isi IP laptop, contoh: "192.168.43.120"
const char* SERVER_IP     = "";
