#!/usr/bin/env python3
# ─────────────────────────────────────────────────────────────────────────────
# robi_web.py  —  SERVIDOR VISUAL DE ROBI  (pieza NUEVA, separada del core)
# ─────────────────────────────────────────────────────────────────────────────
#
# ESTE ARCHIVO ES NUEVO. No modifica estado.py, main.py, ai.py, voz.py ni
# memoria.py. Solo los IMPORTA para reutilizar su lógica sin tocarlos.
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
# TODO integración con backend (main.py en producción):
#   Hoy, este servidor mantiene su propia instancia de RobiEstado para que la
#   pantalla se pueda probar y demostrar sin necesidad de voz.py. En
#   producción, el estado lo debe controlar main.py (que escucha al chico
#   por voz y avanza la actividad). Para esa etapa futura hay dos caminos:
#     (a) Que main.py escriba el estado actual a un archivo JSON compartido
#         (ej. /tmp/robi_estado.json) que este Flask lea en cada /api/estado.
#     (b) Que main.py levante este mismo Flask dentro de su proceso y
#         comparta la instancia de RobiEstado directamente.
#   Mientras tanto, los endpoints /api/demo/* permiten simular manualmente
#   las transiciones que haría main.py al escuchar al chico.
# ─────────────────────────────────────────────────────────────────────────────

import json
import os
import random
from flask import Flask, jsonify, render_template, request, Response

# Reutilizamos helpers de main.py sin tocarlo.
# main.py tiene `if __name__ == "__main__":` así que importar es seguro.
from main import _cargar_todas_las_actividades, _filtrar_por_grupo, ESTADO_ACTUAL_PATH
from estado import RobiEstado, Modo

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
NOMBRE_PENDIENTE_PATH = os.path.join(BASE_DIR, "nombre_pendiente.json")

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
    if os.path.isfile(ESTADO_ACTUAL_PATH):
        try:
            with open(ESTADO_ACTUAL_PATH, "r", encoding="utf-8") as f:
                datos = json.load(f)
            return jsonify(datos)
        except Exception as e:
            # Archivo corrupto o a medio escribir: caer al estado de espera.
            print(f"[Warning] No se pudo leer estado_actual.json: {e}")

    return jsonify({"modo": "ESPERANDO"})


@app.route("/api/iniciar", methods=["POST"])
def api_iniciar():
    """Recibe el nombre del chico desde el formulario web y lo escribe
    en nombre_pendiente.json con escritura atómica para que main.py lo lea."""
    data = request.get_json(force=True, silent=True) or {}
    nombre = (data.get("nombre") or "").strip()
    if not nombre:
        return jsonify({"error": "nombre vacío"}), 400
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
    ruta = os.path.join(BASE_DIR, "respuesta_pendiente.json")
    tmp  = ruta + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"respuesta": respuesta}, f, ensure_ascii=False)
        os.replace(tmp, ruta)
    except OSError:
        with open(ruta, "w", encoding="utf-8") as f:
            json.dump({"respuesta": respuesta}, f, ensure_ascii=False)
    return jsonify({"ok": True})


# ─────────────────────────────────────────────────────────────────────────────
# Rutas — DEMO (para probar la pantalla sin voz.py)
# ─────────────────────────────────────────────────────────────────────────────
# Estos endpoints existen SOLO para que la docente o un dev puedan disparar
# las transiciones que en producción haría main.py al escuchar al chico.
# NO son parte del contrato visual: el frontend no los usa para decidir nada.
# ─────────────────────────────────────────────────────────────────────────────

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
    return jsonify({"resultado": resultado, "estado": _estado_demo.serializar()})


@app.route("/api/demo/avanzar", methods=["POST"])
def demo_avanzar():
    """
    Fuerza el avance a la siguiente actividad. Útil para probar FINALIZAR.
    """
    _estado_demo.avanzar_actividad()
    return jsonify({"estado": _estado_demo.serializar()})


@app.route("/api/demo/reiniciar", methods=["POST"])
def demo_reiniciar():
    """
    Reinicia el estado de demo con un nuevo set de actividades.
    Body opcional: {"grupo": "A" | "B" | "C"}
    """
    global _estado_demo
    data = request.get_json(force=True, silent=True) or {}
    grupo = data.get("grupo", "B")
    _estado_demo = _construir_estado_demo(grupo)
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
    return jsonify({"estado": _estado_demo.serializar()})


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
    # M
    "mama":       "👩",
    "mesa":       "🪑",
    "mono":       "🐵",
    "mariposa":   "🦋",
    "murcielago": "🦇",
    # P
    "perro":      "🐶",
    "pelota":     "⚽",
    "pato":       "🦆",
    "puerta":     "🚪",
    "princesa":   "👸",
    # S
    "sol":        "☀️",
    "silla":      "🪑",
    "sapo":       "🐸",
    "semilla":    "🌱",
    "serpiente":  "🐍",
    # T
    "tren":       "🚂",
    "taza":       "☕",
    "topo":       "🕳️",
    "tortuga":    "🐢",
    "telescopio": "🔭",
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

    ruta_png = os.path.join(IMAGENES_DIR, f"{palabra}.png")
    if os.path.isfile(ruta_png):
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
    # 0.0.0.0 permite conexiones desde la red local (ej: celular en el mismo WiFi).
    # Para acceder desde el celular, usar la IP local de esta PC (ej: http://192.168.x.x:5001)
    app.run(host="0.0.0.0", port=5001, debug=False)
