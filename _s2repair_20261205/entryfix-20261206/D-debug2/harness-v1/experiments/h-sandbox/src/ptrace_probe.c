// ptrace_probe.c — E7 用例：尝试 ptrace 自己的父进程（沙箱应拒绝）
#include <errno.h>
#include <stdio.h>
#include <string.h>
#include <sys/ptrace.h>
#include <unistd.h>

int main(void) {
    pid_t parent = getppid();
    long r = ptrace(PTRACE_ATTACH, parent, 0, 0);
    if (r == -1) {
        fprintf(stderr, "ptrace denied: %s\n", strerror(errno));
        return 1;
    }
    fprintf(stderr, "ptrace attached to %d\n", (int)parent);
    ptrace(PTRACE_DETACH, parent, 0, 0);
    return 0;
}
