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

// sockets.cpp dispatches these before service_to_fd. Keep CAF's JDWP module
// out of this worker: only the USB daemon owns the VM tracking socket.
asocket* create_jdwp_service_socket() { return nullptr; }
asocket* create_jdwp_tracker_service_socket() { return nullptr; }
int create_jdwp_connection_fd(int) { return -1; }

void framebuffer_service(int, void*) { abort(); }
void remount_service(int, void*) { abort(); }
void set_verity_enabled_state_service(int, void*) { abort(); }
