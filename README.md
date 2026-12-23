# 🌱 Smart Agriculture: Sistem Irigasi Cabai (Django + TabPFN + ESP)
**Tim: "Denger Azan Kok Lanjut Pidato"**

Folder ini berisi aplikasi Web Dashboard & Backend API berbasis **Django** dan **TabPFN Classification** untuk mengendalikan irigasi tanaman cabai.

---

## 📂 Struktur Folder Project
* `manage.py` & `smart_chili/` — Konfigurasi utama project **Django**.
* `irrigation/` — Aplikasi utama Django:
  * `models.py` — Tabel database SQLite (`SensorReading`, `IrrigationLog`, `SystemConfig`).
  * `ml_predictor.py` — **Mesin Machine Learning** yang membaca model dari folder `model/`.
  * `views.py` & `urls.py` — Endpoint API untuk Board ESP (`/api/sensor/`) dan Web Dashboard (`/api/state/`, `/api/control/`).
  * `templates/irrigation/dashboard.html` — Desain Web Dashboard interaktif dengan fitur **Mode Simulasi** & **Mode Alat Live (ESP + Django)**.
* `model/` — Model hasil training (`.joblib`), versi siap pakai (`.json`), dan skrip konversinya.
* `dataset/chili_irrigation_sample.csv` — Contoh dataset pelatihan (`soil_moisture, temperature, air_humidity, water`).
* `standalone_server.py` — Server alternatif siap jalan **tanpa perlu install library tambahan** (cocok untuk langsung tes sekarang).
* `tes_kirim_sensor_esp.py` — Simulator untuk mengetes pengiriman data seolah-olah dari ESP ke server.

---

## 🚀 Cara Menjalankan (Ada 2 Cara)

### Cara Cepat (Langsung Jalan Tanpa Install Apa-apa)
Buka terminal di folder ini, lalu jalankan:
```powershell
python standalone_server.py
```
Lalu buka browser ke: **`http://127.0.0.1:8000`**

### Cara Standar Django (Jika Ingin Pakai Django Penuh + `/admin`)
1. Install library yang dibutuhkan:
   ```powershell
   pip install -r requirements.txt
   ```
2. Buat tabel database SQLite dan jalankan server:
   ```powershell
   python manage.py makemigrations irrigation
   python manage.py migrate
   python manage.py runserver 0.0.0.0:8000
   ```

---

## 🤝 Panduan Model Machine Learning
Mode **Machine learning** memakai model hasil training di `percobaan_1_iot_kelompok.ipynb` (RandomForest, 4 fitur). Server membacanya dari `model/irrigation_model.json`, jadi tidak perlu install scikit-learn.

**Mengganti model setelah training ulang:**
1. Di Colab yang sama, upload `model/konversi_model.py`, lalu jalankan `!python konversi_model.py saved_models/irrigation_model_bundle.joblib`.
2. Taruh `irrigation_model_bundle.joblib` dan `irrigation_model.json` yang baru di folder `model/`.
3. Jalankan ulang `python standalone_server.py`. Nama model yang aktif tampil di jendela server.

**Cara kerja di alat:** model harus bilang SIRAM 3 kali berturut-turut, pompa menyala 5 detik, menunggu 30 detik supaya air meresap, lalu dinilai lagi. Pompa tidak menyala bila tanah sudah melewati batas basah. Kalau sudah 5 kali siram tapi tanah tidak bertambah basah, mode ini berhenti sendiri sampai diaktifkan lagi. Angka-angka itu bisa diubah di bagian atas `standalone_server.py` (`ML_LAMA_SIRAM`, `ML_JEDA_RESAP`, dan seterusnya).

> Pakai `standalone_server.py` untuk alat asli. Versi Django (`manage.py runserver`) belum punya jadwal otomatis dan pengaman di atas.
