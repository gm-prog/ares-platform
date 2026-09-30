# ==============================================================================
# ARES Platform - Real-Time Enterprise Hardware Telemetry Engine
# ==============================================================================
[CmdletBinding()]
param (
    [string]$ApiEndpoint     = "http://127.0.0.1:8001/api/v1/detect",
    [string]$HealthEndpoint  = "http://127.0.0.1:8001/healthz",
    [string]$AuditJsonPath   = ".\anomalies_audit.json",
    [string]$ReportCsvPath   = ".\anomalies_report.csv",
    [int]$IntervalSeconds    = 2
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

Add-Type -AssemblyName System.Net.Http

$script:CpuCounter = New-Object System.Diagnostics.PerformanceCounter("Processor", "% Processor Time", "_Total")
$null = $script:CpuCounter.NextValue()

$script:HttpClient = New-Object System.Net.Http.HttpClient
$script:HttpClient.Timeout = [TimeSpan]::FromSeconds(3)

$script:Running = $true
$null = Register-ObjectEvent -InputObject ([Console]) -EventName CancelKeyPress -SourceIdentifier "ARES.CtrlC" -Action {
    $Event.SourceEventArgs.Cancel = $true
    $script:Running = $false
}

if (-not (Test-Path -Path $ReportCsvPath)) {
    "Timestamp,CPU Usage (%),Latency (ms),Error Rate (%),Packet Loss (%),Anomaly Score" |
        Out-File -FilePath $ReportCsvPath -Encoding utf8
}

function Get-SafeProperty {
    param($InputObject, [string]$Name, $Default = $null)
    if ($null -ne $InputObject -and $InputObject.PSObject.Properties.Name -contains $Name) {
        return $InputObject.$Name
    }
    return $Default
}

function Write-StructuredLog {
    param (
        [ValidateSet("INFO","WARN","ERROR")]
        [string]$Level,
        [string]$Message,
        [ConsoleColor]$Color,
        [string]$Glyph = "*"
    )
    $ts = Get-Date -Format "yyyy-MM-dd HH:mm:ss.fff"
    Write-Host ("[{0}] [{1,-5}] {2} {3}" -f $ts, $Level, $Glyph, $Message) -ForegroundColor $Color
}

function Get-HostMetrics {
    $cpu = [double][math]::Round($script:CpuCounter.NextValue(), 2)

    $stopwatch  = [System.Diagnostics.Stopwatch]::StartNew()
    $statusCode = 0
    try {
        $healthResponse = $script:HttpClient.GetAsync($HealthEndpoint).GetAwaiter().GetResult()
        $statusCode     = [int]$healthResponse.StatusCode
    }
    catch {
        $statusCode = 500
    }
    finally {
        $stopwatch.Stop()
    }

    $latency        = [double][math]::Round($stopwatch.Elapsed.TotalMilliseconds, 2)
    $errorRate      = if ($statusCode -eq 200) { 0.0 } else { 100.0 }
    $packetLoss     = if ($statusCode -eq 200) { 0.0 } else { 100.0 }

    # Matches MetricVectorPayload strict schema (additionalProperties = false)
    return [ordered]@{
        cpu_usage_pct   = $cpu
        latency_ms      = $latency
        error_rate_pct  = $errorRate
        packet_loss_pct = $packetLoss
    }
}

function Invoke-DetectionRequest {
    param([string]$JsonPayload)

    $content  = New-Object System.Net.Http.StringContent($JsonPayload, [System.Text.Encoding]::UTF8, "application/json")
    $response = $script:HttpClient.PostAsync($ApiEndpoint, $content).GetAwaiter().GetResult()
    $body     = $response.Content.ReadAsStringAsync().GetAwaiter().GetResult()

    if (-not $response.IsSuccessStatusCode) {
        throw "API HTTP $([int]$response.StatusCode): $body"
    }
    return $body | ConvertFrom-Json
}

Write-Host "`n=== ARES LIVE HARDWARE MONITORING ENGINE ===" -ForegroundColor DarkCyan
Write-Host ("{0,-18}: {1}" -f "Endpoint Target", $ApiEndpoint)    -ForegroundColor Gray
Write-Host ("{0,-18}: {1}s" -f "Poll Interval", $IntervalSeconds) -ForegroundColor Gray
Write-Host "Press CTRL+C to stop logging safely.`n" -ForegroundColor Gray

try {
    while ($script:Running) {
        try {
            $metrics     = Get-HostMetrics
            $jsonPayload = $metrics | ConvertTo-Json -Compress
            $response    = Invoke-DetectionRequest -JsonPayload $jsonPayload

            $isoTimestamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
            $score        = [math]::Round([float](Get-SafeProperty -InputObject $response -Name "anomaly_score" -Default 0.0), 4)
            $isAnomaly    = [bool](Get-SafeProperty -InputObject $response -Name "is_anomaly" -Default $false)

            $cpuStr = "{0,6:N2}" -f $metrics.cpu_usage_pct
            $latStr = "{0,8:N2}" -f $metrics.latency_ms

            if ($isAnomaly) {
                $rootCause = Get-SafeProperty -InputObject $response -Name "root_cause" -Default "unattributed"
                $logMsg = "ANOMALY DETECTED | Score: {0,6:N4} | Cause: {1,-20} | CPU: {2}% | Latency: {3}ms" -f $score, $rootCause, $cpuStr, $latStr
                Write-StructuredLog -Level "WARN" -Message $logMsg -Color Red -Glyph "[!!]"

                $auditPayload = @{
                    timestamp     = $isoTimestamp
                    metrics       = $metrics
                    anomaly_score = $score
                    is_anomaly    = $true
                    root_cause    = $rootCause
                } | ConvertTo-Json -Compress
                Add-Content -Path $AuditJsonPath -Value $auditPayload

                $csvRow = '"{0}",{1},{2},{3},{4},{5}' -f $isoTimestamp, $metrics.cpu_usage_pct, $metrics.latency_ms, $metrics.error_rate_pct, $metrics.packet_loss_pct, $score
                Add-Content -Path $ReportCsvPath -Value $csvRow
            }
            else {
                $logMsg = "NOMINAL METRICS  | Score: {0,6:N4} | CPU: {1}% | Latency: {2}ms" -f $score, $cpuStr, $latStr
                Write-StructuredLog -Level "INFO" -Message $logMsg -Color Green -Glyph "[ok]"
            }
        }
        catch {
            Write-StructuredLog -Level "ERROR" -Message "Inference call failed — $($_.Exception.Message)" -Color Yellow -Glyph "[xx]"
        }

        Start-Sleep -Seconds $IntervalSeconds
    }
}
finally {
    Write-Host "`nShutting down ARES telemetry engine..." -ForegroundColor DarkCyan
    Unregister-Event -SourceIdentifier "ARES.CtrlC" -ErrorAction SilentlyContinue
    $script:CpuCounter.Dispose()
    $script:HttpClient.Dispose()
}
