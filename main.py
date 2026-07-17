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
import webbrowser
from dotenv import load_dotenv
from voz import Voz
from ai import llamar_llm
from estado import RobiEstado, Modo
from memoria import cargar_sesion, guardar_sesion

BASE_DIR        = os.path.dirname(os.path.abspath(__file__))
ACTIVIDADES_DIR = os.path.join(BASE_DIR, "actividades")

# Archivo JSON que main.py escribe en cada paso y robi_web.py lee en cada poll.
# Usar BASE_DIR (no /tmp) para que funcione igual en Windows, Linux y Mac.
ESTADO_ACTUAL_PATH    = os.path.join(BASE_DIR, "estado_actual.json")
NOMBRE_PENDIENTE_PATH = os.path.join(BASE_DIR, "nombre_pendiente.json")
PUERTO_WEB = 5001

# ──────────────────────────────────────────────────────────────────────
# Servidor web embebido
# ──────────────────────────────────────────────────────────────────────

def _iniciar_servidor_web():
    """Levanta robi_web en un hilo daemon, abre el navegador y crea túnel ngrok."""
    import robi_web as _web

    hilo = threading.Thread(
        target=lambda: _web.app.run(
            host="0.0.0.0", port=PUERTO_WEB,
            debug=False, use_reloader=False
        ),
        daemon=True,
    )
    hilo.start()

    # Túnel HTTPS con ngrok para acceso desde celular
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

def _guardar_estado(estado):
    """Escribe estado_actual.json de forma atómica para que robi_web.py
    nunca lea un archivo a medio escribir."""
    tmp_path = ESTADO_ACTUAL_PATH + ".tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(estado.serializar(), f, ensure_ascii=False)
        try:
            os.replace(tmp_path, ESTADO_ACTUAL_PATH)
        except OSError:
            # OneDrive puede bloquear el rename; fallback: escribir directo
            with open(ESTADO_ACTUAL_PATH, "w", encoding="utf-8") as f:
                json.dump(estado.serializar(), f, ensure_ascii=False)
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


def _seleccionar_actividades_para_sesion(actividades_grupo, ya_hechas, n=5):
    """
    Elige hasta n actividades priorizando las que el chico no hizo todavía.
    Si ya las hizo todas, reinicia (vuelve a empezar desde cero).

    ya_hechas: set de ids de actividades ya completadas en sesiones anteriores.
    """
    ids_disponibles = [a for a in actividades_grupo if a["id"] not in ya_hechas]
    if not ids_disponibles:
        # Reiniciar el ciclo
        ids_disponibles = actividades_grupo
    # Mezclar para que no sea siempre el mismo orden
    seleccion = random.sample(ids_disponibles, min(n, len(ids_disponibles)))
    return seleccion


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
    )

    if actividad:
        ctx += (
            f"\n━━━ ACTIVIDAD ACTUAL ━━━\n"
            f"Letra foco: {actividad.get('letra_foco', '')}\n"
            f"Palabra completa: {actividad.get('palabra', '')}\n"
            f"Palabra incompleta (lo que ve el chico): {actividad.get('palabra_incompleta', '')}\n"
            f"Pregunta: {actividad['pregunta']}\n"
            f"Respuesta esperada: {actividad['respuesta_esperada']}\n"
            f"Pista disponible: {actividad.get('pista', '')}\n"
            # TODO: cuando exista GUI, mostrar actividad.get('imagen') en pantalla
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

    voz = Voz(modo_texto=args.texto)

    # ── Limpiar estado de sesiones anteriores ────────────────────────
    for f in (ESTADO_ACTUAL_PATH, ESTADO_ACTUAL_PATH + ".tmp",
              NOMBRE_PENDIENTE_PATH, NOMBRE_PENDIENTE_PATH + ".tmp"):
        try:
            os.remove(f)
        except FileNotFoundError:
            pass

    # ── Levantar servidor web y abrir navegador ───────────────────────
    _iniciar_servidor_web()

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
    grupo = sesion.get("grupo")
    if not grupo:
        # TODO: definir con el equipo cómo se asigna el grupo.
        # Opciones posibles:
        #   a) La docente lo configura en un archivo de chicos antes de la sesión.
        #   b) Se pregunta al inicio ("¿Es el grupo A, B o C?") — no ideal para el chico.
        #   c) Existe una pantalla de configuración para la docente (pendiente de GUI).
        # Por ahora se usa "B" como fallback para no bloquear el flujo.
        grupo = "B"
        print(
            f"[INFO] No se encontró grupo para '{nombre}'. Usando grupo B (por defecto).\n"
            f"       TODO: la docente debe asignar el grupo antes de la sesión."
        )

    if sesion:
        texto_bienvenida = f"¡Bienvenido de vuelta, {nombre}! ¿Listo para practicar letras?"
    else:
        texto_bienvenida = f"¡Hola, {nombre}! Vamos a practicar letras juntos."

    # ── Cargar banco de actividades y filtrar por grupo ───────────────
    todas_las_actividades = _cargar_todas_las_actividades()
    actividades_grupo     = _filtrar_por_grupo(todas_las_actividades, grupo)

    ya_hechas = set(sesion.get("actividades_completadas", []))
    actividades_sesion = _seleccionar_actividades_para_sesion(actividades_grupo, ya_hechas)

    actividad_idx = 0  # Siempre empezamos desde el inicio de la selección de esta sesión

    estado = RobiEstado(
        actividades=actividades_sesion,
        grupo=grupo,
        actividad_actual_idx=actividad_idx,
    )
    estado.historial_qa = sesion.get("historial_qa", [])
    estado.modo_texto = args.texto

    estado.robi_dice = texto_bienvenida
    _guardar_estado(estado)            # ← actualiza la web para que aparezca la burbuja
    voz.hablar(texto_bienvenida)
    estado.robi_dice = ""
    _guardar_estado(estado)

    # ── Cargar system prompt ──────────────────────────────────────────
    sp_path = os.path.join(BASE_DIR, "system_prompt.txt")
    with open(sp_path, "r", encoding="utf-8") as f:
        system_base = f.read()

    historial = []
    stt_fallos   = 0
    reintentos_llm = 0

    print(f"\n--- ROBI — Grupo {grupo} — {len(actividades_sesion)} actividades ---\n")

    # ── Loop de modos ─────────────────────────────────────────────────
    while estado.modo != Modo.FINALIZAR:
        actividad = estado.actividad_actual()

        # PRESENTAR: Robi anuncia la actividad sin usar el LLM
        if estado.modo == Modo.PRESENTAR:
            palabra_incompleta = estado.obtener_palabra_incompleta()
            letra_foco         = actividad.get("letra_foco", "") if actividad else ""
            palabra            = actividad.get("palabra", "") if actividad else ""
            texto_presentacion = (
                f"Mirá esta palabra: {palabra_incompleta}. "
                f"Le falta la letra {letra_foco}. "
                f"¿Podés decir la palabra completa?"
            )
            pregunta_siguiente = actividad["pregunta"] if actividad else "¿Qué letra es?"
            print(f"\nROBI: {texto_presentacion}\n")
            estado.robi_dice = texto_presentacion
            _guardar_estado(estado)            # ← actualiza la web PRIMERO
            voz.preparar(texto_presentacion)   # ← mientras tanto genera el audio
            voz.reproducir()
            estado.robi_dice = ""
            # Pre-calentar la pregunta mientras el chico mira la pantalla
            voz.precalentar(pregunta_siguiente)
            stt_fallos = 0
            estado.modo = Modo.PREGUNTAR

        # PREGUNTAR: Robi hace la pregunta y espera respuesta del chico
        elif estado.modo == Modo.PREGUNTAR:
            pregunta = actividad["pregunta"] if actividad else "¿Qué letra es?"
            print(f"\nROBI: {pregunta}\n")
            estado.robi_dice = pregunta
            _guardar_estado(estado)            # ← actualiza la web PRIMERO
            voz.preparar(pregunta)
            voz.reproducir()
            estado.robi_dice = ""
            estado.escuchando = True
            _guardar_estado(estado)
            respuesta_nino = voz.escuchar()
            estado.escuchando = False
            if respuesta_nino:
                print(f"Chico dijo: {respuesta_nino}")
                stt_fallos = 0
                estado.evaluar_respuesta(respuesta_nino)
            else:
                stt_fallos += 1
                if stt_fallos >= 2:
                    stt_fallos = 0
                    estado.evaluar_respuesta("")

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

            respuesta_llm = llamar_llm(
                system_prompt,
                historial + [{"role": "user", "content": msg}],
            )

            if not respuesta_llm and reintentos_llm < 2:
                reintentos_llm += 1
                continue
            reintentos_llm = 0

            if not respuesta_llm:
                if estado.modo == Modo.ALENTAR:
                    fallback = "¡Muy bien! ¡Vamos a la siguiente!"
                elif estado.modo == Modo.AYUDAR:
                    fallback = f"Casi. Pensá en esto: {estado.obtener_pista()}"
                elif estado.modo == Modo.REVELAR:
                    fallback = f"La letra es la {estado.obtener_respuesta_correcta()}. ¡La siguiente la sabés!"
                else:
                    fallback = "Sigamos con la siguiente actividad."
                texto_a_hablar = fallback
            elif _tiene_meta_comentario(respuesta_llm):
                if estado.modo == Modo.ALENTAR:
                    fallback = "¡Genial! ¡Vamos a la siguiente!"
                elif estado.modo == Modo.AYUDAR:
                    fallback = f"Casi, te doy una pista: {estado.obtener_pista()}"
                elif estado.modo == Modo.REVELAR:
                    fallback = f"La respuesta es la letra {estado.obtener_respuesta_correcta()}. ¡No te preocupes!"
                else:
                    fallback = "¡Vamos a seguir!"
                texto_a_hablar = fallback
            else:
                texto_a_hablar = respuesta_llm
                historial.append({"role": "user", "content": msg})
                historial.append({"role": "assistant", "content": respuesta_llm})
                historial = historial[-20:]

            print(f"\nROBI: {texto_a_hablar}\n")
            estado.robi_dice = texto_a_hablar
            _guardar_estado(estado)        # ← actualiza la web PRIMERO
            voz.preparar(texto_a_hablar)   # ← mientras tanto genera el audio
            voz.reproducir()
            estado.robi_dice = ""

            # Después de ALENTAR o REVELAR, avanzar a la siguiente actividad
            if estado.modo in (Modo.ALENTAR, Modo.REVELAR):
                stt_fallos = 0
                estado.avanzar_actividad()

            # Después de AYUDAR, volver a escuchar
            elif estado.modo == Modo.AYUDAR:
                estado.escuchando = True
                _guardar_estado(estado)
                respuesta_nino = voz.escuchar()
                estado.escuchando = False
                if respuesta_nino:
                    print(f"Chico dijo: {respuesta_nino}")
                    stt_fallos = 0
                    estado.evaluar_respuesta(respuesta_nino)
                else:
                    stt_fallos += 1
                    if stt_fallos >= 2:
                        stt_fallos = 0
                        estado.evaluar_respuesta("")

        # ── Guardar sesión después de cada interacción ────────────────
        # Acumular ids de actividades completadas (ALENTAR o REVELAR)
        completadas_esta_sesion = [
            e["actividad_id"]
            for e in estado.historial_qa
            if e.get("resultado") in ("CORRECTO", "REVELADO") and "actividad_id" in e
        ]
        nuevas_completadas = list(ya_hechas | set(completadas_esta_sesion))

        guardar_sesion(nombre, {
            "nombre": nombre,
            "grupo": grupo,
            "actividades_completadas": nuevas_completadas,
            "historial_qa": estado.historial_qa,
        })

        # Escribir estado visual compartido para robi_web.py.
        _guardar_estado(estado)

    # ── Fin de sesión ─────────────────────────────────────────────────
    texto_fin = (
        f"¡Terminamos por hoy, {nombre}! "
        "Practicaste muy bien las letras. ¡Hasta la próxima!"
    )
    estado.robi_dice = texto_fin
    _guardar_estado(estado)
    voz.hablar(texto_fin)
    estado.robi_dice = ""
    _guardar_estado(estado)
    print("\nSesión terminada. ¡Hasta luego!")


if __name__ == "__main__":
    main()
