# Banco de actividades de Robi

Cada archivo JSON de esta carpeta agrupa las actividades de una letra.
Este documento explica el esquema de cada actividad y las reglas de curaduría
que hay que respetar al agregar contenido nuevo.

## Esquema de una actividad

```json
{
  "id": "p_perro_01",
  "tipo": "completar_palabra",
  "letra_foco": "P",
  "palabra": "perro",
  "palabra_incompleta": "_erro",
  "imagen": "perro.png",
  "pregunta": "¿Con qué letra empieza esta palabra?",
  "respuesta_esperada": "p",
  "variantes_validas": ["pe", "p"],
  "pista": "Escuchá el sonido al principio: 'ppp-erro'. ¿Qué letra hace ese sonido?",
  "grupo_objetivo": ["A", "B", "C"],
  "dificultad": 1
}
```

### Campos obligatorios

| Campo | Tipo | Descripción |
|---|---|---|
| `id` | string | Identificador único. Convenio: `<letra>_<palabra>_<número>` |
| `tipo` | string | Por ahora siempre `"completar_palabra"` |
| `letra_foco` | string | Letra que trabaja la actividad, en mayúscula (`"P"`, `"M"`, etc.) |
| `palabra` | string | Palabra completa tal como la pronuncia el chico |
| `palabra_incompleta` | string | Palabra con la letra faltante reemplazada por `_` |
| `imagen` | string | Nombre de archivo de la imagen (sin ruta). Ver nota abajo |
| `pregunta` | string | Pregunta que Robi le hace al chico |
| `respuesta_esperada` | string | **Una sola letra o sílaba, en minúscula.** Nunca una oración |
| `variantes_validas` | array | Lista de formas aceptables además de `respuesta_esperada` |
| `pista` | string | Ayuda que Robi da si el chico falla |
| `grupo_objetivo` | array | Subconjunto de `["A", "B", "C"]` que ve esta actividad |
| `dificultad` | int | 1 = fácil, 2 = medio, 3 = difícil |

---

## Regla de evaluación — leerla antes de agregar actividades

`respuesta_esperada` es una letra o sílaba puntual. La evaluación en
`estado.py` es **exacta**: la respuesta del chico debe ser igual a
`respuesta_esperada` o estar listada en `variantes_validas`.
No hay ninguna lógica de "aproximación" ni "empieza con" en el código.

**Consecuencia directa para quien agrega actividades:**

> Si el reconocimiento de voz (STT) suele transcribir una letra de forma
> distinta a como la escribe el chico — por ejemplo, dicta "ele" en vez de
> "l", o "pe" en vez de "p" — **la solución es agregar esa forma a
> `variantes_validas` en el JSON de esa actividad**, no modificar la lógica
> de evaluación en `estado.py`.

Ejemplo: para la letra "l", si el STT puede transcribir "ele" o "el":

```json
"respuesta_esperada": "l",
"variantes_validas": ["lu", "l", "ele", "el"]
```

Esto mantiene la evaluación predecible y permite ajustar por actividad sin
afectar el resto del sistema.

---

## Grupos pedagógicos

| Grupo | Perfil | Actividades disponibles | Intentos antes de revelar |
|---|---|---|---|
| A | Lee y escribe de forma autónoma | Dificultad 1, 2 y 3 | 2 |
| B | En proceso, omite letras | Dificultad 1 y 2 | 3 |
| C | Necesita más apoyo, actividades cortas | Solo dificultad 1 | 4 |

El campo `grupo_objetivo` de cada actividad define qué grupos la ven.
Una actividad con `"grupo_objetivo": ["A", "B"]` no aparece para el Grupo C.

---

## Imágenes

Los nombres de archivo en el campo `imagen` son **placeholders** hasta que
se integre la interfaz gráfica. Convenio de nombre: `<palabra>.png`, en
minúscula y sin acentos (ej. `mariposa.png`, `murcielago.png`).

TODO: cuando se implemente la GUI, los assets deben colocarse en una carpeta
`assets/imagenes/` y el componente visual debe leer la ruta a partir del
campo `imagen` de cada actividad, usando `estado.obtener_imagen()`.

---

## Agregar una letra nueva

1. Crear `actividades/letra_X.json` siguiendo el esquema de arriba.
2. Incluir al menos 3 actividades de dificultad 1 con `grupo_objetivo: ["A","B","C"]`.
3. Las actividades de dificultad 2 y 3 son optativas pero recomendadas para el Grupo A.
4. Revisar `variantes_validas` con atención: pensar en cómo el STT puede
   transcribir esa letra cuando la dice un chico de 6-7 años.
5. Los IDs deben ser únicos en todo el banco. El test suite verifica esto.
