$ErrorActionPreference = "Stop"

if ([string]::IsNullOrWhiteSpace($env:USERPROFILE)) {
    throw "USERPROFILE is not set; cannot determine the installation directory."
}

$installDirectory = Join-Path $env:USERPROFILE "Maicer"
$legacyInstallDirectory = Join-Path $env:USERPROFILE "VoxCode"
if (-not (Test-Path -LiteralPath $installDirectory) -and
    (Test-Path -LiteralPath $legacyInstallDirectory -PathType Container)) {
    Write-Host "Found the previous VoxCode installation at $legacyInstallDirectory."
}
$scriptDirectory = [System.IO.Path]::GetFullPath($PSScriptRoot).TrimEnd("\")
$installPath = [System.IO.Path]::GetFullPath($installDirectory).TrimEnd("\")
if ($scriptDirectory.Equals($installPath, [System.StringComparison]::OrdinalIgnoreCase)) {
    throw "Run install.ps1 from outside the destination folder: $installDirectory"
}

if (Test-Path -LiteralPath $installDirectory) {
    if (-not (Test-Path -LiteralPath $installDirectory -PathType Container)) {
        throw "The installation path exists but is not a directory: $installDirectory"
    }
    $existingContents = @(Get-ChildItem -LiteralPath $installDirectory -Force)
    if ($existingContents.Count -gt 0) {
        throw "The destination is not empty: $installDirectory. Move or back it up before installing."
    }
}

$repositorySlug = "AIShivamRajput/Maicer-First-Version"
$gitConfigPath = Join-Path $PSScriptRoot ".git\config"
if (Test-Path -LiteralPath $gitConfigPath) {
    $gitConfig = Get-Content -LiteralPath $gitConfigPath -Raw
    $originSection = [regex]::Match(
        $gitConfig,
        '(?ims)^\s*\[remote\s+"origin"\]\s*(?<body>.*?)(?=^\s*\[|\z)'
    )
    if ($originSection.Success) {
        $urlEntry = [regex]::Match($originSection.Groups["body"].Value, '(?im)^\s*url\s*=\s*(?<url>.+?)\s*$')
        if ($urlEntry.Success) {
            $remoteUrl = $urlEntry.Groups["url"].Value.Trim()
            $githubRemote = [regex]::Match(
                $remoteUrl,
                '^(?:https?://github\.com/|git@github\.com:|ssh://git@github\.com/)(?<slug>[^?#]+)$',
                [System.Text.RegularExpressions.RegexOptions]::IgnoreCase
            )
            if ($githubRemote.Success) {
                $candidateSlug = $githubRemote.Groups["slug"].Value.Trim("/")
                if ($candidateSlug.EndsWith(".git", [System.StringComparison]::OrdinalIgnoreCase)) {
                    $candidateSlug = $candidateSlug.Substring(0, $candidateSlug.Length - 4)
                }
                if ($candidateSlug -match '^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$') {
                    $repositorySlug = $candidateSlug
                }
            }
        }
    }
}

$githubBaseUrl = "https://github.com"
$archiveUrl = "$githubBaseUrl/$repositorySlug/archive/refs/heads/main.zip"
$stagingDirectory = Join-Path $env:TEMP ("Maicer-install-" + [guid]::NewGuid().ToString("N"))
$archivePath = Join-Path $stagingDirectory "main.zip"
$extractDirectory = Join-Path $stagingDirectory "extracted"

try {
    New-Item -ItemType Directory -Path $stagingDirectory | Out-Null
    Write-Host "Downloading $repositorySlug (main branch)..."
    Invoke-WebRequest -Uri $archiveUrl -OutFile $archivePath -UseBasicParsing
    Expand-Archive -LiteralPath $archivePath -DestinationPath $extractDirectory

    $archiveRoots = @(Get-ChildItem -LiteralPath $extractDirectory -Directory)
    if ($archiveRoots.Count -ne 1) {
        throw "The GitHub archive did not contain exactly one repository folder."
    }

    $repositoryDirectory = $archiveRoots[0].FullName
    foreach ($requiredFile in @("pyproject.toml", "main.py", "Start_Maicer.bat")) {
        if (-not (Test-Path -LiteralPath (Join-Path $repositoryDirectory $requiredFile))) {
            throw "The downloaded archive is missing $requiredFile."
        }
    }

    if (Test-Path -LiteralPath $installDirectory) {
        Remove-Item -LiteralPath $installDirectory
    }
    Move-Item -LiteralPath $repositoryDirectory -Destination $installDirectory
}
finally {
    if (Test-Path -LiteralPath $stagingDirectory) {
        Remove-Item -LiteralPath $stagingDirectory -Recurse -Force
    }
}

$uvCommand = Get-Command "uv.exe" -ErrorAction SilentlyContinue
if (-not $uvCommand) {
    Write-Host "Installing uv..."
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
    if ($LASTEXITCODE -ne 0) {
        throw "The uv installer failed with exit code $LASTEXITCODE."
    }

    $uvInstallDirectory = Join-Path $env:USERPROFILE ".local\bin"
    $persistedUserPath = [Environment]::GetEnvironmentVariable("Path", "User")
    if ($persistedUserPath) {
        $env:Path = "$persistedUserPath;$env:Path"
    }
    if (Test-Path -LiteralPath $uvInstallDirectory) {
        $env:Path = "$uvInstallDirectory;$env:Path"
    }
    $uvCommand = Get-Command "uv.exe" -ErrorAction SilentlyContinue
}
if (-not $uvCommand) {
    throw "uv was installed but could not be found on PATH."
}

Write-Host "Installing Python 3.12 with uv..."
& $uvCommand.Source python install 3.12
if ($LASTEXITCODE -ne 0) {
    throw "uv could not install Python 3.12 (exit code $LASTEXITCODE)."
}

Write-Host "Installing Maicer dependencies..."
Push-Location $installDirectory
try {
    & $uvCommand.Source sync --python 3.12 --extra cpp
    $syncExitCode = $LASTEXITCODE
    if ($syncExitCode -ne 0) {
        Write-Warning "The optional pywhispercpp install failed; retrying with the faster-whisper fallback."
        & $uvCommand.Source sync --python 3.12
        $syncExitCode = $LASTEXITCODE
    }
    if ($syncExitCode -ne 0) {
        throw "uv sync failed with exit code $syncExitCode."
    }
}
finally {
    Pop-Location
}

$batchPath = Join-Path $installDirectory "Start_Maicer.bat"
$desktopDirectory = [System.Environment]::GetFolderPath(
    [System.Environment+SpecialFolder]::DesktopDirectory
)
$shortcutPath = Join-Path $desktopDirectory "Maicer.lnk"
$startMenuDirectory = Join-Path ([System.Environment]::GetFolderPath(
    [System.Environment+SpecialFolder]::Programs
)) "Maicer"
New-Item -ItemType Directory -Path $startMenuDirectory -Force | Out-Null
$startMenuShortcutPath = Join-Path $startMenuDirectory "Maicer.lnk"
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($shortcutPath)
$shortcut.TargetPath = $batchPath
$shortcut.WorkingDirectory = $installDirectory
$shortcut.Save()
$startMenuShortcut = $shell.CreateShortcut($startMenuShortcutPath)
$startMenuShortcut.TargetPath = $batchPath
$startMenuShortcut.WorkingDirectory = $installDirectory
$startMenuShortcut.Save()

Write-Host "Launching Maicer..."
Start-Process -FilePath $batchPath -WorkingDirectory $installDirectory
