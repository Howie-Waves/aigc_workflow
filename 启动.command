#!/bin/zsh
# 双击打开：后端、干活的程序、网页一次开好，再打开浏览器。关掉这个窗口就全部停下，没做完的下次接着做。
cd "${0:A:h}" || exit 1
API=${API_PORT:-8000} WEB=${WEB_PORT:-5173} PAGE="http://127.0.0.1:${WEB_PORT:-5173}"
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
command -v node >/dev/null || { command -v fnm >/dev/null && eval "$(fnm env)"; }

fail() { print "\n$1\n"; [[ -t 0 ]] && read -sk1 "?按任意键关掉这个窗口"; exit 1; }
show() { [[ -n "$NO_OPEN" ]] || open "$PAGE"; }
answers() { curl -s -m 2 "$PAGE/api/health" | grep -q '"worker":true'; }

print "\nAI 电商视频，正在打开……"
answers && { print "已经开着了。"; show; exit 0; }
for tool in uv ffmpeg node; do command -v $tool >/dev/null || fail "这台电脑还没装 $tool。先在终端里敲：brew install uv ffmpeg node"; done
for port in $API $WEB; do lsof -nP -iTCP:$port -sTCP:LISTEN >/dev/null 2>&1 && fail "$port 这个端口被别的程序占着。可能是上次没关干净，重启电脑再试。"; done
mkdir -p data/logs
[[ -d .venv ]] || { print "第一次用，装后端要用的东西，几分钟……"; uv sync || fail "没装上，看看网络，再双击一次。"; }
# 第一次用，或者还没填用什么拍视频，就在这里一步一步问。填过了就不问
.venv/bin/python -m app.cli setup --if-needed || fail "配置没填完。再双击一次，会接着问。"
[[ -d web/node_modules ]] || { print "第一次用，装网页要用的东西，一两分钟……"; npm --prefix web install || fail "没装上，看看网络，再双击一次。"; }
# 动态字幕的工具。装不上也不要紧，会改用普通字幕
[[ -d editor/node_modules ]] || { print "第一次用，装做动态字幕要用的东西，几分钟……"; npm --prefix editor install && HYPERFRAMES_NO_TELEMETRY=1 DO_NOT_TRACK=1 node editor/node_modules/hyperframes/bin/hyperframes.mjs browser ensure || print "没装上，先用普通字幕。想再装一次，就删掉 editor/node_modules 再双击。"; }
npm --prefix web run build > data/logs/web.log 2>&1 || { tail -20 data/logs/web.log; fail "网页没打包成功，上面是原因。"; }

pids=()
alive() { for p in $pids; do kill -0 $p 2>/dev/null || return 1; done; }      # 三个都在
left() { for p in $pids; do kill -0 $p 2>/dev/null && return 0; done; return 1; }   # 还有没停下的
stop() {
  trap - EXIT INT TERM HUP
  print "\n正在停下……"
  kill $pids 2>/dev/null
  for n in {1..20}; do left || break; sleep 0.25; done
  left && kill -9 $pids 2>/dev/null
  exit 0
}
trap stop EXIT INT TERM HUP

.venv/bin/python -m uvicorn app.main:app --port $API --log-level warning >> data/logs/api.log 2>&1 &
pids+=($!)
.venv/bin/python -m app.worker > >(tee -a data/logs/worker.log) 2>&1 &
pids+=($!)
(cd web && API_TARGET="http://127.0.0.1:$API" exec node node_modules/vite/bin/vite.js preview --port $WEB --strictPort) >> data/logs/web.log 2>&1 &
pids+=($!)

for n in {1..60}; do answers && break; alive || break; sleep 0.5; done
answers || fail "没开起来。原因在 data/logs 文件夹的 api.log、worker.log 和 web.log 里。"
print "\n开好了：$PAGE\n用的时候别关这个窗口。$(.venv/bin/python -c "from app import setup; print(setup.remind())")\n下面是它正在做的事：\n"
show
while alive; do sleep 2; done
fail "有一个程序自己停了。原因在 data/logs 文件夹的 api.log、worker.log 和 web.log 里。"
