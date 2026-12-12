LOCAL_PATH := $(call my-dir)

include $(CLEAR_VARS)
LOCAL_MODULE := ssr_setup
LOCAL_MODULE_TAGS := optional
LOCAL_CFLAGS := -std=gnu99 -Wall -Werror
LOCAL_SRC_FILES := ssr_setup.c
LOCAL_SHARED_LIBRARIES := libcutils liblog
include $(BUILD_EXECUTABLE)
