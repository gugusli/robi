"""
test_main.py — Tests para las funciones utilitarias de main.py.
"""
import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from main import construir_system_prompt
from estado import RobiEstado, Modo


def _actividad(id="act_1"):
    return {
        "id": id,
        "tipo": "completar_palabra",
        "letra_foco": "M",
        "palabra": "mamá",
        "palabra_incompleta": "_amá",
        "imagen": "mama.png",
        "pregunta": "¿Con qué letra empieza?",
        "respuesta_esperada": "m",
        "variantes_validas": ["ma", "m"],
        "pista": "Juntá los labios y hacé el sonido mmm.",
        "grupo_objetivo": ["A", "B", "C"],
        "dificultad": 1,
    }


class TestMain:
    def test_construir_system_prompt_incluye_base(self):
        estado = RobiEstado([_actividad()], grupo="B")
        resultado = construir_system_prompt("BASE PROMPT {modo}", estado, "Ana")
        assert "BASE PROMPT" in resultado

    def test_construir_system_prompt_reemplaza_modo(self):
        estado = RobiEstado([_actividad()], grupo="B")
        estado.modo = Modo.PREGUNTAR
        resultado = construir_system_prompt("modo: {modo}", estado, "Ana")
        assert "PREGUNTAR" in resultado
        assert "{modo}" not in resultado

    def test_construir_system_prompt_incluye_nombre(self):
        estado = RobiEstado([_actividad()], grupo="A")
        resultado = construir_system_prompt("base {modo}", estado, "Martín")
        assert "Martín" in resultado

    def test_construir_system_prompt_incluye_grupo(self):
        estado = RobiEstado([_actividad()], grupo="C")
        resultado = construir_system_prompt("base {modo}", estado, "Ana")
        assert "C" in resultado

    def test_construir_system_prompt_incluye_datos_actividad(self):
        estado = RobiEstado([_actividad()], grupo="B")
        resultado = construir_system_prompt("base {modo}", estado, "Ana")
        assert "mamá" in resultado  # palabra
        assert "_amá" in resultado  # palabra_incompleta
        assert "M" in resultado  # letra_foco
        assert "m" in resultado  # respuesta_esperada

    def test_construir_system_prompt_sin_historial(self):
        estado = RobiEstado([_actividad()], grupo="B")
        resultado = construir_system_prompt("base {modo}", estado, "Ana")
        assert "sesión recién iniciada" in resultado

    def test_construir_system_prompt_con_historial(self):
        estado = RobiEstado([_actividad()], grupo="B")
        estado.historial_qa.append({
            "actividad_id": "act_1",
            "letra_foco": "M",
            "palabra": "mamá",
            "pregunta": "¿Con qué letra empieza?",
            "respuesta_nino": "z",
            "resultado": "INCORRECTO",
            "intentos_fallidos": 1,
        })
        resultado = construir_system_prompt("base {modo}", estado, "Ana")
        assert "INCORRECTO" in resultado
        assert "mamá" in resultado
        assert "z" in resultado
