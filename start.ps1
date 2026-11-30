# SonicVision Launcher for Windows PowerShell
Write-Host "=========================================" -ForegroundColor Cyan
Write-Host "       Launching SonicVision AI          " -ForegroundColor Cyan
Write-Host "=========================================" -ForegroundColor Cyan

# 1. Start Backend in a separate window
Write-Host "[1/2] Starting Backend (port 8001)..." -ForegroundColor Yellow
Start-Process powershell -ArgumentList "-NoExit", "-Command", "cd '$PSScriptRoot\backend'; .\venv\Scripts\uvicorn.exe server:app --reload --port 8001"

# 2. Start Frontend (Vite) in a separate window
Write-Host "[2/2] Starting Frontend (Vite, port 3000)..." -ForegroundColor Yellow
Start-Process powershell -ArgumentList "-NoExit", "-Command", "cd '$PSScriptRoot\frontend'; npm run dev"

Write-Host ""
Write-Host "Both servers launched! Open http://localhost:3000 in your browser." -ForegroundColor Green
