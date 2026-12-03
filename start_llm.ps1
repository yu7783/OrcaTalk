param(
    [string]$ModelPath = "",
    [int]$Port = 8080,
    [int]$ContextSize = 0,
    [int]$GpuLayers = -1,
    [int]$Threads = 0,
    [int]$BatchThreads = 16,
    [int]$BatchSize = 0,
    [int]$UBatchSize = 0,
    [string]$CacheTypeK = "",
    [string]$CacheTypeV = ""
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path

if ([string]::IsNullOrWhiteSpace($ModelPath)) {
    # Prefer models inside models\ directory first, falling back to $Root
    $modelsDir = Join-Path $Root "models"
    $gguf = $null
    if (Test-Path $modelsDir) {
        $inModels = Get-ChildItem -Path $modelsDir -Filter "*.gguf" -File -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -notmatch 'mmproj' }
        $preferred = $inModels | Where-Object { $_.Name -match 'G4-MeroMero-26B-A4B' } | Select-Object -First 1
        if ($null -eq $preferred) {
            $preferred = $inModels | Where-Object { $_.Name -match 'HauhauCS.*Gemma4-26B-A4B' } | Select-Object -First 1
        }
        if ($null -eq $preferred) {
            $preferred = $inModels | Where-Object { $_.Name -match 'gemma-4-26B-A4B-it' } | Select-Object -First 1
        }
        if ($null -eq $preferred) {
            $preferred = $inModels | Where-Object { $_.Name -match 'shisa-v2\.1-qwen3-8B' } | Select-Object -First 1
        }
        if ($null -eq $preferred) {
            $preferred = $inModels | Where-Object { $_.Name -match 'Qwen3-4B-Instruct-2507' } | Select-Object -First 1
        }
        if ($null -ne $preferred) {
            $gguf = $preferred
        } else {
            $gguf = $inModels | Sort-Object LastWriteTime -Descending | Select-Object -First 1
        }
    }
    if ($null -eq $gguf) {
        $gguf = Get-ChildItem -Path $Root -Filter "*.gguf" -File -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -notmatch 'mmproj' } |
            Sort-Object Length -Descending |
            Select-Object -First 1
    }
    if ($null -eq $gguf) {
        Write-Host ""
        Write-Host "[ERROR] models\ またはプロジェクト直下に .gguf ファイルが見つかりません。" -ForegroundColor Red
        Write-Host "対応モデルの .gguf を models\ に配置するか、start_llm.bat へドラッグ＆ドロップしてください。"
        exit 1
    }
    $ModelPath = $gguf.FullName
}

$llamaBin = $env:LLAMA_SERVER_BIN
if ([string]::IsNullOrWhiteSpace($llamaBin)) {
    $bundled = Join-Path $Root "tools\llama-cpp\llama-server.exe"
    if (Test-Path $bundled) {
        $llamaBin = $bundled
    } else {
        $cmd = Get-Command llama-server -ErrorAction SilentlyContinue
        if ($null -ne $cmd) {
            $llamaBin = $cmd.Source
        }
    }
}

if ([string]::IsNullOrWhiteSpace($llamaBin) -or -not (Test-Path $llamaBin)) {
    Write-Host ""
    Write-Host "[ERROR] llama-server.exe が見つかりません。" -ForegroundColor Red
    Write-Host "tools\llama-cpp\llama-server.exe に配置するか、PATH / 環境変数 LLAMA_SERVER_BIN に指定してください。"
    exit 1
}

# Auto-select hardware profile based on model size & architecture (GTX 1660 SUPER 6GB + Ryzen 7 5700X + Optane)
$fileBytes = (Get-Item $ModelPath).Length
$fileGB = [math]::Round($fileBytes / 1GB, 2)
$isMoe = ($ModelPath -match 'A\d+B|MoE')
$isSmallGpuFit = ($fileBytes -le 3.4GB)
$isMidGpuFit = ($fileBytes -gt 3.4GB -and $fileBytes -le 4.15GB)
$isFullGpuFit = ($isSmallGpuFit -or $isMidGpuFit)

if ($ContextSize -le 0) {
    $ContextSize = if ($isMidGpuFit) { 4096 } else { 8192 }
}
if ($Threads -le 0) {
    $Threads = 8
}
if ($BatchSize -le 0) {
    $BatchSize = if ($isSmallGpuFit) { 1024 } else { 512 }
}
if ($UBatchSize -le 0) {
    $UBatchSize = if ($isSmallGpuFit) { 512 } else { 256 }
}
if ([string]::IsNullOrWhiteSpace($CacheTypeK)) {
    $CacheTypeK = if ($isMidGpuFit) { "q4_0" } else { "q8_0" }
}
if ([string]::IsNullOrWhiteSpace($CacheTypeV)) {
    $CacheTypeV = if ($isMidGpuFit) { "q4_0" } else { "q8_0" }
}

$placementArgs = @()
if ($GpuLayers -ge 0) {
    $placementArgs = @("-ngl", "$GpuLayers", "-fit", "off")
} elseif ($isFullGpuFit) {
    $placementArgs = @("-ngl", "99", "-fit", "off")
} else {
    # Let llama.cpp auto-fit Attention/KV + maximum layers/experts in 6GB VRAM while keeping overflow MoE experts on Ryzen 7 + Optane
    $placementArgs = @("-fit", "on", "-fitt", "512", "-fitc", "$ContextSize")
}

$profileLabel = if ($isSmallGpuFit) {
    "6GB VRAM 完全GPUオフロード (軽量高速)"
} elseif ($isMidGpuFit) {
    "6GB VRAM 完全GPUオフロード (8B Q4-KV省VRAM)"
} elseif ($isMoe) {
    "26B+ MoE ハイブリッド (Attention/KV GPU + Expert CPU/Optane)"
} else {
    "大型ハイブリッド自動フィット (6GB VRAM + CPU/Optane)"
}

Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  llama-server 起動 ($profileLabel)" -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  Binary:  $llamaBin"
Write-Host "  Model:   $ModelPath (${fileGB} GB)"
Write-Host "  Server:  http://127.0.0.1:$Port/v1"
Write-Host "  Tuning:  -c $ContextSize $($placementArgs -join ' ') -t $Threads -tb $BatchThreads -b $BatchSize -ub $UBatchSize -fa on -ctk $CacheTypeK -ctv $CacheTypeV"
Write-Host "============================================================" -ForegroundColor Cyan

& $llamaBin `
    -m $ModelPath `
    --host 127.0.0.1 `
    --port $Port `
    -c $ContextSize `
    @placementArgs `
    -t $Threads `
    -tb $BatchThreads `
    -b $BatchSize `
    -ub $UBatchSize `
    -fa on `
    -ctk $CacheTypeK `
    -ctv $CacheTypeV `
    -np 1 `
    -sps 0.1 `
    --cache-reuse 256 `
    --jinja
