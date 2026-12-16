LOCAL_PATH := $(call my-dir)

ifeq ($(SILVERING_ENABLE_ROOT),1)

ifeq ($(SILVERING_KEYS),)
$(error SILVERING_KEYS is not set: silvering-ota-apply requires $(SILVERING_KEYS)/releasekey.x509.pem)
endif

include $(CLEAR_VARS)
LOCAL_MODULE := silvering-ota-apply
LOCAL_MODULE_CLASS := EXECUTABLES
LOCAL_MODULE_TAGS := optional
LOCAL_FORCE_STATIC_EXECUTABLE := true
LOCAL_CFLAGS := -std=gnu99 -Wall -Wextra -Werror
LOCAL_SRC_FILES := silvering_ota_apply.c
LOCAL_STATIC_LIBRARIES := libc

intermediates := $(call local-generated-sources-dir)
GEN_PUBKEY_HDR := $(intermediates)/silvering_ota_pubkey.h
GEN_PUBKEY_SCRIPT := $(LOCAL_PATH)/gen_pubkey_header.py
RELEASEKEY_CERT := $(SILVERING_KEYS)/releasekey.x509.pem
PLATFORM_CERT := $(SILVERING_KEYS)/platform.x509.pem

$(GEN_PUBKEY_HDR): $(GEN_PUBKEY_SCRIPT) $(RELEASEKEY_CERT) $(PLATFORM_CERT)
	@mkdir -p $(dir $@)
	python $(GEN_PUBKEY_SCRIPT) $(RELEASEKEY_CERT) $@ --platform-cert $(PLATFORM_CERT)

LOCAL_GENERATED_SOURCES += $(GEN_PUBKEY_HDR)
LOCAL_C_INCLUDES += $(intermediates)

include $(BUILD_EXECUTABLE)

endif
