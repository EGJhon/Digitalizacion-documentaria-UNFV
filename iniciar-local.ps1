param([int]$Port = 8000, [switch]$Instalar)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$pythonLocal = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
$venvDir = Join-Path $PSScriptRoot '.venv'

function Test-Entorno {
    if (!(Test-Path -LiteralPath $pythonLocal)) { return $false }
    & $pythonLocal -c "import sys" 2>$null
    return ($LASTEXITCODE -eq 0)
}

# El entorno virtual puede haber sido creado en otra PC (rutas de Python invalidas).
if (!(Test-Entorno)) {
    if (Test-Path -LiteralPath $venvDir) {
        Write-Host 'El entorno virtual existente no es valido; se recrea...'
        Remove-Item -LiteralPath $venvDir -Recurse -Force
    }
    $baseExe = $null
    $baseArgs = @()
    if (Get-Command py -ErrorAction SilentlyContinue) {
        $baseExe = 'py'
        $baseArgs = @('-3')
    } elseif (Get-Command python -ErrorAction SilentlyContinue) {
        $baseExe = 'python'
    } else {
        throw 'No se encontro Python. Instala Python 3.10 o superior y marca "Add Python to PATH".'
    }
    & $baseExe @baseArgs -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw 'No se pudo crear el entorno virtual.' }
    $Instalar = $true
}

if (!$Instalar) {
    & $pythonLocal -c "import fastapi, uvicorn, sqlalchemy, dotenv, jwt, bcrypt, pdfkit, pdf2image, pypdf, easyocr, reportlab" 2>$null
    if ($LASTEXITCODE -ne 0) { $Instalar = $true }
}

if (!(Test-Path -LiteralPath '.env')) {
    $secretLocal = [guid]::NewGuid().ToString('N') + [guid]::NewGuid().ToString('N')
    $envLocal = [IO.File]::ReadAllText((Join-Path $PSScriptRoot '.env.example'))
    $envLocal = $envLocal.Replace('SECRET_KEY=', "SECRET_KEY=$secretLocal")
    [IO.File]::WriteAllText((Join-Path $PSScriptRoot '.env'), $envLocal)
}

if ($Instalar) {
    & $pythonLocal -m pip install -r requirements.txt
    if ($LASTEXITCODE -ne 0) { throw 'Fallo la instalacion de dependencias.' }
}

# Avisos de herramientas opcionales para PDF.
$wkhtmltopdf = $env:WKHTMLTOPDF_PATH
$localWk = Join-Path $PSScriptRoot 'herramientas\wkhtmltox\bin\wkhtmltopdf.exe'
if (Test-Path -LiteralPath $localWk) {
    $env:WKHTMLTOPDF_PATH = $localWk
    $wkhtmltopdf = $localWk
}
if (!$wkhtmltopdf -or !(Test-Path -LiteralPath $wkhtmltopdf)) {
    $systemWk = 'C:\Program Files\wkhtmltopdf\bin\wkhtmltopdf.exe'
    if (Test-Path -LiteralPath $systemWk) {
        $env:WKHTMLTOPDF_PATH = $systemWk
    } else {
        Write-Host 'Aviso: no se encontro wkhtmltopdf; la generacion de PDF de oficios/resoluciones fallara.'
        Write-Host '        Instala wkhtmltopdf y agregalo al PATH, o coloca la version portable en herramientas\wkhtmltox\bin\.'
        Write-Host '        Las resoluciones por tramite (reportlab) no necesitan wkhtmltopdf.'
    }
}

# Poppler portable opcional para el OCR de PDFs.
if (!$env:POPPLER_PATH) {
    Get-ChildItem -Path (Join-Path $PSScriptRoot 'herramientas') -Directory -Filter 'poppler*' -ErrorAction SilentlyContinue |
        ForEach-Object {
            foreach ($bin in @((Join-Path $_.FullName 'Library\bin'), (Join-Path $_.FullName 'bin'))) {
                if (!$env:POPPLER_PATH -and (Test-Path -LiteralPath (Join-Path $bin 'pdfinfo.exe'))) {
                    $env:POPPLER_PATH = $bin
                }
            }
        }
    if ($env:POPPLER_PATH) { Write-Host "Poppler detectado en: $env:POPPLER_PATH" }
    else { Write-Host 'Aviso: Poppler no detectado; el OCR de PDFs fallara hasta configurar POPPLER_PATH. Las imagenes si funcionan.' }
}

& $pythonLocal -m uvicorn main:app --reload --host 127.0.0.1 --port $Port
