$ErrorActionPreference = "Stop"

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$BackendPython = Join-Path $RepoRoot "backend\.venv\Scripts\python.exe"

if (-not (Test-Path $BackendPython)) {
    throw "Backend virtualenv python not found at $BackendPython"
}

function Invoke-Step {
    param(
        [Parameter(Mandatory = $true)][string]$Title,
        [Parameter(Mandatory = $true)][string]$WorkingDirectory,
        [Parameter(Mandatory = $true)][scriptblock]$Command
    )

    Write-Host ""
    Write-Host "=== $Title ===" -ForegroundColor Cyan
    Push-Location $WorkingDirectory
    try {
        & $Command
        if ($LASTEXITCODE -ne 0) {
            throw "Step failed ($Title) with exit code $LASTEXITCODE"
        }
    }
    finally {
        Pop-Location
    }
}

Invoke-Step -Title "Backend: Python version" -WorkingDirectory (Join-Path $RepoRoot "backend") -Command {
    & $BackendPython --version
}

Invoke-Step -Title "Backend: pip check" -WorkingDirectory (Join-Path $RepoRoot "backend") -Command {
    & $BackendPython -m pip check
}

Invoke-Step -Title "Backend: ruff" -WorkingDirectory (Join-Path $RepoRoot "backend") -Command {
    & $BackendPython -m ruff check .
}

Invoke-Step -Title "Backend: mypy" -WorkingDirectory (Join-Path $RepoRoot "backend") -Command {
    & $BackendPython -m mypy app tests scripts
}

Invoke-Step -Title "Backend: pytest" -WorkingDirectory (Join-Path $RepoRoot "backend") -Command {
    & $BackendPython -m pytest -v
}

Invoke-Step -Title "Renderer: unit tests" -WorkingDirectory (Join-Path $RepoRoot "renderer") -Command {
    npm test
}

Invoke-Step -Title "Renderer: typecheck" -WorkingDirectory (Join-Path $RepoRoot "renderer") -Command {
    npm run typecheck
}

Invoke-Step -Title "Renderer: eslint" -WorkingDirectory (Join-Path $RepoRoot "renderer") -Command {
    npm run lint
}

Invoke-Step -Title "Renderer: prettier check" -WorkingDirectory (Join-Path $RepoRoot "renderer") -Command {
    npm run format:check
}

Invoke-Step -Title "Renderer: build" -WorkingDirectory (Join-Path $RepoRoot "renderer") -Command {
    npm run build
}

Invoke-Step -Title "Frontend: openapi sync" -WorkingDirectory (Join-Path $RepoRoot "frontend") -Command {
    npm run openapi:check
}

Invoke-Step -Title "Frontend: unit & component tests" -WorkingDirectory (Join-Path $RepoRoot "frontend") -Command {
    npm test
}

Invoke-Step -Title "Frontend: typecheck" -WorkingDirectory (Join-Path $RepoRoot "frontend") -Command {
    npm run typecheck
}

Invoke-Step -Title "Frontend: eslint" -WorkingDirectory (Join-Path $RepoRoot "frontend") -Command {
    npm run lint
}

Invoke-Step -Title "Frontend: prettier check" -WorkingDirectory (Join-Path $RepoRoot "frontend") -Command {
    npm run format:check
}

Invoke-Step -Title "Frontend: build" -WorkingDirectory (Join-Path $RepoRoot "frontend") -Command {
    npm run build
}

Write-Host ""
Write-Host "ALL CHECKS PASSED." -ForegroundColor Green
