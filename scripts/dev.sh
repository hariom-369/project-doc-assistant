#!/usr/bin/env bash
# Run backend tests locally without Docker
cd "$(dirname "$0")/../backend" && python -m pytest -q
