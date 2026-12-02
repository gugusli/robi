"""
config.py — Configuración docente de Robi + estado de mute compartido.

Configuración (config.json, editable por la docente desde el panel docente):
  - actividades_por_sesion: cuántas actividades por sesión (default 5)
  - limite_sesiones_diarias: 0 = sin límite, 1..3 = tope por día por chico
  - velocidad_tts: ajuste de velocidad de voz Helena
      (0 = normal, -2 = infantil/lenta, -3 = muy lenta)
  - ngrok: True si se quiere túnel HTTPS externo (demo), False en aula

El mute se guarda en mute.json para que main.py (voz) y robi_web.py (frontend)
compartan el mismo estado sin depender de la memoria del proceso.
"""

import json
import os
import tempfile

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

CONFIG_PATH = os.path.join(BASE_DIR, "config.json")
MUTE_PATH   = os.path.join(BASE_DIR, "mute.json")
CONTROL_DOCENTE_PATH = os.path.join(tempfile.gettempdir(), "robi_control_docente.json")

CONFIG_DEFAULT = {
    "actividades_por_sesion": 5,
    "limite_sesiones_diarias": 0,
    "velocidad_tts": 0,
    "ngrok": False,
}


# ── Configuración ─────────────────────────────────────────────────────────────

def cargar_config():
    """Devuelve la config actual, completando valores faltantes con default."""
    datos = {}
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            datos = json.load(f)
    except Exception:
        pass
    config = dict(CONFIG_DEFAULT)
    for k in CONFIG_DEFAULT:
        if k in datos:
            config[k] = datos[k]
    return config


def guardar_config(config):
    """Escribe config.json de forma atómica."""
    tmp = CONFIG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(config, f, ensure_ascii=False, indent=2)
    os.replace(tmp, CONFIG_PATH)


def _leer_json(ruta, default):
    try:
        with open(ruta, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _escribir_json(ruta, datos):
    tmp = ruta + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(datos, f, ensure_ascii=False)
        os.replace(tmp, ruta)
    except OSError:
        with open(ruta, "w", encoding="utf-8") as f:
            json.dump(datos, f, ensure_ascii=False)
        try:
            os.remove(tmp)
        except OSError:
            pass


def esta_muteado():
    """True si la docente silenció a Robi (se comparte entre procesos)."""
    return bool(_leer_json(MUTE_PATH, {"muted": False}).get("muted", False))


def guardar_mute(muted):
    """Guarda el estado de mute para que main.py lo respete."""
    _escribir_json(MUTE_PATH, {"muted": bool(muted)})
