// Compile CAF's service implementations, but not the stock dispatch table as our entry point.
#define service_to_fd caf_service_to_fd
#include "../../../../system/core/adb/services.cpp"
#undef service_to_fd

int service_to_fd(const char* name) {
    if (!strncmp(name, "shell:", 6) || !strncmp(name, "exec:", 5) ||
        !strcmp(name, "sync:") || !strncmp(name, "localabstract:", 14) ||
        !strncmp(name, "tcp:", 4)) {
        return caf_service_to_fd(name);
    }
    return -1;
}

void framebuffer_service(int, void*) { abort(); }
void remount_service(int, void*) { abort(); }
void set_verity_enabled_state_service(int, void*) { abort(); }
