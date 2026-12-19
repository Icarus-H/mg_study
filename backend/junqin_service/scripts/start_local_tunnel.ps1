param(
    [string] $Target,
    [ValidateRange(1, 65535)]
    [int] $TunnelPort = 18000
)

$ErrorActionPreference = 'Stop'
if (-not $Target) {
    $envFile = Join-Path $PSScriptRoot '..\..\..\.env'
    if (Test-Path -LiteralPath $envFile) {
        foreach ($line in Get-Content -LiteralPath $envFile -Encoding UTF8) {
            if ($line -match '^\s*(?:export\s+)?CVM_SSH_TARGET\s*=\s*([^#]+)') {
                $Target = $Matches[1].Trim().Trim('"', "'")
            }
        }
    }
}
if (-not $Target -or $Target -match '^-|\s') {
    throw 'Set CVM_SSH_TARGET in the repository .env or supply -Target user@host.'
}
if ($TunnelPort -eq 8010) { throw 'Port 8010 is reserved.' }

$ssh = Join-Path $env:SystemRoot 'System32\OpenSSH\ssh.exe'
if (-not (Test-Path -LiteralPath $ssh)) { throw 'Install the Windows OpenSSH Client first.' }
$forward = "127.0.0.1:${TunnelPort}:127.0.0.1:8000"
Write-Host "Reverse SSH tunnel: CVM loopback port $TunnelPort -> local gateway port 8000. Ctrl+C to stop."
while ($true) {
    Write-Host "[$(Get-Date -Format T)] Connecting. SSH stays silent while connected."
    & $ssh -N -T -o ServerAliveInterval=30 -o ServerAliveCountMax=3 `
        -o ExitOnForwardFailure=yes -R $forward $Target
    Write-Warning "[$(Get-Date -Format T)] SSH exited ($LASTEXITCODE). Reconnecting in 5 seconds."
    Start-Sleep -Seconds 5
}
