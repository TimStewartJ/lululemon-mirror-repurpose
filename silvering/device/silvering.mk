# Silvering for MSM8916 MIRROR units: Qualcomm's msm8916_64 product from the
# same CAF release as the factory image, with Mirror Home as the home screen.
# The board's own boot image and kernel stay; only system and userdata change.
$(call inherit-product, device/qcom/msm8916_64/msm8916_64.mk)

PRODUCT_NAME := silvering
PRODUCT_DEVICE := msm8916_64
PRODUCT_BRAND := mirror
PRODUCT_MODEL := MIRROR
PRODUCT_MANUFACTURER := Silvering

# Silvering resource overlays ahead of inherited device overlays (e.g.
# config_screenBrightnessSettingMinimum=0 so sleep reaches brightness 0 instead of 10/255).
DEVICE_PACKAGE_OVERLAYS := device/mirror/silvering/overlay $(DEVICE_PACKAGE_OVERLAYS)

PRODUCT_PACKAGES += MirrorHome MirrorUpdater SilveringDebug ssr_setup rmt_storage

# Opt-in persistent root (silvering-sessiond makes su work over private Wi-Fi debugging) and
# signed early-boot wireless system.img OTA applier.
# Disabled by default (SILVERING_ENABLE_ROOT=0) so standard builds keep SELinux enforcing.
ifeq ($(SILVERING_ENABLE_ROOT),1)
PRODUCT_PACKAGES += silvering-ota-apply silvering-sessiond
endif

# An owner's own additions that cannot be published (for example a camera daemon built from vendor
# source) live in the build host's source tree at vendor/mirror-private, never in this repository.
$(call inherit-product-if-exists, vendor/mirror-private/camera/camera.mk)

# Subsystem crashes must not take the unit down. The board's init starts ssr_setup when this property is
# set; Silvering's own ssr_setup (device/ssr) sets every subsystem to RELATED, turns off RAM dumps and turns
# off download mode, so a modem or Wi-Fi core crash restarts that core alone and a kernel panic restarts
# Android instead of leaving the chip in download mode (05c6:9008). Without it the kernel's default,
# SYSTEM, turned the first modem crash into a reset loop (first flash, 2026-12-11).
PRODUCT_PROPERTY_OVERRIDES += \
    persist.sys.ssr.restart_level=ALL_ENABLE \
    persist.sys.ssr.enable_ramdumps=0

# Platform, shared, media and default apps are signed with the build host's
# own keys (build.sh makes them once and passes their folder), never AOSP's
# public test keys, whose platform key would let anyone sign an app with
# system rights. The build is tagged dev-keys.
ifeq ($(SILVERING_KEYS),)
$(error SILVERING_KEYS is not set: build Silvering with build.sh)
endif
PRODUCT_DEFAULT_DEV_CERTIFICATE := $(SILVERING_KEYS)/releasekey

# The board's own files (Qualcomm's libraries, the unit's kernel modules and
# configuration) are not part of the product: build.sh lays them over the
# finished /system with stage-image.sh, so they always win.
