/*
 * Silvering's ssr_setup: the board's init starts /system/bin/ssr_setup (domain ssr_setup) when
 * persist.sys.ssr.restart_level is set, which Silvering's build.prop does. Qualcomm's own program is
 * not in the image, and without it every subsystem keeps the kernel's default restart level, SYSTEM:
 * a crash of the modem or of the Wi-Fi core then panics the kernel, and with the kernel's default
 * download_mode the chip resets into its download mode (USB 05c6:9008) instead of Android.
 *
 * This sets each subsystem to RELATED (restart the subsystem alone, Android stays up) unless the
 * property is ALL_DISABLE, turns off subsystem RAM dumps, and turns off download mode, so that a
 * kernel panic restarts the unit into Android rather than leaving it in download mode.
 */
#define LOG_TAG "ssr_setup"

#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

#include <cutils/log.h>
#include <cutils/properties.h>

#define SUBSYS_DIR "/sys/bus/msm_subsys/devices"

static int write_text(const char *path, const char *text)
{
    int fd = open(path, O_WRONLY | O_CLOEXEC);
    if (fd < 0) {
        ALOGE("open %s: %s", path, strerror(errno));
        return -1;
    }
    size_t len = strlen(text);
    ssize_t n = write(fd, text, len);
    int saved = errno;
    close(fd);
    if (n != (ssize_t)len) {
        ALOGE("write %s to %s: %s", text, path, n < 0 ? strerror(saved) : "short write");
        return -1;
    }
    ALOGI("%s <- %s", path, text);
    return 0;
}

static int read_text(const char *path, char *buf, size_t size)
{
    buf[0] = '\0';
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    if (fd < 0)
        return -1;
    ssize_t n = read(fd, buf, size - 1);
    close(fd);
    if (n <= 0)
        return -1;
    buf[n] = '\0';
    buf[strcspn(buf, "\r\n")] = '\0';
    return 0;
}

static void read_name(const char *subsys, char *name, size_t size)
{
    char path[256];
    snprintf(path, sizeof(path), SUBSYS_DIR "/%s/name", subsys);
    read_text(path, name, size);
}

/* One pass over every subsystem: set its level and read it back. Returns how many are not (yet) at the
 * level, or -1 if the folder cannot be read; *seen counts the subsystems found. */
static int set_all(const char *level, int *seen, int log_each)
{
    DIR *dir = opendir(SUBSYS_DIR);
    if (!dir) {
        ALOGE("opendir %s: %s", SUBSYS_DIR, strerror(errno));
        return -1;
    }
    int wrong = 0;
    *seen = 0;
    struct dirent *entry;
    while ((entry = readdir(dir)) != NULL) {
        if (strncmp(entry->d_name, "subsys", 6) != 0)
            continue;
        (*seen)++;
        char name[64], path[512], now[32];
        read_name(entry->d_name, name, sizeof(name));
        snprintf(path, sizeof(path), SUBSYS_DIR "/%s/restart_level", entry->d_name);
        if (read_text(path, now, sizeof(now)) == 0 && strcmp(now, level) == 0)
            continue;
        write_text(path, level);
        if (read_text(path, now, sizeof(now)) != 0 || strcmp(now, level) != 0) {
            wrong++;
            ALOGE("%s (%s): restart level reads %s, not %s", entry->d_name, name[0] ? name : "?",
                  now[0] ? now : "nothing", level);
        } else if (log_each) {
            ALOGI("%s (%s): restart level %s", entry->d_name, name[0] ? name : "?", level);
        }
    }
    closedir(dir);
    return wrong;
}

int main(void)
{
    char wanted[PROPERTY_VALUE_MAX];
    int failures = 0, pass;
    const char *level = "RELATED";

    if (write_text("/sys/module/msm_poweroff/parameters/download_mode", "0") != 0)
        failures++;
    if (write_text("/sys/module/subsystem_restart/parameters/enable_ramdumps", "0") != 0)
        failures++;

    /* Subsystems register as their drivers probe, some of them late, and the property may change: keep
     * setting and checking, quickly at first and then every five seconds for as long as the unit runs
     * (init does not start this again for a property change while it runs, so it never exits). */
    int seen = 0, wrong = -1, last_seen = -1;
    const char *last_level = NULL;
    for (pass = 0;; pass++) {
        property_get("persist.sys.ssr.restart_level", wanted, "ALL_ENABLE");
        level = strcmp(wanted, "ALL_DISABLE") == 0 ? "SYSTEM" : "RELATED";
        int changed = seen != last_seen || level != last_level;
        wrong = set_all(level, &seen, changed);
        if (changed)
            ALOGI("pass %d: %d subsystems, %d not at %s", pass, seen, wrong, level);
        if (pass == 150)
            ALOGI("%d subsystems, %d not at %s, %d other failures", seen, wrong, level, failures);
        last_seen = seen;
        last_level = level;
        usleep(pass < 50 ? 200000 : pass < 150 ? 1000000 : 5000000);
    }
    return 0;
}
