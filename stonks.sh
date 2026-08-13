#!/usr/bin/env bash
# Thin wrapper so you can run `./stonks.sh screen quality-value` from anywhere.
cd "$(dirname "$(readlink -f "$0")")" || exit 1
exec .venv/bin/python -m stonks.cli "$@"
