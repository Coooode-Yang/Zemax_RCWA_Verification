param(
    [Parameter(Mandatory = $true)][string]$InputJson
)

$ErrorActionPreference = "Stop"
$request = Get-Content -LiteralPath $InputJson -Raw | ConvertFrom-Json
$root = Split-Path -Parent $PSScriptRoot
$installDir = [string]$request.zemax_install_dir
$zemaxData = [string]$request.zemax_data_root
$helper = Join-Path $zemaxData "ZOS-API\Libraries\ZOSAPI_NetHelper.dll"
$dllLog = Join-Path $zemaxData "DLL\Diffractive\srg_user_defined_RCWA_log.txt"
$userFile = [string]$request.user_grating_file
$segmentCsv = [string]$request.segment_csv
$metadataJson = [string]$request.metadata_json
$zrdDirectory = [string]$request.zrd_directory
$templateFile = [string]$request.template_file
$traceToken = [string]$request.trace_token
$fileNumber = [int]$request.file_number
$order = [int]$request.fourier_max_order
$sourceObjectId = 2
$gratingObjectId = 1

foreach ($directory in @((Split-Path -Parent $segmentCsv), (Split-Path -Parent $metadataJson), $zrdDirectory, (Split-Path -Parent $userFile))) {
    if (-not (Test-Path -LiteralPath $directory)) { New-Item -ItemType Directory -Path $directory -Force | Out-Null }
}
[IO.Directory]::CreateDirectory($zrdDirectory) | Out-Null
Write-Output ("HOST zrd_directory={0} exists={1}" -f $zrdDirectory, (Test-Path -LiteralPath $zrdDirectory))

$segments = New-Object System.Collections.Generic.List[object]
$traceRecords = New-Object System.Collections.Generic.List[object]
$app = $null
$connection = $null
$system = $null

try {
    [Reflection.Assembly]::LoadFrom((Join-Path $installDir "ZOSAPI_NetHelper.dll")) | Out-Null
    if (-not [ZOSAPI_NetHelper.ZOSAPI_Initializer]::Initialize($installDir)) { throw "ZOS-API initialization returned false" }
    $zemaxDirectory = [ZOSAPI_NetHelper.ZOSAPI_Initializer]::GetZemaxDirectory()
    [Reflection.Assembly]::LoadFrom((Join-Path $zemaxDirectory "ZOSAPI_Interfaces.dll")) | Out-Null
    [Reflection.Assembly]::LoadFrom((Join-Path $zemaxDirectory "ZOSAPI.dll")) | Out-Null
    $connection = New-Object ZOSAPI.ZOSAPI_Connection
    $app = $connection.CreateNewApplication()
    if ($null -eq $app) { throw "CreateNewApplication returned null" }
    if (-not $app.IsValidLicenseForAPI) { throw "Invalid ZOS-API license: $($app.LicenseStatus)" }
    $system = $app.CreateNewSystem([ZOSAPI.SystemType]::NonSequential)
    $loadedTemplate = $false
    if (-not [string]::IsNullOrWhiteSpace($templateFile) -and (Test-Path -LiteralPath $templateFile)) {
        $system.LoadFile($templateFile, $false) | Out-Null
        $loadedTemplate = $true
    }
    $nce = $system.NCE
    if (-not $loadedTemplate) {
        # The API cannot persist FileName1 when a UDO is created from a blank
        # NSC system on this OpticStudio build. Keep the fallback for diagnosis
        # but require the reproducible project-local template for production.
        $nce.InsertNewObjectAt(1) | Out-Null
        $nce.InsertNewObjectAt(2) | Out-Null
        $source = $nce.GetObjectAt($sourceObjectId)
        $grating = $nce.GetObjectAt($gratingObjectId)
        $source.ChangeType($source.GetObjectTypeSettings([ZOSAPI.Editors.NCE.ObjectType]::SourceRay)) | Out-Null
        $udSettings = $grating.GetObjectTypeSettings([ZOSAPI.Editors.NCE.ObjectType]::UserDefinedObject)
        $udSettings.FileName1 = "DiffractionGrating.DLL"
        $grating.ChangeType($udSettings) | Out-Null
        $source.ObjectData.NumberOfLayoutRays = 1
        $source.ObjectData.NumberOfAnalysisRays = 1
        $source.ObjectData.Power = 1.0
        $source.ObjectData.WaveNumber = 1
        $source.SourcesData.RandomPolarization = $false
        $source.SourcesData.Jx = 0.0
        $source.SourcesData.Jy = 1.0
        $source.SourcesData.XPhase = 0.0
        $source.SourcesData.YPhase = 0.0
        $grating.GetObjectCell([ZOSAPI.Editors.NCE.ObjectColumn]::Par1).DoubleValue = 10.0
        $grating.GetObjectCell([ZOSAPI.Editors.NCE.ObjectColumn]::Par2).DoubleValue = 10.0
        $grating.GetObjectCell([ZOSAPI.Editors.NCE.ObjectColumn]::Par3).DoubleValue = 0.01
    }
    else {
        $grating = $nce.GetObjectAt($gratingObjectId)
        $source = $nce.GetObjectAt($sourceObjectId)
    }
    if ($null -eq $source -or $null -eq $grating) { throw "NSC template must contain grating object 1 and source object 2" }
    $sourceType = [string]$request.source_type
    if ($loadedTemplate -and $sourceType.ToLowerInvariant() -eq "source_ray") {
        # A compatible UDO template is needed for the grating DLL binding, but
        # the source object can still be changed after loading.  Explicitly
        # rewrite all SourceRay direction/Jones fields in this branch; the
        # earlier rectangle-only path did not do so.
        $source.ChangeType($source.GetObjectTypeSettings([ZOSAPI.Editors.NCE.ObjectType]::SourceRay)) | Out-Null
        if ($null -ne $request.source_tilt_y) {
            $source.TiltAboutY = [double]$request.source_tilt_y
        }
    }
    $source.ObjectData.NumberOfLayoutRays = 1
    $source.ObjectData.NumberOfAnalysisRays = 1
    $source.ObjectData.Power = 1.0
    $source.ObjectData.WaveNumber = 1
    $source.SourcesData.RandomPolarization = $false
    $source.SourcesData.Jx = 0.0
    $source.SourcesData.Jy = 1.0
    $source.SourcesData.XPhase = 0.0
    $source.SourcesData.YPhase = 0.0
    $source.SourcesData.ReverseRays = $false
    $grating.XPosition = 0.0
    $grating.YPosition = 0.0
    $grating.ZPosition = 0.0
    $grating.Material = "1.50,0.0"
    if ($loadedTemplate -and $sourceType.ToLowerInvariant() -eq "source_ray") {
        $source.ObjectData.XCosine = [double]$request.incidence_l
        $source.ObjectData.YCosine = 0.0
        $source.ObjectData.ZCosine = -[double]$request.incidence_n
    }
    elseif ($loadedTemplate) {
        $source.ObjectData.XHalfWidth = 0.0
        $source.ObjectData.YHalfWidth = 0.0
        $source.TiltAboutX = 0.0
        $source.TiltAboutZ = 0.0
        $grating.TiltAboutX = 180.0
    }

    $diffraction = $grating.DiffractionData
    $diffraction.Split = [ZOSAPI.Editors.NCE.DiffractionSplitType]::SplitByDLL
    $diffraction.DLL = "srg_user_defined_RCWA.dll"
    $diffraction.StartOrder = -$order
    $diffraction.StopOrder = $order
    $diffraction.SetReflectParameterValue(1, [double]$order) | Out-Null
    $diffraction.SetTransmitParameterValue(1, [double]$order) | Out-Null
    $diffraction.SetReflectParameterValue(3, 0.0) | Out-Null
    $diffraction.SetTransmitParameterValue(3, 0.0) | Out-Null
    $diffraction.SetReflectParameterValue(4, 0.0) | Out-Null
    $diffraction.SetTransmitParameterValue(4, 0.0) | Out-Null
    $diffraction.SetReflectParameterValue(5, 0.0) | Out-Null
    $diffraction.SetTransmitParameterValue(5, 0.0) | Out-Null
    # Test Mode remains zero in production; Interpolation and Stochastic mode
    # are also explicitly zero below.
    $diffraction.SetReflectParameterValue(6, 0.0) | Out-Null
    $diffraction.SetTransmitParameterValue(6, 0.0) | Out-Null
    $diffraction.SetReflectParameterValue(7, 0.0) | Out-Null
    $diffraction.SetTransmitParameterValue(7, 0.0) | Out-Null
    $diffraction.SetReflectParameterValue(8, 0.0) | Out-Null
    $diffraction.SetTransmitParameterValue(8, 0.0) | Out-Null
    # The API exposes the common +Period/-Freq parameter at zero-based index
    # 0, before the named user-DLL parameters. It must be set explicitly;
    # otherwise this DLL build retains its default 4-um period.
    $diffraction.SetReflectParameterValue(0, [double]$request.period_um) | Out-Null
    $diffraction.SetTransmitParameterValue(0, [double]$request.period_um) | Out-Null
    # A new unsaved NSC system has no deterministic base directory for ZRD
    # output. Save a scratch-only template so the basename is resolved beside
    # the request-specific evidence files.
    $systemFile = Join-Path $zrdDirectory ("{0}.zos" -f $traceToken)
    $system.SaveAs($systemFile) | Out-Null

    foreach ($profile in $request.profiles) {
        $wl = [double]$profile.wavelength_nm
        [IO.File]::WriteAllText($userFile, [string]$profile.user_grating_text, [Text.UTF8Encoding]::new($false))
        $system.SystemData.Wavelengths.GetWavelength(1).Wavelength = $wl / 1000.0
        if (-not $loadedTemplate) {
            $source.ObjectData.XCosine = [double]$request.incidence_l
            $source.ObjectData.YCosine = 0.0
            $source.ObjectData.ZCosine = [double]$request.incidence_n
        }
        elseif ($sourceType.ToLowerInvariant() -eq "source_ray") {
            # SourceRay carries the requested incoming direction directly.
            # The template UDO remains bound because only the source object is
            # changed after the template has been loaded.
        }
        else {
            # The template uses a rectangle source because the API-created
            # SourceRay does not persist the DiffractionGrating UDO binding.
            # TiltY=180-inc gives the exact requested incoming (+l,0,-n)
            # direction while retaining the requested Jones vector.
            $source.TiltAboutY = 180.0 - [double]$request.incidence_angle_deg
        }
        # Negative file number is the documented reload trigger. The result
        # of this trace is retained, then the setting is restored to positive.
        $diffraction.SetReflectParameterValue(2, -[double]$fileNumber) | Out-Null
        $diffraction.SetTransmitParameterValue(2, -[double]$fileNumber) | Out-Null
        # SaveRaysFile is a ray-database path, not a Zemax system-file path.
        # Keep the documented .ZRD suffix so OpenRayDatabaseReader can consume
        # the same file after the trace has fully stopped.
        $zrdPath = Join-Path $zrdDirectory ("{0}_{1:0.###}.ZRD" -f $traceToken, $wl)
        $trace = $system.Tools.OpenNSCRayTrace()
        $trace.ClearDetectors(0)
        $trace.SplitNSCRays = $true
        $trace.ScatterNSCRays = $false
        $trace.UsePolarization = $true
        $trace.IgnoreErrors = $true
        $trace.SaveRays = $true
        $trace.SavePaths = $false
        $trace.ZRDFormat = [ZOSAPI.Tools.RayTrace.ZRDFormatType]::UncompressedFullData
        # ZOS-API 2024 R1 accepts only a basename for SaveRaysFile; changing
        # the host working directory makes the resulting ZRD deterministic.
        $oldLocation = Get-Location
        Set-Location -LiteralPath $zrdDirectory
        $trace.SaveRaysFile = [IO.Path]::GetFileName($zrdPath)
        $trace.RunAndWaitForCompletion() | Out-Null
        # On this OpticStudio build RunAndWaitForCompletion can return while
        # the native ray-trace worker is still shutting down. Do not open a
        # reader until IsRunning is false; otherwise the API reports the
        # misleading "Input settings are invalid" error.
        $waitStarted = Get-Date
        while ($trace.IsRunning -and (((Get-Date) - $waitStarted).TotalSeconds -lt 120)) {
            Start-Sleep -Milliseconds 100
        }
        if ($trace.IsRunning) { throw "NSC ray trace did not stop within 120 seconds at wavelength $wl nm" }
        try { $trace.WaitForCompletion() | Out-Null } catch { }
        Start-Sleep -Milliseconds 250
        Set-Location -LiteralPath $oldLocation
        Write-Output ("TRACE wl={0} valid={1} running={2} succeeded={3} status={4} energy={5} error={6} save={7} exists={8}" -f $wl, $trace.IsValid, $trace.IsRunning, $trace.Succeeded, $trace.Status, $trace.GetTotalRayEnergy(), $trace.ErrorMessage, $trace.SaveRaysFile, (Test-Path -LiteralPath $zrdPath))
        $trace.Close() | Out-Null
        $diffraction.SetReflectParameterValue(2, [double]$fileNumber) | Out-Null
        $diffraction.SetTransmitParameterValue(2, [double]$fileNumber) | Out-Null

        $reader = $system.Tools.OpenRayDatabaseReader()
        $reader.ZRDFile = $zrdPath
        $reader.RunAndWaitForCompletion()
        if (-not $reader.Succeeded) { throw "ZRD reader failed at wavelength $wl nm: $($reader.ErrorMessage)" }
        $zrd = $reader.GetResults()
        [int]$rayNumber = 0; [int]$waveIndex = 0; [double]$wlUm = 0; [int]$numSegments = 0
        $hasRay = $zrd.ReadNextResult([ref]$rayNumber, [ref]$waveIndex, [ref]$wlUm, [ref]$numSegments)
        $rayCount = 0
        while ($hasRay) {
            $rayCount++
            [int]$segmentLevel = 0; [int]$segmentParent = 0; [int]$hitObj = 0; [int]$hitFace = 0; [int]$insideOf = 0
            $status = [ZOSAPI.Tools.RayTrace.RayStatus]::Parent
            [double]$x = 0; [double]$y = 0; [double]$z = 0; [double]$l = 0; [double]$m = 0; [double]$n = 0
            [double]$exr = 0; [double]$exi = 0; [double]$eyr = 0; [double]$eyi = 0; [double]$ezr = 0; [double]$ezi = 0
            [double]$intensity = 0; [double]$pathLength = 0; [int]$xybin = 0; [int]$lmbin = 0
            [double]$xNorm = 0; [double]$yNorm = 0; [double]$zNorm = 0; [double]$index = 0; [double]$startingPhase = 0; [double]$phaseOf = 0; [double]$phaseAt = 0
            $hasSegment = $zrd.ReadNextSegmentFull([ref]$segmentLevel, [ref]$segmentParent, [ref]$hitObj, [ref]$hitFace, [ref]$insideOf, [ref]$status,
                [ref]$x, [ref]$y, [ref]$z, [ref]$l, [ref]$m, [ref]$n, [ref]$exr, [ref]$exi, [ref]$eyr, [ref]$eyi, [ref]$ezr, [ref]$ezi,
                [ref]$intensity, [ref]$pathLength, [ref]$xybin, [ref]$lmbin, [ref]$xNorm, [ref]$yNorm, [ref]$zNorm, [ref]$index, [ref]$startingPhase, [ref]$phaseOf, [ref]$phaseAt)
            $segmentIndex = 0
            while ($hasSegment) {
                $segments.Add([pscustomobject]@{
                    wavelength_nm = $wl; ray_number = $rayNumber; wave_index = $waveIndex; ray_segment_count = $numSegments; segment_index = $segmentIndex
                    segment_level = $segmentLevel; segment_parent = $segmentParent; hit_object = $hitObj; hit_face = $hitFace; inside_of = $insideOf
                    status = $status.ToString(); x = $x; y = $y; z = $z; direction_l = $l; direction_m = $m; direction_n = $n
                    exr = $exr; exi = $exi; eyr = $eyr; eyi = $eyi; ezr = $ezr; ezi = $ezi; intensity = $intensity; path_length = $pathLength
                    xybin = $xybin; lmbin = $lmbin; x_norm = $xNorm; y_norm = $yNorm; z_norm = $zNorm; index = $index
                    starting_phase = $startingPhase; phase_of = $phaseOf; phase_at = $phaseAt
                })
                $segmentIndex++
                [int]$segmentLevel = 0; [int]$segmentParent = 0; [int]$hitObj = 0; [int]$hitFace = 0; [int]$insideOf = 0
                $status = [ZOSAPI.Tools.RayTrace.RayStatus]::Parent
                [double]$x = 0; [double]$y = 0; [double]$z = 0; [double]$l = 0; [double]$m = 0; [double]$n = 0
                [double]$exr = 0; [double]$exi = 0; [double]$eyr = 0; [double]$eyi = 0; [double]$ezr = 0; [double]$ezi = 0
                [double]$intensity = 0; [double]$pathLength = 0; [int]$xybin = 0; [int]$lmbin = 0
                [double]$xNorm = 0; [double]$yNorm = 0; [double]$zNorm = 0; [double]$index = 0; [double]$startingPhase = 0; [double]$phaseOf = 0; [double]$phaseAt = 0
                $hasSegment = $zrd.ReadNextSegmentFull([ref]$segmentLevel, [ref]$segmentParent, [ref]$hitObj, [ref]$hitFace, [ref]$insideOf, [ref]$status,
                    [ref]$x, [ref]$y, [ref]$z, [ref]$l, [ref]$m, [ref]$n, [ref]$exr, [ref]$exi, [ref]$eyr, [ref]$eyi, [ref]$ezr, [ref]$ezi,
                    [ref]$intensity, [ref]$pathLength, [ref]$xybin, [ref]$lmbin, [ref]$xNorm, [ref]$yNorm, [ref]$zNorm, [ref]$index, [ref]$startingPhase, [ref]$phaseOf, [ref]$phaseAt)
            }
            $hasRay = $zrd.ReadNextResult([ref]$rayNumber, [ref]$waveIndex, [ref]$wlUm, [ref]$numSegments)
        }
        $reader.Close()
        $traceRecords.Add([pscustomobject]@{ wavelength_nm = $wl; ray_count = $rayCount; zrd_path = $zrdPath; file_number = $fileNumber })
        if (-not [bool]$request.retain_zrd -and (Test-Path -LiteralPath $zrdPath)) { Remove-Item -LiteralPath $zrdPath -Force }
    }

    $segments | Export-Csv -LiteralPath $segmentCsv -NoTypeInformation -Encoding UTF8
    $traceRecords | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $metadataJson -Encoding UTF8
    if (Test-Path -LiteralPath $dllLog) { Copy-Item -LiteralPath $dllLog -Destination ([IO.Path]::ChangeExtension($metadataJson, ".dll.log")) -Force }
}
catch {
    $errorText = $_.Exception.ToString()
    [pscustomobject]@{ status = "failed"; error = $errorText; timestamp = (Get-Date).ToString("o") } | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $metadataJson -Encoding UTF8
    throw
}
finally {
    # OpticStudio can tear down its IPC endpoint before the .NET proxy is
    # disposed.  The trace and segment evidence have already been written at
    # this point, so a disconnect during cleanup must not turn a valid chunk
    # into a failed run.
    if ($null -ne $app) {
        try { $app.CloseApplication() } catch { }
    }
}
