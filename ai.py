import logging
import os
import requests

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
MODELO = "meta-llama/llama-3.1-8b-instruct"
TIMEOUT = 30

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
    if not _llaves:
        _recargar_llaves()

    mensajes = [{"role": "system", "content": system_prompt}]
    mensajes.extend(historial)

    for intento in range(len(_llaves)):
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
                OPENROUTER_URL, headers=headers, json=payload, timeout=TIMEOUT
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
