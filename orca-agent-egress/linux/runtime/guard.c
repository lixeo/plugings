#define _GNU_SOURCE
#include <errno.h>
#include <limits.h>
#include <linux/audit.h>
#include <linux/filter.h>
#include <linux/seccomp.h>
#include <signal.h>
#include <stddef.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/prctl.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <unistd.h>

#if !defined(__x86_64__) || defined(__ILP32__)
#error "The egress runtime requires native Linux x86-64"
#endif

#define LOAD(field) BPF_STMT(BPF_LD | BPF_W | BPF_ABS, offsetof(struct seccomp_data, field))
#define EQ(value, yes, no) BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, value, yes, no)
#define RETURN(action) BPF_STMT(BPF_RET | BPF_K, action)
#define DENY(error) RETURN(SECCOMP_RET_ERRNO | (error))
#define DENY_SYSCALL(name, error) EQ(SYS_##name, 0, 1), DENY(error)

static int restrict_process(void)
{
    struct sock_filter rules[] = {
        LOAD(arch),
        EQ(AUDIT_ARCH_X86_64, 1, 0),
        RETURN(SECCOMP_RET_KILL_PROCESS),
        LOAD(nr),
        BPF_JUMP(BPF_JMP | BPF_JSET | BPF_K, 0x40000000, 0, 1),
        RETURN(SECCOMP_RET_KILL_PROCESS),
        DENY_SYSCALL(io_uring_setup, ENOSYS),
        DENY_SYSCALL(io_uring_register, ENOSYS),
        DENY_SYSCALL(io_uring_enter, ENOSYS),
        DENY_SYSCALL(setns, EPERM),
        DENY_SYSCALL(pidfd_getfd, EPERM),
        DENY_SYSCALL(ptrace, EPERM),
        DENY_SYSCALL(process_vm_writev, EPERM),

        EQ(SYS_socket, 0, 5),
        LOAD(args[0]),
        EQ(AF_INET, 2, 0),
        EQ(AF_INET6, 1, 0),
        DENY(EAFNOSUPPORT),
        RETURN(SECCOMP_RET_ALLOW),

        EQ(SYS_socketpair, 0, 4),
        LOAD(args[0]),
        EQ(AF_UNIX, 1, 0),
        DENY(EAFNOSUPPORT),
        RETURN(SECCOMP_RET_ALLOW),

        EQ(SYS_ioctl, 0, 4),
        LOAD(args[1]),
        EQ(TIOCSTI, 1, 0),
        EQ(TIOCLINUX, 0, 1),
        DENY(EPERM),
        RETURN(SECCOMP_RET_ALLOW),
    };
    struct sock_fprog filter = {
        .len = sizeof(rules) / sizeof(rules[0]),
        .filter = rules,
    };

    for (int fd = 0; fd < 3; fd++) {
        struct stat status;
        if (fstat(fd, &status) < 0 || S_ISSOCK(status.st_mode)) {
            return -1;
        }
    }
    if (syscall(SYS_close_range, 3, UINT_MAX, 0) < 0 ||
        prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) < 0 ||
        prctl(PR_SET_SECCOMP, SECCOMP_MODE_FILTER, &filter) < 0) {
        return -1;
    }
    return 0;
}

int main(int argc, char **argv)
{
    if (argc < 2 || restrict_process() < 0) {
        fputs("Agent egress: could not install process restrictions\n", stderr);
        return 125;
    }
    if (argc == 2 && strcmp(argv[1], "--check") == 0) {
        return socket(AF_UNIX, SOCK_STREAM, 0) == -1 && errno == EAFNOSUPPORT ? 0 : 125;
    }
    if (signal(SIGINT, SIG_DFL) == SIG_ERR) {
        return 125;
    }
    if (strcmp(argv[1], "--argv") == 0) {
        if (argc < 4) {
            return 125;
        }
        execv(argv[2], &argv[3]);
    } else {
        execv(argv[1], &argv[1]);
    }
    fputs("Agent egress: could not execute the isolated command\n", stderr);
    return 126;
}
