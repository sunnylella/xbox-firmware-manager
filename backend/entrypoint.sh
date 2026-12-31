#!/bin/sh
set -eu

mkdir -p /backend/out
cd /backend/xpadzap

echo "[Xbox Firmware Manager] Building XPadZap Rust engine with firmware flashing enabled..."
cargo build --release --features flash

cp /backend/xpadzap/target/release/xpadzap /backend/out/xpadzap
chmod +x /backend/out/xpadzap
echo "[Xbox Firmware Manager] Built /backend/out/xpadzap successfully."
