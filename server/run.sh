#!/bin/zsh
# Start the ServiceNow MCP server (detached). Safe to run repeatedly.
cd "$(dirname "$0")"
if lsof -nP -iTCP:8385 -sTCP:LISTEN >/dev/null 2>&1; then
  echo "Already running on :8385"; exit 0
fi
[ -d .venv ] || { python3 -m venv .venv && .venv/bin/pip install -q .; }
nohup .venv/bin/uvicorn snow_mcp.app:app --host 0.0.0.0 --port 8385 > /tmp/snow-mcp.log 2>&1 &
sleep 3
lsof -nP -iTCP:8385 -sTCP:LISTEN >/dev/null && echo "Running on :8385 (logs: /tmp/snow-mcp.log)" || { echo "FAILED — see /tmp/snow-mcp.log"; tail -5 /tmp/snow-mcp.log; }
