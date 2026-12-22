#!/usr/bin/env bash
# Inside the build container, after `make systemimage fs_config`: make
# system.img from a copy of the build's /system with a unit's files
# (unit-files.py output) laid over it, check that the image holds exactly that
# tree with the unit's owners and modes, and only then put it in DEST_DIR.
#
#   stage-image.sh UNIT_DIR DEST_DIR
#
# The build's own out/ is left as it was.
set -euo pipefail
# The stage and the image hold the unit's private files: owner only.
umask 077

unit=$1
dest=$2
here=$(cd "$(dirname "$0")" && pwd)
export DEBUGFS_PAGER=__none__
: "${OUT:?run after lunch}"
stage=$OUT/silvering-stage
info=$OUT/obj/PACKAGING/systemimage_intermediates/system_image_info.txt
[ -f "$info" ] || { echo "no $info: build the systemimage goal first" >&2; exit 1; }

# debugfs restores read-only folder modes in its dump; make them removable.
unlock() { [ -d "$1" ] && find "$1" -type d -exec chmod u+rwx {} + ; true; }
unlock "$stage"
rm -rf "$stage"
mkdir -p "$stage/image" "$stage/check"
python "$here/stage.py" stage "$unit" "$OUT/system" "$stage/system"
# Silvering never writes the recovery partition. The build ships a recovery
# installer that init's flash_recovery service runs at every boot; leave it
# and its patch out. The read-back below proves the image holds the stage.
rm -f "$stage/system/bin/install-recovery.sh" "$stage/system/recovery-from-boot.p" \
    "$stage/system/etc/recovery-resource.dat"
# Qualcomm's keymaster HAL loads a TrustZone app through qseecomd, which the unit would not give up: keystore
# then exits at every start and Android never finishes booting its user. Without it keystore uses Android's
# software implementation (keystore.default); unit-files.py leaves the unit's own keymaster and gatekeeper
# HALs out for the same reason.
rm -f "$stage/system/lib/hw/keystore.qcom.so" "$stage/system/lib64/hw/keystore.qcom.so"
# A MIRROR has no cellular service. The phone app (TeleService) expects Qualcomm's extphone service, which the
# image lacks, and crashes in a loop that keeps the system busy; leave it out.
rm -rf "$stage/system/priv-app/TeleService"

# Opt-in root & signed early-boot system.img OTA helper (SILVERING_ENABLE_ROOT=1).
# Default builds (0) keep SELinux enforcing and include neither the module nor the applier.
if [ "${SILVERING_ENABLE_ROOT:-0}" = "1" ]; then
    [ -f /optin-root/adsprpc.ko ] || { echo "SILVERING_ENABLE_ROOT=1 requires /optin-root/adsprpc.ko" >&2; exit 1; }
    [ ! -e "$stage/system/lib/modules/adsprpc.ko" ] || {
        echo "refusing to overwrite an existing /system/lib/modules/adsprpc.ko" >&2; exit 1; }
    for helper in silvering-ota-apply silvering-sessiond; do
        [ -f "$stage/system/bin/$helper" ] || {
            echo "SILVERING_ENABLE_ROOT=1 requires /system/bin/$helper in built /system" >&2; exit 1; }
    done
    mkdir -p "$stage/system/lib/modules"
    cp /optin-root/adsprpc.ko "$stage/system/lib/modules/adsprpc.ko"
    chmod 0644 "$stage/system/lib/modules/adsprpc.ko"
    if [ -f "$stage/system/etc/init.qcom.post_boot.sh" ] &&
            ! grep -q 'silvering_root' "$stage/system/etc/init.qcom.post_boot.sh"; then
        cat >> "$stage/system/etc/init.qcom.post_boot.sh" <<'EOF'

# Silvering opt-in root fallback loader (if init.target.rc did not insmod adsprpc.ko)
if [ -f /system/lib/modules/adsprpc.ko ] && ! grep -q '^silvering_root ' /proc/modules 2>/dev/null; then
    insmod /system/lib/modules/adsprpc.ko
fi
EOF
    fi
else
    for helper in silvering-ota-apply silvering-sessiond; do
        [ ! -e "$stage/system/bin/$helper" ] || {
            echo "SILVERING_ENABLE_ROOT=0 must not include /system/bin/$helper" >&2; exit 1; }
    done
    if [ -f "$stage/system/lib/modules/adsprpc.ko" ] &&
            { grep -qa 'silvering_root' "$stage/system/lib/modules/adsprpc.ko" ||
              grep -qa 'Silvering opt-in' "$stage/system/lib/modules/adsprpc.ko"; }; then
        echo "SILVERING_ENABLE_ROOT=0 must not include Silvering opt-in /system/lib/modules/adsprpc.ko" >&2
        exit 1
    fi
fi
# Every app must verify as Android 6 verifies it (ApkSigners.java), none may
# carry one of AOSP's public keys, and the platform key must be the host's own
# (build.sh passes its folder as SILVERING_KEYS).
mkdir -p "$stage/tools"
javac -nowarn -d "$stage/tools" "$here/ApkSigners.java"
( cd "$stage/system" && find . -name '*.apk' -type f -print0 | sort -z \
    | xargs -0 -r java -cp "$stage/tools" ApkSigners ) > "$stage/signers.txt"
python "$here/stage.py" check-signers "$stage/system" build/target/product/security \
    "${SILVERING_KEYS:?build Silvering with build.sh}/platform.x509.pem" < "$stage/signers.txt"

# Owners and modes: fs_config's defaults for the whole tree, with the unit's
# own for its files.
( cd "$stage" && find system -mindepth 1 \( -type d -printf '%p/\n' \) -o -printf '%p\n' ) | sort \
    | { echo "system/"; cat; } | fs_config -C -D "$OUT/system" > "$stage/fs_config.defaults"
python "$here/stage.py" fs-config "$unit" < "$stage/fs_config.defaults" > "$stage/fs_config.txt"
python "$here/stage.py" build-image "$stage/system" "$info" "$stage/image/system.img" "$stage/fs_config.txt"

# Read the image back. debugfs cannot dump the root folder itself, so the
# root's entries are listed from the image and each is dumped on its own.
raw=$stage/image/system.raw.img
simg2img "$stage/image/system.img" "$raw" 2>/dev/null || cp "$stage/image/system.img" "$raw"
debugfs -R "ls -p /" "$raw" 2>/dev/null | awk -F/ 'NF >= 7 && $6 != "." && $6 != ".." && $6 != "lost+found" { print $6 }' \
    | sort > "$stage/image-root.txt"
( cd "$stage/system" && ls -A ) | sort > "$stage/stage-root.txt"
if ! cmp -s "$stage/image-root.txt" "$stage/stage-root.txt"; then
    echo "system.img's top level differs from the staged tree:" >&2
    diff "$stage/stage-root.txt" "$stage/image-root.txt" >&2 || true
    exit 1
fi
while IFS= read -r entry; do
    printf 'rdump "/%s" "%s"\n' "$entry" "$stage/check"
done < "$stage/image-root.txt" > "$stage/rdump.cmds"
debugfs -f "$stage/rdump.cmds" "$raw" > "$stage/rdump.log" 2>&1 || true
if ! diff -r --no-dereference -x lost+found "$stage/system" "$stage/check" > "$stage/check.diff" 2>&1; then
    echo "system.img does not hold the staged tree:" >&2
    head -n 20 "$stage/check.diff" >&2
    tail -n 5 "$stage/rdump.log" >&2
    exit 1
fi
python "$here/stage.py" check-commands "$unit" > "$stage/meta.cmds"
debugfs -f "$stage/meta.cmds" "$raw" 2>/dev/null | python "$here/stage.py" check-meta "$unit"
rm -f "$raw"

unlock "$stage/check"
# A new folder of its own: never one that is already there, nor a link to elsewhere.
mkdir -p "$(dirname "$dest")"
if [ -e "$dest" ] || [ -L "$dest" ]; then
    echo "$dest already exists: an image folder is never reused" >&2
    exit 1
fi
mkdir "$dest"
chmod 600 "$stage/image/system.img"
mv "$stage/image/system.img" "$dest/system.img"
cp "$unit/unit.json" "$dest/unit.json"
( cd "$dest" && sha256sum system.img > system.img.sha256 )
echo "system.img: $dest ($(du -h "$dest/system.img" | cut -f1)); contents, owners and modes checked"
