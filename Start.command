#!/bin/bash
set -e
cd "$(dirname "$0")"
PYTHON=""
for candidate in .venv/bin/python /opt/anaconda3/bin/python python3; do
  if "$candidate" -c 'import sys,bs4,flask,requests,urllib3;assert sys.version_info>=(3,10)' 2>/dev/null; then
    PYTHON="$candidate"
    break
  fi
done
if [ -z "$PYTHON" ]; then
  echo "Use Python 3.10+ and install requirements.txt as shown in README.md."
  exit 1
fi
printf '\nBellhaven  /  Facility review\n\n1  Offline demo · synthetic accounts\n2  Read only · real sandbox\n3  Practice · local copy of sandbox, resets on restart\n4  Live · approvals change the sandbox\n5  Run local tests\n\n'
read -r -p "Choose 1–5 [1]: " choice
case "$choice" in
  1|"") exec "$PYTHON" app.py demo --open --port 8787 ;;
  2) mode=review; port=8788 ;;
  3) mode=practice; port=8789 ;;
  4) mode=live; port=8790 ;;
  5) exec "$PYTHON" -m unittest -v ;;
  *) echo "Invalid option."; exit 1 ;;
esac
args=()
if [[ -f "$HOME/Downloads/Your Exercise Workspace.html" && -z "$BELLHAVEN_TOKEN" ]]; then
  echo "Using the private Exercise Workspace HTML in Downloads."
  args+=(--workspace "$HOME/Downloads/Your Exercise Workspace.html")
fi
exec "$PYTHON" app.py "$mode" --open --port "$port" "${args[@]}"
