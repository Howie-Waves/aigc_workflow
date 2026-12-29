#!/bin/zsh
# 新电脑第一次用：装好需要的工具，再打开程序。装过的会跳过，重复点没关系。以后用“启动.command”就行。
cd "${0:A:h}" || exit 1
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
fail() { print "\n$1\n"; [[ -t 0 ]] && read -sk1 "?按任意键关掉这个窗口"; exit 1; }

print "\n第 1 步：看看这台电脑行不行"
[[ "$(uname -m)" == arm64 ]] || fail "这台是 Intel 芯片的 Mac，ChatGPT 应用多半装不了。先别往下做，把这句话发给 Claude。"
[[ -d /Applications/ChatGPT.app ]] || fail "还没装 ChatGPT 应用。去 https://chatgpt.com/download 下载，拖进“应用程序”，打开并登录，再双击我一次。"
print "可以。"

print "\n第 2 步：装工具，要几分钟到十几分钟"
if ! command -v brew >/dev/null; then
  print "先装 Homebrew（装工具用的）。它会要你输入这台电脑的开机密码，输的时候屏幕上不显示，输完按回车。"
  installer="$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)" || fail "没下载下来，多半是网络问题。换个网络，再双击我一次。"
  /bin/bash -c "$installer" || fail "Homebrew 没装上。把上面的字截图发给 Claude。"
fi
for tool in uv ffmpeg node; do
  command -v $tool >/dev/null || brew install $tool || fail "$tool 没装上，多半是网络问题，再双击我一次。"
done
print "工具都有了。"

print "\n第 3 步：打开程序"
exec zsh ./启动.command
