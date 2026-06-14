#!/usr/bin/env bash
# 空の工場 をローカル起動する。
set -e
cd "$(dirname "$0")"
python3 -m pip install -q -r requirements.txt
# Obsidian vault などに置きたい場合は FORGE_DB を上書きする:
#   FORGE_DB="$HOME/vault/forge/factory.db" ./run.sh
exec python3 app.py
