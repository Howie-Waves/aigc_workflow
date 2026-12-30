# 安装和启动都要用的几样
Set-Location (Split-Path $PSScriptRoot)
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$env:PYTHONUTF8 = "1"

function Fail($text) { Write-Host "`n$text`n" -ForegroundColor Yellow; exit 1 }
function Has($tool) { [bool](Get-Command $tool -ErrorAction SilentlyContinue) }

# 刚装好的工具，这个窗口还不知道在哪，重新读一遍系统里记的位置。重复的要去掉：超过八千多个字，Windows 就整个不认了
function Update-Path {
  $all = @(
    [Environment]::GetEnvironmentVariable("Path", "Machine"), [Environment]::GetEnvironmentVariable("Path", "User"),
    "$env:LOCALAPPDATA\Microsoft\WinGet\Links", "$env:USERPROFILE\.local\bin", "$env:ProgramFiles\nodejs", $env:Path
  ) -join ";"
  $seen = @{}
  $env:Path = ($all -split ";" | ForEach-Object { $_.Trim().TrimEnd("\") } | Where-Object { $_ -and -not $seen[$_] } | ForEach-Object { $seen[$_] = $true; $_ }) -join ";"
}
Update-Path
