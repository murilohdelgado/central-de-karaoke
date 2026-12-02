# Central de Karaoke - Inicializador

$ErrorActionPreference = "Stop"

try {
    Set-Location $PSScriptRoot

    # Configurar ambiente virtual
    $env:VIRTUAL_ENV = Join-Path $PSScriptRoot ".venv"
    $scripts = Join-Path $env:VIRTUAL_ENV "Scripts"
    $env:PATH = "$scripts;$env:PATH"

    $python = Join-Path $scripts "python.exe"
    $demucs = Join-Path $scripts "demucs.exe"

    # Verificar dependencias
    if (-not (Test-Path $python)) {
        throw "Python do ambiente virtual nao encontrado."
    }

    if (-not (Test-Path $demucs)) {
        throw "Executavel do Demucs nao encontrado."
    }

    Write-Host "Iniciando Central de Karaoke..."
    Write-Host "Ambiente virtual configurado."

    $url = "http://127.0.0.1:8501"

    # Abrir navegador quando o servidor estiver pronto
    $job = Start-Job -ScriptBlock {
        param($url)

        for ($i = 0; $i -lt 60; $i++) {
            try {
                Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 2 -ErrorAction Stop | Out-Null
                Start-Process $url
                return
            }
            catch {
                Start-Sleep -Seconds 1
            }
        }
    } -ArgumentList $url

    # Iniciar servidor Streamlit
    & $python -m streamlit run app.py `
        --server.address 127.0.0.1 `
        --server.port 8501 `
        --server.headless true `
        --server.enableCORS true `
        --server.enableXsrfProtection true `
        --browser.gatherUsageStats false

    if ($LASTEXITCODE -ne 0) {
        throw "O Streamlit encerrou com erro."
    }
}
catch {
    Write-Host ""
    Write-Host "Erro ao iniciar a aplicacao:" -ForegroundColor Red
    Write-Host $_.Exception.Message
    Read-Host "Pressione Enter para fechar"
}
finally {
    if ($job) {
        Remove-Job -Job $job -Force -ErrorAction SilentlyContinue
    }
}