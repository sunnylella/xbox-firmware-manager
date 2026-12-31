#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PLUGIN_SLUG="xbox-firmware-manager"
STAGE_DIR="${ROOT_DIR}/out/${PLUGIN_SLUG}"
ZIP_PATH="${ROOT_DIR}/out/${PLUGIN_SLUG}.zip"

cd "${ROOT_DIR}"

if [ ! -f "${ROOT_DIR}/dist/index.js" ]; then
  echo "[package] Building frontend bundle..."
  npm run build
fi

if [ ! -x "${ROOT_DIR}/bin/xpadzap" ]; then
  echo "[package] Note: bin/xpadzap not found. Running scripts/build-backend.sh..."
  bash "${ROOT_DIR}/scripts/build-backend.sh"
fi

rm -rf "${STAGE_DIR}" "${ZIP_PATH}"
mkdir -p "${STAGE_DIR}/dist" "${STAGE_DIR}/bin" "${STAGE_DIR}/py_modules" "${STAGE_DIR}/assets"

cp "${ROOT_DIR}/plugin.json" "${STAGE_DIR}/"
cp "${ROOT_DIR}/package.json" "${STAGE_DIR}/"
cp "${ROOT_DIR}/main.py" "${STAGE_DIR}/"
cp "${ROOT_DIR}/LICENSE" "${STAGE_DIR}/"
cp "${ROOT_DIR}/NOTICE" "${STAGE_DIR}/"
cp "${ROOT_DIR}/README.md" "${STAGE_DIR}/"
cp "${ROOT_DIR}/dist/index.js" "${STAGE_DIR}/dist/"
cp "${ROOT_DIR}/bin/xpadzap" "${STAGE_DIR}/bin/"
chmod +x "${STAGE_DIR}/bin/xpadzap"
cp -r "${ROOT_DIR}/py_modules/xbox_fw" "${STAGE_DIR}/py_modules/"
find "${STAGE_DIR}/py_modules" -name "__pycache__" -type d -exec rm -rf {} +
cp -r "${ROOT_DIR}/assets/." "${STAGE_DIR}/assets/"

python3 - <<PY
import os, zipfile
stage = "${STAGE_DIR}"
zip_path = "${ZIP_PATH}"
base = os.path.dirname(stage)
with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
    for root, _, files in os.walk(stage):
        for fn in sorted(files):
            full = os.path.join(root, fn)
            rel = os.path.relpath(full, base)
            zf.write(full, rel)
print(f"[package] Created Decky plugin zip: {zip_path}")
PY
