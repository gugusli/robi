"""
voz.py — Entrada/salida de voz de Robi.

Encapsula toda la interacción de voz del sistema:
  * Síntesis de voz (TTS) mediante pyttsx3 (offline, local).
  * Reconocimiento de voz (STT) mediante SpeechRecognition con backend de Google.
  * Modo texto (sin micrófono) que reemplaza el STT por un polling sobre el
    archivo respuesta_pendiente.json, escrito por el frontend vía POST /api/responder.

El módulo está diseñado para funcionar en dos rutas claras:
  - Producción (modo_texto=False): usa pyttsx3 con la voz Helena a velocidad 130
    para sintetizar, y SpeechRecognition + Google para reconocer por micrófono.
  - Desarrollo (modo_texto=True): la salida TTS se reduce a un print en consola
    y la entrada STT se reemplaza por polling sobre respuesta_pendiente.json,
    permitiendo probar el flujo completo desde la interfaz web sin hardware de
    audio.

Patrón de preparación/reproducción separada:
  preparar(texto) guarda el texto pendiente y reproducir() lo sintetiza. Con
  pyttsx3 la síntesis es instantánea y local (no hay pre-generación de archivo
  de audio), por lo que preparar() simplemente almacena el texto. hablar(texto)
  combina ambos pasos en uno solo.

Thread-safety:
  Un lock (threading.Lock) protege el motor TTS porque pyttsx3 no es thread-safe.
  Si la síntesis falla durante runAndWait(), el motor se reinicia automáticamente
  llamando a _init_pyttsx3().
"""

import json
import os
import time
import threading


class Voz:
    def __init__(self, modo_texto=False):
        self.modo_texto = modo_texto
        self._fallos_stt = 0
        self._engine = None
        self._lock_tts = threading.Lock()  # pyttsx3 no es thread-safe
        if not modo_texto:
            self._engine = self._init_pyttsx3()

    def _init_pyttsx3(self):
        """Inicializa el motor TTS con una voz en español, si está disponible.

        Estrategia:
        1. Intentar con la voz Helena de Windows (es-ES, la original del proyecto).
        2. Si no existe, buscar cualquier voz en español entre las instaladas.
        3. Si no hay voces en español, usar la voz por defecto del sistema
           (con un warning en consola — el robot va a sonar en otro idioma).
        4. Si pyttsx3 no arranca, devolver None y el sistema funciona en modo
           silencioso (solo print en consola).

        Esto hace que el TTS funcione en:
        - Windows (Helena o voz SAPI5 en español)
        - Linux (espeak-ng o mbrola, si están instalados)
        - macOS (voces del sistema, ej. "Mónica", "Diego", "Paulina")
        """
        try:
            import pyttsx3
            import sys as _sys
            engine = pyttsx3.init()
            voices = engine.getProperty("voices")

            if not voices:
                print("[TTS] No se encontraron voces TTS en el sistema.")
                print("      En Linux: sudo apt-get install espeak-ng")
                print("      En macOS: las voces en español se instalan desde")
                print("                  Preferencias del Sistema → Accesibilidad → Contenido leído.")
                return engine  # devolver igual, pyttsx3 maneja el fallback

            # 1) Buscar la voz Helena de Windows por su ID de registro
            helena_id = "HKEY_LOCAL_MACHINE\\SOFTWARE\\Microsoft\\Speech\\Voices\\Tokens\\TTS_MS_ES-ES_HELENA_11.0"
            for v in voices:
                if helena_id in (v.id or "") or "Helena" in (v.name or ""):
                    engine.setProperty("voice", v.id)
                    engine.setProperty("rate", 130)
                    engine.setProperty("volume", 1.0)
                    print(f"[TTS] Voz seleccionada: {v.name} (Helena, Windows)")
                    return engine

            # 2) Buscar cualquier voz en español (es-ES, es-MX, es-US, es-AR)
            for v in voices:
                idiomas = " ".join(v.languages or []) if hasattr(v, "languages") else ""
                nombre = (v.name or "").lower()
                if "es-es" in idiomas.lower() or "es-mx" in idiomas.lower() or \
                   "es-us" in idiomas.lower() or "es-ar" in idiomas.lower() or \
                   "spanish" in nombre or "español" in nombre or \
                   "mónica" in nombre or "monica" in nombre or "diego" in nombre or \
                   "paulina" in nombre or "jorge" in nombre or "carlos" in nombre or \
                   "helena" in nombre or "sabina" in nombre:
                    engine.setProperty("voice", v.id)
                    engine.setProperty("rate", 130)
                    engine.setProperty("volume", 1.0)
                    print(f"[TTS] Voz seleccionada: {v.name} (español)")
                    return engine

            # 3) Si no hay voz en español, usar la primera y avisar
            v = voices[0]
            engine.setProperty("voice", v.id)
            engine.setProperty("rate", 130)
            engine.setProperty("volume", 1.0)
            print(f"[TTS] ADVERTENCIA: no se encontró voz en español.")
            print(f"      Usando: {v.name}. El robot va a sonar en otro idioma.")
            print(f"      En Linux: sudo apt-get install espeak-ng")
            print(f"                 sudo apt-get install mbrola mbrola-es1 mbrola-es2")
            print(f"      En macOS: instalar voz 'Mónica' o 'Paulina' desde Preferencias.")
            return engine

        except Exception as e:
            print(f"[TTS] No se pudo iniciar pyttsx3: {e}")
            print("      En Linux: sudo apt-get install espeak-ng")
            return None

    # ──────────────────────────────────────────────────────────────────
    # API pública — preparar / reproducir / hablar
    # ──────────────────────────────────────────────────────────────────
    def preparar(self, texto):
        """
        Con pyttsx3 no hay pre-generación de archivo; la síntesis es
        instantánea y local. Este método existe para mantener la interfaz
        compatible con main.py — simplemente guarda el texto pendiente.
        """
        self._texto_pendiente = texto
        return True

    def reproducir(self):
        """Reproduce el texto que preparar() guardó."""
        if self.modo_texto or self._engine is None:
            return
        texto = getattr(self, "_texto_pendiente", "")
        if not texto:
            return
        self._hablar_sync(texto)

    def hablar(self, texto):
        """Genera y reproduce en un solo paso."""
        print(f"\nROBI: {texto}\n")
        if self.modo_texto or self._engine is None:
            return
        self._hablar_sync(texto)

    def precalentar(self, texto):
        """No-op con pyttsx3 (síntesis local, no hay que pre-generar nada)."""
        pass

    def _hablar_sync(self, texto):
        with self._lock_tts:
            try:
                self._engine.say(texto)
                self._engine.runAndWait()
                # Pausa para que el eco se disipe antes de abrir el micrófono
                time.sleep(0.3)
            except Exception as e:
                print(f"[TTS] Error al hablar: {e}")
                # Reintentar reiniciando el motor
                self._engine = self._init_pyttsx3()

    # ──────────────────────────────────────────────────────────────────
    # STT
    # ──────────────────────────────────────────────────────────────────
    def escuchar(self):
        """Escucha por micrófono o lee de la web (modo texto) según el modo."""
        if self.modo_texto:
            return self._escuchar_web()
        return self._escuchar_microfono()

    def _escuchar_web(self):
        """En modo texto, espera que el usuario escriba en la interfaz web."""
        ruta = os.path.join(os.path.dirname(__file__), "respuesta_pendiente.json")
        # Limpiar respuesta anterior si existe
        try:
            os.remove(ruta)
        except FileNotFoundError:
            pass
        print("Esperando respuesta desde la web...")
        timeout = 60
        inicio = time.time()
        while time.time() - inicio < timeout:
            if os.path.isfile(ruta):
                try:
                    with open(ruta, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    respuesta = (data.get("respuesta") or "").strip()
                    os.remove(ruta)
                    print(f"[Web] Respuesta recibida: {respuesta}")
                    return respuesta.lower()
                except Exception:
                    pass
            time.sleep(0.2)
        print("[Web] Timeout esperando respuesta.")
        return ""

    def _escuchar_microfono(self):
        """Escucha por micrófono usando SpeechRecognition.

        Manejo robusto de errores: si el módulo no está instalado, o si el
        micro no está disponible, devuelve "" sin romper con NameError.
        Todos los except específicos (sr.WaitTimeoutError etc.) van DENTRO
        del try donde `sr` está definido, no afuera donde podría no existir.
        """
        # Importar sr primero, afuera del try, para poder fallar limpio
        try:
            import speech_recognition as sr
        except ImportError:
            print("[Error] SpeechRecognition no instalado. Instalá con: pip install SpeechRecognition")
            self._fallos_stt += 1
            return ""

        try:
            recognizer = sr.Recognizer()
            # dynamic_energy_threshold deja que el reconocedor se adapte al
            # ruido ambiente automáticamente. Esto es importante en aulas
            # donde el nivel de ruido cambia entre sesiones.
            recognizer.dynamic_energy_threshold = True
            # Umbral mínimo más bajo (250 en lugar de 400) para captar
            # voces suaves de niños de 6-7 años. Antes, con 400, voces
            # tímidas no superaban el umbral y el STT se quedaba esperando.
            # El dynamic_energy_threshold ajustará hacia arriba si hay
            # mucho ruido, pero el piso bajo permite captar a los más
            # tímidos.
            recognizer.energy_threshold = 250

            with sr.Microphone() as source:
                # Calibrar rápido al ruido ambiente actual (0.5s en lugar
                # de 0.3s para una muestra más representativa del aula)
                recognizer.adjust_for_ambient_noise(source, duration=0.5)
                # El adjust_for_ambient_noise setea energy_threshold según
                # el ruido medido. Si ese valor es muy alto (aula ruidosa),
                # lo bajamos a un máximo de 600 para no ahogar al niño.
                # Si es muy bajo (aula silenciosa), lo subimos a un mínimo
                # de 250 para no captar respiraciones.
                recognizer.energy_threshold = max(250, min(recognizer.energy_threshold, 600))
                print(f"Escuchando... (umbral={recognizer.energy_threshold:.0f})")
                # timeout más corto (5s en lugar de 8s) para no generar
                # silencio incómodo. phrase_time_limit más largo (8s en
                # lugar de 5s) para dar tiempo a niños que tartamudean o
                # piensan antes de responder.
                audio = recognizer.listen(source, timeout=5, phrase_time_limit=8)
            texto = recognizer.recognize_google(audio, language="es-ES")
            print(f"[STT detectó]: {texto}")
            self._fallos_stt = 0
            return texto.strip().lower()
        except sr.WaitTimeoutError:
            print("[STT] No escuché nada en 5 segundos.")
            self._fallos_stt += 1
            return ""
        except sr.UnknownValueError:
            print("[STT] No pude entender lo que dijiste.")
            self._fallos_stt += 1
            return ""
        except sr.RequestError as e:
            print(f"[STT] Error de red con Google: {e}")
            self._fallos_stt += 1
            return ""
        except OSError as e:
            # Micro no disponible / PyAudio no instalado
            print(f"[STT] No hay micrófono disponible: {e}")
            print("      En Linux: sudo apt-get install portaudio19-dev python3-pyaudio")
            print("      En Windows: pip install pipwin && pipwin install pyaudio")
            self._fallos_stt += 1
            return ""
        except Exception as e:
            print(f"[STT] Error inesperado: {e}")
            self._fallos_stt += 1
            return ""
