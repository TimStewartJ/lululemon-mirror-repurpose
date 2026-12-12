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

static void read_name(const char *subsys, char *name, size_t size)
{
    char path[256];
    snprintf(path, sizeof(path), SUBSYS_DIR "/%s/name", subsys);
    name[0] = '\0';
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    if (fd < 0)
        return;
    ssize_t n = read(fd, name, size - 1);
    close(fd);
    if (n <= 0) {
        name[0] = '\0';
        return;
    }
    name[n] = '\0';
    name[strcspn(name, "\r\n")] = '\0';
}

int main(void)
{
    char wanted[PROPERTY_VALUE_MAX];
    property_get("persist.sys.ssr.restart_level", wanted, "ALL_ENABLE");
    const char *level = strcmp(wanted, "ALL_DISABLE") == 0 ? "SYSTEM" : "RELATED";
    int failures = 0, set = 0;

    DIR *dir = opendir(SUBSYS_DIR);
    if (!dir) {
        ALOGE("opendir %s: %s", SUBSYS_DIR, strerror(errno));
        failures++;
    } else {
        struct dirent *entry;
        while ((entry = readdir(dir)) != NULL) {
            if (strncmp(entry->d_name, "subsys", 6) != 0)
                continue;
            char name[64], path[256];
            read_name(entry->d_name, name, sizeof(name));
            snprintf(path, sizeof(path), SUBSYS_DIR "/%s/restart_level", entry->d_name);
            if (write_text(path, level) == 0) {
                set++;
                ALOGI("%s (%s): restart level %s", entry->d_name, name[0] ? name : "?", level);
            } else {
                failures++;
            }
        }
        closedir(dir);
    }
    if (write_text("/sys/module/subsystem_restart/parameters/enable_ramdumps", "0") != 0)
        failures++;
    if (write_text("/sys/module/msm_poweroff/parameters/download_mode", "0") != 0)
        failures++;
    ALOGI("%d subsystems set to %s, %d failures", set, level, failures);
    return failures ? 1 : 0;
}
