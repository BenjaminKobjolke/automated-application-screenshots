# Stop the emulator of one AVD and leave every other emulator alone. Called by stop_emulator.bat.
param([Parameter(Mandatory = $true)][string]$Avd)

$ErrorActionPreference = 'Stop'
$timeoutSeconds = 60
# The closing part keeps Pixel_9 from matching Pixel_9_Demos.
$avdPattern = '(?:-avd\s+"?|\s"?@)' + [regex]::Escape($Avd) + '(?:["\s]|$)'

# Found by process, not by adb: an emulator stuck before Android starts is missing from adb.
function Get-AvdProcess {
    @(Get-CimInstance Win32_Process -Filter "Name LIKE 'qemu-system%' OR Name = 'emulator.exe'" |
        Where-Object { $_.CommandLine -match $avdPattern })
}

try {
    $running = Get-AvdProcess
    if (-not $running) {
        Write-Output "No running emulator for $Avd."
        exit 0
    }

    # Console ports are the even ones from 5554 to 5682; adb names the device after that port.
    $port = Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue |
        Where-Object {
            $_.OwningProcess -in $running.ProcessId -and
            $_.LocalPort -ge 5554 -and $_.LocalPort -le 5682 -and $_.LocalPort % 2 -eq 0
        } | Select-Object -First 1 -ExpandProperty LocalPort
    if ($port) {
        Write-Output "Stopping $Avd (emulator-$port) ..."
        & $env:ADB -s "emulator-$port" emu kill | Out-Null
        $deadline = (Get-Date).AddSeconds($timeoutSeconds)
        while ((Get-AvdProcess) -and (Get-Date) -lt $deadline) { Start-Sleep -Seconds 1 }
    }

    # A hung emulator ignores the request, or never opened its console port.
    foreach ($process in Get-AvdProcess) {
        Write-Output "Ending hung process $($process.ProcessId) of $Avd ..."
        Stop-Process -Id $process.ProcessId -Force -ErrorAction SilentlyContinue
    }
    Start-Sleep -Seconds 1
    if (Get-AvdProcess) {
        Write-Output "ERROR: $Avd is still running."
        exit 1
    }
    Write-Output "Stopped $Avd."
    exit 0
} catch {
    Write-Output "ERROR: could not stop ${Avd}: $_"
    exit 1
}
