/*
 * fptr_demo.c - a small smoke test for icstat.
 *
 * Exercises the indirect-call forms the analyzer distinguishes:
 *   - a function pointer held in a statically initialised ops table
 *   - a function pointer stored into a heap struct field at run time
 *   - a callback passed as a parameter
 *   - a function pointer returned from a function
 *   - a function pointer selected by a runtime condition (PHI/select)
 *
 * Build and run (see ../README.md, Section 3):
 *   clang -g -O1 -flto -c fptr_demo.c -o fptr_demo.bc
 *   ../build/icstat fptr_demo.bc --tag demo --out-dir out
 */
#include <stdio.h>
#include <stdlib.h>

struct ops {
    int  (*open)(const char *path);
    void (*close)(int fd);
};

static int  file_open(const char *p)  { printf("file_open %s\n", p); return 3; }
static void file_close(int fd)        { printf("file_close %d\n", fd); }
static int  sock_open(const char *p)  { printf("sock_open %s\n", p); return 4; }
static void sock_close(int fd)        { printf("sock_close %d\n", fd); }

/* statically initialised table */
static const struct ops file_ops = { file_open, file_close };

/* heap object filled at run time */
static struct ops *make_sock_ops(void) {
    struct ops *o = malloc(sizeof *o);
    if (!o) exit(1);
    o->open  = sock_open;
    o->close = sock_close;
    return o;
}

/* callback parameter */
static void with_fd(const struct ops *o, const char *path, void (*cb)(int)) {
    int fd = o->open(path);
    cb(fd);
    o->close(fd);
}

static void log_fd(int fd)   { printf("fd=%d\n", fd); }
static void check_fd(int fd) { if (fd < 0) abort(); }

/* function pointer returned from a function */
static void (*pick_cb(int verbose))(int) {
    return verbose ? log_fd : check_fd;
}

int main(int argc, char **argv) {
    const struct ops *o = (argc > 2) ? make_sock_ops() : &file_ops;
    with_fd(o, argc > 1 ? argv[1] : "demo", pick_cb(argc > 3));
    return 0;
}
