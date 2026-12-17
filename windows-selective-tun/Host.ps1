[CmdletBinding()]
param(
    [ValidateSet('Check','Install','Run','Sync','Uninstall')][string]$Action='Check',
    [string]$Config
)
$ErrorActionPreference = 'Stop'
$installRoot = Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'SelectiveTunHost'
$installed = Join-Path $installRoot 'Host.ps1'
$stateFile = Join-Path $installRoot 'state.json'
$taskName = 'SelectiveTun-WindowsHost'
$hostSchemaVersion = 1
$nativeShell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'

function Assert-Admin {
    $who = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
    if (!$who.IsInRole([Security.Principal.WindowsBuiltinRole]::Administrator)) { throw 'Run this action as an administrator.' }
}

function Get-ProgramFilesRoot {
    [IO.Path]::GetFullPath([Environment]::GetFolderPath('ProgramFiles'))
}

function Get-Now {
    if ($null -ne $script:FakeNow) { return $script:FakeNow }
    [datetime]::UtcNow
}

function Protect-FileOwner($path) {
    $item = Get-Item -Force -LiteralPath $path
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Unexpected reparse point in the system installation.' }
    $acl = Get-Acl -LiteralPath $path
    $admin = [Security.Principal.SecurityIdentifier]::new('S-1-5-32-544')
    $acl.SetOwner($admin)
    Set-Acl -LiteralPath $path -AclObject $acl
    $check = Get-Acl -LiteralPath $path
    if ($check.GetOwner([Security.Principal.SecurityIdentifier]).Value -ne $admin.Value) { throw 'The installed file is not administrator-owned.' }
    foreach ($entry in $check.Access) {
        $id = $entry.IdentityReference.Translate([Security.Principal.SecurityIdentifier]).Value
        if ($id -notin 'S-1-5-18','S-1-5-32-544') { throw 'Unexpected access to the installed files.' }
    }
}

function Test-AdminOwned([string]$path) {
    try {
        $acl = Get-Acl -LiteralPath $path
        return $acl.GetOwner([Security.Principal.SecurityIdentifier]).Value -eq 'S-1-5-32-544'
    } catch { return $false }
}

function Read-Json($path) {
    Get-Content -Raw -Encoding UTF8 -LiteralPath $path | ConvertFrom-Json
}

function Test-ObjectNotFound($ErrorRecord) {
    if (!$ErrorRecord) { return $false }
    if ($ErrorRecord.CategoryInfo -and $ErrorRecord.CategoryInfo.Category -eq [Management.Automation.ErrorCategory]::ObjectNotFound) { return $true }
    if ($ErrorRecord.Exception -is [System.Management.Automation.ItemNotFoundException]) { return $true }
    if ([string]$ErrorRecord.FullyQualifiedErrorId -match 'NotFound') { return $true }
    $false
}

function Get-RootTask {
    try { $tasks = @(Get-ScheduledTask -TaskPath '\' -TaskName $taskName -ErrorAction Stop) }
    catch { if (Test-ObjectNotFound $_) { return $null }; throw }
    if ($tasks.Count -eq 0) { return $null }
    if ($tasks.Count -ne 1) { throw "Expected exactly one scheduled task named '$taskName' at the root path." }
    return $tasks[0]
}

function Get-FirewallRules($Group) {
    try {
        if ($Group) { return @(Get-NetFirewallRule -PolicyStore PersistentStore -Group $Group -ErrorAction Stop) }
        return @(Get-NetFirewallRule -PolicyStore PersistentStore -ErrorAction Stop)
    } catch {
        if (Test-ObjectNotFound $_) { return @() }
        throw
    }
}

function Get-DohRegistration([string]$ServerAddress) {
    try { $rows = @(Get-DnsClientDohServerAddress -ServerAddress $ServerAddress -ErrorAction Stop) }
    catch { if (Test-ObjectNotFound $_) { return $null }; throw }
    if ($rows.Count -eq 0) { return $null }
    if ($rows.Count -ne 1) { throw "Multiple DoH registrations found for $ServerAddress." }
    return $rows[0]
}

function Get-NicNameServer([string]$nicKey) {
    $item = Get-ItemProperty -LiteralPath $nicKey -ErrorAction Stop
    $property = $item.PSObject.Properties['NameServer']
    if (!$property -or $null -eq $property.Value) { return '' }
    return [string]$property.Value
}

function Get-Wifi($cfg) {
    $wifi = @([Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces() | Where-Object {
        $_.Name -eq $cfg.wifiInterface -and $_.NetworkInterfaceType -eq 'Wireless80211'
    })
    if ($wifi.Count -ne 1) { throw 'Set wifiInterface to the exact Windows Wi-Fi adapter alias.' }
    $wifi[0]
}

function Resolve-Wifi($cfg) {
    if (!$cfg) { return $null }
    try { return Get-Wifi $cfg } catch { return $null }
}

function Check-Config($cfg) {
    if ($cfg.schemaVersion -ne $hostSchemaVersion) { throw 'Unsupported host.json schemaVersion.' }
    if (!$cfg.wifiInterface -or !$cfg.tunInterface -or $cfg.wifiInterface -eq $cfg.tunInterface -or
        ($cfg.wifiInterface + $cfg.tunInterface) -match '[*?\[\]\r\n]') { throw 'Invalid adapter aliases.' }
    $uri = [uri]$cfg.wifiDoh
    if ($uri.Scheme -ne 'https' -or $uri.UserInfo -or $uri.Fragment -or $uri.Query -or $uri.AbsolutePath -eq '/') { throw 'Invalid DoH template.' }
    if ($cfg.tunDns -ne '198.18.0.2' -or !@($cfg.wifiDns).Count) { throw 'Unexpected resolver configuration.' }
    foreach ($ip in $cfg.wifiDns) {
        if ([Net.IPAddress]::Parse($ip).AddressFamily -ne 'InterNetwork') { throw 'The WLAN DoH bootstrap requires IPv4 addresses.' }
    }
    if (!@($cfg.programs).Count) { throw 'Empty program inventory.' }
    foreach ($item in $cfg.programs) {
        $p = [string]$item.path
        if ($item.kind -notin 'file','tree' -or $p -notmatch '^[a-z]:\\.+' -or $p -match '[*?"<>|]' -or
            [IO.Path]::GetFullPath($p) -ne $p -or [IO.Path]::GetPathRoot($p) -eq $p) { throw 'Invalid local program path.' }
        if ($item.kind -eq 'file' -and [IO.Path]::GetExtension($p) -ne '.exe') { throw 'Expected an executable.' }
    }
}

function Get-Programs($cfg) {
    $paths = [Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
    foreach ($item in $cfg.programs) {
        if (!(Test-Path -LiteralPath $item.path)) { continue }
        $pending = [Collections.Generic.Stack[string]]::new()
        $pending.Push($item.path)
        while ($pending.Count) {
            $p = $pending.Pop()
            $attr = [IO.File]::GetAttributes($p)
            if ($attr -band [IO.FileAttributes]::ReparsePoint) { continue }
            if ($attr -band [IO.FileAttributes]::Directory) {
                if ($item.kind -ne 'tree') { throw "Expected an executable at $p." }
                foreach ($child in [IO.Directory]::EnumerateFileSystemEntries($p)) { $pending.Push($child) }
            } elseif ([IO.Path]::GetExtension($p) -eq '.exe') { [void]$paths.Add($p) }
        }
    }
    $paths | Sort-Object
}

function Get-ProgramRuleName([string]$group, [string]$programPath) {
    $hash = [Security.Cryptography.SHA256]::Create()
    try {
        $digest = [BitConverter]::ToString($hash.ComputeHash([Text.Encoding]::UTF8.GetBytes($programPath.ToLowerInvariant()))).Replace('-','')
        return "$group-$digest"
    } finally { $hash.Dispose() }
}

function Add-ProgramGuards($cfg, $group) {
    $existing = @{}
    foreach ($r in @(Get-FirewallRules $group)) {
        if ($r.Direction -ne 'Outbound' -or $r.Action -ne 'Block' -or $r.Enabled -ne 'True') { throw 'A managed rule was changed. Inspect the group before continuing.' }
        $existing[[string]$r.Name] = $r
    }
    $desired = [Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
    foreach ($p in @(Get-Programs $cfg)) {
        $name = Get-ProgramRuleName $group $p
        [void]$desired.Add($name)
        if (!$existing.ContainsKey($name)) {
            New-NetFirewallRule -PolicyStore PersistentStore -Name $name -DisplayName ('Selective TUN '+[IO.Path]::GetFileName($p)) -Group $group -Direction Outbound -Action Block -Profile Any -Program $p -InterfaceAlias $cfg.wifiInterface | Out-Null
        }
    }
    $programPattern = '^' + [regex]::Escape($group) + '-[0-9A-F]{64}$'
    foreach ($name in @($existing.Keys)) {
        if ($name -notmatch $programPattern) { continue }
        if (!$desired.Contains($name)) { $existing[$name] | Remove-NetFirewallRule }
    }
}

function Get-WifiIpv6Dns([int]$index) {
    try {
        $rows = @(Get-DnsClientServerAddress -InterfaceIndex $index -AddressFamily IPv6 -ErrorAction Stop)
        return @(foreach ($row in $rows) {
            foreach ($address in @($row.ServerAddresses)) {
                if ($null -ne $address -and ([string]$address).Trim().Length) { [string]$address }
            }
        })
    } catch {
        if (Test-ObjectNotFound $_) { return @() }
        throw
    }
}

function Test-WifiIpv6Doh($servers, [switch]$FailOnAutoUpgrade) {
    foreach ($address in @($servers)) {
        if (!$address) { continue }
        $doh6 = Get-DohRegistration (($address -split '%')[0])
        if ($doh6 -and $doh6.AutoUpgrade) {
            if ($FailOnAutoUpgrade) { throw 'Review the existing IPv6 DoH resolver before deploying this IPv4 DNS profile.' }
            Write-Warning ("Wi-Fi IPv6 DNS $address has DoH auto-upgrade enabled. Disable IPv6 DoH or validate this path.")
        }
    }
}

function Write-WifiIpv6DnsWarning($servers) {
    $list = @($servers | Where-Object { $_ })
    if (!$list.Count) { return }
    Write-Warning ("Wi-Fi has IPv6 DNS server(s) ({0}) that this tool does not change; while TUN is on Windows may still query them. Disable IPv6 DNS/DHCPv6 or validate the IPv6 path." -f ($list -join ', '))
}

function Test-PhysicalDoh($cfg, $wifi) {
    $address = @($wifi.GetIPProperties().UnicastAddresses | Where-Object {$_.Address.AddressFamily -eq 'InterNetwork'} | Select-Object -First 1)
    if (!$address.Count) { throw 'No IPv4 source address on this Wi-Fi adapter.' }
    $uri = [uri]$cfg.wifiDoh
    # DNS wire message for an A lookup of example.com, with transaction ID 0x1234.
    $query = [byte[]](18,52,1,0,0,1,0,0,0,0,0,0,7,101,120,97,109,112,108,101,3,99,111,109,0,0,1,0,1)
    $encoded = [Convert]::ToBase64String($query).TrimEnd('=').Replace('+','-').Replace('/','_')
    $tmp = [IO.Path]::GetTempFileName()
    try {
        foreach ($ip in $cfg.wifiDns) {
            $pin = '{0}:{1}:{2}' -f $uri.Host,$uri.Port,$ip
            & "$env:SystemRoot\System32\curl.exe" --noproxy "*" --interface $address[0].Address.ToString() --resolve $pin --silent --show-error --fail --max-time 8 --header 'Accept: application/dns-message' --output $tmp ($cfg.wifiDoh+'?dns='+$encoded)
            if ($LASTEXITCODE -ne 0) { throw "DoH over the physical WLAN failed for $ip." }
            $wire = [IO.File]::ReadAllBytes($tmp)
            if ($wire.Length -lt 29 -or $wire[0] -ne 18 -or $wire[1] -ne 52 -or !($wire[2] -band 128) -or ($wire[3] -band 15) -ne 0 -or ($wire[6] + $wire[7]) -eq 0) { throw "Invalid DNS reply from $ip." }
        }
    } finally { [IO.File]::Delete($tmp) }
}

function Test-ManagedTask($task) {
    if (!$task -or @($task.Actions).Count -ne 1) { return $false }
    $action = @($task.Actions)[0]
    if ([string]$action.Execute -ne $nativeShell) { return $false }
    $arguments = [string]$action.Arguments
    if ($arguments -notmatch '(?i)(^|\s)-Action\s+Run(\s|$)') { return $false }
    $needle = '"' + $installed + '"'
    $arguments.IndexOf($needle, [StringComparison]::OrdinalIgnoreCase) -ge 0
}

function Test-ManagedGroupName($group) {
    ([string]$group) -cmatch '^SelectiveTun-[0-9a-f]{32}$'
}

function Test-ManagedRuleName($rule, [string]$group) {
    $name = [string]$rule.Name
    return ($name -match ('^' + [regex]::Escape($group) + '-DNS-(UDP|TCP)$')) -or
           ($name -cmatch ('^' + [regex]::Escape($group) + '-[0-9A-F]{64}$'))
}

function Remove-ManagedFirewallGroups($preferredGroup) {
    $rules = @(Get-FirewallRules $null)
    $groups = [Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
    if ($preferredGroup) {
        if (Test-ManagedGroupName $preferredGroup) { [void]$groups.Add([string]$preferredGroup) }
        else { Write-Warning 'The recorded firewall group name is not a managed Selective TUN group; ignoring it.' }
    }
    foreach ($rule in $rules) {
        if (Test-ManagedGroupName $rule.Group) { [void]$groups.Add([string]$rule.Group) }
    }
    $ok = $true
    foreach ($group in $groups) {
        $members = @($rules | Where-Object { [string]$_.Group -eq $group })
        if (!$members.Count) { continue }
        $foreign = @($members | Where-Object { !(Test-ManagedRuleName $_ $group) })
        if ($foreign.Count) {
            Write-Warning ("Leaving firewall group '$group' in place because it contains rules not managed by this tool.")
            $ok = $false
            continue
        }
        $members | Remove-NetFirewallRule -ErrorAction Stop
        $remaining = @(Get-FirewallRules $group | Where-Object { [string]$_.Group -eq $group })
        if ($remaining.Count) { throw "Managed firewall rules remained in group '$group' after removal." }
    }
    return $ok
}

function Restore-Host($cfg, $state) {
    $errors = [Collections.Generic.List[string]]::new()
    $taskOk = $true
    $firewallOk = $true
    $dnsOk = $true
    $dohOk = $true
    try {
        $task = Get-RootTask
        if ($task) {
            if (Test-ManagedTask $task) {
                $current = Get-RootTask
                if ($current) {
                    if (!(Test-ManagedTask $current)) { throw 'The managed scheduled task changed before it could be stopped.' }
                    Stop-ScheduledTask -InputObject $current -ErrorAction Stop
                    $until = (Get-Now).AddSeconds(8)
                    while ($true) {
                        $latest = Get-RootTask
                        if (!$latest) { break }
                        if (!(Test-ManagedTask $latest)) { throw 'The managed scheduled task changed while stopping.' }
                        if ($latest.State -ne 'Running') { break }
                        if ((Get-Now) -ge $until) { throw 'The DNS worker is still active.' }
                        Start-Sleep -Milliseconds 150
                    }
                    $latest = Get-RootTask
                    if ($latest) {
                        if (!(Test-ManagedTask $latest)) { throw 'The managed scheduled task changed before it could be unregistered.' }
                        Unregister-ScheduledTask -InputObject $latest -Confirm:$false -ErrorAction Stop
                    }
                    if (Get-RootTask) { throw 'The managed scheduled task still exists after removal.' }
                }
            } else {
                Write-Warning 'Leaving a scheduled task with the managed name in place because it does not run the installed Selective TUN host script.'
            }
        }
    } catch {
        $taskOk = $false
        $message = 'Could not remove the managed scheduled task: ' + $_.Exception.Message
        $errors.Add($message)
        Write-Warning $message
    }
    $groupId = $null
    if ($state -and $state.group -and (Test-ManagedGroupName ([string]$state.group))) { $groupId = [string]$state.group }
    try { $firewallOk = [bool](Remove-ManagedFirewallGroups $groupId) }
    catch {
        $firewallOk = $false
        $message = 'Could not remove managed firewall rules: ' + $_.Exception.Message
        $errors.Add($message)
        Write-Warning $message
    }
    if (!$cfg -or !$state) {
        Write-Warning 'Host configuration or recovery state is unavailable; Wi-Fi DNS and DoH were left unchanged.'
    } else {
        try {
            Restore-Doh $cfg $state
            try { Clear-DnsClientCache } catch {}
        } catch {
            $dohOk = $false
            $message = 'Could not restore DoH registrations: ' + $_.Exception.Message
            $errors.Add($message)
            Write-Warning $message
        }
        $wifi = Resolve-Wifi $cfg
        if (!$wifi) {
            Write-Warning 'The original WLAN adapter is not present; Wi-Fi IPv4 DNS was left unchanged.'
        } elseif ([string]$wifi.Id -ne [string]$state.interfaceId) {
            Write-Warning 'The configured WLAN adapter was replaced; Wi-Fi IPv4 DNS was left unchanged.'
        } else {
            try {
                Restore-WifiDns $cfg $state $wifi
                try { Clear-DnsClientCache } catch {}
            } catch {
                $dnsOk = $false
                $message = 'Could not restore Wi-Fi IPv4 DNS: ' + $_.Exception.Message
                $errors.Add($message)
                Write-Warning $message
            }
        }
    }
    [pscustomobject]@{
        Success = ($taskOk -and $firewallOk -and $dnsOk -and $dohOk)
        TaskOk = $taskOk
        FirewallOk = $firewallOk
        DnsOk = $dnsOk
        DohOk = $dohOk
        Errors = @($errors)
    }
}

function Test-InstallRootSafe {
    $trusted = Get-ProgramFilesRoot
    $full = [IO.Path]::GetFullPath($installRoot)
    if ($full -ne (Join-Path $trusted 'SelectiveTunHost')) { return $false }
    if (!(Test-Path -LiteralPath $installRoot)) { return $false }
    $item = Get-Item -Force -LiteralPath $installRoot
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { return $false }
    return (Test-AdminOwned $installRoot)
}

function Remove-CreatedInstallRoot {
    $trusted = Get-ProgramFilesRoot
    $full = [IO.Path]::GetFullPath($installRoot)
    if ($full -ne (Join-Path $trusted 'SelectiveTunHost')) { throw 'Unexpected installation root.' }
    if (!(Test-Path -LiteralPath $installRoot)) { return }
    $item = Get-Item -Force -LiteralPath $installRoot
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Unexpected reparse point in the partial installation.' }
    $pending = [Collections.Generic.Stack[string]]::new()
    $pending.Push($full)
    while ($pending.Count) {
        $p = $pending.Pop()
        $attr = [IO.File]::GetAttributes($p)
        if ($attr -band [IO.FileAttributes]::ReparsePoint) { throw 'Unexpected reparse point in the partial installation.' }
        if ($attr -band [IO.FileAttributes]::ReadOnly) {
            [IO.File]::SetAttributes($p, [IO.FileAttributes](([int]$attr) -band (-bnot [int][IO.FileAttributes]::ReadOnly)))
        }
        if ($attr -band [IO.FileAttributes]::Directory) {
            foreach ($child in [IO.Directory]::EnumerateFileSystemEntries($p)) { $pending.Push($child) }
        }
    }
    Remove-Item -LiteralPath $full -Recurse -Force -ErrorAction Stop
}

function Invoke-Check($cfg) {
    $wifi = Get-Wifi $cfg
    Test-PhysicalDoh $cfg $wifi
    $registered = @(Get-Programs $cfg)
    if (!$registered.Count) { throw 'None of the registered executable paths exists on this computer.' }
    foreach ($item in @($cfg.programs | Where-Object {!(Test-Path -LiteralPath $_.path)})) {
        Write-Warning ('Review absent registration: '+$item.path)
    }
    $idx = $wifi.GetIPProperties().GetIPv4Properties().Index
    $v6 = @(Get-WifiIpv6Dns $idx)
    Test-WifiIpv6Doh -servers $v6
    Write-WifiIpv6DnsWarning -servers $v6
    Write-Output ("WLAN DoH reachable; {0} installed executable paths." -f $registered.Count)
}

function Invoke-Install($cfg) {
    Assert-Admin
    $wifi = Get-Wifi $cfg
    Test-PhysicalDoh $cfg $wifi
    $registered = @(Get-Programs $cfg)
    if (!$registered.Count) { throw 'None of the registered executable paths exists on this computer.' }
    foreach ($item in @($cfg.programs | Where-Object {!(Test-Path -LiteralPath $_.path)})) {
        Write-Warning ('Review absent registration: '+$item.path)
    }
    if ((Get-TunMode $cfg) -ne 'wifi') { throw 'For first installation, verify the physical DNS with TUN off, then enable the tested profile.' }
    if ((Test-Path -LiteralPath $installRoot) -or (Get-RootTask)) { throw 'A previous installation or a name collision exists. Inspect it before installing.' }
    $idx = $wifi.GetIPProperties().GetIPv4Properties().Index
    $row = Get-DnsClientServerAddress -InterfaceIndex $idx -AddressFamily IPv4
    $v6 = @(Get-WifiIpv6Dns $idx)
    Test-WifiIpv6Doh -servers $v6 -FailOnAutoUpgrade
    Write-WifiIpv6DnsWarning -servers $v6
    $nicKey = 'HKLM:\SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces\'+([guid]$wifi.Id).ToString('B')
    $static = -not [string]::IsNullOrWhiteSpace((Get-NicNameServer $nicKey))
    $doh = @(foreach ($ip in $cfg.wifiDns) {
        $d = Get-DohRegistration $ip
        @{ip=$ip;present=[bool]$d;template=[string]$d.DohTemplate;auto=[bool]$d.AutoUpgrade;fallback=[bool]$d.AllowFallbackToUdp}
    })
    $state = @{group=('SelectiveTun-'+[guid]::NewGuid().ToString('N'));interfaceId=$wifi.Id;static=$static;servers=@($row.ServerAddresses);doh=$doh}
    $createdRoot = $false
    $lock = $null
    try {
        $null = New-Item -ItemType Directory -Path $installRoot -ErrorAction Stop
        $createdRoot = $true
        $acl = [Security.AccessControl.DirectorySecurity]::new()
        $acl.SetAccessRuleProtection($true,$false)
        $acl.SetOwner([Security.Principal.SecurityIdentifier]::new('S-1-5-32-544'))
        foreach ($id in 'S-1-5-18','S-1-5-32-544') {
            $sid = [Security.Principal.SecurityIdentifier]::new($id)
            $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new($sid,'FullControl','ContainerInherit,ObjectInherit','None','Allow'))
        }
        Set-Acl -LiteralPath $installRoot -AclObject $acl
        Protect-FileOwner $installRoot
        [IO.File]::WriteAllText((Join-Path $installRoot 'host.json'),($cfg|ConvertTo-Json -Depth 8))
        [IO.File]::WriteAllText($stateFile,($state|ConvertTo-Json -Depth 8))
        $control = Join-Path $installRoot 'control.lock'
        [IO.File]::WriteAllText($control,'')
        foreach ($file in $stateFile,$control,(Join-Path $installRoot 'host.json')) { Protect-FileOwner $file }
        Copy-Item -LiteralPath $PSCommandPath -Destination $installed
        Protect-FileOwner $installed
        $lock = Enter-HostLock $state.group
        foreach ($ip in $cfg.wifiDns) { Set-Doh $ip $cfg.wifiDoh $true $false }
        Add-ProgramGuards $cfg $state.group
        foreach ($proto in 'UDP','TCP') {
            New-NetFirewallRule -PolicyStore PersistentStore -Name ($state.group+'-DNS-'+$proto) -DisplayName ('Selective TUN physical DNS '+$proto) -Group $state.group -Direction Outbound -Action Block -Profile Any -InterfaceAlias $cfg.wifiInterface -Protocol $proto -RemotePort 53,853 | Out-Null
        }
        Sync-Dns $cfg (Get-TunMode $cfg) $state.interfaceId
        $run = New-ScheduledTaskAction -Execute $nativeShell -Argument ('-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File "'+$installed+'" -Action Run')
        $user = New-ScheduledTaskPrincipal -UserId SYSTEM -LogonType ServiceAccount -RunLevel Highest
        $options = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -ExecutionTimeLimit ([timespan]::Zero) -RestartCount 50 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew
        Register-ScheduledTask -TaskName $taskName -Action $run -Trigger (New-ScheduledTaskTrigger -AtStartup) -Principal $user -Settings $options | Out-Null
        Start-ScheduledTask -TaskName $taskName
        Write-Output "Installed. Recovery state: $stateFile"
    } catch {
        $failure = $_
        if ($createdRoot -and (Test-Path -LiteralPath $installRoot)) {
            foreach ($pair in @(
                    @((Join-Path $installRoot 'host.json'), ($cfg|ConvertTo-Json -Depth 8)),
                    @($stateFile, ($state|ConvertTo-Json -Depth 8)),
                    @((Join-Path $installRoot 'control.lock'), ''))) {
                if (!(Test-Path -LiteralPath $pair[0])) {
                    try { [IO.File]::WriteAllText($pair[0], $pair[1]) } catch { Write-Warning ('Could not preserve rollback file: ' + $_.Exception.Message) }
                }
            }
            try { [IO.File]::WriteAllText((Join-Path $installRoot 'restoring'),'') } catch { Write-Warning ('Could not mark partial installation for rollback: ' + $_.Exception.Message) }
        }
        $restore = $null
        try { $restore = Restore-Host $cfg $state } catch { $restore = [pscustomobject]@{Success=$false;Errors=@($_.Exception.Message)}; Write-Warning ('Rollback cleanup failed: ' + $_.Exception.Message) }
        if ($lock) { try { $lock.Dispose() } catch {}; $lock = $null }
        if ($restore.Success -and $createdRoot -and (Test-Path -LiteralPath $installRoot)) {
            try { Remove-CreatedInstallRoot } catch { Write-Warning ('Could not remove partial installation directory: ' + $_.Exception.Message) }
        }
        if (!$restore.Success) { Write-Warning 'Rollback cleanup did not complete; kept installation directory and recovery state for inspection or Uninstall.' }
        throw $failure
    } finally { if ($lock) { $lock.Dispose() } }
}

function Invoke-Uninstall([int]$LockWaitMillis = 8000) {
    Assert-Admin
    $cfg = $null
    $state = $null
    $rootExists = Test-Path -LiteralPath $installRoot
    $rootSafe = $rootExists -and (Test-InstallRootSafe)
    if ($rootExists -and !$rootSafe) {
        Write-Warning 'The installation directory is not the trusted administrator-owned SelectiveTunHost folder; ignoring its configuration and recovery state.'
    } else {
        try { $cfg = Read-Json (Join-Path $installRoot 'host.json') } catch { Write-Warning ('Host configuration unavailable: ' + $_.Exception.Message) }
        try { $state = Read-Json $stateFile } catch { Write-Warning ('Recovery state unavailable: ' + $_.Exception.Message) }
    }
    $stateGroup = $null
    if ($state -and $state.group -and (Test-ManagedGroupName ([string]$state.group))) { $stateGroup = [string]$state.group }
    $lock = $null
    $result = $null
    try {
        if ($rootSafe) {
            $hasLockFile = Test-Path -LiteralPath (Join-Path $installRoot 'control.lock')
            if ($stateGroup) { $lock = Enter-HostLock $stateGroup -ForRestore -WaitMillis $LockWaitMillis }
            elseif ($hasLockFile) { $lock = Enter-RawLock -WaitMillis $LockWaitMillis }
            try { [IO.File]::WriteAllText((Join-Path $installRoot 'restoring'),'') } catch { Write-Warning ('Could not mark rollback: ' + $_.Exception.Message) }
        }
        $result = Restore-Host $cfg $state
    } finally {
        if ($lock) { $lock.Dispose() }
    }
    if (!$result -or !$result.Success) {
        $detail = ''
        if ($result -and @($result.Errors).Count) { $detail = ' ' + (@($result.Errors) -join '; ') }
        throw ('Uninstall cleanup did not complete; kept installation directory and recovery state for retry.' + $detail)
    }
    $archived = $null
    if (Test-Path -LiteralPath $installRoot) {
        if (Test-InstallRootSafe) {
            $trustedParent = Get-ProgramFilesRoot
            $full = [IO.Path]::GetFullPath($installRoot)
            $archive = Join-Path $trustedParent ('SelectiveTunHost-restored-'+[guid]::NewGuid().ToString('N'))
            if ([IO.Path]::GetDirectoryName($full) -ne $trustedParent) { throw 'Unexpected archive location.' }
            [IO.Directory]::Move($full,$archive)
            $archived = $archive
        } else {
            Write-Warning 'The installation directory is not the trusted administrator-owned SelectiveTunHost folder; it was left in place.'
        }
    }
    if ($archived) { Write-Output "Restored. Snapshot: $archived" }
    else { Write-Output 'Restored.' }
}

function Set-Doh($ip,$template,$auto,$fallback) {
    $opts = @{ServerAddress=$ip; DohTemplate=$template; AutoUpgrade=[bool]$auto; AllowFallbackToUdp=[bool]$fallback}
    if (Get-DohRegistration $ip) { Set-DnsClientDohServerAddress @opts -ErrorAction Stop }
    else { Add-DnsClientDohServerAddress @opts -ErrorAction Stop }
}

function Enter-HostLock([string]$group, [switch]$ForRestore, [int]$WaitMillis=8000) {
    $path = Join-Path $installRoot 'control.lock'
    $end = (Get-Now).AddMilliseconds($WaitMillis)
    do {
        try { $lock = [IO.File]::Open($path,'Open','ReadWrite','None') }
        catch [IO.IOException] {
            if ((Get-Now) -ge $end -or !(Test-Path -LiteralPath $stateFile)) { throw }
            Start-Sleep -Milliseconds 100
            continue
        }
        try {
            if ((Read-Json $stateFile).group -ne $group) { throw 'The installation has changed.' }
            if (!$ForRestore -and (Test-Path -LiteralPath (Join-Path $installRoot 'restoring'))) { throw 'Rollback in progress.' }
            return $lock
        } catch { $lock.Dispose(); throw }
    } while ($true)
}

function Enter-RawLock([int]$WaitMillis=8000) {
    $path = Join-Path $installRoot 'control.lock'
    if (!(Test-Path -LiteralPath $path)) { return $null }
    $end = (Get-Now).AddMilliseconds($WaitMillis)
    do {
        try { return [IO.File]::Open($path,'Open','ReadWrite','None') }
        catch [IO.IOException] {
            if ((Get-Now) -ge $end) { throw }
            Start-Sleep -Milliseconds 100
        }
    } while ($true)
}

function Get-TunMode($cfg) {
    $up = @([Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces() | Where-Object {
        $_.Name -eq $cfg.tunInterface -and $_.OperationalStatus -eq 'Up'
    })
    if ($up.Count) { return 'protected' }
    'wifi'
}

function Sync-Dns($cfg, $mode, $expectedId) {
    $nic = Get-Wifi $cfg
    if ($nic.Id -ne $expectedId) { throw 'The configured physical adapter was replaced.' }
    $idx = $nic.GetIPProperties().GetIPv4Properties().Index
    $want = if ($mode -eq 'protected') { @($cfg.tunDns) } else { @($cfg.wifiDns) }
    $row = Get-DnsClientServerAddress -InterfaceIndex $idx -AddressFamily IPv4
    if ((@($row.ServerAddresses) -join ',') -ne (@($want) -join ',')) {
        $row | Set-DnsClientServerAddress -ServerAddresses $want
        if ((@((Get-DnsClientServerAddress -InterfaceIndex $idx -AddressFamily IPv4).ServerAddresses) -join ',') -ne (@($want) -join ',')) { throw 'WLAN DNS did not switch.' }
        Clear-DnsClientCache
    }
}

function Restore-WifiDns($cfg, $state, $wifi) {
    $row = Get-DnsClientServerAddress -InterfaceIndex $wifi.GetIPProperties().GetIPv4Properties().Index -AddressFamily IPv4
    $current = @($row.ServerAddresses) -join ','
    if ($current -in @(([string]$cfg.tunDns),(@($cfg.wifiDns) -join ','))) {
        if ($state.static) { $row | Set-DnsClientServerAddress -ServerAddresses @($state.servers) }
        else { $row | Set-DnsClientServerAddress -ResetServerAddresses }
    } elseif ($current -ne (@($state.servers) -join ',')) { Write-Warning 'Keeping an independently edited WLAN DNS setting.' }
}

function Restore-Doh($cfg, $state) {
    foreach ($d in @($state.doh)) {
        if (!$d) { continue }
        $currentDoh = Get-DohRegistration ([string]$d.ip)
        if (!$currentDoh -or $currentDoh.DohTemplate -ne $cfg.wifiDoh -or !$currentDoh.AutoUpgrade -or $currentDoh.AllowFallbackToUdp) { continue }
        if ($d.present) {
            if ($currentDoh.DohTemplate -eq [string]$d.template -and [bool]$currentDoh.AutoUpgrade -eq [bool]$d.auto -and [bool]$currentDoh.AllowFallbackToUdp -eq [bool]$d.fallback) { continue }
            Set-Doh $d.ip $d.template $d.auto $d.fallback
        } else {
            Remove-DnsClientDohServerAddress -ServerAddress $d.ip -Confirm:$false -ErrorAction Stop
        }
    }
}

function Invoke-RunLoop($cfg, $state, [int]$MaxIterations = 0) {
    $lastMode = ''
    $lastDnsCheck = [datetime]::MinValue
    $nextGuardRefresh = [datetime]::MinValue
    $dnsInterval = [timespan]::FromSeconds(1)
    $guardInterval = [timespan]::FromMinutes(2)
    $iterations = 0
    while ($MaxIterations -le 0 -or $iterations -lt $MaxIterations) {
        $iterations++
        $now = Get-Now
        $mode = Get-TunMode $cfg
        $dnsDue = ($mode -ne $lastMode) -or (($now - $lastDnsCheck) -ge $dnsInterval)
        if ($dnsDue) {
            try {
                $lock = Enter-HostLock $state.group
                try {
                    $mode = Get-TunMode $cfg
                    $lastMode = $mode
                    Sync-Dns $cfg $mode $state.interfaceId
                    $lastDnsCheck = Get-Now
                } finally { $lock.Dispose() }
            } catch {
                Write-Warning ('Host DNS sync failed: ' + $_.Exception.Message)
                $lastDnsCheck = Get-Now
            }
        }
        if ($now -ge $nextGuardRefresh) {
            try {
                $lock = Enter-HostLock $state.group
                try {
                    Add-ProgramGuards $cfg $state.group
                    $nextGuardRefresh = (Get-Now).Add($guardInterval)
                } finally { $lock.Dispose() }
            } catch {
                Write-Warning ('Host program guard refresh failed: ' + $_.Exception.Message)
                $nextGuardRefresh = (Get-Now).Add([timespan]::FromSeconds(5))
            }
        }
        if ($MaxIterations -le 0 -or $iterations -lt $MaxIterations) { Start-Sleep -Milliseconds 500 }
    }
}

if ($MyInvocation.InvocationName -eq '.') { return }

if ($Action -eq 'Check') {
    if (!$Config) { throw 'Pass -Config with the generated host.json.' }
    $cfg = Read-Json $Config
    Check-Config $cfg
    Invoke-Check $cfg
    return
}
if ($Action -eq 'Install') {
    if (!$Config) { throw 'Pass -Config with the generated host.json.' }
    $cfg = Read-Json $Config
    Check-Config $cfg
    Invoke-Install $cfg
    return
}
if ($Action -eq 'Uninstall') {
    Invoke-Uninstall
    return
}
Assert-Admin
$cfg = Read-Json (Join-Path $installRoot 'host.json')
$state = Read-Json $stateFile
if ($Action -eq 'Sync') {
    $lock = Enter-HostLock $state.group
    try {
        Sync-Dns $cfg (Get-TunMode $cfg) $state.interfaceId
        Add-ProgramGuards $cfg $state.group
    } finally { $lock.Dispose() }
    return
}
if ($PSCommandPath -ne $installed) { throw 'Run the installed administrator-owned copy.' }
Invoke-RunLoop $cfg $state
