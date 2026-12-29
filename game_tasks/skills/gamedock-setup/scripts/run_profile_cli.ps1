<#
.SYNOPSIS
Locate the GameDock bundled profile_cli.py and run it with the bundled Python.

.DESCRIPTION
This helper only locates files and forwards arguments. It does not modify files,
start games or UI, or request elevation. Exit code is profile_cli.py's exit code.

.PARAMETER RuntimeRoot
Optional installation directory (runtime\python.exe), extracted bundle
(python.exe), or parent of multiple bundles. Defaults to GAMEDOCK_RUNTIME_ROOT
or %LOCALAPPDATA%\GameDock\runtime.

.PARAMETER AppRoot
Optional GameDock app\game_tasks directory containing profile_cli.py.
For this layout, only Python from the same bundle is used.

.PARAMETER Root
Optional GameDock run directory, forwarded as --root before the CLI arguments.

.EXAMPLE
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\run_profile_cli.ps1 -Root "C:\Temp\run" validate "C:\Temp\profiles.json"

.EXAMPLE
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\run_profile_cli.ps1 -RuntimeRoot "C:\Apps\GameDock" --help

.EXAMPLE
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\run_profile_cli.ps1 -AppRoot "C:\Temp\runtime\digest\app\game_tasks" --help
#>
[CmdletBinding(PositionalBinding = $false)]
param(
    [string]$RuntimeRoot,
    [string]$AppRoot,
    [string]$Root,
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$CliArgs
)

$ErrorActionPreference = 'Stop'

function Quote-ProcessArgument {
    param([AllowNull()][string]$Value)
    if ($null -eq $Value -or $Value.Length -eq 0) {
        return '""'
    }
    if ($Value -notmatch '[\s"]') {
        return $Value
    }
    $builder = New-Object System.Text.StringBuilder
    [void]$builder.Append('"')
    $backslashes = 0
    foreach ($character in $Value.ToCharArray()) {
        if ($character -eq '\') {
            $backslashes++
            continue
        }
        if ($character -eq '"') {
            [void]$builder.Append([char]'\', ($backslashes * 2) + 1)
            [void]$builder.Append('"')
            $backslashes = 0
            continue
        }
        if ($backslashes -gt 0) {
            [void]$builder.Append([char]'\', $backslashes)
            $backslashes = 0
        }
        [void]$builder.Append($character)
    }
    if ($backslashes -gt 0) {
        [void]$builder.Append([char]'\', $backslashes * 2)
    }
    [void]$builder.Append('"')
    return $builder.ToString()
}

function Repair-SplitRootArgument {
    param([string[]]$Arguments)
    $result = @()
    for ($index = 0; $index -lt $Arguments.Count; $index++) {
        $current = [string]$Arguments[$index]
        if ($PSVersionTable.PSVersion.Major -ge 6 -and
            $index + 1 -lt $Arguments.Count -and
            $current -match '^--root=([A-Za-z])$' -and
            [string]$Arguments[$index + 1] -match '^[\\/]') {
            $result += $current + ':' + [string]$Arguments[$index + 1]
            $index++
            continue
        }
        $result += $current
    }
    return $result
}

function Get-ForwardedCliArguments {
    param([string[]]$CliArgs)
    $raw = @([Environment]::GetCommandLineArgs())
    $fileIndex = -1
    for ($index = 1; $index -lt $raw.Count; $index++) {
        $value = [string]$raw[$index]
        if ($value -ieq '-File' -or $value -ieq '/File' -or $value -ieq '-f') {
            $fileIndex = $index
            break
        }
        if ($value -ieq '-Command' -or $value -ieq '-c' -or
            $value -ieq '-EncodedCommand' -or $value -ieq '-e') {
            break
        }
    }
    if ($fileIndex -lt 0 -or $fileIndex + 1 -ge $raw.Count) {
        return $CliArgs
    }
    $scriptPath = [string]$raw[$fileIndex + 1]
    if (-not [string]::IsNullOrEmpty($scriptPath)) {
        try {
            if ([IO.Path]::GetFullPath($scriptPath) -ine $PSCommandPath) {
                return $CliArgs
            }
        } catch {
            return $CliArgs
        }
    }
    $result = @()
    $index = $fileIndex + 2
    while ($index -lt $raw.Count) {
        $item = [string]$raw[$index]
        $lower = $item.ToLowerInvariant()
        if ($lower -match '^-{1,2}(runtimeroot|approot|root)$') {
            $index += 2
            continue
        }
        if ($lower -match '^-{1,2}(runtimeroot|approot|root):') {
            $index++
            continue
        }
        $result += $item
        $index++
    }
    return $result
}

function Get-FullPath {
    param([string]$Path)
    try {
        $resolved = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Path)
        $full = [IO.Path]::GetFullPath($resolved)
        if ($full.Length -gt 3) {
            return $full.TrimEnd([char[]]@('\', '/'))
        }
        return $full
    } catch {
        return $null
    }
}

function Get-RuntimeKey {
    param([string]$Directory)
    $leaf = Split-Path -Leaf $Directory
    $parent = Split-Path -Leaf (Split-Path -Parent $Directory)
    if ($parent -ieq 'runtime') {
        return $leaf
    }
    return $parent + '\' + $leaf
}

function Get-BundledPython {
    param([string]$Directory)
    foreach ($relativePath in @('runtime\python.exe', 'python.exe')) {
        $python = Join-Path $Directory $relativePath
        if (Test-Path -LiteralPath $python -PathType Leaf) {
            return $python
        }
    }
    return $null
}

function Get-LatestRuntime {
    param(
        [string]$Directory,
        [switch]$RequireCli
    )
    $app = Join-Path $Directory 'app\game_tasks\profile_cli.py'
    if ($RequireCli -and -not (Test-Path -LiteralPath $app -PathType Leaf)) {
        return $null
    }
    $python = Get-BundledPython -Directory $Directory
    if ($null -eq $python) {
        return $null
    }
    $rootItem = Get-Item -LiteralPath $Directory
    $pythonItem = Get-Item -LiteralPath $python
    $pythonTime = $pythonItem.LastWriteTimeUtc.Ticks
    $fileTime = $pythonTime
    if (Test-Path -LiteralPath $app -PathType Leaf) {
        $appTime = (Get-Item -LiteralPath $app).LastWriteTimeUtc.Ticks
        if ($appTime -gt $fileTime) {
            $fileTime = $appTime
        }
    }
    $rootTime = $rootItem.LastWriteTimeUtc.Ticks
    if ($rootTime -gt $fileTime) {
        $fileTime = $rootTime
    }
    return [pscustomobject]@{
        Directory = $Directory
        Python = $python
        App = if (Test-Path -LiteralPath $app -PathType Leaf) { $app } else { $null }
        Key = Get-RuntimeKey -Directory $Directory
        Time = $fileTime
    }
}

function Select-RuntimeDirectory {
    param(
        [string]$Directory,
        [switch]$RequireCli
    )
    if (-not (Test-Path -LiteralPath $Directory -PathType Container)) {
        return $null
    }
    $direct = Get-LatestRuntime -Directory $Directory -RequireCli:$RequireCli
    if ($null -ne $direct) {
        return $direct
    }
    $candidates = @()
    foreach ($child in @(Get-ChildItem -LiteralPath $Directory -Directory)) {
        $candidate = Get-LatestRuntime -Directory $child.FullName -RequireCli:$RequireCli
        if ($null -ne $candidate) {
            $candidates += $candidate
        }
    }
    if ($candidates.Count -eq 0) {
        return $null
    }
    $sorted = @($candidates | Sort-Object -Property @{ Expression = { $_.Time }; Descending = $true }, @{ Expression = { $_.Key }; Descending = $false }, @{ Expression = { $_.Directory }; Descending = $false })
    return $sorted[0]
}

function Find-AncestorPython {
    param(
        [string]$Directory
    )
    $current = $Directory
    for ($depth = 0; $depth -lt 8; $depth++) {
        $parent = Split-Path -Parent $current
        if ([string]::IsNullOrEmpty($parent) -or $parent -eq $current) {
            break
        }
        $python = Join-Path $parent 'python.exe'
        if (Test-Path -LiteralPath $python -PathType Leaf) {
            return $python
        }
        $current = $parent
    }
    return $null
}

$requestedRoot = $RuntimeRoot
if ([string]::IsNullOrWhiteSpace($requestedRoot)) {
    $requestedRoot = $env:GAMEDOCK_RUNTIME_ROOT
}
if ([string]::IsNullOrWhiteSpace($requestedRoot)) {
    $localAppData = $env:LOCALAPPDATA
    if ([string]::IsNullOrWhiteSpace($localAppData)) {
        $localAppData = [Environment]::GetFolderPath('LocalApplicationData')
    }
    if ([string]::IsNullOrWhiteSpace($localAppData)) {
        [Console]::Error.WriteLine('错误：无法确定 LOCALAPPDATA，找不到 GameDock runtime。请用 -RuntimeRoot 或 -AppRoot 指定目录。')
        exit 1
    }
    $requestedRoot = Join-Path $localAppData 'GameDock\runtime'
}
$requestedRoot = Get-FullPath -Path $requestedRoot
if ([string]::IsNullOrWhiteSpace($requestedRoot)) {
    [Console]::Error.WriteLine('错误：-RuntimeRoot、GAMEDOCK_RUNTIME_ROOT 或默认 LOCALAPPDATA 指向的 GameDock runtime 路径无效。请检查路径或盘符后重试。')
    exit 1
}

$selected = $null
if (-not [string]::IsNullOrWhiteSpace($AppRoot)) {
    $fullAppRoot = Get-FullPath -Path $AppRoot
    if ([string]::IsNullOrWhiteSpace($fullAppRoot)) {
        [Console]::Error.WriteLine('错误：-AppRoot 指向的路径无效。请检查路径或盘符后重试。')
        exit 1
    }
    $cli = Join-Path $fullAppRoot 'profile_cli.py'
    if (-not (Test-Path -LiteralPath $cli -PathType Leaf)) {
        [Console]::Error.WriteLine("错误：-AppRoot 目录中找不到 profile_cli.py：$fullAppRoot")
        exit 1
    }
    $appDirectory = Split-Path -Parent $fullAppRoot
    $isBundleApp = (Split-Path -Leaf $fullAppRoot) -ieq 'game_tasks' -and
        (Split-Path -Leaf $appDirectory) -ieq 'app'
    if ($isBundleApp) {
        $python = Get-BundledPython -Directory (Split-Path -Parent $appDirectory)
    } else {
        $python = Find-AncestorPython -Directory $fullAppRoot
    }
    if (-not $isBundleApp -and [string]::IsNullOrWhiteSpace($python)) {
        $runtime = Select-RuntimeDirectory -Directory $requestedRoot -RequireCli
        if ($null -eq $runtime) {
            $runtime = Select-RuntimeDirectory -Directory $requestedRoot
        }
        if ($null -ne $runtime) {
            $python = $runtime.Python
        }
    }
    if ([string]::IsNullOrWhiteSpace($python)) {
        [Console]::Error.WriteLine("错误：-AppRoot 中找到了 profile_cli.py，但找不到配套的包内 runtime\python.exe 或 python.exe。请检查安装包是否完整。")
        exit 1
    }
    $selected = [pscustomobject]@{
        Python = $python
        App = $cli
    }
} else {
    $selected = Select-RuntimeDirectory -Directory $requestedRoot -RequireCli
}

if ($null -eq $selected) {
    [Console]::Error.WriteLine("错误：未在 $requestedRoot 找到同时包含 app\game_tasks\profile_cli.py 和 runtime\python.exe 或 python.exe 的 GameDock 包。请用 -RuntimeRoot 指定安装目录或单文件版的解包目录。")
    exit 1
}

$cliArgsList = @()
if ($null -ne $CliArgs) {
    $cliArgsList = @($CliArgs)
}
$rawCliArgs = @(Get-ForwardedCliArguments -CliArgs $cliArgsList)
$hasRawRoot = $false
foreach ($item in $rawCliArgs) {
    if ([string]$item -match '^--root=') {
        $hasRawRoot = $true
        break
    }
}
$rawMatches = ($rawCliArgs.Count -eq $cliArgsList.Count)
if ($rawMatches) {
    for ($index = 0; $index -lt $rawCliArgs.Count; $index++) {
        if ([string]$rawCliArgs[$index] -cne [string]$cliArgsList[$index]) {
            $rawMatches = $false
            break
        }
    }
}
if ($PSVersionTable.PSVersion.Major -ge 6) {
    if ($hasRawRoot -and -not $rawMatches) {
        $cliArgsList = @($rawCliArgs)
    }
    $cliArgsList = @(Repair-SplitRootArgument -Arguments $cliArgsList)
}
if (-not [string]::IsNullOrWhiteSpace($Root)) {
    $cliArgsList = @('--root', $Root) + $cliArgsList
}

$processArgs = @('-B', [string]$selected.App) + @($cliArgsList)
$quotedArgs = @()
foreach ($item in $processArgs) {
    $quotedArgs += Quote-ProcessArgument ([string]$item)
}
$startInfo = New-Object System.Diagnostics.ProcessStartInfo
$startInfo.FileName = [string]$selected.Python
$startInfo.Arguments = $quotedArgs -join ' '
$startInfo.UseShellExecute = $false
$process = [System.Diagnostics.Process]::Start($startInfo)
$process.WaitForExit()
exit $process.ExitCode
