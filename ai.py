import logging
import os
import time
import requests

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
MODELO = "meta-llama/llama-3.1-8b-instruct"
# Presupuesto total para el texto conversacional. Si se vence, main.py usa
# su respuesta pedagógica determinista para no demorar la voz.
TIMEOUT = 2.5
OLLAMA_MODEL = "llama3.2:3b"

_VARS_API_KEY = [
    "OPENROUTER_API_KEY",
    "OPENROUTER_API_KEY_2",
    "OPENROUTER_API_KEY_3",
    "OPENROUTER_API_KEY_4",
]

_llaves = []
_indice_actual = 0


def _recargar_llaves():
    global _llaves
    _llaves = [os.getenv(v) for v in _VARS_API_KEY if os.getenv(v)]
    if not _llaves:
        raise ValueError(
            "No hay ninguna OPENROUTER_API_KEY en el entorno. "
            "Configurala en el archivo .env"
        )


def _siguiente_llave():
    global _indice_actual
    _indice_actual = (_indice_actual + 1) % len(_llaves)
    return _llaves[_indice_actual]


def _llave_actual():
    if not _llaves:
        _recargar_llaves()
    return _llaves[_indice_actual]


def llamar_llm(system_prompt, historial=None):
    if historial is None:
        historial = []
    mensajes = [{"role": "system", "content": system_prompt}]
    mensajes.extend(historial)

    limite = time.monotonic() + TIMEOUT

    # Ollama requiere RAM y CPU adicionales. Se activa solo cuando la muestra
    # va a probar explícitamente el modelo local: ROBI_OLLAMA=1.
    if _ollama_habilitado():
        local = _llamar_ollama(mensajes, _timeout_restante(limite))
        if local:
            return local

    if not _llaves:
        try:
            _recargar_llaves()
        except ValueError:
            return ""

    for intento in range(len(_llaves)):
        restante = _timeout_restante(limite)
        if restante <= 0.1:
            break

        api_key = _llave_actual()
        headers = {
            "Authorization": f"Bearer {api_key}",
            "HTTP-Referer": "http://localhost",
            "X-Title": "ROBI",
            "Content-Type": "application/json",
        }

        payload = {
            "model": MODELO,
            "messages": mensajes,
            "temperature": 0.7,
            "max_tokens": 300,
        }

        try:
            resp = requests.post(
                OPENROUTER_URL,
                headers=headers,
                json=payload,
                timeout=(restante / 2, restante / 2),
            )
            resp.raise_for_status()
            data = resp.json()
            return data["choices"][0]["message"]["content"].strip()
        except Exception as e:
            logging.debug(f"[Error OpenRouter con llave {_indice_actual + 1}] %s", e)
            if intento < len(_llaves) - 1:
                _siguiente_llave()
            else:
                return ""
    return ""


def _ollama_habilitado():
    return os.getenv("ROBI_OLLAMA", "").strip().lower() in {"1", "true", "yes", "si", "sí"}


def _timeout_restante(limite):
    return max(0.0, limite - time.monotonic())


def _llamar_ollama(mensajes, timeout=TIMEOUT):
    if timeout <= 0:
        return ""
    try:
        resp = requests.post("http://localhost:11434/api/chat", json={
            "model": OLLAMA_MODEL, "messages": mensajes, "stream": False,
        }, timeout=(timeout / 2, timeout / 2))
        resp.raise_for_status()
        return resp.json()["message"]["content"].strip()
    except Exception as error:
        logging.debug("[Ollama fallback] %s", error)
        return ""
