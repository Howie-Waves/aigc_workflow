#!/bin/zsh
# 新电脑第一次用：装好需要的工具，再打开程序。装过的会跳过，重复点没关系。以后用“启动.command”就行。
cd "${0:A:h}" || exit 1
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
fail() { print "\n$1\n"; [[ -t 0 ]] && read -sk1 "?按任意键关掉这个窗口"; exit 1; }

print "\n第 1 步：看看这台电脑行不行"
[[ "$(uname -s)" == Darwin ]] || fail "现在只支持 Mac。"
if [[ "$(uname -m)" == arm64 ]]; then print "可以。"; else print "这台是 Intel 芯片的 Mac，没有试过，不保证能用。"; fi

print "\n第 2 步：装工具，要几分钟到十几分钟"
if ! command -v brew >/dev/null; then
  print "先装 Homebrew（装工具用的）。它会要你输入这台电脑的开机密码，输的时候屏幕上不显示，输完按回车。"
  installer="$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)" || fail "没下载下来，多半是网络问题。换个网络，再双击我一次。"
  /bin/bash -c "$installer" || fail "Homebrew 没装上。看看上面写的原因，处理好再双击我一次。"
fi
for tool in uv ffmpeg node; do
  command -v $tool >/dev/null || brew install $tool || fail "$tool 没装上，多半是网络问题，再双击我一次。"
done
print "工具都有了。"

print "\n第 3 步：填配置"
[[ -d .venv ]] || uv sync || fail "没装上，多半是网络问题，再双击我一次。"
if ! [[ -t 0 ]]; then
  print "这里没法问你问题，先跳过。在终端里运行：uv run python -m app.cli setup"
elif ! grep -qE "^[[:space:]]*COMFY_URL=['\"]?[^'\"[:space:]]" .env 2>/dev/null; then
  uv run python -m app.cli setup || fail "配置没填完。再双击我一次，会接着问。"
else
  print "以前填过了，跳过。想重新填：uv run python -m app.cli setup"
fi

print "\n第 4 步：打开程序"
exec zsh ./启动.command
