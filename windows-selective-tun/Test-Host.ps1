# Run in an ordinary Windows PowerShell session. All system writes below are simulated.
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'Host.ps1')
function Assert-True([bool]$condition,[string]$message) { if (!$condition) { throw $message } }

$script:programFilesRoot = Join-Path ([IO.Path]::GetTempPath()) ('SelectiveTun-TestRoot-'+[guid]::NewGuid().ToString('N'))
[void][IO.Directory]::CreateDirectory($script:programFilesRoot)
$installRoot = Join-Path $script:programFilesRoot 'SelectiveTunHost'
$installed = Join-Path $installRoot 'Host.ps1'
$stateFile = Join-Path $installRoot 'state.json'

$nicId = '11111111-2222-3333-4444-555555555555'
$nic = [pscustomobject]@{Id=$nicId}
$nic | Add-Member ScriptMethod GetIPProperties {
    $ip = [pscustomobject]@{}
    $ip | Add-Member ScriptMethod GetIPv4Properties { [pscustomobject]@{Index=9} }
    $ip
}

$cfg = [pscustomobject]@{
    schemaVersion = 1
    wifiInterface = 'Test WLAN'
    tunInterface = 'Test TUN'
    tunDns = '198.18.0.2'
    wifiDns = @('192.0.2.11','192.0.2.12')
    wifiDoh = 'https://dns.example/dns-query'
    programs = @([pscustomobject]@{kind='file';path='C:\Apps\Sample\browser.exe'})
}
Check-Config $cfg

function Reset-Mocks {
    $script:tasks = @{}
    $script:rules = @{}
    $script:madeRules = @()
    $script:removedRules = @()
    $script:stoppedTasks = @()
    $script:unregistered = @()
    $script:dohChanges = @()
    $script:warnings = @()
    $script:wifiPresent = $true
    $script:tunMode = 'wifi'
    $script:programPaths = @('C:\Apps\Sample\browser.exe')
    $script:nicNameServer = $null
    $script:failOn = $null
    $script:FakeNow = $null
    $script:cacheCleared = 0
    $script:servers = @('192.0.2.1')
    $script:sets = 0
    $script:reset = $false
    $script:ipv6Mode = 'throw'
    $script:ipv6Servers = @()
    $script:noDoh = @()
    $script:ipv6DohAuto = @()
}

function Write-Warning { param($Message) $script:warnings += [string]$Message }
function Assert-Warning([string]$pattern) {
    $found = @($script:warnings | Where-Object { $_ -match $pattern })
    if (!$found.Count) { throw "Expected warning matching '$pattern', got: $($script:warnings -join ' | ')" }
}
function Remove-TestInstallRoot {
    if (Test-Path -LiteralPath $installRoot) { Remove-Item -LiteralPath $installRoot -Recurse -Force }
}
function Remove-TestArchives {
    Get-ChildItem -LiteralPath $script:programFilesRoot -Directory -Filter 'SelectiveTunHost-restored-*' -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force
}
function Start-Sleep { param([int]$Milliseconds=0,[int]$Seconds=0)
    $total = $Milliseconds + 1000*$Seconds
    if ($null -ne $script:FakeNow) { $script:FakeNow = $script:FakeNow.AddMilliseconds($total) }
    else { Microsoft.PowerShell.Utility\Start-Sleep -Milliseconds $total }
}

function Get-Wifi($c) { if (!$script:wifiPresent) { throw 'Set wifiInterface to the exact Windows Wi-Fi adapter alias.' }; $nic }
function Get-ScheduledTask { param($TaskName,$ErrorAction)
    if ($TaskName -and $script:tasks.ContainsKey($TaskName)) { return $script:tasks[$TaskName] }
    if (!$TaskName) { return @($script:tasks.Values) }
    $null
}
function New-ScheduledTaskAction { param($Execute,$Argument) [pscustomobject]@{Execute=$Execute;Arguments=$Argument} }
function New-ScheduledTaskPrincipal { param($UserId,$LogonType,$RunLevel) [pscustomobject]@{} }
function New-ScheduledTaskSettingsSet {
    [CmdletBinding()]
    param([switch]$AllowStartIfOnBatteries,[switch]$DontStopIfGoingOnBatteries,
          [switch]$StartWhenAvailable,[timespan]$ExecutionTimeLimit,[int]$RestartCount,
          [timespan]$RestartInterval,[string]$MultipleInstances)
    [pscustomobject]@{}
}
function New-ScheduledTaskTrigger { param([switch]$AtStartup) [pscustomobject]@{} }
function Register-ScheduledTask { param($TaskName,$Action,$Trigger,$Principal,$Settings)
    if ($script:failOn -eq 'register') { throw 'simulated register failure' }
    $script:tasks[$TaskName] = [pscustomobject]@{Name=$TaskName;Actions=@($Action);State='Ready'}
}
function Stop-ScheduledTask { param($InputObject,$ErrorAction)
    if ($InputObject) {
        $script:stoppedTasks += [string]$InputObject.Name
        $InputObject.State = 'Ready'
    }
}
function Unregister-ScheduledTask { param($InputObject,$Confirm)
    if ($InputObject -and $script:tasks.ContainsKey([string]$InputObject.Name)) {
        $script:tasks.Remove([string]$InputObject.Name)
        $script:unregistered += [string]$InputObject.Name
    }
}
function Start-ScheduledTask { param($TaskName)
    if ($script:failOn -eq 'start') { throw 'simulated task start failure' }
    if ($script:tasks.ContainsKey($TaskName)) { $script:tasks[$TaskName].State = 'Running' }
}
function Get-NetFirewallRule { param($PolicyStore,$Group,$Name,$ErrorAction)
    $list = @($script:rules.Values)
    if ($Group) { $list = @($list | Where-Object { $_.Group -eq $Group }) }
    if ($Name) { $list = @($list | Where-Object { $_.Name -eq $Name }) }
    return $list
}
function Remove-NetFirewallRule { param([Parameter(ValueFromPipeline)]$InputObject)
    process {
        if ($InputObject -and $script:rules.ContainsKey([string]$InputObject.Name)) {
            $script:rules.Remove([string]$InputObject.Name)
            $script:removedRules += [string]$InputObject.Name
        }
    }
}
function Get-DnsClientServerAddress { param($InterfaceIndex,$AddressFamily,$ErrorAction)
    if ($AddressFamily -eq 'IPv6') {
        if ($script:ipv6Mode -eq 'throw') { throw 'No MSFT_DNSClientServerAddress objects found with property AddressFamily equal to IPv6.' }
        if (@($script:ipv6Servers).Count -eq 0) { return }
        return [pscustomobject]@{ServerAddresses=@($script:ipv6Servers)}
    }
    [pscustomobject]@{ServerAddresses=@($script:servers)}
}
function Set-DnsClientServerAddress {
    param([Parameter(ValueFromPipeline)]$InputObject,[string[]]$ServerAddresses,[switch]$ResetServerAddresses)
    process {
        $script:sets++
        if ($PSBoundParameters.ContainsKey('ServerAddresses')) { $script:servers=@($ServerAddresses) } else { $script:servers=@() }
        $script:reset=[bool]$ResetServerAddresses
    }
}
function Clear-DnsClientCache { $script:cacheCleared++ }
function Get-DnsClientDohServerAddress {
    param($ServerAddress,$ErrorAction)
    if ($script:ipv6DohAuto -contains $ServerAddress) {
        return [pscustomobject]@{DohTemplate='https://ipv6.example/dns-query';AutoUpgrade=$true;AllowFallbackToUdp=$false}
    }
    if ($script:noDoh -contains $ServerAddress) { return $null }
    if ($ServerAddress -eq '192.0.2.12') {
        return [pscustomobject]@{DohTemplate='https://independent.example/dns-query';AutoUpgrade=$true;AllowFallbackToUdp=$false}
    }
    [pscustomobject]@{DohTemplate=$cfg.wifiDoh;AutoUpgrade=$true;AllowFallbackToUdp=$false}
}
function New-NetFirewallRule {
    param($PolicyStore,$Name,$DisplayName,$Group,$Direction,$Action,$Profile,$Program,
          $InterfaceAlias,$Protocol,$RemotePort)
    if ($script:failOn -eq 'firewall') { throw 'simulated firewall failure' }
    $script:rules[$Name] = [pscustomobject]@{
        Name=$Name;DisplayName=$DisplayName;Group=$Group;Direction=$Direction;
        Action=$Action;Enabled='True';Program=$Program
    }
    $script:madeRules += $Name
}
function Set-Doh($ip,$template,$auto,$fallback) { $script:dohChanges += $ip }
function Remove-DnsClientDohServerAddress { param($ServerAddress,$Confirm); $script:dohChanges += $ServerAddress }
function Set-Acl { param($LiteralPath,$AclObject); if ($script:failOn -eq 'acl') { throw 'simulated ACL failure' } }
function Protect-FileOwner { param($path) }
function Copy-Item { param($LiteralPath,$Destination)
    if ($script:failOn -eq 'copy') { throw 'simulated copy failure' }
    [IO.File]::WriteAllText($Destination, "# test stub`n")
}
function Test-AdminOwned { param([string]$path) $true }
function Get-ProgramFilesRoot { $script:programFilesRoot }
function Get-ItemPropertyValue { param($LiteralPath,$Name,$ErrorAction) $script:nicNameServer }
function Test-PhysicalDoh { param($cfg,$wifi) }
function Get-Programs { param($cfg) @($script:programPaths) }
function Get-TunMode { param($cfg) $script:tunMode }
function New-ManagedTaskObject {
    [pscustomobject]@{
        Name = $script:taskName
        State = 'Running'
        Actions = @([pscustomobject]@{
            Execute = $script:nativeShell
            Arguments = '-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File "' + $script:installed + '" -Action Run'
        })
    }
}

function Assert-Admin {}

$group = 'SelectiveTun-0123456789abcdef0123456789abcdef'

# 1. DNS transitions, idempotence, and interface identity.
Reset-Mocks
Sync-Dns $cfg 'protected' $nicId
Assert-True (($script:servers -join ',') -eq '198.18.0.2') 'Protected DNS not selected'
Sync-Dns $cfg 'protected' $nicId
Assert-True ($script:sets -eq 1) 'Repeated protected mode rewrote DNS'
Sync-Dns $cfg 'wifi' $nicId
Assert-True (($script:servers -join ',') -eq ($cfg.wifiDns -join ',')) 'Wi-Fi DNS not restored'
$caught = $false
try { Sync-Dns $cfg 'protected' 'different-adapter' } catch { $caught = $true }
Assert-True ($caught -and $script:sets -eq 2) 'Different physical adapter was modified'

# 2. Restore-Host removes task and firewall rules before checking the adapter.
Reset-Mocks
$script:tasks[$script:taskName] = New-ManagedTaskObject
$script:rules[$group+'-DNS-UDP'] = [pscustomobject]@{Name=$group+'-DNS-UDP';Group=$group;Direction='Outbound';Action='Block';Enabled='True'}
$script:servers = @('198.18.0.2')
$state = [pscustomobject]@{group=$group;interfaceId=$nicId;static=$false;servers=@('192.0.2.1');doh=@()}
$script:wifiPresent = $false
Restore-Host $cfg $state
Assert-True (!$script:tasks.ContainsKey($script:taskName)) 'Missing adapter blocked task removal'
Assert-True ($script:stoppedTasks -contains $script:taskName) 'Managed task was not stopped'
Assert-True ($script:removedRules -contains ($group+'-DNS-UDP')) 'Missing adapter blocked firewall cleanup'
Assert-True (($script:servers -join ',') -eq '198.18.0.2') 'DNS changed without original adapter'
Assert-Warning 'not present'

# 3. Replaced adapter: cleanup still happens.
Reset-Mocks
$script:tasks[$script:taskName] = New-ManagedTaskObject
$script:rules[$group+'-DNS-UDP'] = [pscustomobject]@{Name=$group+'-DNS-UDP';Group=$group;Direction='Outbound';Action='Block';Enabled='True'}
$script:servers = @('198.18.0.2')
$stateReplaced = [pscustomobject]@{group=$group;interfaceId='another-adapter';static=$false;servers=@('192.0.2.1');doh=@()}
Restore-Host $cfg $stateReplaced
Assert-True (!$script:tasks.ContainsKey($script:taskName)) 'Replaced adapter blocked task removal'
Assert-True ($script:removedRules -contains ($group+'-DNS-UDP')) 'Replaced adapter blocked firewall cleanup'
Assert-True (($script:servers -join ',') -eq '198.18.0.2') 'DNS changed with replaced adapter'

# 4. Unrelated task with the managed name is left intact.
Reset-Mocks
$script:tasks[$script:taskName] = [pscustomobject]@{
    Name = $script:taskName
    State = 'Running'
    Actions = @([pscustomobject]@{
        Execute = $script:nativeShell
        Arguments = '-NoProfile -File "C:\Other\Host.ps1" -Action Run'
    })
}
Restore-Host $cfg $stateReplaced
Assert-True ($script:tasks.ContainsKey($script:taskName)) 'Unrelated task was removed'
Assert-Warning 'does not run the installed'

# 5. A firewall group with a foreign member is left intact.
Reset-Mocks
$script:rules[$group+'-DNS-UDP'] = [pscustomobject]@{Name=$group+'-DNS-UDP';Group=$group;Direction='Outbound';Action='Block';Enabled='True'}
$script:rules[$group+'-manual'] = [pscustomobject]@{Name=$group+'-manual';Group=$group;Direction='Outbound';Action='Block';Enabled='True'}
Restore-Host $cfg $state
Assert-True ($script:rules.ContainsKey($group+'-manual')) 'Foreign rule in group was deleted'
Assert-True ($script:rules.ContainsKey($group+'-DNS-UDP')) 'Managed rule in group was deleted'
Assert-Warning 'contains rules not managed'

# 6. DNS restoration: DHCP reset, static snapshot, and independent DoH keep.
Reset-Mocks
$script:servers = @('192.0.2.1')
Sync-Dns $cfg 'protected' $nicId
Assert-True (($script:servers -join ',') -eq '198.18.0.2') 'Protected DNS not selected'
Sync-Dns $cfg 'protected' $nicId
Assert-True ($script:sets -eq 1) 'Repeated protected mode rewrote DNS'
Sync-Dns $cfg 'wifi' $nicId
Assert-True (($script:servers -join ',') -eq ($cfg.wifiDns -join ',')) 'Wi-Fi DNS not restored'
$restoreState = [pscustomobject]@{group=$group;interfaceId=$nicId;static=$false;servers=@('192.0.2.1');doh=@(
    [pscustomobject]@{ip='192.0.2.11';present=$false},
    [pscustomobject]@{ip='192.0.2.12';present=$false})}
Restore-Host $cfg $restoreState
Assert-True ($script:reset) 'DHCP restoration missing'
Assert-True (($script:dohChanges -join ',') -eq '192.0.2.11') 'An independently edited DoH template was changed'
$restoreState.static = $true
$script:servers = @($cfg.tunDns)
Restore-Host $cfg $restoreState
Assert-True ((!$script:reset) -and ($script:servers -join ',') -eq '192.0.2.1') 'Static DNS not restored'
$script:servers = @('192.0.2.99')
Restore-Host $cfg $restoreState
Assert-True (($script:servers -join ',') -eq '192.0.2.99') 'Independently edited WLAN DNS was overwritten'

# 7. Add-ProgramGuards removes stale program rules and preserves DNS rules.
Reset-Mocks
$script:programPaths = @('C:\Apps\A\a.exe','C:\Apps\B\b.exe')
$nameA = Get-ProgramRuleName $group 'C:\Apps\A\a.exe'
$nameB = Get-ProgramRuleName $group 'C:\Apps\B\b.exe'
$nameOld = Get-ProgramRuleName $group 'C:\Apps\Old\old.exe'
$script:rules[$nameA] = [pscustomobject]@{Name=$nameA;Group=$group;Direction='Outbound';Action='Block';Enabled='True'}
$script:rules[$nameOld] = [pscustomobject]@{Name=$nameOld;Group=$group;Direction='Outbound';Action='Block';Enabled='True'}
$script:rules[$group+'-DNS-UDP'] = [pscustomobject]@{Name=$group+'-DNS-UDP';Group=$group;Direction='Outbound';Action='Block';Enabled='True'}
Add-ProgramGuards $cfg $group
Assert-True ($script:madeRules -contains $nameB) 'Missing program guard was not created'
Assert-True ($script:removedRules -contains $nameOld) 'Stale program guard was not removed'
Assert-True ($script:rules.ContainsKey($group+'-DNS-UDP')) 'DNS rule was deleted'

# 8. Tampered rule detection still blocks updates.
Reset-Mocks
$script:rules[$nameA] = [pscustomobject]@{Name=$nameA;Group=$group;Direction='Inbound';Action='Block';Enabled='True'}
$script:rules[$nameOld] = [pscustomobject]@{Name=$nameOld;Group=$group;Direction='Outbound';Action='Block';Enabled='True'}
$caught = $false
try { Add-ProgramGuards $cfg $group } catch { $caught = $_.Exception.Message -match 'managed rule was changed' }
Assert-True $caught 'Tampered rule not detected'
Assert-True ($script:madeRules.Count -eq 0 -and $script:removedRules.Count -eq 0) 'Tampered update changed rules'

# 9. Install success and rollback at Start.
Reset-Mocks
$script:nicNameServer = '192.0.2.1'
$out = @(Invoke-Install $cfg)
Assert-True (Test-Path -LiteralPath $installed) 'Install did not copy the script'
Assert-True ($script:tasks.ContainsKey($script:taskName)) 'Install did not register the task'
$installedCfg = Read-Json (Join-Path $installRoot 'host.json')
Assert-True ($installedCfg.schemaVersion -eq 1) 'host.json schemaVersion not written'
Remove-TestInstallRoot

Reset-Mocks
$script:nicNameServer = '192.0.2.1'
$script:failOn = 'start'
$message = $null
try { Invoke-Install $cfg } catch { $message = $_.Exception.Message }
Assert-True ($message -eq 'simulated task start failure') "Original exception changed: $message"
Assert-True (!(Test-Path -LiteralPath $installRoot)) 'Partial installation directory was not removed'
Assert-True (!$script:tasks.ContainsKey($script:taskName)) 'Failed install left the scheduled task'
Assert-True ($script:removedRules.Count -eq 3) 'Failed install left firewall rules'
Assert-True (($script:servers -join ',') -eq '192.0.2.1') 'Failed install did not restore DNS'
$script:failOn = $null
$out = @(Invoke-Install $cfg)
Assert-True (Test-Path -LiteralPath $installed) 'Reinstall after rollback failed'
Remove-TestInstallRoot

# 10. Install rollback at ACL failure.
Reset-Mocks
$script:nicNameServer = '192.0.2.1'
$script:failOn = 'acl'
$message = $null
try { Invoke-Install $cfg } catch { $message = $_.Exception.Message }
Assert-True ($message -eq 'simulated ACL failure') "ACL failure message changed: $message"
Assert-True (!(Test-Path -LiteralPath $installRoot)) 'ACL failure left the partial directory'
Assert-True (($script:servers -join ',') -eq '192.0.2.1') 'ACL failure modified DNS'

# 11. Install rollback at firewall failure.
Reset-Mocks
$script:nicNameServer = '192.0.2.1'
$script:failOn = 'firewall'
$message = $null
try { Invoke-Install $cfg } catch { $message = $_.Exception.Message }
Assert-True ($message -eq 'simulated firewall failure') "Firewall failure message changed: $message"
Assert-True (!(Test-Path -LiteralPath $installRoot)) 'Firewall failure left the partial directory'
Assert-True ($script:servers.Count -eq 1 -and ($script:servers -join ',') -eq '192.0.2.1') 'Firewall failure restored DNS incorrectly'

# 12. IPv6 DNS row missing during Install.
Reset-Mocks
$script:nicNameServer = '192.0.2.1'
$script:ipv6Mode = 'throw'
$out = @(Invoke-Install $cfg)
Assert-True (Test-Path -LiteralPath $installed) 'Install failed when IPv6 DNS row is missing'
Assert-True (@($script:warnings | Where-Object { $_ -match 'IPv6' }).Count -eq 0) 'Unexpected IPv6 warning on missing row'
Remove-TestInstallRoot

# 13. Check warns about residual Wi-Fi IPv6 DNS.
Reset-Mocks
$script:ipv6Mode = 'row'
$script:noDoh = @('2001:db8::1')
$script:ipv6Servers = @('2001:db8::1')
$out = @(Invoke-Check $cfg)
Assert-True (@($script:warnings | Where-Object { $_ -match 'IPv6 DNS server' }).Count -eq 1) 'Check did not warn about IPv6 DNS'
Remove-TestInstallRoot

# 14. Uninstall with missing host.json/state.json.
Reset-Mocks
Remove-TestInstallRoot
Remove-TestArchives
New-Item -ItemType Directory -Path $installRoot | Out-Null
$script:tasks[$script:taskName] = New-ManagedTaskObject
$script:rules[$group+'-DNS-UDP'] = [pscustomobject]@{Name=$group+'-DNS-UDP';Group=$group;Direction='Outbound';Action='Block';Enabled='True'}
$script:servers = @('198.18.0.2')
$out = @(Invoke-Uninstall)
Assert-True (!(Test-Path -LiteralPath $installRoot)) 'Uninstall left install directory with missing state'
$archives = @(Get-ChildItem -LiteralPath $script:programFilesRoot -Directory -Filter 'SelectiveTunHost-restored-*')
Assert-True ($archives.Count -eq 1) 'Uninstall did not archive install directory'
Assert-True (!$script:tasks.ContainsKey($script:taskName)) 'Uninstall left task with missing state'
Assert-True ($script:removedRules -contains ($group+'-DNS-UDP')) 'Uninstall left firewall rule with missing state'
Assert-True (($script:servers -join ',') -eq '198.18.0.2') 'Uninstall changed DNS without state'
Assert-Warning 'Host configuration unavailable'
Assert-Warning 'Recovery state unavailable'
Remove-TestArchives

# 15. Uninstall with corrupt JSON files.
Reset-Mocks
Remove-TestInstallRoot
New-Item -ItemType Directory -Path $installRoot | Out-Null
[IO.File]::WriteAllText((Join-Path $installRoot 'host.json'), '{broken')
[IO.File]::WriteAllText($stateFile, '{broken')
[IO.File]::WriteAllText((Join-Path $installRoot 'control.lock'), '')
$script:tasks[$script:taskName] = New-ManagedTaskObject
$script:rules[$group+'-DNS-UDP'] = [pscustomobject]@{Name=$group+'-DNS-UDP';Group=$group;Direction='Outbound';Action='Block';Enabled='True'}
$script:servers = @('198.18.0.2')
$out = @(Invoke-Uninstall)
Assert-True (!(Test-Path -LiteralPath $installRoot)) 'Uninstall left install directory with corrupt state'
Assert-True (!$script:tasks.ContainsKey($script:taskName)) 'Uninstall left task with corrupt state'
Assert-True ($script:removedRules -contains ($group+'-DNS-UDP')) 'Uninstall left firewall rule with corrupt state'
Assert-True (($script:servers -join ',') -eq '198.18.0.2') 'Uninstall changed DNS with corrupt state'
Assert-Warning 'Recovery state unavailable'
Remove-TestArchives

# 16. Uninstall with valid state but missing Wi-Fi adapter.
Reset-Mocks
Remove-TestInstallRoot
New-Item -ItemType Directory -Path $installRoot | Out-Null
[IO.File]::WriteAllText((Join-Path $installRoot 'host.json'), ($cfg | ConvertTo-Json -Depth 8))
[IO.File]::WriteAllText($stateFile, (@{group=$group;interfaceId=$nicId;static=$true;servers=@('192.0.2.1');doh=@()} | ConvertTo-Json -Depth 8))
[IO.File]::WriteAllText((Join-Path $installRoot 'control.lock'), '')
$script:tasks[$script:taskName] = New-ManagedTaskObject
$script:servers = @('198.18.0.2')
$script:wifiPresent = $false
$out = @(Invoke-Uninstall)
Assert-True (!(Test-Path -LiteralPath $installRoot)) 'Uninstall left install directory when adapter missing'
Assert-True (!$script:tasks.ContainsKey($script:taskName)) 'Uninstall left task when adapter missing'
Assert-True (($script:servers -join ',') -eq '198.18.0.2') 'Uninstall restored DNS when adapter missing'
Assert-Warning 'not present'
Remove-TestArchives

# 17. Uninstall with valid state static restore.
Reset-Mocks
Remove-TestInstallRoot
New-Item -ItemType Directory -Path $installRoot | Out-Null
[IO.File]::WriteAllText((Join-Path $installRoot 'host.json'), ($cfg | ConvertTo-Json -Depth 8))
[IO.File]::WriteAllText($stateFile, (@{group=$group;interfaceId=$nicId;static=$true;servers=@('192.0.2.1');doh=@()} | ConvertTo-Json -Depth 8))
[IO.File]::WriteAllText((Join-Path $installRoot 'control.lock'), '')
$script:tasks[$script:taskName] = New-ManagedTaskObject
$script:servers = @('198.18.0.2')
$script:wifiPresent = $true
$out = @(Invoke-Uninstall)
Assert-True (!(Test-Path -LiteralPath $installRoot)) 'Uninstall left install directory when adapter present'
Assert-True (($script:servers -join ',') -eq '192.0.2.1') 'Uninstall did not restore static DNS'
Assert-True (@($script:warnings | Where-Object { $_ -match 'not present|replaced' }).Count -eq 0) 'Unexpected adapter warning'
Remove-TestArchives

# 17b. Install rejects IPv6 DoH auto-upgrade.
Reset-Mocks
$script:ipv6Mode = 'row'
$script:ipv6Servers = @('2001:db8::1')
$script:ipv6DohAuto = @('2001:db8::1')
$message = $null
try { Invoke-Install $cfg } catch { $message = $_.Exception.Message }
Assert-True ($message -match 'IPv6 DoH') "IPv6 DoH guard failed: $message"
Assert-True (!(Test-Path -LiteralPath $installRoot)) 'IPv6 DoH guard left installation directory'

# 18. Lock contention and stale state.
Reset-Mocks
Remove-TestInstallRoot
[void][IO.Directory]::CreateDirectory($installRoot)
[IO.File]::WriteAllText($stateFile, '{"group":"test"}')
$control = Join-Path $installRoot 'control.lock'
[IO.File]::WriteAllText($control, '')
$marker = Join-Path $installRoot 'restoring'
try {
    $held = Enter-HostLock 'test'
    try {
        $caught = $false
        try { $other = Enter-HostLock 'test' -WaitMillis 120; if ($other) { $other.Dispose() } } catch { $caught = $true }
        Assert-True $caught 'Concurrent writers acquired the same lock'
    } finally { $held.Dispose() }
    [IO.File]::WriteAllText($marker, '')
    $caught = $false
    try { $other = Enter-HostLock 'test'; if ($other) { $other.Dispose() } } catch { $caught = $true }
    Assert-True $caught 'Synchronization ran during rollback'
    $held = Enter-HostLock 'test' -ForRestore
    $held.Dispose()
    $caught = $false
    try { $other = Enter-HostLock 'previous' -ForRestore; if ($other) { $other.Dispose() } } catch { $caught = $true }
    Assert-True $caught 'Stale settings acquired the new installation lock'
} finally {
    Remove-TestInstallRoot
}

# 19. Run loop: DNS checked every second, guards every 2 minutes.
Reset-Mocks
$script:FakeNow = [datetime]::UtcNow
$script:syncCalls = @()
$script:guardCalls = 0
function Sync-Dns { param($c,$m,$id) $script:syncCalls += $m }
function Add-ProgramGuards { param($c,$g) $script:guardCalls++ }
function Enter-HostLock { param([string]$group,[switch]$ForRestore,[int]$WaitMillis=8000)
    $l = [pscustomobject]@{}
    $l | Add-Member ScriptMethod Dispose {}
    return $l
}
$loopState = [pscustomobject]@{group=$group;interfaceId=$nicId}
$script:tunMode = 'wifi'
Invoke-RunLoop $cfg $loopState 5
Assert-True ($script:syncCalls.Count -eq 3) ('Unexpected DNS poll count: ' + $script:syncCalls.Count)
Assert-True ($script:guardCalls -eq 1) ('Unexpected guard refresh count: ' + $script:guardCalls)
$script:FakeNow = [datetime]::UtcNow
$script:syncCalls = @()
$script:guardCalls = 0
Invoke-RunLoop $cfg $loopState 242
Assert-True ($script:guardCalls -eq 2) ('Unexpected 2-minute guard refresh count: ' + $script:guardCalls)
$script:FakeNow = [datetime]::UtcNow
$script:syncCalls = @()
$script:modeCalls = 0
function Get-TunMode { param($c) $script:modeCalls++; if ($script:modeCalls -ge 3) { return 'protected' }; return 'wifi' }
Invoke-RunLoop $cfg $loopState 2
Assert-True (($script:syncCalls -join ',') -eq 'wifi,protected') ('Mode change did not trigger sync: ' + ($script:syncCalls -join ','))
$script:FakeNow = [datetime]::UtcNow
$script:syncCalls = 0
$script:warnings = @()
function Sync-Dns { param($c,$m,$id) $script:syncCalls++; throw 'simulated dns failure' }
Invoke-RunLoop $cfg $loopState 2
Assert-Warning 'Host synchronization failed'
Remove-TestArchives
Remove-TestInstallRoot
if (Test-Path -LiteralPath $script:programFilesRoot) { Remove-Item -LiteralPath $script:programFilesRoot -Recurse -Force }
Write-Output 'Passed DNS transitions, restore/rollback safety, atomic install, guard pruning, IPv6 handling, uninstall cleanup, loop timing, and concurrent writer tests.'
