// Salin file ini jadi "wifi_rahasia.h" di folder yang sama, lalu isi.
// wifi_rahasia.h sudah masuk .gitignore, jadi password tidak ikut ke GitHub.
#pragma once

const char* WIFI_SSID     = "NAMA_WIFI";
const char* WIFI_PASSWORD = "PASSWORD_WIFI";

// Kosongkan ("") supaya ESP mencari laptop sendiri di Wi-Fi lokal.
// Atau isi IP laptop (misal "192.168.1.14") atau URL Vercel (misal "https://smart-chili-iot.vercel.app").
const char* SERVER_IP     = "";
