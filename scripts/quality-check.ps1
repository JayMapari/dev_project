$ErrorActionPreference = 'Stop'

function Invoke-DockerStep {
    param([Parameter(Mandatory = $true)][string[]]$DockerArgs)
    & docker @DockerArgs
    if ($LASTEXITCODE -ne 0) {
        throw "docker $($DockerArgs -join ' ') failed with exit code $LASTEXITCODE"
    }
}

Write-Host 'Validating Compose configuration...'
Invoke-DockerStep @('compose', 'config', '--quiet')

Write-Host 'Building and starting API and dashboard...'
Invoke-DockerStep @('compose', 'up', '-d', '--build', '--wait', 'api', 'dashboard')

Write-Host 'Checking Nginx configuration...'
Invoke-DockerStep @('compose', 'exec', '-T', 'dashboard', 'nginx', '-t')

Write-Host 'Running offline regression tests in the API container...'
Invoke-DockerStep @('compose', 'exec', '-T', 'api', 'python', '-m', 'pytest', '-p', 'no:cacheprovider', '-q')

Write-Host 'Checking that Nginx forwards chat DELETE requests to authenticated FastAPI...'
$probe = "import http.client; c=http.client.HTTPConnection('dashboard',8080,timeout=5); c.request('DELETE','/api/chat/conversations/probe/resources/probe'); r=c.getresponse(); print('Unauthenticated chat DELETE response:',r.status); raise SystemExit(0 if r.status==401 else 1)"
Invoke-DockerStep @('compose', 'exec', '-T', 'api', 'python', '-c', $probe)

Write-Host 'Quality checks passed. No application data or Docker volumes were changed.'
