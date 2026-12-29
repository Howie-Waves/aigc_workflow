# 双击打开：后端、干活的程序、网页一次开好。由 Windows启动.bat 调用
. "$PSScriptRoot\common.ps1"
if (-not (Has uv)) { Fail "还没装过。先双击 Windows安装.bat" }
uv run python -m app.start
exit $LASTEXITCODE
