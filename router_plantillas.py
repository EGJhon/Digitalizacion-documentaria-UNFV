import base64
import ast
import html
import json
import re
import uuid
from pathlib import Path

import pdfkit
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

import models
from config import BASE_DIR, OUTPUT_DIR, RECURSOS_DIR, wkhtmltopdf_config
from database import get_db
from dependencies import get_current_user
from services.ocr_service import extraer_texto_resolucion
from services.plantilla_pdf import generar_pdf_plantilla

router = APIRouter(prefix="/api/v1/plantillas", tags=["Resoluciones por trámite"])
PLANTILLAS = {
    "expedito": ("Expedito", "PLANTILLA_MODELO_EXPEDITO.txt"),
    "titulo_profesional": ("Título profesional", "PLANTILLA_RESOLUCION_TITULO_PROFESIONAL.txt"),
    "reserva_matricula": ("Reserva de matrícula", "PLANTILLA_RESERVA_MATRICULA.txt"),
    "reactualizacion": ("Reactualización", "PLANTILLA_MODELO_REACTUALIZACION.txt"),
    "contratacion_docente": ("Contratación docente", "PLANTILLA_CONTRATACION_DOCENTE.txt"),
}
PLANTILLA_DIR = BASE_DIR / "plantillas_resoluciones"
PATRON = re.compile(r"\{([A-Z0-9_]+)\}")

ESCUDO_PATH = RECURSOS_DIR / "escudo.png"


def _escudo_data_uri():
    try:
        if not ESCUDO_PATH.exists():
            return ""
        data = ESCUDO_PATH.read_bytes()
        return "data:image/png;base64," + base64.b64encode(data).decode("ascii")
    except Exception:
        return ""


ESCUDO_DATA_URI = _escudo_data_uri()

class Solicitud(BaseModel):
    tipo_tramite: str
    campos: dict[str, str] = Field(default_factory=dict)

def cargar(tipo):
    if tipo not in PLANTILLAS:
        raise HTTPException(400, "Tipo de trámite no válido")
    texto = (PLANTILLA_DIR / PLANTILLAS[tipo][1]).read_text(encoding="utf-8")
    return texto, list(dict.fromkeys(PATRON.findall(texto)))

ESPECIALES = {"TABLA_BACHILLERES"}
TABLAS = {
    "expedito": {"marcador": "TABLA_BACHILLERES", "json": "BACHILLERES_JSON", "columnas": ["N_ORDEN", "APELLIDOS_NOMBRES", "EXP_N", "FOLIOS", "ESPECIALIDAD"]},
    "titulo_profesional": {"marcador": "TABLA_BACHILLERES", "json": "BACHILLERES_JSON", "columnas": ["N_ORDEN", "APELLIDOS_NOMBRES", "EXP_N", "MODALIDAD", "FOLIOS", "ESPECIALIDAD"]},
    "reserva_matricula": {"marcador": "TABLA_RESERVA_MATRICULA", "json": "RESERVA_MATRICULA_JSON", "columnas": ["APELLIDOS_NOMBRES", "CODIGO", "CONDICION"]},
    "contratacion_docente": {"marcador": "TABLA", "json": "DOCENTES_JSON", "columnas": ["N_ORDEN", "APELLIDOS_NOMBRES", "CORREO_INSTITUCIONAL", "DNI", "CATEGORIA_DOCENTE", "CONDICION_MIEMBRO"]},
}
ESPECIALES.update(config["marcador"] for config in TABLAS.values())

def validar(solicitud):
    texto, campos = cargar(solicitud.tipo_tramite)
    campos_reales = [k for k in campos if k not in ESPECIALES]
    faltantes = [k for k in campos_reales if not str(solicitud.campos.get(k, "")).strip()]
    if faltantes:
        raise HTTPException(422, "Complete los campos: " + ", ".join(faltantes))
    def repl(m):
        clave = m.group(1)
        if clave in ESPECIALES:
            return m.group(0)
        return str(solicitud.campos.get(clave, "")).strip()
    return PATRON.sub(repl, texto)


def _normalizar_bachilleres(valor):
    """Acepta filas extraídas por IA como lista, JSON o texto JSON."""
    if isinstance(valor, dict):
        for clave in ("filas", "rows", "datos", "items"):
            if isinstance(valor.get(clave), list):
                valor = valor[clave]
                break
    if isinstance(valor, list):
        return [fila for fila in valor if isinstance(fila, dict)]
    if isinstance(valor, str):
        try:
            filas = json.loads(valor)
        except (TypeError, json.JSONDecodeError):
            try:
                filas = ast.literal_eval(valor)
            except (ValueError, SyntaxError):
                return []
        if isinstance(filas, list):
            return [fila for fila in filas if isinstance(fila, dict)]
    return []


def _normalizar_filas_tabla(valor, columnas):
    aliases = {
        "N_ORDEN": ("NRO", "NUMERO", "ORDEN", "N°"),
        "APELLIDOS_NOMBRES": ("APELLIDOS Y NOMBRES", "NOMBRE", "NOM_ALUMNOS", "DOCENTE"),
        "EXP_N": ("EXP_NRO", "EXPEDIENTE", "NUMERO_EXPEDIENTE"),
        "FOLIOS": ("FOLIO",),
        "ESPECIALIDAD": ("ESCUELA", "NOM_ESCUELA"),
        "MODALIDAD": ("TIPO_MODALIDAD",),
        "CODIGO": ("CODIGO_ALUMNO", "CODIGO_UNIVERSITARIO", "CÓDIGO"),
        "CONDICION": ("ESTADO", "CONDICIÓN"),
        "CORREO_INSTITUCIONAL": ("CORREO", "EMAIL", "E-MAIL"),
        "CATEGORIA_DOCENTE": ("CATEGORIA", "CATEGORÍA", "CATEGORÍA_DOCENTE"),
        "CONDICION_MIEMBRO": ("CONDICION", "CONDICIÓN", "CONDICIÓN_DE_MIEMBRO"),
    }
    resultado = []
    for indice, fila in enumerate(_normalizar_bachilleres(valor), 1):
        valores = {str(clave).strip().casefold(): valor for clave, valor in fila.items()}
        normalizada = {}
        for columna in columnas:
            posibles = (columna, *aliases.get(columna, ()))
            valor_columna = next((valores.get(clave.casefold()) for clave in posibles if valores.get(clave.casefold()) is not None), "")
            if columna == "N_ORDEN" and not valor_columna:
                valor_columna = indice
            normalizada[columna] = "" if valor_columna is None else str(valor_columna)
        resultado.append(normalizada)
    return resultado


def _filas_tabla(solicitud_campos, tipo):
    config = TABLAS.get(tipo)
    if not config:
        return []
    raw = solicitud_campos.get(config["json"]) or solicitud_campos.get(config["marcador"])
    return _normalizar_filas_tabla(raw, config["columnas"])


def _valor_campo(valor):
    if valor is None:
        return ""
    if isinstance(valor, list):
        return ", ".join(str(item) for item in valor if item is not None)
    if isinstance(valor, dict):
        return json.dumps(valor, ensure_ascii=False)
    return str(valor)


def _completar_campos_desde_ocr(valores, texto, filas):
    """Completa únicamente campos inequívocos cuando la IA omite metadatos."""
    def asignar(clave, valor):
        if clave in valores and not valores[clave] and valor:
            valores[clave] = valor.strip(" ,;.")

    numero = re.search(r"RESOLUCI[ÓO]N\s+DECANAL\s+N[°ºo.]?\s*([\w./-]+)", texto, re.I)
    if numero:
        asignar("NUMERO_RESOLUCION", numero.group(1))
        asignar("ID_RESOLUCION", numero.group(1))

    fecha_resolucion = re.search(r"(?:Lima|San\s+Miguel)\s*,?\s*([^\n]{6,60})", texto, re.I)
    if fecha_resolucion:
        asignar("FECHA_RESOLUCION", fecha_resolucion.group(1))

    oficios = re.findall(r"\bOFICIO\s+N[°ºo.]?\s*([\w./-]+)", texto, re.I)
    if oficios:
        asignar("NUMEROS_OFICIOS", ", ".join(dict.fromkeys(oficios)))

    fechas_oficio = re.findall(r"\bOFICIO\b[^\n]{0,100}?\b(?:DE\s+FECHA|FECHA)\s*([0-3]?\d[./-][01]?\d[./-]\d{2,4})", texto, re.I)
    if fechas_oficio:
        asignar("FECHA_OFICIO", ", ".join(dict.fromkeys(fechas_oficio)))

    if filas:
        asignar("CANTIDAD_EXPEDIENTES", str(len(filas)))
        asignar("CANTIDAD_ALUMNOS", str(len(filas)))

    sesion = re.search(
        r"SESI[ÓO]N\s+([A-ZÁÉÍÓÚÑ ]+?)\s+(?:PRESENCIAL|VIRTUAL)?\s*N[°ºo.]?\s*([\w.-]+).*?(?:D[IÍ]A|FECHA)\s+([^,;\n]+)",
        texto,
        re.I | re.S,
    )
    if sesion:
        asignar("TIPO_SESSION", " ".join(sesion.group(1).split()).lower())
        asignar("NUM_SESSION", sesion.group(2))
        asignar("FECHA_SESION", sesion.group(3))
    return valores


def regenerar_pdf_plantilla(maestro_id: int, db) -> "Path | None":
    import models as _m
    rp = db.query(_m.ResolucionPlantilla).filter(_m.ResolucionPlantilla.maestro_id == maestro_id).first()
    if not rp:
        return None
    campos = json.loads(rp.datos_json)
    filas = _filas_tabla(campos, rp.tipo_tramite)
    config_tabla = TABLAS.get(rp.tipo_tramite, {})
    campos_sol = {k: v for k, v in campos.items() if k != config_tabla.get("json")}
    sol = Solicitud(tipo_tramite=rp.tipo_tramite, campos=campos_sol)
    texto = validar(sol)
    ruta = OUTPUT_DIR / f"resolucion_{maestro_id}.pdf"
    generar_pdf_plantilla(texto, ruta, alumnos=filas, tipo_tramite=rp.tipo_tramite)
    return ruta

def html_documento(texto):
    partes = ["<p>" + html.escape(p).replace("\n", "<br>") + "</p>" for p in re.split(r"\n\s*\n", texto)]
    cuerpo = "".join(partes)
    escudo_img = (
        '<img src="' + ESCUDO_DATA_URI + '" alt="Escudo UNFV" '
        'style="width:110px;height:110px;object-fit:contain;" />'
        if ESCUDO_DATA_URI
        else ""
    )
    return (
        '<!doctype html><html lang="es"><head><meta charset="utf-8">'
        '<style>'
        '@page { size: A4; margin: 20mm 20mm 18mm 20mm; }'
        'body { font-family: "Times New Roman", Times, serif; font-size: 12pt; '
        'line-height: 1.3; margin: 0; color: #000; }'
        '.header { display: table; width: 100%; margin-bottom: 6px; }'
        '.header td { vertical-align: middle; }'
        '.header-left { font-size: 10.5pt; font-weight: bold; text-align: left; line-height: 1.1; }'
        '.header-center { text-align: center; }'
        '.header-right { font-size: 11pt; font-weight: bold; text-align: right; line-height: 1.1; }'
        '.lema { text-align: center; font-style: italic; font-size: 11pt; margin: 8px 0 14px 0; }'
        'p { text-align: justify; text-indent: 0; margin: 0 0 10px 0; }'
        '</style></head><body>'
        '<div class="header"><table style="width:100%;border-collapse:collapse;"><tr>'
        '<td class="header-left" style="width:34%;">UNIVERSIDAD NACIONAL<br>FEDERICO VILLARREAL<br>FACULTAD DE INGENIERÍA<br>INDUSTRIAL Y DE SISTEMAS</td>'
        '<td class="header-center" style="width:32%;">' + escudo_img + '</td>'
        '<td class="header-right" style="width:34%;">SECRETARÍA ACADÉMICA<br>DE LA FACULTAD</td>'
        '</tr></table></div>'
        '<div class="lema">"Año de la esperanza y el fortalecimiento de la democracia"</div>'
        + cuerpo +
        '</body></html>'
    )

@router.get("")
def listar(current_user: models.User = Depends(get_current_user)):
    return [{"id": k, "nombre": v[0], "campos": cargar(k)[1]} for k, v in PLANTILLAS.items()]

@router.post("/preview", response_class=HTMLResponse)
def preview(solicitud: Solicitud, current_user: models.User = Depends(get_current_user)):
    return html_documento(validar(solicitud))

@router.post("/extraer/{tipo}")
async def extraer(tipo: str, archivo: UploadFile = File(...), current_user: models.User = Depends(get_current_user)):
    _, campos = cargar(tipo)
    if archivo.content_type not in ("application/pdf", "image/png", "image/jpeg", "image/jpg"):
        raise HTTPException(400, "Adjunte un PDF, PNG o JPG")
    contenido = await archivo.read()
    if len(contenido) > 10 * 1024 * 1024:
        raise HTTPException(413, "El archivo supera 10 MB")
    try:
        texto = extraer_texto_resolucion(contenido, archivo.filename or "archivo.pdf")
    except (ValueError, RuntimeError, OSError) as exc:
        raise HTTPException(422, str(exc)) from exc
    from services.llm_service import _extraer_con_proveedores
    campos_prompt = [campo for campo in campos if campo not in ESPECIALES]
    config_tabla = TABLAS.get(tipo)
    ejemplo_campos = "{" + ", ".join(f'\"{campo}\": \"\"' for campo in campos_prompt) + "}"
    prompt = ("Extrae los metadatos generales de esta resolución. Ignora por completo las filas de cualquier tabla. "
              "Devuelve SOLO JSON válido con las claves exactas solicitadas y valores simples de texto. "
              "No devuelvas listas ni objetos dentro de estos campos. Esquema: " + ejemplo_campos
              + ". Usa cadena vacía si no hay evidencia.\nDocumento OCR:\n" + texto[:18000])
    sugeridos = _extraer_con_proveedores(prompt, max_output_tokens=4096) or {}
    filas_sugeridas = []
    if config_tabla:
        prompt_tabla = (
            "Extrae todas las filas de la tabla de datos del siguiente documento. "
            "No resumas ni omitas registros. Usa solo información que aparezca en el OCR. "
            "Devuelve exclusivamente un objeto JSON con una clave " + config_tabla["json"]
            + " cuyo valor sea una lista de objetos; cada objeto debe usar exactamente estas claves: "
            + ", ".join(config_tabla["columnas"])
            + ". La estructura debe ser {\"" + config_tabla["json"] + "\":[{"
            + ", ".join("\"" + clave + "\":\"\"" for clave in config_tabla["columnas"])
            + "}]}. Conserva el orden original. No inventes datos; para una celda ilegible usa cadena vacía. "
            "Si la tabla está repartida en páginas, incluye las filas de todas las páginas.\nOCR:\n"
            + texto[:30000]
        )
        sugeridos_tabla = _extraer_con_proveedores(prompt_tabla, max_output_tokens=8192) or {}
        filas_raw = (sugeridos_tabla.get(config_tabla["json"])
                     or sugeridos_tabla.get(config_tabla["marcador"])
                     or sugeridos.get(config_tabla["json"])
                     or sugeridos.get(config_tabla["marcador"])
                     or [])
        filas_sugeridas = _normalizar_filas_tabla(filas_raw, config_tabla["columnas"])
    equivalencias = {"NUMERO_RESOLUCION": "nro_resolucion", "ID_RESOLUCION": "nro_resolucion", "FECHA_RESOLUCION": "lugar_fecha"}
    valores = {k: _valor_campo(sugeridos.get(k) or sugeridos.get(equivalencias.get(k, k.lower()))) for k in campos if k not in ESPECIALES}
    numero = re.search(r"RESOLUCI[ÓO]N\s+DECANAL\s*N[°º.]*\s*([\w-]+)", texto, re.I)
    if numero:
        for clave in ("NUMERO_RESOLUCION", "ID_RESOLUCION"):
            if clave in valores and not valores[clave]:
                valores[clave] = numero.group(1)
    valores = _completar_campos_desde_ocr(valores, texto, filas_sugeridas)
    respuesta = {"texto_crudo": texto, "campos": valores}
    if config_tabla:
        respuesta["filas_tabla"] = filas_sugeridas
        # Mantiene compatibilidad con formularios en caché que aún muestran
        # el marcador de tabla como textarea y envían sus campos directamente.
        respuesta["campos"][config_tabla["marcador"]] = json.dumps(filas_sugeridas, ensure_ascii=False)
    return respuesta

@router.post("")
def generar(solicitud: Solicitud, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    texto = validar(solicitud)
    alumnos = _filas_tabla(solicitud.campos, solicitud.tipo_tramite)
    if solicitud.tipo_tramite in TABLAS and not alumnos:
        raise HTTPException(422, "Agregue o confirme al menos una fila para generar la tabla del trámite")
    maestro = models.DocumentoMaestro(codigo_unico=str(uuid.uuid4()), tipo_documento=models.TipoDocumento.resolucion, usuario_id=current_user.id)
    ruta = None
    try:
        db.add(maestro)
        db.flush()
        ruta = OUTPUT_DIR / f"resolucion_{maestro.id}.pdf"
        generar_pdf_plantilla(texto, ruta, alumnos=alumnos, tipo_tramite=solicitud.tipo_tramite)
        db.add(models.ResolucionPlantilla(maestro_id=maestro.id, tipo_tramite=solicitud.tipo_tramite, datos_json=json.dumps(solicitud.campos, ensure_ascii=False)))
        maestro.ruta_pdf_final = str(ruta)
        db.add(models.LogAuditoria(usuario_id=current_user.id, accion="CREAR", modulo="RESOLUCIONES", detalles=f"Resolución de {PLANTILLAS[solicitud.tipo_tramite][0]} ({maestro.codigo_unico})"))
        db.commit()
        return {"mensaje": "Resolución generada", "id_maestro": maestro.id, "codigo_unico": maestro.codigo_unico, "pdf_url": f"/api/v1/generar/documentos/resolucion_{maestro.id}.pdf"}
    except Exception as exc:
        db.rollback()
        if ruta and ruta.exists():
            ruta.unlink()
        raise HTTPException(500, f"No se pudo generar la resolución: {exc}") from exc
