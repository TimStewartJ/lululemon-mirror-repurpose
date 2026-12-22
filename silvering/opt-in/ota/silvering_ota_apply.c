/*
 * silvering_ota_apply.c - Early-boot wireless system.img OTA applier for Silvering.
 *
 * Self-contained C99 with zero external library dependencies:
 *   - Built-in FIPS 180-4 SHA-256
 *   - Built-in RSA-2048 (e = 65537) PKCS#1 v1.5 SHA-256 verification
 *   - Strict manifest.json validation + kernel release gate
 *   - Full sparse image SHA-256 & structural pre-validation before opening target R/W
 *   - Sequential sparse-to-block streaming where CHUNK_TYPE_DONT_CARE explicitly
 *     writes all-zero blocks (never lseeks over stale eMMC blocks)
 *   - Full readback SHA-256 verification against manifest.raw_sha256
 */

#define _GNU_SOURCE

#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <limits.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <time.h>
#include <unistd.h>

#ifdef __linux__
#include <dirent.h>
#include <signal.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/utsname.h>
#ifdef SILVERING_OTA_TEST_MODE
#include <sys/wait.h>
#endif
#ifndef BLKGETSIZE64
#include <linux/fs.h>
#endif
#endif

#ifndef SILVERING_OTA_TEST_MODE
#include "silvering_ota_pubkey.h"
#else
#ifdef SILVERING_OTA_USE_GENERATED_PUBKEY
#include "silvering_ota_pubkey.h"
#else
#define SILVERING_OTA_PUBKEY_BYTES 256U
#define SILVERING_OTA_EXPECTED_PLATFORM_CERT_SHA256 ""
static const uint8_t SILVERING_OTA_PUBKEY_MODULUS[256] = { 0 };
#endif
#endif

#define DEFAULT_STAGE_DIR "/data/silvering-ota"
#define DEFAULT_TARGET_DEV "/dev/block/bootdevice/by-name/system"
#define EXPECTED_SCHEMA "silvering-system-ota/1"

#define RSA2048_BYTES 256U
#define RSA2048_LIMBS 64U
#define SHA256_BYTES 32U
#define SHA256_HEX_LEN 64U
#define MAX_MANIFEST_BYTES (64U * 1024U)
#define IO_BUF_SIZE (256U * 1024U)
#define MAX_SPARSE_BLK_SZ (64U * 1024U * 1024U)
#define MAX_APPLY_ATTEMPTS 3

/* Android sparse format constants */
#define SPARSE_HEADER_MAGIC 0xED26FF3AU
#define SPARSE_HEADER_SIZE 28U
#define CHUNK_HEADER_SIZE 12U
#define CHUNK_TYPE_RAW 0xCAC1U
#define CHUNK_TYPE_FILL 0xCAC2U
#define CHUNK_TYPE_DONT_CARE 0xCAC3U
#define CHUNK_TYPE_CRC32 0xCAC4U

/* ============================================================================
 * Timing & constant-time utilities
 * ========================================================================== */

static uint64_t monotonic_ms(void) {
#if defined(CLOCK_MONOTONIC)
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts) == 0) {
        return (uint64_t)ts.tv_sec * 1000ULL + (uint64_t)(ts.tv_nsec / 1000000L);
    }
#endif
    return (uint64_t)time(NULL) * 1000ULL;
}

static bool ct_memeq(const uint8_t *a, const uint8_t *b, size_t n) {
    uint8_t diff = 0;
    for (size_t i = 0; i < n; i++) {
        diff |= (uint8_t)(a[i] ^ b[i]);
    }
    return diff == 0;
}

/* ============================================================================
 * Self-contained FIPS 180-4 SHA-256
 * ========================================================================== */

typedef struct {
    uint32_t state[8];
    uint64_t total_len;
    uint8_t buf[64];
    size_t buf_len;
} sha256_ctx;

static const uint32_t SHA256_K[64] = {
    0x428a2f98u, 0x71374491u, 0xb5c0fbcfu, 0xe9b5dba5u,
    0x3956c25bu, 0x59f111f1u, 0x923f82a4u, 0xab1c5ed5u,
    0xd807aa98u, 0x12835b01u, 0x243185beu, 0x550c7dc3u,
    0x72be5d74u, 0x80deb1feu, 0x9bdc06a7u, 0xc19bf174u,
    0xe49b69c1u, 0xefbe4786u, 0x0fc19dc6u, 0x240ca1ccu,
    0x2de92c6fu, 0x4a7484aau, 0x5cb0a9dcu, 0x76f988dau,
    0x983e5152u, 0xa831c66du, 0xb00327c8u, 0xbf597fc7u,
    0xc6e00bf3u, 0xd5a79147u, 0x06ca6351u, 0x14292967u,
    0x27b70a85u, 0x2e1b2138u, 0x4d2c6dfcu, 0x53380d13u,
    0x650a7354u, 0x766a0abbu, 0x81c2c92eu, 0x92722c85u,
    0xa2bfe8a1u, 0xa81a664bu, 0xc24b8b70u, 0xc76c51a3u,
    0xd192e819u, 0xd6990624u, 0xf40e3585u, 0x106aa070u,
    0x19a4c116u, 0x1e376c08u, 0x2748774cu, 0x34b0bcb5u,
    0x391c0cb3u, 0x4ed8aa4au, 0x5b9cca4fu, 0x682e6ff3u,
    0x748f82eeu, 0x78a5636fu, 0x84c87814u, 0x8cc70208u,
    0x90befffau, 0xa4506cebu, 0xbef9a3f7u, 0xc67178f2u
};

static inline uint32_t rotr32(uint32_t x, uint32_t n) {
    return (x >> n) | (x << (32u - n));
}

static void sha256_transform(sha256_ctx *ctx, const uint8_t block[64]) {
    uint32_t w[64];
    for (size_t i = 0; i < 16; i++) {
        w[i] = ((uint32_t)block[i * 4] << 24) |
               ((uint32_t)block[i * 4 + 1] << 16) |
               ((uint32_t)block[i * 4 + 2] << 8) |
               ((uint32_t)block[i * 4 + 3]);
    }
    for (size_t i = 16; i < 64; i++) {
        uint32_t s0 = rotr32(w[i - 15], 7) ^ rotr32(w[i - 15], 18) ^ (w[i - 15] >> 3);
        uint32_t s1 = rotr32(w[i - 2], 17) ^ rotr32(w[i - 2], 19) ^ (w[i - 2] >> 10);
        w[i] = w[i - 16] + s0 + w[i - 7] + s1;
    }

    uint32_t a = ctx->state[0];
    uint32_t b = ctx->state[1];
    uint32_t c = ctx->state[2];
    uint32_t d = ctx->state[3];
    uint32_t e = ctx->state[4];
    uint32_t f = ctx->state[5];
    uint32_t g = ctx->state[6];
    uint32_t h = ctx->state[7];

    for (size_t i = 0; i < 64; i++) {
        uint32_t ep1 = rotr32(e, 6) ^ rotr32(e, 11) ^ rotr32(e, 25);
        uint32_t ch = (e & f) ^ ((~e) & g);
        uint32_t temp1 = h + ep1 + ch + SHA256_K[i] + w[i];
        uint32_t ep0 = rotr32(a, 2) ^ rotr32(a, 13) ^ rotr32(a, 22);
        uint32_t maj = (a & b) ^ (a & c) ^ (b & c);
        uint32_t temp2 = ep0 + maj;

        h = g;
        g = f;
        f = e;
        e = d + temp1;
        d = c;
        c = b;
        b = a;
        a = temp1 + temp2;
    }

    ctx->state[0] += a;
    ctx->state[1] += b;
    ctx->state[2] += c;
    ctx->state[3] += d;
    ctx->state[4] += e;
    ctx->state[5] += f;
    ctx->state[6] += g;
    ctx->state[7] += h;
}

static void sha256_init(sha256_ctx *ctx) {
    ctx->state[0] = 0x6a09e667u;
    ctx->state[1] = 0xbb67ae85u;
    ctx->state[2] = 0x3c6ef372u;
    ctx->state[3] = 0xa54ff53au;
    ctx->state[4] = 0x510e527fu;
    ctx->state[5] = 0x9b05688cu;
    ctx->state[6] = 0x1f83d9abu;
    ctx->state[7] = 0x5be0cd19u;
    ctx->total_len = 0;
    ctx->buf_len = 0;
}

static void sha256_update(sha256_ctx *ctx, const uint8_t *data, size_t len) {
    ctx->total_len += (uint64_t)len;
    if (ctx->buf_len > 0) {
        size_t need = 64U - ctx->buf_len;
        if (len < need) {
            memcpy(ctx->buf + ctx->buf_len, data, len);
            ctx->buf_len += len;
            return;
        }
        memcpy(ctx->buf + ctx->buf_len, data, need);
        sha256_transform(ctx, ctx->buf);
        data += need;
        len -= need;
        ctx->buf_len = 0;
    }
    while (len >= 64U) {
        sha256_transform(ctx, data);
        data += 64U;
        len -= 64U;
    }
    if (len > 0) {
        memcpy(ctx->buf, data, len);
        ctx->buf_len = len;
    }
}

static void sha256_final(sha256_ctx *ctx, uint8_t out[SHA256_BYTES]) {
    uint64_t bit_len = ctx->total_len << 3;
    ctx->buf[ctx->buf_len++] = 0x80u;
    if (ctx->buf_len > 56U) {
        memset(ctx->buf + ctx->buf_len, 0, 64U - ctx->buf_len);
        sha256_transform(ctx, ctx->buf);
        ctx->buf_len = 0;
    }
    memset(ctx->buf + ctx->buf_len, 0, 56U - ctx->buf_len);
    for (int i = 0; i < 8; i++) {
        ctx->buf[56 + i] = (uint8_t)(bit_len >> (56 - i * 8));
    }
    sha256_transform(ctx, ctx->buf);
    for (size_t i = 0; i < 8; i++) {
        out[i * 4] = (uint8_t)(ctx->state[i] >> 24);
        out[i * 4 + 1] = (uint8_t)(ctx->state[i] >> 16);
        out[i * 4 + 2] = (uint8_t)(ctx->state[i] >> 8);
        out[i * 4 + 3] = (uint8_t)(ctx->state[i]);
    }
}

static void sha256_hex(const uint8_t digest[SHA256_BYTES], char out[SHA256_HEX_LEN + 1]) {
    static const char hex[] = "0123456789abcdef";
    for (size_t i = 0; i < SHA256_BYTES; i++) {
        out[i * 2] = hex[digest[i] >> 4];
        out[i * 2 + 1] = hex[digest[i] & 0x0fu];
    }
    out[SHA256_HEX_LEN] = '\0';
}

static bool is_valid_sha256_hex(const char *s) {
    if (!s || strlen(s) != SHA256_HEX_LEN) {
        return false;
    }
    for (size_t i = 0; i < SHA256_HEX_LEN; i++) {
        char c = s[i];
        if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) {
            return false;
        }
    }
    return true;
}

/* ============================================================================
 * Self-contained RSA-2048 (e = 65537) PKCS#1 v1.5 SHA-256 verification
 * ========================================================================== */

static void bn_from_be(uint32_t out[RSA2048_LIMBS], const uint8_t in[RSA2048_BYTES]) {
    for (size_t i = 0; i < RSA2048_LIMBS; i++) {
        size_t off = (RSA2048_LIMBS - 1U - i) * 4U;
        out[i] = ((uint32_t)in[off] << 24) |
                 ((uint32_t)in[off + 1] << 16) |
                 ((uint32_t)in[off + 2] << 8) |
                 ((uint32_t)in[off + 3]);
    }
}

static void bn_to_be(uint8_t out[RSA2048_BYTES], const uint32_t in[RSA2048_LIMBS]) {
    for (size_t i = 0; i < RSA2048_LIMBS; i++) {
        size_t off = (RSA2048_LIMBS - 1U - i) * 4U;
        uint32_t v = in[i];
        out[off] = (uint8_t)(v >> 24);
        out[off + 1] = (uint8_t)(v >> 16);
        out[off + 2] = (uint8_t)(v >> 8);
        out[off + 3] = (uint8_t)(v);
    }
}

static int bn_cmp(const uint32_t a[RSA2048_LIMBS], const uint32_t b[RSA2048_LIMBS]) {
    for (size_t i = RSA2048_LIMBS; i-- > 0;) {
        if (a[i] < b[i]) return -1;
        if (a[i] > b[i]) return 1;
    }
    return 0;
}

static void bn_sub_in_place(uint32_t a[RSA2048_LIMBS], const uint32_t b[RSA2048_LIMBS]) {
    uint64_t borrow = 0;
    for (size_t i = 0; i < RSA2048_LIMBS; i++) {
        uint64_t ai = (uint64_t)a[i];
        uint64_t sub = (uint64_t)b[i] + borrow;
        if (ai >= sub) {
            a[i] = (uint32_t)(ai - sub);
            borrow = 0;
        } else {
            a[i] = (uint32_t)((1ULL << 32) + ai - sub);
            borrow = 1;
        }
    }
}

static void bn_add_mod(uint32_t r[RSA2048_LIMBS],
                       const uint32_t a[RSA2048_LIMBS],
                       const uint32_t b[RSA2048_LIMBS],
                       const uint32_t n[RSA2048_LIMBS]) {
    uint64_t carry = 0;
    for (size_t i = 0; i < RSA2048_LIMBS; i++) {
        uint64_t sum = (uint64_t)a[i] + (uint64_t)b[i] + carry;
        r[i] = (uint32_t)sum;
        carry = sum >> 32;
    }
    if (carry != 0 || bn_cmp(r, n) >= 0) {
        bn_sub_in_place(r, n);
    }
}

static uint32_t mont_n0inv(uint32_t n0) {
    uint32_t inv = 1;
    for (int i = 0; i < 5; i++) {
        inv = inv * (2u - n0 * inv);
    }
    return 0u - inv;
}

static void mont_compute_rr(uint32_t rr[RSA2048_LIMBS], const uint32_t n[RSA2048_LIMBS]) {
    memset(rr, 0, sizeof(uint32_t) * RSA2048_LIMBS);
    rr[0] = 1u;
    for (int i = 0; i < 4096; i++) {
        bn_add_mod(rr, rr, rr, n);
    }
}

static void mont_mul(uint32_t out[RSA2048_LIMBS],
                     const uint32_t a[RSA2048_LIMBS],
                     const uint32_t b[RSA2048_LIMBS],
                     const uint32_t n[RSA2048_LIMBS],
                     uint32_t n0inv) {
    uint32_t t[RSA2048_LIMBS + 2];
    memset(t, 0, sizeof(t));

    for (size_t i = 0; i < RSA2048_LIMBS; i++) {
        uint64_t carry = 0;
        uint64_t ai = (uint64_t)a[i];
        for (size_t j = 0; j < RSA2048_LIMBS; j++) {
            uint64_t sum = (uint64_t)t[j] + ai * (uint64_t)b[j] + carry;
            t[j] = (uint32_t)sum;
            carry = sum >> 32;
        }
        uint64_t top = (uint64_t)t[RSA2048_LIMBS] + carry;
        t[RSA2048_LIMBS] = (uint32_t)top;
        t[RSA2048_LIMBS + 1] = (uint32_t)(top >> 32);

        uint32_t m = t[0] * n0inv;
        uint64_t first = (uint64_t)t[0] + (uint64_t)m * (uint64_t)n[0];
        carry = first >> 32;
        for (size_t j = 1; j < RSA2048_LIMBS; j++) {
            uint64_t sum = (uint64_t)t[j] + (uint64_t)m * (uint64_t)n[j] + carry;
            t[j - 1] = (uint32_t)sum;
            carry = sum >> 32;
        }
        uint64_t s64 = (uint64_t)t[RSA2048_LIMBS] + carry;
        t[RSA2048_LIMBS - 1] = (uint32_t)s64;
        t[RSA2048_LIMBS] = t[RSA2048_LIMBS + 1] + (uint32_t)(s64 >> 32);
        t[RSA2048_LIMBS + 1] = 0;
    }

    if (t[RSA2048_LIMBS] != 0 || bn_cmp(t, n) >= 0) {
        bn_sub_in_place(t, n);
    }
    memcpy(out, t, sizeof(uint32_t) * RSA2048_LIMBS);
}

static bool rsa2048_pkcs1v15_sha256_verify(const uint8_t modulus_be[RSA2048_BYTES],
                                           const uint8_t sig_be[RSA2048_BYTES],
                                           const uint8_t digest[SHA256_BYTES]) {
    /* RFC 8017 SHA-256 DigestInfo DER prefix (19 bytes) */
    static const uint8_t DIGEST_INFO_PREFIX[19] = {
        0x30, 0x31, 0x30, 0x0d, 0x06, 0x09, 0x60, 0x86, 0x48, 0x01,
        0x65, 0x03, 0x04, 0x02, 0x01, 0x05, 0x00, 0x04, 0x20
    };

    /* Modulus must be a valid odd 2048-bit integer (MSB set, LSB set). */
    if ((modulus_be[0] & 0x80u) == 0 || (modulus_be[RSA2048_BYTES - 1] & 0x01u) == 0) {
        return false;
    }

    uint32_t n[RSA2048_LIMBS];
    uint32_t sig[RSA2048_LIMBS];
    bn_from_be(n, modulus_be);
    bn_from_be(sig, sig_be);

    /* Signature integer must satisfy 0 <= sig < n. */
    if (bn_cmp(sig, n) >= 0) {
        return false;
    }

    uint32_t n0inv = mont_n0inv(n[0]);
    uint32_t rr[RSA2048_LIMBS];
    mont_compute_rr(rr, n);

    uint32_t x[RSA2048_LIMBS];
    uint32_t acc[RSA2048_LIMBS];
    uint32_t tmp[RSA2048_LIMBS];
    mont_mul(x, sig, rr, n, n0inv);
    memcpy(acc, x, sizeof(acc));

    /* e = 65537 = 2^16 + 1: 16 squarings followed by one multiply by x */
    for (int i = 0; i < 16; i++) {
        mont_mul(tmp, acc, acc, n, n0inv);
        memcpy(acc, tmp, sizeof(acc));
    }
    mont_mul(tmp, acc, x, n, n0inv);

    uint32_t one[RSA2048_LIMBS];
    memset(one, 0, sizeof(one));
    one[0] = 1u;
    uint32_t res[RSA2048_LIMBS];
    mont_mul(res, tmp, one, n, n0inv);

    uint8_t em[RSA2048_BYTES];
    bn_to_be(em, res);

    /* Construct exact expected PKCS#1 v1.5 block:
     * 0x00 || 0x01 || 0xFF * 202 || 0x00 || DigestInfoPrefix(19) || SHA256(32)
     */
    uint8_t expected[RSA2048_BYTES];
    expected[0] = 0x00;
    expected[1] = 0x01;
    memset(expected + 2, 0xFF, 202);
    expected[204] = 0x00;
    memcpy(expected + 205, DIGEST_INFO_PREFIX, sizeof(DIGEST_INFO_PREFIX));
    memcpy(expected + 224, digest, SHA256_BYTES);

    return ct_memeq(em, expected, RSA2048_BYTES);
}

/* ============================================================================
 * File I/O helpers
 * ========================================================================== */

static bool read_all_fd(int fd, uint8_t *buf, size_t len) {
    size_t done = 0;
    while (done < len) {
        ssize_t n = read(fd, buf + done, len - done);
        if (n < 0) {
            if (errno == EINTR) continue;
            return false;
        }
        if (n == 0) {
            return false;
        }
        done += (size_t)n;
    }
    return true;
}

static bool write_all_fd(int fd, const uint8_t *buf, size_t len) {
    size_t done = 0;
    while (done < len) {
        ssize_t n = write(fd, buf + done, len - done);
        if (n < 0) {
            if (errno == EINTR) continue;
            return false;
        }
        if (n == 0) {
            return false;
        }
        done += (size_t)n;
    }
    return true;
}

static bool read_file_bounded(const char *path, size_t max_len, uint8_t **out_buf, size_t *out_len) {
    int fd = open(path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
    if (fd < 0) {
        return false;
    }
    struct stat st;
    if (fstat(fd, &st) != 0 || !S_ISREG(st.st_mode) || st.st_size < 0 || (uint64_t)st.st_size > max_len) {
        close(fd);
        return false;
    }
    size_t sz = (size_t)st.st_size;
    uint8_t *buf = (uint8_t *)malloc(sz + 1U);
    if (!buf) {
        close(fd);
        return false;
    }
    if (sz > 0 && !read_all_fd(fd, buf, sz)) {
        free(buf);
        close(fd);
        return false;
    }
    buf[sz] = '\0';
    close(fd);
    *out_buf = buf;
    *out_len = sz;
    return true;
}

static bool path_join(char *out, size_t cap, const char *dir, const char *name) {
    int n = snprintf(out, cap, "%s/%s", dir, name);
    return n > 0 && (size_t)n < cap;
}

static bool write_result_file(const char *stage_dir, const char *content) {
    char tmp_path[PATH_MAX];
    char final_path[PATH_MAX];
    if (!path_join(tmp_path, sizeof(tmp_path), stage_dir, "last-result.txt.tmp") ||
        !path_join(final_path, sizeof(final_path), stage_dir, "last-result.txt")) {
        return false;
    }
    int fd = open(tmp_path, O_WRONLY | O_CREAT | O_TRUNC | O_NOFOLLOW | O_CLOEXEC, 0644);
    if (fd < 0) {
        return false;
    }
    size_t len = strlen(content);
    bool ok = write_all_fd(fd, (const uint8_t *)content, len);
    if (ok) {
        (void)fchmod(fd, 0644);
    }
    if (ok && fsync(fd) != 0) {
        ok = false;
    }
    if (close(fd) != 0) {
        ok = false;
    }
    if (!ok) {
        unlink(tmp_path);
        return false;
    }
    if (rename(tmp_path, final_path) != 0) {
        unlink(tmp_path);
        return false;
    }
    return true;
}

/* Durably count this attempt BEFORE anything is written to the target. If the stage
 * folder cannot be written, `pending` could not be removed afterwards either, and the
 * update would repeat on every boot; refusing here lets the unit boot normally. The
 * limit covers storage that fails only later. An interrupted write may still retry. */
static bool count_attempt(const char *stage_dir, char *err_buf, size_t err_cap) {
    char path[PATH_MAX];
    if (!path_join(path, sizeof(path), stage_dir, "attempts")) {
        snprintf(err_buf, err_cap, "attempts path too long");
        return false;
    }
    int fd = open(path, O_WRONLY | O_CREAT | O_APPEND | O_NOFOLLOW | O_CLOEXEC, 0600);
    if (fd < 0) {
        snprintf(err_buf, err_cap, "cannot record the attempt: %s", strerror(errno));
        return false;
    }
    struct stat st;
    if (fstat(fd, &st) != 0 || !S_ISREG(st.st_mode)) {
        snprintf(err_buf, err_cap, "attempts is not a regular file");
        close(fd);
        return false;
    }
    if (st.st_size >= MAX_APPLY_ATTEMPTS) {
        snprintf(err_buf, err_cap, "gave up after %d attempts", MAX_APPLY_ATTEMPTS);
        close(fd);
        return false;
    }
    bool ok = write_all_fd(fd, (const uint8_t *)"x", 1) && fsync(fd) == 0;
    int io_err = errno;
    if (close(fd) != 0 && ok) {
        io_err = errno;
        ok = false;
    }
    int dir_fd = ok ? open(stage_dir, O_RDONLY | O_CLOEXEC) : -1;
    if (ok && (dir_fd < 0 || fsync(dir_fd) != 0)) {
        io_err = errno;
        ok = false;
    }
    if (dir_fd >= 0) {
        close(dir_fd);
    }
    if (!ok) {
        snprintf(err_buf, err_cap, "cannot record the attempt: %s", strerror(io_err));
    }
    return ok;
}

static void clear_attempts(const char *stage_dir) {
    char path[PATH_MAX];
    if (path_join(path, sizeof(path), stage_dir, "attempts")) {
        unlink(path);
    }
}

static void record_failure(const char *stage_dir, const char *code, const char *detail, uint64_t start_ms) {
    char pending_path[PATH_MAX];
    if (path_join(pending_path, sizeof(pending_path), stage_dir, "pending") &&
        (unlink(pending_path) == 0 || errno == ENOENT)) {
        clear_attempts(stage_dir);
    }
    uint64_t elapsed = monotonic_ms() - start_ms;
    char msg[1024];
    snprintf(msg, sizeof(msg),
             "status=error\nerror=%s\ndetail=%s\nelapsed_ms=%" PRIu64 "\n",
             code, detail, elapsed);
    write_result_file(stage_dir, msg);
    sync();
    fprintf(stderr, "silvering-ota-apply: %s: %s\n", code, detail);
}

/* ============================================================================
 * Minimal strict JSON parser for manifest.json
 * ========================================================================== */

typedef struct {
    char schema[64];
    char kernel_release[256];
    char platform_cert_sha256[SHA256_HEX_LEN + 1];
    char sparse_sha256[SHA256_HEX_LEN + 1];
    char raw_sha256[SHA256_HEX_LEN + 1];
    uint64_t raw_size;
    char build_id[256];

    bool has_schema;
    bool has_kernel_release;
    bool has_platform_cert_sha256;
    bool has_sparse_sha256;
    bool has_raw_sha256;
    bool has_raw_size;
    bool has_build_id;
} ota_manifest;

typedef struct {
    const char *p;
    const char *end;
} json_cursor;

static void json_skip_ws(json_cursor *c) {
    while (c->p < c->end) {
        char ch = *c->p;
        if (ch == ' ' || ch == '\t' || ch == '\r' || ch == '\n') {
            c->p++;
        } else {
            break;
        }
    }
}

static bool json_parse_string(json_cursor *c, char *out, size_t cap) {
    json_skip_ws(c);
    if (c->p >= c->end || *c->p != '"') {
        return false;
    }
    c->p++;
    size_t len = 0;
    while (c->p < c->end) {
        unsigned char ch = (unsigned char)*c->p++;
        if (ch == '"') {
            if (out) out[len] = '\0';
            return true;
        }
        if (ch < 0x20u) {
            return false;
        }
        char decoded = (char)ch;
        if (ch == '\\') {
            if (c->p >= c->end) return false;
            char esc = *c->p++;
            switch (esc) {
                case '"':  decoded = '"'; break;
                case '\\': decoded = '\\'; break;
                case '/':  decoded = '/'; break;
                case 'b':  decoded = '\b'; break;
                case 'f':  decoded = '\f'; break;
                case 'n':  decoded = '\n'; break;
                case 'r':  decoded = '\r'; break;
                case 't':  decoded = '\t'; break;
                default:   return false;
            }
        }
        if (out) {
            if (len + 1U >= cap) {
                return false;
            }
            out[len++] = decoded;
        }
    }
    return false;
}

static bool json_parse_uint64(json_cursor *c, uint64_t *out) {
    json_skip_ws(c);
    if (c->p >= c->end || !isdigit((unsigned char)*c->p)) {
        return false;
    }
    if (*c->p == '0' && (c->p + 1 < c->end) && isdigit((unsigned char)c->p[1])) {
        return false; /* No leading zeros in JSON numbers */
    }
    uint64_t val = 0;
    while (c->p < c->end && isdigit((unsigned char)*c->p)) {
        uint64_t digit = (uint64_t)(*c->p - '0');
        if (val > (UINT64_MAX - digit) / 10ULL) {
            return false;
        }
        val = val * 10ULL + digit;
        c->p++;
    }
    /* Reject fractional or exponent parts for integer fields */
    if (c->p < c->end && (*c->p == '.' || *c->p == 'e' || *c->p == 'E')) {
        return false;
    }
    *out = val;
    return true;
}

static bool json_skip_value(json_cursor *c, int depth);

static bool json_skip_value(json_cursor *c, int depth) {
    if (depth > 8) return false;
    json_skip_ws(c);
    if (c->p >= c->end) return false;
    char ch = *c->p;
    if (ch == '"') {
        return json_parse_string(c, NULL, 0);
    }
    if (ch == '{') {
        c->p++;
        json_skip_ws(c);
        if (c->p < c->end && *c->p == '}') {
            c->p++;
            return true;
        }
        for (;;) {
            if (!json_parse_string(c, NULL, 0)) return false;
            json_skip_ws(c);
            if (c->p >= c->end || *c->p != ':') return false;
            c->p++;
            if (!json_skip_value(c, depth + 1)) return false;
            json_skip_ws(c);
            if (c->p >= c->end) return false;
            if (*c->p == '}') {
                c->p++;
                return true;
            }
            if (*c->p != ',') return false;
            c->p++;
        }
    }
    if (ch == '[') {
        c->p++;
        json_skip_ws(c);
        if (c->p < c->end && *c->p == ']') {
            c->p++;
            return true;
        }
        for (;;) {
            if (!json_skip_value(c, depth + 1)) return false;
            json_skip_ws(c);
            if (c->p >= c->end) return false;
            if (*c->p == ']') {
                c->p++;
                return true;
            }
            if (*c->p != ',') return false;
            c->p++;
        }
    }
    if (ch == '-' || isdigit((unsigned char)ch)) {
        if (*c->p == '-') c->p++;
        if (c->p >= c->end || !isdigit((unsigned char)*c->p)) return false;
        while (c->p < c->end && isdigit((unsigned char)*c->p)) c->p++;
        if (c->p < c->end && *c->p == '.') {
            c->p++;
            if (c->p >= c->end || !isdigit((unsigned char)*c->p)) return false;
            while (c->p < c->end && isdigit((unsigned char)*c->p)) c->p++;
        }
        if (c->p < c->end && (*c->p == 'e' || *c->p == 'E')) {
            c->p++;
            if (c->p < c->end && (*c->p == '+' || *c->p == '-')) c->p++;
            if (c->p >= c->end || !isdigit((unsigned char)*c->p)) return false;
            while (c->p < c->end && isdigit((unsigned char)*c->p)) c->p++;
        }
        return true;
    }
    if ((size_t)(c->end - c->p) >= 4 && memcmp(c->p, "true", 4) == 0) {
        c->p += 4;
        return true;
    }
    if ((size_t)(c->end - c->p) >= 5 && memcmp(c->p, "false", 5) == 0) {
        c->p += 5;
        return true;
    }
    if ((size_t)(c->end - c->p) >= 4 && memcmp(c->p, "null", 4) == 0) {
        c->p += 4;
        return true;
    }
    return false;
}

static bool parse_manifest_json(const uint8_t *data, size_t len, ota_manifest *m, char *err_buf, size_t err_cap) {
    memset(m, 0, sizeof(*m));
    json_cursor c = { (const char *)data, (const char *)data + len };

    json_skip_ws(&c);
    if (c.p >= c.end || *c.p != '{') {
        snprintf(err_buf, err_cap, "manifest is not a JSON object");
        return false;
    }
    c.p++;
    json_skip_ws(&c);
    if (c.p < c.end && *c.p == '}') {
        snprintf(err_buf, err_cap, "manifest object is empty");
        return false;
    }

    for (;;) {
        char key[64];
        if (!json_parse_string(&c, key, sizeof(key))) {
            snprintf(err_buf, err_cap, "invalid JSON key in manifest");
            return false;
        }
        json_skip_ws(&c);
        if (c.p >= c.end || *c.p != ':') {
            snprintf(err_buf, err_cap, "expected ':' after key '%s'", key);
            return false;
        }
        c.p++;

        if (strcmp(key, "schema") == 0) {
            if (m->has_schema || !json_parse_string(&c, m->schema, sizeof(m->schema))) {
                snprintf(err_buf, err_cap, "invalid or duplicate 'schema'");
                return false;
            }
            m->has_schema = true;
        } else if (strcmp(key, "kernel_release") == 0) {
            if (m->has_kernel_release || !json_parse_string(&c, m->kernel_release, sizeof(m->kernel_release))) {
                snprintf(err_buf, err_cap, "invalid or duplicate 'kernel_release'");
                return false;
            }
            m->has_kernel_release = true;
        } else if (strcmp(key, "platform_cert_sha256") == 0) {
            if (m->has_platform_cert_sha256 || !json_parse_string(&c, m->platform_cert_sha256, sizeof(m->platform_cert_sha256))) {
                snprintf(err_buf, err_cap, "invalid or duplicate 'platform_cert_sha256'");
                return false;
            }
            m->has_platform_cert_sha256 = true;
        } else if (strcmp(key, "sparse_sha256") == 0) {
            if (m->has_sparse_sha256 || !json_parse_string(&c, m->sparse_sha256, sizeof(m->sparse_sha256))) {
                snprintf(err_buf, err_cap, "invalid or duplicate 'sparse_sha256'");
                return false;
            }
            m->has_sparse_sha256 = true;
        } else if (strcmp(key, "raw_sha256") == 0) {
            if (m->has_raw_sha256 || !json_parse_string(&c, m->raw_sha256, sizeof(m->raw_sha256))) {
                snprintf(err_buf, err_cap, "invalid or duplicate 'raw_sha256'");
                return false;
            }
            m->has_raw_sha256 = true;
        } else if (strcmp(key, "raw_size") == 0) {
            if (m->has_raw_size || !json_parse_uint64(&c, &m->raw_size)) {
                snprintf(err_buf, err_cap, "invalid or duplicate 'raw_size'");
                return false;
            }
            m->has_raw_size = true;
        } else if (strcmp(key, "build_id") == 0) {
            if (m->has_build_id || !json_parse_string(&c, m->build_id, sizeof(m->build_id))) {
                snprintf(err_buf, err_cap, "invalid or duplicate 'build_id'");
                return false;
            }
            m->has_build_id = true;
        } else {
            if (!json_skip_value(&c, 0)) {
                snprintf(err_buf, err_cap, "invalid JSON value for key '%s'", key);
                return false;
            }
        }

        json_skip_ws(&c);
        if (c.p >= c.end) {
            snprintf(err_buf, err_cap, "unterminated JSON object");
            return false;
        }
        if (*c.p == '}') {
            c.p++;
            break;
        }
        if (*c.p != ',') {
            snprintf(err_buf, err_cap, "expected ',' or '}' in manifest");
            return false;
        }
        c.p++;
    }

    json_skip_ws(&c);
    if (c.p != c.end) {
        snprintf(err_buf, err_cap, "trailing data after JSON object");
        return false;
    }

    if (!m->has_schema || strcmp(m->schema, EXPECTED_SCHEMA) != 0) {
        snprintf(err_buf, err_cap, "unsupported manifest schema");
        return false;
    }
    if (!m->has_kernel_release || m->kernel_release[0] == '\0') {
        snprintf(err_buf, err_cap, "missing or empty 'kernel_release'");
        return false;
    }
    if (!m->has_build_id || m->build_id[0] == '\0') {
        snprintf(err_buf, err_cap, "missing or empty 'build_id'");
        return false;
    }
    if (!m->has_sparse_sha256 || !is_valid_sha256_hex(m->sparse_sha256)) {
        snprintf(err_buf, err_cap, "missing or malformed 'sparse_sha256'");
        return false;
    }
    if (!m->has_raw_sha256 || !is_valid_sha256_hex(m->raw_sha256)) {
        snprintf(err_buf, err_cap, "missing or malformed 'raw_sha256'");
        return false;
    }
    if (!m->has_raw_size || m->raw_size == 0 || (m->raw_size % 4096ULL) != 0) {
        snprintf(err_buf, err_cap, "invalid 'raw_size' (must be > 0 and multiple of 4096)");
        return false;
    }
    if (m->has_platform_cert_sha256 && m->platform_cert_sha256[0] != '\0' &&
        !is_valid_sha256_hex(m->platform_cert_sha256)) {
        snprintf(err_buf, err_cap, "malformed 'platform_cert_sha256'");
        return false;
    }

    return true;
}

/* ============================================================================
 * Android sparse image parsing & streaming
 * ========================================================================== */

static uint16_t read_le16(const uint8_t *p) {
    return (uint16_t)((uint16_t)p[0] | ((uint16_t)p[1] << 8));
}

static uint32_t read_le32(const uint8_t *p) {
    return (uint32_t)p[0] |
           ((uint32_t)p[1] << 8) |
           ((uint32_t)p[2] << 16) |
           ((uint32_t)p[3] << 24);
}

typedef struct {
    uint16_t major_version;
    uint16_t minor_version;
    uint16_t file_hdr_sz;
    uint16_t chunk_hdr_sz;
    uint32_t blk_sz;
    uint32_t total_blks;
    uint32_t total_chunks;
    uint32_t image_checksum;
} sparse_header;

static bool read_and_hash(int fd, sha256_ctx *hash, uint8_t *buf, size_t len) {
    if (!read_all_fd(fd, buf, len)) {
        return false;
    }
    if (hash) {
        sha256_update(hash, buf, len);
    }
    return true;
}

static bool skip_and_hash(int fd, sha256_ctx *hash, uint64_t len, uint8_t *scratch, size_t scratch_sz) {
    uint64_t remaining = len;
    while (remaining > 0) {
        size_t step = remaining < (uint64_t)scratch_sz ? (size_t)remaining : scratch_sz;
        if (!read_and_hash(fd, hash, scratch, step)) {
            return false;
        }
        remaining -= (uint64_t)step;
    }
    return true;
}

static bool parse_sparse_header_bytes(const uint8_t raw[SPARSE_HEADER_SIZE],
                                      sparse_header *hdr,
                                      uint64_t expected_raw_size,
                                      char *err_buf,
                                      size_t err_cap) {
    uint32_t magic = read_le32(raw + 0);
    if (magic != SPARSE_HEADER_MAGIC) {
        snprintf(err_buf, err_cap, "bad sparse magic 0x%08x", magic);
        return false;
    }
    hdr->major_version = read_le16(raw + 4);
    hdr->minor_version = read_le16(raw + 6);
    hdr->file_hdr_sz = read_le16(raw + 8);
    hdr->chunk_hdr_sz = read_le16(raw + 10);
    hdr->blk_sz = read_le32(raw + 12);
    hdr->total_blks = read_le32(raw + 16);
    hdr->total_chunks = read_le32(raw + 20);
    hdr->image_checksum = read_le32(raw + 24);

    if (hdr->major_version != 1U) {
        snprintf(err_buf, err_cap, "unsupported sparse major version %u", hdr->major_version);
        return false;
    }
    if (hdr->file_hdr_sz < SPARSE_HEADER_SIZE || hdr->chunk_hdr_sz < CHUNK_HEADER_SIZE) {
        snprintf(err_buf, err_cap, "invalid sparse header sizes (%u, %u)",
                 hdr->file_hdr_sz, hdr->chunk_hdr_sz);
        return false;
    }
    if (hdr->blk_sz == 0 || (hdr->blk_sz % 4U) != 0 || hdr->blk_sz > MAX_SPARSE_BLK_SZ) {
        snprintf(err_buf, err_cap, "invalid sparse block size %u", hdr->blk_sz);
        return false;
    }
    if (hdr->total_blks == 0 || hdr->total_chunks == 0) {
        snprintf(err_buf, err_cap, "empty sparse image (blocks=%u, chunks=%u)",
                 hdr->total_blks, hdr->total_chunks);
        return false;
    }
    if ((uint64_t)hdr->total_blks > UINT64_MAX / (uint64_t)hdr->blk_sz) {
        snprintf(err_buf, err_cap, "sparse image raw size overflows uint64");
        return false;
    }
    uint64_t total_raw = (uint64_t)hdr->total_blks * (uint64_t)hdr->blk_sz;
    if (total_raw != expected_raw_size) {
        snprintf(err_buf, err_cap, "sparse raw size %" PRIu64 " != manifest raw_size %" PRIu64,
                 total_raw, expected_raw_size);
        return false;
    }
    return true;
}

/* Pass 1: validate sparse structure AND verify full-file SHA-256 on an already-open
 * src_fd before touching target. Caller retains ownership of src_fd. */
static bool prevalidate_sparse_image(int src_fd,
                                     const ota_manifest *manifest,
                                     sparse_header *out_hdr,
                                     char *err_buf,
                                     size_t err_cap) {
    if (lseek(src_fd, 0, SEEK_SET) != 0) {
        snprintf(err_buf, err_cap, "lseek system.img to 0 failed: %s", strerror(errno));
        return false;
    }

    uint8_t *io_buf = (uint8_t *)malloc(IO_BUF_SIZE);
    if (!io_buf) {
        snprintf(err_buf, err_cap, "out of memory allocating I/O buffer");
        return false;
    }

    sha256_ctx hash;
    sha256_init(&hash);

    uint8_t raw_hdr[SPARSE_HEADER_SIZE];
    if (!read_and_hash(src_fd, &hash, raw_hdr, sizeof(raw_hdr))) {
        snprintf(err_buf, err_cap, "failed reading sparse header");
        goto fail;
    }
    if (!parse_sparse_header_bytes(raw_hdr, out_hdr, manifest->raw_size, err_buf, err_cap)) {
        goto fail;
    }
    if (out_hdr->file_hdr_sz > SPARSE_HEADER_SIZE) {
        if (!skip_and_hash(src_fd, &hash, out_hdr->file_hdr_sz - SPARSE_HEADER_SIZE, io_buf, IO_BUF_SIZE)) {
            snprintf(err_buf, err_cap, "truncated extended sparse header");
            goto fail;
        }
    }

    uint64_t blocks_seen = 0;
    for (uint32_t idx = 0; idx < out_hdr->total_chunks; idx++) {
        uint8_t raw_ch[CHUNK_HEADER_SIZE];
        if (!read_and_hash(src_fd, &hash, raw_ch, sizeof(raw_ch))) {
            snprintf(err_buf, err_cap, "truncated chunk header at chunk %u", idx);
            goto fail;
        }
        if (out_hdr->chunk_hdr_sz > CHUNK_HEADER_SIZE) {
            if (!skip_and_hash(src_fd, &hash, out_hdr->chunk_hdr_sz - CHUNK_HEADER_SIZE, io_buf, IO_BUF_SIZE)) {
                snprintf(err_buf, err_cap, "truncated extended chunk header at chunk %u", idx);
                goto fail;
            }
        }

        uint16_t chunk_type = read_le16(raw_ch + 0);
        uint32_t chunk_sz = read_le32(raw_ch + 4);
        uint32_t total_sz = read_le32(raw_ch + 8);
        if (total_sz < out_hdr->chunk_hdr_sz) {
            snprintf(err_buf, err_cap, "chunk %u total_sz %u < chunk_hdr_sz", idx, total_sz);
            goto fail;
        }
        uint64_t payload_sz = (uint64_t)total_sz - (uint64_t)out_hdr->chunk_hdr_sz;

        switch (chunk_type) {
            case CHUNK_TYPE_RAW: {
                if (chunk_sz == 0) {
                    snprintf(err_buf, err_cap, "chunk %u RAW has zero blocks", idx);
                    goto fail;
                }
                if ((uint64_t)chunk_sz > UINT64_MAX / (uint64_t)out_hdr->blk_sz) {
                    snprintf(err_buf, err_cap, "chunk %u RAW size overflow", idx);
                    goto fail;
                }
                uint64_t expected_payload = (uint64_t)chunk_sz * (uint64_t)out_hdr->blk_sz;
                if (payload_sz != expected_payload) {
                    snprintf(err_buf, err_cap, "chunk %u RAW payload %" PRIu64 " != %" PRIu64,
                             idx, payload_sz, expected_payload);
                    goto fail;
                }
                if (!skip_and_hash(src_fd, &hash, payload_sz, io_buf, IO_BUF_SIZE)) {
                    snprintf(err_buf, err_cap, "truncated RAW payload at chunk %u", idx);
                    goto fail;
                }
                blocks_seen += (uint64_t)chunk_sz;
                break;
            }
            case CHUNK_TYPE_FILL: {
                if (chunk_sz == 0 || payload_sz != 4ULL) {
                    snprintf(err_buf, err_cap, "chunk %u FILL invalid (blocks=%u, payload=%" PRIu64 ")",
                             idx, chunk_sz, payload_sz);
                    goto fail;
                }
                uint8_t fill_val[4];
                if (!read_and_hash(src_fd, &hash, fill_val, 4U)) {
                    snprintf(err_buf, err_cap, "truncated FILL payload at chunk %u", idx);
                    goto fail;
                }
                blocks_seen += (uint64_t)chunk_sz;
                break;
            }
            case CHUNK_TYPE_DONT_CARE: {
                if (chunk_sz == 0 || payload_sz != 0ULL) {
                    snprintf(err_buf, err_cap, "chunk %u DONT_CARE invalid (blocks=%u, payload=%" PRIu64 ")",
                             idx, chunk_sz, payload_sz);
                    goto fail;
                }
                blocks_seen += (uint64_t)chunk_sz;
                break;
            }
            case CHUNK_TYPE_CRC32: {
                if (chunk_sz != 0 || payload_sz != 4ULL) {
                    snprintf(err_buf, err_cap, "chunk %u CRC32 invalid (blocks=%u, payload=%" PRIu64 ")",
                             idx, chunk_sz, payload_sz);
                    goto fail;
                }
                uint8_t crc_val[4];
                if (!read_and_hash(src_fd, &hash, crc_val, 4U)) {
                    snprintf(err_buf, err_cap, "truncated CRC32 payload at chunk %u", idx);
                    goto fail;
                }
                break;
            }
            default:
                snprintf(err_buf, err_cap, "unknown sparse chunk type 0x%04x at chunk %u",
                         chunk_type, idx);
                goto fail;
        }

        if (blocks_seen > (uint64_t)out_hdr->total_blks) {
            snprintf(err_buf, err_cap, "chunk %u exceeds total_blks (%u)", idx, out_hdr->total_blks);
            goto fail;
        }
    }

    if (blocks_seen != (uint64_t)out_hdr->total_blks) {
        snprintf(err_buf, err_cap, "sparse chunks sum to %" PRIu64 " blocks, header says %u",
                 blocks_seen, out_hdr->total_blks);
        goto fail;
    }

    /* Confirm exact EOF: no trailing garbage bytes after the last chunk. */
    uint8_t trailing = 0;
    ssize_t extra = read(src_fd, &trailing, 1);
    if (extra != 0) {
        snprintf(err_buf, err_cap, "unexpected trailing data after final sparse chunk");
        goto fail;
    }

    uint8_t digest[SHA256_BYTES];
    char digest_hex[SHA256_HEX_LEN + 1];
    sha256_final(&hash, digest);
    sha256_hex(digest, digest_hex);
    if (!ct_memeq((const uint8_t *)digest_hex, (const uint8_t *)manifest->sparse_sha256, SHA256_HEX_LEN)) {
        snprintf(err_buf, err_cap, "system.img sha256 mismatch (got %s)", digest_hex);
        goto fail;
    }

    free(io_buf);
    return true;

fail:
    free(io_buf);
    return false;
}

/* fs_mgr marks every partition it mounts read-only with BLKROSET, and that outlives the
 * unmount: writes then fail with EPERM. Clear it. The next boot sets it again. */
static bool make_target_writable(int fd, char *err_buf, size_t err_cap) {
#if defined(__linux__) && defined(BLKROSET) && defined(BLKROGET)
    struct stat st;
    int read_only = 0;
    if (fstat(fd, &st) != 0) {
        snprintf(err_buf, err_cap, "fstat on target failed: %s", strerror(errno));
        return false;
    }
    if (!S_ISBLK(st.st_mode)) {
        return true;
    }
    if (ioctl(fd, BLKROSET, &read_only) != 0) {
        snprintf(err_buf, err_cap, "BLKROSET 0 on target failed: %s", strerror(errno));
        return false;
    }
    if (ioctl(fd, BLKROGET, &read_only) != 0 || read_only != 0) {
        snprintf(err_buf, err_cap, "target is still read-only after BLKROSET 0");
        return false;
    }
#else
    (void)fd;
    (void)err_buf;
    (void)err_cap;
#endif
    return true;
}

static bool get_target_size(int fd, uint64_t *out_size, bool *out_is_blk, char *err_buf, size_t err_cap) {
    struct stat st;
    if (fstat(fd, &st) != 0) {
        snprintf(err_buf, err_cap, "fstat on target failed: %s", strerror(errno));
        return false;
    }
    if (S_ISBLK(st.st_mode)) {
#if defined(__linux__) && defined(BLKGETSIZE64)
        uint64_t sz = 0;
        if (ioctl(fd, BLKGETSIZE64, &sz) != 0) {
            snprintf(err_buf, err_cap, "BLKGETSIZE64 on target failed: %s", strerror(errno));
            return false;
        }
        *out_size = sz;
        *out_is_blk = true;
        return true;
#else
        snprintf(err_buf, err_cap, "block device size query unsupported on this platform");
        return false;
#endif
    }
    if (S_ISREG(st.st_mode)) {
        if (st.st_size < 0) {
            snprintf(err_buf, err_cap, "negative target file size");
            return false;
        }
        *out_size = (uint64_t)st.st_size;
        *out_is_blk = false;
        return true;
    }
    snprintf(err_buf, err_cap, "target must be a block device or regular file");
    return false;
}

/* Pass 2: stream sparse chunks sequentially from the already-validated src_fd
 * (positioned at hdr->file_hdr_sz) into target_fd, explicitly writing all-zero
 * blocks for CHUNK_TYPE_DONT_CARE (never lseeking). Caller owns src_fd. */
static bool stream_sparse_to_target(int src_fd,
                                    int target_fd,
                                    const sparse_header *hdr,
                                    uint64_t expected_raw_size,
                                    bool *out_wrote_any,
                                    char *err_buf,
                                    size_t err_cap) {
    if (out_wrote_any) {
        *out_wrote_any = false;
    }

    uint8_t *io_buf = (uint8_t *)malloc(IO_BUF_SIZE);
    uint8_t *zero_buf = (uint8_t *)calloc(1U, IO_BUF_SIZE);
    if (!io_buf || !zero_buf) {
        snprintf(err_buf, err_cap, "out of memory allocating stream buffers");
        free(io_buf);
        free(zero_buf);
        return false;
    }

    if (lseek(target_fd, 0, SEEK_SET) != 0) {
        snprintf(err_buf, err_cap, "lseek target to 0 failed: %s", strerror(errno));
        goto fail;
    }

    uint64_t total_written = 0;
    for (uint32_t idx = 0; idx < hdr->total_chunks; idx++) {
        uint8_t raw_ch[CHUNK_HEADER_SIZE];
        if (!read_all_fd(src_fd, raw_ch, sizeof(raw_ch))) {
            snprintf(err_buf, err_cap, "failed reading chunk header %u on apply pass", idx);
            goto fail;
        }
        if (hdr->chunk_hdr_sz > CHUNK_HEADER_SIZE) {
            if (!skip_and_hash(src_fd, NULL, hdr->chunk_hdr_sz - CHUNK_HEADER_SIZE, io_buf, IO_BUF_SIZE)) {
                snprintf(err_buf, err_cap, "failed skipping extended chunk header %u", idx);
                goto fail;
            }
        }

        uint16_t chunk_type = read_le16(raw_ch + 0);
        uint32_t chunk_sz = read_le32(raw_ch + 4);
        uint32_t total_sz = read_le32(raw_ch + 8);
        if (total_sz < hdr->chunk_hdr_sz) {
            snprintf(err_buf, err_cap, "chunk %u total_sz %u < chunk_hdr_sz on apply pass", idx, total_sz);
            goto fail;
        }
        uint64_t payload_sz = (uint64_t)total_sz - (uint64_t)hdr->chunk_hdr_sz;

        if ((uint64_t)chunk_sz > UINT64_MAX / (uint64_t)hdr->blk_sz) {
            snprintf(err_buf, err_cap, "chunk %u size overflow on apply pass", idx);
            goto fail;
        }
        uint64_t chunk_bytes = (uint64_t)chunk_sz * (uint64_t)hdr->blk_sz;

        switch (chunk_type) {
            case CHUNK_TYPE_RAW: {
                if (chunk_sz == 0 || payload_sz != chunk_bytes) {
                    snprintf(err_buf, err_cap, "chunk %u RAW header invalid on apply pass", idx);
                    goto fail;
                }
                if (chunk_bytes > expected_raw_size - total_written) {
                    snprintf(err_buf, err_cap,
                             "chunk %u RAW (%" PRIu64 " bytes) exceeds remaining raw_size (%" PRIu64 ")",
                             idx, chunk_bytes, expected_raw_size - total_written);
                    goto fail;
                }
                uint64_t remaining = chunk_bytes;
                while (remaining > 0) {
                    size_t step = remaining < (uint64_t)IO_BUF_SIZE ? (size_t)remaining : IO_BUF_SIZE;
                    if (!read_all_fd(src_fd, io_buf, step)) {
                        snprintf(err_buf, err_cap, "read failed during RAW chunk %u", idx);
                        goto fail;
                    }
                    if (out_wrote_any) *out_wrote_any = true;
                    if (!write_all_fd(target_fd, io_buf, step)) {
                        snprintf(err_buf, err_cap, "write failed during RAW chunk %u: %s", idx, strerror(errno));
                        goto fail;
                    }
                    remaining -= (uint64_t)step;
                    total_written += (uint64_t)step;
                }
                break;
            }
            case CHUNK_TYPE_FILL: {
                if (chunk_sz == 0 || payload_sz != 4ULL) {
                    snprintf(err_buf, err_cap, "chunk %u FILL header invalid on apply pass", idx);
                    goto fail;
                }
                if (chunk_bytes > expected_raw_size - total_written) {
                    snprintf(err_buf, err_cap,
                             "chunk %u FILL (%" PRIu64 " bytes) exceeds remaining raw_size (%" PRIu64 ")",
                             idx, chunk_bytes, expected_raw_size - total_written);
                    goto fail;
                }
                uint8_t pattern[4];
                if (!read_all_fd(src_fd, pattern, 4U)) {
                    snprintf(err_buf, err_cap, "read failed during FILL chunk %u", idx);
                    goto fail;
                }
                size_t fill_cap = (IO_BUF_SIZE / 4U) * 4U;
                size_t prep = chunk_bytes < (uint64_t)fill_cap ? (size_t)chunk_bytes : fill_cap;
                for (size_t off = 0; off < prep; off += 4U) {
                    memcpy(io_buf + off, pattern, 4U);
                }
                uint64_t remaining = chunk_bytes;
                while (remaining > 0) {
                    size_t step = remaining < (uint64_t)prep ? (size_t)remaining : prep;
                    if (out_wrote_any) *out_wrote_any = true;
                    if (!write_all_fd(target_fd, io_buf, step)) {
                        snprintf(err_buf, err_cap, "write failed during FILL chunk %u: %s", idx, strerror(errno));
                        goto fail;
                    }
                    remaining -= (uint64_t)step;
                    total_written += (uint64_t)step;
                }
                break;
            }
            case CHUNK_TYPE_DONT_CARE: {
                if (chunk_sz == 0 || payload_sz != 0ULL) {
                    snprintf(err_buf, err_cap, "chunk %u DONT_CARE header invalid on apply pass", idx);
                    goto fail;
                }
                if (chunk_bytes > expected_raw_size - total_written) {
                    snprintf(err_buf, err_cap,
                             "chunk %u DONT_CARE (%" PRIu64 " bytes) exceeds remaining raw_size (%" PRIu64 ")",
                             idx, chunk_bytes, expected_raw_size - total_written);
                    goto fail;
                }
                /* Explicitly write all-zero blocks -- never lseek over stale eMMC data. */
                uint64_t remaining = chunk_bytes;
                while (remaining > 0) {
                    size_t step = remaining < (uint64_t)IO_BUF_SIZE ? (size_t)remaining : IO_BUF_SIZE;
                    if (out_wrote_any) *out_wrote_any = true;
                    if (!write_all_fd(target_fd, zero_buf, step)) {
                        snprintf(err_buf, err_cap, "write failed during DONT_CARE chunk %u: %s",
                                 idx, strerror(errno));
                        goto fail;
                    }
                    remaining -= (uint64_t)step;
                    total_written += (uint64_t)step;
                }
                break;
            }
            case CHUNK_TYPE_CRC32: {
                if (chunk_sz != 0 || payload_sz != 4ULL) {
                    snprintf(err_buf, err_cap, "chunk %u CRC32 header invalid on apply pass", idx);
                    goto fail;
                }
                uint8_t crc_val[4];
                if (!read_all_fd(src_fd, crc_val, 4U)) {
                    snprintf(err_buf, err_cap, "read failed during CRC32 chunk %u", idx);
                    goto fail;
                }
                break;
            }
            default:
                snprintf(err_buf, err_cap, "unexpected chunk type 0x%04x during apply", chunk_type);
                goto fail;
        }
    }

    if (total_written != expected_raw_size) {
        snprintf(err_buf, err_cap, "wrote %" PRIu64 " bytes, expected %" PRIu64,
                 total_written, expected_raw_size);
        goto fail;
    }

    free(io_buf);
    free(zero_buf);
    return true;

fail:
    free(io_buf);
    free(zero_buf);
    return false;
}

static bool verify_target_readback(int target_fd,
                                   uint64_t raw_size,
                                   const char expected_hex[SHA256_HEX_LEN + 1],
                                   char *err_buf,
                                   size_t err_cap) {
    if (lseek(target_fd, 0, SEEK_SET) != 0) {
        snprintf(err_buf, err_cap, "lseek target to 0 for readback failed: %s", strerror(errno));
        return false;
    }
    uint8_t *buf = (uint8_t *)malloc(IO_BUF_SIZE);
    if (!buf) {
        snprintf(err_buf, err_cap, "out of memory allocating readback buffer");
        return false;
    }

    sha256_ctx hash;
    sha256_init(&hash);
    uint64_t remaining = raw_size;
    while (remaining > 0) {
        size_t step = remaining < (uint64_t)IO_BUF_SIZE ? (size_t)remaining : IO_BUF_SIZE;
        if (!read_all_fd(target_fd, buf, step)) {
            snprintf(err_buf, err_cap, "readback failed with %" PRIu64 " bytes remaining", remaining);
            free(buf);
            return false;
        }
        sha256_update(&hash, buf, step);
        remaining -= (uint64_t)step;
    }
    free(buf);

    uint8_t digest[SHA256_BYTES];
    char digest_hex[SHA256_HEX_LEN + 1];
    sha256_final(&hash, digest);
    sha256_hex(digest, digest_hex);
    if (!ct_memeq((const uint8_t *)digest_hex, (const uint8_t *)expected_hex, SHA256_HEX_LEN)) {
        snprintf(err_buf, err_cap, "readback sha256 mismatch (got %s, expected %s)",
                 digest_hex, expected_hex);
        return false;
    }
    return true;
}

/* ============================================================================
 * Test-mode helpers (compiled out completely in production builds)
 * ========================================================================== */

#ifdef SILVERING_OTA_TEST_MODE
static int hex_nibble(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

static bool load_test_pubkey_modulus(const char *path, uint8_t out[RSA2048_BYTES]) {
    uint8_t *raw = NULL;
    size_t len = 0;
    if (!read_file_bounded(path, 4096U, &raw, &len)) {
        return false;
    }
    if (len == RSA2048_BYTES) {
        memcpy(out, raw, RSA2048_BYTES);
        free(raw);
        return true;
    }
    /* Strip whitespace and decode 512 hex chars. */
    char hex[RSA2048_BYTES * 2U];
    size_t hex_len = 0;
    for (size_t i = 0; i < len; i++) {
        if (isspace((unsigned char)raw[i])) continue;
        if (hex_len >= sizeof(hex)) {
            free(raw);
            return false;
        }
        hex[hex_len++] = (char)raw[i];
    }
    free(raw);
    if (hex_len != RSA2048_BYTES * 2U) {
        return false;
    }
    for (size_t i = 0; i < RSA2048_BYTES; i++) {
        int hi = hex_nibble(hex[i * 2U]);
        int lo = hex_nibble(hex[i * 2U + 1U]);
        if (hi < 0 || lo < 0) return false;
        out[i] = (uint8_t)((hi << 4) | lo);
    }
    return true;
}
#endif

/* ============================================================================
 * Main early-boot apply entrypoint
 * ========================================================================== */

static void print_usage(const char *prog) {
    fprintf(stderr,
            "Usage: %s [--stage-dir DIR] [--target DEV]"
            " | --sha256 FILE"
#ifdef SILVERING_OTA_TEST_MODE
            " [--no-reboot] [--pubkey-modulus FILE] [--fake-kernel STR] [--expected-platform-cert HEX]"
#endif
            "\n",
            prog);
}

static int run_sha256_file(const char *path) {
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    if (fd < 0) {
        fprintf(stderr, "silvering-ota-apply: cannot open %s: %s\n", path, strerror(errno));
        return 1;
    }
    uint8_t *buf = (uint8_t *)malloc(IO_BUF_SIZE);
    if (!buf) {
        close(fd);
        fprintf(stderr, "silvering-ota-apply: out of memory\n");
        return 1;
    }
    sha256_ctx ctx;
    sha256_init(&ctx);
    for (;;) {
        ssize_t n = read(fd, buf, IO_BUF_SIZE);
        if (n < 0) {
            if (errno == EINTR) continue;
            fprintf(stderr, "silvering-ota-apply: read error on %s: %s\n", path, strerror(errno));
            free(buf);
            close(fd);
            return 1;
        }
        if (n == 0) break;
        sha256_update(&ctx, buf, (size_t)n);
    }
    free(buf);
    close(fd);
    uint8_t digest[SHA256_BYTES];
    char hex[SHA256_HEX_LEN + 1];
    sha256_final(&ctx, digest);
    sha256_hex(digest, hex);
    printf("%s  %s\n", hex, path);
    return 0;
}

#ifdef __linux__
static bool is_all_digits(const char *s) {
    if (!s || s[0] == '\0') {
        return false;
    }
    for (const char *p = s; *p != '\0'; p++) {
        if (!isdigit((unsigned char)*p)) {
            return false;
        }
    }
    return true;
}

static bool is_system_path(const char *path) {
    if (!path) {
        return false;
    }
    return strcmp(path, "/system") == 0 ||
           strncmp(path, "/system/", 8U) == 0 ||
           strncmp(path, "/system ", 8U) == 0;
}

/* Android 6 class main / framework daemons that only start after init's
 * `on boot` finishes (`on nonencrypted` -> `class_start main`). Their presence
 * proves we are no longer in early boot (e.g., manual invocation or
 * init.qcom.post_boot.sh fallback at sys.boot_completed=1). */
static bool is_late_boot_exe(const char *exe_path) {
    if (!exe_path) {
        return false;
    }
    static const char *const LATE_EXES[] = {
        "/system/bin/app_process",
        "/system/bin/app_process32",
        "/system/bin/app_process64",
        "/system/bin/installd",
        "/system/bin/keystore",
        "/system/bin/mediaserver",
        "/system/bin/netd",
        "/system/bin/drmserver",
        "/system/bin/sdcard",
    };
    const char *deleted_suffix = " (deleted)";
    size_t len = strlen(exe_path);
    size_t suffix_len = strlen(deleted_suffix);
    if (len >= suffix_len && strcmp(exe_path + len - suffix_len, deleted_suffix) == 0) {
        len -= suffix_len;
    }
    for (size_t i = 0; i < sizeof(LATE_EXES) / sizeof(LATE_EXES[0]); i++) {
        size_t target_len = strlen(LATE_EXES[i]);
        if (len == target_len && memcmp(exe_path, LATE_EXES[i], target_len) == 0) {
            return true;
        }
    }
    return false;
}

/* Extract the single-character process state from a Linux /proc/<pid>/stat
 * line, locating the LAST ')' to handle comm names containing spaces or parens. */
static char parse_proc_stat_state(const char *stat_line) {
    if (!stat_line) {
        return '\0';
    }
    const char *rparen = strrchr(stat_line, ')');
    if (!rparen || rparen[1] != ' ' || rparen[2] == '\0') {
        return '\0';
    }
    return rparen[2];
}

/* True once PID has either exited completely or become a zombie ('Z'/'X'/'x').
 * When PID 1 (init) is blocked synchronously inside insmod -> call_usermodehelper,
 * init cannot reap killed children; they become zombies whose mm, cwd, and fds
 * have already been released by kernel do_exit(). */
static bool is_pid_dead_or_zombie(const char *proc_root, pid_t pid) {
    char stat_path[128];
    int n = snprintf(stat_path, sizeof(stat_path), "%s/%ld/stat", proc_root, (long)pid);
    if (n <= 0 || (size_t)n >= sizeof(stat_path)) {
        return false;
    }
    int fd = open(stat_path, O_RDONLY | O_CLOEXEC);
    if (fd < 0) {
        return errno == ENOENT || errno == ESRCH;
    }
    char buf[512];
    ssize_t r;
    do {
        r = read(fd, buf, sizeof(buf) - 1U);
    } while (r < 0 && errno == EINTR);
    int read_err = (r < 0) ? errno : 0;
    close(fd);
    if (r < 0) {
        return read_err == ENOENT || read_err == ESRCH;
    }
    if (r == 0) {
        return false;
    }
    buf[r] = '\0';
    char st = parse_proc_stat_state(buf);
    return st == 'Z' || st == 'X' || st == 'x';
}

static void copy_label(char *dst, size_t cap, const char *prefix, const char *val) {
    if (!dst || cap == 0) {
        return;
    }
    size_t pos = 0;
    if (prefix) {
        while (prefix[pos] != '\0' && pos + 1U < cap) {
            dst[pos] = prefix[pos];
            pos++;
        }
    }
    if (val) {
        size_t i = 0;
        while (val[i] != '\0' && pos + 1U < cap) {
            dst[pos++] = val[i++];
        }
    }
    dst[pos] = '\0';
}

static bool pid_references_system(const char *proc_root,
                                  long pid_val,
                                  char *exe_out,
                                  size_t exe_cap) {
    if (exe_out && exe_cap > 0) {
        exe_out[0] = '\0';
    }
    char link_path[128];
    char target[PATH_MAX];

    int n = snprintf(link_path, sizeof(link_path), "%s/%ld/exe", proc_root, pid_val);
    if (n > 0 && (size_t)n < sizeof(link_path)) {
        ssize_t r = readlink(link_path, target, sizeof(target) - 1U);
        if (r > 0) {
            target[r] = '\0';
            copy_label(exe_out, exe_cap, NULL, target);
            if (is_system_path(target)) {
                return true;
            }
        }
    }

    n = snprintf(link_path, sizeof(link_path), "%s/%ld/cwd", proc_root, pid_val);
    if (n > 0 && (size_t)n < sizeof(link_path)) {
        ssize_t r = readlink(link_path, target, sizeof(target) - 1U);
        if (r > 0) {
            target[r] = '\0';
            if (is_system_path(target)) {
                if (exe_out && exe_cap > 0 && exe_out[0] == '\0') {
                    copy_label(exe_out, exe_cap, "cwd:", target);
                }
                return true;
            }
        }
    }

    n = snprintf(link_path, sizeof(link_path), "%s/%ld/maps", proc_root, pid_val);
    if (n > 0 && (size_t)n < sizeof(link_path)) {
        FILE *fp = fopen(link_path, "r");
        if (fp) {
            char line[512];
            bool found = false;
            while (fgets(line, sizeof(line), fp) != NULL) {
                char *slash = strchr(line, '/');
                if (slash && slash > line && slash[-1] == ' ') {
                    size_t slen = strlen(slash);
                    while (slen > 0 && (slash[slen - 1U] == '\n' || slash[slen - 1U] == '\r')) {
                        slash[--slen] = '\0';
                    }
                    if (is_system_path(slash)) {
                        found = true;
                        break;
                    }
                }
            }
            fclose(fp);
            if (found) {
                if (exe_out && exe_cap > 0 && exe_out[0] == '\0') {
                    copy_label(exe_out, exe_cap, "maps:", "/system");
                }
                return true;
            }
        }
    }

    char fd_dir_path[128];
    n = snprintf(fd_dir_path, sizeof(fd_dir_path), "%s/%ld/fd", proc_root, pid_val);
    if (n > 0 && (size_t)n < sizeof(fd_dir_path)) {
        DIR *fddir = opendir(fd_dir_path);
        if (fddir) {
            struct dirent *dent;
            bool found = false;
            while ((dent = readdir(fddir)) != NULL) {
                if (!is_all_digits(dent->d_name)) {
                    continue;
                }
                char fd_entry[384];
                int fn = snprintf(fd_entry, sizeof(fd_entry), "%s/%s", fd_dir_path, dent->d_name);
                if (fn <= 0 || (size_t)fn >= sizeof(fd_entry)) {
                    continue;
                }
                ssize_t r = readlink(fd_entry, target, sizeof(target) - 1U);
                if (r > 0) {
                    target[r] = '\0';
                    if (is_system_path(target)) {
                        if (exe_out && exe_cap > 0 && exe_out[0] == '\0') {
                            copy_label(exe_out, exe_cap, "fd:", target);
                        }
                        found = true;
                        break;
                    }
                }
            }
            closedir(fddir);
            if (found) {
                return true;
            }
        }
    }

    return false;
}
#endif

#if defined(__linux__) && !defined(SILVERING_OTA_TEST_MODE)
#define RAM_EXEC_PATH "/dev/silvering-ota-apply"

static void sleep_ms(unsigned int ms) {
    struct timespec req;
    req.tv_sec = (time_t)(ms / 1000U);
    req.tv_nsec = (long)((ms % 1000U) * 1000000UL);
    while (nanosleep(&req, &req) != 0 && errno == EINTR) {
    }
}

static bool wait_pids_dead_or_zombie(const pid_t *pids, size_t count, unsigned int timeout_ms) {
    unsigned int elapsed = 0;
    for (;;) {
        bool all_done = true;
        for (size_t i = 0; i < count; i++) {
            if (!is_pid_dead_or_zombie("/proc", pids[i])) {
                all_done = false;
                break;
            }
        }
        if (all_done) {
            return true;
        }
        if (elapsed >= timeout_ms) {
            return false;
        }
        sleep_ms(10U);
        elapsed += 10U;
    }
}

/* Refuse late-boot apply if any Android class-main / framework daemon is
 * running. Otherwise, stop early-boot /system holders (logd, class core
 * daemons like servicemanager/vold/lmkd/surfaceflinger/ssr_setup/rmt_storage,
 * and one-shot core shell scripts) while PID 1 (init) is paused inside insmod,
 * so /system can be unmounted cleanly before writing. */
static bool quiesce_early_boot_system_users(bool *out_stopped_any, char *err_buf, size_t err_cap) {
    if (out_stopped_any) {
        *out_stopped_any = false;
    }
    pid_t self_pid = getpid();

    for (int pass = 0; pass < 3; pass++) {
        DIR *proc = opendir("/proc");
        if (!proc) {
            snprintf(err_buf, err_cap, "cannot open /proc: %s", strerror(errno));
            return false;
        }

        pid_t holders[128];
        size_t holder_count = 0;
        struct dirent *ent;
        while ((ent = readdir(proc)) != NULL) {
            if (!is_all_digits(ent->d_name)) {
                continue;
            }
            char *endptr = NULL;
            errno = 0;
            long pid_val = strtol(ent->d_name, &endptr, 10);
            if (errno != 0 || !endptr || *endptr != '\0' || pid_val <= 1) {
                continue;
            }
            pid_t pid = (pid_t)pid_val;
            if (pid == self_pid || is_pid_dead_or_zombie("/proc", pid)) {
                continue;
            }

            char exe_target[PATH_MAX];
            exe_target[0] = '\0';
            if (pass == 0) {
                char exe_link[64];
                snprintf(exe_link, sizeof(exe_link), "/proc/%ld/exe", pid_val);
                ssize_t n = readlink(exe_link, exe_target, sizeof(exe_target) - 1U);
                if (n > 0) {
                    exe_target[n] = '\0';
                    if (is_late_boot_exe(exe_target)) {
                        snprintf(err_buf, err_cap,
                                 "late-boot process running: pid %ld (%.200s)",
                                 pid_val, exe_target);
                        closedir(proc);
                        return false;
                    }
                }
            }

            if (pid_references_system("/proc", pid_val, exe_target, sizeof(exe_target))) {
                if (holder_count < (sizeof(holders) / sizeof(holders[0]))) {
                    holders[holder_count++] = pid;
                }
            }
        }
        closedir(proc);

        if (holder_count == 0) {
            return true;
        }

        if (out_stopped_any) {
            *out_stopped_any = true;
        }

        if (pass == 0) {
            for (size_t i = 0; i < holder_count; i++) {
                (void)kill(holders[i], SIGTERM);
            }
            if (wait_pids_dead_or_zombie(holders, holder_count, 500U)) {
                continue;
            }
        }

        for (size_t i = 0; i < holder_count; i++) {
            if (!is_pid_dead_or_zombie("/proc", holders[i])) {
                (void)kill(holders[i], SIGKILL);
            }
        }
        (void)wait_pids_dead_or_zombie(holders, holder_count, 500U);
    }

    return true;
}

static void format_system_holders(char *out, size_t cap) {
    out[0] = '\0';
    DIR *proc = opendir("/proc");
    if (!proc) {
        return;
    }
    pid_t self_pid = getpid();
    size_t used = 0;
    int shown = 0;
    struct dirent *ent;
    while ((ent = readdir(proc)) != NULL && shown < 6) {
        if (!is_all_digits(ent->d_name)) {
            continue;
        }
        long pid_val = strtol(ent->d_name, NULL, 10);
        if (pid_val <= 0 || (pid_t)pid_val == self_pid || is_pid_dead_or_zombie("/proc", (pid_t)pid_val)) {
            continue;
        }
        char ref[128];
        if (pid_references_system("/proc", pid_val, ref, sizeof(ref))) {
            int n = snprintf(out + used, cap - used, "%s%ld:%s",
                             shown > 0 ? "," : "", pid_val, ref[0] ? ref : "?");
            if (n <= 0 || (size_t)n >= cap - used) {
                break;
            }
            used += (size_t)n;
            shown++;
        }
    }
    closedir(proc);
}

static bool maybe_reexec_from_ram(int argc, char **argv, char *err_buf, size_t err_cap) {
    if (argc > 0 && strcmp(argv[0], RAM_EXEC_PATH) == 0) {
        /* Already running from tmpfs RAM; remove the transient path and release
         * any /system cwd immediately. */
        (void)unlink(RAM_EXEC_PATH);
        if (chdir("/") != 0) {
            snprintf(err_buf, err_cap, "chdir(/) failed: %s", strerror(errno));
            return false;
        }
        return true;
    }
    int src = open("/proc/self/exe", O_RDONLY | O_CLOEXEC);
    if (src < 0) {
        snprintf(err_buf, err_cap, "cannot open /proc/self/exe: %s", strerror(errno));
        return false;
    }
    (void)unlink(RAM_EXEC_PATH);
    int dst = open(RAM_EXEC_PATH, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0700);
    if (dst < 0) {
        int saved = errno;
        close(src);
        snprintf(err_buf, err_cap, "cannot create %s: %s", RAM_EXEC_PATH, strerror(saved));
        return false;
    }
    uint8_t buf[65536];
    bool ok = true;
    int io_err = 0;
    for (;;) {
        ssize_t n = read(src, buf, sizeof(buf));
        if (n < 0) {
            if (errno == EINTR) continue;
            io_err = errno ? errno : EIO;
            ok = false;
            break;
        }
        if (n == 0) break;
        if (!write_all_fd(dst, buf, (size_t)n)) {
            io_err = errno ? errno : EIO;
            ok = false;
            break;
        }
    }
    if (ok && fchmod(dst, 0700) != 0) {
        io_err = errno ? errno : EIO;
        ok = false;
    }
    close(src);
    if (close(dst) != 0 && ok) {
        io_err = errno ? errno : EIO;
        ok = false;
    }
    if (!ok) {
        (void)unlink(RAM_EXEC_PATH);
        snprintf(err_buf, err_cap, "failed copying binary to %s: %s", RAM_EXEC_PATH, strerror(io_err));
        return false;
    }
    static char ram_exec_arg0[] = RAM_EXEC_PATH;
    char **new_argv = (char **)malloc(((size_t)argc + 1U) * sizeof(char *));
    if (!new_argv) {
        (void)unlink(RAM_EXEC_PATH);
        snprintf(err_buf, err_cap, "out of memory preparing RAM re-exec argv");
        return false;
    }
    new_argv[0] = ram_exec_arg0;
    for (int i = 1; i < argc; i++) {
        new_argv[i] = argv[i];
    }
    new_argv[argc] = NULL;
    (void)execv(RAM_EXEC_PATH, new_argv);
    int exec_err = errno ? errno : EIO;
    free(new_argv);
    (void)unlink(RAM_EXEC_PATH);
    snprintf(err_buf, err_cap, "execv(%s) failed: %s", RAM_EXEC_PATH, strerror(exec_err));
    return false;
}
#endif

#if defined(__linux__) && defined(SILVERING_OTA_TEST_MODE)
static int run_selftest_early_boot(const char *fake_proc_root) {
    /* 1. Verify /proc/<pid>/stat parsing including spaces & parens in comm. */
    if (parse_proc_stat_state("123 (rmt_storage) S 1 1 1") != 'S' ||
        parse_proc_stat_state("456 (kworker/u8:1) Z 1 1 1") != 'Z' ||
        parse_proc_stat_state("789 (a (b) c) X 1 1 1") != 'X' ||
        parse_proc_stat_state("malformed") != '\0') {
        fprintf(stderr, "selftest: parse_proc_stat_state failed\n");
        return 1;
    }

    /* 2. Verify early-boot vs late-boot exe classification. */
    if (is_late_boot_exe("/system/bin/logd") ||
        is_late_boot_exe("/system/bin/servicemanager") ||
        is_late_boot_exe("/system/bin/vold") ||
        is_late_boot_exe("/system/bin/lmkd") ||
        is_late_boot_exe("/system/bin/surfaceflinger") ||
        is_late_boot_exe("/system/bin/rmt_storage") ||
        is_late_boot_exe("/system/bin/ssr_setup") ||
        is_late_boot_exe("/system/bin/sh")) {
        fprintf(stderr, "selftest: early-boot daemon misclassified as late-boot\n");
        return 1;
    }
    if (!is_late_boot_exe("/system/bin/app_process64") ||
        !is_late_boot_exe("/system/bin/app_process32") ||
        !is_late_boot_exe("/system/bin/app_process64 (deleted)") ||
        !is_late_boot_exe("/system/bin/installd") ||
        !is_late_boot_exe("/system/bin/keystore") ||
        !is_late_boot_exe("/system/bin/mediaserver") ||
        !is_late_boot_exe("/system/bin/netd") ||
        !is_late_boot_exe("/system/bin/drmserver") ||
        !is_late_boot_exe("/system/bin/sdcard")) {
        fprintf(stderr, "selftest: late-boot daemon not rejected\n");
        return 1;
    }

    /* 3. Verify real Linux zombie detection while parent has not reaped child. */
    pid_t child = fork();
    if (child < 0) {
        fprintf(stderr, "selftest: fork failed: %s\n", strerror(errno));
        return 1;
    }
    if (child == 0) {
        _exit(0);
    }
    bool became_zombie = false;
    for (int i = 0; i < 100; i++) {
        if (is_pid_dead_or_zombie("/proc", child)) {
            became_zombie = true;
            break;
        }
        struct timespec req = { 0, 10000000L };
        (void)nanosleep(&req, NULL);
    }
    int status = 0;
    (void)waitpid(child, &status, 0);
    if (!became_zombie) {
        fprintf(stderr, "selftest: zombie child was not detected as dead/zombie\n");
        return 1;
    }
    if (is_pid_dead_or_zombie("/proc", getpid())) {
        fprintf(stderr, "selftest: running self process misclassified as dead/zombie\n");
        return 1;
    }

    /* 4. Optional synthetic proc root check for exe/cwd/maps/fd /system detection. */
    if (fake_proc_root != NULL) {
        char ref[128];
        if (!pid_references_system(fake_proc_root, 101, ref, sizeof(ref)) ||
            !pid_references_system(fake_proc_root, 102, ref, sizeof(ref)) ||
            !pid_references_system(fake_proc_root, 103, ref, sizeof(ref)) ||
            !pid_references_system(fake_proc_root, 104, ref, sizeof(ref)) ||
            pid_references_system(fake_proc_root, 105, ref, sizeof(ref))) {
            fprintf(stderr, "selftest: pid_references_system synthetic check failed\n");
            return 1;
        }
    }

    printf("selftest_early_boot=ok\n");
    return 0;
}
#endif

static void handle_post_umount_failure(const char *target_path,
                                       bool unmounted_system,
                                       bool stopped_services,
                                       bool wrote_any,
                                       bool no_reboot) {
#if defined(__linux__) && !defined(SILVERING_OTA_TEST_MODE)
    if (wrote_any) {
        sync();
        if (!no_reboot) {
            (void)reboot(RB_AUTOBOOT);
        }
    } else if (stopped_services && !no_reboot) {
        /* We stopped early-boot core daemons before a pre-write failure; pending
         * is already removed, so reboot cleanly into the untouched old /system. */
        sync();
        (void)reboot(RB_AUTOBOOT);
    } else if (unmounted_system && !no_reboot) {
        if (mount(target_path, "/system", "ext4", MS_RDONLY, NULL) != 0) {
            fprintf(stderr, "silvering-ota-apply: failed to remount /system read-only: %s\n",
                    strerror(errno));
        }
    }
#else
    (void)target_path;
    (void)unmounted_system;
    (void)stopped_services;
    (void)wrote_any;
    (void)no_reboot;
#endif
}

int main(int argc, char **argv) {
    const char *stage_dir = DEFAULT_STAGE_DIR;
    const char *target_path = DEFAULT_TARGET_DEV;
    const char *sha256_path = NULL;
    bool no_reboot = false;
#ifdef SILVERING_OTA_TEST_MODE
    const char *pubkey_modulus_path = NULL;
    const char *fake_kernel = NULL;
    const char *expected_platform_cert = SILVERING_OTA_EXPECTED_PLATFORM_CERT_SHA256;
#ifdef __linux__
    bool selftest_early_boot = false;
    const char *fake_proc_root = NULL;
#endif
#else
    const char *expected_platform_cert = SILVERING_OTA_EXPECTED_PLATFORM_CERT_SHA256;
#endif

    for (int i = 1; i < argc; i++) {
        if (strcmp(argv[i], "--stage-dir") == 0 && i + 1 < argc) {
            stage_dir = argv[++i];
        } else if (strcmp(argv[i], "--target") == 0 && i + 1 < argc) {
            target_path = argv[++i];
        } else if (strcmp(argv[i], "--sha256") == 0 && i + 1 < argc) {
            sha256_path = argv[++i];
#ifdef SILVERING_OTA_TEST_MODE
        } else if (strcmp(argv[i], "--no-reboot") == 0) {
            /* Test builds only: it also skips unmounting the target. */
            no_reboot = true;
        } else if (strcmp(argv[i], "--pubkey-modulus") == 0 && i + 1 < argc) {
            pubkey_modulus_path = argv[++i];
        } else if (strcmp(argv[i], "--fake-kernel") == 0 && i + 1 < argc) {
            fake_kernel = argv[++i];
        } else if (strcmp(argv[i], "--expected-platform-cert") == 0 && i + 1 < argc) {
            expected_platform_cert = argv[++i];
#ifdef __linux__
        } else if (strcmp(argv[i], "--selftest-early-boot") == 0) {
            selftest_early_boot = true;
        } else if (strcmp(argv[i], "--fake-proc") == 0 && i + 1 < argc) {
            fake_proc_root = argv[++i];
#endif
#endif
        } else if (strcmp(argv[i], "--help") == 0 || strcmp(argv[i], "-h") == 0) {
            print_usage(argv[0]);
            return 0;
        } else {
            fprintf(stderr, "silvering-ota-apply: unknown argument: %s\n", argv[i]);
            print_usage(argv[0]);
            return 2;
        }
    }

#if defined(__linux__) && defined(SILVERING_OTA_TEST_MODE)
    if (selftest_early_boot) {
        return run_selftest_early_boot(fake_proc_root);
    }
#endif

    if (sha256_path != NULL) {
        return run_sha256_file(sha256_path);
    }

    /* 1. Fast no-op path (<5 ms) when no pending OTA marker exists. */
    char pending_path[PATH_MAX];
    if (!path_join(pending_path, sizeof(pending_path), stage_dir, "pending")) {
        fprintf(stderr, "silvering-ota-apply: stage-dir path too long\n");
        return 1;
    }
    struct stat pending_st;
    if (lstat(pending_path, &pending_st) != 0) {
        if (errno == ENOENT) {
            return 0;
        }
        fprintf(stderr, "silvering-ota-apply: cannot stat %s: %s\n", pending_path, strerror(errno));
        return 1;
    }
    if (!S_ISREG(pending_st.st_mode)) {
        fprintf(stderr, "silvering-ota-apply: %s is not a regular file\n", pending_path);
        return 1;
    }

    uint64_t start_ms = monotonic_ms();
    char err_buf[512];

#if defined(__linux__) && !defined(SILVERING_OTA_TEST_MODE)
    if (!no_reboot) {
        if (!maybe_reexec_from_ram(argc, argv, err_buf, sizeof(err_buf))) {
            record_failure(stage_dir, "ram_reexec_failed", err_buf, start_ms);
            return 1;
        }
        struct stat stage_st;
        if (stat(stage_dir, &stage_st) != 0 || !S_ISDIR(stage_st.st_mode)) {
            record_failure(stage_dir, "insecure_stage_dir",
                           "stage directory is missing or not a directory", start_ms);
            return 1;
        }
        if ((stage_st.st_mode & S_IWOTH) != 0) {
            record_failure(stage_dir, "insecure_stage_dir",
                           "stage directory must not be world-writable", start_ms);
            return 1;
        }
    }
#endif

    uint8_t modulus[RSA2048_BYTES];
    memcpy(modulus, SILVERING_OTA_PUBKEY_MODULUS, RSA2048_BYTES);
#ifdef SILVERING_OTA_TEST_MODE
    if (pubkey_modulus_path != NULL) {
        if (!load_test_pubkey_modulus(pubkey_modulus_path, modulus)) {
            record_failure(stage_dir, "pubkey_load_failed", "cannot load --pubkey-modulus", start_ms);
            return 1;
        }
    }
#endif

    /* 2. Read manifest.json and manifest.sig. */
    char manifest_path[PATH_MAX];
    char sig_path[PATH_MAX];
    char image_path[PATH_MAX];
    if (!path_join(manifest_path, sizeof(manifest_path), stage_dir, "manifest.json") ||
        !path_join(sig_path, sizeof(sig_path), stage_dir, "manifest.sig") ||
        !path_join(image_path, sizeof(image_path), stage_dir, "system.img")) {
        record_failure(stage_dir, "path_too_long", "staged file path exceeds PATH_MAX", start_ms);
        return 1;
    }

    uint8_t *manifest_bytes = NULL;
    size_t manifest_len = 0;
    if (!read_file_bounded(manifest_path, MAX_MANIFEST_BYTES, &manifest_bytes, &manifest_len) || manifest_len == 0) {
        record_failure(stage_dir, "manifest_read_failed", "missing, empty, or oversized manifest.json", start_ms);
        free(manifest_bytes);
        return 1;
    }

    uint8_t *sig_bytes = NULL;
    size_t sig_len = 0;
    if (!read_file_bounded(sig_path, RSA2048_BYTES, &sig_bytes, &sig_len) || sig_len != RSA2048_BYTES) {
        record_failure(stage_dir, "signature_read_failed", "manifest.sig must be exactly 256 bytes", start_ms);
        free(manifest_bytes);
        free(sig_bytes);
        return 1;
    }

    /* 3. Verify RSA-2048 PKCS#1 v1.5 SHA-256 signature over exact manifest.json bytes. */
    sha256_ctx manifest_hash;
    uint8_t manifest_digest[SHA256_BYTES];
    sha256_init(&manifest_hash);
    sha256_update(&manifest_hash, manifest_bytes, manifest_len);
    sha256_final(&manifest_hash, manifest_digest);

    bool sig_ok = rsa2048_pkcs1v15_sha256_verify(modulus, sig_bytes, manifest_digest);
    free(sig_bytes);
    if (!sig_ok) {
        free(manifest_bytes);
        record_failure(stage_dir, "invalid_signature",
                       "manifest.sig failed RSA-2048 PKCS#1 v1.5 SHA-256 verification", start_ms);
        return 1;
    }

    /* 4. Parse and validate manifest.json fields. */
    ota_manifest manifest;
    if (!parse_manifest_json(manifest_bytes, manifest_len, &manifest, err_buf, sizeof(err_buf))) {
        free(manifest_bytes);
        record_failure(stage_dir, "invalid_manifest", err_buf, start_ms);
        return 1;
    }
    free(manifest_bytes);

    if (expected_platform_cert && expected_platform_cert[0] != '\0') {
        if (!manifest.has_platform_cert_sha256 ||
            !ct_memeq((const uint8_t *)manifest.platform_cert_sha256,
                      (const uint8_t *)expected_platform_cert,
                      SHA256_HEX_LEN)) {
            record_failure(stage_dir, "platform_cert_mismatch",
                           "manifest platform_cert_sha256 does not match compiled-in platform key", start_ms);
            return 1;
        }
    }

    /* 5. Verify running kernel release matches manifest.kernel_release. */
    char running_kernel[256];
    running_kernel[0] = '\0';
#ifdef SILVERING_OTA_TEST_MODE
    if (fake_kernel != NULL) {
        snprintf(running_kernel, sizeof(running_kernel), "%s", fake_kernel);
    }
#endif
    if (running_kernel[0] == '\0') {
#ifdef __linux__
        struct utsname uts;
        if (uname(&uts) != 0) {
            record_failure(stage_dir, "uname_failed", strerror(errno), start_ms);
            return 1;
        }
        snprintf(running_kernel, sizeof(running_kernel), "%s", uts.release);
#else
        record_failure(stage_dir, "uname_unsupported", "kernel release check requires Linux or --fake-kernel", start_ms);
        return 1;
#endif
    }

    if (strcmp(running_kernel, manifest.kernel_release) != 0) {
        snprintf(err_buf, sizeof(err_buf),
                 "kernel mismatch: running '%.128s' != manifest '%.128s'",
                 running_kernel, manifest.kernel_release);
        record_failure(stage_dir, "kernel_mismatch", err_buf, start_ms);
        return 1;
    }

    /* Verify target exists and is large enough BEFORE opening it for writing. */
    {
        int ro_fd = open(target_path, O_RDONLY | O_CLOEXEC);
        if (ro_fd < 0) {
            snprintf(err_buf, sizeof(err_buf), "cannot open target %.200s read-only: %s",
                     target_path, strerror(errno));
            record_failure(stage_dir, "target_open_failed", err_buf, start_ms);
            return 1;
        }
        uint64_t target_size = 0;
        bool is_blk = false;
        bool sz_ok = get_target_size(ro_fd, &target_size, &is_blk, err_buf, sizeof(err_buf));
        close(ro_fd);
        if (!sz_ok) {
            record_failure(stage_dir, "target_size_failed", err_buf, start_ms);
            return 1;
        }
        if (manifest.raw_size > target_size) {
            snprintf(err_buf, sizeof(err_buf),
                     "manifest raw_size %" PRIu64 " exceeds target size %" PRIu64,
                     manifest.raw_size, target_size);
            record_failure(stage_dir, "target_too_small", err_buf, start_ms);
            return 1;
        }
    }

    /* 6. Open system.img ONCE (O_NOFOLLOW + S_ISREG) and pre-validate SHA-256 and
     *    sparse header/chunks BEFORE unmounting /system or opening target R/W. */
    int src_fd = open(image_path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
    if (src_fd < 0) {
        snprintf(err_buf, sizeof(err_buf), "cannot open %.200s: %s", image_path, strerror(errno));
        record_failure(stage_dir, "sparse_precheck_failed", err_buf, start_ms);
        return 1;
    }
    struct stat src_st;
    if (fstat(src_fd, &src_st) != 0 || !S_ISREG(src_st.st_mode) ||
        src_st.st_size < (off_t)SPARSE_HEADER_SIZE) {
        close(src_fd);
        record_failure(stage_dir, "sparse_precheck_failed",
                       "system.img is not a regular file or is too small", start_ms);
        return 1;
    }
#if defined(__linux__) && !defined(SILVERING_OTA_TEST_MODE)
    if (!no_reboot && (src_st.st_mode & S_IWOTH) != 0) {
        close(src_fd);
        record_failure(stage_dir, "insecure_image_perms",
                       "system.img must not be world-writable", start_ms);
        return 1;
    }
    /* The ADB shell staged this file. Take it over before hashing it, so that the
     * bytes verified below are the bytes written later. */
    if (!no_reboot && (fchown(src_fd, 0, 0) != 0 || fchmod(src_fd, 0600) != 0)) {
        snprintf(err_buf, sizeof(err_buf), "cannot take over system.img: %s", strerror(errno));
        close(src_fd);
        record_failure(stage_dir, "insecure_image_perms", err_buf, start_ms);
        return 1;
    }
#endif

    sparse_header shdr;
    if (!prevalidate_sparse_image(src_fd, &manifest, &shdr, err_buf, sizeof(err_buf))) {
        close(src_fd);
        record_failure(stage_dir, "sparse_precheck_failed", err_buf, start_ms);
        return 1;
    }

    if (lseek(src_fd, (off_t)shdr.file_hdr_sz, SEEK_SET) != (off_t)shdr.file_hdr_sz) {
        snprintf(err_buf, sizeof(err_buf), "lseek system.img to %u failed: %s",
                 shdr.file_hdr_sz, strerror(errno));
        close(src_fd);
        record_failure(stage_dir, "sparse_precheck_failed", err_buf, start_ms);
        return 1;
    }

    if (!count_attempt(stage_dir, err_buf, sizeof(err_buf))) {
        close(src_fd);
        record_failure(stage_dir, "attempt_refused", err_buf, start_ms);
        return 1;
    }

    /* 7. In real Android mode (not --no-reboot / test mode), verify early-boot state,
     *    quiesce early-boot /system holders (logd, class core daemons, rmt_storage),
     *    lock binary pages in RAM, and unmount /system cleanly right before opening
     *    target_path O_RDWR. Never overwrite a mounted /system. */
    bool unmounted_system = false;
    bool stopped_services = false;
#if defined(__linux__) && !defined(SILVERING_OTA_TEST_MODE)
    if (!no_reboot) {
        if (!quiesce_early_boot_system_users(&stopped_services, err_buf, sizeof(err_buf))) {
            close(src_fd);
            record_failure(stage_dir, "late_boot_refused", err_buf, start_ms);
            return 1;
        }
        (void)mlockall(MCL_CURRENT | MCL_FUTURE);
        sync();
        int umount_err = 0;
        bool umount_ok = false;
        for (int attempt = 0; attempt < 40; attempt++) {
            if (umount("/system") == 0) {
                umount_ok = true;
                unmounted_system = true;
                break;
            }
            umount_err = errno;
            if (umount_err == EINVAL || umount_err == ENOENT) {
                umount_ok = true;
                break;
            }
            if (umount_err != EBUSY) {
                break;
            }
            sleep_ms(50U);
        }
        if (!umount_ok) {
            close(src_fd);
            char holders[256];
            format_system_holders(holders, sizeof(holders));
            if (holders[0] != '\0') {
                snprintf(err_buf, sizeof(err_buf), "%s (holders: %.200s)",
                         strerror(umount_err), holders);
            } else {
                snprintf(err_buf, sizeof(err_buf), "%s", strerror(umount_err));
            }
            record_failure(stage_dir, "umount_busy", err_buf, start_ms);
            handle_post_umount_failure(target_path, false, stopped_services, false, no_reboot);
            return 1;
        }
    }
#endif

    /* 8. Open target block device O_RDWR and stream sparse image sequentially
     *    from the exact same pre-validated src_fd. */
    int target_fd = open(target_path, O_RDWR | O_CLOEXEC);
    if (target_fd < 0) {
        snprintf(err_buf, sizeof(err_buf), "cannot open target %.200s O_RDWR: %s",
                 target_path, strerror(errno));
        close(src_fd);
        record_failure(stage_dir, "target_open_rw_failed", err_buf, start_ms);
        handle_post_umount_failure(target_path, unmounted_system, stopped_services, false, no_reboot);
        return 1;
    }

    if (!make_target_writable(target_fd, err_buf, sizeof(err_buf))) {
        close(target_fd);
        close(src_fd);
        record_failure(stage_dir, "target_read_only", err_buf, start_ms);
        handle_post_umount_failure(target_path, unmounted_system, stopped_services, false, no_reboot);
        return 1;
    }

    uint64_t target_size = 0;
    bool target_is_blk = false;
    if (!get_target_size(target_fd, &target_size, &target_is_blk, err_buf, sizeof(err_buf))) {
        close(target_fd);
        close(src_fd);
        record_failure(stage_dir, "target_size_failed", err_buf, start_ms);
        handle_post_umount_failure(target_path, unmounted_system, stopped_services, false, no_reboot);
        return 1;
    }
    if (manifest.raw_size > target_size) {
        close(target_fd);
        close(src_fd);
        snprintf(err_buf, sizeof(err_buf),
                 "manifest raw_size %" PRIu64 " exceeds target size %" PRIu64,
                 manifest.raw_size, target_size);
        record_failure(stage_dir, "target_too_small", err_buf, start_ms);
        handle_post_umount_failure(target_path, unmounted_system, stopped_services, false, no_reboot);
        return 1;
    }

    bool wrote_any = false;
    bool stream_ok = stream_sparse_to_target(src_fd, target_fd, &shdr, manifest.raw_size,
                                             &wrote_any, err_buf, sizeof(err_buf));
    close(src_fd);
    if (!stream_ok) {
        close(target_fd);
        record_failure(stage_dir, "write_failed", err_buf, start_ms);
        handle_post_umount_failure(target_path, unmounted_system, stopped_services, wrote_any, no_reboot);
        return 1;
    }

    if (fsync(target_fd) != 0) {
        snprintf(err_buf, sizeof(err_buf), "fsync on target failed: %s", strerror(errno));
        close(target_fd);
        record_failure(stage_dir, "fsync_failed", err_buf, start_ms);
        handle_post_umount_failure(target_path, unmounted_system, stopped_services, true, no_reboot);
        return 1;
    }

#if defined(__linux__) && defined(BLKFLSBUF)
    if (target_is_blk) {
        if (ioctl(target_fd, BLKFLSBUF, 0) != 0) {
            snprintf(err_buf, sizeof(err_buf), "BLKFLSBUF on target failed: %s", strerror(errno));
            close(target_fd);
            record_failure(stage_dir, "blkflsbuf_failed", err_buf, start_ms);
            handle_post_umount_failure(target_path, unmounted_system, stopped_services, true, no_reboot);
            return 1;
        }
    }
#endif

    /* 9. Read back raw_size bytes from offset 0 and verify SHA-256 == manifest.raw_sha256. */
    if (!verify_target_readback(target_fd, manifest.raw_size, manifest.raw_sha256, err_buf, sizeof(err_buf))) {
        close(target_fd);
        record_failure(stage_dir, "readback_mismatch", err_buf, start_ms);
        handle_post_umount_failure(target_path, unmounted_system, stopped_services, true, no_reboot);
        return 1;
    }

    close(target_fd);

    /* 10. Clean up pending + system.img, write last-result.txt, sync, and reboot. */
    bool disarmed = unlink(pending_path) == 0 || errno == ENOENT;
    if (disarmed) {
        clear_attempts(stage_dir);
    } else {
        /* Keep the count: the next boot must not repeat this without limit. */
        fprintf(stderr, "silvering-ota-apply: warning: cannot remove %s: %s\n",
                pending_path, strerror(errno));
    }
    unlink(image_path);

    uint64_t elapsed_ms = monotonic_ms() - start_ms;
    char result_buf[1024];
    snprintf(result_buf, sizeof(result_buf),
             "status=ok\nbuild_id=%s\nkernel_release=%s\nraw_sha256=%s\nraw_size=%" PRIu64 "\nelapsed_ms=%" PRIu64 "\n",
             manifest.build_id,
             manifest.kernel_release,
             manifest.raw_sha256,
             manifest.raw_size,
             elapsed_ms);
    if (!write_result_file(stage_dir, result_buf)) {
        fprintf(stderr, "silvering-ota-apply: warning: failed to write last-result.txt\n");
    }
    sync();

    if (!no_reboot) {
#ifdef __linux__
        (void)reboot(RB_AUTOBOOT);
        fprintf(stderr, "silvering-ota-apply: reboot failed: %s\n", strerror(errno));
        return 1;
#endif
    }
    return disarmed ? 0 : 1;
}
