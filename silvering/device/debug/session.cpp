// One authenticated CAF device transport. No daemon startup, USB, JDWP or network listener.
#include <fcntl.h>
#include <signal.h>
#include <sys/prctl.h>
#include <sys/socket.h>
#include <thread>
#include <unistd.h>

#include <mincrypt/rsa.h>
#include <mincrypt/sha.h>
#include "sysdeps.h"
#include "adb.h"
#include "adb_auth.h"
#include "adb_io.h"
#include "transport.h"

static RSAPublicKey owner;
static bool challenged;

int adb_auth_generate_token(void* token, size_t length) {
    int fd = unix_open("/dev/urandom", O_RDONLY | O_CLOEXEC);
    if (fd < 0 || length != SHA_DIGEST_SIZE || !ReadFdExactly(fd, token, length)) _exit(1);
    adb_close(fd);
    challenged = true;
    return length;
}

int adb_auth_verify(uint8_t* token, uint8_t* sig, int length) {
    if (!challenged || length != RSANUMBYTES) return 0;
    challenged = false;
    return RSA_verify(&owner, sig, length, token, SHA_DIGEST_SIZE);
}

void adb_auth_confirm_key(unsigned char*, size_t, atransport*) {
    _exit(1);  // Never prompt or authorize another computer over Wi-Fi.
}

static void copy(int from, int to) {
    char buf[16384];
    for (;;) {
        ssize_t n = adb_read(from, buf, sizeof(buf));
        if (n <= 0 || !WriteFdExactly(to, buf, n)) _exit(n == 0 ? 0 : 1);
    }
}

int main() {
    if (getuid() != 2000 || geteuid() != 2000 || !auth_required ||
        prctl(PR_SET_PDEATHSIG, SIGKILL) || getppid() == 1) return 1;
    alarm(900);
    // The broker supplies the still-authorized public key before any peer bytes.
    static_assert(sizeof(owner) == 524, "expected Android 6 ADB key");
    if (!ReadFdExactly(0, &owner, sizeof(owner)) || owner.len != RSANUMWORDS ||
        (owner.exponent != 3 && owner.exponent != 65537)) return 1;

    int in = fcntl(0, F_DUPFD_CLOEXEC, 3);
    int out = fcntl(1, F_DUPFD_CLOEXEC, 3);
    int sink = unix_open("/dev/null", O_RDWR | O_CLOEXEC);
    int pair[2];
    if (in < 0 || out < 0 || sink < 0 || dup2(sink, 0) < 0 || dup2(sink, 1) < 0 ||
        dup2(sink, 2) < 0 || unix_socketpair(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0, pair)) return 1;
    adb_close(sink);
    init_transport_registration();
    if (register_socket_transport(pair[0], "host", 0, 1) != 0) return 1;
    std::thread(copy, in, pair[1]).detach();
    std::thread(copy, pair[1], out).detach();
    fdevent_loop();
    return 1;
}
