import os
import time
import requests
import json

import config
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434")
MODEL_NAME = os.getenv("OLLAMA_MODEL", "llama3.2:3b-instruct-q8_0")
NVIDIA_URL = os.getenv("NVIDIA_URL", "https://integrate.api.nvidia.com/v1/chat/completions")
NVIDIA_MODEL = os.getenv("NVIDIA_MODEL", "moonshotai/kimi-k3.1-pro")

# Si un proveedor responde sin credito o con clave invalida, no se vuelve a
# intentar durante un tiempo para no retrasar cada extraccion.
_GEMINI_BLOQUEADO_HASTA = 0.0
_NVIDIA_BLOQUEADO_HASTA = 0.0
_BLOQUEO_SEGUNDOS = 1800

# Ultimo proveedor que respondio bien; util para diagnosticos.
_ULTIMO_USO: dict = {"proveedor": None, "modelo": None, "cuando": None}


def _registrar_uso(proveedor: str, modelo: str) -> None:
    _ULTIMO_USO.update({
        "proveedor": proveedor,
        "modelo": modelo,
        "cuando": time.strftime("%Y-%m-%dT%H:%M:%S"),
    })


def _parse_json(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1].rsplit("```", 1)[0].strip()
    try:
        result = json.loads(text)
    except json.JSONDecodeError:
        # Algunos modelos agregan texto antes o despues del JSON.
        inicio = text.find("{")
        fin = text.rfind("}")
        if inicio == -1 or fin <= inicio:
            raise ValueError("La respuesta no contiene un objeto JSON")
        result = json.loads(text[inicio:fin + 1])
    if not isinstance(result, dict) or not result:
        raise ValueError("La respuesta debe ser un objeto JSON con campos")
    return result


def _ollama_generar(prompt: str, max_output_tokens: int) -> dict | None:
    response = requests.post(
        f"{OLLAMA_URL.rstrip('/')}/api/generate",
        json={
            "model": MODEL_NAME,
            "prompt": prompt,
            "format": "json",
            "stream": False,
            # Mantiene el modelo cargado en memoria entre extracciones.
            "keep_alive": "30m",
            "options": {
                "temperature": 0.1,
                "num_predict": max_output_tokens,
                "num_ctx": 16384,
            },
        },
        # El primer uso carga el modelo y en CPU la generacion puede tardar.
        timeout=(5, 300),
    )
    response.raise_for_status()
    return _parse_json(response.json().get("response", ""))


def _nvidia_api_key() -> str:
    """Lee la clave y tolera que se haya pegado con el prefijo 'Bearer '."""
    key = os.getenv("NVIDIA_API_KEY", "").strip().strip('"').strip("'")
    if key.lower().startswith("bearer "):
        key = key[7:].strip()
    return key


def _post_nvidia(payload: dict, api_key: str) -> requests.Response:
    return requests.post(
        NVIDIA_URL,
        headers={"Authorization": f"Bearer {api_key}", "Accept": "text/event-stream"},
        json=payload,
        timeout=(10, 300),
        stream=True,
    )


def _stream_nvidia(payload: dict, api_key: str) -> str:
    """Envia la peticion en streaming y devuelve solo el contenido final."""
    payload = dict(payload)
    response = _post_nvidia(payload, api_key)
    if response.status_code == 400 and "reasoning_effort" in payload:
        # Algunos modelos no aceptan 'reasoning_effort'; se reintenta sin el.
        response.close()
        print("NVIDIA rechazo 'reasoning_effort'; reintentando sin ese parametro.")
        payload.pop("reasoning_effort")
        response = _post_nvidia(payload, api_key)
    if response.status_code == 400 and payload.get("max_tokens", 0) > 4096:
        # Presupuesto de salida demasiado grande para este modelo.
        response.close()
        print("NVIDIA rechazo 'max_tokens'; reintentando con max_tokens=4096.")
        payload["max_tokens"] = 4096
        response = _post_nvidia(payload, api_key)
    response.raise_for_status()
    partes: list[str] = []
    razonamiento = 0
    for linea in response.iter_lines():
        if not linea:
            continue
        texto = linea.decode("utf-8", errors="ignore").strip()
        if texto.startswith("data:"):
            texto = texto[5:].strip()
        if texto == "[DONE]":
            break
        try:
            evento = json.loads(texto)
        except json.JSONDecodeError:
            continue
        elecciones = evento.get("choices") or []
        if not elecciones:
            continue
        delta = elecciones[0].get("delta") or {}
        if isinstance(delta.get("reasoning_content"), str):
            razonamiento += len(delta["reasoning_content"])
        contenido = delta.get("content")
        if isinstance(contenido, str):
            partes.append(contenido)
        elif isinstance(contenido, list):
            partes.extend(parte.get("text", "") for parte in contenido if isinstance(parte, dict))
    resultado = "".join(partes).strip()
    if not resultado and razonamiento:
        raise ValueError(
            f"NVIDIA ({NVIDIA_MODEL}) solo devolvio razonamiento; "
            "usa un modelo sin thinking o configura NVIDIA_REASONING_EFFORT=none"
        )
    if not resultado:
        raise ValueError("NVIDIA no devolvio contenido")
    return resultado


def _nvidia_generar(prompt: str, max_output_tokens: int, api_key: str) -> dict | None:
    """Consulta la API de NVIDIA (compatible con OpenAI) y devuelve el JSON.

    Se usa streaming porque los modelos de razonamiento pueden tardar en
    emitir el primer token; asi se evita el timeout de lectura.
    Si la respuesta no es un objeto JSON valido, se reintenta una vez.
    """
    payload = {
        "messages": [{"role": "user", "content": prompt}],
        "model": NVIDIA_MODEL,
        "max_tokens": max_output_tokens,
        "temperature": 0.1,
        "stream": True,
    }
    esfuerzo = os.getenv("NVIDIA_REASONING_EFFORT", "").strip()
    if esfuerzo:
        payload["reasoning_effort"] = esfuerzo

    ultimo_error: ValueError | None = None
    for intento in (1, 2):
        mensajes = payload["messages"]
        if intento == 2:
            print("NVIDIA devolvio una respuesta no valida; reintentando una vez.")
            mensajes = mensajes + [{
                "role": "user",
                "content": (
                    "Tu respuesta anterior no fue un objeto JSON valido. "
                    "Devuelve SOLO un objeto JSON completo, sin markdown ni texto adicional."
                ),
            }]
        try:
            respuesta = _stream_nvidia({**payload, "messages": mensajes, "temperature": 0.0 if intento == 2 else payload["temperature"]}, api_key)
            return _parse_json(respuesta)
        except ValueError as exc:
            ultimo_error = exc
    assert ultimo_error is not None
    raise ultimo_error


def _describir_proveedor(datos: dict) -> str:
    if not datos["configurado"]:
        return "sin clave"
    if datos["bloqueado_temporalmente"]:
        return "sin creditos o clave invalida"
    return "configurado"


def resumen_proveedores() -> dict:
    """Estado estructurado de los proveedores para diagnosticos (sin claves)."""
    try:
        respuesta = requests.get(f"{OLLAMA_URL.rstrip('/')}/api/tags", timeout=3)
        ollama_conectado = respuesta.ok
    except requests.RequestException:
        ollama_conectado = False

    nvidia_configurado = bool(_nvidia_api_key())
    nvidia_bloqueado = time.time() < _NVIDIA_BLOQUEADO_HASTA
    gemini_configurado = bool(os.getenv("GEMINI_API_KEY", "").strip())
    gemini_bloqueado = time.time() < _GEMINI_BLOQUEADO_HASTA

    if nvidia_configurado and not nvidia_bloqueado:
        activo = "nvidia"
    elif gemini_configurado and not gemini_bloqueado:
        activo = "gemini"
    elif ollama_conectado:
        activo = "ollama"
    else:
        activo = None

    resumen = {
        "proveedor_activo": activo,
        "orden_de_intentos": ["nvidia", "gemini", "ollama"],
        "nvidia": {
            "configurado": nvidia_configurado,
            "modelo": NVIDIA_MODEL,
            "url": NVIDIA_URL,
            "reasoning_effort": os.getenv("NVIDIA_REASONING_EFFORT", "").strip() or None,
            "bloqueado_temporalmente": nvidia_bloqueado,
        },
        "gemini": {
            "configurado": gemini_configurado,
            "modelo": os.getenv("GEMINI_MODEL", "gemini-3.6-flash").strip(),
            "bloqueado_temporalmente": gemini_bloqueado,
        },
        "ollama": {
            "conectado": ollama_conectado,
            "modelo": MODEL_NAME,
            "url": OLLAMA_URL,
        },
    }
    ollama_estado = "conectado" if ollama_conectado else "sin conexion"
    resumen["ultimo_uso"] = dict(_ULTIMO_USO)
    resumen["resumen"] = (
        f"Proveedor activo: {activo or 'ninguno'}. "
        f"Estado: NVIDIA {_describir_proveedor(resumen['nvidia'])} ({NVIDIA_MODEL}), "
        f"Ollama {ollama_estado} ({MODEL_NAME}), "
        f"Gemini {_describir_proveedor(resumen['gemini'])}."
    )
    return resumen


def estado_proveedores() -> str:
    """Resumen textual del estado de los proveedores para mensajes de error."""
    return resumen_proveedores()["resumen"]


def _tiene_contenido(datos: dict | None) -> bool:
    """True si el objeto no esta vacio y al menos un campo tiene un valor."""
    return bool(datos) and any(valor for valor in datos.values())


def _extraer_con_proveedores(
    prompt: str, max_output_tokens: int = 4096, exigir_contenido: bool = False
) -> dict | None:
    """Usa NVIDIA, luego Gemini y finalmente Ollama segun disponibilidad.

    Con exigir_contenido=True, un JSON valido pero sin ningun campo con
    contenido se trata como fallo del proveedor y se prueba el siguiente.
    """
    global _GEMINI_BLOQUEADO_HASTA, _NVIDIA_BLOQUEADO_HASTA

    nvidia_key = _nvidia_api_key()
    if nvidia_key and time.time() >= _NVIDIA_BLOQUEADO_HASTA:
        try:
            datos = _nvidia_generar(prompt, max_output_tokens, nvidia_key)
            if exigir_contenido and not _tiene_contenido(datos):
                raise ValueError("NVIDIA no devolvio ningun campo con contenido")
            _registrar_uso("nvidia", NVIDIA_MODEL)
            print(f"Extraccion realizada con NVIDIA ({NVIDIA_MODEL}).")
            return datos
        except requests.HTTPError as exc:
            codigo = getattr(exc.response, "status_code", None)
            # No registrar el cuerpo: puede contener informacion sensible.
            if codigo in (401, 402, 403, 429):
                _NVIDIA_BLOQUEADO_HASTA = time.time() + _BLOQUEO_SEGUNDOS
                print(f"NVIDIA no disponible (HTTP {codigo}); se omite durante 30 minutos.")
            else:
                print(f"NVIDIA no disponible (HTTP {codigo}); intentando Gemini.")
        except (requests.RequestException, ValueError, KeyError, TypeError, IndexError) as exc:
            # No registrar cuerpos ni claves; solo el tipo y el mensaje.
            print(f"NVIDIA no disponible o respuesta invalida ({type(exc).__name__}: {exc}); intentando Gemini.")
    elif nvidia_key:
        print("NVIDIA bloqueado temporalmente; intentando Gemini.")
    else:
        print("NVIDIA_API_KEY no configurada; intentando Gemini.")

    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if api_key and time.time() >= _GEMINI_BLOQUEADO_HASTA:
        model = os.getenv("GEMINI_MODEL", "gemini-3.6-flash").strip()
        try:
            response = requests.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                headers={"x-goog-api-key": api_key},
                json={
                    "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                    "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json", "maxOutputTokens": max_output_tokens},
                },
                timeout=(10, 90),
            )
            response.raise_for_status()
            candidate = response.json()["candidates"][0]
            if candidate.get("finishReason") != "STOP":
                raise ValueError("Respuesta de Gemini incompleta o bloqueada")
            parts = candidate["content"]["parts"]
            text = "".join(part.get("text", "") for part in parts if not part.get("thought"))
            datos = _parse_json(text)
            if exigir_contenido and not _tiene_contenido(datos):
                raise ValueError("Gemini no devolvio ningun campo con contenido")
            _registrar_uso("gemini", model)
            print(f"Extraccion realizada con Gemini ({model}).")
            return datos
        except requests.HTTPError as exc:
            codigo = getattr(exc.response, "status_code", None)
            # No registrar el cuerpo: puede contener informacion sensible.
            if codigo in (401, 402, 403, 429):
                _GEMINI_BLOQUEADO_HASTA = time.time() + _BLOQUEO_SEGUNDOS
                print(f"Gemini no disponible (HTTP {codigo}); se omite durante 30 minutos.")
            else:
                print(f"Gemini no disponible (HTTP {codigo}); intentando Ollama.")
        except (requests.RequestException, ValueError, KeyError, TypeError, IndexError):
            print("Gemini no disponible o respuesta invalida; intentando Ollama.")
    elif api_key:
        print("Gemini bloqueado temporalmente por falta de creditos; usando Ollama.")
    else:
        print("GEMINI_API_KEY no configurada; intentando Ollama.")

    try:
        datos = _ollama_generar(prompt, max_output_tokens)
        if exigir_contenido and not _tiene_contenido(datos):
            print("Ollama no devolvio ningun campo con contenido.")
            return None
        _registrar_uso("ollama", MODEL_NAME)
        print(f"Extraccion realizada con Ollama ({MODEL_NAME}).")
        return datos
    except (requests.RequestException, ValueError, KeyError, TypeError, IndexError):
        print("Ollama no disponible o respuesta invalida.")
        return None

def extraer_json_con_llm(texto_ocr: str) -> dict:
    """
    Envía el texto OCR crudo a un modelo LLM (Ollama o Gemini) para que
    lo estructure en formato JSON según el esquema de Oficio.
    """
    prompt = f"""
Eres un asistente experto en extracción de datos de documentos oficiales peruanos (Oficios).
Te voy a dar el texto crudo extraído mediante OCR de un documento físico. 
Tu tarea es leer el texto y extraer los siguientes campos en formato JSON estricto. 
Si no encuentras un campo, asigna el valor null. 
NO incluyas ninguna explicación, texto adicional ni formato markdown. SOLO responde con el JSON válido.

Estructura JSON esperada:
{{
    "lema_anio": "frase del año si existe",
    "lugar_fecha": "ej. Lima, 10 de octubre de 2024",
    "nro_oficio": "solo el número y siglas, ej. 001-2024-UNFV",
    "destinatario_titulo": "ej. Señor, Doctor, Magister",
    "destinatario_nombre": "nombre completo del destinatario",
    "destinatario_cargo": "cargo del destinatario",
    "destinatario_dependencia": "dependencia o institución del destinatario",
    "asunto": "el asunto resumido del documento",
    "referencia": "referencias mencionadas, si las hay",
    "cuerpo_mensaje": "el texto completo y detallado del cuerpo del mensaje",
    "remitente_nombre": "quién firma el documento al final",
    "nt": "número de trámite si se menciona",
    "folios": "cantidad de folios si se menciona",
    "copia": "personas o áreas en copia (cc) si se mencionan"
}}

Texto OCR:
{texto_ocr}
"""

    return _extraer_con_proveedores(prompt, max_output_tokens=4096, exigir_contenido=True)
def extraer_json_con_llm_resolucion(texto_ocr: str) -> dict:
    """
    Envía el texto OCR crudo a un modelo LLM (Ollama o Gemini) para que
    lo estructure en formato JSON según el esquema de Resolución.
    """
    prompt = f"""
Eres un asistente experto en extracción de datos de documentos oficiales peruanos (Resoluciones).
Te voy a dar el texto crudo extraído mediante OCR de un documento físico. 
Tu tarea es leer el texto y extraer los siguientes campos en formato JSON estricto. 
Si no encuentras un campo, asigna el valor null. 
NO incluyas ninguna explicación, texto adicional ni formato markdown. SOLO responde con el JSON válido.

Estructura JSON esperada:
{{
    "lema_anio": "frase del año si existe",
    "lugar_fecha": "ej. San Miguel, 10 de octubre de 2024",
    "nro_resolucion": "solo el número y siglas, ej. 001-2024-UNFV",
    "vistos_texto": "el texto completo del párrafo de Vistos",
    "considerandos": ["párrafo considerando 1", "párrafo considerando 2"],
    "parrafo_previo_resuelve": "el pequeño texto previo a la palabra SE RESUELVE",
    "articulos": [
        {{"numero": "1", "texto": "texto del articulo 1"}},
        {{"numero": "2", "texto": "texto del articulo 2"}}
    ],
    "texto_cierre": "el texto final como Comuníquese, regístrese y archívese.",
    "secretario_nombre": "nombre completo del secretario que firma",
    "rectora_nombre": "nombre completo del rector(a) que firma"
}}

Nota: Para los 'considerandos', extrae cada párrafo como un elemento de un arreglo de strings.
Para los 'articulos', extrae cada uno en un objeto con 'numero' (solo el número) y 'texto' (el contenido).

Texto OCR:
{texto_ocr}
"""

    return _extraer_con_proveedores(prompt, max_output_tokens=16384, exigir_contenido=True)


