# Inject one real fault. This script never repairs or approves an incident.
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('unresponsive', 'bad-release')]
    [string]$Issue,

    [ValidateSet('kind-argus-telegram', 'kind-argus-tg-check')]
    [string]$Context = 'kind-argus-telegram',

    [ValidateRange(1024, 65535)]
    [int]$ArgusPort = 8022,

    # Explicit dashboard-only alternative for local verification; no policy changes.
    [switch]$DashboardOnly
)

$ErrorActionPreference = 'Stop'
$namespace = 'memos-demo'
$goodImage = 'neosmemo/memos:26.11.2'
$badImage = 'registry.invalid/argus-example/memos:missing-release'
$api = "http://localhost:$ArgusPort/api/v1"

function Read-KubeJson([string[]]$Arguments) {
    $raw = & kubectl --context $Context @Arguments
    if ($LASTEXITCODE -ne 0) { throw 'Could not read the isolated demo resources.' }
    return (($raw -join "`n") | ConvertFrom-Json)
}

$health = Invoke-RestMethod "$api/health" -TimeoutSec 10
if ($health.status -ne 'ok' -or $health.kubernetesMode -ne 'real' -or $health.dryRun -or
    'memos-demo' -notin @($health.watchedNamespaces)) {
    throw 'Argus must be healthy, in live mode, and watching memos-demo.'
}
$channels = (Invoke-RestMethod "$api/health/components" -TimeoutSec 15).notifications
if (-not $DashboardOnly -and (-not $channels.telegram -or -not $channels.telegramApprovals)) {
    throw 'Connect Telegram with private-chat approvals before starting the recording.'
}

$deployment = Read-KubeJson -Arguments @('-n', $namespace, 'get', 'deployment', 'memos', '-o', 'json')
$containers = @($deployment.spec.template.spec.containers)
if ($deployment.metadata.annotations.'argus.dev/integration-example' -ne 'memos' -or
    $containers.Count -ne 1 -or $containers[0].name -ne 'memos' -or
    $containers[0].image -ne $goodImage -or $deployment.status.availableReplicas -ne 1 -or
    $deployment.status.observedGeneration -ne $deployment.metadata.generation) {
    throw 'The labelled Memos example must be fully healthy on its expected release.'
}

$incidents = Invoke-RestMethod "$api/incidents?limit=500" -TimeoutSec 10
$appCases = @($incidents | Where-Object {
    $_.namespace -eq $namespace -and ($_.deploymentName -eq 'memos' -or
    (-not $_.deploymentName -and $_.podName -like 'memos-*'))
})
$active = @($appCases | Where-Object { $_.status -in @('pending', 'investigating', 'awaiting_approval', 'fixing', 'verifying') })
if ($active.Count) {
    throw 'Finish the existing Memos incident before injecting another problem.'
}

if ($Issue -eq 'unresponsive') {
    if ($containers[0].PSObject.Properties['livenessProbe']) {
        throw 'Apply telegram-probes.patch.json first so Argus, not Kubernetes liveness, provides this recovery.'
    }
    $settings = Read-KubeJson -Arguments @('-n', 'argus', 'get', 'configmap', 'argus-settings', '-o', 'json')
    $levels = $settings.data.AUTO_APPROVE_RISK_LEVELS
    if ($null -ne $levels -and 'low' -notin @($levels -split ',' | ForEach-Object { $_.Trim() })) {
        throw 'Low-risk automatic fixes are disabled in this Argus configuration.'
    }
    if ($health.llmBudgetReached) { throw 'The LLM budget is exhausted; fallback fixes require approval.' }
    $cooldown = 30
    if ($null -ne $settings.data.FIX_COOLDOWN_MINUTES) { $cooldown = [int]$settings.data.FIX_COOLDOWN_MINUTES }
    foreach ($case in $appCases) {
        foreach ($action in @($case.actions)) {
            if ($action.status -eq 'applied') {
                $finished = $action.finishedAt
                if (-not $finished) { $finished = $action.finished_at }
                if (-not $finished) { throw 'A previous fix has no readable time; use a fresh recording setup.' }
                $until = [DateTimeOffset]::Parse($finished).AddMinutes($cooldown)
                if ($until -gt [DateTimeOffset]::UtcNow) {
                    throw 'A previous fix is still in cooldown. Use a fresh recording setup or wait; the guard is unchanged.'
                }
            }
        }
    }
    $pods = Read-KubeJson -Arguments @('-n', $namespace, 'get', 'pods', '-l', 'app.kubernetes.io/name=memos', '-o', 'json')
    $readyPods = @($pods.items | Where-Object {
        -not $_.metadata.deletionTimestamp -and $_.status.phase -eq 'Running' -and
        @($_.status.containerStatuses | Where-Object { $_.name -eq 'memos' -and $_.ready }).Count -eq 1
    })
    if ($readyPods.Count -ne 1) { throw 'Expected exactly one ready Memos pod.' }
    $pod = $readyPods[0]
    $expectedNode = $Context.Substring(5) + '-control-plane'
    if ($pod.spec.nodeName -ne $expectedNode) { throw 'The pod is not on the expected local kind node.' }
    $containerId = @($pod.status.containerStatuses | Where-Object { $_.name -eq 'memos' })[0].containerID
    if ($containerId -notmatch '^containerd://([a-f0-9]{64})$') { throw 'Unexpected container runtime identifier.' }
    $taskId = $Matches[1]
    Write-Host 'Stopping only the demo app process. Argus must detect and repair the hang.'
    & docker exec $expectedNode ctr --namespace=k8s.io tasks kill --signal SIGSTOP $taskId
    if ($LASTEXITCODE -ne 0) { throw 'The controlled app hang could not be injected.' }
    Write-Host 'Wait for the verified recovery message before running the second command.'
} else {
    Write-Host 'Deploying an unavailable image. Argus must ask for approval before rollback.'
    & kubectl --context $Context -n $namespace set image deployment/memos "memos=$badImage"
    if ($LASTEXITCODE -ne 0) { throw 'The controlled bad release could not be injected.' }
    Write-Host 'Wait for Telegram Approve / Reject. This script never approves the fix.'
}
