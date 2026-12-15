LOCAL_PATH := $(call my-dir)

include $(CLEAR_VARS)
LOCAL_MODULE := rmt_storage
LOCAL_MODULE_TAGS := optional
LOCAL_CFLAGS := -std=gnu99 -Wall -Werror
LOCAL_SRC_FILES := rmt_storage.c
LOCAL_SHARED_LIBRARIES := liblog
include $(BUILD_EXECUTABLE)
