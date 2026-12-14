param(
    [ValidateSet("antigravity-global", "antigravity-workspace", "gemini-cli", "in-place")]
    [string]$Target = "antigravity-global",
    [string]$Workspace = "",
    [switch]$EnableFleetMonitor,
    [switch]$Yes
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$SetupPy = Join-Path $RepoRoot "scripts\setup.py"

$PyCandidates = @("python", "python3", "py")
$PyExe = $null
foreach ($c in $PyCandidates) {
    $cmd = Get-Command $c -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source -notmatch "WindowsApps\\python") {
        $PyExe = $cmd.Source
        break
    }
}
if (-not $PyExe) {
    $dshPy = Join-Path $env:USERPROFILE ".dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"
    if (Test-Path $dshPy) { $PyExe = $dshPy }
}
if (-not $PyExe) {
    throw "Python 3.10+ not found. Please install Python or ensure it is on PATH."
}

$argsList = @($SetupPy, "--target", $Target)
if ($Workspace) { $argsList += @("--workspace", $Workspace) }
if ($EnableFleetMonitor) { $argsList += "--enable-fleet-monitor" }
if ($Yes) { $argsList += "--yes" }

& $PyExe @argsList
exit $LASTEXITCODE
