param(
    [string] $Target,
    [ValidateRange(1, 65535)]
    [int] $TunnelPort = 18000,
    [ValidateRange(0, 65535)]
    [int] $DifyTunnelPort = 0,
    [string] $DifyUpstream = '192.168.2.137:80'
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
if ($DifyTunnelPort -gt 0) {
    if ($DifyTunnelPort -eq 8010 -or $DifyTunnelPort -eq $TunnelPort) {
        throw 'Choose a Dify tunnel port distinct from 8010 and the gateway tunnel port.'
    }
    if ($DifyUpstream -notmatch '^(?:[a-zA-Z0-9._-]+|\[[a-fA-F0-9:]+\]):([1-9][0-9]{0,4})$' -or
        [int]$Matches[1] -gt 65535) {
        throw 'Supply -DifyUpstream as host:port with a valid TCP port.'
    }
}

$ssh = Join-Path $env:SystemRoot 'System32\OpenSSH\ssh.exe'
if (-not (Test-Path -LiteralPath $ssh)) { throw 'Install the Windows OpenSSH Client first.' }
$forwards = @('-R', "127.0.0.1:${TunnelPort}:127.0.0.1:8000")
Write-Host "Reverse SSH tunnel: CVM loopback port $TunnelPort -> local gateway port 8000. Ctrl+C to stop."
if ($DifyTunnelPort -gt 0) {
    $forwards += @('-R', "127.0.0.1:${DifyTunnelPort}:${DifyUpstream}")
    Write-Host "Dify reverse SSH tunnel: CVM loopback port $DifyTunnelPort -> $DifyUpstream."
}
while ($true) {
    Write-Host "[$(Get-Date -Format T)] Connecting. SSH stays silent while connected."
    & $ssh -N -T -o ServerAliveInterval=30 -o ServerAliveCountMax=3 `
        -o ExitOnForwardFailure=yes @forwards $Target
    Write-Warning "[$(Get-Date -Format T)] SSH exited ($LASTEXITCODE). Reconnecting in 5 seconds."
    Start-Sleep -Seconds 5
}
