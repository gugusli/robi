"""
test_estado.py — Tests para la nueva máquina de estados de alfabetización.

La API de RobiEstado cambió respecto al sistema de cuentacuentos:
  - __init__(actividades, grupo, actividad_actual_idx) ← no más (fragmentos, id_int)
  - Modo.PRESENTAR en vez de Modo.NARRAR
  - intentos_fallidos en vez de intentos_ayuda
  - avanzar_actividad() en vez de avanzar_fragmento()
  - evaluar_respuesta() compara letra/palabra exacta, no similitud de oración
  - max_intentos varía según grupo (A=2, B=3, C=4)
"""
import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from estado import RobiEstado, Modo, MAX_INTENTOS_POR_GRUPO


# ── Datos de prueba ────────────────────────────────────────────────────────────
def _actividad(id="p_perro_01", respuesta="p", variantes=None, pista="pista test"):
    """Crea una actividad mínima válida para tests."""
    return {
        "id": id,
        "tipo": "completar_palabra",
        "letra_foco": "P",
        "palabra": "perro",
        "palabra_incompleta": "_erro",
        "imagen": "perro.png",
        "pregunta": "¿Con qué letra empieza?",
        "respuesta_esperada": respuesta,
        "variantes_validas": variantes if variantes is not None else ["pe", "p"],
        "pista": pista,
        "grupo_objetivo": ["A", "B", "C"],
        "dificultad": 1,
    }


ACTIVIDADES = [_actividad("act_1"), _actividad("act_2"), _actividad("act_3")]


# ── Tests de construcción ──────────────────────────────────────────────────────
class TestRobiEstado:
    def test_construccion_minima(self):
        estado = RobiEstado(ACTIVIDADES)
        assert estado.grupo == "B"  # grupo por defecto
        assert estado.actividad_actual_idx == 0
        assert estado.modo == Modo.PRESENTAR
        assert estado.intentos_fallidos == 0

    def test_construccion_con_grupo_a(self):
        estado = RobiEstado(ACTIVIDADES, grupo="A")
        assert estado.grupo == "A"
        assert estado.max_intentos == MAX_INTENTOS_POR_GRUPO["A"]

    def test_construccion_con_grupo_c(self):
        estado = RobiEstado(ACTIVIDADES, grupo="C")
        assert estado.grupo == "C"
        assert estado.max_intentos == MAX_INTENTOS_POR_GRUPO["C"]

    def test_construccion_grupo_minuscula_se_normaliza(self):
        estado = RobiEstado(ACTIVIDADES, grupo="a")
        assert estado.grupo == "A"

    def test_construccion_lista_vacia_lanza_error(self):
        import pytest
        with pytest.raises(ValueError):
            RobiEstado([])

    # ── actividad_actual ───────────────────────────────────────────────────────
    def test_actividad_actual_retorna_primera(self):
        estado = RobiEstado(ACTIVIDADES)
        assert estado.actividad_actual() == ACTIVIDADES[0]

    def test_actividad_actual_retorna_none_si_idx_fuera_de_rango(self):
        estado = RobiEstado(ACTIVIDADES, actividad_actual_idx=999)
        assert estado.actividad_actual() is None

    def test_hay_mas_actividades_verdadero(self):
        estado = RobiEstado(ACTIVIDADES)
        assert estado.hay_mas_actividades() is True

    def test_hay_mas_actividades_falso(self):
        estado = RobiEstado(ACTIVIDADES, actividad_actual_idx=3)
        assert estado.hay_mas_actividades() is False

    # ── evaluar_respuesta ──────────────────────────────────────────────────────
    def test_respuesta_exacta_correcta_cambia_a_ALENTAR(self):
        estado = RobiEstado(ACTIVIDADES)
        resultado = estado.evaluar_respuesta("p")
        assert resultado == "CORRECTO"
        assert estado.modo == Modo.ALENTAR
        assert estado.intentos_fallidos == 0

    def test_variante_valida_es_correcta(self):
        estado = RobiEstado(ACTIVIDADES)
        resultado = estado.evaluar_respuesta("pe")
        assert resultado == "CORRECTO"
        assert estado.modo == Modo.ALENTAR

    def test_mayuscula_se_normaliza_correctamente(self):
        estado = RobiEstado(ACTIVIDADES)
        resultado = estado.evaluar_respuesta("P")
        assert resultado == "CORRECTO"

    def test_respuesta_incorrecta_cambia_a_AYUDAR(self):
        estado = RobiEstado(ACTIVIDADES, grupo="B")
        resultado = estado.evaluar_respuesta("z")
        assert resultado == "INCORRECTO"
        assert estado.modo == Modo.AYUDAR
        assert estado.intentos_fallidos == 1

    def test_respuesta_vacia_cuenta_como_incorrecta(self):
        estado = RobiEstado(ACTIVIDADES)
        resultado = estado.evaluar_respuesta("")
        assert resultado == "INCORRECTO"
        assert estado.intentos_fallidos == 1

    def test_respuesta_que_empieza_con_letra_correcta_pero_no_es_variante_da_INCORRECTO(self):
        # Regresión: el bloque startswith anulaba variantes_validas marcando
        # como correcto cualquier texto que empezara con la letra esperada.
        # "loco" empieza con "l" pero no es "l" ni está en variantes_validas=["lu","l"].
        act_l = {
            "id": "l_luna_test",
            "tipo": "completar_palabra",
            "letra_foco": "L",
            "palabra": "luna",
            "palabra_incompleta": "_una",
            "imagen": "luna.png",
            "pregunta": "¿Con qué letra empieza esta palabra?",
            "respuesta_esperada": "l",
            "variantes_validas": ["lu", "l"],
            "pista": "pista",
            "grupo_objetivo": ["A", "B", "C"],
            "dificultad": 1,
        }
        estado = RobiEstado([act_l])
        resultado = estado.evaluar_respuesta("loco")
        assert resultado == "INCORRECTO", (
            "'loco' empieza con 'l' pero no es una variante válida — debe dar INCORRECTO"
        )
        assert estado.modo == Modo.AYUDAR
        # Verificar también que la respuesta correcta sí pasa
        estado2 = RobiEstado([act_l])
        assert estado2.evaluar_respuesta("l") == "CORRECTO"
        assert estado2.evaluar_respuesta("lu") == "CORRECTO"  # variante válida
        # La palabra COMPLETA no se acepta (cambio pedagógico: solo letra/sílaba)
        estado3 = RobiEstado([act_l])
        assert estado3.evaluar_respuesta("luna") == "INCORRECTO"

    def test_palabra_completa_NO_es_aceptada(self):
        """Cambio pedagógico: el chico debe decir la LETRA, no la palabra entera.

        Si dice "topo" cuando la respuesta esperada es "t", se evalúa como
        INCORRECTO. El objetivo es que el niño aprenda a aislar el sonido
        de la primera letra, no que diga la palabra de memoria.
        """
        act_t = {
            "id": "t_topo_test",
            "tipo": "completar_palabra",
            "letra_foco": "T",
            "palabra": "topo",
            "palabra_incompleta": "_opo",
            "imagen": "topo.png",
            "pregunta": "¿Con qué letra empieza esta palabra?",
            "respuesta_esperada": "t",
            "variantes_validas": ["to", "t"],
            "pista": "pista",
            "grupo_objetivo": ["A", "B", "C"],
            "dificultad": 1,
        }
        # La palabra COMPLETA es INCORRECTO
        estado = RobiEstado([act_t])
        assert estado.evaluar_respuesta("topo") == "INCORRECTO"
        assert estado.modo == Modo.AYUDAR
        # La letra sola es CORRECTO
        estado2 = RobiEstado([act_t])
        assert estado2.evaluar_respuesta("t") == "CORRECTO"
        # La sílaba (variante válida) también es CORRECTO
        estado3 = RobiEstado([act_t])
        assert estado3.evaluar_respuesta("to") == "CORRECTO"
        # Una palabra distinta que empieza con T da INCORRECTO
        estado4 = RobiEstado([act_t])
        assert estado4.evaluar_respuesta("taza") == "INCORRECTO"

    def test_grupo_a_revela_en_segundo_intento(self):
        estado = RobiEstado(ACTIVIDADES, grupo="A")
        assert estado.max_intentos == 2
        estado.evaluar_respuesta("z")
        resultado = estado.evaluar_respuesta("z")
        assert resultado == "REVELADO"
        assert estado.modo == Modo.REVELAR

    def test_grupo_b_revela_en_tercer_intento(self):
        estado = RobiEstado(ACTIVIDADES, grupo="B")
        assert estado.max_intentos == 3
        estado.evaluar_respuesta("z")
        estado.evaluar_respuesta("z")
        resultado = estado.evaluar_respuesta("z")
        assert resultado == "REVELADO"
        assert estado.modo == Modo.REVELAR

    def test_grupo_c_revela_en_cuarto_intento(self):
        estado = RobiEstado(ACTIVIDADES, grupo="C")
        assert estado.max_intentos == 4
        estado.evaluar_respuesta("z")
        estado.evaluar_respuesta("z")
        estado.evaluar_respuesta("z")
        resultado = estado.evaluar_respuesta("z")
        assert resultado == "REVELADO"
        assert estado.modo == Modo.REVELAR

    def test_sin_actividad_pone_FINALIZAR(self):
        estado = RobiEstado(ACTIVIDADES, actividad_actual_idx=999)
        resultado = estado.evaluar_respuesta("lo que sea")
        assert resultado is None
        assert estado.modo == Modo.FINALIZAR

    # ── avanzar_actividad ──────────────────────────────────────────────────────
    def test_avanzar_actividad_incrementa_idx(self):
        estado = RobiEstado(ACTIVIDADES)
        estado.avanzar_actividad()
        assert estado.actividad_actual_idx == 1
        assert estado.modo == Modo.PRESENTAR

    def test_avanzar_actividad_reinicia_intentos(self):
        estado = RobiEstado(ACTIVIDADES)
        estado.evaluar_respuesta("z")  # 1 intento fallido
        estado.evaluar_respuesta("p")  # correcto
        estado.avanzar_actividad()
        assert estado.intentos_fallidos == 0

    def test_avanzar_ultima_actividad_pone_FINALIZAR(self):
        estado = RobiEstado(ACTIVIDADES, actividad_actual_idx=2)
        estado.avanzar_actividad()
        assert estado.modo == Modo.FINALIZAR

    # ── helpers ───────────────────────────────────────────────────────────────
    def test_obtener_pista_retorna_pista(self):
        estado = RobiEstado([_actividad(pista="Pensá en la P de perro")])
        assert estado.obtener_pista() == "Pensá en la P de perro"

    def test_obtener_pista_sin_campo_retorna_default(self):
        act = _actividad()
        del act["pista"]
        estado = RobiEstado([act])
        assert "Pensá" in estado.obtener_pista()

    def test_obtener_respuesta_correcta(self):
        estado = RobiEstado(ACTIVIDADES)
        assert estado.obtener_respuesta_correcta() == "p"

    def test_obtener_palabra_incompleta(self):
        estado = RobiEstado(ACTIVIDADES)
        assert estado.obtener_palabra_incompleta() == "_erro"

    def test_obtener_imagen(self):
        estado = RobiEstado(ACTIVIDADES)
        assert estado.obtener_imagen() == "perro.png"

    # ── historial_qa ──────────────────────────────────────────────────────────
    def test_historial_se_actualiza_en_correcto(self):
        estado = RobiEstado(ACTIVIDADES)
        estado.evaluar_respuesta("p")
        assert len(estado.historial_qa) == 1
        entry = estado.historial_qa[0]
        assert entry["resultado"] == "CORRECTO"
        assert entry["respuesta_nino"] == "p"
        assert entry["actividad_id"] == "act_1"
        assert entry["letra_foco"] == "P"

    def test_historial_se_actualiza_en_incorrecto(self):
        estado = RobiEstado(ACTIVIDADES)
        estado.evaluar_respuesta("z")
        assert len(estado.historial_qa) == 1
        assert estado.historial_qa[0]["resultado"] == "INCORRECTO"

    def test_historial_acumula_multiples_respuestas(self):
        estado = RobiEstado(ACTIVIDADES)
        estado.evaluar_respuesta("z")
        estado.evaluar_respuesta("p")
        assert len(estado.historial_qa) == 2

    # ── serializar ────────────────────────────────────────────────────────────
    def test_serializar_contiene_todos_los_campos_del_contrato(self):
        """serializar() debe devolver exactamente los campos que espera el frontend."""
        estado = RobiEstado(ACTIVIDADES, grupo="B")
        d = estado.serializar()
        # Campos del contrato visual (los que el frontend necesita)
        campos_contrato = {"modo", "letra_foco", "palabra", "palabra_incompleta",
                           "imagen", "grupo", "pista", "robi_dice",
                           "escuchando", "modo_texto"}
        # Campos extra de depuración
        campos_debug = {"intentos_fallidos", "max_intentos", "actividad_id",
                        "total_actividades", "actividad_idx"}
        assert campos_contrato.issubset(d.keys()), "Faltan campos del contrato visual"
        assert campos_debug.issubset(d.keys()), "Faltan campos de depuración"

    def test_serializar_incluye_robi_dice_vacio_por_defecto(self):
        """Por defecto, robi_dice es string vacío (Robi no está diciendo nada)."""
        estado = RobiEstado(ACTIVIDADES, grupo="B")
        assert estado.serializar()["robi_dice"] == ""

    def test_serializar_refleja_robi_dice_seteado(self):
        """Cuando main.py setea estado.robi_dice, el serializar lo refleja."""
        estado = RobiEstado(ACTIVIDADES, grupo="B")
        estado.robi_dice = "¡Bienvenido de vuelta, Ana!"
        assert estado.serializar()["robi_dice"] == "¡Bienvenido de vuelta, Ana!"

    def test_serializar_refleja_modo_actual(self):
        estado = RobiEstado(ACTIVIDADES, grupo="A")
        estado.modo = Modo.PREGUNTAR
        assert estado.serializar()["modo"] == "PREGUNTAR"

    def test_serializar_refleja_datos_de_actividad(self):
        estado = RobiEstado(ACTIVIDADES, grupo="B")
        d = estado.serializar()
        assert d["palabra"] == "perro"
        assert d["letra_foco"] == "P"
        assert d["imagen"] == "perro.png"
        assert d["grupo"] == "B"

    def test_serializar_sin_actividad_devuelve_campos_vacios(self):
        """Con idx fuera de rango (sesión terminada) los campos visuales son strings vacíos."""
        estado = RobiEstado(ACTIVIDADES, actividad_actual_idx=999)
        d = estado.serializar()
        assert d["palabra"] == ""
        assert d["letra_foco"] == ""
        assert d["actividad_id"] is None
        assert d["modo"] == "PRESENTAR"  # modo inicial, no ha cambiado

    def test_serializar_es_json_serializable(self):
        """El resultado de serializar() debe poder volcarse a JSON sin errores."""
        import json
        estado = RobiEstado(ACTIVIDADES, grupo="C")
        estado.evaluar_respuesta("z")
        try:
            json.dumps(estado.serializar())
        except (TypeError, ValueError) as e:
            assert False, f"serializar() devolvió un valor no serializable: {e}"
