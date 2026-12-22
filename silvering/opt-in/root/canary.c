/* SPDX-License-Identifier: GPL-2.0 */
/*
 * Minimal zero-effect ABI canary module for Silvering opt-in root validation.
 * Loads cleanly, prints one confirmation line to dmesg, and unloads cleanly.
 */

#include <linux/init.h>
#include <linux/kernel.h>
#include <linux/module.h>

static int __init silvering_canary_init(void)
{
	printk("silvering_canary: loaded\n");
	return 0;
}

static void __exit silvering_canary_exit(void)
{
}

module_init(silvering_canary_init);
module_exit(silvering_canary_exit);

MODULE_LICENSE("GPL");
MODULE_AUTHOR("Silvering");
MODULE_DESCRIPTION("Minimal ABI canary kernel module");
