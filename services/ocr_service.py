import io
import numpy as np
from PIL import Image
from pdf2image import convert_from_bytes
import os
import config

# Variable global para cargar el modelo de forma perezosa (lazy loading)
reader = None

def load_ai_model():
    global reader
    if reader is None:
        import easyocr
        print("Cargando modelo de IA (EasyOCR con Deep Learning)...")
        # Inicializa el modelo para español. Usa GPU si está disponible, sino CPU.
        reader = easyocr.Reader(['es'], gpu=False)
        print("Modelo IA cargado correctamente.")

def extraer_datos_oficio(file_bytes: bytes, filename: str) -> dict:
    """
    Recibe los bytes de un archivo (PDF o Imagen).
    Utiliza el modelo de Inteligencia Artificial EasyOCR (Redes Neuronales)
    para leer el documento completo con altísima precisión.
    """
    try:
        # 1. Preparar la imagen
        if filename.lower().endswith('.pdf'):
            images = convert_from_bytes(file_bytes, first_page=1, last_page=1, poppler_path=config.poppler_path())
            if not images:
                raise ValueError("No se pudo extraer ninguna página del PDF.")
            imagen = images[0].convert("RGB")
        else:
            imagen = Image.open(io.BytesIO(file_bytes)).convert("RGB")
        
        # 2. Cargar el modelo AI
        load_ai_model()
        
        # 3. EasyOCR requiere un arreglo numpy en lugar de un objeto PIL Image
        img_np = np.array(imagen)

        # 4. Extraer SIN agrupar párrafos (mantiene saltos de línea estrictos para las Regex)
        result_para_regex = reader.readtext(img_np, detail=0, paragraph=False)
        texto_para_regex = "\n".join(result_para_regex)
        
        # 5. Extraer AGRUPANDO párrafos (para mostrar un texto bonito en la interfaz)
        result_para_ui = reader.readtext(img_np, detail=0, paragraph=True)
        texto_para_ui = "\n\n".join(result_para_ui)
        
    except Exception as e:
        print(f"Error procesando con IA local: {e}")
        return {
            "texto_crudo": f"Error IA: {str(e)}",
            "datos_sugeridos": {"nro_oficio": None, "fecha": None, "remitente": None, "destinatario": None, "asunto": None}
        }
    
    # 6. Intentar extracción con LLM Local (Ollama)
    from services.llm_service import extraer_json_con_llm
    datos = extraer_json_con_llm(texto_para_regex)
    
    if not datos:
        print("Fallback a extracción por expresiones regulares (Regex).")
        from services.extractors.oficio_extractor import extraer_campos_oficio
        datos = extraer_campos_oficio(texto_para_regex)
    
    # 7. Recortar el texto bonito para que SOLO muestre el cuerpo del mensaje
    import re
    # Busca desde "De mi consideración" (incluyéndolo) hasta antes de "Atentamente"
    match_cuerpo = re.search(r'(De mi consideraci[oó]n:?.*?)(?=\n*Atentamente)', texto_para_ui, re.IGNORECASE | re.DOTALL)
    if match_cuerpo:
        cuerpo_bonito = match_cuerpo.group(1).strip()
    else:
        # Fallback alternativo: Desde "Tengo el agrado"
        match_cuerpo = re.search(r'(Tengo el agrado.*?)(?=\n*Atentamente)', texto_para_ui, re.IGNORECASE | re.DOTALL)
        if match_cuerpo:
            cuerpo_bonito = match_cuerpo.group(1).strip()
        else:
            # Si no encuentra ninguna de las frases clave, devuelve todo
            cuerpo_bonito = texto_para_ui
        
    return {
        "texto_crudo": cuerpo_bonito, # Devolvemos a la UI SOLO el cuerpo recortado
        "datos_sugeridos": datos
    }


def extraer_texto_resolucion(file_bytes: bytes, filename: str) -> str:
    """Lee texto seleccionable de PDF; usa OCR para escaneos e imágenes."""
    if filename.lower().endswith('.pdf'):
        from pypdf import PdfReader
        try:
            pdf = PdfReader(io.BytesIO(file_bytes))
            texto = "\n".join(pagina.extract_text() or "" for pagina in pdf.pages).strip()
            if len(texto) >= 80:
                return texto
        except Exception:
            pass  # PDF escaneado: intentar OCR.
        try:
            images = convert_from_bytes(file_bytes, poppler_path=config.poppler_path())
        except Exception as exc:
            raise RuntimeError("No se pudo convertir el PDF escaneado. Verifique POPPLER_PATH y los ejecutables pdfinfo.exe y pdftoppm.exe.") from exc
        if not images:
            raise ValueError("El PDF no contiene páginas legibles")
    else:
        images = [Image.open(io.BytesIO(file_bytes))]
    load_ai_model()
    lineas = []
    for imagen in images:
        lineas.extend(reader.readtext(np.array(imagen.convert("RGB")), detail=0, paragraph=False))
    texto = "\n".join(lineas).strip()
    if not texto:
        raise ValueError("No se detectó texto en el documento")
    return texto


def extraer_datos_resolucion(file_bytes: bytes, filename: str) -> dict:
    texto = extraer_texto_resolucion(file_bytes, filename)
    from services.llm_service import extraer_json_con_llm_resolucion, estado_proveedores
    datos = extraer_json_con_llm_resolucion(texto)
    if not datos or not any(valor for valor in datos.values()):
        raise RuntimeError(
            f"Se leyó el PDF ({len(texto)} caracteres de texto), pero el modelo de IA no devolvió campos. "
            f"{estado_proveedores()} Intente de nuevo; si el documento es un escaneo de baja calidad, "
            "use una imagen más nítida o cree la resolución manualmente."
        )
    return {"texto_crudo": texto, "datos_sugeridos": datos}
