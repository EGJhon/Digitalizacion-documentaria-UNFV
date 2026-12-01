"""Configuracion y rutas compartidas para ejecucion local y en contenedores."""
import os
import shutil
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")
OUTPUT_DIR = BASE_DIR / "documentos_generados"
ASSETS_DIR = BASE_DIR / "assets"
RECURSOS_DIR = ASSETS_DIR / "recursos"


def _first_file(*candidates):
    """Devuelve la primera ruta de archivo existente (ignora valores vacios o invalidos)."""
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return str(candidate)
    return None


def wkhtmltopdf_config():
    import pdfkit

    executable = _first_file(
        os.getenv("WKHTMLTOPDF_PATH"),
        shutil.which("wkhtmltopdf"),
        Path(r"C:\Program Files\wkhtmltopdf\bin\wkhtmltopdf.exe"),
        BASE_DIR / "herramientas" / "wkhtmltox" / "bin" / "wkhtmltopdf.exe",
    )
    if not executable:
        raise RuntimeError(
            "No se encontro wkhtmltopdf. Instalalo y agregalo al PATH, "
            "o configura WKHTMLTOPDF_PATH en el archivo .env"
        )
    return pdfkit.configuration(wkhtmltopdf=executable)


def poppler_path():
    """Carpeta con pdfinfo.exe/pdftoppm.exe, o None para buscar en el PATH."""
    configured = os.getenv("POPPLER_PATH")
    if configured and Path(configured).is_dir():
        return configured
    for carpeta in sorted((BASE_DIR / "herramientas").glob("poppler*")):
        for bin_dir in (carpeta / "Library" / "bin", carpeta / "bin"):
            if (bin_dir / "pdfinfo.exe").is_file() or (bin_dir / "pdfinfo").is_file():
                return str(bin_dir)
    return None
