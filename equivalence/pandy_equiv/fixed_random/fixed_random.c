/* For the tests only: std::random_device gives PANDY_SEED, in any program that loads its C++ library, as the official
 * Bambu Studio and the PC engine do (LD_PRELOAD). Nothing else is replaced. Each use leaves a line with the
 * seed in PANDY_SEED_TRACE; a
 * program that asks for a number without the two set is ended, so a slice can't pass on other numbers. */
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
#include <fcntl.h>
#include <string.h>
static unsigned seed(void) {
    const char *s = getenv("PANDY_SEED"), *t = getenv("PANDY_SEED_TRACE");
    if (!s || !t) { static const char m[] = "fixed_random: no PANDY_SEED or PANDY_SEED_TRACE\n"; (void)!write(2, m, sizeof m - 1); _exit(97); }
    unsigned value = (unsigned)strtoul(s, 0, 10);
    char line[32];
    int n = snprintf(line, sizeof line, "seed %u\n", value), f = open(t, O_WRONLY | O_CREAT | O_APPEND, 0666);
    if (f < 0 || write(f, line, n) != n) _exit(97);
    close(f);
    return value;
}
/* std::random_device::_M_getval() and entropy(): the only two that give anything out */
unsigned _ZNSt13random_device9_M_getvalEv(void *self) { (void)self; return seed(); }
double _ZNKSt13random_device13_M_getentropyEv(const void *self) { (void)self; return 32.0; }
