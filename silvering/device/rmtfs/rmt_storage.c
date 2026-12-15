/*
 * Silvering's rmt_storage: the modem's remote file system server, written from the documented QMI RMTFS
 * protocol (service 14, version 1, as in linux-msm/rmtfs) for the MSM IPC router of the board's 3.10
 * kernel. Qualcomm's own program is not in the image; without a server the modem cannot read its EFS,
 * stalls in initialization and its watchdog restarts it every forty seconds.
 *
 * The board's init starts /system/bin/rmt_storage as root in the rmt_storage domain at boot. The modem
 * opens its EFS images (/boot/modem_fs1, _fs2, _fsg, _fsc), asks for a buffer in the shared memory region
 * the kernel exposes as the uio device named "rmtfs", and reads and writes whole sectors between that
 * buffer and the matching eMMC partitions.
 */
#define LOG_TAG "rmt_storage"

#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <unistd.h>

#include <cutils/log.h>

#define AF_MSM_IPC 27
#define MSM_IPC_ADDR_NAME 1
struct msm_ipc_port_addr { uint32_t node_id; uint32_t port_id; };
struct msm_ipc_port_name { uint32_t service; uint32_t instance; };
struct msm_ipc_addr {
    unsigned char addrtype;
    union { struct msm_ipc_port_addr port_addr; struct msm_ipc_port_name port_name; } addr;
};
struct sockaddr_msm_ipc { unsigned short family; struct msm_ipc_addr address; unsigned char reserved; };

#define RMTFS_SERVICE 14
#define RMTFS_VERSION 1
#define RMTFS_INSTANCE 0

#define MSG_OPEN 1
#define MSG_CLOSE 2
#define MSG_RW_IOVEC 3
#define MSG_ALLOC_BUFF 4
#define MSG_GET_DEV_ERROR 5

#define QMI_REQUEST 0
#define QMI_RESPONSE 2
#define QMI_RESULT_FAILURE 1
/* RMTFS's own error codes (linux-msm/rmtfs qmi_rmtfs.qmi), not the generic QMI ones. */
#define QMI_ERR_INTERNAL 1
#define QMI_ERR_MALFORMED 2
#define QMI_ERR_INVALID_ID QMI_ERR_INTERNAL

#define SECTOR 512
#define BY_NAME "/dev/block/bootdevice/by-name/"

static const struct { const char *path, *partition; } images[] = {
    { "/boot/modem_fs1", "modemst1" },
    { "/boot/modem_fs2", "modemst2" },
    { "/boot/modem_fsg", "fsg" },
    { "/boot/modem_fsc", "fsc" },
};
#define IMAGES (sizeof(images) / sizeof(images[0]))
static int image_fd[IMAGES] = { -1, -1, -1, -1 };
static off_t image_size[IMAGES];

static uint8_t *shared;
static uint64_t shared_base, shared_size;

static int read_sysfs(const char *path, char *buf, size_t size)
{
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

/* The uio device the kernel names "rmtfs": its physical address, size and mapping. */
static int map_shared(void)
{
    char path[96], text[64];
    int i;
    for (i = 0; i < 16; i++) {
        snprintf(path, sizeof(path), "/sys/class/uio/uio%d/name", i);
        if (read_sysfs(path, text, sizeof(text)) != 0 || strcmp(text, "rmtfs") != 0)
            continue;
        snprintf(path, sizeof(path), "/sys/class/uio/uio%d/maps/map0/addr", i);
        if (read_sysfs(path, text, sizeof(text)) != 0)
            return -1;
        shared_base = strtoull(text, NULL, 0);
        snprintf(path, sizeof(path), "/sys/class/uio/uio%d/maps/map0/size", i);
        if (read_sysfs(path, text, sizeof(text)) != 0)
            return -1;
        shared_size = strtoull(text, NULL, 0);
        snprintf(path, sizeof(path), "/dev/uio%d", i);
        int fd = open(path, O_RDWR | O_CLOEXEC);
        if (fd < 0) {
            ALOGE("open %s: %s", path, strerror(errno));
            return -1;
        }
        void *p = mmap(NULL, shared_size, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
        close(fd);
        if (p == MAP_FAILED) {
            ALOGE("mmap %s: %s", path, strerror(errno));
            return -1;
        }
        shared = p;
        ALOGI("shared memory %s at 0x%llx, 0x%llx bytes", path, (unsigned long long)shared_base,
              (unsigned long long)shared_size);
        return 0;
    }
    ALOGE("no uio device named rmtfs");
    return -1;
}

/* ---- QMI messages: a 7-byte header, then type-length-value fields, all little-endian. ---- */

static uint16_t get16(const uint8_t *p) { return (uint16_t)(p[0] | p[1] << 8); }
static uint32_t get32(const uint8_t *p)
{
    return (uint32_t)p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24;
}

/* The value of field TYPE, or NULL; *len gets its length. */
static const uint8_t *field(const uint8_t *tlv, size_t size, uint8_t type, uint16_t *len)
{
    size_t at = 0;
    while (at + 3 <= size) {
        uint16_t l = get16(tlv + at + 1);
        if (at + 3 + l > size)
            return NULL;
        if (tlv[at] == type) {
            *len = l;
            return tlv + at + 3;
        }
        at += 3 + l;
    }
    return NULL;
}

static int field32(const uint8_t *tlv, size_t size, uint8_t type, uint32_t *out)
{
    uint16_t len;
    const uint8_t *v = field(tlv, size, type, &len);
    if (!v || len != 4)
        return -1;
    *out = get32(v);
    return 0;
}

struct reply { uint8_t buf[64]; size_t len; };

static void put(struct reply *r, uint8_t type, const void *value, uint16_t len)
{
    r->buf[r->len++] = type;
    r->buf[r->len++] = len & 0xff;
    r->buf[r->len++] = len >> 8;
    memcpy(r->buf + r->len, value, len);
    r->len += len;
}

static void put_result(struct reply *r, uint16_t error)
{
    uint8_t v[4] = { error ? QMI_RESULT_FAILURE : 0, 0, error & 0xff, error >> 8 };
    put(r, 0x02, v, 4);
}

static void put_u32(struct reply *r, uint8_t type, uint32_t x)
{
    uint8_t v[4] = { x & 0xff, (x >> 8) & 0xff, (x >> 16) & 0xff, x >> 24 };
    put(r, type, v, 4);
}

static int caller(const uint8_t *tlv, size_t size, uint32_t *id)
{
    return field32(tlv, size, 0x01, id) == 0 && *id < IMAGES && image_fd[*id] >= 0 ? 0 : -1;
}

static uint16_t handle_open(const uint8_t *tlv, size_t size, struct reply *r)
{
    uint16_t len;
    uint32_t i;
    const uint8_t *path = field(tlv, size, 0x01, &len);
    if (!path)
        return QMI_ERR_MALFORMED;
    for (i = 0; i < IMAGES; i++) {
        if (strlen(images[i].path) != len || memcmp(images[i].path, path, len) != 0)
            continue;
        if (image_fd[i] < 0) {
            char dev[96];
            snprintf(dev, sizeof(dev), BY_NAME "%s", images[i].partition);
            image_fd[i] = open(dev, O_RDWR | O_CLOEXEC);
            if (image_fd[i] < 0) {
                ALOGE("open %s: %s", dev, strerror(errno));
                return QMI_ERR_INTERNAL;
            }
            image_size[i] = lseek(image_fd[i], 0, SEEK_END);
        }
        ALOGI("open %s -> %s (%lld bytes), id %u", images[i].path, images[i].partition,
              (long long)image_size[i], i);
        put_u32(r, 0x10, i);
        return 0;
    }
    ALOGE("open of an unknown image %.*s", len, path);
    return QMI_ERR_INTERNAL;
}

static uint16_t handle_iovec(const uint8_t *tlv, size_t size)
{
    uint32_t id;
    uint16_t len;
    unsigned i;
    if (caller(tlv, size, &id) != 0)
        return QMI_ERR_INVALID_ID;
    const uint8_t *dir = field(tlv, size, 0x02, &len);
    if (!dir || len != 1)
        return QMI_ERR_MALFORMED;
    const uint8_t *vec = field(tlv, size, 0x03, &len);
    if (!vec || len < 1 || len != 1 + vec[0] * 12)
        return QMI_ERR_MALFORMED;
    int write = dir[0] != 0;
    for (i = 0; i < vec[0]; i++) {
        const uint8_t *e = vec + 1 + i * 12;
        uint64_t sector = get32(e), phys = get32(e + 4), count = get32(e + 8);
        uint64_t bytes = count * SECTOR, offset = sector * SECTOR;
        if (phys < shared_base || phys - shared_base + bytes > shared_size ||
            offset + bytes > (uint64_t)image_size[id]) {
            ALOGE("%s of %llu sectors at %llu (buffer 0x%llx) is out of bounds", write ? "write" : "read",
                  (unsigned long long)count, (unsigned long long)sector, (unsigned long long)phys);
            return QMI_ERR_INTERNAL;
        }
        uint8_t *p = shared + (phys - shared_base);
        ssize_t n = write ? pwrite(image_fd[id], p, bytes, offset) : pread(image_fd[id], p, bytes, offset);
        if (n != (ssize_t)bytes) {
            ALOGE("%s %s: %s", write ? "write" : "read", images[id].partition,
                  n < 0 ? strerror(errno) : "short");
            return QMI_ERR_INTERNAL;
        }
    }
    if (write && fdatasync(image_fd[id]) != 0) {
        ALOGE("sync %s: %s", images[id].partition, strerror(errno));
        return QMI_ERR_INTERNAL;
    }
    return 0;
}

static uint16_t handle_alloc(const uint8_t *tlv, size_t size, struct reply *r)
{
    uint32_t id, want;
    int i;
    if (caller(tlv, size, &id) != 0)
        return QMI_ERR_INVALID_ID;
    if (field32(tlv, size, 0x02, &want) != 0)
        return QMI_ERR_MALFORMED;
    if (want > shared_size) {
        ALOGE("buffer of %u bytes asked, 0x%llx available", want, (unsigned long long)shared_size);
        return QMI_ERR_INTERNAL;
    }
    uint8_t v[8];
    for (i = 0; i < 8; i++)
        v[i] = (shared_base >> (8 * i)) & 0xff;
    put(r, 0x10, v, 8);
    ALOGI("buffer of %u bytes for id %u at 0x%llx", want, id, (unsigned long long)shared_base);
    return 0;
}

int main(void)
{
    if (map_shared() != 0)
        return 1;
    int sock = socket(AF_MSM_IPC, SOCK_DGRAM, 0);
    if (sock < 0) {
        ALOGE("socket: %s", strerror(errno));
        return 1;
    }
    struct sockaddr_msm_ipc name;
    memset(&name, 0, sizeof(name));
    name.family = AF_MSM_IPC;
    name.address.addrtype = MSM_IPC_ADDR_NAME;
    name.address.addr.port_name.service = RMTFS_SERVICE;
    name.address.addr.port_name.instance = (RMTFS_VERSION & 0xff) | (RMTFS_INSTANCE << 8);
    if (bind(sock, (struct sockaddr *)&name, sizeof(name)) != 0) {
        ALOGE("bind service %d: %s", RMTFS_SERVICE, strerror(errno));
        return 1;
    }
    ALOGI("serving the modem's remote file system");

    static uint8_t msg[8192];
    for (;;) {
        struct sockaddr_msm_ipc from;
        socklen_t fromlen = sizeof(from);
        ssize_t n = recvfrom(sock, msg, sizeof(msg), 0, (struct sockaddr *)&from, &fromlen);
        if (n < 0) {
            if (errno == EINTR)
                continue;
            ALOGE("recvfrom: %s", strerror(errno));
            sleep(1);
            continue;
        }
        if (n < 7 || msg[0] != QMI_REQUEST)
            continue;
        uint16_t txn = get16(msg + 1), id = get16(msg + 3), len = get16(msg + 5);
        if ((size_t)n < 7u + len)
            continue;
        const uint8_t *tlv = msg + 7;
        struct reply body = { .len = 0 }, extra = { .len = 0 };
        uint16_t error;
        uint32_t who;
        switch (id) {
        case MSG_OPEN: error = handle_open(tlv, len, &extra); break;
        case MSG_CLOSE: error = caller(tlv, len, &who) == 0 ? 0 : QMI_ERR_INVALID_ID; break;
        case MSG_RW_IOVEC: error = handle_iovec(tlv, len); break;
        case MSG_ALLOC_BUFF: error = handle_alloc(tlv, len, &extra); break;
        case MSG_GET_DEV_ERROR: {
            uint8_t ok = 0;
            error = caller(tlv, len, &who) == 0 ? 0 : QMI_ERR_INVALID_ID;
            if (!error)
                put(&extra, 0x10, &ok, 1);
            break;
        }
        default:
            ALOGE("unknown message 0x%x", id);
            error = QMI_ERR_MALFORMED;
        }
        put_result(&body, error);
        if (!error && extra.len) {
            memcpy(body.buf + body.len, extra.buf, extra.len);
            body.len += extra.len;
        }
        uint8_t out[7 + sizeof(body.buf)];
        out[0] = QMI_RESPONSE;
        out[1] = txn & 0xff;
        out[2] = txn >> 8;
        out[3] = id & 0xff;
        out[4] = id >> 8;
        out[5] = body.len & 0xff;
        out[6] = body.len >> 8;
        memcpy(out + 7, body.buf, body.len);
        if (sendto(sock, out, 7 + body.len, 0, (struct sockaddr *)&from, fromlen) < 0)
            ALOGE("sendto: %s", strerror(errno));
    }
}
