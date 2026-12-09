param(
    [string]$PrivateRepo = "$HOME\MyDicts",
    [string]$DeviceId = "windows",
    [string]$Mirror = ""
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$Assemble = Join-Path $RepoRoot "scripts\assemble.py"

$ArgsList = @($Assemble, "--deploy")
if (Test-Path -LiteralPath $PrivateRepo) {
    $ArgsList += @("--private-repo", $PrivateRepo, "--configure-sync", "--device-id", $DeviceId)
}
if ($Mirror -ne "") {
    $ArgsList += @("--mirror", $Mirror)
}

if (Get-Command py -ErrorAction SilentlyContinue) {
    & py -3 @ArgsList
} else {
    & python @ArgsList
}
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$Keys = "HKLM:\SOFTWARE\Rime\Weasel", "HKLM:\SOFTWARE\WOW6432Node\Rime\Weasel"
foreach ($Key in $Keys) {
    $Root = (Get-ItemProperty -LiteralPath $Key -ErrorAction SilentlyContinue).WeaselRoot
    if ($Root) {
        $Exe = Join-Path $Root "WeaselDeployer.exe"
        if (Test-Path -LiteralPath $Exe) {
            Write-Host "[reload] Running WeaselDeployer.exe /deploy ..."
            $Proc = Start-Process -FilePath $Exe -ArgumentList "/deploy" -Wait -PassThru
            exit $Proc.ExitCode
        }
    }
}

Write-Warning "WeaselDeployer.exe not found. Please trigger Redeploy from the Weasel tray menu."
