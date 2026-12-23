"""
Modul Prediksi Machine Learning
Tim: "Denger Azan Kok Lanjut Pidato"

Memakai model hasil training di notebook percobaan_1_iot_kelompok.ipynb, yang sudah
dikonversi menjadi model/irrigation_model.json (lihat model/konversi_model.py).
Tidak butuh scikit-learn, pandas, maupun internet.

Fitur Input:
1. `Seedling Stage` (Fase tumbuh cabai)
2. `MOI`            (Kelembapan tanah %)
3. `temp`           (Suhu udara °C)
4. `humidity`       (Kelembapan udara %)

Target Output (`result`):
- `1` -> WATER (SIRAM)
- `0` -> DO NOT WATER (JANGAN SIRAM)
"""
import hashlib
import json
import struct
from pathlib import Path

MODEL_DIR = Path(__file__).resolve().parent.parent / "model"
MODEL_PATH = MODEL_DIR / "irrigation_model.json"
JOBLIB_PATH = MODEL_DIR / "irrigation_model_bundle.joblib"

_MODEL = None


def load_model() -> dict:
    """Muat model sekali saja. Melempar error bila file tidak ada atau tidak cocok."""
    global _MODEL
    if _MODEL is None:
        if not MODEL_PATH.exists():
            raise RuntimeError(f"File {MODEL_PATH.name} tidak ada di folder model/")
        model = json.loads(MODEL_PATH.read_text(encoding="utf-8"))
        if JOBLIB_PATH.exists():
            sha = hashlib.sha256(JOBLIB_PATH.read_bytes()).hexdigest()
            if sha != model["source_sha256"]:
                raise RuntimeError(
                    "irrigation_model_bundle.joblib sudah diganti, tapi irrigation_model.json masih yang lama. "
                    "Jalankan model/konversi_model.py dulu"
                )
        _MODEL = model
    return _MODEL


def _float32(v: float) -> float:
    # scikit-learn membandingkan nilai dalam float32, jadi di sini juga supaya hasilnya sama persis
    return struct.unpack("f", struct.pack("f", v))[0]


def predict_irrigation(soil: float, temp: float, rh: float, seedling_stage: str = "Flowering") -> dict:
    """
    Kembalikan peluang SIRAM (p), keputusan (water), dan pengaruh tiap fitur (c).

    c dihitung dari jalur keputusan di tiap pohon: setiap kali pohon bercabang pada suatu
    fitur, perubahan peluangnya dicatat sebagai pengaruh fitur itu. Jumlah semua pengaruh
    ditambah peluang awal sama dengan p.
    """
    model = load_model()
    stages = model["stages"]
    x = [1.0 if seedling_stage == s else 0.0 for s in stages]
    x += [_float32((v - m) / s) for v, m, s in zip((soil, temp, rh), model["mean"], model["scale"])]
    names = ["stage"] * len(stages) + ["soil", "temp", "rh"]

    total = 0.0
    contrib = {"soil": 0.0, "temp": 0.0, "rh": 0.0, "stage": 0.0}
    for t in model["trees"]:
        node = 0
        while t["left"][node] != -1:
            f = t["feature"][node]
            nxt = t["left"][node] if x[f] <= t["threshold"][node] else t["right"][node]
            contrib[names[f]] += t["p"][nxt] - t["p"][node]
            node = nxt
        total += t["p"][node]

    n = len(model["trees"])
    p = total / n
    meta = model["metadata"]
    return {
        "water": p >= meta["threshold"],
        "p": round(p, 4),
        "c": {k: round(v / n, 4) for k, v in contrib.items()},
        "seedling_stage": seedling_stage,
        "known_stage": seedling_stage in stages,
        "engine": meta["model_name"],
    }
