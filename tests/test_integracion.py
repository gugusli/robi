"""
test_integracion.py — Tests de integración para el flujo de alfabetización.

Verifica que el ciclo de modos (PRESENTAR → PREGUNTAR → ALENTAR/AYUDAR/REVELAR)
funcione correctamente de extremo a extremo, y que la integración con ai.py
y memoria.py no esté rota.
"""
import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from unittest.mock import patch, MagicMock
from estado import RobiEstado, Modo
import json
import tempfile


# ── Datos de prueba ────────────────────────────────────────────────────────────
def _actividad(id, respuesta="p", variantes=None):
    return {
        "id": id,
        "tipo": "completar_palabra",
        "letra_foco": "P",
        "palabra": "perro",
        "palabra_incompleta": "_erro",
        "imagen": "perro.png",
        "pregunta": "¿Con qué letra empieza?",
        "respuesta_esperada": respuesta,
        "variantes_validas": variantes or ["pe", "p"],
        "pista": "Pensá en el sonido al principio.",
        "grupo_objetivo": ["A", "B", "C"],
        "dificultad": 1,
    }


ACTIVIDADES = [_actividad("act_1"), _actividad("act_2"), _actividad("act_3")]


# ── Tests de integración ───────────────────────────────────────────────────────
class TestIntegracionRobi:
    def setup_method(self):
        self.tmp = tempfile.mkdtemp()
        import memoria
        memoria.SESIONES_DIR = self.tmp
        import ai
        ai._llaves = ["sk-test"]
        ai._indice_actual = 0

    def test_flujo_completo_respuestas_correctas(self):
        """Sesión completa donde el chico responde bien todas las actividades."""
        estado = RobiEstado(ACTIVIDADES, grupo="B")
        assert estado.modo == Modo.PRESENTAR
        for i in range(3):
            # PRESENTAR → PREGUNTAR (esto lo maneja main.py, lo simulamos aquí)
            estado.modo = Modo.PREGUNTAR
            resultado = estado.evaluar_respuesta("p")
            assert resultado == "CORRECTO"
            assert estado.modo == Modo.ALENTAR
            estado.avanzar_actividad()
        assert estado.modo == Modo.FINALIZAR
        assert len(estado.historial_qa) == 3
        for entry in estado.historial_qa:
            assert entry["resultado"] == "CORRECTO"

    def test_flujo_con_error_y_revelar_grupo_b(self):
        """Grupo B: 3 errores consecutivos llevan a REVELAR."""
        estado = RobiEstado(ACTIVIDADES, grupo="B")
        estado.modo = Modo.PREGUNTAR
        r1 = estado.evaluar_respuesta("z")
        assert r1 == "INCORRECTO"
        assert estado.modo == Modo.AYUDAR
        assert estado.intentos_fallidos == 1
        r2 = estado.evaluar_respuesta("z")
        assert r2 == "INCORRECTO"
        assert estado.modo == Modo.AYUDAR
        assert estado.intentos_fallidos == 2
        r3 = estado.evaluar_respuesta("z")
        assert r3 == "REVELADO"
        assert estado.modo == Modo.REVELAR
        # Avanzar después de REVELAR
        estado.avanzar_actividad()
        assert estado.actividad_actual_idx == 1
        assert estado.modo == Modo.PRESENTAR
        assert estado.intentos_fallidos == 0

    def test_flujo_con_error_y_revelar_grupo_a(self):
        """Grupo A: solo 2 errores antes de REVELAR."""
        estado = RobiEstado(ACTIVIDADES, grupo="A")
        estado.modo = Modo.PREGUNTAR
        estado.evaluar_respuesta("z")
        r2 = estado.evaluar_respuesta("z")
        assert r2 == "REVELADO"
        assert estado.modo == Modo.REVELAR

    def test_flujo_con_error_y_revelar_grupo_c(self):
        """Grupo C: 4 errores antes de REVELAR."""
        estado = RobiEstado(ACTIVIDADES, grupo="C")
        estado.modo = Modo.PREGUNTAR
        for _ in range(3):
            r = estado.evaluar_respuesta("z")
            assert r == "INCORRECTO"
        r4 = estado.evaluar_respuesta("z")
        assert r4 == "REVELADO"

    def test_aluvio_de_respuestas_vacias(self):
        """Respuestas vacías cuentan como incorrectas."""
        estado = RobiEstado(ACTIVIDADES, grupo="A")
        estado.modo = Modo.PREGUNTAR
        r = estado.evaluar_respuesta("")
        assert r == "INCORRECTO"
        assert estado.modo == Modo.AYUDAR

    def test_pistas_y_respuesta_correcta_funcionan(self):
        estado = RobiEstado(ACTIVIDADES)
        assert estado.obtener_pista() == "Pensá en el sonido al principio."
        assert estado.obtener_respuesta_correcta() == "p"

    def test_mayusculas_acentos_no_afectan(self):
        """Normalización: 'P' mayúscula debe evaluarse como correcta."""
        estado = RobiEstado(ACTIVIDADES)
        estado.modo = Modo.PREGUNTAR
        r = estado.evaluar_respuesta("P")
        assert r == "CORRECTO"

    def test_system_prompt_incluye_historial(self):
        """construir_system_prompt incluye el historial de la sesión."""
        from main import construir_system_prompt
        estado = RobiEstado(ACTIVIDADES, grupo="B")
        estado.historial_qa.append({
            "actividad_id": "act_1",
            "letra_foco": "P",
            "palabra": "perro",
            "pregunta": "¿Con qué letra empieza?",
            "respuesta_nino": "z",
            "resultado": "INCORRECTO",
            "intentos_fallidos": 1,
        })
        resultado = construir_system_prompt("BASE {modo}", estado, "Ana")
        assert "Ana" in resultado
        assert "INCORRECTO" in resultado
        assert "z" in resultado
        assert "HISTORIAL" in resultado

    def test_system_prompt_incluye_grupo(self):
        """El system prompt expone el grupo pedagógico para que el LLM ajuste el tono."""
        from main import construir_system_prompt
        estado = RobiEstado(ACTIVIDADES, grupo="C")
        resultado = construir_system_prompt("BASE {modo}", estado, "Luana")
        assert "C" in resultado
        assert "Luana" in resultado

    def test_rotacion_de_llaves_en_llamada_llm(self):
        """ai.py rota de API key cuando la primera falla."""
        import ai
        ai._llaves = []
        ai._indice_actual = 0
        resp_ok = MagicMock()
        resp_ok.json.return_value = {
            "choices": [{"message": {"content": "respuesta exitosa"}}]
        }
        mock_post = MagicMock()
        mock_post.side_effect = [Exception("timeout"), resp_ok]
        with patch("ai.requests.post", mock_post):
            with patch.dict(os.environ, {
                "OPENROUTER_API_KEY": "sk-fallo",
                "OPENROUTER_API_KEY_2": "sk-funciona",
            }):
                resultado = ai.llamar_llm("prompt")
        assert resultado == "respuesta exitosa"
        assert ai._indice_actual == 1

    def test_avanzar_mas_alla_del_ultimo_pone_finalizar(self):
        estado = RobiEstado(ACTIVIDADES, actividad_actual_idx=2)
        estado.avanzar_actividad()
        assert estado.modo == Modo.FINALIZAR

    def test_filtrado_por_grupo_en_main(self):
        """_filtrar_por_grupo devuelve solo actividades del grupo pedido."""
        from main import _filtrar_por_grupo
        actividades = [
            {**_actividad("solo_a"), "grupo_objetivo": ["A"]},
            {**_actividad("a_y_b"), "grupo_objetivo": ["A", "B"]},
            {**_actividad("todos"), "grupo_objetivo": ["A", "B", "C"]},
        ]
        res_a = _filtrar_por_grupo(actividades, "A")
        assert len(res_a) == 3
        res_b = _filtrar_por_grupo(actividades, "B")
        assert len(res_b) == 2
        assert all("B" in a["grupo_objetivo"] for a in res_b)
        res_c = _filtrar_por_grupo(actividades, "C")
        assert len(res_c) == 1

    def test_seleccion_prioriza_no_hechas(self):
        """_seleccionar_actividades_para_sesion prioriza actividades no hechas."""
        from main import _seleccionar_actividades_para_sesion
        acts = [_actividad(f"act_{i}") for i in range(6)]
        ya_hechas = {"act_0", "act_1", "act_2"}
        seleccion = _seleccionar_actividades_para_sesion(acts, ya_hechas, n=3)
        ids_sel = {a["id"] for a in seleccion}
        # Ninguna de las ya hechas debe aparecer (si hay suficientes sin hacer)
        assert not ids_sel.intersection(ya_hechas)

    def test_seleccion_reinicia_cuando_todas_hechas(self):
        """Si todas las actividades ya fueron hechas, reinicia el ciclo."""
        from main import _seleccionar_actividades_para_sesion
        acts = [_actividad(f"act_{i}") for i in range(3)]
        ya_hechas = {"act_0", "act_1", "act_2"}
        seleccion = _seleccionar_actividades_para_sesion(acts, ya_hechas, n=3)
        assert len(seleccion) == 3
