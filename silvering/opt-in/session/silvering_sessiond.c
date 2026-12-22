/*
 * silvering-sessiond: opens the private Wi-Fi debugging session for SilveringDebug, so that
 * /system/xbin/su works in it. SILVERING_ENABLE_ROOT=1 builds only.
 *
 * Android starts every app with an empty capability bounding set, which its children keep: su
 * from a session started by the app can never become root. The opt-in kernel module starts this
 * daemon instead, with a full bounding set. The session itself still runs as the shell user with
 * no capabilities; only su gains any.
 *
 * It has no network access and takes no input: a connection from the shell user to a root-owned
 * local socket starts one fixed program with that connection as its input and output. The app has
 * by then authenticated the enrolled computer (Broker.java), and the session checks its ADB key
 * and ends itself after 15 minutes (session.cpp). When the app closes the connection, this daemon
 * kills the session.
 */
#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif
#include <errno.h>
#include <fcntl.h>
#include <grp.h>
#include <limits.h>
#include <poll.h>
#include <signal.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <unistd.h>

#define SHELL_ID 2000
#define MAX_SESSIONS 2
#define ENV_BYTES 16384
#define ENV_COUNT 128

static const char *socket_path = "/dev/socket/silvering-sessiond";
static const char *session_path = "/system/bin/silvering-session";
static uid_t client_uid = SHELL_ID;

static struct session {
    pid_t pid; /* 0 when free. */
    int conn;
    bool killed;
} sessions[MAX_SESSIONS];

/* The groups Android 6's adbd gives its shell: input, log, adb, sdcard_rw, sdcard_r,
 * net_bt_admin, net_bt, inet, net_bw_stats; and media_rw (1023), which the app has. */
static const gid_t shell_groups[] = {1004, 1007, 1011, 1015, 1023, 1028, 3001, 3002, 3003, 3006};

static bool write_file(const char *path, const char *value) {
    int fd = open(path, O_WRONLY | O_CLOEXEC);
    if (fd < 0) return false;
    size_t len = strlen(value);
    bool ok = write(fd, value, len) == (ssize_t)len;
    close(fd);
    return ok;
}

/* The client's own environment (BOOTCLASSPATH, ANDROID_ROOT and so on), which the session had
 * when the app started it. It grants nothing: the session runs as the client's user. */
static char **client_environment(pid_t pid) {
    static char buf[ENV_BYTES + 1];
    static char *env[ENV_COUNT + 1];
    char path[64];
    size_t used = 0, count = 0;
    snprintf(path, sizeof(path), "/proc/%d/environ", (int)pid);
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    if (fd >= 0) {
        ssize_t n;
        while (used < ENV_BYTES && (n = read(fd, buf + used, ENV_BYTES - used)) > 0) used += (size_t)n;
        close(fd);
    }
    buf[used] = '\0';
    for (char *p = buf; p < buf + used && count < ENV_COUNT; p += strlen(p) + 1) {
        if (strchr(p, '=') != NULL) env[count++] = p;
    }
    env[count] = NULL;
    return env;
}

static void run_session(int conn, char **env, const sigset_t *mask) {
    char *const argv[] = {(char *)session_path, NULL};
    int sink = open("/dev/null", O_RDWR | O_CLOEXEC);
    if (sink < 0 || dup2(conn, 0) < 0 || dup2(conn, 1) < 0) _exit(126);
    signal(SIGCHLD, SIG_DFL);
    sigprocmask(SIG_SETMASK, mask, NULL);
    setsid();
    umask(022);
    (void)write_file("/proc/self/oom_score_adj", "0");
    /* Android's property and service managers read the enforcing state before the module changes
     * it, and keep refusing callers their policy does not know. Stay the ADB shell for them. */
    if (!write_file("/proc/self/attr/exec", "u:r:shell:s0")) {
        fprintf(stderr, "<4>silvering-sessiond: cannot set the shell context: %s\n", strerror(errno));
    }
#ifdef SILVERING_SESSIOND_TEST_MODE
    if (getuid() == 0)
#endif
    if (setgroups(sizeof(shell_groups) / sizeof(shell_groups[0]), shell_groups) != 0 ||
        setresgid(SHELL_ID, SHELL_ID, SHELL_ID) != 0 || setresuid(SHELL_ID, SHELL_ID, SHELL_ID) != 0) {
        fprintf(stderr, "<3>silvering-sessiond: cannot become the shell user: %s\n", strerror(errno));
        _exit(126);
    }
    if (chdir("/") != 0 || dup2(sink, 2) < 0) _exit(126);
    /* Every other descriptor is close-on-exec. */
    execve(session_path, argv, env);
    _exit(127);
}

static int listen_socket(void) {
    struct sockaddr_un addr;
    memset(&addr, 0, sizeof(addr));
    addr.sun_family = AF_UNIX;
    if (strlen(socket_path) >= sizeof(addr.sun_path)) {
        errno = ENAMETOOLONG;
        return -1;
    }
    strcpy(addr.sun_path, socket_path);
    int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (fd < 0) return -1;
    (void)unlink(socket_path);
    umask(0177);
    if (bind(fd, (struct sockaddr *)&addr, sizeof(addr)) != 0 ||
#ifdef SILVERING_SESSIOND_TEST_MODE
        (getuid() == 0 && chown(socket_path, 0, client_uid) != 0) ||
#else
        chown(socket_path, 0, SHELL_ID) != 0 ||
#endif
        chmod(socket_path, 0660) != 0 || listen(fd, 8) != 0) {
        int err = errno;
        close(fd);
        errno = err;
        return -1;
    }
    return fd;
}

static void child_ended(int sig) {
    (void)sig; /* Only interrupts ppoll. */
}

static void accept_client(int server, const sigset_t *session_mask) {
    int conn = accept4(server, NULL, NULL, SOCK_CLOEXEC);
    if (conn < 0) {
        if (errno != EINTR && errno != ECONNABORTED && errno != EAGAIN) {
            fprintf(stderr, "<3>silvering-sessiond: accept: %s\n", strerror(errno));
            sleep(1);
        }
        return;
    }
    struct session *free_slot = NULL;
    for (int i = 0; i < MAX_SESSIONS; i++) {
        if (sessions[i].pid <= 0) free_slot = &sessions[i];
    }
    struct ucred peer;
    socklen_t len = sizeof(peer);
    if (getsockopt(conn, SOL_SOCKET, SO_PEERCRED, &peer, &len) != 0 || peer.uid != client_uid) {
        fprintf(stderr, "<4>silvering-sessiond: refused a client that is not the shell user\n");
    } else if (free_slot == NULL) {
        fprintf(stderr, "<4>silvering-sessiond: refused, %d sessions are open\n", MAX_SESSIONS);
    } else {
        char **env = client_environment(peer.pid);
        pid_t pid = fork();
        if (pid == 0) run_session(conn, env, session_mask);
        if (pid > 0) {
            free_slot->pid = pid;
            free_slot->conn = conn;
            free_slot->killed = false;
            fprintf(stderr, "<6>silvering-sessiond: session %d\n", (int)pid);
            return;
        }
        fprintf(stderr, "<3>silvering-sessiond: fork: %s\n", strerror(errno));
    }
    close(conn);
}

int main(int argc, char **argv) {
#ifdef SILVERING_SESSIOND_TEST_MODE
    if (argc != 4) return 2;
    socket_path = argv[1];
    session_path = argv[2];
    client_uid = (uid_t)strtoul(argv[3], NULL, 10);
#else
    (void)argv;
    if (argc != 1 || getuid() != 0) return 2;
    /* The kernel starts its helpers with no open files. Fill 0, 1 and 2 before anything else. */
    int fd;
    do {
        fd = open("/dev/null", O_RDWR);
    } while (fd >= 0 && fd < 2);
    if (fd < 0) return 1;
    if (fd > 2) close(fd);
    int kmsg = open("/dev/kmsg", O_WRONLY | O_CLOEXEC);
    if (kmsg >= 0) {
        dup2(kmsg, 2);
        close(kmsg);
    }
    (void)write_file("/proc/self/oom_score_adj", "-800");
#endif
    setvbuf(stderr, NULL, _IOLBF, 512); /* One kernel log record per line. */

    int server = listen_socket();
    if (server < 0) {
        fprintf(stderr, "<3>silvering-sessiond: cannot listen: %s\n", strerror(errno));
        return 1;
    }
    fprintf(stderr, "<6>silvering-sessiond: ready\n");

    /* SIGCHLD is let in only while waiting, so that no exit is missed between the checks. */
    sigset_t waiting, blocked;
    struct sigaction action;
    memset(&action, 0, sizeof(action));
    action.sa_handler = child_ended;
    sigaction(SIGCHLD, &action, NULL);
    sigemptyset(&blocked);
    sigaddset(&blocked, SIGCHLD);
    sigprocmask(SIG_BLOCK, &blocked, &waiting);
    sigdelset(&waiting, SIGCHLD);

    for (;;) {
        /* No events are asked of the sessions: a hang-up is always reported. */
        struct pollfd fds[1 + MAX_SESSIONS];
        fds[0].fd = server;
        fds[0].events = POLLIN;
        for (int i = 0; i < MAX_SESSIONS; i++) {
            fds[1 + i].fd = sessions[i].pid > 0 && !sessions[i].killed ? sessions[i].conn : -1;
            fds[1 + i].events = 0;
        }
        for (int i = 0; i <= MAX_SESSIONS; i++) fds[i].revents = 0;
        if (ppoll(fds, 1 + MAX_SESSIONS, NULL, &waiting) < 0 && errno != EINTR) {
            fprintf(stderr, "<3>silvering-sessiond: poll: %s\n", strerror(errno));
            sleep(1);
            continue;
        }

        for (int i = 0; i < MAX_SESSIONS; i++) {
            struct session *one = &sessions[i];
            if (one->pid <= 0) continue;
            /* The app closed the connection (the computer left, time ran out, or the enrollment
             * was revoked) or died. A stalled session would not notice by itself. */
            if ((fds[1 + i].revents & (POLLHUP | POLLERR | POLLNVAL)) != 0) {
                kill(one->pid, SIGKILL);
                one->killed = true;
            }
            if (waitpid(one->pid, NULL, WNOHANG) != 0) {
                shutdown(one->conn, SHUT_RDWR); /* Tell the app, whoever else holds it open. */
                close(one->conn);
                one->pid = 0;
            }
        }
        if ((fds[0].revents & POLLIN) != 0) accept_client(server, &waiting);
    }
}
