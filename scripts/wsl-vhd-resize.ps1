[CmdletBinding()]
param(
    [switch]$Apply,
    [string]$ConfigPath
)

$ErrorActionPreference = 'Stop'
$mutex = $null
$locked = $false

function Get-RegisteredDisk([string]$Distribution) {
    $registrations = @(
        Get-ChildItem 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Lxss' |
            ForEach-Object { Get-ItemProperty $_.PSPath } |
            Where-Object { $_.DistributionName -ceq $Distribution }
    )
    if ($registrations.Count -ne 1) {
        throw "Expected exactly one registered distribution named $Distribution."
    }
    $registration = $registrations[0]
    $vhd = Join-Path $registration.BasePath 'ext4.vhdx'
    if (-not (Test-Path -LiteralPath $vhd -PathType Leaf)) {
        throw "Could not find the expected WSL disk: $vhd"
    }
    $disk = Get-DiskImage -ImagePath $vhd -ErrorAction Stop
    $fileIdText = @(& fsutil.exe file queryfileid $vhd 2>&1) -join ' '
    if ($LASTEXITCODE -ne 0 -or $fileIdText -notmatch '0x[0-9a-fA-F]+') {
        throw "Could not verify the VHD file identity: $vhd"
    }
    if ($null -eq $disk.Size -or [long]$disk.Size -le 0) {
        throw "Could not determine VHD virtual size: $vhd"
    }
    return [PSCustomObject]@{
        Registration = [string]$registration.PSChildName
        Path = [string]$vhd
        FileId = $Matches[0]
        Size = [long]$disk.Size
    }
}

try {
    if (-not $ConfigPath) {
        $ConfigPath = Join-Path $PSScriptRoot '..\files\wsl\arch-wsl-storage.json'
    }
    # All configuration is read before a possible WSL shutdown.
    $config = Get-Content -LiteralPath $ConfigPath -Raw | ConvertFrom-Json
    $machine = [string]$config.machine
    $distribution = [string]$config.wsl.distribution
    $sizeText = [string]$config.wsl.virtual_size_gib
    $sizeGiB = [long]0
    if (-not $machine -or -not $distribution -or $sizeText -notmatch '^[1-9][0-9]*$' -or
        -not [long]::TryParse($sizeText, [ref]$sizeGiB) -or
        $sizeGiB -gt [math]::Floor([long]::MaxValue / 1GB)) {
        throw 'Invalid machine, distribution or WSL virtual_size_gib in storage config.'
    }
    if ([Environment]::MachineName -ine $machine) {
        throw "This config is for $machine, not $([Environment]::MachineName)."
    }

    $mutex = [System.Threading.Mutex]::new($false, "Local\dotfiles-wsl-vhd-$distribution")
    $locked = $mutex.WaitOne(0)
    if (-not $locked) { throw 'Another instance of the VHD resize helper is running.' }
    $before = Get-RegisteredDisk $distribution
    $expectedDrive = $config.wsl.windows_drive.ToUpperInvariant() + ':'
    if ([System.IO.Path]::GetPathRoot($before.Path) -ine ($expectedDrive + '\')) {
        throw "Registered VHD is not on configured Windows drive $expectedDrive."
    }
    $desiredBytes = $sizeGiB * 1GB
    Write-Output "Machine: $machine; distribution: $distribution"
    Write-Output "VHD: $($before.Path)"
    Write-Output "WSL virtual disk: actual $($before.Size) bytes; desired $desiredBytes bytes ($sizeGiB GiB)."
    $vhdFileSize = (Get-Item -LiteralPath $before.Path).Length
    $hostDrive = Get-PSDrive -Name $expectedDrive.TrimEnd(':') -ErrorAction Stop
    Write-Output "VHD file length: $vhdFileSize bytes; $expectedDrive free: $([math]::Round($hostDrive.Free / 1GB, 1)) GiB."
    $sparseStatus = @(& fsutil.exe sparse queryflag $before.Path 2>&1) -join ' '
    if ($LASTEXITCODE -eq 0) {
        Write-Output "VHD sparse attribute: $sparseStatus"
    } else {
        Write-Output 'VHD sparse attribute: unable to query'
    }
    Write-Output 'The virtual limit is not a reservation of physical Windows disk space.'

    if ($desiredBytes -lt $before.Size) {
        throw 'Refusing to shrink: this helper only supports documented WSL growth.'
    }
    if ($desiredBytes -eq $before.Size) {
        Write-Output 'WSL virtual disk already matches; nothing to do.'
        exit 0
    }
    $helpText = (& wsl.exe --help | ForEach-Object { "$_" -replace "`0", '' }) -join "`n"
    # Some WSL versions return a nonzero exit code for --help even on success.
    if ($helpText -notmatch '--manage' -or $helpText -notmatch '--resize') {
        throw 'This WSL installation does not advertise --manage --resize.'
    }
    $sizeArg = "${desiredBytes}B"
    Write-Output 'Plan: after stopping ALL WSL distributions:'
    Write-Output "  wsl.exe --manage $distribution --resize $sizeArg"
    if (-not $Apply) {
        Write-Output 'Preview only. Reading this script through the WSL network share may start WSL.'
        exit 0
    }

    Write-Warning 'Run this helper from native Windows PowerShell. Save ALL WSL work and verify your backups.'
    Write-Warning 'In another Windows terminal run: wsl.exe --shutdown. This stops ALL WSL distributions.'
    if ((Read-Host 'After WSL is stopped, type RESIZE to continue') -cne 'RESIZE') {
        throw 'Cancelled; nothing was resized.'
    }
    $running = @(& wsl.exe --list --running --quiet 2>&1 |
        ForEach-Object { ("$_" -replace "`0", '').Trim() } | Where-Object { $_ })
    if ($LASTEXITCODE -ne 0 -or $running.Count -ne 0 -or
        (Get-Process -Name vmmemWSL -ErrorAction SilentlyContinue)) {
        throw 'Could not confirm all WSL distributions and the WSL VM are stopped; no resize was attempted.'
    }
    $checked = Get-RegisteredDisk $distribution
    if ($checked.Registration -ne $before.Registration -or $checked.Path -ine $before.Path -or
        $checked.FileId -ne $before.FileId -or $checked.Size -ne $before.Size -or
        $desiredBytes -le $checked.Size) {
        throw 'VHD identity or size changed; no resize was attempted. Re-run the preview.'
    }
    $hostDrive = Get-PSDrive -Name $expectedDrive.TrimEnd(':') -ErrorAction Stop
    if ($hostDrive.Free -lt 1GB) {
        throw 'Less than 1 GiB is free on the configured Windows drive.'
    }
    if ($hostDrive.Free -lt ($desiredBytes - $checked.Size)) {
        Write-Warning 'The VHD grows dynamically; the requested virtual increase exceeds current host free space. Later writes may run out of Windows disk space.'
    }
    & wsl.exe --manage $distribution --resize $sizeArg
    if ($LASTEXITCODE -ne 0) { throw "WSL resize failed with exit code $LASTEXITCODE." }
    $after = Get-RegisteredDisk $distribution
    if ($after.Registration -ne $before.Registration -or $after.Path -ine $before.Path -or
        $after.FileId -ne $before.FileId -or $after.Size -ne $desiredBytes) {
        throw 'WSL returned success but the VHD identity or size could not be verified.'
    }
    Write-Output 'VHD growth verified. Reopen WSL and run mise run storage-status to verify the guest filesystem.'
} catch {
    [Console]::Error.WriteLine("wsl-vhd-resize: $($_.Exception.Message)")
    exit 1
} finally {
    if ($locked) { $mutex.ReleaseMutex() }
    if ($mutex) { $mutex.Dispose() }
}
