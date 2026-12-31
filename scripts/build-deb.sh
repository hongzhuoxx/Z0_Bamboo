#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="0.1.0"
PKG_NAME="z0bamboo_${VERSION}_arm64.deb"
STAGE="${ROOT_DIR}/pkg_stage_tmp"

rm -rf "${STAGE}"
mkdir -p "${STAGE}/DEBIAN"
mkdir -p "${STAGE}/usr/bin"
mkdir -p "${STAGE}/usr/lib/z0bamboo/bamboo"
mkdir -p "${STAGE}/usr/share/z0bamboo/fonts"
mkdir -p "${STAGE}/usr/share/APPLaunch/applications"
mkdir -p "${STAGE}/usr/share/APPLaunch/bin"
mkdir -p "${STAGE}/usr/share/APPLaunch/share/images"

cp "${ROOT_DIR}/packaging/DEBIAN/control" "${STAGE}/DEBIAN/control"

cp "${ROOT_DIR}/packaging/usr/bin/z0bamboo-ui" "${STAGE}/usr/bin/z0bamboo-ui"
chmod 0755 "${STAGE}/usr/bin/z0bamboo-ui"

cp "${ROOT_DIR}/bamboo/"*.py "${STAGE}/usr/lib/z0bamboo/bamboo/"

cp "${ROOT_DIR}/assets/fonts/DroidSansFallbackFull.ttf" "${STAGE}/usr/share/z0bamboo/fonts/"
cp "${ROOT_DIR}/assets/fonts/DejaVuSans.ttf" "${STAGE}/usr/share/z0bamboo/fonts/"

cp "${ROOT_DIR}/assets/bamboo.png" "${STAGE}/usr/share/APPLaunch/share/images/bamboo.png"
cp "${ROOT_DIR}/packaging/usr/share/APPLaunch/applications/z0bamboo.desktop" "${STAGE}/usr/share/APPLaunch/applications/z0bamboo.desktop"
cp "${ROOT_DIR}/packaging/usr/share/APPLaunch/bin/Z0Bamboo" "${STAGE}/usr/share/APPLaunch/bin/Z0Bamboo"
chmod 0755 "${STAGE}/usr/share/APPLaunch/bin/Z0Bamboo"

dpkg-deb --build --root-owner-group "${STAGE}" "${ROOT_DIR}/${PKG_NAME}"
python3 "${ROOT_DIR}/scripts/check-store.py" --strict "${ROOT_DIR}/${PKG_NAME}"
sha256sum "${ROOT_DIR}/${PKG_NAME}" > "${ROOT_DIR}/${PKG_NAME}.sha256"
rm -rf "${STAGE}"
echo "Built ${ROOT_DIR}/${PKG_NAME}"
