#!/usr/bin/env python3
# ─────────────────────────────────────────────────────────────────────────────
# robi_web.py  —  SERVIDOR VISUAL DE ROBI  (pieza NUEVA, separada del core)
# ─────────────────────────────────────────────────────────────────────────────
#
# El servidor web sirve la interfaz y comunica los controles docentes al
# proceso principal durante las sesiones reales.
#
# Rol:
#   Servir la pantalla que mira el chico mientras Robi (main.py + voz.py)
#   maneja la interacción por voz en la misma notebook.
#
# Arquitectura (confirmada en el prompt de diseño):
#   - Todo corre local en la misma máquina (no hay red/telefono todavía).
#   - El frontend consulta por polling al endpoint /api/estado.
#   - El frontend NO decide nada: solo refleja el estado que le llega.
#
# Integración con main.py:
#   Al iniciar la aplicación con main.py, el estado real se comparte mediante
#   el archivo temporal estado_actual.json. Los controles de letra y grupo del
#   panel docente se envían a main.py durante las sesiones activas; los
#   endpoints /api/demo/* siguen simulando estados cuando se usa la demo web
#   aislada.
# ─────────────────────────────────────────────────────────────────────────────

import json
import os
import random
import uuid
from flask import Flask, jsonify, render_template, request, Response

# Reutilizamos helpers de main.py sin tocarlo.
# main.py tiene `if __name__ == "__main__":` así que importar es seguro.
from main import (
    ESTADO_ACTUAL_PATH, NOMBRE_PENDIENTE_PATH, _cargar_todas_las_actividades,
    _filtrar_por_grupo, _normalizar_nombre_sesion,
)
from estado import RobiEstado, Modo
import config

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def _host_servidor_web():
    muestra_local = os.getenv("ROBI_MUESTRA_LOCAL", "").strip().lower() in {
        "1", "true", "yes", "si", "sí"
    }
    return "127.0.0.1" if muestra_local else "0.0.0.0"


app = Flask(
    __name__,
    template_folder=os.path.join(BASE_DIR, "templates"),
)

# ─────────────────────────────────────────────────────────────────────────────
# Contrato de datos que el frontend necesita.
# Documentado acá explícitamente para que sea parte del código, no implícito.
# ─────────────────────────────────────────────────────────────────────────────
#
# GET /api/estado  →  200 OK
# {
#   "modo":               "PRESENTAR | PREGUNTAR | ALENTAR | AYUDAR | REVELAR | FINALIZAR",
#   "letra_foco":         "L",                         # letra que se trabaja
#   "palabra":            "luna",                      # palabra completa
#   "palabra_incompleta": "_una",                      # lo que ve el chico
#   "imagen":             "luna.png",                  # nombre de archivo
#   "grupo":              "A | B | C",                 # grupo pedagógico
#   "pista":              "...",                       # solo relevante en AYUDAR
#   "robi_dice":          "¡Hola! Soy ROBI",           # texto que Robi está diciendo ahora (burbuja)
#   "hablando":           false,                       # Robi está reproduciendo el TTS (boca)
#   "escuchando":         false,                       # True mientras escucha al chico
#   "modo_texto":         false                        # True si se usa input de texto web
# }
#
# (campos opcionales para depuración/demo — el frontend no los necesita):
# {
#   "intentos_fallidos":  0,
#   "max_intentos":       3,
#   "actividad_id":       "l_luna_01",
#   "total_actividades":  5,
#   "actividad_idx":      0
# }
# ─────────────────────────────────────────────────────────────────────────────


# ─────────────────────────────────────────────────────────────────────────────
# Estado de demostración (ver TODO de integración más arriba)
# ─────────────────────────────────────────────────────────────────────────────

def _construir_estado_demo(grupo="B"):
    """
    Construye un RobiEstado con un set de actividades del banco cargado,
    filtrado por grupo. Reutiliza helpers de main.py: NO duplica la lógica
    de filtrado ni de carga de actividades.
    """
    todas = _cargar_todas_las_actividades()
    filtradas = _filtrar_por_grupo(todas, grupo)
    # Tomar hasta 5 para que la demo no sea larguísima
    seleccion = random.sample(filtradas, min(5, len(filtradas)))
    return RobiEstado(actividades=seleccion, grupo=grupo, actividad_actual_idx=0)


# Estado global del servidor de demo. En producción esto vendría de main.py
# vía estado_actual.json. Ver GET /api/estado más abajo.
_estado_demo = _construir_estado_demo("B")


def _sincronizar_estado_demo():
    """Escribe _estado_demo en estado_actual.json para que el frontend lo vea."""
    tmp = ESTADO_ACTUAL_PATH + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_estado_demo.serializar(), f, ensure_ascii=False)
        os.replace(tmp, ESTADO_ACTUAL_PATH)
    except OSError:
        with open(ESTADO_ACTUAL_PATH, "w", encoding="utf-8") as f:
            json.dump(_estado_demo.serializar(), f, ensure_ascii=False)
        try:
            os.remove(tmp)
        except OSError:
            pass


# ─────────────────────────────────────────────────────────────────────────────
# Rutas — frontend
# ─────────────────────────────────────────────────────────────────────────────

@app.route("/")
def index():
    """Sirve la pantalla que mira el chico."""
    return render_template("robi.html")


@app.route("/api/estado")
def api_estado():
    """
    Contrato de datos para el frontend. Polling simple, JSON.
    El frontend nunca escribe acá: solo lee.

    Prioridad:
      1. Si existe estado_actual.json (escrito por main.py en cada paso),
         devuelve ese contenido — es el estado real de una sesión en curso.
      2. Si no existe, devuelve {"modo": "ESPERANDO"} para que el frontend
         mantenga la pantalla de bienvenida visible.
    """
    muted = config.esta_muteado()
    if os.path.isfile(ESTADO_ACTUAL_PATH):
        try:
            with open(ESTADO_ACTUAL_PATH, "r", encoding="utf-8") as f:
                datos = json.load(f)
            return jsonify({**datos, "muted": muted})
        except Exception as e:
            # Archivo corrupto o a medio escribir: caer al estado de espera.
            print(f"[Warning] No se pudo leer estado_actual.json: {e}")

    if muted:
        return jsonify({"modo": "ESPERANDO", "muted": True})
    return jsonify({"modo": "ESPERANDO"})


@app.route("/api/iniciar", methods=["POST"])
def api_iniciar():
    """Recibe el nombre del chico desde el formulario web y lo escribe
    en nombre_pendiente.json con escritura atómica para que main.py lo lea."""
    data = request.get_json(force=True, silent=True)
    nombre = _normalizar_nombre_sesion(data.get("nombre")) if isinstance(data, dict) else ""
    if not nombre:
        return jsonify({"error": "Escribí un nombre con letras para empezar."}), 400
    tmp_path = NOMBRE_PENDIENTE_PATH + ".tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump({"nombre": nombre}, f, ensure_ascii=False)
        os.replace(tmp_path, NOMBRE_PENDIENTE_PATH)
    except Exception as e:
        return jsonify({"error": f"Error al guardar: {e}"}), 500
    return jsonify({"ok": True})


@app.route("/api/responder", methods=["POST"])
def api_responder():
    """Recibe la respuesta del chico desde el campo de texto web (modo --texto)."""
    data = request.get_json(force=True, silent=True) or {}
    respuesta = (data.get("respuesta") or "").strip()
    estado = _leer_estado_actual()
    if estado and estado.get("sesion_real"):
        turno_activo = estado.get("turno_respuesta_id")
        control = _leer_control_docente_pendiente()
        if (
            estado.get("modo") in ("ESPERANDO", "FINALIZAR")
            or not estado.get("escuchando")
            or not turno_activo
            or data.get("turno_respuesta_id") != turno_activo
            or (control and control.get("accion") == "finalizar")
        ):
            return jsonify({"error": "La pregunta ya no está activa."}), 409
    ruta = os.path.join(BASE_DIR, "respuesta_pendiente.json")
    tmp  = ruta + ".tmp"
    respuesta_pendiente = {
        "respuesta": respuesta,
        "turno_respuesta_id": data.get("turno_respuesta_id"),
    }
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(respuesta_pendiente, f, ensure_ascii=False)
        os.replace(tmp, ruta)
    except OSError:
        with open(ruta, "w", encoding="utf-8") as f:
            json.dump(respuesta_pendiente, f, ensure_ascii=False)
    return jsonify({"ok": True})


# ─────────────────────────────────────────────────────────────────────────────
# Rutas — alumnos y panel docente
# ─────────────────────────────────────────────────────────────────────────────

SESIONES_DIR = os.path.join(BASE_DIR, "sesiones")


def _listar_alumnos():
    """Lee todas las sesiones guardadas en sesiones/ y arma el resumen por alumno."""
    alumnos = []
    if not os.path.isdir(SESIONES_DIR):
        return alumnos
    for f in sorted(os.listdir(SESIONES_DIR)):
        if not f.endswith(".json"):
            continue
        try:
            with open(os.path.join(SESIONES_DIR, f), "r", encoding="utf-8") as fh:
                datos = json.load(fh)
            alumnos.append({
                "nombre": datos.get("nombre", f[:-5]),
                "grupo": datos.get("grupo", ""),
                "ultima_sesion": datos.get("ultima_sesion", ""),
                "stats": datos.get("stats", {}),
                "sesiones_por_dia": datos.get("sesiones_por_dia", {}),
            })
        except Exception:
            continue
    return alumnos


@app.route("/api/alumnos")
def api_alumnos():
    """Lista de alumnos con grupo asignado (la pantalla de bienvenida del chico
    muestra la lista con fotos en vez de pedir que tipee el nombre)."""
    return jsonify({"alumnos": _listar_alumnos()})


@app.route("/api/docente/alumnos")
def api_docente_alumnos():
    """Resumen por alumno para el panel docente: grupo, sesiones por día,
    aciertos/fallos/revelados y detalle por letra."""
    return jsonify({"alumnos": _listar_alumnos()})


@app.route("/api/docente/alumnos/<nombre>/grupo", methods=["POST"])
def api_docente_set_grupo(nombre):
    """La docente asigna el grupo pedagógico (A/B/C) de un alumno."""
    data = request.get_json(force=True, silent=True) or {}
    grupo = (data.get("grupo") or "").upper()
    if grupo not in ("A", "B", "C"):
        return jsonify({"error": "grupo inválido"}), 400
    nombre_limpio = "".join(c for c in nombre if c.isalnum() or c == " ")[:20].strip()
    if not nombre_limpio:
        return jsonify({"error": "nombre inválido"}), 400
    from memoria import cargar_sesion, guardar_sesion
    sesion = cargar_sesion(nombre_limpio) or {"nombre": nombre_limpio}
    sesion["grupo"] = grupo
    guardar_sesion(nombre_limpio, sesion)
    return jsonify({"ok": True, "grupo": grupo})


@app.route("/api/config", methods=["GET"])
def api_config_get():
    """Configuración docente actual."""
    return jsonify(config.cargar_config())


@app.route("/api/config", methods=["POST"])
def api_config_set():
    """Guarda la configuración docente (actividades por sesión, límite diario,
    velocidad de voz, ngrok). Se aplica en la próxima sesión."""
    data = request.get_json(force=True, silent=True) or {}
    cfg = config.cargar_config()
    for k in config.CONFIG_DEFAULT:
        if k in data:
            cfg[k] = data[k]
    try:
        cfg["actividades_por_sesion"] = max(1, min(10, int(cfg["actividades_por_sesion"])))
        cfg["limite_sesiones_diarias"] = max(0, min(10, int(cfg["limite_sesiones_diarias"])))
        cfg["velocidad_tts"] = max(-3, min(3, int(cfg["velocidad_tts"])))
        cfg["ngrok"] = bool(cfg["ngrok"])
    except (TypeError, ValueError):
        return jsonify({"error": "valores inválidos"}), 400
    config.guardar_config(cfg)
    return jsonify(cfg)


# ─────────────────────────────────────────────────────────────────────────────
# Rutas — DEMO y controles del panel docente
# ─────────────────────────────────────────────────────────────────────────────
# En modo demo estos endpoints permiten simular transiciones sin voz.py.
# Durante una sesión real, los controles de letra/grupo se reenvían
# al proceso main.py para que cambie la actividad activa.
# ─────────────────────────────────────────────────────────────────────────────

def _estado_sesion_en_vivo():
    """Devuelve el estado compartido por main.py durante una sesión real."""
    estado = _leer_estado_actual()
    if not estado:
        return None
    if estado.get("sesion_real") and estado.get("modo") not in ("ESPERANDO", "FINALIZAR"):
        return estado
    return None


def _leer_estado_actual():
    try:
        with open(ESTADO_ACTUAL_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _leer_control_docente_pendiente():
    for ruta in (config.CONTROL_DOCENTE_PATH, config.CONTROL_DOCENTE_PATH + ".tomado"):
        try:
            with open(ruta, "r", encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            continue
    return None


def _encolar_control_docente(letra, grupo):
    """Pasa una selección del panel al proceso main.py de forma atómica."""
    ruta = config.CONTROL_DOCENTE_PATH
    control_id = uuid.uuid4().hex
    temporal = f"{ruta}.{control_id}.tmp"
    try:
        with open(temporal, "w", encoding="utf-8") as f:
            json.dump(
                {"letra": letra, "grupo": grupo, "control_id": control_id},
                f,
                ensure_ascii=False,
            )
        os.replace(temporal, ruta)
    finally:
        try:
            os.remove(temporal)
        except FileNotFoundError:
            pass
    return control_id


def _encolar_finalizacion_docente():
    """Pide al proceso principal cerrar la interacción sin evaluar respuesta."""
    ruta = config.CONTROL_DOCENTE_PATH
    control_id = uuid.uuid4().hex
    temporal = f"{ruta}.{control_id}.tmp"
    try:
        with open(temporal, "w", encoding="utf-8") as f:
            json.dump({"accion": "finalizar", "control_id": control_id}, f)
        os.replace(temporal, ruta)
    finally:
        try:
            os.remove(temporal)
        except FileNotFoundError:
            pass
    return control_id


@app.route("/api/docente/finalizar", methods=["POST"])
def api_docente_finalizar():
    """Finaliza la interacción activa sin alterar el historial pedagógico."""
    if not _estado_sesion_en_vivo():
        return jsonify({"error": "No hay una interacción activa."}), 409

    ruta_respuesta = os.path.join(BASE_DIR, "respuesta_pendiente.json")
    try:
        os.remove(ruta_respuesta)
    except FileNotFoundError:
        pass
    except OSError as e:
        return jsonify({"error": f"No se pudo limpiar la respuesta pendiente: {e}"}), 500

    control_id = _encolar_finalizacion_docente()
    return jsonify({"ok": True, "pendiente": True, "control_id": control_id})


def _hay_actividades(letra, grupo):
    return any(
        actividad.get("letra_foco", "").upper() == letra
        and grupo in actividad.get("grupo_objetivo", [])
        for actividad in _cargar_todas_las_actividades()
    )

@app.route("/api/demo/responder", methods=["POST"])
def demo_responder():
    """
    Simula que el chico dijo algo. Llama a estado.evaluar_respuesta()
    (método existente de estado.py — no duplica lógica).
    Body: {"respuesta": "l"}
    """
    data = request.get_json(force=True, silent=True) or {}
    respuesta = data.get("respuesta", "")
    resultado = _estado_demo.evaluar_respuesta(respuesta)
    _sincronizar_estado_demo()
    return jsonify({"resultado": resultado, "estado": _estado_demo.serializar()})


@app.route("/api/demo/avanzar", methods=["POST"])
def demo_avanzar():
    """
    Fuerza el avance a la siguiente actividad. Útil para probar FINALIZAR.
    """
    _estado_demo.avanzar_actividad()
    _sincronizar_estado_demo()
    return jsonify({"estado": _estado_demo.serializar()})


@app.route("/api/demo/reiniciar", methods=["POST"])
def demo_reiniciar():
    """
    Reinicia el estado de demo con un nuevo set de actividades.
    Body opcional: {"grupo": "A" | "B" | "C", "letra": "L"}
    """
    global _estado_demo
    data = request.get_json(force=True, silent=True) or {}
    grupo = str(data.get("grupo", "B")).upper()
    letra = str(data.get("letra", "")).strip().upper()
    if grupo not in ("A", "B", "C"):
        return jsonify({"error": "grupo inválido"}), 400
    if letra:
        _estado_demo = _construir_estado_demo_letra(letra, grupo)
    else:
        _estado_demo = _construir_estado_demo(grupo)
    _sincronizar_estado_demo()
    return jsonify({"estado": _estado_demo.serializar()})


@app.route("/api/demo/set-modo", methods=["POST"])
def demo_set_modo():
    """
    Salta directamente a un modo (solo para inspección visual de la UI).
    Body: {"modo": "ALENTAR"}
    No altera intentos ni historial.
    """
    data = request.get_json(force=True, silent=True) or {}
    modo_str = data.get("modo", "").upper()
    try:
        _estado_demo.modo = Modo(modo_str)
    except ValueError:
        return jsonify({"error": f"Modo inválido: {modo_str}"}), 400
    _sincronizar_estado_demo()
    return jsonify({"estado": _estado_demo.serializar()})


# ─────────────────────────────────────────────────────────────────────────────
# Rutas — DOCENTE (toolbar)
# ─────────────────────────────────────────────────────────────────────────────

def _construir_estado_demo_letra(letra, grupo="B"):
    """Construye un RobiEstado con actividades filtradas por letra y grupo."""
    todas = _cargar_todas_las_actividades()
    # Filtrar por letra
    de_letra = [a for a in todas if a.get("letra_foco", "").upper() == letra.upper()]
    if not de_letra:
        de_letra = todas
    filtradas = _filtrar_por_grupo(de_letra, grupo)
    seleccion = random.sample(filtradas, min(5, len(filtradas)))
    return RobiEstado(actividades=seleccion, grupo=grupo, actividad_actual_idx=0)


@app.route("/api/demo/set-letra", methods=["POST"])
def demo_set_letra():
    """
    Cambia las actividades filtrando por letra foco.
    Body: {"letra": "L", "grupo": "B"}
    """
    global _estado_demo
    data = request.get_json(force=True, silent=True) or {}
    letra = (data.get("letra") or "L").upper()
    estado_activo = _estado_sesion_en_vivo()
    if estado_activo:
        grupo = (data.get("grupo") or estado_activo.get("grupo") or "C").upper()
        if grupo not in ("A", "B", "C") or not _hay_actividades(letra, grupo):
            return jsonify({"error": "No hay actividades para esa letra y grupo."}), 400
        control_id = _encolar_control_docente(letra, grupo)
        return jsonify({
            "ok": True,
            "pendiente": True,
            "control_id": control_id,
            "letra": letra,
            "grupo": grupo,
        })

    grupo = (data.get("grupo") or _estado_demo.grupo).upper()
    _estado_demo = _construir_estado_demo_letra(letra, grupo)
    _sincronizar_estado_demo()
    return jsonify({"estado": _estado_demo.serializar()})


@app.route("/api/demo/set-grupo", methods=["POST"])
def demo_set_grupo():
    """
    Cambia el grupo pedagógico y reconstruye actividades.
    Body: {"grupo": "A"}
    """
    global _estado_demo
    data = request.get_json(force=True, silent=True) or {}
    grupo = (data.get("grupo") or "B").upper()
    estado_activo = _estado_sesion_en_vivo()
    if estado_activo:
        letra = str(
            data.get("letra") or estado_activo.get("letra_foco") or "L"
        ).upper()
        if grupo not in ("A", "B", "C") or not _hay_actividades(letra, grupo):
            return jsonify({"error": "No hay actividades para esa letra y grupo."}), 400
        control_id = _encolar_control_docente(letra, grupo)
        return jsonify({
            "ok": True,
            "pendiente": True,
            "control_id": control_id,
            "letra": letra,
            "grupo": grupo,
        })

    # Aplicar juntas la letra y el grupo elegidos en la barra.
    letra = str(
        data.get("letra")
        or (_estado_demo.actividad_actual() or {}).get("letra_foco")
        or "L"
    ).upper()
    _estado_demo = _construir_estado_demo_letra(letra, grupo)
    _sincronizar_estado_demo()
    return jsonify({"estado": _estado_demo.serializar()})


# ─────────────────────────────────────────────────────────────────────────────
# Rutas — mute / sonido
# ─────────────────────────────────────────────────────────────────────────────
# El mute se guarda en mute.json (vía config.py) para que main.py/voz.py y el
# frontend compartan el mismo estado sin depender de la memoria del proceso.


@app.route("/api/mute", methods=["POST"])
def api_mute():
    """Recibe el estado de mute desde el frontend."""
    data = request.get_json(force=True, silent=True) or {}
    config.guardar_mute(data.get("muted", False))
    return jsonify({"muted": config.esta_muteado()})


@app.route("/api/mute", methods=["GET"])
def api_mute_get():
    """Devuelve el estado actual de mute."""
    return jsonify({"muted": config.esta_muteado()})


# ─────────────────────────────────────────────────────────────────────────────
# Rutas — panel docente
# ─────────────────────────────────────────────────────────────────────────────

@app.route("/docente")
def docente():
    """Panel de la docente: progreso por alumno y configuración de Robi."""
    return render_template("docente.html")


# ─────────────────────────────────────────────────────────────────────────────
# Rutas — imágenes
# ─────────────────────────────────────────────────────────────────────────────

# Mapeo palabra → emoji para servir como "imagen" cuando no existe el PNG real.
# TODO: cuando el equipo entregue los PNG reales de cada palabra, dejarlos en
# /home/z/my-project/robi/Robi/actividades/imagenes/ y este endpoint los
# servirá directamente; el fallback SVG con emoji queda solo como red de
# seguridad.
EMOJI_POR_PALABRA = {
    # L
    "luna":       "🌙",
    "llave":      "🔑",
    "libro":      "📖",
    "lapiz":      "✏️",
    "lagartija":  "🦎",
    "leche":      "🥛",
    "luz":        "💡",
    # M
    "mama":       "👩",
    "mar":        "🌊",
    "mariposa":   "🦋",
    "mesa":       "🍽️",
    "mono":       "🐵",
    "murcielago": "🦇",
    # P
    "perro":      "🐶",
    "pelota":     "⚽",
    "pato":       "🦆",
    "pez":        "🐟",
    "puerta":     "🚪",
    "pared":       "🧱",
    "princesa":   "👸",
    # S
    "sol":        "☀️",
    "silla":      "🪑",
    "sapo":       "🐸",
    "semilla":    "🌱",
    "serpiente":  "🐍",
    # T
    "tambor":     "🥁",
    "taza":       "☕",
    "telescopio": "🔭",
    "topo":       "🕳️",
    "tortuga":    "🐢",
    "tractor":    "🚜",
    "tren":       "🚂",
    # A
    "abeja":       "🐝",
    "agua":        "💧",
    "ambulancia":  "🚑",
    "arbol":       "🌳",
    "avion":       "✈️",
    # B
    "barco":       "🚢",
    "boca":        "👄",
    "bolsa":       "👜",
    "bombero":     "🚒",
    # C
    "caballo":     "🐴",
    "cama":        "🛏️",
    "casa":        "🏠",
    "cocodrilo":   "🐊",
    "cesped":      "🌿",
    "conejo":      "🐰",
    # D
    "dado":        "🎲",
    "dedo":        "👆",
    "diente":      "🦷",
    "dinosaurio":  "🦕",
    "dulce":       "🍬",
    # E
    "elefante":    "🐘",
    "escalera":    "🪜",
    "escorpion":   "🦂",
    "espejo":      "🪞",
    "estrella":    "⭐",
    # F
    "fantasma":    "👻",
    "flor":        "🌸",
    "foca":        "🦭",
    "frutilla":    "🍓",
    "fuego":       "🔥",
    # G
    "gallina":     "🐔",
    "gato":        "🐱",
    "girasol":     "🌻",
    "globo":       "🎈",
    "gorila":      "🦍",
    # H
    "helado":      "🍦",
    "helicoptero": "🚁",
    "hoja":        "🍃",
    "hormiga":     "🐜",
    "huevo":       "🥚",
    # I
    "iglesia":     "⛪",
    "iman":        "🧲",
    "insecto":     "🐞",
    "instrumento": "🎸",
    "isla":        "🏝️",
    # J
    "jabon":       "🧼",
    "jardin":      "🌷",
    "jirafa":      "🦒",
    "jugador":     "⚽",
    "jugo":        "🧃",
    # K
    "karate":      "🥋",
    "kayak":       "🛶",
    "kiwi":        "🥝",
    "koala":       "🐨",
    # N
    "naranja":     "🍊",
    "nariz":       "👃",
    "nave":        "🚀",
    "nido":        "🪺",
    "nieve":       "❄️",
    "noche":       "🌃",
    "nube":        "☁️",
    # O
    "ojo":         "👁️",
    "oruga":       "🐛",
    "oso":         "🐻",
    "oveja":       "🐑",
    # Q
    "quena":       "🪈",
    "queso":       "🧀",
    "quincho":     "🏡",
    "quiosco":     "🏪",
    # R
    "rana":        "🐸",
    "red":         "🕸️",
    "reloj":       "⏰",
    "robot":       "🤖",
    "ropa":        "👕",
    "rueda":       "🛞",
    # U
    "uniforme":    "🎽",
    "universo":    "🌌",
    "uno":         "1️⃣",
    "urraca":      "🐦",
    "uva":         "🍇",
    # V
    "vaca":        "🐄",
    "velociraptor":"🦖",
    "ventana":     "🪟",
    "violin":      "🎻",
    "volcan":      "🌋",
    # W
    "waffle":      "🧇",
    "wagon":       "🚃",
    "western":     "🤠",
    "wifi":        "📶",
    # X
    "examen":      "📝",
    "xilofono":    "🎹",
    # Y
    "yaguarete":   "🐆",
    "yegua":       "🐎",
    "yogur":       "🥛",
    "yoyo":        "🪀",
    # Z
    "zanahoria":   "🥕",
    "zapato":      "👟",
    "zorro":       "🦊",
    # Ñ
    "ñandu":       "🐦",
    "ñato":        "👃",
    "ñoqui":       "🍝",
}

IMAGENES_DIR = os.path.join(BASE_DIR, "actividades", "imagenes")


@app.route("/api/imagen/<nombre>")
def api_imagen(nombre):
    """
    Devuelve la imagen de una palabra.
    1. Si existe el PNG real en actividades/imagenes/<nombre>, lo sirve.
    2. Si no, genera un SVG grande con el emoji correspondiente.
    """
    # Normalizar: "luna.png" → "luna"
    palabra = nombre.lower()
    if palabra.endswith(".png"):
        palabra = palabra[:-4]

    # Validar que el nombre no contenga separadores de path (path traversal)
    if os.sep in palabra or "/" in palabra or "\\" in palabra or ".." in palabra:
        return Response("Nombre inválido", status=400)

    ruta_png = os.path.join(IMAGENES_DIR, f"{palabra}.png")
    # Verificar que el archivo resuelto esté dentro de IMAGENES_DIR
    if os.path.isfile(ruta_png) and os.path.abspath(ruta_png).startswith(os.path.abspath(IMAGENES_DIR)):
        with open(ruta_png, "rb") as f:
            data = f.read()
        return Response(data, mimetype="image/png")

    emoji = EMOJI_POR_PALABRA.get(palabra, "❓")
    svg = _generar_svg_emoji(emoji, palabra)
    return Response(svg, mimetype="image/svg+xml")


def _generar_svg_emoji(emoji: str, palabra: str) -> str:
    """
    Genera un SVG cuadrado, colorido, con el emoji de la palabra al centro
    sobre un fondo circular con un color derivado del nombre de la palabra.
    """
    # Color de fondo derivado del hash del nombre (paleta viva)
    h = sum(ord(c) for c in palabra) % 6
    paleta = ["#FFD23F", "#FF6B6B", "#4ECDC4", "#A06CD5", "#06D6A0", "#FF9F1C"]
    fondo = paleta[h]

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 400" width="400" height="400">
  <defs>
    <radialGradient id="g" cx="50%" cy="40%" r="65%">
      <stop offset="0%" stop-color="#FFFFFF" stop-opacity="0.4"/>
      <stop offset="100%" stop-color="{fondo}" stop-opacity="1"/>
    </radialGradient>
  </defs>
  <circle cx="200" cy="200" r="190" fill="url(#g)" stroke="#FFFFFF" stroke-width="8"/>
  <text x="200" y="200" font-size="220" text-anchor="middle" dominant-baseline="central">{emoji}</text>
</svg>"""


# ─────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    app.run(host=_host_servidor_web(), port=5001, debug=False)
