param(
    [string]$PrivateRepo = "$HOME\MyDicts",
    [switch]$Push
)

$ErrorActionPreference = "Stop"

if (-not (Test-Path -LiteralPath (Join-Path $PrivateRepo ".git"))) {
    throw "Private repo not found: $PrivateRepo"
}

$Upstream = & git -C $PrivateRepo rev-parse --abbrev-ref --symbolic-full-name '@{u}' 2>$null
if ($LASTEXITCODE -eq 0 -and $Upstream) {
    Write-Host "[git] Pulling $PrivateRepo ..."
    & git -C $PrivateRepo pull --ff-only
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

$WeaselExe = $null
$Keys = "HKLM:\SOFTWARE\Rime\Weasel", "HKLM:\SOFTWARE\WOW6432Node\Rime\Weasel"
foreach ($Key in $Keys) {
    $Root = (Get-ItemProperty -LiteralPath $Key -ErrorAction SilentlyContinue).WeaselRoot
    if ($Root) {
        $Candidate = Join-Path $Root "WeaselDeployer.exe"
        if (Test-Path -LiteralPath $Candidate) {
            $WeaselExe = $Candidate
            break
        }
    }
}

if (-not $WeaselExe) {
    throw "WeaselDeployer.exe not found."
}

Write-Host "[sync] Running WeaselDeployer.exe /sync ..."
$Proc = Start-Process -FilePath $WeaselExe -ArgumentList "/sync" -Wait -PassThru
if ($Proc.ExitCode -ne 0) { exit $Proc.ExitCode }

Write-Host "[git] Status of ${PrivateRepo}:"
& git -C $PrivateRepo status --short

if ($Push) {
    & git -C $PrivateRepo add dicts/ sync/
    & git -C $PrivateRepo diff --cached --quiet
    if ($LASTEXITCODE -ne 0) {
        & git -C $PrivateRepo commit -m "sync(windows): update user dicts"
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        & git -C $PrivateRepo push
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    } else {
        Write-Host "[git] No dict/sync changes to commit."
    }
}
