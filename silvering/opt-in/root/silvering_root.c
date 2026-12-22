/*
 * SPDX-License-Identifier: GPL-2.0-only
 *
 * Silvering opt-in root & early-boot system OTA helper kernel module.
 *
 * Built freestanding for AArch64 Linux 3.10.49 kernels with CONFIG_MODVERSIONS=y,
 * CONFIG_MODULE_SIG=n, CONFIG_KALLSYMS_ALL=y, and CONFIG_SECURITY_SELINUX_DEVELOP=y.
 *
 * What this module does at boot (loaded via init's `insmod /system/lib/modules/adsprpc.ko`
 * or fallback from init.qcom.post_boot.sh):
 *   1. Sets the kernel's `selinux_enforcing` variable to 0 (Permissive) so that
 *      authorized owner debugging over USB or Silvering's mTLS wifi_adb
 *      (/system/xbin/su) has uid 0 access without opening raw TCP ADB or any root command dropbox.
 *   2. Synchronously invokes `/system/bin/silvering-ota-apply` with kernel
 *      capabilities via `call_usermodehelper(..., UMH_WAIT_PROC)` before Android's
 *      framework starts. On normal boots (no `/data/silvering-ota/pending`), that
 *      helper exits 0 in milliseconds; when a signed, verified update is staged,
 *      it copies itself to tmpfs RAM, writes the update, verifies the partition
 *      hash, and reboots cleanly.
 *   3. Starts `/system/bin/silvering-sessiond`, which opens the private Wi-Fi debugging
 *      session with a full capability bounding set so that su works in it. Anything that
 *      Android starts has lost those capabilities for good.
 *
 * `/system` is intentionally kept mounted read-only during normal operation.
 */

#include "silvering_abi.h"

#define UMH_WAIT_EXEC 1
#define UMH_WAIT_PROC 2

extern int printk(const char *fmt, ...);
extern unsigned long kallsyms_lookup_name(const char *name);
extern int call_usermodehelper(char *path, char **argv, char **envp, int wait);

/* Compile-time layout assertions against ABI extracted from the unit's kernel. */
_Static_assert(SILVERING_OFF_NAME + 56 <= SILVERING_OFF_INIT,
               "struct module name overlaps init");
_Static_assert(SILVERING_OFF_INIT + 8 <= SILVERING_OFF_EXIT,
               "struct module init overlaps exit");
_Static_assert(SILVERING_OFF_EXIT + 8 <= SILVERING_MODULE_SIZE,
               "struct module exit exceeds module size");

int init_module(void)
{
    unsigned long enforcing_addr;
    static char path[] = "/system/bin/silvering-ota-apply";
    static char arg1[] = "--stage-dir";
    static char arg2[] = "/data/silvering-ota";
    static char arg3[] = "--target";
    static char arg4[] = "/dev/block/bootdevice/by-name/system";
    static char session[] = "/system/bin/silvering-sessiond";
    static char env0[] = "HOME=/";
    static char env1[] = "PATH=/sbin:/system/sbin:/system/bin:/system/xbin";
    char *argv[] = { path, arg1, arg2, arg3, arg4, (char *)0 };
    char *session_argv[] = { session, (char *)0 };
    char *envp[] = { env0, env1, (char *)0 };
    int rc;

    enforcing_addr = kallsyms_lookup_name("selinux_enforcing");
    if (enforcing_addr != 0UL) {
        *(volatile int *)enforcing_addr = 0;
        printk("\0016silvering_root: SELinux set permissive\n");
    } else {
        printk("\0014silvering_root: selinux_enforcing symbol not found\n");
    }

    rc = call_usermodehelper(path, argv, envp, UMH_WAIT_PROC);
    if (rc != 0) {
        printk("\0014silvering_root: ota helper exited with %d\n", rc);
    }

    /* Wait only for the exec: this one keeps running. */
    rc = call_usermodehelper(session, session_argv, envp, UMH_WAIT_EXEC);
    if (rc != 0) {
        printk("\0014silvering_root: session helper did not start: %d\n", rc);
    }

    return 0;
}

void cleanup_module(void)
{
    printk("\0016silvering_root: unloaded\n");
}

struct silvering_this_module {
    unsigned char pad0[SILVERING_OFF_NAME];
    char name[56];
    unsigned char pad1[SILVERING_OFF_INIT - (SILVERING_OFF_NAME + 56)];
    int (*init)(void);
    unsigned char pad2[SILVERING_OFF_EXIT - (SILVERING_OFF_INIT + 8)];
    void (*exit)(void);
    unsigned char pad3[SILVERING_MODULE_SIZE - (SILVERING_OFF_EXIT + 8)];
};

_Static_assert(sizeof(struct silvering_this_module) == SILVERING_MODULE_SIZE,
               "struct silvering_this_module size mismatch");
_Static_assert(__builtin_offsetof(struct silvering_this_module, name) == SILVERING_OFF_NAME,
               "name offset mismatch");
_Static_assert(__builtin_offsetof(struct silvering_this_module, init) == SILVERING_OFF_INIT,
               "init offset mismatch");
_Static_assert(__builtin_offsetof(struct silvering_this_module, exit) == SILVERING_OFF_EXIT,
               "exit offset mismatch");

__attribute__((section(".gnu.linkonce.this_module"), aligned(8), used))
struct silvering_this_module __this_module = {
    .name = "silvering_root",
    .init = init_module,
    .exit = cleanup_module,
};

struct modversion_info {
    unsigned long crc;
    char name[56];
};

_Static_assert(sizeof(struct modversion_info) == 64, "modversion_info must be 64 bytes");

__attribute__((section("__versions"), aligned(8), used))
static const struct modversion_info ____versions[] = {
    { SILVERING_CRC_MODULE_LAYOUT,        "module_layout" },
    { SILVERING_CRC_PRINTK,               "printk" },
    { SILVERING_CRC_KALLSYMS_LOOKUP_NAME, "kallsyms_lookup_name" },
    { SILVERING_CRC_CALL_USERMODEHELPER,  "call_usermodehelper" },
};

__attribute__((section(".modinfo"), aligned(1), used))
static const char modinfo_license[] = "license=GPL";

__attribute__((section(".modinfo"), aligned(1), used))
static const char modinfo_description[] =
    "description=Silvering opt-in root and early-boot system OTA helper";

__attribute__((section(".modinfo"), aligned(1), used))
static const char modinfo_author[] = "author=Mirror Repurpose contributors";

__attribute__((section(".modinfo"), aligned(1), used))
static const char modinfo_depends[] = "depends=";

__attribute__((section(".modinfo"), aligned(1), used))
static const char modinfo_vermagic[] = "vermagic=" SILVERING_VERMAGIC;
