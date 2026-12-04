# Run in an ordinary Windows PowerShell session. All network writes below are simulated.
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'Host.ps1')
function Assert-True([bool]$condition,[string]$message) { if (!$condition) { throw $message } }
$cfg = [pscustomobject]@{wifiInterface='Test WLAN';tunInterface='Test TUN';tunDns='198.18.0.2';wifiDns=@('192.0.2.11','192.0.2.12');wifiDoh='https://dns.example/dns-query';programs=@([pscustomobject]@{kind='file';path='C:\Apps\Sample\browser.exe'})}
Check-Config $cfg
$nic = [pscustomobject]@{Id='test-adapter'}
$nic | Add-Member ScriptMethod GetIPProperties {
    $ip = [pscustomobject]@{}
    $ip | Add-Member ScriptMethod GetIPv4Properties { [pscustomobject]@{Index=9} }
    $ip
}
$script:servers = @('192.0.2.1')
$script:sets = 0
$script:reset = $false
$script:dohChanges = @()
$script:removed = @()
function Get-Wifi($cfg) { $nic }
function Get-DnsClientServerAddress { param($InterfaceIndex,$AddressFamily); [pscustomobject]@{ServerAddresses=@($script:servers)} }
function Set-DnsClientServerAddress {
    param([Parameter(ValueFromPipeline)]$InputObject,[string[]]$ServerAddresses,[switch]$ResetServerAddresses)
    process { $script:sets++; $script:servers=@($ServerAddresses); $script:reset=[bool]$ResetServerAddresses }
}
function Clear-DnsClientCache {}
function Get-ScheduledTask { param($TaskName,$ErrorAction); $null }
function Get-DnsClientDohServerAddress {
    param($ServerAddress,$ErrorAction)
    if($ServerAddress -eq '192.0.2.12'){return [pscustomobject]@{DohTemplate='https://independent.example/dns-query';AutoUpgrade=$true;AllowFallbackToUdp=$false}}
    [pscustomobject]@{DohTemplate=$cfg.wifiDoh;AutoUpgrade=$true;AllowFallbackToUdp=$false}
}
function Set-Doh($ip,$template,$auto,$fallback) { $script:dohChanges+=$ip }
function Remove-DnsClientDohServerAddress { param($ServerAddress,$Confirm); $script:dohChanges+=$ServerAddress }
function Get-NetFirewallRule { param($PolicyStore,$Group,$ErrorAction); [pscustomobject]@{Group=$Group} }
function Remove-NetFirewallRule { param([Parameter(ValueFromPipeline)]$InputObject); process { $script:removed+=$InputObject.Group } }

Sync-Dns $cfg 'protected' 'test-adapter'
Assert-True (($script:servers -join ',') -eq '198.18.0.2') 'Protected DNS not selected'
Sync-Dns $cfg 'protected' 'test-adapter'
Assert-True ($script:sets -eq 1) 'Repeated protected mode rewrote DNS'
Sync-Dns $cfg 'wifi' 'test-adapter'
Assert-True (($script:servers -join ',') -eq ($cfg.wifiDns -join ',')) 'Wi-Fi DNS not restored'
$caught = $false
try { Sync-Dns $cfg 'protected' 'different-adapter' } catch { $caught = $true }
Assert-True ($caught -and $script:sets -eq 2) 'Different physical adapter was modified'
$state = [pscustomobject]@{group='only-test-group';interfaceId='test-adapter';static=$false;servers=@('192.0.2.1');doh=@(
    [pscustomobject]@{ip='192.0.2.11';present=$false},
    [pscustomobject]@{ip='192.0.2.12';present=$false})}
Restore-Host $cfg $state
Assert-True $script:reset 'DHCP restoration missing'
Assert-True (($script:dohChanges -join ',') -eq '192.0.2.11') 'An independently edited DoH template was changed'
Assert-True (($script:removed -join ',') -eq 'only-test-group') 'Unexpected firewall group cleanup'
$state.static=$true
$script:servers=@($cfg.tunDns)
Restore-Host $cfg $state
Assert-True ((!$script:reset) -and ($script:servers -join ',') -eq '192.0.2.1') 'Static DNS not restored'
$script:servers=@('192.0.2.99')
Restore-Host $cfg $state
Assert-True (($script:servers -join ',') -eq '192.0.2.99') 'Independently edited WLAN DNS was overwritten'
# Only the lock contention test touches files, in its own empty temporary directory.
$installRoot = Join-Path ([IO.Path]::GetTempPath()) ('SelectiveTun-Test-'+[guid]::NewGuid().ToString('N'))
[void][IO.Directory]::CreateDirectory($installRoot)
$stateFile = Join-Path $installRoot 'state.json'
$control = Join-Path $installRoot 'control.lock'
$marker = Join-Path $installRoot 'restoring'
try {
    [IO.File]::WriteAllText($stateFile,'{"group":"test"}')
    [IO.File]::WriteAllText($control,'')
    $held = Enter-HostLock 'test'
    try {
        $caught = $false
        try { $other = Enter-HostLock 'test' -WaitMillis 120; $other.Dispose() } catch { $caught = $true }
        Assert-True $caught 'Concurrent writers acquired the same lock'
    } finally { $held.Dispose() }
    [IO.File]::WriteAllText($marker,'')
    $caught = $false
    try { $other = Enter-HostLock 'test'; $other.Dispose() } catch { $caught = $true }
    Assert-True $caught 'Synchronization ran during rollback'
    $held = Enter-HostLock 'test' -ForRestore
    $held.Dispose()
    $caught = $false
    try { $other = Enter-HostLock 'previous' -ForRestore; $other.Dispose() } catch { $caught = $true }
    Assert-True $caught 'Stale settings acquired the new installation lock'
} finally {
    foreach ($f in $marker,$control,$stateFile) { [IO.File]::Delete($f) }
    [IO.Directory]::Delete($installRoot)
}
Write-Output 'Passed DNS transitions, idempotence, interface identity, scoped rollback, and concurrent writer tests.'
