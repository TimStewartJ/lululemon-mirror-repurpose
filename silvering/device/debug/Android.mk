LOCAL_PATH := $(call my-dir)

include $(CLEAR_VARS)
LOCAL_MODULE := silvering-session
LOCAL_MODULE_TAGS := optional
LOCAL_CLANG := true
LOCAL_CFLAGS := -D_GNU_SOURCE -DADB_HOST=0 -Wall -Werror -Wno-unused-parameter -Wno-deprecated-declarations
LOCAL_C_INCLUDES := system/core/adb
LOCAL_SRC_FILES := session.cpp services.cpp \
    ../../../../system/core/adb/file_sync_service.cpp
LOCAL_STATIC_LIBRARIES := libadbd libbase libmincrypt
LOCAL_SHARED_LIBRARIES := libcutils liblog libselinux
include $(BUILD_EXECUTABLE)

include $(CLEAR_VARS)
LOCAL_PACKAGE_NAME := SilveringDebug
LOCAL_MODULE_TAGS := optional
LOCAL_SRC_FILES := $(call all-java-files-under,.)
LOCAL_CERTIFICATE := platform
LOCAL_JAVA_LIBRARIES := bouncycastle
LOCAL_REQUIRED_MODULES := silvering-session
LOCAL_DEX_PREOPT := false
LOCAL_PROGUARD_ENABLED := disabled
include $(BUILD_PACKAGE)
