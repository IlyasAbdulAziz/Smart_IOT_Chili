"""
Ubah irrigation_model_bundle.joblib menjadi irrigation_model.json.

Kenapa perlu: file .joblib hanya bisa dibuka oleh versi scikit-learn yang sama dengan
saat training. File .json berisi pohon keputusan yang sama persis, dan bisa dibaca
server tanpa scikit-learn sama sekali.

Cara pakai (jalankan di Google Colab yang sama dengan tempat training):
    !python konversi_model.py saved_models/irrigation_model_bundle.joblib
Lalu taruh irrigation_model_bundle.joblib dan irrigation_model.json di folder model/.
"""
import hashlib
import json
import sys
from pathlib import Path

import joblib


def konversi(joblib_path: Path) -> dict:
    bundle = joblib.load(joblib_path)
    pipe, meta = bundle["pipeline"], bundle["metadata"]
    pre, clf = pipe.named_steps["pre"], pipe.named_steps["clf"]
    if type(clf).__name__ != "RandomForestClassifier":
        raise SystemExit(f"Model {type(clf).__name__} belum didukung, konversi ini khusus RandomForest.")

    encoder, scaler = pre.named_transformers_["cat"], pre.named_transformers_["num"]
    siram = list(clf.classes_).index(1)
    trees = []
    for est in clf.estimators_:
        t = est.tree_
        value = t.value[:, 0, :]
        trees.append({
            "feature": t.feature.tolist(),      # -2 berarti daun
            "threshold": t.threshold.tolist(),
            "left": t.children_left.tolist(),
            "right": t.children_right.tolist(),
            "p": (value[:, siram] / value.sum(axis=1)).tolist(),  # peluang SIRAM di tiap simpul
        })
    return {
        "metadata": meta,
        "source_sha256": hashlib.sha256(joblib_path.read_bytes()).hexdigest(),
        "stages": encoder.categories_[0].tolist(),
        "mean": scaler.mean_.tolist(),    # urutan: MOI, temp, humidity
        "scale": scaler.scale_.tolist(),
        "trees": trees,
    }


if __name__ == "__main__":
    sumber = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).with_name("irrigation_model_bundle.joblib")
    hasil = konversi(sumber)
    tujuan = sumber.with_name("irrigation_model.json")
    tujuan.write_text(json.dumps(hasil), encoding="utf-8")
    print(f"OK: {tujuan} ({tujuan.stat().st_size / 1024:.0f} KB, {len(hasil['trees'])} pohon)")
