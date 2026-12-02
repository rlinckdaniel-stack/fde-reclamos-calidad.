# fde-reclamos-calidad · PE2 – Motor LLM base

Motor de recepción del **asistente de reclamos de calidad y pedidos de certificados** de
Laminados Industriales S.A. (LISA). Caso del curso Forward Deployed Engineer · Daniel R. Linck.
Todos los clientes, lotes y mensajes son **ficticios**.

Recibe el mensaje de un cliente, lo pasa a un modelo de lenguaje real (Anthropic Claude Haiku 4.5
por defecto; OpenAI como alternativa), valida la respuesta contra un contrato Pydantic y devuelve
un resultado estructurado con **tokens, costo en USD y latencia en ms**.

## Requisitos

- Python 3.10 o superior
- Una API key de Anthropic (o de OpenAI)

## Cómo correrlo desde un clon limpio

```bash
git clone https://github.com/rlinckdaniel-stack/fde-reclamos-calidad.git
cd fde-reclamos-calidad
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # Windows: copy .env.example .env
# editar .env y completar ANTHROPIC_API_KEY
```

### 1. Una consulta

```bash
python -m src.motor --archivo consultas/consultas_pe2.json --id 1
# o con texto libre:
python -m src.motor --cliente "Metalúrgica Andina" --canal whatsapp --fecha 2026-11-18 \
  --mensaje "Las chapas del lote LT-2026-01543 vienen onduladas y tenemos la línea parada"
```

Imprime el `Resultado` en JSON (stdout) y el log de intentos, campos fallidos y métricas (stderr).
El código de salida es 0 si validó y 1 si devolvió un error estructurado.

### 2. Medición de las 5 consultas (PE2)

```bash
python scripts/medir.py          # tabla + promedios -> resultados/mediciones.{json,csv,md} y log
python scripts/demo_errores.py   # entrada inválida, error real de API (401) y salida inválida x2
python scripts/generar_pdf.py    # arma FDE_PE2_Linck_Daniel.pdf con las salidas reales
```

### 3. Tests (no necesitan API key)

```bash
python -m pytest -q
```

## Estructura

```
src/
  contrato.py      Entrada / Salida (Pydantic) + ErrorEstructurado, Metricas, Resultado
  prompts.py       plantillas de prompt (sistema, usuario, corrección), separadas del código
  proveedores.py   abstracción Anthropic / OpenAI (cambiar con LLM_PROVIDER y LLM_MODEL);
                   si el SDK anthropic no está instalado, usa la API por HTTP directo
  config.py        modelo, precios publicados (USD por millón de tokens), metas de la PE1
  motor.py         orquestación: validar entrada -> llamar -> medir -> validar salida -> reintentar
consultas/consultas_pe2.json   5 consultas del caso (incluye una confusa y una fuera de tema)
scripts/                       medición, demo de errores y PDF
tests/test_motor.py            21 tests offline con proveedor falso
resultados/                    salidas reales de las ejecuciones (medición del 30/11/2026)
```

## Contrato de datos

| Entrada | Regla |
|---|---|
| `cliente` | str, 2–120 caracteres |
| `canal` | Enum: `email`, `whatsapp`, `telefono` |
| `fecha_recepcion` | fecha obligatoria y no futura (hallazgo 5 de la PE1: reclamos por WhatsApp sin fecha) |
| `mensaje` | str, 15–4000 caracteres |

| Salida | Regla |
|---|---|
| `tipo` | Enum: `reclamo_producto`, `pedido_certificado`, `consulta_tecnica`, `otra` |
| `categoria_defecto` | Enum: `espesor`, `planitud`, `terminacion`, `dimensiones`, `otro`, `no_aplica` |
| `lote` | patrón `^LT-20\d{2}-\d{4,6}$` o null; **debe figurar textualmente en el mensaje** (anti-invención) |
| `producto` | str ≤ 80 o null |
| `evidencia_faltante` | lista Enum: `fotos_con_escala`, `numero_lote`, `mediciones`, `cantidad_afectada` |
| `prioridad` | Enum: `alta`, `media`, `baja` |
| `resumen` / `respuesta_sugerida` | 20–300 / 40–1200 caracteres |
| `confianza` | float entre 0 y 1 |

Reglas cruzadas: un reclamo exige categoría de defecto; otro tipo exige `no_aplica`; si falta el
lote en un reclamo o pedido de certificado, `evidencia_faltante` debe incluir `numero_lote`.

## Manejo de errores

| Situación | Qué hace el motor |
|---|---|
| Entrada inválida | No llama al modelo. `ErrorEstructurado(tipo_error="entrada_invalida", campos_fallidos=[...])` |
| Salida sin JSON o que no valida | Registra **cada campo que falló** con el valor recibido, reintenta **una vez** enviándole al modelo esos errores; si vuelve a fallar, devuelve `ErrorEstructurado(tipo_error="validacion", campos_fallidos=[...], intentos=2, accion="derivar_a_analista")` |
| 429 (límite de uso), sin conexión/timeout, 5xx | Reintenta una vez tras 2 s; si persiste, error estructurado (`limite_uso`, `conexion`, `api`) |
| API key faltante o inválida (401) | No reintenta. `tipo_error="autenticacion"` |

Una salida no validada **nunca** se usa: el caso pasa a la analista de Calidad como hoy.

## Medición

`costo_usd = tokens_entrada × precio_entrada / 10⁶ + tokens_salida × precio_salida / 10⁶`, con los
tokens del campo `usage` de la API (sumando todos los intentos) y los precios de `src/config.py`
(Claude Haiku 4.5: USD 1 / USD 5 por millón de tokens; verificar en https://www.anthropic.com/pricing#api).
La latencia es el tiempo total de `procesar()` en ms, incluidos los reintentos.

Metas (ficha PE1): respuesta en menos de 10 s (HU1), 0 valores inventados y exactitud ≥ 95 %. La
exactitud con cita del documento vigente se evalúa en PE6, cuando el motor tenga documentos (PE3).

## Seguridad

La API key va solo en `.env`, que está en `.gitignore`. `.env.example` tiene únicamente los nombres
de las variables.

---

# PE3 – RAG con permisos y búsqueda híbrida

El motor ahora responde con los documentos del cliente (8 documentos **ficticios** de LISA en
`documentos/`, cada uno con los roles que pueden leerlo en su front matter).

```bash
pip install -r requirements.txt
python -m src.rag.ingesta --todas        # ingesta (config A y B) -> ChromaDB en chroma_db/
python -m pytest -q                      # 35 tests: 21 de PE2 + 14 de PE3 (permisos por rol)
python -m src.rag.medicion --k 3         # top-k de las 10 preguntas con las dos configuraciones
python scripts/generar_pdf_pe3.py        # corre todo y arma FDE_PE3_Linck_Daniel.pdf con la salida real
python scripts/verificar_pe3.py          # chequea la consigna criterio por criterio (0 fallas = listo)
```

| Pieza | Archivo | Contrato |
|---|---|---|
| Ingesta | `src/rag/ingesta.py` | `ingestar(carpeta, config) -> colección ChromaDB` |
| Búsqueda | `src/rag/busqueda.py` | `buscar(consulta, usuario, k) -> [{documento, fragmento_id, texto, puntaje, ...}]` |
| Respuesta | `src/rag/respuesta.py` | `responder(EntradaRAG) -> RespuestaRAG{salida (PE2), fuentes, requiere_humano, motivo}` |
| Medición | `src/rag/medicion.py` | hit@k por documento y por fragmento, abstención, fugas |

Roles: `cliente_externo`, `comercial`, `analista_calidad`, `subgerente_calidad` (`src/rag/permisos.py`).
El filtro por rol va como `where` en `collection.query` y `collection.get`: se aplica en la base, no después.

Variables: `RAG_EMBEDDINGS` (`chroma-default` por defecto = all-MiniLM-L6-v2; `lsa` offline; `st:<modelo>`), `RAG_PROVEEDOR`
(`auto`: LLM de la PE2 si hay API key, si no `extractivo` offline), `RAG_BACKEND=local` fuerza el sustituto.
