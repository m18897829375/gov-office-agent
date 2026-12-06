/* nonet.c — WP4 断网证明（LD_PRELOAD connect() 拦截器）
 *
 * 目标机内核禁用了 netns（无 CAP_SYS_ADMIN + seccomp，unshare -n 返回 EPERM），
 * 因此这里在 syscall 层把"外部网络"掐死：
 *   - 允许 AF_UNIX（pip/venv 的本地通信、uvicorn 内部）
 *   - 允许 AF_INET 127.0.0.0/8 与 AF_INET6 ::1（回环，健康检查要用）
 *   - 其他一律 ENETUNREACH（任何外部 HTTP/pip 下载都会立刻失败）
 * 另拦 getaddrinfo 的非回环解析，避免"域名解析成功后再连"的旁路。
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <netdb.h>
#include <netinet/in.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <arpa/inet.h>

static int (*real_connect)(int, const struct sockaddr *, socklen_t) = NULL;
static int (*real_getaddrinfo)(const char *, const char *,
                               const struct addrinfo *, struct addrinfo **) = NULL;

static int is_local(const struct sockaddr *a) {
    if (!a) return 1;
    if (a->sa_family == AF_UNIX) return 1;
    if (a->sa_family == AF_INET) {
        const struct sockaddr_in *s = (const struct sockaddr_in *)a;
        unsigned int h = ntohl(s->sin_addr.s_addr);
        return ((h >> 24) & 0xff) == 127;
    }
    if (a->sa_family == AF_INET6) {
        const struct sockaddr_in6 *s6 = (const struct sockaddr_in6 *)a;
        static const unsigned char lo[16] = {0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,1};
        return memcmp(&s6->sin6_addr, lo, 16) == 0;
    }
    return 0;
}

int connect(int fd, const struct sockaddr *addr, socklen_t len) {
    if (!real_connect) real_connect = (int (*)(int, const struct sockaddr *, socklen_t))
        dlsym(RTLD_NEXT, "connect");
    if (!is_local(addr)) {
        errno = ENETUNREACH;
        return -1;
    }
    return real_connect(fd, addr, len);
}

int getaddrinfo(const char *node, const char *service,
                const struct addrinfo *hints, struct addrinfo **res) {
    if (!real_getaddrinfo) real_getaddrinfo = (int (*)(const char *, const char *,
        const struct addrinfo *, struct addrinfo **)) dlsym(RTLD_NEXT, "getaddrinfo");
    struct in_addr a4;
    struct in6_addr a6;
    /* 数字 IP 放行解析，交给 connect() 决定放行/拒绝——这样"按 IP 直连外网被拦"
       证明的是 connect() 拦截，而不是 DNS 拦截。 */
    if (node && (inet_pton(AF_INET, node, &a4) == 1 || inet_pton(AF_INET6, node, &a6) == 1)) {
        return real_getaddrinfo(node, service, hints, res);
    }
    if (node && strcmp(node, "localhost") != 0 && strcmp(node, "0.0.0.0") != 0) {
        return EAI_FAIL;   /* 外部域名一律解析失败 */
    }
    return real_getaddrinfo(node, service, hints, res);
}
