# 第一次用：装好需要的工具，填配置，再打开程序。装过的会跳过，重复点没关系。由 Windows安装.bat 调用
. "$PSScriptRoot\common.ps1"

Write-Host "`n第 1 步：装工具，要几分钟到十几分钟"
$tools = [ordered]@{ uv = "astral-sh.uv"; ffmpeg = "Gyan.FFmpeg"; node = "OpenJS.NodeJS.LTS" }
foreach ($tool in $tools.Keys) {
  $old = $tool -eq "node" -and (Has node) -and [int]((node --version) -replace "^v(\d+).*", '$1') -lt 22
  if ((Has $tool) -and -not $old) { continue }
  if (-not (Has winget)) { Fail "这台电脑没有 winget（装工具用的）。打开微软商店，搜“应用安装程序”，装好或更新，再双击我一次。" }
  Write-Host "正在装 $tool。弹出窗口问你允不允许，点“是”。"
  winget install --id $tools[$tool] -e --source winget --silent --accept-package-agreements --accept-source-agreements
  Update-Path
  if (-not (Has $tool)) { Fail "$tool 没装上，多半是网络问题。换个网络，再双击我一次。" }
}
Write-Host "工具都有了。"

Write-Host "`n第 2 步：填配置"
uv sync
if ($LASTEXITCODE) { Fail "没装上，多半是网络问题，再双击我一次。" }
$filled = { param($key) (Test-Path .env) -and (Select-String -Path .env -Encoding UTF8 -Quiet -Pattern "^\s*$key\s*=\s*['`"]?[^'`"\s]") }
if ([Console]::IsInputRedirected) {
  Write-Host "这里没法问你问题，先跳过。"
} elseif (-not ((& $filled "API_KEY") -and (& $filled "COMFY_URL"))) {
  uv run python -m app.cli setup
  if ($LASTEXITCODE) { Fail "配置没填完。再双击我一次，会接着问。" }
} else {
  Write-Host "以前填过了，跳过。想重新填：uv run python -m app.cli setup"
}

Write-Host "`n第 3 步：打开程序"
uv run python -m app.start
exit $LASTEXITCODE
