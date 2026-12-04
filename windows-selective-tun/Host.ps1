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
$nativeShell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'

function Assert-Admin {
    $who = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
    if (!$who.IsInRole([Security.Principal.WindowsBuiltinRole]::Administrator)) { throw 'Run this action as an administrator.' }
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

function Read-Json($path) {
    Get-Content -Raw -Encoding UTF8 -LiteralPath $path | ConvertFrom-Json
}

function Get-Wifi($cfg) {
    $wifi = @([Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces() | Where-Object {
        $_.Name -eq $cfg.wifiInterface -and $_.NetworkInterfaceType -eq 'Wireless80211'
    })
    if ($wifi.Count -ne 1) { throw 'Set wifiInterface to the exact Windows Wi-Fi adapter alias.' }
    $wifi[0]
}

function Check-Config($cfg) {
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

function Add-ProgramGuards($cfg, $group) {
    $existing = @{}
    foreach ($r in @(Get-NetFirewallRule -PolicyStore PersistentStore -Group $group -ErrorAction SilentlyContinue)) {
        if ($r.Direction -ne 'Outbound' -or $r.Action -ne 'Block' -or $r.Enabled -ne 'True') { throw 'A managed rule was changed. Inspect the group before continuing.' }
        $existing[$r.Name] = $true
    }
    $hash = [Security.Cryptography.SHA256]::Create()
    try {
        foreach ($p in @(Get-Programs $cfg)) {
            $digest = [BitConverter]::ToString($hash.ComputeHash([Text.Encoding]::UTF8.GetBytes($p.ToLowerInvariant()))).Replace('-','')
            $name = "$group-$digest"
            if (!$existing.ContainsKey($name)) {
                New-NetFirewallRule -PolicyStore PersistentStore -Name $name -DisplayName ('Selective TUN '+[IO.Path]::GetFileName($p)) -Group $group -Direction Outbound -Action Block -Profile Any -Program $p -InterfaceAlias $cfg.wifiInterface | Out-Null
            }
        }
    } finally { $hash.Dispose() }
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

function Set-Doh($ip,$template,$auto,$fallback) {
    $opts = @{ServerAddress=$ip; DohTemplate=$template; AutoUpgrade=[bool]$auto; AllowFallbackToUdp=[bool]$fallback}
    if (Get-DnsClientDohServerAddress -ServerAddress $ip -ErrorAction SilentlyContinue) { Set-DnsClientDohServerAddress @opts }
    else { Add-DnsClientDohServerAddress @opts }
}

function Enter-HostLock([string]$group, [switch]$ForRestore, [int]$WaitMillis=8000) {
    $path = Join-Path $installRoot 'control.lock'
    $end = [datetime]::UtcNow.AddMilliseconds($WaitMillis)
    do {
        try { $lock = [IO.File]::Open($path,'Open','ReadWrite','None') }
        catch [IO.IOException] {
            if ([datetime]::UtcNow -ge $end -or !(Test-Path -LiteralPath $stateFile)) { throw }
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

function Restore-Host($cfg,$state) {
    $nic = Get-Wifi $cfg
    if ($nic.Id -ne $state.interfaceId) { throw 'The original WLAN adapter has been replaced.' }
    $task = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
    if ($task) {
        if ($task.Actions.Count -ne 1 -or $task.Actions[0].Execute -ne $nativeShell -or !$task.Actions[0].Arguments.Contains($installed)) { throw 'An unrelated task has the same name.' }
        Stop-ScheduledTask -InputObject $task -ErrorAction SilentlyContinue
        $until = [datetime]::UtcNow.AddSeconds(8)
        while ((Get-ScheduledTask -TaskName $taskName).State -eq 'Running' -and [datetime]::UtcNow -lt $until) { Start-Sleep -Milliseconds 150 }
        if ((Get-ScheduledTask -TaskName $taskName).State -eq 'Running') { throw 'The DNS worker is still active.' }
        Unregister-ScheduledTask -InputObject $task -Confirm:$false
    }
    $row = Get-DnsClientServerAddress -InterfaceIndex $nic.GetIPProperties().GetIPv4Properties().Index -AddressFamily IPv4
    $current = @($row.ServerAddresses) -join ','
    if ($current -in @(([string]$cfg.tunDns),(@($cfg.wifiDns) -join ','))) {
        if ($state.static) { $row | Set-DnsClientServerAddress -ServerAddresses @($state.servers) }
        else { $row | Set-DnsClientServerAddress -ResetServerAddresses }
    } elseif ($current -ne (@($state.servers) -join ',')) { Write-Warning 'Keeping an independently edited WLAN DNS setting.' }
    foreach ($d in $state.doh) {
        $currentDoh = Get-DnsClientDohServerAddress -ServerAddress $d.ip -ErrorAction SilentlyContinue
        if (!$currentDoh -or $currentDoh.DohTemplate -ne $cfg.wifiDoh -or !$currentDoh.AutoUpgrade -or $currentDoh.AllowFallbackToUdp) { continue }
        if ($d.present) { Set-Doh $d.ip $d.template $d.auto $d.fallback }
        else { Remove-DnsClientDohServerAddress -ServerAddress $d.ip -Confirm:$false }
    }
    Get-NetFirewallRule -PolicyStore PersistentStore -Group $state.group -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    Clear-DnsClientCache
}

if ($MyInvocation.InvocationName -eq '.') { return }

if ($Action -in 'Install','Check') {
    if (!$Config) { throw 'Pass -Config with the generated host.json.' }
    $cfg = Read-Json $Config
    Check-Config $cfg
    $wifi = Get-Wifi $cfg
    Test-PhysicalDoh $cfg $wifi
    $registered = @(Get-Programs $cfg)
    if (!$registered.Count) { throw 'None of the registered executable paths exists on this computer.' }
    $missing = @($cfg.programs | Where-Object {!(Test-Path -LiteralPath $_.path)})
    foreach ($item in $missing) { Write-Warning ('Review absent registration: '+$item.path) }
    if ($Action -eq 'Check') { Write-Output ("WLAN DoH reachable; {0} installed executable paths." -f $registered.Count);return }
    Assert-Admin
    if ((Get-TunMode $cfg) -ne 'wifi') { throw 'For first installation, verify the physical DNS with TUN off, then enable the tested profile.' }
    if ((Test-Path -LiteralPath $installRoot) -or (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue)) { throw 'A previous installation or a name collision exists. Inspect it before installing.' }
    $idx = $wifi.GetIPProperties().GetIPv4Properties().Index
    $row = Get-DnsClientServerAddress -InterfaceIndex $idx -AddressFamily IPv4
    $v6 = @((Get-DnsClientServerAddress -InterfaceIndex $idx -AddressFamily IPv6).ServerAddresses)
    foreach ($address in $v6) {
        $dns6 = Get-DnsClientDohServerAddress -ServerAddress (($address -split '%')[0]) -ErrorAction SilentlyContinue
        if ($dns6.AutoUpgrade) { throw 'Review the existing IPv6 DoH resolver before deploying this IPv4 DNS profile.' }
    }
    $nicKey = 'HKLM:\SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces\'+([guid]$wifi.Id).ToString('B')
    $static = ![string]::IsNullOrWhiteSpace([string](Get-ItemPropertyValue -LiteralPath $nicKey -Name NameServer -ErrorAction SilentlyContinue))
    $doh = @(foreach ($ip in $cfg.wifiDns) {
        $d = Get-DnsClientDohServerAddress -ServerAddress $ip -ErrorAction SilentlyContinue
        @{ip=$ip;present=[bool]$d;template=[string]$d.DohTemplate;auto=[bool]$d.AutoUpgrade;fallback=[bool]$d.AllowFallbackToUdp}
    })
    $state = @{group=('SelectiveTun-'+[guid]::NewGuid().ToString('N'));interfaceId=$wifi.Id;static=$static;servers=@($row.ServerAddresses);doh=$doh}
    $null = New-Item -ItemType Directory -Path $installRoot -ErrorAction Stop
    $acl = [Security.AccessControl.DirectorySecurity]::new()
    $acl.SetAccessRuleProtection($true,$false)
    $acl.SetOwner([Security.Principal.SecurityIdentifier]::new('S-1-5-32-544'))
    foreach ($id in 'S-1-5-18','S-1-5-32-544') {
        $sid = [Security.Principal.SecurityIdentifier]::new($id)
        $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new($sid,'FullControl','ContainerInherit,ObjectInherit','None','Allow'))
    }
    Set-Acl -LiteralPath $installRoot -AclObject $acl
    Protect-FileOwner $installRoot
    Copy-Item -LiteralPath $PSCommandPath -Destination $installed
    [IO.File]::WriteAllText((Join-Path $installRoot 'host.json'),($cfg|ConvertTo-Json -Depth 8))
    [IO.File]::WriteAllText($stateFile,($state|ConvertTo-Json -Depth 8))
    $control = Join-Path $installRoot 'control.lock'
    [IO.File]::WriteAllText($control,'')
    foreach ($file in $installed,$stateFile,$control,(Join-Path $installRoot 'host.json')) { Protect-FileOwner $file }
    $lock = Enter-HostLock $state.group
    try {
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
        [IO.File]::WriteAllText((Join-Path $installRoot 'restoring'),'')
        Restore-Host $cfg $state
        throw
    } finally { $lock.Dispose() }
    return
}

Assert-Admin
$cfg = Read-Json (Join-Path $installRoot 'host.json')
$state = Read-Json $stateFile
if ($Action -eq 'Uninstall') {
    $lock = Enter-HostLock $state.group -ForRestore
    try {
        if ((Get-Wifi $cfg).Id -ne $state.interfaceId) { throw 'The original WLAN adapter has been replaced.' }
        [IO.File]::WriteAllText((Join-Path $installRoot 'restoring'),'')
        Restore-Host $cfg $state
    } finally { $lock.Dispose() }
    # Keep the last snapshot and the script for review. Release the fixed install name.
    $archive = Join-Path ([IO.Path]::GetDirectoryName($installRoot)) ('SelectiveTunHost-restored-'+[guid]::NewGuid().ToString('N'))
    $trustedParent = [IO.Path]::GetFullPath([Environment]::GetFolderPath('ProgramFiles'))
    if ([IO.Path]::GetDirectoryName([IO.Path]::GetFullPath($archive)) -ne $trustedParent -or
        [IO.Path]::GetFullPath($installRoot) -ne (Join-Path $trustedParent 'SelectiveTunHost') -or
        ((Get-Item -LiteralPath $installRoot).Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'Unexpected archive location.' }
    [IO.Directory]::Move($installRoot,$archive)
    Write-Output "Restored. Snapshot: $archive"
    return
}
if ($Action -eq 'Sync') {
    $lock = Enter-HostLock $state.group
    try {
        Sync-Dns $cfg (Get-TunMode $cfg) $state.interfaceId
        Add-ProgramGuards $cfg $state.group
    } finally { $lock.Dispose() }
    return
}
if ($PSCommandPath -ne $installed) { throw 'Run the installed administrator-owned copy.' }
$last = ''
$refreshAt = [datetime]::MinValue
while ($true) {
    $mode = Get-TunMode $cfg
    $due = [datetime]::UtcNow -ge $refreshAt
    if ($mode -ne $last -or $due) {
        $lock = Enter-HostLock $state.group
        try {
            $mode = Get-TunMode $cfg
            Sync-Dns $cfg $mode $state.interfaceId
            $last = $mode
            if ($due) {
                Add-ProgramGuards $cfg $state.group
                $refreshAt = [datetime]::UtcNow.AddMinutes(2)
            }
        } finally { $lock.Dispose() }
    }
    Start-Sleep -Milliseconds 500
}
