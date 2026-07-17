import sys
import os
import json
import tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from memoria import guardar_sesion, cargar_sesion


class TestMemoria:
    def setup_method(self):
        self.tmp = tempfile.mkdtemp()
        import memoria
        memoria.SESIONES_DIR = self.tmp

    def test_guardar_y_cargar_sesion(self):
        data = {"nombre": "test", "nivel": 1}
        guardar_sesion("test", data.copy())
        resultado = cargar_sesion("test")
        assert resultado is not None
        assert resultado["nombre"] == "test"
        assert resultado["nivel"] == 1
        assert "ultima_sesion" in resultado

    def test_cargar_sesion_inexistente_retorna_none(self):
        assert cargar_sesion("no_existe") is None

    def test_cargar_sesion_corrupta_retorna_none(self):
        import memoria
        ruta = os.path.join(self.tmp, "corrupto.json")
        with open(ruta, "w") as f:
            f.write("esto no es json")
        assert cargar_sesion("corrupto") is None

    def test_sesion_normaliza_nombre_a_minusculas(self):
        data = {"nombre": "Pepe"}
        guardar_sesion("Pepe", data.copy())
        assert cargar_sesion("pepe") is not None
        assert cargar_sesion("Pepe") is not None
