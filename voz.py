"""
voz.py — Entrada/salida de voz de Robi.

TTS: win32com.client → SAPI5 (Helena, offline, sin restricción de hilo).
     Fallback: pyttsx3 si win32com no está disponible.
STT: SpeechRecognition con Vosk (offline) como primario.
     Fallback: Google Speech si Vosk no está instalado.
Modo texto: conserva la voz de salida; las respuestas llegan desde la web.
"""

import json
import os
import time
import threading

import config


class Voz:
    def __init__(self, modo_texto=False, velocidad=0):
        self.modo_texto = modo_texto
        self.velocidad = velocidad   # 0 normal, negativo = más lento (niños)
        self._fallos_stt = 0
        self._texto_pendiente = ""
        self._tts_backend = None   # 'sapi', 'pyttsx3', None
        self._engine = None        # solo usado por pyttsx3
        self._sapi_voice_id = None # solo usado por sapi
        self._lock_tts = threading.Lock()
        self._vosk_model = None    # cargado lazy en primer uso
        self.turno_respuesta_id = None  # identifica la pregunta activa en el frontend
        # modo_texto selecciona cómo entra la respuesta (web), no si Robi habla.
        self._iniciar_tts()

    # ──────────────────────────────────────────────────────────────────
    # Inicialización TTS
    # ──────────────────────────────────────────────────────────────────

    def _iniciar_tts(self):
        if self._init_sapi():
            self._tts_backend = 'sapi'
            return
        if self._init_pyttsx3():
            self._tts_backend = 'pyttsx3'
            return
        print("[TTS] Sin motor de voz disponible. El sistema funcionará sin audio.")

    def _init_sapi(self):
        """
        Inicializa SAPI5 via win32com.client.
        win32com crea el objeto COM en el hilo que lo llama, lo que evita
        el bug de SAPI5 con threading que afecta a pyttsx3.
        """
        try:
            import win32com.client
            sapi = win32com.client.Dispatch("SAPI.SpVoice")
            voices = sapi.GetVoices()
            helena_id = None
            for i in range(voices.Count):
                v = voices.Item(i)
                desc = v.GetDescription()
                if "Helena" in desc or "helena" in desc:
                    helena_id = v
                    print(f"[TTS] SAPI5 — voz seleccionada: {desc}")
                    break
            if helena_id is None and voices.Count > 0:
                helena_id = voices.Item(0)
                print(f"[TTS] SAPI5 — voz fallback: {voices.Item(0).GetDescription()}")
            if helena_id:
                sapi.Voice = helena_id
            sapi.Rate = self.velocidad   # 0 normal, -2 infantil/lenta, -3 muy lenta
            sapi.Volume = 100
            self._sapi = sapi
            return True
        except Exception as e:
            print(f"[TTS] win32com no disponible: {e}")
            return False

    def _init_pyttsx3(self):
        """Fallback: pyttsx3. Funciona pero puede colgarse en algunos sistemas."""
        try:
            import pyttsx3
            e = pyttsx3.init()
            voices = e.getProperty("voices")
            if voices:
                for v in voices:
                    if "Helena" in (v.name or "") or "helena" in (v.name or "").lower():
                        e.setProperty("voice", v.id)
                        print(f"[TTS] pyttsx3 — voz: {v.name}")
                        break
                else:
                    # Buscar cualquier voz en español
                    for v in voices:
                        nombre = (v.name or "").lower()
                        if any(x in nombre for x in ("spanish", "español", "monica", "diego", "jorge")):
                            e.setProperty("voice", v.id)
                            print(f"[TTS] pyttsx3 — voz español: {v.name}")
                            break
            e.setProperty("rate", 130 + self.velocidad * 15)
            e.setProperty("volume", 1.0)
            self._engine = e
            return True
        except Exception as e:
            print(f"[TTS] pyttsx3 no disponible: {e}")
            return False

    # ──────────────────────────────────────────────────────────────────
    # API pública
    # ──────────────────────────────────────────────────────────────────

    def preparar(self, texto):
        self._texto_pendiente = texto
        return True

    def reproducir(self):
        texto = self._texto_pendiente
        self._texto_pendiente = ""
        if self._tts_backend is not None and texto:
            self._hablar_sync(texto)

    def hablar(self, texto):
        print(f"\nROBI: {texto}\n")
        if self._tts_backend is None:
            return
        self._hablar_sync(texto)

    def precalentar(self, texto):
        pass

    # ──────────────────────────────────────────────────────────────────
    # TTS interno
    # ──────────────────────────────────────────────────────────────────

    def _hablar_sync(self, texto):
        with self._lock_tts:
            if config.esta_muteado():
                return  # docente silenció a Robi: no se dice nada
            try:
                if self._tts_backend == 'sapi':
                    self._hablar_sapi(texto)
                elif self._tts_backend == 'pyttsx3' and self._engine:
                    self._hablar_pyttsx3(texto)
            except Exception as e:
                print(f"[TTS] Error al hablar: {e}")

    def _hablar_sapi(self, texto):
        """
        SAPI5 via win32com. Crea un objeto SpVoice nuevo en cada llamada
        para evitar problemas de estado entre frases consecutivas.
        SVSFDefault (0) = síncrono, bloquea hasta terminar de hablar.
        """
        try:
            import win32com.client
            sapi = win32com.client.Dispatch("SAPI.SpVoice")
            voices = self._sapi.GetVoices()
            for i in range(voices.Count):
                v = voices.Item(i)
                if "Helena" in v.GetDescription():
                    sapi.Voice = v
                    break
            sapi.Rate = self.velocidad
            sapi.Volume = 100
            sapi.Speak(texto, 0)  # 0 = SVSFDefault (síncrono)
        except Exception as e:
            print(f"[TTS] SAPI5 error: {e}")

    def _hablar_pyttsx3(self, texto):
        """pyttsx3 con timeout de 15s para no bloquear indefinidamente."""
        ok = []

        def _say():
            try:
                self._engine.say(texto)
                self._engine.runAndWait()
                ok.append(True)
            except Exception:
                pass

        t = threading.Thread(target=_say, daemon=True)
        t.start()
        t.join(15.0)
        if not ok:
            print("[TTS] pyttsx3 no respondió en 15s. Sin audio para esta frase.")

    # ──────────────────────────────────────────────────────────────────
    # STT
    # ──────────────────────────────────────────────────────────────────
    #
    # escuchar() devuelve (texto, estado) para que main.py distinga:
    #   ("texto", "ok")        → se reconoció algo; texto puede ser "" si
    #                            el reconocimiento quedó vacío (no penaliza)
    #   ("", "no_escucho")     → timeout o audio no inteligible
    #   ("", "error")          → falla técnica (sin mic, red, etc.)
    # main.py solo cuenta como intento pedagógico las respuestas "ok"
    # que resultan incorrectas. Los fallos de reconocimiento NO penalizan.

    def _check_web_response(self):
        ruta = os.path.join(os.path.dirname(__file__), "respuesta_pendiente.json")
        if os.path.isfile(ruta):
            try:
                with open(ruta, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if (
                    self.turno_respuesta_id
                    and data.get("turno_respuesta_id") != self.turno_respuesta_id
                ):
                    os.remove(ruta)
                    print("[Web] Respuesta de una pregunta anterior descartada.")
                    return None
                respuesta = (data.get("respuesta") or "").strip()
                os.remove(ruta)
                print(f"[Web] Respuesta recibida: {respuesta}")
                return (respuesta.lower(), "ok")
            except Exception:
                pass
        return None

    def escuchar(self):
        if config.esta_muteado():
            if self._hay_finalizacion_pendiente():
                comando = self._check_control_docente()
                if comando is not None:
                    return self._resultado_control_docente(comando)
            # Docente silenció a Robi: no se escucha al chico sin avisar.
            return ("", "error")
        comando = self._check_control_docente()
        if comando is not None:
            return self._resultado_control_docente(comando)
        web_resp = self._check_web_response()
        if web_resp is not None:
            self._fallos_stt = 0
            return web_resp
        if self.modo_texto:
            return self._escuchar_web()
        respuesta = self._escuchar_microfono()
        comando = self._check_control_docente()
        if comando is not None:
            return self._resultado_control_docente(comando)
        return respuesta

    def _resultado_control_docente(self, comando):
        self._descartar_respuesta_web()
        if isinstance(comando, dict) and comando.get("accion") == "finalizar":
            return ("", "finalizar")
        return (json.dumps(comando, ensure_ascii=False), "docente")

    def _hay_finalizacion_pendiente(self):
        ruta = config.CONTROL_DOCENTE_PATH
        for candidato in (ruta, ruta + ".tomado"):
            try:
                with open(candidato, "r", encoding="utf-8") as f:
                    if json.load(f).get("accion") == "finalizar":
                        return True
            except (OSError, ValueError, AttributeError):
                continue
        return False

    def _check_control_docente(self):
        ruta = config.CONTROL_DOCENTE_PATH
        tomado = ruta + ".tomado"
        try:
            # Reclamar el archivo con un rename atómico: si el panel escribe
            # otra selección al mismo tiempo, no se borra el comando nuevo.
            os.replace(ruta, tomado)
        except FileNotFoundError:
            return None
        except OSError:
            return None
        try:
            with open(tomado, "r", encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return None
        finally:
            try:
                os.remove(tomado)
            except FileNotFoundError:
                pass

    def _descartar_respuesta_web(self):
        ruta = os.path.join(os.path.dirname(__file__), "respuesta_pendiente.json")
        try:
            os.remove(ruta)
        except FileNotFoundError:
            pass

    def _escuchar_web(self):
        ruta = os.path.join(os.path.dirname(__file__), "respuesta_pendiente.json")
        try:
            os.remove(ruta)
        except FileNotFoundError:
            pass
        print("Esperando respuesta desde la web...")
        inicio = time.time()
        while time.time() - inicio < 60:
            comando = self._check_control_docente()
            if comando is not None:
                return self._resultado_control_docente(comando)
            web_resp = self._check_web_response()
            if web_resp is not None:
                self._fallos_stt = 0
                return web_resp
            time.sleep(0.2)
        print("[Web] Timeout esperando respuesta.")
        return ("", "no_escucho")

    def _escuchar_microfono(self):
        try:
            import speech_recognition as sr
        except ImportError:
            print("[Error] SpeechRecognition no instalado.")
            self._fallos_stt += 1
            return ("", "error")

        try:
            recognizer = sr.Recognizer()
            recognizer.dynamic_energy_threshold = True
            recognizer.energy_threshold = 250

            with sr.Microphone() as source:
                recognizer.adjust_for_ambient_noise(source, duration=0.5)
                recognizer.energy_threshold = max(250, min(recognizer.energy_threshold, 600))
                print(f"Escuchando... (umbral={recognizer.energy_threshold:.0f})")
                audio = recognizer.listen(source, timeout=5, phrase_time_limit=8)

            # Intentar Vosk primero (offline)
            texto = self._reconocer_vosk(recognizer, audio)
            if texto is not None:
                print(f"[STT Vosk]: {texto}")
                if not texto:
                    # Se escuchó algo pero Vosk no devolvió texto
                    return ("", "no_escucho")
                self._fallos_stt = 0
                return (texto, "ok")

            # Fallback: Google (requiere internet)
            texto = recognizer.recognize_google(audio, language="es-AR")
            print(f"[STT Google]: {texto}")
            if not texto.strip():
                return ("", "no_escucho")
            self._fallos_stt = 0
            return (texto.strip().lower(), "ok")

        except sr.WaitTimeoutError:
            print("[STT] No escuché nada en 5 segundos.")
            self._fallos_stt += 1
            return ("", "no_escucho")
        except sr.UnknownValueError:
            print("[STT] No pude entender lo que dijiste.")
            self._fallos_stt += 1
            return ("", "no_escucho")
        except sr.RequestError as e:
            print(f"[STT] Error de red con Google: {e}")
            self._fallos_stt += 1
            return ("", "error")
        except OSError as e:
            print(f"[STT] No hay micrófono disponible: {e}")
            self._fallos_stt += 1
            return ("", "error")
        except Exception as e:
            print(f"[STT] Error inesperado: {e}")
            self._fallos_stt += 1
            return ("", "error")

    def _reconocer_vosk(self, recognizer, audio):
        """
        Intenta reconocer con Vosk (offline).
        Retorna el texto reconocido, o None si Vosk no está disponible.
        El modelo español de Vosk debe estar en ./vosk-model-es/
        Descarga: https://alphacephei.com/vosk/models (vosk-model-small-es-0.42)
        """
        try:
            from vosk import Model, KaldiRecognizer
            import json as _json

            modelo_path = os.path.join(os.path.dirname(__file__), "vosk-model-es")
            if not os.path.isdir(modelo_path):
                return None  # modelo no descargado, usar Google

            if self._vosk_model is None:
                self._vosk_model = Model(modelo_path)

            wav_data = audio.get_wav_data(convert_rate=16000, convert_width=2)
            rec = KaldiRecognizer(self._vosk_model, 16000)
            rec.AcceptWaveform(wav_data)
            result = _json.loads(rec.FinalResult())
            return result.get("text", "").strip().lower() or None
        except ImportError:
            return None  # vosk no instalado
        except Exception:
            return None
