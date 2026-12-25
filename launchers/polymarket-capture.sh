#!/usr/bin/env bash
# PRELOOP poly: garantiza que el capturador de datos (barato, no-LLM) siga vivo.
export HOME=/home/atalaya
AG=$HOME/poly-agentes
tmux has-session -t poly-captura 2>/dev/null && exit 0
[ -d "$AG/repo-24-captura-datos" ] || exit 0
tmux new-session -d -s poly-captura "cd $AG/repo-24-captura-datos && python3 research/poly_sports_capture.py --interval 90 --retention-days 30 >> $HOME/poly-data/capture.log 2>&1" 2>/dev/null
exit 0
