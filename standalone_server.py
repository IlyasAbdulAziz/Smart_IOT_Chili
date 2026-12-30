"""
Server Cadangan Siap Jalan (Zero-Install) untuk Smart Chili IoT
Menyajikan template `irrigation/templates/irrigation/dashboard.html`,
Database SQLite (`db.sqlite3`), dan modul `irrigation/ml_predictor.py` (model hasil training, 4 fitur)
di http://127.0.0.1:8000 (atau http://0.0.0.0:8000 untuk diakses ESP via Wi-Fi).
"""
import csv
import io
import json
import os
import socket
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from irrigation.ml_predictor import load_model, predict_irrigation

# Ganti jadi False untuk mematikan mode Machine learning.
ML_AKTIF = True

# Cara kerja mode ML: siram sebentar, tunggu air meresap, lalu nilai ulang.
ML_LAMA_SIRAM = 5         # detik pompa menyala tiap kali siram
ML_JEDA_RESAP = 30        # detik menunggu sebelum boleh siram lagi
ML_KONFIRMASI = 3         # model harus bilang SIRAM sebanyak ini berturut-turut
ML_MAKS_TANPA_NAIK = 5    # berhenti bila sudah siram sebanyak ini tapi tanah tidak bertambah basah
ML_MIN_NAIK = 3.0         # kenaikan kelembapan tanah (%) yang dianggap "bertambah basah"

PORT = 8000
ESP_OFFLINE_MS = 10000  # ESP dianggap putus bila tidak ada kabar selama ini

LOCK = threading.RLock()  # Mencegah pompa diubah dua permintaan sekaligus
ESP = {"seen_ms": 0, "ip": None, "dht_ok": True, "uptime": 0, "drops": 0, "log_ms": 0}
ML = {"error": "", "streak": 0, "next_ms": 0, "runs": 0, "soil0": 0.0, "locked": False}

BASE_DIR = Path(__file__).resolve().parent
LOG_PATH = BASE_DIR / "server_log.txt"  # Catatan server yang sedang berjalan, ditimpa tiap server dinyalakan
DB_PATH = BASE_DIR / "db.sqlite3"
HTML_PATH = BASE_DIR / "irrigation" / "templates" / "irrigation" / "dashboard.html"


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_db()
    c = conn.cursor()
    c.execute("""
        CREATE TABLE IF NOT EXISTS irrigation_sensorreading (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp_ms INTEGER,
            soil REAL,
            temp REAL,
            rh REAL,
            pump_on INTEGER,
            ml_water INTEGER,
            ml_prob REAL
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS irrigation_irrigationlog (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            start_ms INTEGER,
            end_ms INTEGER,
            src TEXT,
            soil0 REAL,
            soil1 REAL,
            note TEXT,
            skipped INTEGER
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS irrigation_systemconfig (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            mode TEXT,
            seedling_stage TEXT DEFAULT 'Flowering',
            wet_limit INTEGER,
            pump_on INTEGER,
            pump_src TEXT,
            pump_start_ms INTEGER,
            pump_end_ms INTEGER,
            pump_soil0 REAL,
            pump_stop_at INTEGER,
            schedules_json TEXT
        )
    """)
    # Satu baris per jadwal yang sudah diproses, supaya tidak jalan dua kali di menit yang sama
    c.execute("CREATE TABLE IF NOT EXISTS irrigation_schedulerun (run_key TEXT PRIMARY KEY)")
    # Pastikan kolom seedling_stage ada jika tabel sudah pernah dibuat sebelumnya
    cols = [row[1] for row in c.execute("PRAGMA table_info(irrigation_systemconfig)").fetchall()]
    if "seedling_stage" not in cols:
        c.execute("ALTER TABLE irrigation_systemconfig ADD COLUMN seedling_stage TEXT DEFAULT 'Flowering'")

    c.execute("SELECT id FROM irrigation_systemconfig WHERE id = 1")
    if not c.fetchone():
        c.execute("""
            INSERT INTO irrigation_systemconfig
            (id, mode, seedling_stage, wet_limit, pump_on, pump_src, pump_start_ms, pump_end_ms, pump_soil0, pump_stop_at, schedules_json)
            VALUES (1, 'manual', 'Flowering', 75, 0, 'ml', 0, 0, 50.0, 75,
            '[{"id":1,"time":"06:00","dur":8,"on":true},{"id":2,"time":"12:00","dur":8,"on":true},{"id":3,"time":"17:00","dur":8,"on":true}]')
        """)
    if not ML_AKTIF:
        c.execute("UPDATE irrigation_systemconfig SET mode = 'manual' WHERE id = 1 AND mode = 'ml'")
    # Pompa selalu mulai dari keadaan mati saat server baru dinyalakan
    c.execute("UPDATE irrigation_systemconfig SET pump_on = 0, pump_stop_at = NULL WHERE id = 1")
    conn.commit()
    conn.close()


def now_ms() -> int:
    return int(time.time() * 1000)


def info(text: str):
    line = f"[{time.strftime('%H:%M:%S')}] {text}"
    print(line, flush=True)
    log_file(line)


def log_file(line: str):
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass  # Catatan gagal ditulis tidak boleh mengganggu pompa


def esp_online() -> bool:
    return now_ms() - ESP["seen_ms"] < ESP_OFFLINE_MS


def esp_seen(ip: str):
    now = now_ms()
    if not esp_online():
        lama = f" setelah {(now - ESP['seen_ms']) / 1000:.0f} detik" if ESP["seen_ms"] else ""
        info(f"ESP tersambung dari {ip}{lama}")
    ESP["seen_ms"] = now
    ESP["ip"] = ip


def esp_diag(d: dict):
    """Catat kondisi ESP supaya sebab putusnya bisa dilacak dari server_log.txt."""
    if "uptime" not in d:
        return
    if d["uptime"] < ESP["uptime"]:
        info(f"ESP RESTART, sebab: {d.get('reset', '?')}")
    elif d.get("drops", 0) > ESP["drops"]:
        info(f"Wi-Fi ESP sempat putus (total {d['drops']} kali), sinyal {d.get('rssi')} dBm")
    ESP["uptime"], ESP["drops"] = d["uptime"], d.get("drops", 0)
    if now_ms() - ESP["log_ms"] >= 15000:
        ESP["log_ms"] = now_ms()
        log_file(f"[{time.strftime('%H:%M:%S')}] ADC {d.get('adc')} | tanah {d.get('soil')}% | suhu {d.get('temp')} | "
                 f"udara {d.get('rh')} | sinyal {d.get('rssi')} dBm | hidup {d['uptime']} detik | sebab nyala: {d.get('reset')}")


def get_cfg(conn) -> dict:
    return dict(conn.execute("SELECT * FROM irrigation_systemconfig WHERE id = 1").fetchone())


def latest_reading(conn):
    return conn.execute("SELECT * FROM irrigation_sensorreading ORDER BY id DESC LIMIT 1").fetchone()


def add_log(conn, start, end, src, soil0, soil1, note, skipped=0):
    conn.execute(
        "INSERT INTO irrigation_irrigationlog (start_ms, end_ms, src, soil0, soil1, note, skipped) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (start, end, src, soil0, soil1, note, skipped),
    )


def stop_pump(conn, cfg, cur_soil: float, note: str):
    if not cfg["pump_on"]:
        return
    now = now_ms()
    add_log(conn, cfg["pump_start_ms"] or now, now, cfg["pump_src"], cfg["pump_soil0"], cur_soil, note)
    conn.execute("UPDATE irrigation_systemconfig SET pump_on = 0, pump_stop_at = NULL WHERE id = 1")
    conn.commit()
    cfg["pump_on"] = 0
    info(f"POMPA MATI: {note}")


def start_pump(conn, src: str, dur_sec: float, cur_soil: float, stop_at):
    now = now_ms()
    conn.execute(
        "UPDATE irrigation_systemconfig SET pump_on = 1, pump_src = ?, pump_start_ms = ?, pump_end_ms = ?, pump_soil0 = ?, pump_stop_at = ? WHERE id = 1",
        (src, now, now + int(dur_sec * 1000), cur_soil, stop_at),
    )
    conn.commit()
    info(f"POMPA NYALA ({src}) selama {dur_sec:g} detik")


def reset_ml():
    ML.update(streak=0, next_ms=0, runs=0, soil0=0.0, locked=False)


def predict_for(soil: float, temp: float, rh: float, stage: str):
    """Prediksi model, atau None bila ML nonaktif atau suhu/udara tidak terbaca."""
    if not ML_AKTIF or not ESP["dht_ok"]:
        return None
    return predict_irrigation(soil, temp, rh, seedling_stage=stage)


def run_ml(conn, cfg, soil: float, pred):
    """Dipanggil tiap ada data sensor baru. Menyalakan pompa bila model bilang SIRAM."""
    if cfg["mode"] != "ml" or cfg["pump_on"] or ML["locked"]:
        return
    if soil >= cfg["wet_limit"]:
        ML["runs"] = 0
    if pred is None or not pred["water"] or soil >= cfg["wet_limit"]:
        ML["streak"] = 0
        return
    ML["streak"] += 1
    now = now_ms()
    if ML["streak"] < ML_KONFIRMASI or now < ML["next_ms"]:
        return

    ML["soil0"] = min(ML["soil0"], soil)  # kenaikan dihitung dari titik paling kering
    if ML["runs"] == 0 or soil - ML["soil0"] >= ML_MIN_NAIK:
        ML["runs"], ML["soil0"] = 0, soil  # tanah bertambah basah, hitung dari awal lagi
    elif ML["runs"] >= ML_MAKS_TANPA_NAIK:
        ML["locked"] = True
        note = f"ML berhenti, sudah {ML['runs']} kali siram tapi tanah tidak bertambah basah"
        add_log(conn, now, now, "ml", soil, soil, note, 1)
        conn.commit()
        info(note)
        return

    ML["runs"] += 1
    ML["next_ms"] = now + (ML_LAMA_SIRAM + ML_JEDA_RESAP) * 1000
    info(f"ML: SIRAM (peluang {pred['p'] * 100:.0f}%, tanah {soil:.1f}%)")
    start_pump(conn, "ml", ML_LAMA_SIRAM, soil, cfg["wet_limit"])


def ml_status(cfg, soil: float, pred) -> str:
    """Penjelasan singkat untuk dashboard: apa yang sedang ditunggu mode ML."""
    if ML["locked"]:
        return (f"Berhenti demi keamanan: sudah {ML['runs']} kali siram tapi tanah tidak bertambah basah. "
                "Cek sensor tanah, selang, dan air, lalu klik Machine learning lagi untuk melanjutkan.")
    if pred is None:
        return "Menunggu DHT22 terbaca, karena model butuh suhu dan kelembapan udara."
    if cfg["pump_on"]:
        return "Sedang menyiram."
    if soil >= cfg["wet_limit"]:
        return f"Tidak menyiram, tanah sudah melewati batas basah {cfg['wet_limit']}%."
    if not pred["water"]:
        return "Tidak menyiram, model menilai tanaman belum butuh air."
    wait = (ML["next_ms"] - now_ms()) / 1000
    if wait > 0:
        return f"Menunggu air meresap, dinilai lagi dalam {wait:.0f} detik."
    return "Model bilang SIRAM, memastikan dengan beberapa pembacaan lagi."


def check_pump_limits(conn, cfg, cur_soil: float):
    """Matikan pompa bila durasi habis, tanah sudah basah, atau ESP putus."""
    if not cfg["pump_on"]:
        return
    if cfg["pump_stop_at"] is not None and cur_soil >= cfg["pump_stop_at"]:
        stop_pump(conn, cfg, cur_soil, f"Tanah mencapai batas basah {cfg['pump_stop_at']}%")
    elif now_ms() >= cfg["pump_end_ms"]:
        stop_pump(conn, cfg, cur_soil, "Waktu habis, mati otomatis" if cfg["pump_src"] == "manual" else "Durasi selesai")
    elif not esp_online():
        stop_pump(conn, cfg, cur_soil, "ESP terputus, pompa dimatikan")


def run_schedules(conn, cfg, cur_soil: float):
    """Jalankan jadwal yang jamnya sama dengan jam laptop sekarang (mode Jadwal saja)."""
    if cfg["mode"] != "jadwal":
        return
    today, hhmm = time.strftime("%Y-%m-%d"), time.strftime("%H:%M")
    wday = time.localtime().tm_wday  # 0=Sen .. 6=Min
    for sc in json.loads(cfg["schedules_json"]):
        days = sc.get("days")
        if days and wday not in days:
            continue
        if not sc.get("on") or sc.get("time") != hhmm:
            continue
        if not esp_online() and time.localtime().tm_sec < 55:
            continue  # ESP sedang putus, tunggu dulu selama masih di menit yang sama
        cur = conn.execute(
            "INSERT OR IGNORE INTO irrigation_schedulerun (run_key) VALUES (?)",
            (f"{today} {hhmm} #{sc.get('id')}",),
        )
        conn.commit()
        if cur.rowcount == 0:
            continue  # sudah diproses di menit ini

        note = None
        if not esp_online():
            note = "Dilewati, ESP tidak tersambung"
        elif cur_soil >= cfg["wet_limit"]:
            note = f"Dilewati, tanah sudah {cur_soil:.1f}%".replace(".", ",")
        elif cfg["pump_on"]:
            note = "Dilewati, pompa masih menyala"
        if note:
            now = now_ms()
            add_log(conn, now, now, "jadwal", cur_soil, cur_soil, note, 1)
            conn.commit()
            info(f"JADWAL {hhmm}: {note}")
            continue

        info(f"JADWAL {hhmm} dijalankan")
        start_pump(conn, "jadwal", float(sc.get("dur", 1)) * 60, cur_soil, cfg["wet_limit"])
        cfg.update(get_cfg(conn))


def scheduler_loop():
    """Cek jadwal dan batas pompa setiap setengah detik, walau dashboard ditutup."""
    was_online = False
    while True:
        try:
            with LOCK:
                conn = get_db()
                try:
                    cfg = get_cfg(conn)
                    row = latest_reading(conn)
                    soil = row["soil"] if row else 0.0
                    check_pump_limits(conn, cfg, soil)
                    run_schedules(conn, cfg, soil)
                finally:
                    conn.close()
            online = esp_online()
            if was_online and not online:
                info("ESP terputus")
            was_online = online
        except Exception as e:
            info(f"Scheduler error: {e}")
        time.sleep(0.5)


def discovery_loop():
    """Jawab ESP yang mencari server lewat UDP, supaya IP laptop tidak perlu diketik di kode ESP."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.bind(("0.0.0.0", PORT))
    except OSError as e:
        info(f"Pencarian otomatis tidak aktif ({e}). Isi SERVER_IP di wifi_rahasia.h dengan IP laptop.")
        return
    while True:
        try:
            data, addr = sock.recvfrom(64)
            if data.startswith(b"SMART_CHILI?"):
                sock.sendto(f"SMART_CHILI {PORT}".encode(), addr)
                info(f"ESP mencari server dari {addr[0]}, dijawab")
        except OSError:
            time.sleep(0.2)


def local_ips():
    try:
        ips = {a[4][0] for a in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)}
    except OSError:
        ips = set()
    return sorted(ip for ip in ips if not ip.startswith("127."))


class SmartChiliServer(ThreadingHTTPServer):
    daemon_threads = True
    # Di Windows, opsi ini membuat dua server bisa memakai port yang sama tanpa error
    allow_reuse_address = os.name != "nt"


class SmartChiliHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass  # Permintaan rutin tiap detik tidak dicetak, yang penting dicetak lewat info()

    def _send_json(self, data, status=200):
        raw = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path == "/" or self.path.startswith("/?"):
            html_bytes = HTML_PATH.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html_bytes)))
            self.end_headers()
            self.wfile.write(html_bytes)
            return

        if self.path.startswith("/api/state"):
            self._handle_state()
            return

        if self.path.startswith("/api/pump"):
            self._handle_pump()
            return

        if self.path.startswith("/api/export/log"):
            self._handle_export_log()
            return

        if self.path.startswith("/api/export/sensor"):
            self._handle_export_sensor()
            return

        self.send_error(404, "Not Found")

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"

        if self.path.startswith("/api/sensor"):
            self._handle_sensor(body)
            return

        if self.path.startswith("/api/control"):
            self._handle_control(body)
            return

        self.send_error(404, "Not Found")

    def _send_csv(self, filename: str, headers: list, rows: list):
        buf = io.StringIO()
        buf.write("\ufeff")
        w = csv.writer(buf)
        w.writerow(headers)
        w.writerows(rows)
        raw = buf.getvalue().encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/csv; charset=utf-8")
        self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _fmt_wib(self, ts_ms: int) -> str:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts_ms / 1000)) if ts_ms else ""

    def _handle_export_log(self):
        src_label = {"manual": "Manual", "jadwal": "Jadwal", "ml": "Machine learning"}
        conn = get_db()
        try:
            logs = conn.execute("SELECT * FROM irrigation_irrigationlog ORDER BY start_ms DESC").fetchall()
            rows = []
            for l in logs:
                dur_sec = 0 if l["skipped"] else max(1, round((l["end_ms"] - l["start_ms"]) / 1000))
                sr = conn.execute(
                    "SELECT temp, rh, ml_prob FROM irrigation_sensorreading WHERE timestamp_ms <= ? ORDER BY timestamp_ms DESC LIMIT 1",
                    (l["start_ms"] + 5000,),
                ).fetchone()
                rows.append([
                    self._fmt_wib(l["start_ms"]),
                    self._fmt_wib(l["end_ms"]),
                    src_label.get(l["src"], l["src"]),
                    dur_sec,
                    round(l["soil0"], 1),
                    "" if l["skipped"] else round(l["soil1"], 1),
                    round(sr["temp"], 1) if sr else "",
                    round(sr["rh"], 1) if sr else "",
                    round(sr["ml_prob"] * 100, 1) if sr else "",
                    "Dilewati" if l["skipped"] else "Selesai",
                    l["note"],
                ])
        finally:
            conn.close()
        self._send_csv(
            "riwayat-penyiraman-cabai.csv",
            ["Waktu Mulai", "Waktu Selesai", "Pemicu", "Durasi (detik)", "Tanah Sebelum (%)",
             "Tanah Sesudah (%)", "Suhu Udara (C)", "Kelembapan Udara (%)", "Peluang ML (%)", "Status", "Keterangan"],
            rows,
        )

    def _handle_export_sensor(self):
        slot_ms = 30 * 60 * 1000
        conn = get_db()
        try:
            readings = conn.execute(
                "SELECT * FROM irrigation_sensorreading ORDER BY timestamp_ms DESC"
            ).fetchall()
            seen_slots = set()
            rows = []
            for r in readings:
                slot = r["timestamp_ms"] // slot_ms
                if slot in seen_slots:
                    continue
                seen_slots.add(slot)
                rows.append([
                    self._fmt_wib(r["timestamp_ms"]),
                    round(r["soil"], 1),
                    round(r["temp"], 1),
                    round(r["rh"], 1),
                    "Menyala" if r["pump_on"] else "Mati",
                    "SIRAM" if r["ml_water"] else "JANGAN SIRAM",
                    round(r["ml_prob"] * 100, 1),
                ])
                if len(rows) >= 1000:
                    break
        finally:
            conn.close()
        self._send_csv(
            "riwayat-sensor-30menit-cabai.csv",
            ["Waktu", "Kelembapan Tanah (%)", "Suhu Udara (C)", "Kelembapan Udara (%)",
             "Pompa", "Keputusan ML", "Peluang ML (%)"],
            rows,
        )

    def _pump_reply(self, cfg) -> dict:
        """Perintah pompa untuk ESP. left_ms = sisa waktu nyala, dihitung mundur juga oleh ESP."""
        on = bool(cfg["pump_on"])
        return {"pump": on, "left_ms": max(0, cfg["pump_end_ms"] - now_ms()) if on else 0}

    def _handle_pump(self):
        with LOCK:
            esp_seen(self.client_address[0])
            conn = get_db()
            try:
                self._send_json(self._pump_reply(get_cfg(conn)))
            finally:
                conn.close()

    def _handle_sensor(self, body: str):
        try:
            payload = json.loads(body)
            soil = round(float(payload.get("soil", payload.get("MOI", 50.0))), 1)
            temp = round(float(payload.get("temp", 27.0)), 1)
            rh = round(float(payload.get("rh", payload.get("humidity", 70.0))), 1)
        except Exception as e:
            self._send_json({"error": str(e)}, status=400)
            return

        with LOCK:
            esp_seen(self.client_address[0])
            ESP["dht_ok"] = payload.get("dht_ok", True) is not False
            esp_diag(payload)
            conn = get_db()
            try:
                stage = get_cfg(conn).get("seedling_stage") or "Flowering"
            finally:
                conn.close()

        pred = predict_for(soil, temp, rh, stage)

        with LOCK:
            conn = get_db()
            try:
                cfg = get_cfg(conn)
                check_pump_limits(conn, cfg, soil)
                run_ml(conn, cfg, soil, pred)
                cfg = get_cfg(conn)
                now = now_ms()
                conn.execute(
                    "INSERT INTO irrigation_sensorreading (timestamp_ms, soil, temp, rh, pump_on, ml_water, ml_prob) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (now, soil, temp, rh, 1 if cfg["pump_on"] else 0, 1 if pred and pred["water"] else 0, pred["p"] if pred else 0.0),
                )
                conn.commit()
            finally:
                conn.close()

        reply = {
            "ok": True,
            **self._pump_reply(cfg),
            "mode": cfg["mode"],
            "seedling_stage": stage,
            "wet_limit": cfg["wet_limit"],
            "timestamp": now,
        }
        if pred:
            reply.update({"ml_water": pred["water"], "ml_prob": pred["p"], "engine": pred["engine"]})
        self._send_json(reply)

    def _handle_state(self, error: str = ""):
        conn = get_db()
        with LOCK:
            cfg = get_cfg(conn)
            latest = latest_reading(conn)
            cur_soil = latest["soil"] if latest else 65.0
            cur_temp = latest["temp"] if latest else 27.5
            cur_rh = latest["rh"] if latest else 70.0
            check_pump_limits(conn, cfg, cur_soil)
            cfg = get_cfg(conn)

        now = now_ms()
        stage = cfg.get("seedling_stage") or "Flowering"
        pred = predict_for(cur_soil, cur_temp, cur_rh, stage)

        rows = conn.execute("SELECT * FROM irrigation_sensorreading ORDER BY id DESC LIMIT 360").fetchall()
        hist = [
            {"t": r["timestamp_ms"], "soil": r["soil"], "temp": r["temp"], "rh": r["rh"], "pump": r["pump_on"]}
            for r in reversed(rows)
        ]

        log_rows = conn.execute("SELECT * FROM irrigation_irrigationlog ORDER BY id DESC LIMIT 20").fetchall()
        logs = [
            {
                "start": l["start_ms"],
                "end": l["end_ms"],
                "src": l["src"],
                "soil0": l["soil0"],
                "soil1": l["soil1"],
                "note": l["note"],
                "skipped": bool(l["skipped"]),
            }
            for l in reversed(log_rows)
        ]
        conn.close()

        self._send_json({
            "now": now,
            "error": error,
            "esp_online": latest is not None and esp_online(),
            "dht_ok": ESP["dht_ok"],
            "mlEnabled": ML_AKTIF,
            "mlError": ML["error"],
            "mlLocked": ML["locked"],
            "mlStatus": ml_status(cfg, cur_soil, pred) if ML_AKTIF else "",
            "cur": {"soil": cur_soil, "temp": cur_temp, "rh": cur_rh},
            "ml": pred,
            "mode": cfg["mode"],
            "seedlingStage": stage,
            "wetLimit": cfg["wet_limit"],
            "pump": bool(cfg["pump_on"]),
            "session": {
                "src": cfg["pump_src"],
                "start": cfg["pump_start_ms"],
                "endBy": cfg["pump_end_ms"],
                "soil0": cfg["pump_soil0"],
                "stopAt": cfg["pump_stop_at"],
            } if cfg["pump_on"] else None,
            "schedules": json.loads(cfg["schedules_json"]),
            "hist": hist,
            "log": logs,
        })

    def _handle_control(self, body: str):
        try:
            data = json.loads(body)
        except ValueError as e:
            self._send_json({"error": str(e)}, status=400)
            return

        error = ""
        with LOCK:
            conn = get_db()
            try:
                error = self._apply_control(conn, data)
                conn.commit()
            finally:
                conn.close()
        self._handle_state(error)

    def _apply_control(self, conn, data: dict) -> str:
        """Jalankan perintah dashboard. Mengembalikan pesan error, atau teks kosong bila berhasil."""
        cfg = get_cfg(conn)
        latest = latest_reading(conn)
        cur_soil = latest["soil"] if latest else 65.0
        action = data.get("action")

        def update(column, value):
            conn.execute(f"UPDATE irrigation_systemconfig SET {column} = ? WHERE id = 1", (value,))

        if action == "set_mode":
            mode = data.get("mode")
            if mode == "ml" and not ML_AKTIF:
                return "Mode Machine learning tidak aktif. " + (ML["error"] or "ML_AKTIF = False di server.")
            if mode not in ("manual", "jadwal", "ml"):
                return "Mode tidak dikenal."
            stop_pump(conn, cfg, cur_soil, "Dihentikan karena mode diganti")
            update("mode", mode)
            reset_ml()
            info(f"Mode diganti ke {mode}")
        elif action == "set_stage":
            update("seedling_stage", data.get("seedling_stage", "Flowering"))
        elif action == "toggle_manual":
            # "on" dikirim dashboard supaya klik ganda tidak menghasilkan perintah terbalik
            want_on = data.get("on", not cfg["pump_on"])
            if not want_on:
                stop_pump(conn, cfg, cur_soil, "Dimatikan dari dashboard")
            elif not cfg["pump_on"]:
                if not esp_online():
                    return "ESP belum tersambung, jadi pompa tidak bisa dinyalakan."
                start_pump(conn, "manual", max(1, min(1200, int(data.get("duration_sec", 5)))), cur_soil, None)
        elif action == "emergency_stop":
            stop_pump(conn, cfg, cur_soil, "Dihentikan darurat dari dashboard")
            update("mode", "manual")
        elif action == "set_wet_limit":
            update("wet_limit", max(60, min(90, int(data.get("wet_limit", 75)))))
        elif action == "save_schedules":
            update("schedules_json", json.dumps(data.get("schedules", [])))
            info("Jadwal disimpan: " + (", ".join(
                f"{sc['time']} ({float(sc['dur']) * 60:.0f} detik)" for sc in data.get("schedules", []) if sc.get("on")
            ) or "tidak ada yang aktif"))
        return ""


if __name__ == "__main__":
    if ML_AKTIF:
        try:
            model_name = load_model()["metadata"]["model_name"]
        except Exception as e:  # Manual dan Jadwal harus tetap bisa jalan walau model bermasalah
            ML_AKTIF, ML["error"] = False, f"Model gagal dimuat: {e}."
    init_db()
    try:
        server = SmartChiliServer(("0.0.0.0", PORT), SmartChiliHandler)
    except OSError:
        print(f"Port {PORT} masih dipakai. Tutup dulu jendela server yang lama, lalu jalankan lagi.", flush=True)
        raise SystemExit(1)
    LOG_PATH.write_text(f"Server mulai {time.strftime('%Y-%m-%d %H:%M:%S')}\n", encoding="utf-8")
    print("=" * 62, flush=True)
    print("🌱 SMART CHILI IRRIGATION SERVER", flush=True)
    print(f"👉 Buka dashboard di browser : http://127.0.0.1:{PORT}", flush=True)
    print(f"👉 IP laptop ini             : {', '.join(local_ips()) or 'belum tersambung ke Wi-Fi'}", flush=True)
    print(f"👉 Mode Machine learning     : {f'aktif, model {model_name}' if ML_AKTIF else 'NONAKTIF. ' + (ML['error'] or 'ML_AKTIF = False')}", flush=True)
    print("Menunggu ESP... Tekan Ctrl+C untuk berhenti.", flush=True)
    print("=" * 62, flush=True)
    threading.Thread(target=scheduler_loop, daemon=True).start()
    threading.Thread(target=discovery_loop, daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Server dihentikan.", flush=True)
