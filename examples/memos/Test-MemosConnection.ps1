# Read-only preflight for the Telegram recording. Never injects or repairs a fault.
[CmdletBinding()]
param(
    [ValidateSet('kind-argus-telegram', 'kind-argus-tg-check')]
    [string]$Context = 'kind-argus-telegram',

    [ValidateRange(1024, 65535)]
    [int]$ArgusPort = 8022
)

$ErrorActionPreference = 'Stop'
$api = "http://localhost:$ArgusPort/api/v1"
$health = Invoke-RestMethod "$api/health" -TimeoutSec 10
if ($health.status -ne 'ok' -or $health.kubernetesMode -ne 'real' -or $health.dryRun -or
    $health.llmProvider -ne 'fake' -or 'memos-demo' -notin @($health.watchedNamespaces)) {
    throw 'Expected a healthy, live Argus watching memos-demo with Built-in rules.'
}

$components = Invoke-RestMethod "$api/health/components" -TimeoutSec 15
$watched = @($components.kubernetes.namespaces | Where-Object {
    $_.namespace -eq 'memos-demo' -and $_.ok -and 'memos' -in @($_.apps)
})
if (-not $components.kubernetes.ok -or $components.kubernetes.mode -ne 'real' -or
    $watched.Count -ne 1) {
    throw 'Argus cannot read the Memos Deployment. Check its watched namespace and RBAC.'
}
if (-not $components.notifications.telegram -or -not $components.notifications.telegramApprovals) {
    throw 'Telegram with private-chat approvals must be configured before recording.'
}

$raw = & kubectl --context $Context -n memos-demo get deployment memos -o json
if ($LASTEXITCODE -ne 0) { throw 'Could not read Memos in the named demo cluster.' }
$deployment = (($raw -join "`n") | ConvertFrom-Json)
if ($deployment.metadata.annotations.'argus.dev/integration-example' -ne 'memos' -or
    $deployment.status.availableReplicas -ne 1 -or
    $deployment.status.observedGeneration -ne $deployment.metadata.generation) {
    throw 'The labelled Memos example is not fully available yet.'
}

Write-Host ''
Write-Host 'CONNECTED SUCCESSFULLY' -ForegroundColor Green
Write-Host "Cluster: $Context | Namespace: memos-demo | Application: memos"
Write-Host 'Argus: live | Kubernetes access: verified | Diagnosis: Built-in rules'
Write-Host 'Telegram: configured | Private-chat approvals: enabled'
Write-Host 'Live Telegram delivery is demonstrated by the upcoming incident messages.'
Write-Host 'Ready to run the guarded failure commands in this tab.'
