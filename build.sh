#!/usr/bin/env bash
# Render build script for patnametro Flask app.
# Runs during the "Build Command" phase on Render.
set -o errexit

echo "==> Installing Python dependencies"
pip install --upgrade pip
pip install -r requirements.txt

echo "==> Ensuring upload directory exists"
mkdir -p static/uploads

echo "==> Applying database migrations"
# Safe even on first deploy; flask-migrate creates the version table if needed.
export FLASK_APP=app.py
flask db upgrade || echo "No migrations to apply yet (skipping)."

echo "==> Build complete"
