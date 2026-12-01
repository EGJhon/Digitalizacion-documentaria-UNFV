# -*- coding: utf-8 -*-
"""Generador de PDF con el estilo de sesiones (reportlab) para resoluciones por plantilla."""

import re

from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from xml.sax.saxutils import escape
from reportlab.platypus import BaseDocTemplate, Frame, PageTemplate, Paragraph, Spacer, Table, TableStyle
from reportlab.pdfgen import canvas as canvas_mod
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_RIGHT, TA_LEFT
from reportlab.lib import colors

from config import RECURSOS_DIR

RECURSOS = RECURSOS_DIR
ESCUDO = RECURSOS / "escudo.png"
FONDO = RECURSOS / "fondo.png"

MARGEN_IZQUIERDO = 75
MARGEN_DERECHO = 75
MARGEN_INFERIOR = 45
MARGEN_SUPERIOR_PRIMERA = 120
MARGEN_SUPERIOR_SIGUIENTES = 165

ESCALA_FONDO = 0.65


def dibujar_fondo(canvas):
    if not FONDO.exists():
        return
    from reportlab.lib.utils import ImageReader
    img = ImageReader(str(FONDO))
    img_w, img_h = img.getSize()
    img_w *= ESCALA_FONDO
    img_h *= ESCALA_FONDO
    x = (A4[0] - img_w) / 2
    y = (A4[1] - img_h) / 2
    canvas.drawImage(
        str(FONDO), x, y, width=img_w, height=img_h,
        preserveAspectRatio=True, mask="auto",
    )


def encabezado(canvas, doc, numero_resolucion):
    canvas.saveState()
    dibujar_fondo(canvas)

    ancho, alto = A4

    if ESCUDO.exists():
        canvas.drawImage(
            str(ESCUDO),
            ancho / 2 - 18,
            782,
            width=36,
            height=42,
            preserveAspectRatio=True,
            mask="auto",
        )

    canvas.setFont("Times-Bold", 12)
    canvas.drawCentredString(ancho / 2, 765, "UNIVERSIDAD NACIONAL FEDERICO VILLARREAL")

    canvas.setFont("Times-Bold", 9)
    canvas.drawCentredString(ancho / 2, 750, "FACULTAD DE INGENIERÍA INDUSTRIAL Y DE SISTEMAS")

    canvas.setFont("Times-Bold", 10)
    canvas.drawCentredString(ancho / 2, 736, "SECRETARÍA ACADÉMICA")

    canvas.setFont("Times-Bold", 7)
    canvas.drawCentredString(
        ancho / 2,
        718,
        "\u201cAño de la esperanza y el fortalecimiento de la democracia\u201d",
    )

    if doc.page >= 2:
        canvas.setFont("Times-Italic", 9)
        canvas.drawRightString(545, 694, "...//")

        texto = f"Continúa RESOLUCIÓN DECANAL N° {numero_resolucion}-CF-FIIS-UNFV"
        canvas.setFont("Times-BoldItalic", 11)
        x_texto = MARGEN_IZQUIERDO
        y_texto = 690
        canvas.drawString(x_texto, y_texto, texto)
        ancho_texto = canvas.stringWidth(texto, "Times-BoldItalic", 11)
        canvas.line(x_texto, y_texto - 2, x_texto + ancho_texto, y_texto - 2)

    canvas.restoreState()

class NumeracionCanvas(canvas_mod.Canvas):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._saved_page_states = []

    def showPage(self):
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total_paginas = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self.dibujar_numero(total_paginas)
            super().showPage()
        super().save()

    def dibujar_numero(self, total):
        self.setFont("Times-Roman", 9)
        texto = f"{self._pageNumber} / {total}"
        self.drawCentredString(A4[0] / 2, 20, texto)


def crear_parrafo(linea, styles):
    linea_limpia = escape(linea)
    if linea.startswith("RESOLUCIÓN DECANAL"):
        return Paragraph(f"<u>{linea_limpia}</u>", styles["titulo"])
    if linea.startswith("Lima,"):
        return Paragraph(linea_limpia, styles["derecha"])
    if linea in ["CONSIDERANDO:", "SE RESUELVE:"]:
        return Paragraph(f"<b>{linea_limpia}</b>", styles["normal"])
    if linea.startswith("ARTÍCULO"):
        return Paragraph(linea_limpia, styles["normal"])
    return Paragraph(linea_limpia, styles["normal"])


def _detectar_clave(a, candidatos_exactos, contains=None):
    """Devuelve el valor de la primera clave que coincida exactamente o que
    contenga alguno de los substrings indicados (case-insensitive). Esto hace
    que la tabla sea robusta ante cambios de nombres de clave en el backend."""
    if not isinstance(a, dict):
        return ""
    for c in candidatos_exactos:
        if c in a and a[c] is not None:
            return str(a[c])
    if contains:
        subs = [s.upper() for s in contains]
        for k, v in a.items():
            if v is not None and any(s in str(k).upper() for s in subs):
                return str(v)
    return ""


def construir_tabla_bachilleres(alumnos, tipo_tramite="expedito"):
    """Construye la tabla del trámite con su esquema y agrupación propios."""
    ancho_util = A4[0] - MARGEN_IZQUIERDO - MARGEN_DERECHO
    esquemas = {
        "expedito": (
            ["N\u00b0", "APELLIDOS Y NOMBRES", "EXP. N\u00b0", "FOLIOS"],
            [0.08, 0.57, 0.20, 0.15],
        ),
        "titulo_profesional": (
            ["N\u00b0", "APELLIDOS Y NOMBRES", "EXP. N\u00b0", "MODALIDAD", "FOLIOS"],
            [0.08, 0.42, 0.15, 0.25, 0.10],
        ),
        "reserva_matricula": (
            ["Apellidos y nombres", "C\u00f3digo", "Condici\u00f3n"],
            [0.52, 0.28, 0.20],
        ),
        "contratacion_docente": (
            ["N\u00b0", "APELLIDOS Y NOMBRES", "CORREO INSTITUCIONAL", "DNI", "CATEGOR\u00cdA DOCENTE", "CONDICI\u00d3N DE MIEMBRO"],
            [0.06, 0.28, 0.23, 0.12, 0.16, 0.15],
        ),
    }
    encabezados, proporciones = esquemas.get(tipo_tramite, esquemas["expedito"])
    data = [encabezados]
    estilos = [
        ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.black),
        ("FONTNAME", (0, 0), (-1, 0), "Times-Bold"),
        ("FONTNAME", (0, 1), (-1, -1), "Times-Roman"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.black),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]
    especialidad_actual = None
    contador = 0
    for a in alumnos or []:
        especialidad = _detectar_clave(a, ["ESPECIALIDAD", "nom_escuela", "escuela"], contains=["ESPECIALIDAD", "ESCUELA"])
        agrupar = tipo_tramite in {"expedito", "titulo_profesional"} and especialidad
        if agrupar and especialidad != especialidad_actual:
            especialidad_actual = especialidad
            if tipo_tramite == "titulo_profesional":
                contador = 0
            data.append([especialidad] + [""] * (len(encabezados) - 1))
            fila_especialidad = len(data) - 1
            estilos.extend([
                ("SPAN", (0, fila_especialidad), (-1, fila_especialidad)),
                ("FONTNAME", (0, fila_especialidad), (-1, fila_especialidad), "Times-Bold"),
                ("ALIGN", (0, fila_especialidad), (-1, fila_especialidad), "LEFT"),
                ("BACKGROUND", (0, fila_especialidad), (-1, fila_especialidad), colors.whitesmoke),
            ])

        orden = _detectar_clave(a, ["N_ORDEN", "nro", "numero", "orden"], contains=["ORDEN", "NRO"])
        contador += 1
        nombre = _detectar_clave(a, ["APELLIDOS_NOMBRES", "nom_alumnos", "nombre", "apellidos_nombres"], contains=["APELLIDO", "NOMBRE"])
        expediente = _detectar_clave(a, ["EXP_N", "exp_nro", "exp", "numero_expediente"], contains=["EXP"])
        folios = _detectar_clave(a, ["FOLIOS", "folios"], contains=["FOLIO"])
        if tipo_tramite == "expedito":
            fila = [orden or str(contador), nombre, expediente, folios]
        elif tipo_tramite == "titulo_profesional":
            fila = [orden or str(contador), nombre, expediente,
                    _detectar_clave(a, ["MODALIDAD", "modalidad"], contains=["MODALIDAD"]), folios]
        elif tipo_tramite == "reserva_matricula":
            fila = [nombre,
                    _detectar_clave(a, ["CODIGO", "codigo", "CODIGO_ALUMNO"], contains=["CODIGO", "C\u00d3DIGO"]),
                    _detectar_clave(a, ["CONDICION", "condicion"], contains=["CONDICION", "CONDICI\u00d3N"])]
        else:
            fila = [orden or str(contador), nombre,
                    _detectar_clave(a, ["CORREO_INSTITUCIONAL", "correo", "email"], contains=["CORREO", "EMAIL"]),
                    _detectar_clave(a, ["DNI", "documento_identidad"], contains=["DNI"]),
                    _detectar_clave(a, ["CATEGORIA_DOCENTE", "categoria", "categoría"], contains=["CATEGORIA", "CATEGOR\u00cdA"]),
                    _detectar_clave(a, ["CONDICION_MIEMBRO", "condicion", "condición"], contains=["CONDICION", "CONDICI\u00d3N"])]
        data.append(fila)
    if tipo_tramite in {"contratacion_docente", "titulo_profesional"}:
        data = [[Paragraph(escape(str(c)), ParagraphStyle("th", fontName="Times-Bold", fontSize=7.5, leading=9, alignment=TA_CENTER)) for c in data[0]]] + [
            [Paragraph(escape(str(c)), ParagraphStyle("celda", fontName="Times-Roman", fontSize=7.5, leading=9, alignment=TA_LEFT)) if c else "" for c in row]
            for row in data[1:]
        ]
    tabla = Table(
        data,
        colWidths=[ancho_util * proporciones[i] for i in range(len(proporciones))],
        repeatRows=1,
    )
    tabla.setStyle(TableStyle(estilos))
    return tabla




def generar_pdf_plantilla(texto, ruta, alumnos=None, tipo_tramite="expedito"):
    m = re.search(r"RESOLUCIÓN DECANAL Nº\s*(\S+)", texto)
    numero_resolucion = m.group(1) if m else ""
    numero_resolucion = numero_resolucion.split("-CF-FIIS-UNFV")[0].strip()

    ancho, alto = A4
    from reportlab.platypus import BaseDocTemplate

    doc = BaseDocTemplate(
        str(ruta),
        pagesize=A4,
        leftMargin=MARGEN_IZQUIERDO,
        rightMargin=MARGEN_DERECHO,
        topMargin=MARGEN_SUPERIOR_PRIMERA,
        bottomMargin=MARGEN_INFERIOR,
    )

    frame_primera = Frame(
        MARGEN_IZQUIERDO,
        MARGEN_INFERIOR,
        ancho - MARGEN_IZQUIERDO - MARGEN_DERECHO,
        alto - MARGEN_SUPERIOR_PRIMERA - MARGEN_INFERIOR,
        id="frame_primera",
        leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0,
    )
    frame_siguientes = Frame(
        MARGEN_IZQUIERDO,
        MARGEN_INFERIOR,
        ancho - MARGEN_IZQUIERDO - MARGEN_DERECHO,
        alto - MARGEN_SUPERIOR_SIGUIENTES - MARGEN_INFERIOR,
        id="frame_siguientes",
        leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0,
    )

    plantilla_primera = PageTemplate(
        id="primera",
        frames=[frame_primera],
        onPage=lambda canvas, d: encabezado(canvas, d, numero_resolucion),
        autoNextPageTemplate="siguientes",
    )
    plantilla_siguientes = PageTemplate(
        id="siguientes",
        frames=[frame_siguientes],
        onPage=lambda canvas, d: encabezado(canvas, d, numero_resolucion),
    )
    doc.addPageTemplates([plantilla_primera, plantilla_siguientes])

    styles = {
        "titulo": ParagraphStyle("titulo", fontName="Times-BoldItalic", fontSize=13.5, alignment=TA_CENTER, spaceAfter=18),
        "normal": ParagraphStyle("normal", fontName="Times-Roman", fontSize=10.5, leading=15, alignment=TA_JUSTIFY, spaceAfter=8),
        "derecha": ParagraphStyle("derecha", fontName="Times-Roman", fontSize=10.5, alignment=TA_RIGHT, spaceAfter=12),
    }

    contenido = []
    tabla_insertada = False
    for linea in texto.splitlines():
        linea = linea.strip()
        if not linea:
            contenido.append(Spacer(1, 5))
            continue
        if "{TABLA_BACHILLERES}" in linea:
            contenido.append(construir_tabla_bachilleres(alumnos, tipo_tramite))
            contenido.append(Spacer(1, 10))
            tabla_insertada = True
            continue
        marcador_tabla = next((m for m in ("{TABLA}", "{TABLA_RESERVA_MATRICULA}") if m in linea), None)
        if marcador_tabla:
            contenido.append(construir_tabla_bachilleres(alumnos, tipo_tramite))
            contenido.append(Spacer(1, 10))
            tabla_insertada = True
            continue
        if (linea.startswith("UNIVERSIDAD") or linea.startswith("FACULTAD")
                or linea.startswith("SECRETARÍA") or linea.startswith("\u201cAño")
                or linea.startswith('"Año') or linea.startswith("“Año")):
            continue
        contenido.append(crear_parrafo(linea, styles))

    # Compatibilidad con textos donde el marcador está pegado al artículo.
    if not tabla_insertada and any(m in texto for m in ("{TABLA_BACHILLERES}", "{TABLA}", "{TABLA_RESERVA_MATRICULA}")):
        contenido.append(construir_tabla_bachilleres(alumnos, tipo_tramite))

    doc.build(contenido, canvasmaker=NumeracionCanvas)
    return str(ruta)
