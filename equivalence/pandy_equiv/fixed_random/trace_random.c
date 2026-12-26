/* For the tests only: runs a program that is linked statically, the phone's engine, so that std::random_device gives
 * PANDY_SEED there too. No library can be loaded into it, and its file stays as it is. Its std::random_device comes down to
 * one getrandom() call for 4 bytes: that one gets the seed, and leaves a line with it in PANDY_SEED_TRACE. Everything else
 * runs untouched. A program that ends well without such a call, or with a second one, counts as failed (97). Works for the
 * program itself on a phone and for the emulator that runs it on a PC.
 *
 * The call is never made. A seccomp filter stops the program before it, once, and only for getrandom() of 4 bytes. This
 * program then writes the 4 bytes, turns the call into none (number -1) and sets its result to 4; Linux skips such a call
 * and leaves the result alone (seccomp(2), SECCOMP_RET_TRACE). So nothing can interrupt the call or make it return less.
 *
 * Nor is there an end of the call to look for, which differs by kernel: after the filter's stop, Linux before 4.8 (the test
 * phone has 3.18) stops at the call's beginning once more and then at its end, later ones only at its end, and arm64 keeps
 * the first argument and the result in the same register. The filter's own stop comes before the call on all of them. The
 * bytes and the registers are read back, and anything unexpected ends the run as failed. */
#define _GNU_SOURCE
#include <elf.h>
#include <fcntl.h>
#include <linux/filter.h>
#include <linux/seccomp.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/prctl.h>
#include <sys/ptrace.h>
#include <sys/syscall.h>
#include <sys/uio.h>
#include <sys/user.h>
#include <sys/wait.h>
#include <unistd.h>
#ifndef NT_ARM_SYSTEM_CALL
#define NT_ARM_SYSTEM_CALL 0x404
#endif
typedef struct user_regs_struct Regs;

static void die(const char *what) { perror(what); exit(97); }

static void registers(int request, pid_t p, int which, void *at, size_t size) {
    struct iovec v = {at, size};
    if (ptrace(request, p, which, &v) || v.iov_len != size) die("registers");
}

/* Answers the call [p] is stopped before. */
static void answer(pid_t p, unsigned value) {
    Regs r, now;
    registers(PTRACE_GETREGSET, p, NT_PRSTATUS, &r, sizeof r);
#ifdef __x86_64__
    unsigned long to = r.rdi;
    r.orig_rax = -1;
    r.rax = 4;
#else
    unsigned long to = r.regs[0];
    int none = -1;
    r.regs[0] = 4;
    registers(PTRACE_SETREGSET, p, NT_ARM_SYSTEM_CALL, &none, sizeof none);
#endif
    registers(PTRACE_SETREGSET, p, NT_PRSTATUS, &r, sizeof r);
    unsigned back = ~value;
    struct iovec from = {&value, 4}, into = {&back, 4}, there = {(void *)to, 4};
    if (process_vm_writev(p, &from, 1, &there, 1, 0) != 4 || process_vm_readv(p, &into, 1, &there, 1, 0) != 4 || back != value) die("the seed");
    registers(PTRACE_GETREGSET, p, NT_PRSTATUS, &now, sizeof now);
    if (memcmp(&r, &now, sizeof r)) die("the result");
}

int main(int argc, char **argv) {
    const char *seed = getenv("PANDY_SEED"), *trace = getenv("PANDY_SEED_TRACE");
    if (!seed || !trace || argc < 2) { fputs("trace_random: PANDY_SEED, PANDY_SEED_TRACE and a program\n", stderr); return 97; }
    unsigned value = (unsigned)strtoul(seed, 0, 10), calls = 0;
    int ready[2];
    if (pipe(ready)) die("pipe");
    pid_t child = fork();
    if (child < 0) die("fork");
    if (!child) {
        struct sock_filter f[] = {
            BPF_STMT(BPF_LD | BPF_W | BPF_ABS, offsetof(struct seccomp_data, nr)),
            BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, __NR_getrandom, 0, 3),
            BPF_STMT(BPF_LD | BPF_W | BPF_ABS, offsetof(struct seccomp_data, args[1])),
            BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, 4, 0, 1),
            BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_TRACE),
            BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_ALLOW)};
        struct sock_fprog prog = {sizeof f / sizeof *f, f};
        char go;
        close(ready[1]);
        if (read(ready[0], &go, 1) != 1) _exit(97);
        close(ready[0]);
        if (prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) || prctl(PR_SET_SECCOMP, SECCOMP_MODE_FILTER, &prog)) { perror("filter"); _exit(97); }
        execvp(argv[1], argv + 1);
        perror(argv[1]);
        _exit(97);
    }
    /* SEIZE, not TRACEME: the only stops are then the filter's, new threads' and signals, which can be told apart. If this
     * program dies, the other one does too. */
    if (ptrace(PTRACE_SEIZE, child, 0, PTRACE_O_TRACESECCOMP | PTRACE_O_TRACECLONE | PTRACE_O_TRACEFORK | PTRACE_O_TRACEVFORK | PTRACE_O_EXITKILL)) die("seize");
    close(ready[0]);
    if (write(ready[1], "g", 1) != 1) die("start");
    close(ready[1]);
    for (;;) {
        int st;
        pid_t p = waitpid(-1, &st, __WALL);
        if (p < 0) die("wait");
        if (WIFSIGNALED(st) && p == child) return 128 + WTERMSIG(st);
        if (WIFEXITED(st) && p == child) {
            if (WEXITSTATUS(st) == 0 && calls != 1) { fprintf(stderr, "trace_random: %u random numbers, not 1\n", calls); return 97; }
            return WEXITSTATUS(st);
        }
        if (!WIFSTOPPED(st)) continue;
        int event = st >> 16;
        if (event == PTRACE_EVENT_SECCOMP) {
            answer(p, value);
            char line[32];
            int n = snprintf(line, sizeof line, "seed %u\n", value), f = open(trace, O_WRONLY | O_CREAT | O_APPEND, 0666);
            if (f < 0 || write(f, line, n) != n || close(f)) die(trace);
            ++calls;
        }
        /* A stop without an event is a signal on its way to the program: it gets it. */
        ptrace(PTRACE_CONT, p, 0, event ? 0 : WSTOPSIG(st));
    }
}
