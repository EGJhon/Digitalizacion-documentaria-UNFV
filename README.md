# Módulo de Digitalización Documentaria - UNFV

## Descargar y ejecutar

El repositorio es autosuficiente: incluye el código, las plantillas de resolución (`plantillas_resoluciones/`), las imágenes institucionales (`assets/recursos/`) y los archivos de ejemplo. No es necesario copiar carpetas adicionales ni editar configuración para empezar.

### Opción A: Windows con PowerShell

Requisito: Python 3.10 o superior instalado y marcado **"Add Python to PATH"** durante la instalación.

Desde PowerShell, en la carpeta del proyecto descargado:

```powershell
powershell -ExecutionPolicy Bypass -File .\iniciar-local.ps1
```

El script crea el entorno `.venv`, instala las dependencias, genera `.env` con una clave JWT aleatoria y arranca la aplicación en http://127.0.0.1:8000. La primera ejecución tarda varios minutos porque descarga PyTorch y EasyOCR.

Opciones útiles: `-Instalar` reinstala dependencias y `-Port 8001` cambia el puerto.

### Opción B: Docker

Requisito: Docker Desktop con Docker Compose.

```bash
docker compose up --build
```

No hace falta crear `.env`: si no existe, `docker-compose.yml` usa valores locales por defecto (`admin` / `admin123`). Los PDFs se guardan en `documentos_generados/` y la base SQLite en `datos/`, por lo que los datos sobreviven a reinicios y reconstrucciones. Para detenerlo: `docker compose down`.

### Acceso

Interfaz: http://127.0.0.1:8000/ — Swagger: http://127.0.0.1:8000/docs.

Usuario inicial: `admin`; contraseña: `admin123`. Para cambiarlos, edita `APP_ADMIN_USERNAME` y `APP_ADMIN_PASSWORD` en `.env` **antes del primer inicio** (no modifican usuarios ya creados).

La aplicación carga `.env` automáticamente y utiliza SQLite (`digitalizacion.db`) si `DB_SERVER` está vacío. SQL Server es opcional: configura `DB_SERVER=localhost,1433`, `DB_USER`, `DB_PASSWORD` y `DB_NAME`; requiere ODBC Driver 17.

### PDFs y OCR

- **Resoluciones por trámite**: usan `reportlab` y funcionan sin instalar nada adicional.
- **Oficios y resoluciones clásicas**: requieren `wkhtmltopdf`. Se detecta en el PATH, en `C:\Program Files\wkhtmltopdf\bin\wkhtmltopdf.exe` o en la versión portable `herramientas\wkhtmltox\bin\wkhtmltopdf.exe`. También puedes fijar `WKHTMLTOPDF_PATH` en `.env`.
- **OCR**: usa EasyOCR (descarga sus modelos en el primer uso). Para leer PDFs necesita Poppler (`pdfinfo.exe` y `pdftoppm.exe`); coloca la versión portable en `herramientas/poppler-*` o configura `POPPLER_PATH` en `.env`. Las imágenes no requieren Poppler.

Si tienes las versiones portables de wkhtmltopdf y Poppler, guárdalas dentro de `herramientas/` (esa carpeta está excluida de Git por su tamaño) y `iniciar-local.ps1` las detecta automáticamente.

El texto que devuelve el OCR se envía a un proveedor de IA. El orden de intentos es:

1. **NVIDIA API** (`https://integrate.api.nvidia.com`), si `NVIDIA_API_KEY` está configurada.
2. **Gemini**, si `GEMINI_API_KEY` está configurada y no falló por créditos/clave en los últimos 30 minutos.
3. **Ollama local** (`http://127.0.0.1:11434`), que no requiere internet ni clave.

Configura en `.env` el que quieras usar:

```env
NVIDIA_API_KEY=tu_clave
NVIDIA_MODEL=nvidia/nemotron-3.5-lightning-30b-a3b
NVIDIA_REASONING_EFFORT=none

GEMINI_API_KEY=tu_clave
GEMINI_MODEL=gemini-3.6-flash
```

Modelos de NVIDIA probados con resoluciones reales (5 000 caracteres de OCR):

| Modelo | Tiempo | Nota |
|---|---|---|
| `nvidia/nemotron-3.5-lightning-30b-a3b` | ~9 s | Recomendado; requiere `NVIDIA_REASONING_EFFORT=none` |
| `nvidia/nemotron-3.5-bolt-e4b` | ~16 s | Funciona sin flags; a veces omite artículos |
| `moonshotai/kimi-k3.1-pro` | 60–380 s | Más lento; el razonamiento consume `max_tokens` y puede truncar el JSON |
| `google/gemma-3-*` | — | HTTP 404: no habilitado para la cuenta |
| `mistralai/mistral-large-4-1t-a52b` | 176–235 s | Solo emite razonamiento, sin respuesta |

Los modelos con *thinking* activado devuelven el razonamiento pero no el JSON; por eso `NVIDIA_REASONING_EFFORT` debe ser `none` con ellos. Si un modelo rechaza ese parámetro, el backend reintenta automáticamente sin él.

Reinicia Uvicorn después de modificar `.env` (la recarga automática solo vigila archivos `.py`). EasyOCR sigue leyendo el documento; el proveedor de IA solo recibe el texto OCR, y la clave permanece en el backend. Si no hay clave o todos los proveedores fallan, los oficios usan expresiones regulares y las resoluciones devuelven texto OCR sin campos estructurados.

Para comprobar qué proveedor está en uso, inicia sesión y consulta `GET /api/v1/extraer/estado`: devuelve el proveedor activo, el modelo configurado y el último proveedor que respondió (`ultimo_uso`). Con `?probar=true` hace además una llamada real y reporta si funcionó y cuánto tardó. En la consola de Uvicorn se registra una línea como `Extraccion realizada con NVIDIA (nvidia/nemotron-3.5-lightning-30b-a3b).` por cada extracción.

Interfaz: http://127.0.0.1:8000/ — Swagger: http://127.0.0.1:8000/docs.


Este es el backend del Módulo de Digitalización Documentaria, construido con FastAPI. Permite la extracción de datos de documentos mediante OCR, la generación de PDFs estructurados y el almacenamiento de la información en una base de datos relacional.

## Tecnologías Utilizadas

- **FastAPI**: Framework web de alto rendimiento.
- **SQLAlchemy**: ORM para la interacción con la base de datos.
- **EasyOCR**: Para la extracción de texto de imágenes y PDFs.
- **SQL Server / SQLite**: Base de datos principal (SQL Server) con soporte local (SQLite).
- **reportlab y wkhtmltopdf**: Generación de los PDFs de resoluciones y oficios.
- **Docker**: Para facilitar el despliegue de la aplicación.

## Características Principales

1. **Extracción (OCR)**: Subida de documentos (PDF o Imagen) para extraer su contenido de texto.
2. **Generación de Documentos**: Creación de documentos oficiales ("Oficios" y próximamente "Resoluciones") y generación física de PDFs.
3. **Gestión Documental**: Almacenamiento del registro (Documento Maestro) e historial de documentos generados.
4. **Autenticación**: Endpoint básico de login protegido por variables de entorno.

## Requisitos Previos

- Python 3.10+ (si se ejecuta localmente sin Docker).
- [EasyOCR](https://github.com/JaidedAI/EasyOCR) (se instala con `requirements.txt`; descarga sus modelos en el primer uso).
- Docker y Docker Compose (opcional, para despliegue en contenedores).

## Configuración y Variables de Entorno

El proyecto soporta configuración mediante variables de entorno. Puedes crear un archivo `.env` o configurarlas directamente en tu sistema o en el `docker-compose.yml`:

```env
# Credenciales de acceso de administrador (Auth)
APP_ADMIN_USERNAME=admin
APP_ADMIN_PASSWORD=admin123

# Configuración de Base de Datos (SQL Server)
DB_SERVER=host.docker.internal,1433
DB_USER=Digital
DB_PASSWORD=**********
DB_NAME=DigitalizacionDB
```

*Nota: Si las variables de base de datos no están definidas, la aplicación utilizará automáticamente una base de datos SQLite de forma local para facilitar el desarrollo.*

## Configuración de SQL Server (Solo Windows)

Si vas a conectar la aplicación (ya sea desde Docker o localmente) a una instancia de SQL Server en tu máquina, debes asegurarte de realizar estas configuraciones previas:

### 1. Habilitar el puerto TCP/IP 1433
Por defecto, SQL Server no permite conexiones por red, lo cual es estrictamente necesario para conectar la aplicación (especialmente si corre en Docker) a tu base de datos local.
1. Abre **SQL Server Configuration Manager** (Administrador de configuración de SQL Server) en Windows o `CMD + R` y SQLServerManager16.msc.
2. Expande **Configuración de red de SQL Server** y selecciona **Protocolos de MSSQLSERVER** (o la instancia que uses, como `SQLEXPRESS`).
3. Haz clic derecho en **TCP/IP** y selecciona **Habilitar**.
4. Haz doble clic en **TCP/IP**, ve a la pestaña **Direcciones IP**, y baja hasta la sección **IPAll** (al final). Asegúrate de que el campo **Puerto TCP** tenga el valor `1433` (y deja vacíos los Puertos dinámicos TCP).
5. Ve a **Servicios de SQL Server** en el panel izquierdo, haz clic derecho en tu servicio principal (ej. `SQL Server (MSSQLSERVER)` o `SQL Server (SQLEXPRESS)`) y selecciona **Reiniciar**.
*(Importante: Si el Firewall de Windows está activo, asegúrate de crear una nueva regla de entrada para permitir el tráfico en el puerto TCP 1433).*

### 2. Crear un usuario de SQL Server (Autenticación Mixta)
El usuario que definas en tu archivo `.env` o en el bloque de variables de entorno debe existir en la base de datos con los permisos necesarios.
1. Abre **SQL Server Management Studio (SSMS)** y conéctate a tu servidor local.
2. Asegúrate de que el servidor permita autenticación por usuario/contraseña: Haz clic derecho a tu servidor en el Explorador de objetos > Propiedades > Seguridad > Selecciona **"Modo de autenticación de Windows y SQL Server"** > Ok (Requerirá reiniciar el servicio).
3. Expande la carpeta **Seguridad** > **Inicios de sesión**.
4. Haz clic derecho y selecciona **Nuevo inicio de sesión...**
5. En **Nombre de inicio de sesión**, escribe el usuario que usarás (ej. `Digital`).
6. Selecciona **Autenticación de SQL Server**, ingresa tu contraseña y desmarca "Exigir directivas de contraseña" para evitar que caduque rápidamente.
7. En el panel izquierdo, ve a la pestaña **Asignación de usuarios**, selecciona tu base de datos (ej. `DigitalizacionDB`) y en la parte inferior marca el rol `db_owner` (o los permisos de lectura/escritura que correspondan).
8. Haz clic en **Aceptar**.

## Ejecución con Docker (opcional)

1. Descarga o clona el repositorio.
2. Levanta el contenedor (no requiere `.env`):
   ```bash
   docker compose up --build
   ```
3. Accede a la interfaz web principal en: `http://localhost:8000/` 
4. Revisa la documentación interactiva de la API (Swagger) en: `http://localhost:8000/docs`

La primera construcción instala PyTorch, EasyOCR y wkhtmltopdf dentro de la imagen, por lo que puede tardar varios minutos. Los datos quedan en `datos/` (SQLite) y `documentos_generados/` (PDFs). Para personalizar claves o usar SQL Server, crea un `.env` a partir de `.env.example`; Compose tomará esos valores automáticamente.

## Estructura del Proyecto

- `main.py`: Punto de entrada de la aplicación FastAPI.
- `models.py` / `schemas.py`: Definición de modelos de base de datos (SQLAlchemy) y esquemas de validación (Pydantic).
- `database.py`: Configuración y lógica de conexión a la base de datos.
- `router_*.py`: Controladores (Endpoints) divididos por dominio funcional de la API.
- `services/`: Lógica de negocio core (OCR, Generación de PDFs, etc).
- `static/` y `templates/`: Frontend y plantillas HTML para los PDFs.
- `assets/recursos/`: Imágenes institucionales (escudo y fondo) usadas al generar PDFs.
- `plantillas_resoluciones/`: Plantillas de texto de cada trámite.
- `documentos_generados/`: Directorio donde se almacenan temporal o permanentemente los PDFs generados.
- `iniciar-local.ps1`, `Dockerfile` y `docker-compose.yml`: Formas de ejecutar el sistema.
- `tests/`: Pruebas automatizadas.

## Resoluciones por trámite

En **Digitalizar** también puede seleccionar el trámite, subir/arrastrar/pegar un PDF o imagen, pulsar **Extraer Datos con IA (OCR)** y revisar los campos sugeridos antes de guardar. En **Crear → Resolución por trámite** se pueden preparar resoluciones de Expedito, título profesional, reserva de matrícula, reactualización y contratación docente. El formulario toma los campos directamente de las plantillas propias de `plantillas_resoluciones/`. Permite escribirlos manualmente o cargar un PDF/imagen para obtener sugerencias mediante OCR e IA; siempre hay que revisar y completar los datos antes de previsualizar y guardar el PDF. Las plantillas incluyen referencias normativas y fechas de ejemplo, por lo que deben revisarse antes de emitir un acto oficial.
