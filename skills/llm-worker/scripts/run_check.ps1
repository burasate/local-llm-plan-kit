# Runs the check command of a task, statement by statement, and stops at the first one that fails.
#
#     powershell -NoProfile -NonInteractive -ExecutionPolicy RemoteSigned -File run_check.ps1 COMMAND_FILE
#
# COMMAND_FILE is the command of the plan as plain text, written by local_llm.py into
# <project>\.tmp\llm\checks.
# Exit code: the code of the program that failed, 1 for a PowerShell error, 0 when everything worked.
param([Parameter(Mandatory = $true)][string]$CommandFile)

[Console]::OutputEncoding = [Text.Encoding]::UTF8
$OutputEncoding = [Text.Encoding]::UTF8
$env:PYTHONUTF8 = '1'

$err = $null
$ast = [Management.Automation.Language.Parser]::ParseFile($CommandFile, [ref]$null, [ref]$err)
if ($err) { Write-Error $err[0].ToString(); exit 1 }

foreach ($s in $ast.EndBlock.Statements) {
    $Error.Clear()
    $global:LASTEXITCODE = $null
    . ([scriptblock]::Create($s.Extent.Text))
    if ($null -ne $global:LASTEXITCODE) { if ($global:LASTEXITCODE -ne 0) { exit $global:LASTEXITCODE } }
    elseif (-not $? -or $Error.Count -gt 0) { exit 1 }
}
exit 0
