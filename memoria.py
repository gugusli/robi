import json
import os
from datetime import datetime

SESIONES_DIR = os.path.join(os.path.dirname(__file__), "sesiones")


def _ruta_sesion(nombre):
    return os.path.join(SESIONES_DIR, f"{nombre.lower()}.json")


def cargar_sesion(nombre):
    ruta = _ruta_sesion(nombre)
    if not os.path.exists(ruta):
        return None
    try:
        with open(ruta, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def guardar_sesion(nombre, sesion_data):
    os.makedirs(SESIONES_DIR, exist_ok=True)
    sesion_data["ultima_sesion"] = datetime.now().isoformat()
    ruta = _ruta_sesion(nombre)
    tmp = ruta + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(sesion_data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, ruta)
