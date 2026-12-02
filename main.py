#!/usr/bin/env python3
"""
main.py — Loop principal de Robi para alfabetización inicial.
Levanta el servidor web en un hilo de fondo y abre el navegador
automáticamente en http://127.0.0.1:5001
"""

import argparse
import json
import os
import random
import threading
import time
import uuid
import webbrowser
from datetime import date
from dotenv import load_dotenv
from voz import Voz
from ai import llamar_llm
from estado import RobiEstado, Modo, MAX_INTENTOS_POR_GRUPO, _normalizar
from memoria import cargar_sesion, guardar_sesion
import config

BASE_DIR        = os.path.dirname(os.path.abspath(__file__))
ACTIVIDADES_DIR = os.path.join(BASE_DIR, "actividades")

# Archivos JSON de comunicación entre main.py y robi_web.py.
# Se colocan en el directorio temporal del sistema (fuera de OneDrive)
# para evitar que el cliente de OneDrive bloquee el archivo durante
# la escritura atómica y genere errores de "Permission denied".
import tempfile as _tempfile
_TMPDIR = _tempfile.gettempdir()
ESTADO_ACTUAL_PATH    = os.path.join(_TMPDIR, "robi_estado_actual.json")
NOMBRE_PENDIENTE_PATH = os.path.join(_TMPDIR, "robi_nombre_pendiente.json")
PUERTO_WEB = 5001


def _modo_muestra_local():
    return os.getenv("ROBI_MUESTRA_LOCAL", "").strip().lower() in {
        "1", "true", "yes", "si", "sí"
    }


# ──────────────────────────────────────────────────────────────────────
# Servidor web embebido
# ──────────────────────────────────────────────────────────────────────

def _iniciar_servidor_web(usar_ngrok=False, host="0.0.0.0"):
    """Levanta robi_web en un hilo daemon, abre el navegador y crea túnel ngrok."""
    import robi_web as _web

    if _modo_muestra_local():
        host = "127.0.0.1"
        usar_ngrok = False

    hilo = threading.Thread(
        target=lambda: _web.app.run(
            host=host, port=PUERTO_WEB,
            debug=False, use_reloader=False
        ),
        daemon=True,
    )
    hilo.start()

    # Túnel HTTPS con ngrok para acceso desde celular (solo si la docente
    # lo activó en la configuración; en el aula se usa la red Wi-Fi local).
    if usar_ngrok:
        try:
            from pyngrok import ngrok
            tunel = ngrok.connect(PUERTO_WEB, "http")
            url_publica = tunel.public_url
            print(f"\n{'='*50}")
            print(f"  URL para el celular (HTTPS):")
            print(f"  {url_publica}")
            print(f"{'='*50}\n")
        except Exception as e:
            print(f"[ngrok] No se pudo crear el túnel: {e}")
            print(f"  Acceso local: http://127.0.0.1:{PUERTO_WEB}")

    # Abrir navegador local
    threading.Timer(0.8, lambda: webbrowser.open(f"http://127.0.0.1:{PUERTO_WEB}")).start()
    print(f"Servidor web iniciado en http://127.0.0.1:{PUERTO_WEB}")

# ──────────────────────────────────────────────────────────────────────
# Helper: escritura atómica del estado visual compartido con robi_web.py
# ──────────────────────────────────────────────────────────────────────

def _guardar_estado(estado, hablando=None, modo=None):
    """Escribe estado_actual.json de forma atómica para que robi_web.py
    nunca lea un archivo a medio escribir.

    hablando (True/False): flag opcional para sincronizar la boca de Robi
    en la web con el TTS real. Si es None, el campo no se incluye y el
    frontend conserva el anterior (o usa robi_dice como fallback).
    """
    datos = estado.serializar()
    if modo is not None:
        datos["modo"] = modo
    datos["sesion_real"] = True
    turno_respuesta_id = getattr(estado, "turno_respuesta_id", None)
    if turno_respuesta_id:
        datos["turno_respuesta_id"] = turno_respuesta_id
    else:
        datos.pop("turno_respuesta_id", None)
    control_docente_id = getattr(estado, "control_docente_id", None)
    if control_docente_id:
        datos["control_docente_id"] = control_docente_id
    if hablando is not None:
        datos["hablando"] = bool(hablando)
    tmp_path = ESTADO_ACTUAL_PATH + ".tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(datos, f, ensure_ascii=False)
        try:
            os.replace(tmp_path, ESTADO_ACTUAL_PATH)
        except OSError:
            # OneDrive puede bloquear el rename; fallback: escribir directo
            with open(ESTADO_ACTUAL_PATH, "w", encoding="utf-8") as f:
                json.dump(datos, f, ensure_ascii=False)
            try:
                os.remove(tmp_path)
            except OSError:
                pass
    except Exception as e:
        print(f"[Warning] No se pudo escribir estado_actual.json: {e}")

# ──────────────────────────────────────────────────────────────────────
# Frases que no debería decir el LLM (meta-comentarios sobre el sistema)
# ──────────────────────────────────────────────────────────────────────
_FRASES_META = [
    "modo", "instrucción", "instrucciones", "regla", "reglas",
    "pregunta que se te indicó", "mensaje que recibiste",
    "no estás en el modo", "modo correcto",
]


def _tiene_meta_comentario(texto):
    t = texto.lower()
    return any(f in t for f in _FRASES_META)


def _mensaje_feedback_actividad(estado, modo, respuesta_llm=None):
    """
    Genera el texto de feedback para ALENTAR / AYUDAR / REVELAR.

    - Si respuesta_llm es una respuesta válida (no meta-comentario), la usa.
    - Si no (None, vacío o meta-comentario), usa un fallback determinista
      por modo.
    - En ALENTAR, si es la última actividad, no dice "a la siguiente".
    """
    if respuesta_llm and not _tiene_meta_comentario(respuesta_llm):
        # Si es la última actividad y el LLM dice "siguiente", ignorarlo y usar fallback
        es_ultima = estado.actividad_actual_idx == len(estado.actividades) - 1
        if es_ultima and any(p in respuesta_llm.lower() for p in ("siguiente", "próxima", "proxima")):
            respuesta_llm = None
        else:
            return respuesta_llm

    es_ultima = estado.actividad_actual_idx == len(estado.actividades) - 1

    if modo == Modo.ALENTAR:
        if es_ultima:
            return "¡Lo lograste! ¡Completaste todas las actividades!"
        return "¡Muy bien! ¡Vamos a la siguiente!"
    if modo == Modo.AYUDAR:
        return f"Casi. Pensá en esto: {estado.obtener_pista()}"
    if modo == Modo.REVELAR:
        actividad = estado.actividad_actual() or {}
        tipo = actividad.get("tipo", "completar_palabra")
        respuesta = estado.obtener_respuesta_correcta()
        if tipo == "silaba":
            return f"La sílaba es {respuesta}."
        if tipo == "palabra_completa":
            return f"La palabra es {respuesta}."
        if tipo == "discriminacion":
            correcta = next((o.get("etiqueta", respuesta) for o in actividad.get("opciones", []) if o.get("correcta")), respuesta)
            return f"La opción correcta es {correcta}."
        posicion = actividad.get("posicion_letra", "inicio")
        donde = {"inicio": "al inicio", "final": "al final", "medio": "en el medio"}.get(posicion, "")
        return f"La letra {respuesta} va {donde} de {actividad.get('palabra', '')}."
    return "Sigamos con la siguiente actividad."


def _aplicar_control_docente(estado, comando):
    """Aplica una selección del panel recibida mientras se espera respuesta."""
    if not isinstance(comando, dict):
        return False
    letra = str(comando.get("letra") or "").strip().upper()
    grupo = str(comando.get("grupo") or estado.grupo).strip().upper()
    if not letra or grupo not in ("A", "B", "C"):
        return False

    todas = _cargar_todas_las_actividades()
    por_letra = [a for a in todas if a.get("letra_foco", "").upper() == letra]
    candidatas = [a for a in por_letra if grupo in a.get("grupo_objetivo", [])]
    if not candidatas:
        print(f"[Docente] No hay actividades para letra {letra} en grupo {grupo}.")
        return False

    ya_hechas = {
        entrada.get("actividad_id")
        for entrada in estado.historial_qa
        if entrada.get("resultado") in ("CORRECTO", "REVELADO")
    }
    falladas = {
        entrada.get("actividad_id")
        for entrada in estado.historial_qa
        if entrada.get("resultado") == "INCORRECTO"
    }
    estado.actividades = _construir_plan_sesion(
        candidatas,
        ya_hechas,
        falladas,
        n=max(1, len(estado.actividades)),
        grupo=grupo,
    )
    estado.grupo = grupo
    estado.max_intentos = MAX_INTENTOS_POR_GRUPO[grupo]
    estado.actividad_actual_idx = 0
    estado.intentos_fallidos = 0
    estado.modo = Modo.PRESENTAR
    control_id = str(comando.get("control_id") or "").strip()
    if control_id:
        estado.control_docente_id = control_id
    print(f"[Docente] Actividad cambiada a letra {letra}, grupo {grupo}.")
    return True


def _resolver_grupo(sesion, nombre):
    """Usa el grupo persistido; a cada alumno sin grupo le asigna C."""
    grupo_guardado = (sesion or {}).get("grupo")
    grupo = str(grupo_guardado or "C").strip().upper()
    if grupo not in ("A", "B", "C"):
        grupo = "C"
    if not grupo_guardado:
        print(f"[INFO] Alumno nuevo '{nombre}'. Asignando grupo C.")
    return grupo


# ──────────────────────────────────────────────────────────────────────
# Carga del banco de actividades
# ──────────────────────────────────────────────────────────────────────

def _cargar_todas_las_actividades():
    """
    Lee todos los archivos JSON de actividades/ y devuelve una lista plana
    de actividades con todos sus campos originales.
    """
    actividades = []
    if not os.path.isdir(ACTIVIDADES_DIR):
        raise FileNotFoundError(
            f"No se encontró el directorio de actividades: {ACTIVIDADES_DIR}"
        )
    for nombre_archivo in sorted(os.listdir(ACTIVIDADES_DIR)):
        if not nombre_archivo.endswith(".json"):
            continue
        ruta = os.path.join(ACTIVIDADES_DIR, nombre_archivo)
        try:
            with open(ruta, "r", encoding="utf-8") as f:
                datos = json.load(f)
            actividades.extend(datos.get("actividades", []))
        except Exception as e:
            print(f"[Warning] No se pudo cargar {nombre_archivo}: {e}")
    return actividades


def _filtrar_por_grupo(actividades, grupo):
    """
    Devuelve solo las actividades cuyo campo grupo_objetivo incluye el grupo
    del chico. Si ninguna pasa el filtro, devuelve todas (fallback seguro).
    """
    filtradas = [a for a in actividades if grupo in a.get("grupo_objetivo", [])]
    if not filtradas:
        print(f"[Warning] No hay actividades para el grupo '{grupo}'. Usando todas.")
        return actividades
    return filtradas


def _seleccionar_actividades_para_sesion(actividades_grupo, ya_hechas, falladas=None, n=5, grupo=None):
    """
    Elige hasta n actividades con dos reglas pedagógicas:

    1. Prioridad por historial:
       - Primero las actividades que el chico FALLÓ en sesiones anteriores.
       - Después las que nunca hizo.
       - Si ya las hizo todas, reinicia el ciclo.

    2. Orden híbrido por dificultad:
       Fácil → Fácil → Medio → Medio → Desafío
       (aleatorio dentro de cada nivel; el Grupo C solo ve dificultad 1
       con palabras cortas preferidas, según el criterio de Báez).

    ya_hechas: set de ids completados. falladas: set de ids fallados.
    """
    falladas = set(falladas or [])

    ids_disponibles = [a for a in actividades_grupo if a["id"] not in ya_hechas]
    if not ids_disponibles:
        ids_disponibles = list(actividades_grupo)  # reiniciar ciclo

    # Separar prioridad (falladas) del resto, mezclar dentro de cada grupo
    prioridad = [a for a in ids_disponibles if a["id"] in falladas]
    resto     = [a for a in ids_disponibles if a["id"] not in falladas]
    random.shuffle(prioridad)
    random.shuffle(resto)
    candidatos = prioridad + resto

    niveles = {1: [], 2: [], 3: []}
    for a in candidatos:
        niveles.get(a.get("dificultad", 1), niveles[1]).append(a)

    # Grupo C: solo dificultad 1 (el filtro ya lo asegura) y palabras cortas
    if grupo == "C":
        niveles[1].sort(key=lambda a: len(a.get("palabra", "")))
        return niveles[1][:n]

    # Patrón híbrido: fácil, fácil, medio, medio, desafío (hasta cubrir n)
    seleccion = []
    plan = [1, 1, 2, 2, 3]
    for nivel in plan:
        if len(seleccion) >= n:
            break
        if niveles[nivel]:
            seleccion.append(niveles[nivel].pop(0))

    # Rellenar con lo que quede (en orden nivel 1 → 3)
    for nivel in (1, 2, 3):
        if len(seleccion) >= n:
            break
        seleccion.extend(niveles[nivel][: n - len(seleccion)])

    # Si por alguna razón queda corto, completar desde cualquier disponible
    usados = {a["id"] for a in seleccion}
    for a in candidatos:
        if len(seleccion) >= n:
            break
        if a["id"] not in usados:
            seleccion.append(a)
            usados.add(a["id"])

    return seleccion[:n]


# ──────────────────────────────────────────────────────────────────────
# Frases del chico que NO son respuestas (no cuentan como intento)
# ──────────────────────────────────────────────────────────────────────

_FRASES_NO_SE = [
    "no se", "no sé", "nose", "no lo se", "no lo sé", "no entiendo",
    "no entendi", "no me acuerdo", "no puedo", "no me sale",
]
_FRASES_REPETIR = [
    "repeti", "repetí", "repita", "otra vez", "que", "que?", "eh", "eh?",
    "como", "cómo", "no escuche", "no escuché", "no te escuche", "no oi",
]


def _clasificar_frase(texto):
    """Devuelve 'no_se', 'repetir' o None según lo que dijo el chico."""
    t = _normalizar(texto)
    if not t:
        return None
    import re
    t = re.sub(r"[^\w]+", " ", t).strip()
    for f in _FRASES_NO_SE:
        patron = re.escape(_normalizar(f)).replace("e", "e+")
        if re.fullmatch(patron, t):
            return "no_se"
    for f in _FRASES_REPETIR:
        f_norm = _normalizar(f)
        if t == f_norm or (f_norm in {"que", "como", "eh"} and re.fullmatch(r"(?:que|como|eh+)", t)):
            return "repetir"
    return None


def _respuesta_coincide_actividad(estado, texto):
    """Evita tratar una respuesta válida (p. ej. «que») como un comando verbal."""
    actividad = estado.actividad_actual() or {}
    respuestas = [
        estado.obtener_respuesta_correcta(),
        *actividad.get("variantes_validas", []),
        actividad.get("palabra", ""),
    ]
    respuestas.extend(
        opcion.get("etiqueta", "")
        for opcion in actividad.get("opciones", [])
        if opcion.get("correcta")
    )
    respuesta = _normalizar(texto)
    return bool(respuesta) and respuesta in {
        _normalizar(str(candidata)) for candidata in respuestas if candidata
    }


# ──────────────────────────────────────────────────────────────────────
# Persistencia de la sesión en curso (para reanudar al reiniciar)
# ──────────────────────────────────────────────────────────────────────

def _construir_plan_sesion(actividades_grupo, ya_hechas, falladas, n, grupo):
    """Selecciona actividades y devuelve el plan de la sesión."""
    seleccion = _seleccionar_actividades_para_sesion(
        actividades_grupo, ya_hechas, falladas=falladas, n=n, grupo=grupo
    )
    return seleccion


def _reanudar_plan(sesion, stock_actividades):
    """
    Si la sesión anterior quedó a medias (plan guardado + índice), la retoma.
    Devuelve (plan, idx) o (None, 0) si no hay plan o el banco cambió.
    """
    plan_previo = (sesion or {}).get("plan_sesion")
    if not plan_previo or not isinstance(plan_previo, dict):
        return None, 0
    ids = plan_previo.get("ids", [])
    idx = int(plan_previo.get("idx", 0) or 0)
    plan = [stock_actividades.get(i) for i in ids]
    plan = [a for a in plan if a is not None]
    if len(plan) != len(ids):
        return None, 0  # el banco de actividades cambió: plan inválido
    if idx >= len(plan):
        return None, 0  # ya estaba terminado
    return plan, idx


# ──────────────────────────────────────────────────────────────────────
# Acumulación de estadísticas por alumno (panel docente)
# ──────────────────────────────────────────────────────────────────────

def _actualizar_estadisticas(sesion, entrada):
    """
    Acumula correctas/incorrectas/reveladas por letra en la sesión del chico.
    Se llama después de cada respuesta evaluada.
    """
    stats = sesion.setdefault("stats", {
        "correctas": 0, "incorrectas": 0, "reveladas": 0, "total": 0,
        "por_letra": {},
    })
    resultado = entrada.get("resultado", "")
    if resultado == "CORRECTO":
        stats["correctas"] += 1
    elif resultado == "INCORRECTO":
        stats["incorrectas"] += 1
    elif resultado == "REVELADO":
        stats["reveladas"] += 1
    stats["total"] += 1

    letra = entrada.get("letra_foco", "?") or "?"
    pl = stats["por_letra"].setdefault(letra, {"correctas": 0, "incorrectas": 0, "reveladas": 0})
    if resultado == "CORRECTO":
        pl["correctas"] += 1
    elif resultado == "INCORRECTO":
        pl["incorrectas"] += 1
    elif resultado == "REVELADO":
        pl["reveladas"] += 1


def _guardar_sesion_con_plan(nombre, sesion, estado, grupo):
    """Guarda la sesión incluyendo el plan en curso para permitir reanudar."""
    completadas = [
        e["actividad_id"]
        for e in estado.historial_qa
        if e.get("resultado") in ("CORRECTO", "REVELADO") and "actividad_id" in e
    ]
    ya_hechas = set(sesion.get("actividades_completadas", []))
    nuevas = list(ya_hechas | set(completadas))

    falladas = set(sesion.get("actividades_falladas", []))
    for e in estado.historial_qa:
        if e.get("resultado") == "INCORRECTO" and "actividad_id" in e:
            falladas.add(e["actividad_id"])

    datos = dict(sesion)
    datos.update({
        "nombre": nombre,
        "grupo": grupo,
        "actividades_completadas": nuevas,
        "actividades_falladas": sorted(falladas),
        "historial_qa": estado.historial_qa,
        "plan_sesion": {
            "ids": [a["id"] for a in estado.actividades],
            "idx": estado.actividad_actual_idx,
        },
    })
    guardar_sesion(nombre, datos)


# ──────────────────────────────────────────────────────────────────────
# Construcción del system prompt con contexto de estado
# ──────────────────────────────────────────────────────────────────────

def construir_system_prompt(base, estado, nombre):
    """
    Inyecta en la plantilla del system prompt el contexto de la actividad
    actual: modo, grupo del chico, palabra, letra foco, pista, historial.
    """
    actividad = estado.actividad_actual()

    # Reemplazar placeholder de modo
    prompt = base.replace("{modo}", estado.modo.value)

    ctx = (
        f"\n\n━━━ ESTADO ACTUAL ━━━\n"
        f"Nombre del chico: {nombre}\n"
        f"Grupo pedagógico: {estado.grupo}\n"
        f"Modo: {estado.modo.value}\n"
        f"Intentos fallidos en esta actividad: {estado.intentos_fallidos}\n"
        f"Máximo de intentos antes de revelar: {estado.max_intentos}\n"
        f"Actividad: {estado.actividad_actual_idx + 1} de {len(estado.actividades)}"
        + (" ← ÚLTIMA ACTIVIDAD. NO menciones 'siguiente' ni 'próxima'. Cerrá con celebración de fin.\n"
           if estado.actividad_actual_idx == len(estado.actividades) - 1
           else "\n")
    )

    if actividad:
        _posicion_texto = {
            "inicio": "inicial (la letra que falta está al principio)",
            "final":  "final (la letra que falta está al final)",
            "medio":  "en el medio (la letra que falta está en el centro)",
        }
        posicion_letra = actividad.get("posicion_letra")
        posicion_linea = (
            f"Posición de la letra foco: {_posicion_texto.get(posicion_letra, posicion_letra)}\n"
            if posicion_letra else ""
        )
        ctx += (
            f"\n━━━ ACTIVIDAD ACTUAL ━━━\n"
            f"Tipo: {actividad.get('tipo', 'completar_palabra')}\n"
            f"Letra foco: {actividad.get('letra_foco', '')}\n"
            + posicion_linea +
            f"Palabra completa: {actividad.get('palabra', '')}\n"
            f"Palabra incompleta (lo que ve el chico): {actividad.get('palabra_incompleta', '')}\n"
            f"Pregunta: {actividad['pregunta']}\n"
            f"Respuesta esperada: {actividad['respuesta_esperada']}\n"
            f"Pista disponible: {actividad.get('pista', '')}\n"
            # TODO: cuando exista GUI, mostrar actividad.get('imagen') en pantalla
        )
        opciones = actividad.get("opciones")
        if opciones:
            ctx += (
                f"Opciones en pantalla (discriminación): "
                f"{', '.join(o.get('etiqueta', '') for o in opciones)}\n"
                f"Opción correcta: {[o.get('etiqueta') for o in opciones if o.get('correcta')]}\n"
            )

    if estado.historial_qa:
        ctx += "\n━━━ HISTORIAL DE ESTA SESIÓN ━━━\n"
        for entrada in estado.historial_qa[-5:]:
            ctx += (
                f"Actividad: {entrada.get('palabra', entrada.get('actividad_id', ''))}\n"
                f"Respuesta del chico: \"{entrada['respuesta_nino']}\"\n"
                f"Resultado: {entrada['resultado']}\n\n"
            )
    else:
        ctx += "\n━━━ HISTORIAL DE ESTA SESIÓN ━━━\n(sesión recién iniciada)\n"

    return prompt + ctx


# ──────────────────────────────────────────────────────────────────────
# Diálogo: hablar + escuchar sin penalizar fallos de reconocimiento
# ──────────────────────────────────────────────────────────────────────

def _decir(voz, estado, texto):
    """Robi dice un texto: actualiza la web, habla (con la boca sincronizada
    vía el flag 'hablando') y limpia la burbuja."""
    estado.robi_dice = texto
    _guardar_estado(estado, hablando=True)   # → la boca de Robi se abre al hablar
    voz.preparar(texto)
    voz.reproducir()
    # Si no hay motor de voz, dejamos visible el mensaje el tiempo suficiente
    # para que el frontend lo alcance a mostrar (el poll es ~500ms).
    if voz._tts_backend is None:
        time.sleep(2.5)
    _guardar_estado(estado, hablando=False)  # → termina el habla: boca cerrada
    estado.robi_dice = ""
    _guardar_estado(estado)


def _ronda_pregunta(voz, estado, pregunta, max_silencios=4, max_errores_stt=3):
    """
    Escucha al chico para la pregunta actual. Nunca penaliza:

      - Fallos de reconocimiento (STT, stt_ok == "no_escucho"): se vuelve a
        escuchar con un aviso amable; solo tras varios silencios se da la
        pista y se sigue.
      - Errores técnicos del sistema (stt_ok == "error", ej. PyAudio no
        instalado, micrófono desconectado): se avisa del problema y se
        reintenta; tras max_errores_stt consecutivos se aborta la ronda sin
        revelar ni penalizar al chico (el problema es del sistema, no del
        chico).
      - "No sé": se da la pista sin contar intento.
      - "Repetí / ¿Eh?": se repite la pregunta.

    Cuando el chico dice algo que se puede evaluar, se llama
    evaluar_respuesta() y la ronda termina.

    Si el chico queda mudo tras mucha ayuda, se revela la respuesta con
    cariño y se avanza (no es un "te equivocaste": es acompañamiento).
    """
    silencios = 0
    errores_stt = 0
    no_se = 0
    while True:
        turno_respuesta_id = uuid.uuid4().hex
        estado.turno_respuesta_id = turno_respuesta_id
        voz.turno_respuesta_id = turno_respuesta_id
        estado.escuchando = True
        _guardar_estado(estado)
        texto, stt_ok = voz.escuchar()
        estado.escuchando = False
        estado.turno_respuesta_id = None
        voz.turno_respuesta_id = None

        if stt_ok == "finalizar":
            estado.modo = Modo.FINALIZAR
            estado.interaccion_cancelada = True
            estado.robi_dice = ""
            return

        if stt_ok == "docente":
            try:
                comando = json.loads(texto)
            except (TypeError, ValueError):
                comando = None
            _aplicar_control_docente(estado, comando)
            return

        _guardar_estado(estado)

        # ── Falla técnica del sistema (micrófono, PyAudio, etc.) ──────
        if stt_ok == "error":
            errores_stt += 1
            print(f"[STT] Falla técnica #{errores_stt}/{max_errores_stt}")
            if errores_stt >= max_errores_stt:
                # El sistema no puede escuchar: salir sin penalizar al chico.
                # La actividad queda en el estado actual para que la docente
                # la retome cuando se resuelva el problema de hardware.
                print("[STT] Demasiados errores consecutivos. Abortando ronda sin revelar.")
                _decir(
                    voz, estado,
                    "Hay un problema con el micrófono. "
                    "Avisale a tu maestra para que lo arregle."
                )
                return
            _decir(voz, estado, "Tuve un problema para escucharte. ¡Intentá de nuevo!")
            continue

        # ── El chico no habló (silencio o audio no inteligible) ───────
        if stt_ok == "no_escucho":
            errores_stt = 0   # un silencio real resetea el contador técnico
            silencios += 1
            if silencios >= max_silencios:
                # El chico no dice nada: revelar con cariño y seguir adelante
                _decir(
                    voz, estado,
                    f"Mirá, la letra es la {estado.obtener_respuesta_correcta()}. "
                    f"En la próxima la sabés con seguridad."
                )
                estado.evaluar_respuesta(estado.obtener_respuesta_correcta())
                return
            if silencios >= 2:
                _decir(voz, estado, f"Mirá bien el dibujo. {estado.obtener_pista()}")
            else:
                _decir(voz, estado, "No te escuché bien. ¡Hablame de nuevo!")
            continue

        silencios = 0
        errores_stt = 0
        frase = None if _respuesta_coincide_actividad(estado, texto) else _clasificar_frase(texto)
        if frase == "no_se":
            no_se += 1
            if no_se >= 3:
                # Demasiadas "no sé": revelar suavemente y avanzar
                _decir(
                    voz, estado,
                    f"¡No pasa nada! La letra es la {estado.obtener_respuesta_correcta()}. "
                    f"La próxima la sabés seguro."
                )
                estado.evaluar_respuesta(estado.obtener_respuesta_correcta())
                return
            _decir(voz, estado, f"¡No pasa nada! Te doy una pista: {estado.obtener_pista()}")
            continue
        if frase == "repetir":
            _decir(voz, estado, pregunta)
            continue

        no_se = 0
        print(f"Chico dijo: {texto}")
        estado.evaluar_respuesta(texto)
        return


# ──────────────────────────────────────────────────────────────────────
# Loop principal
# ──────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="ROBI - Robot Educativo de Alfabetización")
    parser.add_argument(
        "--texto",
        action="store_true",
        help="Modo texto: escribís respuestas en vez de usar el micrófono",
    )
    args = parser.parse_args()

    load_dotenv(os.path.join(BASE_DIR, ".env"))

    cfg = config.cargar_config()
    voz = Voz(modo_texto=args.texto, velocidad=cfg.get("velocidad_tts", 0))
    muestra_local = _modo_muestra_local()

    # ── Limpiar estado de sesiones anteriores ────────────────────────
    for f in (ESTADO_ACTUAL_PATH, ESTADO_ACTUAL_PATH + ".tmp",
              NOMBRE_PENDIENTE_PATH, NOMBRE_PENDIENTE_PATH + ".tmp",
              config.CONTROL_DOCENTE_PATH, config.CONTROL_DOCENTE_PATH + ".tmp",
              config.CONTROL_DOCENTE_PATH + ".tomado"):
        try:
            os.remove(f)
        except FileNotFoundError:
            pass

    # ── Levantar servidor web y abrir navegador ───────────────────────
    _iniciar_servidor_web(
        usar_ngrok=bool(cfg.get("ngrok", False)) and not muestra_local,
        host="127.0.0.1" if muestra_local else "0.0.0.0",
    )

    # Saludo audible de la pantalla inicial. La bienvenida personalizada
    # se vuelve a decir después de que el chico ingresa su nombre.
    voz.hablar("¡Hola! Soy Robi. Elegí tu nombre o escribilo para empezar.")

    while True:
        _ejecutar_sesion(voz, args, cfg)


def _ejecutar_sesion(voz, args, cfg):
    # Una selección que quedó pendiente al terminar la sesión anterior no
    # debe cambiar la actividad del próximo alumno.
    for ruta in (config.CONTROL_DOCENTE_PATH, config.CONTROL_DOCENTE_PATH + ".tomado"):
        try:
            os.remove(ruta)
        except FileNotFoundError:
            pass

    # ── Esperar que el chico ingrese su nombre desde la web ───────────
    nombre = None
    while nombre is None:
        if os.path.isfile(NOMBRE_PENDIENTE_PATH):
            try:
                with open(NOMBRE_PENDIENTE_PATH, "r", encoding="utf-8") as f:
                    data = json.load(f)
                raw = (data.get("nombre") or "").strip()
                # Sanitizar: solo letras y espacios, máximo 20 caracteres
                nombre = "".join(c for c in raw if c.isalpha() or c == " ")[:20].strip()
                if not nombre:
                    nombre = None
                os.remove(NOMBRE_PENDIENTE_PATH)
            except Exception:
                pass
        if nombre is None:
            time.sleep(0.3)

    # ── Cargar o crear sesión ─────────────────────────────────────────
    sesion = cargar_sesion(nombre) or {}

    # ── Resolver grupo pedagógico del chico (A/B/C) ───────────────────
    grupo = _resolver_grupo(sesion, nombre)

    if sesion:
        texto_bienvenida = f"¡Bienvenido de vuelta, {nombre}! ¿Listo para practicar letras?"
    else:
        texto_bienvenida = f"¡Hola, {nombre}! Vamos a practicar letras juntos."

    # ── Límite diario de sesiones (configurado por la docente) ──────
    limite = int(cfg.get("limite_sesiones_diarias", 0) or 0)
    if limite > 0 and sesion:
        hoy = date.today().isoformat()
        dias = (sesion.get("sesiones_por_dia") or {})
        if dias.get(hoy, 0) >= limite:
            texto_limite = (
                f"¡{nombre}, ya practicaste mucho hoy! "
                "Volvé mañana, te espero."
            )
            print(f"\nROBI: {texto_limite}\n")
            with open(ESTADO_ACTUAL_PATH, "w", encoding="utf-8") as f:
                json.dump({
                    "modo": "FINALIZAR",
                    "robi_dice": texto_limite,
                    "escuchando": False,
                    "modo_texto": args.texto,
                    "hablando": False,
                }, f, ensure_ascii=False)
            voz.hablar(texto_limite)
            return

    # ── Cargar banco de actividades y filtrar por grupo ───────────────
    todas_las_actividades = _cargar_todas_las_actividades()
    actividades_grupo     = _filtrar_por_grupo(todas_las_actividades, grupo)

    stock_actividades = {a["id"]: a for a in todas_las_actividades}

    ya_hechas = set(sesion.get("actividades_completadas", []))
    falladas  = set(sesion.get("actividades_falladas", []))

    # Reanudar la sesión a medio terminar si existe (y el banco no cambió)
    plan, actividad_idx = _reanudar_plan(sesion, stock_actividades)
    if plan is None:
        n = int(cfg.get("actividades_por_sesion", 5) or 5)
        plan = _construir_plan_sesion(
            actividades_grupo, ya_hechas, falladas, n=n, grupo=grupo
        )
        actividad_idx = 0

    estado = RobiEstado(
        actividades=plan,
        grupo=grupo,
        actividad_actual_idx=actividad_idx,
    )
    estado.historial_qa = sesion.get("historial_qa", [])
    estado.modo_texto = args.texto
    _guardar_sesion_con_plan(nombre, sesion, estado, grupo)

    estado.robi_dice = texto_bienvenida
    _guardar_estado(estado, hablando=True)   # burbuja + boca sincronizada
    voz.preparar(texto_bienvenida)
    voz.reproducir()
    if voz._tts_backend is None:
        time.sleep(2.5)
    _guardar_estado(estado, hablando=False)
    estado.robi_dice = ""
    _guardar_estado(estado)
    # ── Cargar system prompt ──────────────────────────────────────────
    sp_path = os.path.join(BASE_DIR, "system_prompt.txt")
    with open(sp_path, "r", encoding="utf-8") as f:
        system_base = f.read()

    historial = []
    ultimo_idx_procesado = len(sesion.get("historial_qa", []))

    print(f"\n--- ROBI — Grupo {grupo} — {len(plan)} actividades ---\n")

    # ── Loop de modos ─────────────────────────────────────────────────
    while estado.modo != Modo.FINALIZAR:
        actividad = estado.actividad_actual()

        # PRESENTAR: muestra la actividad en pantalla y pasa directo a PREGUNTAR
        if estado.modo == Modo.PRESENTAR:
            _guardar_estado(estado)   # actualiza la web (imagen + palabra incompleta)
            if voz.modo_texto or voz._tts_backend is None:
                time.sleep(1.0)       # dar tiempo al frontend a renderizar la actividad
            estado.modo = Modo.PREGUNTAR

        # PREGUNTAR: Robi hace la pregunta y espera respuesta del chico
        elif estado.modo == Modo.PREGUNTAR:
            pregunta = actividad["pregunta"] if actividad else "¿Qué letra es?"
            _decir(voz, estado, pregunta)
            _ronda_pregunta(voz, estado, pregunta)

        # ALENTAR / AYUDAR / REVELAR: Robi reacciona usando el LLM
        else:
            system_prompt = construir_system_prompt(system_base, estado, nombre)

            if estado.modo == Modo.ALENTAR:
                ultimo = estado.historial_qa[-1] if estado.historial_qa else {}
                msg = (
                    f"El chico dijo \"{ultimo.get('respuesta_nino', '')}\" "
                    f"a la pregunta \"{ultimo.get('pregunta', '')}\". "
                    f"La respuesta era \"{estado.obtener_respuesta_correcta()}\". Es correcta."
                )
            elif estado.modo == Modo.AYUDAR:
                ultimo = estado.historial_qa[-1] if estado.historial_qa else {}
                msg = (
                    f"El chico dijo \"{ultimo.get('respuesta_nino', '')}\" pero no es correcto. "
                    f"Pista disponible: {estado.obtener_pista()}"
                )
            elif estado.modo == Modo.REVELAR:
                msg = (
                    f"El chico no pudo responder. "
                    f"La respuesta correcta es la letra \"{estado.obtener_respuesta_correcta()}\" "
                    f"en la palabra \"{actividad.get('palabra', '') if actividad else ''}\"."
                )

            estado.pensando = True
            _guardar_estado(estado)
            respuesta_llm = llamar_llm(
                system_prompt,
                historial + [{"role": "user", "content": msg}],
            )
            estado.pensando = False
            _guardar_estado(estado)

            texto_a_hablar = _mensaje_feedback_actividad(estado, estado.modo, respuesta_llm)

            if respuesta_llm and not _tiene_meta_comentario(respuesta_llm):
                historial.append({"role": "user", "content": msg})
                historial.append({"role": "assistant", "content": respuesta_llm})
                historial = historial[-20:]

            _decir(voz, estado, texto_a_hablar)

            # Después de ALENTAR o REVELAR, avanzar a la siguiente actividad
            if estado.modo in (Modo.ALENTAR, Modo.REVELAR):
                estado.avanzar_actividad()

            # Después de AYUDAR, volver a escuchar
            elif estado.modo == Modo.AYUDAR:
                estado.modo = Modo.PREGUNTAR  # repetir la pregunta con pista

        cancelada = getattr(estado, "interaccion_cancelada", False)
        if not cancelada:
            # ── Guardar sesión y estadísticas después de cada interacción ─
            for entrada in estado.historial_qa[ultimo_idx_procesado:]:
                _actualizar_estadisticas(sesion, entrada)
            ultimo_idx_procesado = len(estado.historial_qa)

            grupo = estado.grupo
            _guardar_sesion_con_plan(nombre, sesion, estado, grupo)

        if cancelada:
            descartar = getattr(voz, "_descartar_respuesta_web", None)
            if callable(descartar):
                descartar()
            for ruta in (config.CONTROL_DOCENTE_PATH, config.CONTROL_DOCENTE_PATH + ".tomado"):
                try:
                    os.remove(ruta)
                except FileNotFoundError:
                    pass
            estado.escuchando = False
            estado.pensando = False
            estado.robi_dice = ""
            estado.turno_respuesta_id = None
            _guardar_estado(estado, hablando=False, modo="ESPERANDO")
            print("[Docente] Interacción finalizada sin registrar respuesta.")
            return

        # Escribir estado visual compartido para robi_web.py.
        _guardar_estado(estado)

    # ── Fin de sesión ─────────────────────────────────────────────────
    # Registrar la sesión de hoy para el límite diario
    hoy = date.today().isoformat()
    dias = sesion.get("sesiones_por_dia") or {}
    dias[hoy] = dias.get(hoy, 0) + 1
    sesion["sesiones_por_dia"] = dias
    _guardar_sesion_con_plan(nombre, sesion, estado, grupo)

    texto_fin = (
        f"¡Terminamos por hoy, {nombre}! "
        "Practicaste muy bien las letras. ¡Hasta la próxima!"
    )
    estado.robi_dice = texto_fin
    _guardar_estado(estado, hablando=True)   # boca sincronizada en la despedida
    voz.hablar(texto_fin)
    _guardar_estado(estado, hablando=False)
    # Mantener el mensaje visible en la web para que el frontend lo muestre
    _guardar_estado(estado)
    print("\nSesión terminada. ¡Hasta luego!")


if __name__ == "__main__":
    main()
