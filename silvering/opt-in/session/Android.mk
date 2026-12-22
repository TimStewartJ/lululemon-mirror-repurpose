LOCAL_PATH := $(call my-dir)

ifeq ($(SILVERING_ENABLE_ROOT),1)

include $(CLEAR_VARS)
LOCAL_MODULE := silvering-sessiond
LOCAL_MODULE_TAGS := optional
LOCAL_FORCE_STATIC_EXECUTABLE := true
LOCAL_CFLAGS := -std=gnu99 -Wall -Wextra -Werror
LOCAL_SRC_FILES := silvering_sessiond.c
LOCAL_STATIC_LIBRARIES := libc
include $(BUILD_EXECUTABLE)

endif
