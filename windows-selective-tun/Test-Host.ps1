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
    $script:otherFolderTasks = @()
    $script:taskQueries = @()
    $script:stoppedTasks = @()
    $script:stoppedTaskObjects = @()
    $script:unregistered = @()
    $script:dohChanges = @()
    $script:warnings = @()
    $script:wifiPresent = $true
    $script:tunMode = 'wifi'
    $script:programPaths = @('C:\Apps\Sample\browser.exe')
    $script:nicNameServer = $null
    $script:failOn = $null
    $script:failOns = @()
    $script:forceDuplicateTasks = $false
    $script:FakeNow = $null
    $script:cacheCleared = 0
    $script:servers = @('192.0.2.1')
    $script:sets = 0
    $script:reset = $false
    $script:ipv6Mode = 'throw'
    $script:ipv6Servers = @()
    $script:noDoh = @()
    $script:ipv6DohAuto = @()
    $script:dohRegistry = @{
        '192.0.2.11' = [pscustomobject]@{DohTemplate=$cfg.wifiDoh;AutoUpgrade=$true;AllowFallbackToUdp=$false}
        '192.0.2.12' = [pscustomobject]@{DohTemplate='https://independent.example/dns-query';AutoUpgrade=$true;AllowFallbackToUdp=$false}
    }
}

function Test-InjectedFailure([string]$stage) {
    ($script:failOn -eq $stage) -or (@($script:failOns) -contains $stage)
}

function New-NotFoundError([string]$message) {
    [System.Management.Automation.ErrorRecord]::new(
        [System.Exception]::new($message),
        'CmdletizationQuery_NotFound',
        [System.Management.Automation.ErrorCategory]::ObjectNotFound,
        $null)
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
function Get-ScheduledTask { param($TaskName,$TaskPath,$ErrorAction)
    $script:taskQueries += @([string]$TaskPath)
    if (Test-InjectedFailure 'task-query') { throw 'simulated task query failure' }
    if ($TaskName) {
        $matches = @()
        if ($script:tasks.ContainsKey($TaskName)) { $matches += $script:tasks[$TaskName] }
        $matches += @($script:otherFolderTasks | Where-Object { $_.Name -eq $TaskName })
        if ($TaskPath -eq '\') { $matches = @($matches | Where-Object { $_.Path -eq '\' }) }
        if ($script:forceDuplicateTasks -and $TaskPath -eq '\' -and $matches.Count -eq 1) { $matches = @($matches[0], $matches[0]) }
        if ($matches.Count -eq 0) { return $null }
        return $matches
    }
    return @($script:tasks.Values)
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
    if (Test-InjectedFailure 'register') { throw 'simulated register failure' }
    $script:tasks[$TaskName] = [pscustomobject]@{Name=$TaskName;Path='\';Actions=@($Action);State='Ready'}
}
function Stop-ScheduledTask { param($InputObject,$ErrorAction)
    if (Test-InjectedFailure 'task-stop') { throw 'simulated task stop failure' }
    if ($InputObject) {
        $script:stoppedTasks += [string]$InputObject.Name
        $InputObject.State = 'Ready'
    }
}
function Unregister-ScheduledTask { param($InputObject,$Confirm,$ErrorAction)
    if (Test-InjectedFailure 'task-unregister') { throw 'simulated task unregister failure' }
    if ($InputObject -and $script:tasks.ContainsKey([string]$InputObject.Name)) {
        $script:tasks.Remove([string]$InputObject.Name)
        $script:unregistered += [string]$InputObject.Name
    }
}
function Start-ScheduledTask { param($TaskName)
    if (Test-InjectedFailure 'start') { throw 'simulated task start failure' }
    if ($script:tasks.ContainsKey($TaskName)) { $script:tasks[$TaskName].State = 'Running' }
}
function Get-NetFirewallRule { param($PolicyStore,$Group,$Name,$ErrorAction)
    if (Test-InjectedFailure 'firewall-query') { throw 'simulated firewall query failure' }
    $list = @($script:rules.Values)
    if ($Group) { $list = @($list | Where-Object { $_.Group -eq $Group }) }
    if ($Name) { $list = @($list | Where-Object { $_.Name -eq $Name }) }
    if ($Group -and $list.Count -eq 0) { throw (New-NotFoundError 'no matching firewall rules') }
    return $list
}
function Remove-NetFirewallRule { param([Parameter(ValueFromPipeline)]$InputObject)
    process {
        if (Test-InjectedFailure 'firewall-remove') { throw 'simulated firewall remove failure' }
        if ($InputObject -and $script:rules.ContainsKey([string]$InputObject.Name)) {
            $script:rules.Remove([string]$InputObject.Name)
            $script:removedRules += [string]$InputObject.Name
        }
    }
}
function Get-DnsClientServerAddress { param($InterfaceIndex,$AddressFamily,$ErrorAction)
    if ($AddressFamily -eq 'IPv6') {
        if ($script:ipv6Mode -eq 'throw') { throw (New-NotFoundError 'No IPv6 DNS row') }
        if (Test-InjectedFailure 'dns-query') { throw 'simulated DNS query failure' }
        if (@($script:ipv6Servers).Count -eq 0) { return }
        return [pscustomobject]@{ServerAddresses=@($script:ipv6Servers)}
    }
    if (Test-InjectedFailure 'dns-query') { throw 'simulated DNS query failure' }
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
    if (Test-InjectedFailure 'doh-query') { throw 'simulated DoH query failure' }
    if ($script:ipv6DohAuto -contains $ServerAddress) {
        return [pscustomobject]@{DohTemplate='https://ipv6.example/dns-query';AutoUpgrade=$true;AllowFallbackToUdp=$false}
    }
    if ($script:noDoh -contains $ServerAddress) { return $null }
    if ($script:dohRegistry.ContainsKey([string]$ServerAddress)) { return $script:dohRegistry[[string]$ServerAddress] }
    $null
}
function New-NetFirewallRule {
    param($PolicyStore,$Name,$DisplayName,$Group,$Direction,$Action,$Profile,$Program,
          $InterfaceAlias,$Protocol,$RemotePort)
    if (Test-InjectedFailure 'firewall') { throw 'simulated firewall failure' }
    $script:rules[$Name] = [pscustomobject]@{
        Name=$Name;DisplayName=$DisplayName;Group=$Group;Direction=$Direction;
        Action=$Action;Enabled='True';Program=$Program
    }
    $script:madeRules += $Name
}
function Set-Doh($ip,$template,$auto,$fallback)
{
    if (Test-InjectedFailure 'doh-write') { throw 'simulated DoH write failure' }
    $script:dohChanges += $ip
    $script:dohRegistry[[string]$ip] = [pscustomobject]@{DohTemplate=$template;AutoUpgrade=[bool]$auto;AllowFallbackToUdp=[bool]$fallback}
}
function Remove-DnsClientDohServerAddress { param($ServerAddress,$Confirm,$ErrorAction)
    if (Test-InjectedFailure 'doh-remove') { throw 'simulated DoH remove failure' }
    $script:dohChanges += $ServerAddress
    $script:dohRegistry.Remove([string]$ServerAddress)
}
function Set-Acl { param($LiteralPath,$AclObject); if (Test-InjectedFailure 'acl') { throw 'simulated ACL failure' } }
function Protect-FileOwner { param($path) }
function Copy-Item { param($LiteralPath,$Destination)
    if (Test-InjectedFailure 'copy') { throw 'simulated copy failure' }
    if (Test-InjectedFailure 'copy-readonly') {
        [IO.File]::WriteAllText($Destination, "# test stub`n")
        [IO.File]::SetAttributes($Destination, [IO.FileAttributes]::ReadOnly)
        throw 'simulated read-only copy failure'
    }
    [IO.File]::WriteAllText($Destination, "# test stub`n")
}
function Test-AdminOwned { param([string]$path) $true }
function Get-ProgramFilesRoot { $script:programFilesRoot }
function Get-ItemProperty { param($LiteralPath,$ErrorAction)
    if (Test-InjectedFailure 'registry') { throw 'simulated registry query failure' }
    if ($null -eq $script:nicNameServer) { return [pscustomobject]@{} }
    [pscustomobject]@{NameServer=$script:nicNameServer}
}
function Test-PhysicalDoh { param($cfg,$wifi) }
function Get-Programs { param($cfg) @($script:programPaths) }
function Get-TunMode { param($cfg) $script:tunMode }
function New-ManagedTaskObject {
    [pscustomobject]@{
        Name = $script:taskName
        Path = '\'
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
    Path = '\'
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

# 17c. Task queries are restricted to the root path and reject arrays.
Reset-Mocks
$otherActions = (New-ManagedTaskObject).Actions
$script:otherFolderTasks = @([pscustomobject]@{Name=$script:taskName;Path='\Other';State='Running';Actions=$otherActions})
$script:tasks[$script:taskName] = New-ManagedTaskObject
$stateRestore = [pscustomobject]@{group=$group;interfaceId=$nicId;static=$false;servers=@('192.0.2.1');doh=@()}
$result = Restore-Host $cfg $stateRestore
Assert-True ($result.Success -and $result.TaskOk) 'Cross-folder task broke restore'
Assert-True (!$script:tasks.ContainsKey($script:taskName)) 'Root task was not removed'
Assert-True ($script:otherFolderTasks[0].State -eq 'Running') 'Other folder task was modified'
Assert-True (@($script:taskQueries | Where-Object { $_ -ne '\' }).Count -eq 0) 'Task query omitted root path'

Reset-Mocks
$script:otherFolderTasks = @([pscustomobject]@{Name=$script:taskName;Path='\Other';State='Ready';Actions=(New-ManagedTaskObject).Actions})
$script:nicNameServer = '192.0.2.1'
$out = @(Invoke-Install $cfg)
Assert-True (Test-Path -LiteralPath $installed) 'Other-folder task falsely blocked Install'
Remove-TestInstallRoot

Reset-Mocks
$script:tasks[$script:taskName] = New-ManagedTaskObject
$script:forceDuplicateTasks = $true
$result = Restore-Host $cfg $stateRestore
Assert-True (!$result.Success -and !$result.TaskOk) 'Duplicate root task array was not rejected'
Assert-True ($script:stoppedTasks.Count -eq 0 -and $script:unregistered.Count -eq 0) 'Array reached Stop/Unregister'
Assert-True ($script:tasks.ContainsKey($script:taskName)) 'Task was removed despite duplicate result'

Reset-Mocks
$script:failOns = @('task-query')
$result = Restore-Host $cfg $stateRestore
Assert-True (!$result.Success -and !$result.TaskOk) 'Task query failure treated as not-found'
Assert-Warning 'Could not remove the managed scheduled task'

Reset-Mocks
$script:failOns = @('firewall-query')
$result = Restore-Host $cfg $stateRestore
Assert-True (!$result.Success -and !$result.FirewallOk) 'Firewall query failure treated as not-found'
Assert-Warning 'Could not remove managed firewall rules'

# 17d. DoH restore is independent of the Wi-Fi adapter and idempotent.
Reset-Mocks
$script:wifiPresent = $false
$script:servers = @('198.18.0.2')
$stateDoh = [pscustomobject]@{group=$group;interfaceId=$nicId;static=$false;servers=@('192.0.2.1');doh=@(
    [pscustomobject]@{ip='192.0.2.11';present=$false},
    [pscustomobject]@{ip='192.0.2.12';present=$false})}
$result = Restore-Host $cfg $stateDoh
Assert-True ($result.Success -and $result.DohOk) 'Wi-Fi absence blocked DoH restore'
Assert-True (!$script:dohRegistry.ContainsKey('192.0.2.11')) 'DoH registration was not removed without Wi-Fi'
Assert-True (($script:servers -join ',') -eq '198.18.0.2') 'IPv4 DNS changed without Wi-Fi adapter'
Assert-Warning 'not present'
Reset-Mocks
$script:servers = @('198.18.0.2')
$stateDohReplaced = [pscustomobject]@{group=$group;interfaceId='another-adapter';static=$false;servers=@('192.0.2.1');doh=@(
    [pscustomobject]@{ip='192.0.2.11';present=$false})}
$result = Restore-Host $cfg $stateDohReplaced
Assert-True ($result.Success -and $result.DohOk) 'Replaced adapter blocked DoH restore'
Assert-True (!$script:dohRegistry.ContainsKey('192.0.2.11')) 'DoH registration was not removed after adapter replacement'
Assert-True (($script:servers -join ',') -eq '198.18.0.2') 'IPv4 DNS changed after adapter replacement'
Assert-Warning 'replaced'

Reset-Mocks
$script:dohRegistry['192.0.2.11'] = [pscustomobject]@{DohTemplate=$cfg.wifiDoh;AutoUpgrade=$true;AllowFallbackToUdp=$false}
$script:dohRegistry['192.0.2.13'] = [pscustomobject]@{DohTemplate=$cfg.wifiDoh;AutoUpgrade=$true;AllowFallbackToUdp=$false}
$script:dohRegistry['192.0.2.14'] = [pscustomobject]@{DohTemplate=$cfg.wifiDoh;AutoUpgrade=$true;AllowFallbackToUdp=$false}
$stateIdem = [pscustomobject]@{group=$group;interfaceId=$nicId;static=$false;servers=@('192.0.2.1');doh=@(
    [pscustomobject]@{ip='192.0.2.11';present=$true;template='https://original.example/dns-query';auto=$true;fallback=$false},
    [pscustomobject]@{ip='192.0.2.13';present=$false;template='';auto=$false;fallback=$false},
    [pscustomobject]@{ip='192.0.2.14';present=$true;template=$cfg.wifiDoh;auto=$true;fallback=$false})}
$result = Restore-Host $cfg $stateIdem
Assert-True ($result.Success) 'Initial DoH restore failed'
Assert-True ($script:dohRegistry['192.0.2.11'].DohTemplate -eq 'https://original.example/dns-query') 'DoH snapshot not restored'
Assert-True (!$script:dohRegistry.ContainsKey('192.0.2.13')) 'DoH registration not removed'
Assert-True ($script:dohChanges.Count -eq 2) ('Unexpected DoH writes: ' + ($script:dohChanges -join ','))
$result = Restore-Host $cfg $stateIdem
Assert-True ($result.Success -and $script:dohChanges.Count -eq 2) 'Repeated DoH restore was not idempotent'

# 17e. Rollback preserves state when cleanup fails, and retry succeeds.
Reset-Mocks
$script:nicNameServer = '192.0.2.1'
$script:failOns = @('start','task-unregister')
$message = $null
try { Invoke-Install $cfg } catch { $message = $_.Exception.Message }
Assert-True ($message -eq 'simulated task start failure') "Original exception masked: $message"
Assert-True (Test-Path -LiteralPath $installRoot) 'Failed cleanup removed install directory'
Assert-True (Test-Path -LiteralPath $stateFile) 'Failed cleanup lost state.json'
Assert-True (Test-Path -LiteralPath (Join-Path $installRoot 'restoring')) 'Failed cleanup lost restoring marker'
Assert-True (Test-Path -LiteralPath $installed) 'Failed cleanup lost installed script'
Assert-True ($script:tasks.ContainsKey($script:taskName)) 'Failed cleanup lost task state'
Assert-Warning 'kept installation directory'
$script:failOns = @()
$out = @(Invoke-Uninstall)
Assert-True (!(Test-Path -LiteralPath $installRoot)) 'Retry Uninstall did not clean preserved install'
Assert-True (!$script:tasks.ContainsKey($script:taskName)) 'Retry Uninstall left task'
Remove-TestArchives

Reset-Mocks
$script:nicNameServer = '192.0.2.1'
$script:failOns = @('start','firewall-remove')
$message = $null
try { Invoke-Install $cfg } catch { $message = $_.Exception.Message }
Assert-True ($message -eq 'simulated task start failure') "Original exception masked: $message"
Assert-True ((Test-Path -LiteralPath $stateFile) -and (Test-Path -LiteralPath (Join-Path $installRoot 'restoring'))) 'Firewall rollback failure lost state'
Assert-True ($script:rules.Count -eq 3) ('Firewall rules not left for retry: ' + $script:rules.Count)
$script:failOns = @()
$out = @(Invoke-Uninstall)
Assert-True (!(Test-Path -LiteralPath $installRoot) -and $script:rules.Count -eq 0) 'Retry Uninstall did not remove firewall rules'
Remove-TestArchives

Reset-Mocks
$script:nicNameServer = '192.0.2.1'
$script:dohRegistry.Remove('192.0.2.11')
$script:failOns = @('start','doh-remove')
$message = $null
try { Invoke-Install $cfg } catch { $message = $_.Exception.Message }
Assert-True ($message -eq 'simulated task start failure') "Original exception masked: $message"
Assert-True ((Test-Path -LiteralPath $stateFile) -and (Test-Path -LiteralPath (Join-Path $installRoot 'restoring'))) 'DoH rollback failure lost state'
Assert-True ($script:dohRegistry.ContainsKey('192.0.2.11')) 'DoH registration state was lost'
Assert-Warning 'kept installation directory'
$script:failOns = @()
$out = @(Invoke-Uninstall)
Assert-True (!(Test-Path -LiteralPath $installRoot) -and !$script:dohRegistry.ContainsKey('192.0.2.11')) 'Retry Uninstall did not clean preserved install'
Remove-TestArchives

Reset-Mocks
$script:nicNameServer = '192.0.2.1'
$script:failOns = @('copy-readonly')
$message = $null
try { Invoke-Install $cfg } catch { $message = $_.Exception.Message }
Assert-True ($message -eq 'simulated read-only copy failure') "Read-only failure message changed: $message"
Assert-True (!(Test-Path -LiteralPath $installRoot)) 'Read-only partial file blocked rollback cleanup'

# 17f. Uninstall aborts rather than continuing without the control lock.
Reset-Mocks
Remove-TestInstallRoot
Remove-TestArchives
[void][IO.Directory]::CreateDirectory($installRoot)
[IO.File]::WriteAllText((Join-Path $installRoot 'host.json'), '{broken')
[IO.File]::WriteAllText($stateFile, '{broken')
$lockPath = Join-Path $installRoot 'control.lock'
[IO.File]::WriteAllText($lockPath, '')
$script:tasks[$script:taskName] = New-ManagedTaskObject
$script:rules[$group+'-DNS-UDP'] = [pscustomobject]@{Name=$group+'-DNS-UDP';Group=$group;Direction='Outbound';Action='Block';Enabled='True'}
$script:servers = @('198.18.0.2')
$held = [IO.File]::Open($lockPath,'Open','ReadWrite','None')
try {
    $caught = $false
    try { Invoke-Uninstall -LockWaitMillis 100 } catch { $caught = $true }
    Assert-True $caught 'Uninstall continued without the host lock'
    Assert-True (Test-Path -LiteralPath $installRoot) 'Uninstall changed state after lock failure'
    Assert-True ($script:tasks.ContainsKey($script:taskName)) 'Task removed without lock'
    Assert-True ($script:rules.ContainsKey($group+'-DNS-UDP')) 'Firewall rule removed without lock'
    Assert-True (($script:servers -join ',') -eq '198.18.0.2') 'DNS changed without lock'
} finally {
    $held.Dispose()
    Remove-TestInstallRoot
}

# 17g. Repeated Uninstall is safe.
Reset-Mocks
Remove-TestInstallRoot
Remove-TestArchives
New-Item -ItemType Directory -Path $installRoot | Out-Null
[IO.File]::WriteAllText((Join-Path $installRoot 'host.json'), ($cfg | ConvertTo-Json -Depth 8))
[IO.File]::WriteAllText($stateFile, (@{group=$group;interfaceId=$nicId;static=$true;servers=@('192.0.2.1');doh=@()} | ConvertTo-Json -Depth 8))
[IO.File]::WriteAllText((Join-Path $installRoot 'control.lock'), '')
$script:tasks[$script:taskName] = New-ManagedTaskObject
$script:servers = @('198.18.0.2')
$out = @(Invoke-Uninstall)
Assert-True (!(Test-Path -LiteralPath $installRoot)) 'First Uninstall did not archive'
$out = @(Invoke-Uninstall)
$archives = @(Get-ChildItem -LiteralPath $script:programFilesRoot -Directory -Filter 'SelectiveTunHost-restored-*')
Assert-True ($archives.Count -eq 1) ('Repeated Uninstall created extra archive or failed: ' + $archives.Count)
Remove-TestArchives

# 17h. Query failures are not treated as not-found.
Reset-Mocks
$script:ipv6Mode = 'empty'
$script:failOns = @('dns-query')
$caught = $false
try { Invoke-Check $cfg } catch { $caught = $_.Exception.Message -match 'DNS query failure' }
Assert-True $caught 'IPv6 DNS query failure was treated as empty'
Reset-Mocks
$script:failOns = @('registry')
$message = $null
try { Invoke-Install $cfg } catch { $message = $_.Exception.Message }
Assert-True ($message -match 'registry query failure') "Registry query failure masked: $message"
Assert-True (!(Test-Path -LiteralPath $installRoot)) 'Registry query failure created install dir'

# Missing NameServer property returns empty string; real query failures still throw.
Reset-Mocks
$missing = Get-NicNameServer 'HKLM:\SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces\{00000000-0000-0000-0000-000000000000}'
Assert-True ($missing -eq '') 'Missing NameServer property did not return empty string'
$script:failOns = @('registry')
$caught = $false
try { Get-NicNameServer 'HKLM:\SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces\{00000000-0000-0000-0000-000000000000}' | Out-Null } catch { $caught = $_.Exception.Message -match 'registry query failure' }
Assert-True $caught 'Real registry query failure was swallowed'
Reset-Mocks
$out = @(Invoke-Install $cfg)
Assert-True (Test-Path -LiteralPath $installed) 'Install failed when NameServer property is missing'
Remove-TestInstallRoot
Reset-Mocks
$script:failOns = @('doh-query')
$message = $null
try { Invoke-Install $cfg } catch { $message = $_.Exception.Message }
Assert-True ($message -match 'DoH query failure') "DoH query failure masked: $message"
Assert-True (!(Test-Path -LiteralPath $installRoot)) 'DoH query failure created install dir'
Reset-Mocks
$script:failOns = @('task-query')
$message = $null
try { Invoke-Install $cfg } catch { $message = $_.Exception.Message }
Assert-True ($message -match 'task query failure') "Task query failure masked: $message"
Assert-True (!(Test-Path -LiteralPath $installRoot)) 'Task query failure created install dir'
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
Assert-Warning 'Host DNS sync failed'
Reset-Mocks
$script:FakeNow = [datetime]::UtcNow
$script:syncCalls = 0
$script:guardCalls = 0
$script:warnings = @()
function Get-TunMode { param($c) 'wifi' }
function Sync-Dns { param($c,$m,$id) $script:syncCalls++; throw 'simulated dns failure' }
function Add-ProgramGuards { param($c,$g) $script:guardCalls++ }
Invoke-RunLoop $cfg $loopState 242
Assert-True ($script:guardCalls -eq 2) ('Guard refresh starved by DNS failure: ' + $script:guardCalls)
Assert-True ($script:syncCalls -ge 2) 'DNS sync was not retried'
Assert-Warning 'Host DNS sync failed'
Remove-TestArchives
Remove-TestInstallRoot
if (Test-Path -LiteralPath $script:programFilesRoot) { Remove-Item -LiteralPath $script:programFilesRoot -Recurse -Force }
Write-Output 'Passed DNS transitions, restore/rollback safety, atomic install, guard pruning, IPv6 handling, uninstall cleanup, loop timing, and concurrent writer tests.'
