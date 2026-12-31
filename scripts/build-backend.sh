#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT_DIR="${ROOT_DIR}/bin"
mkdir -p "${OUT_DIR}"

if command -v cargo >/dev/null 2>&1; then
  echo "[build-backend] Building XPadZap engine natively with local Cargo (--features flash)..."
  (
    cd "${ROOT_DIR}/backend/xpadzap"
    cargo build --release --features flash
  )
  cp "${ROOT_DIR}/backend/xpadzap/target/release/xpadzap" "${OUT_DIR}/xpadzap"
  chmod +x "${OUT_DIR}/xpadzap"
  echo "[build-backend] Built ${OUT_DIR}/xpadzap"
  exit 0
fi

CONTAINER_BIN=""
if command -v podman >/dev/null 2>&1; then
  CONTAINER_BIN="podman"
elif command -v docker >/dev/null 2>&1; then
  CONTAINER_BIN="docker"
else
  echo "[build-backend] ERROR: Neither cargo, podman, nor docker was found." >&2
  echo "Install Rust (https://rustup.rs) or Podman/Docker to compile bin/xpadzap." >&2
  exit 1
fi

echo "[build-backend] Building XPadZap engine using ${CONTAINER_BIN} + ghcr.io/steamdeckhomebrew/holo-toolchain-rust:latest..."
IMAGE_TAG="xbox-fw-manager-backend:latest"
"${CONTAINER_BIN}" build -t "${IMAGE_TAG}" -f "${ROOT_DIR}/backend/Dockerfile" "${ROOT_DIR}/backend"
"${CONTAINER_BIN}" run --rm \
  -v "${ROOT_DIR}/backend:/backend:Z" \
  "${IMAGE_TAG}"

cp "${ROOT_DIR}/backend/out/xpadzap" "${OUT_DIR}/xpadzap"
chmod +x "${OUT_DIR}/xpadzap"
echo "[build-backend] Built ${OUT_DIR}/xpadzap"
