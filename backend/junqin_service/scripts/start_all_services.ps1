param(
    [ValidateSet('start', 'stop', 'restart', 'status', 'logs')]
    [string] $Action = 'start',
    [string[]] $Services = @(),
    [switch] $Mock,
    [switch] $NoMock,
    [switch] $NoQuickLogin,
    [switch] $WithSchedulers,
    [switch] $WithJunjieWeb,
    [switch] $NoCvm,
    [switch] $NoDifyTunnel,
    [switch] $WithTunnel,
    [switch] $WithDifyTunnel,
    [switch] $Foreground,
    [string] $Database = '',
    [string] $GatewayHost = '',
    [string] $Config = '',
    [string] $CvmTarget = '',
    [ValidateRange(1, 65535)]
    [int] $TunnelPort = 18000,
    [ValidateRange(0, 65535)]
    [int] $DifyTunnelPort = 18080,
    [string] $DifyUpstream = '',
    [ValidateRange(5, 300)]
    [int] $Timeout = 35,
    [ValidateRange(1, 500)]
    [int] $Tail = 40
)

$ErrorActionPreference = 'Stop'

$scriptDir = $PSScriptRoot
$devStack = Join-Path $scriptDir 'dev_stack.py'
if (-not (Test-Path -LiteralPath $devStack)) {
    throw "Missing dev_stack.py at $devStack"
}

$venvPython = Join-Path $scriptDir '..\.venv\Scripts\python.exe'
if (Test-Path -LiteralPath $venvPython) {
    $pythonExe = (Resolve-Path -LiteralPath $venvPython).Path
} else {
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if (-not $cmd) {
        throw 'Python not found. Create backend\junqin_service\.venv or add python to PATH.'
    }
    $pythonExe = $cmd.Source
}

$cliArgs = @($devStack, $Action)

if ($Services.Count -gt 0) {
    $cliArgs += '--services'
    $cliArgs += $Services
}

if ($Action -in @('start', 'restart', 'status')) {
    if ($Mock -and $NoMock) { throw 'Use either -Mock or -NoMock, not both.' }
    if ($Mock) { $cliArgs += '--mock' }
    if ($NoMock) { $cliArgs += '--no-mock' }
    if ($NoQuickLogin) { $cliArgs += '--no-quick-login' }
    if ($WithSchedulers) { $cliArgs += '--with-schedulers' }
    if ($WithJunjieWeb) { $cliArgs += '--with-junjie-web' }
    if ($NoCvm) { $cliArgs += '--no-cvm' }
    if ($NoDifyTunnel) { $cliArgs += '--no-dify-tunnel' }
    if ($Database) { $cliArgs += @('--database', $Database) }
    if ($GatewayHost) { $cliArgs += @('--gateway-host', $GatewayHost) }
    if ($Config) { $cliArgs += @('--config', $Config) }
    if ($CvmTarget) { $cliArgs += @('--cvm-target', $CvmTarget) }
    if ($TunnelPort -ne 18000) { $cliArgs += @('--tunnel-port', "$TunnelPort") }
    if ($DifyTunnelPort -ne 18080) { $cliArgs += @('--dify-tunnel-port', "$DifyTunnelPort") }
    if ($DifyUpstream) { $cliArgs += @('--dify-upstream', $DifyUpstream) }
}

if ($Action -in @('start', 'restart')) {
    $cliArgs += @('--timeout', "$Timeout")
    if ($WithTunnel) { $cliArgs += '--with-tunnel' }
    if ($WithDifyTunnel) { $cliArgs += '--with-dify-tunnel' }
    if ($Foreground) { $cliArgs += '--foreground' }
}

if ($Action -eq 'logs') {
    $cliArgs += @('--tail', "$Tail")
}

& $pythonExe @cliArgs
exit $LASTEXITCODE
