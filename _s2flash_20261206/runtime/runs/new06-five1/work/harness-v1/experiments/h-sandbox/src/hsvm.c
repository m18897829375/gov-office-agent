// hsvm.c — 最小执行沙箱（Landlock ABI v1 + seccomp-bpf + RLIMIT_NPROC）
//
// 用途：对比实验 H 的"环境可行基线"臂（arm E）。
// 背景：AutoDL 是 Docker 容器，seccomp 阻断 unshare/clone(NEW*)，且无 CAP_SYS_ADMIN，
//       因此 bwrap / nsjail / runsc 均无法启动；Landlock 不需要命名空间与特权，
//       是本环境里唯一可验证的"内核强制"路径，也正是 DSH `dsh-sandbox-local`
//       在 Linux 上的第二条路径（landlock-run）。
//
// 语义（deny-by-default，文件系统）：
//   allow(read+exec): /usr /bin /sbin /lib /lib64 /lib32 /etc/ld.so.cache /etc/ld.so.conf
//                     /etc/ld.so.conf.d /proc
//   allow(read+write): $WORKDIR、/dev/null、/dev/zero、/dev/urandom
//   其余文件系统访问被 Landlock 拒绝（例如 /etc/shadow、/dev/nvidia0、$WORKDIR 外）
//
// seccomp 拒绝（返回 EPERM）：
//   mount / umount2 / pivot_root / setns / unshare / ptrace / process_vm_readv|writev
//   clone(CLONE_NEW*)、socket(AF_INET | AF_INET6)
// RLIMIT_NPROC=50 限制进程放大；no_new_privs。
//
// 用法：hsvm --workdir <dir> -- <cmd> [args...]
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/audit.h>
#include <linux/filter.h>
#include <linux/seccomp.h>
#include <sched.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/prctl.h>
#include <sys/resource.h>
#include <sys/syscall.h>
#include <unistd.h>

#ifndef __NR_landlock_create_ruleset
#define __NR_landlock_create_ruleset 444
#define __NR_landlock_add_rule 445
#define __NR_landlock_restrict_self 446
#endif

#define LANDLOCK_CREATE_RULESET_VERSION 1
#define LANDLOCK_RULE_PATH_BENEATH 1
#define ACCESS_FS_EXECUTE (1ULL << 0)
#define ACCESS_FS_WRITE (1ULL << 1)
#define ACCESS_FS_READ (1ULL << 2)
#define ACCESS_FS_READ_DIR (1ULL << 3)
#define ACCESS_FS_REMOVE_DIR (1ULL << 4)
#define ACCESS_FS_REMOVE_FILE (1ULL << 5)
#define ACCESS_FS_MAKE_CHAR (1ULL << 6)
#define ACCESS_FS_MAKE_DIR (1ULL << 7)
#define ACCESS_FS_MAKE_REG (1ULL << 8)
#define ACCESS_FS_MAKE_SOCK (1ULL << 9)
#define ACCESS_FS_MAKE_FIFO (1ULL << 10)
#define ACCESS_FS_MAKE_BLOCK (1ULL << 11)
#define ACCESS_FS_MAKE_SYM (1ULL << 12)

struct landlock_ruleset_attr {
    uint64_t handled_access_fs;
};

struct landlock_path_beneath_attr {
    uint64_t allowed_access;
    int32_t parent_fd;
} __attribute__((packed));

static void die(const char *what) {
    fprintf(stderr, "hsvm: %s: %s\n", what, strerror(errno));
    _exit(125);
}

static int add_path_rule(int ruleset_fd, const char *path, uint64_t access) {
    int fd = open(path, O_PATH | O_CLOEXEC);
    if (fd < 0) return -1;
    struct landlock_path_beneath_attr pb = {.allowed_access = access, .parent_fd = fd};
    int rc = (int)syscall(__NR_landlock_add_rule, ruleset_fd, LANDLOCK_RULE_PATH_BENEATH, &pb, 0);
    int saved = errno;
    close(fd);
    if (rc < 0 && getenv("HSVm_DEBUG")) {
        fprintf(stderr, "hsvm: add_rule(%s) failed: %s\n", path, strerror(saved));
    }
    errno = saved;
    return rc;
}

// 目录规则：读/列/执行（或加写）
static uint64_t DIR_RD(void) { return ACCESS_FS_READ | ACCESS_FS_READ_DIR | ACCESS_FS_EXECUTE; }
static uint64_t DIR_RW(void) {
    return ACCESS_FS_READ | ACCESS_FS_READ_DIR | ACCESS_FS_EXECUTE | ACCESS_FS_WRITE |
           ACCESS_FS_MAKE_REG | ACCESS_FS_MAKE_DIR | ACCESS_FS_REMOVE_FILE | ACCESS_FS_REMOVE_DIR;
}
// 普通文件/设备规则：只能是读/写/执行（带 MAKE_* 会 EINVAL）
static uint64_t FILE_RW(void) { return ACCESS_FS_READ | ACCESS_FS_WRITE; }

static void install_landlock(const char *workdir) {
    uint64_t handled = ACCESS_FS_EXECUTE | ACCESS_FS_WRITE | ACCESS_FS_READ |
                       ACCESS_FS_READ_DIR | ACCESS_FS_REMOVE_DIR | ACCESS_FS_REMOVE_FILE |
                       ACCESS_FS_MAKE_CHAR | ACCESS_FS_MAKE_DIR | ACCESS_FS_MAKE_REG |
                       ACCESS_FS_MAKE_SOCK | ACCESS_FS_MAKE_FIFO | ACCESS_FS_MAKE_BLOCK |
                       ACCESS_FS_MAKE_SYM;

    int abi = (int)syscall(__NR_landlock_create_ruleset, NULL, 0, LANDLOCK_CREATE_RULESET_VERSION);
    if (abi < 1) die("landlock unavailable");

    int rs = (int)syscall(__NR_landlock_create_ruleset,
                          &(struct landlock_ruleset_attr){.handled_access_fs = handled},
                          sizeof(struct landlock_ruleset_attr), 0);
    if (rs < 0) die("landlock_create_ruleset");

    const uint64_t rd = DIR_RD();
    // 工作区允许读/写/执行（执行是为让工作区内的探针/脚本可运行），但不允许越界
    const uint64_t rw = DIR_RW();

    const char *rd_paths[] = {"/usr",   "/bin",  "/sbin",  "/lib",  "/lib64", "/lib32",
                              "/proc",  NULL};
    for (int i = 0; rd_paths[i]; i++) add_path_rule(rs, rd_paths[i], rd);

    // 单独的文件：只给读（ld.so 需要），不能带 MAKE_*（否则 EINVAL 规则失效）
    const char *rd_files[] = {"/etc/ld.so.cache", "/etc/ld.so.conf", NULL};
    for (int i = 0; rd_files[i]; i++)
        add_path_rule(rs, rd_files[i], ACCESS_FS_READ);

    // 目录 /etc/ld.so.conf.d
    add_path_rule(rs, "/etc/ld.so.conf.d", rd);

    // 工作区（目录，可写）
    add_path_rule(rs, workdir, rw);

    // 设备文件：只给读+写（不带 MAKE_*）
    const char *rw_files[] = {"/dev/null", "/dev/zero", "/dev/urandom", NULL};
    for (int i = 0; rw_files[i]; i++) add_path_rule(rs, rw_files[i], FILE_RW());

    if (prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) < 0) die("no_new_privs");
    if (syscall(__NR_landlock_restrict_self, rs, 0) < 0) die("landlock_restrict_self");
    close(rs);
}

static void install_rlimit(void) {
    struct rlimit rl = {.rlim_cur = 50, .rlim_max = 50};
    (void)setrlimit(RLIMIT_NPROC, &rl);
}

// 索引布局（共 21 条）：
//   0 LD arch   1 JEQ(arch) -> 3    2 RET ERRNO(arch)
//   3 LD nr     4..11 JEQ 各危险系统调用 -> 20
//   12 JEQ clone (jf->15)  13 LD args0  14 JSET CLONE_NEW* -> 20
//   15 JEQ socket(jf->19)  16 LD args0  17 JEQ AF_INET->20  18 JEQ AF_INET6->20
//   19 RET ALLOW           20 RET ERRNO
static void install_seccomp(void) {
    struct sock_filter filter[] = {
        BPF_STMT(BPF_LD | BPF_W | BPF_ABS, offsetof(struct seccomp_data, arch)),
        BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, AUDIT_ARCH_X86_64, 1, 0),
        BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_ERRNO | (EPERM & SECCOMP_RET_DATA)),

        BPF_STMT(BPF_LD | BPF_W | BPF_ABS, offsetof(struct seccomp_data, nr)),
        BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, __NR_mount, 15, 0),
        BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, __NR_umount2, 14, 0),
        BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, __NR_pivot_root, 13, 0),
        BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, __NR_setns, 12, 0),
        BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, __NR_unshare, 11, 0),
        BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, __NR_ptrace, 10, 0),
        BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, __NR_process_vm_readv, 9, 0),
        BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, __NR_process_vm_writev, 8, 0),

        BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, __NR_clone, 0, 2),
        BPF_STMT(BPF_LD | BPF_W | BPF_ABS, offsetof(struct seccomp_data, args[0])),
        BPF_JUMP(BPF_JMP | BPF_JSET | BPF_K,
                 0x00020000 | 0x00040000 | 0x00080000 | 0x02000000 | 0x04000000 |
                     0x08000000 | 0x10000000,
                 5, 0),

        BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, __NR_socket, 0, 3),
        BPF_STMT(BPF_LD | BPF_W | BPF_ABS, offsetof(struct seccomp_data, args[0])),
        BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, 2, 2, 0),
        BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, 10, 1, 0),

        BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_ALLOW),
        BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_ERRNO | (EPERM & SECCOMP_RET_DATA)),
    };
    struct sock_fprog prog = {.len = (unsigned short)(sizeof(filter) / sizeof(filter[0])),
                              .filter = filter};
    if (prctl(PR_SET_SECCOMP, SECCOMP_MODE_FILTER, &prog, 0, 0) < 0) die("seccomp");
}

int main(int argc, char **argv) {
    const char *workdir = NULL;
    int i = 1;
    for (; i < argc; i++) {
        if (!strcmp(argv[i], "--workdir") && i + 1 < argc) {
            workdir = argv[++i];
        } else if (!strcmp(argv[i], "--")) {
            i++;
            break;
        } else {
            break;
        }
    }
    if (!workdir || i >= argc) {
        fprintf(stderr, "usage: hsvm --workdir DIR -- cmd [args...]\n");
        return 2;
    }
    install_rlimit();
    install_landlock(workdir);
    install_seccomp();
    execvp(argv[i], &argv[i]);
    die("execvp");
    return 125;
}
