# Deliberately fail this local example's next release. Never an Argus action.
[CmdletBinding()]
param(
    [ValidateSet('kind-argus-memos', 'kind-argus-recording')]
    [string]$Context = 'kind-argus-memos'
)

$ErrorActionPreference = 'Stop'
$demoContext = $Context
$appNamespace = 'memos-demo'
$goodImage = 'neosmemo/memos:26.11.2'
$brokenImage = 'registry.invalid/argus-example/memos:missing-release'

$raw = & kubectl --context $demoContext -n $appNamespace get deployment memos -o json
if ($LASTEXITCODE -ne 0) { throw 'Could not read the isolated Memos example.' }
$deployment = ($raw -join "`n") | ConvertFrom-Json
if ($deployment.metadata.annotations.'argus.dev/integration-example' -ne 'memos') {
    throw 'Refusing: this is not the labelled Memos integration example.'
}
$containers = @($deployment.spec.template.spec.containers)
if ($containers.Count -ne 1 -or $containers[0].name -ne 'memos' -or $containers[0].image -ne $goodImage) {
    throw 'Refusing: the example is not on its expected healthy release.'
}
if ($deployment.status.availableReplicas -ne 1) {
    throw 'Wait for Memos to become healthy before starting a new rehearsal.'
}

Write-Host "Deploying a deliberately unavailable image to Memos in $demoContext."
Write-Host 'The app will go offline. Argus must detect it and ask you before rollback.'
& kubectl --context $demoContext -n $appNamespace set image deployment/memos "memos=$brokenImage"
if ($LASTEXITCODE -ne 0) { throw 'The example release could not be changed.' }
Write-Host 'Watch the Memos browser tab and your separate Argus dashboard.'
