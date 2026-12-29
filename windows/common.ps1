# 安装和启动都要用的几样
Set-Location (Split-Path $PSScriptRoot)
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$env:PYTHONUTF8 = "1"

function Fail($text) { Write-Host "`n$text`n" -ForegroundColor Yellow; exit 1 }
function Has($tool) { [bool](Get-Command $tool -ErrorAction SilentlyContinue) }

# 刚装好的工具，这个窗口还不知道在哪，重新读一遍系统里记的位置
function Update-Path {
  $known = [Environment]::GetEnvironmentVariable("Path", "Machine"), [Environment]::GetEnvironmentVariable("Path", "User")
  $env:Path = ($known + "$env:LOCALAPPDATA\Microsoft\WinGet\Links" + "$env:USERPROFILE\.local\bin" + "$env:ProgramFiles\nodejs" + $env:Path) -join ";"
}
Update-Path
