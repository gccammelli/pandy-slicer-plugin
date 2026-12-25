/* For the tests only: runs a program that is linked statically, the phone's engine, so that std::random_device gives
 * PANDY_SEED there too. No library can be loaded into it, and its file stays as it is. Its std::random_device comes down to
 * one getrandom() call for 4 bytes: that returns the seed, and leaves a line with it in PANDY_SEED_TRACE. Everything else
 * runs untouched. A program that ends well without such a call, or with a second one, counts as failed (97). Works for the program itself on a phone and for the emulator that runs it on a PC. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/audit.h>
#include <linux/filter.h>
#include <linux/seccomp.h>
#include <signal.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/prctl.h>
#include <sys/ptrace.h>
#include <sys/syscall.h>
#include <sys/uio.h>
#include <sys/user.h>
#include <sys/wait.h>
#include <elf.h>
#include <unistd.h>
typedef struct user_regs_struct Regs;
#ifdef __x86_64__
#define ARG0(r) (r).rdi
#define RESULT(r) (r).rax
#else
#define ARG0(r) (r).regs[0]
#define RESULT(r) (r).regs[0]
#endif
static void die(const char *what) { perror(what); exit(97); }
static void get(pid_t p, Regs *r) { struct iovec v = {r, sizeof *r}; if (ptrace(PTRACE_GETREGSET, p, NT_PRSTATUS, &v)) die("registers"); }
int main(int argc, char **argv) {
    const char *seed = getenv("PANDY_SEED"), *trace = getenv("PANDY_SEED_TRACE");
    if (!seed || !trace || argc < 2) { fputs("trace_random: PANDY_SEED, PANDY_SEED_TRACE and a program\n", stderr); return 97; }
    unsigned value = (unsigned)strtoul(seed, 0, 10), calls = 0;
    pid_t child = fork();
    if (!child) {
        struct sock_filter f[] = {
            BPF_STMT(BPF_LD | BPF_W | BPF_ABS, offsetof(struct seccomp_data, nr)),
            BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, __NR_getrandom, 0, 3),
            BPF_STMT(BPF_LD | BPF_W | BPF_ABS, offsetof(struct seccomp_data, args[1])),
            BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, 4, 0, 1),
            BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_TRACE),
            BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_ALLOW)};
        struct sock_fprog prog = {sizeof f / sizeof *f, f};
        if (ptrace(PTRACE_TRACEME, 0, 0, 0)) die("traceme");
        raise(SIGSTOP);
        if (prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) || prctl(PR_SET_SECCOMP, SECCOMP_MODE_FILTER, &prog)) die("filter");
        execvp(argv[1], argv + 1); die(argv[1]);
    }
    int st; waitpid(child, &st, 0);
    if (ptrace(PTRACE_SETOPTIONS, child, 0, PTRACE_O_TRACESECCOMP | PTRACE_O_TRACECLONE | PTRACE_O_TRACEFORK | PTRACE_O_TRACEVFORK | PTRACE_O_EXITKILL)) die("options");
    ptrace(PTRACE_CONT, child, 0, 0);
    for (;;) {
        pid_t p = waitpid(-1, &st, __WALL);
        if (p < 0) die("wait");
        if (WIFEXITED(st) || WIFSIGNALED(st)) {
            if (p != child) continue;
            if (WIFEXITED(st) && WEXITSTATUS(st) == 0 && calls != 1) { fprintf(stderr, "trace_random: %u random numbers, not 1\n", calls); return 97; }
            return WIFEXITED(st) ? WEXITSTATUS(st) : 128 + WTERMSIG(st);
        }
        int sig = WSTOPSIG(st), ev = st >> 16;
        if (ev == PTRACE_EVENT_SECCOMP) {
            Regs r; get(p, &r); unsigned long to = ARG0(r);
            /* On to the end of the call. Linux before 4.8 may stop at its beginning once more. */
            for (int stop = 0; stop < 2; ++stop) {
                do if (ptrace(PTRACE_SYSCALL, p, 0, 0) || waitpid(p, &st, __WALL) != p) die("syscall");
                while (WIFSTOPPED(st) && !(WSTOPSIG(st) == SIGTRAP && st >> 16 == 0));
                get(p, &r);
                if (RESULT(r) == 4) break;
            }
            if (RESULT(r) == 4) {
                struct iovec from = {&value, 4}, dest = {(void *)to, 4};
                if (process_vm_writev(p, &from, 1, &dest, 1, 0) != 4) die("write");
                char line[32];
                int n = snprintf(line, sizeof line, "seed %u\n", value), f = open(trace, O_WRONLY | O_CREAT | O_APPEND, 0666);
                if (f < 0 || write(f, line, n) != n) die(trace);
                ++calls;
                close(f);
            }
            sig = 0;
        } else if (ev || sig == SIGSTOP || sig == SIGTRAP) sig = 0;
        ptrace(PTRACE_CONT, p, 0, sig);
    }
}
