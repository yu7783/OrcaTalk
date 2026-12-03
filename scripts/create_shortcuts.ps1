param(
    [switch]$InstallDesktop,
    [switch]$InstallStartMenu,
    [switch]$InstallStartup
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$RunPc = Join-Path $Root "run_pc.py"
$IconPath = Join-Path $Root "assets\icons\orcatalk.ico"

# Resolve pythonw.exe dynamically (fallback to default LocalAppData path)
$PywCmd = Get-Command pythonw -ErrorAction SilentlyContinue
if ($null -ne $PywCmd -and (Test-Path $PywCmd.Source)) {
    $Pythonw = $PywCmd.Source
} else {
    $FallbackPyw = Join-Path $env:LOCALAPPDATA "Programs\Python\Python310\pythonw.exe"
    if (Test-Path $FallbackPyw) {
        $Pythonw = $FallbackPyw
    } else {
        throw "pythonw.exe not found in PATH or $FallbackPyw"
    }
}

$Shell = New-Object -ComObject WScript.Shell

function New-MomoShortcut {
    param(
        [string]$DestLnk,
        [string]$ExtraArgs = "",
        [int]$WindowStyle = 1
    )
    $parent = Split-Path -Parent $DestLnk
    if (-not (Test-Path $parent)) {
        New-Item -ItemType Directory -Path $parent -Force | Out-Null
    }
    $sc = $Shell.CreateShortcut($DestLnk)
    $sc.TargetPath = $Pythonw
    $sc.Arguments = if ($ExtraArgs) { "`"$RunPc`" $ExtraArgs" } else { "`"$RunPc`"" }
    $sc.WorkingDirectory = $Root
    if (Test-Path $IconPath) {
        $sc.IconLocation = "$IconPath,0"
    }
    $sc.Description = "OrcaTalk Desktop (AI + Hub Auto-Start)"
    $sc.WindowStyle = $WindowStyle
    $sc.Save()
    Write-Host "[OK] Created shortcut: $DestLnk -> $Pythonw $($sc.Arguments)"
}

# Always generate branded shortcut in workspace root
New-MomoShortcut (Join-Path $Root "OrcaTalk.lnk")

if ($InstallDesktop) {
    $desktop = [Environment]::GetFolderPath("Desktop")
    if ($desktop) {
        New-MomoShortcut (Join-Path $desktop "OrcaTalk.lnk")
    }
}

if ($InstallStartMenu) {
    $programs = [Environment]::GetFolderPath("Programs")
    if ($programs) {
        New-MomoShortcut (Join-Path $programs "OrcaTalk.lnk")
    }
}

if ($InstallStartup) {
    $startup = [Environment]::GetFolderPath("Startup")
    if ($startup) {
        New-MomoShortcut (Join-Path $startup "OrcaTalk.lnk") -ExtraArgs "--background" -WindowStyle 7
    }
}
