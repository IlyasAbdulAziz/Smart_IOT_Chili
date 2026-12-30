import csv
import io
import json
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from django.db import IntegrityError
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.views.decorators.csrf import csrf_exempt

from .ml_predictor import load_model, predict_irrigation
from .models import IrrigationLog, ScheduleRun, SensorReading, SystemConfig

WIB = ZoneInfo("Asia/Jakarta")
ESP_OFFLINE_MS = 10000

ML_LAMA_SIRAM = 5
ML_JEDA_RESAP = 30
ML_KONFIRMASI = 3
ML_MAKS_TANPA_NAIK = 5
ML_MIN_NAIK = 3.0


def _now_ms() -> int:
    return int(time.time() * 1000)


def _esp_online(cfg: SystemConfig, now: int | None = None) -> bool:
    now = now or _now_ms()
    return bool(cfg.esp_seen_ms) and ((now - cfg.esp_seen_ms) < ESP_OFFLINE_MS)


def _reset_ml(cfg: SystemConfig):
    cfg.ml_streak = 0
    cfg.ml_next_ms = 0
    cfg.ml_runs = 0
    cfg.ml_soil0 = 0.0
    cfg.ml_locked = False


def _stop_pump(cfg: SystemConfig, current_soil: float, note: str):
    if not cfg.pump_on:
        return
    now = _now_ms()
    IrrigationLog.objects.create(
        start_ms=cfg.pump_start_ms or now,
        end_ms=now,
        src=cfg.pump_src,
        soil0=cfg.pump_soil0,
        soil1=current_soil,
        note=note,
        skipped=False,
    )
    cfg.pump_on = False
    cfg.pump_stop_at = None
    cfg.save()


def _start_pump(cfg: SystemConfig, src: str, duration_sec: float, current_soil: float, stop_at=None):
    if cfg.pump_on:
        return
    now = _now_ms()
    cfg.pump_on = True
    cfg.pump_src = src
    cfg.pump_start_ms = now
    cfg.pump_end_ms = now + int(duration_sec * 1000)
    cfg.pump_soil0 = current_soil
    cfg.pump_stop_at = stop_at
    cfg.save()


def _check_pump_limits(cfg: SystemConfig, cur_soil: float):
    if not cfg.pump_on:
        return
    now = _now_ms()
    if cfg.pump_stop_at is not None and cur_soil >= cfg.pump_stop_at:
        _stop_pump(cfg, cur_soil, f"Tanah mencapai batas basah {cfg.pump_stop_at}%")
    elif now >= cfg.pump_end_ms:
        _stop_pump(cfg, cur_soil, "Waktu habis, mati otomatis" if cfg.pump_src == "manual" else "Durasi selesai")
    elif not _esp_online(cfg, now):
        _stop_pump(cfg, cur_soil, "ESP terputus, pompa dimatikan")


def _predict_for(soil: float, temp: float, rh: float, stage: str, dht_ok: bool):
    if not dht_ok:
        return None, ""
    try:
        load_model()
        return predict_irrigation(soil, temp, rh, seedling_stage=stage), ""
    except Exception as e:
        return None, f"Model gagal dimuat: {e}."


def _run_ml(cfg: SystemConfig, soil: float, pred):
    if cfg.mode != "ml" or cfg.pump_on or cfg.ml_locked:
        return
    if soil >= cfg.wet_limit:
        cfg.ml_runs = 0
    if pred is None or not pred["water"] or soil >= cfg.wet_limit:
        cfg.ml_streak = 0
        cfg.save()
        return

    cfg.ml_streak += 1
    now = _now_ms()
    if cfg.ml_streak < ML_KONFIRMASI or now < cfg.ml_next_ms:
        cfg.save()
        return

    cfg.ml_soil0 = min(cfg.ml_soil0, soil) if cfg.ml_runs > 0 else soil
    if cfg.ml_runs == 0 or soil - cfg.ml_soil0 >= ML_MIN_NAIK:
        cfg.ml_runs = 0
        cfg.ml_soil0 = soil
    elif cfg.ml_runs >= ML_MAKS_TANPA_NAIK:
        cfg.ml_locked = True
        cfg.save()
        note = f"ML berhenti, sudah {cfg.ml_runs} kali siram tapi tanah tidak bertambah basah"
        IrrigationLog.objects.create(
            start_ms=now, end_ms=now, src="ml", soil0=soil, soil1=soil, note=note, skipped=True
        )
        return

    cfg.ml_runs += 1
    cfg.ml_next_ms = now + (ML_LAMA_SIRAM + ML_JEDA_RESAP) * 1000
    _start_pump(cfg, "ml", ML_LAMA_SIRAM, soil, cfg.wet_limit)


def _ml_status(cfg: SystemConfig, soil: float, pred) -> str:
    if cfg.ml_locked:
        return (
            f"Berhenti demi keamanan: sudah {cfg.ml_runs} kali siram tapi tanah tidak bertambah basah. "
            "Cek sensor tanah, selang, dan air, lalu klik Machine learning lagi untuk melanjutkan."
        )
    if pred is None:
        return "Menunggu DHT22 terbaca, karena model butuh suhu dan kelembapan udara."
    if cfg.pump_on:
        return "Sedang menyiram."
    if soil >= cfg.wet_limit:
        return f"Tidak menyiram, tanah sudah melewati batas basah {cfg.wet_limit}%."
    if not pred["water"]:
        return "Tidak menyiram, model menilai tanaman belum butuh air."
    wait = (cfg.ml_next_ms - _now_ms()) / 1000
    if wait > 0:
        return f"Menunggu air meresap, dinilai lagi dalam {wait:.0f} detik."
    return "Model bilang SIRAM, memastikan dengan beberapa pembacaan lagi."


def _run_schedules(cfg: SystemConfig, cur_soil: float):
    if cfg.mode != "jadwal":
        return
    now_dt = datetime.now(WIB)
    today = now_dt.strftime("%Y-%m-%d")
    hhmm = now_dt.strftime("%H:%M")
    wday = now_dt.weekday()  # 0=Sen .. 6=Min
    now = _now_ms()
    online = _esp_online(cfg, now)

    for sc in json.loads(cfg.schedules_json):
        days = sc.get("days")
        if days and wday not in days:
            continue
        if not sc.get("on") or sc.get("time") != hhmm:
            continue
        if not online and now_dt.second < 55:
            continue
        run_key = f"{today} {hhmm} #{sc.get('id')}"
        try:
            ScheduleRun.objects.create(run_key=run_key)
        except IntegrityError:
            continue

        note = None
        if not online:
            note = "Dilewati, ESP tidak tersambung"
        elif cur_soil >= cfg.wet_limit:
            note = f"Dilewati, tanah sudah {cur_soil:.1f}%".replace(".", ",")
        elif cfg.pump_on:
            note = "Dilewati, pompa masih menyala"

        if note:
            IrrigationLog.objects.create(
                start_ms=now, end_ms=now, src="jadwal", soil0=cur_soil, soil1=cur_soil, note=note, skipped=True
            )
            continue

        _start_pump(cfg, "jadwal", float(sc.get("dur", 1)) * 60, cur_soil, cfg.wet_limit)
        cfg.refresh_from_db()


def _pump_reply(cfg: SystemConfig) -> dict:
    on = bool(cfg.pump_on)
    return {"pump": on, "left_ms": max(0, cfg.pump_end_ms - _now_ms()) if on else 0}


def dashboard_view(request):
    return render(request, "irrigation/dashboard.html")


@csrf_exempt
def api_pump_status(request):
    cfg = SystemConfig.get_solo()
    now = _now_ms()
    cfg.esp_seen_ms = now
    cfg.save(update_fields=["esp_seen_ms"])
    latest = SensorReading.objects.order_by("-timestamp_ms").first()
    cur_soil = latest.soil if latest else 65.0
    _check_pump_limits(cfg, cur_soil)
    _run_schedules(cfg, cur_soil)
    return JsonResponse(_pump_reply(cfg))


@csrf_exempt
def api_sensor_ingest(request):
    if request.method != "POST":
        return JsonResponse({"error": "Gunakan method POST dengan JSON {soil, temp, rh}"}, status=405)

    try:
        payload = json.loads(request.body.decode("utf-8"))
        soil = round(float(payload.get("soil", payload.get("MOI", 50.0))), 1)
        temp = round(float(payload.get("temp", 27.0)), 1)
        rh = round(float(payload.get("rh", payload.get("humidity", 70.0))), 1)
    except Exception as e:
        return JsonResponse({"error": f"Invalid JSON: {e}"}, status=400)

    now = _now_ms()
    cfg = SystemConfig.get_solo()
    cfg.esp_seen_ms = now
    cfg.dht_ok = payload.get("dht_ok", True) is not False
    cfg.save(update_fields=["esp_seen_ms", "dht_ok"])

    stage = cfg.seedling_stage or "Flowering"
    pred, ml_err = _predict_for(soil, temp, rh, stage, cfg.dht_ok)

    _check_pump_limits(cfg, soil)
    _run_ml(cfg, soil, pred)
    _run_schedules(cfg, soil)
    cfg.refresh_from_db()

    reading = SensorReading.objects.create(
        timestamp_ms=now,
        soil=soil,
        temp=temp,
        rh=rh,
        pump_on=cfg.pump_on,
        ml_water=bool(pred and pred["water"]),
        ml_prob=pred["p"] if pred else 0.0,
    )

    total_count = SensorReading.objects.count()
    if total_count > 1500:
        oldest_ids = list(
            SensorReading.objects.order_by("timestamp_ms").values_list("id", flat=True)[: total_count - 1440]
        )
        SensorReading.objects.filter(id__in=oldest_ids).delete()

    reply = {
        "ok": True,
        **_pump_reply(cfg),
        "mode": cfg.mode,
        "seedling_stage": stage,
        "wet_limit": cfg.wet_limit,
        "timestamp": reading.timestamp_ms,
    }
    if pred:
        reply.update({"ml_water": pred["water"], "ml_prob": pred["p"], "engine": pred["engine"]})
    elif ml_err:
        reply["ml_error"] = ml_err
    return JsonResponse(reply)


def _state_payload(cfg: SystemConfig, error: str = "") -> dict:
    now = _now_ms()
    latest = SensorReading.objects.order_by("-timestamp_ms").first()
    cur_soil = latest.soil if latest else 65.0
    cur_temp = latest.temp if latest else 27.5
    cur_rh = latest.rh if latest else 70.0

    _check_pump_limits(cfg, cur_soil)
    _run_schedules(cfg, cur_soil)
    cfg.refresh_from_db()

    stage = cfg.seedling_stage or "Flowering"
    pred, ml_err = _predict_for(cur_soil, cur_temp, cur_rh, stage, cfg.dht_ok)

    readings = list(SensorReading.objects.order_by("-timestamp_ms")[:360])
    readings.reverse()
    hist = [
        {"t": r.timestamp_ms, "soil": r.soil, "temp": r.temp, "rh": r.rh, "pump": 1 if r.pump_on else 0}
        for r in readings
    ]

    logs = [
        {
            "start": l.start_ms,
            "end": l.end_ms,
            "src": l.src,
            "soil0": l.soil0,
            "soil1": l.soil1,
            "note": l.note,
            "skipped": l.skipped,
        }
        for l in IrrigationLog.objects.order_by("-start_ms")[:20]
    ]
    logs.reverse()

    return {
        "now": now,
        "error": error,
        "esp_online": (latest is not None) and _esp_online(cfg, now),
        "dht_ok": cfg.dht_ok,
        "mlEnabled": not bool(ml_err),
        "mlError": ml_err,
        "mlLocked": cfg.ml_locked,
        "mlStatus": _ml_status(cfg, cur_soil, pred) if not ml_err else "",
        "cur": {"soil": cur_soil, "temp": cur_temp, "rh": cur_rh},
        "ml": pred,
        "mode": cfg.mode,
        "seedlingStage": stage,
        "wetLimit": cfg.wet_limit,
        "pump": cfg.pump_on,
        "session": {
            "src": cfg.pump_src,
            "start": cfg.pump_start_ms,
            "endBy": cfg.pump_end_ms,
            "soil0": cfg.pump_soil0,
            "stopAt": cfg.pump_stop_at,
        } if cfg.pump_on else None,
        "schedules": json.loads(cfg.schedules_json),
        "hist": hist,
        "log": logs,
    }


def api_dashboard_state(request):
    cfg = SystemConfig.get_solo()
    return JsonResponse(_state_payload(cfg))


@csrf_exempt
def api_dashboard_control(request):
    if request.method != "POST":
        return JsonResponse({"error": "POST required"}, status=405)

    cfg = SystemConfig.get_solo()
    latest = SensorReading.objects.order_by("-timestamp_ms").first()
    cur_soil = latest.soil if latest else 65.0

    try:
        data = json.loads(request.body.decode("utf-8"))
    except Exception as e:
        return JsonResponse({"error": str(e)}, status=400)

    error = ""
    action = data.get("action")
    if action == "set_mode":
        new_mode = data.get("mode", "ml")
        if new_mode not in ("manual", "jadwal", "ml"):
            error = "Mode tidak dikenal."
        else:
            if cfg.pump_on:
                _stop_pump(cfg, cur_soil, "Dihentikan karena mode diganti")
            cfg.mode = new_mode
            _reset_ml(cfg)
            cfg.save()
    elif action == "set_stage":
        cfg.seedling_stage = data.get("seedling_stage", "Flowering")
        cfg.save()
    elif action == "toggle_manual":
        want_on = data.get("on", not cfg.pump_on)
        if not want_on:
            _stop_pump(cfg, cur_soil, "Dimatikan dari dashboard")
        elif not cfg.pump_on:
            if not _esp_online(cfg):
                error = "ESP belum tersambung, jadi pompa tidak bisa dinyalakan."
            else:
                dur_sec = max(1, min(1200, int(data.get("duration_sec", 5))))
                _start_pump(cfg, "manual", duration_sec=dur_sec, current_soil=cur_soil, stop_at=None)
    elif action == "emergency_stop":
        _stop_pump(cfg, cur_soil, "Dihentikan darurat dari dashboard")
        cfg.mode = "manual"
        cfg.save()
    elif action == "set_wet_limit":
        cfg.wet_limit = max(60, min(90, int(data.get("wet_limit", 75))))
        cfg.save()
    elif action == "save_schedules":
        cfg.schedules_json = json.dumps(data.get("schedules", []))
        cfg.save()

    return JsonResponse(_state_payload(cfg, error=error))


def _fmt_wib(ts_ms: int) -> str:
    if not ts_ms:
        return ""
    return datetime.fromtimestamp(ts_ms / 1000, tz=WIB).strftime("%Y-%m-%d %H:%M:%S")


def _csv_response(filename: str, headers: list[str], rows: list[list]):
    buf = io.StringIO()
    buf.write("\ufeff")  # UTF-8 BOM agar kolom langsung rapi di Excel Windows
    writer = csv.writer(buf)
    writer.writerow(headers)
    writer.writerows(rows)
    resp = HttpResponse(buf.getvalue(), content_type="text/csv; charset=utf-8")
    resp["Content-Disposition"] = f'attachment; filename="{filename}"'
    return resp


def api_export_log_csv(request):
    src_label = {"manual": "Manual", "jadwal": "Jadwal", "ml": "Machine learning"}
    logs = list(IrrigationLog.objects.order_by("-start_ms"))
    rows = []
    for l in logs:
        dur_sec = 0 if l.skipped else max(1, round((l.end_ms - l.start_ms) / 1000))
        sr = (
            SensorReading.objects.filter(timestamp_ms__lte=l.start_ms + 5000)
            .order_by("-timestamp_ms")
            .first()
        )
        rows.append([
            _fmt_wib(l.start_ms),
            _fmt_wib(l.end_ms),
            src_label.get(l.src, l.src),
            dur_sec,
            round(l.soil0, 1),
            "" if l.skipped else round(l.soil1, 1),
            round(sr.temp, 1) if sr else "",
            round(sr.rh, 1) if sr else "",
            round(sr.ml_prob * 100, 1) if sr else "",
            "Dilewati" if l.skipped else "Selesai",
            l.note,
        ])
    return _csv_response(
        "riwayat-penyiraman-cabai.csv",
        [
            "Waktu Mulai",
            "Waktu Selesai",
            "Pemicu",
            "Durasi (detik)",
            "Tanah Sebelum (%)",
            "Tanah Sesudah (%)",
            "Suhu Udara (C)",
            "Kelembapan Udara (%)",
            "Peluang ML (%)",
            "Status",
            "Keterangan",
        ],
        rows,
    )


def api_export_sensor_csv(request):
    slot_ms = 30 * 60 * 1000
    readings = list(SensorReading.objects.order_by("-timestamp_ms"))
    seen_slots = set()
    rows = []
    for r in readings:
        slot = r.timestamp_ms // slot_ms
        if slot in seen_slots:
            continue
        seen_slots.add(slot)
        rows.append([
            _fmt_wib(r.timestamp_ms),
            round(r.soil, 1),
            round(r.temp, 1),
            round(r.rh, 1),
            "Menyala" if r.pump_on else "Mati",
            "SIRAM" if r.ml_water else "JANGAN SIRAM",
            round(r.ml_prob * 100, 1),
        ])
        if len(rows) >= 1000:
            break
    return _csv_response(
        "riwayat-sensor-30menit-cabai.csv",
        [
            "Waktu",
            "Kelembapan Tanah (%)",
            "Suhu Udara (C)",
            "Kelembapan Udara (%)",
            "Pompa",
            "Keputusan ML",
            "Peluang ML (%)",
        ],
        rows,
    )
