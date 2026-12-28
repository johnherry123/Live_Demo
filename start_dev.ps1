$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Py = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Py)) { $Py = "python" }

Write-Host "[1/2] Khoi chay Server FFmpeg 24/7 tai http://127.0.0.1:8000 ..."
$Server = Start-Process -FilePath $Py -ArgumentList "-m uvicorn app.main:app --host 0.0.0.0 --port 8000 --timeout-keep-alive 30" -WorkingDirectory (Join-Path $Root "services\stream-server") -PassThru

Write-Host "[2/2] Khoi chay Web App Next.js tai http://localhost:3000/luong-live ..."
try {
    Set-Location (Join-Path $Root "apps\web")
    npm run dev
}
finally {
    if ($Server -and -not $Server.HasExited) {
        Stop-Process -Id $Server.Id -Force -ErrorAction SilentlyContinue
    }
}
