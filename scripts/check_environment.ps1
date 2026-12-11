param(
    [string]$OutputPath = "",
    [string]$ZemaxInstallDir = "",
    [string]$ZemaxDataDir = "",
    [switch]$DesktopChild
)

$ErrorActionPreference = "Stop"

if ($PSVersionTable.PSEdition -ne "Desktop") {
    $desktopPowerShell = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
    if (-not (Test-Path -LiteralPath $desktopPowerShell)) {
        throw "Windows PowerShell 5.1 was not found at $desktopPowerShell"
    }
    $arguments = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $PSCommandPath, "-DesktopChild")
    if ($OutputPath) { $arguments += @("-OutputPath", $OutputPath) }
    if ($ZemaxInstallDir) { $arguments += @("-ZemaxInstallDir", $ZemaxInstallDir) }
    if ($ZemaxDataDir) { $arguments += @("-ZemaxDataDir", $ZemaxDataDir) }
    & $desktopPowerShell @arguments
    exit $LASTEXITCODE
}

$projectRoot = Split-Path -Parent $PSScriptRoot
$localPathsFile = Join-Path $projectRoot "configs\local_paths.yaml"
if (Test-Path -LiteralPath $localPathsFile) {
    foreach ($line in Get-Content -LiteralPath $localPathsFile) {
        if (-not $ZemaxInstallDir -and $line -match '^\s*zemax_install_dir\s*:\s*["'']?([^"'']+?)["'']?\s*$') {
            $ZemaxInstallDir = $Matches[1].Trim()
        }
        if (-not $ZemaxDataDir -and $line -match '^\s*zemax_data_root\s*:\s*["'']?([^"'']+?)["'']?\s*$') {
            $ZemaxDataDir = $Matches[1].Trim()
        }
    }
}

$defaultInstall = if ($ZemaxInstallDir) { $ZemaxInstallDir } else { Join-Path $env:ProgramFiles "Ansys Zemax OpticStudio 2024 R1.00" }
$zemaxData = if ($ZemaxDataDir) { $ZemaxDataDir } else { Join-Path ([Environment]::GetFolderPath("MyDocuments")) "Zemax" }
if ($zemaxData.StartsWith("~/") -or $zemaxData.StartsWith("~\")) {
    $zemaxData = Join-Path $env:USERPROFILE $zemaxData.Substring(2)
}

$helper = Join-Path $zemaxData "ZOS-API\Libraries\ZOSAPI_NetHelper.dll"
$primaryDll = Join-Path $zemaxData "DLL\Diffractive\srg_user_defined_RCWA.dll"
$secondaryDll = Join-Path $zemaxData "DLL\Diffractive\srg_blaze_RCWA.dll"

$report = [ordered]@{
    timestamp = (Get-Date).ToString("o")
    powershell_edition = $PSVersionTable.PSEdition
    powershell_version = $PSVersionTable.PSVersion.ToString()
    zemax_install_dir = $defaultInstall
    zemax_data_root = $zemaxData
    net_helper_exists = Test-Path -LiteralPath $helper
    primary_dll_exists = Test-Path -LiteralPath $primaryDll
    secondary_dll_exists = Test-Path -LiteralPath $secondaryDll
    initialized = $false
    application_created = $false
    api_license_valid = $false
    license_status = $null
    zemax_directory = $null
    error = $null
}

$app = $null
try {
    Add-Type -Path $helper
    $report.initialized = [ZOSAPI_NetHelper.ZOSAPI_Initializer]::Initialize($defaultInstall)
    if (-not $report.initialized) {
        throw "ZOS-API initializer returned false"
    }
    $zemaxDirectory = [ZOSAPI_NetHelper.ZOSAPI_Initializer]::GetZemaxDirectory()
    $report.zemax_directory = $zemaxDirectory
    Add-Type -Path (Join-Path $zemaxDirectory "ZOSAPI_Interfaces.dll")
    Add-Type -Path (Join-Path $zemaxDirectory "ZOSAPI.dll")
    $connection = New-Object ZOSAPI.ZOSAPI_Connection
    $app = $connection.CreateNewApplication()
    $report.application_created = $null -ne $app
    if ($null -eq $app) {
        throw "CreateNewApplication returned null"
    }
    $report.api_license_valid = $app.IsValidLicenseForAPI
    $report.license_status = [string]$app.LicenseStatus
}
catch {
    $report.error = $_.Exception.Message
}
finally {
    if ($null -ne $app) {
        $app.CloseApplication()
    }
}

$json = $report | ConvertTo-Json -Depth 5
Write-Output $json

if ($OutputPath) {
    $resolvedOutput = if ([IO.Path]::IsPathRooted($OutputPath)) { $OutputPath } else { Join-Path $projectRoot $OutputPath }
    $parent = Split-Path -Parent $resolvedOutput
    if (-not (Test-Path -LiteralPath $parent)) {
        New-Item -ItemType Directory -Path $parent | Out-Null
    }
    [IO.File]::WriteAllText($resolvedOutput, $json, [Text.UTF8Encoding]::new($false))
}

if (-not $report.initialized -or -not $report.application_created -or -not $report.api_license_valid -or -not $report.primary_dll_exists) {
    exit 1
}
