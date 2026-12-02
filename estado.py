"""
estado.py — Máquina de estados de Robi para alfabetización inicial.

Flujo de actividades de pronunciación/articulación de letras y palabras:
PRESENTAR → PREGUNTAR → ALENTAR / AYUDAR / REVELAR → FINALIZAR.

- evaluar_respuesta compara la letra/palabra esperada (exacta y normalizada),
  sin similitud de oración libre.
- El número de intentos antes de REVELAR depende del grupo del chico (A/B/C).
- El grupo también se inyecta en el contexto que recibe el LLM.
"""

import unicodedata
from enum import Enum


# ──────────────────────────────────────────────
# Intentos máximos antes de pasar a REVELAR
# según grupo pedagógico del chico.
# Grupo C recibe más paciencia (más intentos).
# Grupo A avanza más rápido.
# ──────────────────────────────────────────────
MAX_INTENTOS_POR_GRUPO = {
    "A": 2,
    "B": 3,
    "C": 4,
}

# Grupo por defecto si no se conoce el del chico
GRUPO_DEFAULT = "C"


def _normalizar(texto):
    """
    Quita acentos y normaliza mayúsculas/minúsculas.
    Reutilizable para cualquier comparación de texto.
    """
    texto = texto.lower().strip().replace("ñ", "\0")
    texto = unicodedata.normalize("NFKD", texto)
    texto = texto.encode("ascii", "ignore").decode("ascii").replace("\0", "ñ")
    return texto


class Modo(Enum):
    PRESENTAR = "PRESENTAR"   # Robi muestra/anuncia la actividad (reemplaza NARRAR)
    PREGUNTAR = "PREGUNTAR"   # Robi hace la pregunta de la actividad
    ALENTAR   = "ALENTAR"     # Respuesta correcta → celebrar y avanzar
    AYUDAR    = "AYUDAR"      # Respuesta incorrecta, todavía hay intentos
    REVELAR   = "REVELAR"     # Se agotaron los intentos → revelar respuesta
    FINALIZAR = "FINALIZAR"   # Se terminaron todas las actividades


class RobiEstado:
    """
    Gestiona el estado de una sesión de actividades de alfabetización.

    Parámetros
    ----------
    actividades : list[dict]
        Lista de actividades ya filtradas para el grupo del chico.
    grupo : str
        Grupo pedagógico del chico: "A", "B" o "C".
    actividad_actual_idx : int
        Índice (0-based) de la actividad donde retomar la sesión.
    """

    def __init__(self, actividades, grupo=GRUPO_DEFAULT, actividad_actual_idx=0):
        if not actividades:
            raise ValueError("La lista de actividades no puede estar vacía.")

        self.actividades = actividades
        self.grupo = grupo.upper() if grupo else GRUPO_DEFAULT
        self.actividad_actual_idx = actividad_actual_idx
        self.modo = Modo.PRESENTAR
        self.intentos_fallidos = 0
        self.historial_qa = []
        self.escuchando = False  # True mientras voz.escuchar() está activo
        self.modo_texto = False  # True cuando se corre con --texto
        self.robi_dice = ""      # Texto que Robi está diciendo ahora (para burbuja en la UI)

        # Límite de intentos según grupo
        self.max_intentos = MAX_INTENTOS_POR_GRUPO.get(self.grupo, MAX_INTENTOS_POR_GRUPO[GRUPO_DEFAULT])
        self.pensando = False  # True mientras se espera respuesta del LLM

    # ──────────────────────────────────────────
    # Acceso a la actividad actual
    # ──────────────────────────────────────────

    def actividad_actual(self):
        """Devuelve el dict de la actividad actual, o None si terminamos."""
        if self.actividad_actual_idx < len(self.actividades):
            return self.actividades[self.actividad_actual_idx]
        return None

    def hay_mas_actividades(self):
        return self.actividad_actual_idx < len(self.actividades)

    # ──────────────────────────────────────────
    # Evaluación de respuesta
    # ──────────────────────────────────────────

    def evaluar_respuesta(self, respuesta_nino):
        """
        Compara la respuesta del chico contra la palabra o letra esperada.

        Soporta el campo opcional "posicion_letra" en la actividad:
          - "inicio" (o ausente): comportamiento original, foco en la primera letra.
          - "final": la actividad evalúa la ÚLTIMA letra de la palabra.
            La respuesta_esperada en el JSON debe ser esa última letra;
            evaluar_respuesta no la deriva — la lee del campo directamente.
            La palabra completa como respuesta sigue aceptándose igual.

        También acepta:
        - Las variantes_validas definidas en la actividad
        - La palabra completa

        Normaliza acentos y mayúsculas para la comparación.

        Retorna: "CORRECTO", "INCORRECTO" o "REVELADO"
        """
        actividad = self.actividad_actual()
        if not actividad:
            self.modo = Modo.FINALIZAR
            return None

        respuesta_norm = _normalizar(respuesta_nino)
        esperada_norm  = _normalizar(actividad["respuesta_esperada"])
        variantes_norm = [_normalizar(v) for v in actividad.get("variantes_validas", [])]

        if not respuesta_norm:
            es_correcto = False
        else:
            # Coincidencia exacta con la respuesta esperada
            es_correcto = (respuesta_norm == esperada_norm)

            # Coincidencia con variantes válidas (ej. "te", "ele", o sílaba final)
            if not es_correcto:
                es_correcto = respuesta_norm in variantes_norm

            # El chico dice la palabra completa — se acepta siempre,
            # independientemente de si el foco es inicio o final.
            if not es_correcto:
                palabra_norm = _normalizar(actividad.get("palabra", ""))
                es_correcto = (respuesta_norm == palabra_norm)

            # Actividades de discriminación: se acepta el rótulo de la opción
            # correcta ("pato" en la pregunta "¿Cuál empieza con P?")
            if not es_correcto:
                opciones_correctas = [
                    o.get("etiqueta", "")
                    for o in actividad.get("opciones", [])
                    if o.get("correcta")
                ]
                if respuesta_norm in [_normalizar(o) for o in opciones_correctas]:
                    es_correcto = True

        if es_correcto:
            self.modo = Modo.ALENTAR
            self.intentos_fallidos = 0
            resultado = "CORRECTO"
        else:
            self.intentos_fallidos += 1
            if self.intentos_fallidos >= self.max_intentos:
                self.modo = Modo.REVELAR
                resultado = "REVELADO"
            else:
                self.modo = Modo.AYUDAR
                resultado = "INCORRECTO"

        self.historial_qa.append({
            "actividad_id": actividad["id"],
            "letra_foco": actividad.get("letra_foco", ""),
            "palabra": actividad.get("palabra", ""),
            "pregunta": actividad["pregunta"],
            "respuesta_nino": respuesta_nino,
            "resultado": resultado,
            "intentos_fallidos": self.intentos_fallidos if not es_correcto else 0,
        })
        return resultado

    def registrar_revelacion(self, causa="intentos"):
        """Registra que Robi reveló la respuesta sin atribuírsela al alumno."""
        actividad = self.actividad_actual()
        if not actividad:
            return None
        sufijo = causa if causa in {"silencio", "no_se"} else "intentos"
        self.modo = Modo.REVELAR
        self.historial_qa.append({
            "actividad_id": actividad["id"],
            "letra_foco": actividad.get("letra_foco", ""),
            "palabra": actividad.get("palabra", ""),
            "pregunta": actividad["pregunta"],
            "respuesta_nino": None,
            "resultado": "REVELADO_" + sufijo.upper(),
            "intentos_fallidos": self.intentos_fallidos,
        })
        return "REVELADO"

    # ──────────────────────────────────────────
    # Avance de actividad
    # ──────────────────────────────────────────

    def avanzar_actividad(self):
        """Pasa a la siguiente actividad o finaliza la sesión."""
        self.intentos_fallidos = 0
        self.actividad_actual_idx += 1
        if self.actividad_actual_idx >= len(self.actividades):
            self.modo = Modo.FINALIZAR
        else:
            self.modo = Modo.PRESENTAR

    # ──────────────────────────────────────────
    # Helpers para main.py y el LLM
    # ──────────────────────────────────────────

    def obtener_pista(self):
        actividad = self.actividad_actual()
        if actividad and "pista" in actividad:
            return actividad["pista"]
        posicion = actividad.get("posicion_letra") if actividad else None
        if posicion == "final":
            return "Pensá despacio en el sonido del final de la palabra..."
        if posicion == "medio":
            return "Pensá despacio en el sonido que está en el medio de la palabra..."
        return "Pensá despacio en el sonido de la primera letra..."

    def obtener_respuesta_correcta(self):
        actividad = self.actividad_actual()
        if actividad:
            return actividad["respuesta_esperada"]
        return ""

    def obtener_palabra_incompleta(self):
        actividad = self.actividad_actual()
        if actividad:
            return actividad.get("palabra_incompleta", actividad.get("palabra", ""))
        return ""

    def obtener_imagen(self):
        """
        Devuelve el nombre de archivo de imagen de la actividad actual.
        La interfaz gráfica (pendiente de implementar) es la que muestra
        esta imagen. Acá solo se expone el dato.
        TODO: cuando se implemente la GUI, conectar este método con el
              componente visual que muestre la imagen al chico.
        """
        actividad = self.actividad_actual()
        if actividad:
            return actividad.get("imagen", "")
        return ""

    # ──────────────────────────────────────────
    # Serialización para la interfaz web
    # ──────────────────────────────────────────

    def serializar(self) -> dict:
        """
        Devuelve el estado actual como diccionario con el contrato exacto
        que consume el frontend vía GET /api/estado en robi_web.py.

        Campos del contrato visual (los 7 que necesita el frontend):
          modo, letra_foco, palabra, palabra_incompleta, imagen, grupo, pista

        Campos extra de depuración (usados por el panel demo):
          intentos_fallidos, max_intentos, actividad_id,
          total_actividades, actividad_idx

        Fuente de verdad única: si el contrato cambia, solo se edita acá.
        robi_web.py y main.py consumen este método — no duplican la forma.
        """
        actividad = self.actividad_actual()
        if actividad is None:
            return {
                # contrato visual
                "modo":               self.modo.value,
                "escuchando":         self.escuchando,
                "modo_texto":         self.modo_texto,
                "robi_dice":          self.robi_dice,
                "pensando":           self.pensando,
                "letra_foco":         "",
                "palabra":            "",
                "palabra_incompleta": "",
                "imagen":             "",
                "grupo":              self.grupo,
                "pista":              "",
                "tipo":               "",
                "opciones":           [],
                # extras de depuración
                "intentos_fallidos":  self.intentos_fallidos,
                "max_intentos":       self.max_intentos,
                "actividad_id":       None,
                "total_actividades":  len(self.actividades),
                "actividad_idx":      self.actividad_actual_idx,
            }

        return {
            # contrato visual
            "modo":               self.modo.value,
            "escuchando":         self.escuchando,
            "modo_texto":         self.modo_texto,
            "robi_dice":          self.robi_dice,
            "pensando":           self.pensando,
            "letra_foco":         actividad.get("letra_foco", ""),
            "palabra":            actividad.get("palabra", ""),
            "palabra_incompleta": actividad.get("palabra_incompleta", ""),
            "imagen":             actividad.get("imagen", ""),
            "grupo":              self.grupo,
            "pista":              self.obtener_pista(),
            "tipo":               actividad.get("tipo", "completar_palabra"),
            "opciones":           actividad.get("opciones", []),
            # extras de depuración
            "intentos_fallidos":  self.intentos_fallidos,
            "max_intentos":       self.max_intentos,
            "actividad_id":       actividad.get("id"),
            "total_actividades":  len(self.actividades),
            "actividad_idx":      self.actividad_actual_idx,
        }
