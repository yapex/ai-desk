#define _POSIX_C_SOURCE 200809L

#include <errno.h>
#include <signal.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>

extern char **environ;

static volatile sig_atomic_t g_child_pid = -1;

static void forward_signal(int sig) {
    pid_t pid = (pid_t)g_child_pid;
    if (pid > 0) {
        kill(pid, sig);
    }
}

int main(int argc, char *argv[]) {
    const char *target = getenv("AI_DESK_BIN");
    if (!target || !target[0]) {
        target = getenv("WIKI_DESK_BIN");
    }
    if (!target || !target[0]) {
        static char primary[1024];
        static char legacy[1024];
        const char *home = getenv("HOME");
        if (home && home[0]) {
            snprintf(primary, sizeof(primary), "%s/workspace/ai-desk/.venv/bin/ai-desk", home);
            snprintf(legacy, sizeof(legacy), "%s/workspace/wiki-desk/.venv/bin/ai-desk", home);
            if (access(primary, X_OK) == 0) {
                target = primary;
            } else {
                target = legacy;
            }
        } else {
            target = "ai-desk";
        }
    }

    char **spawn_argv = calloc((size_t)argc + 1, sizeof(char *));
    if (!spawn_argv) {
        perror("AIDeskServer: calloc");
        return 1;
    }
    spawn_argv[0] = (char *)target;
    for (int i = 1; i < argc; i++) {
        spawn_argv[i] = argv[i];
    }
    spawn_argv[argc] = NULL;

    struct sigaction sa;
    memset(&sa, 0, sizeof(sa));
    sa.sa_handler = forward_signal;
    sigemptyset(&sa.sa_mask);
    sigaction(SIGTERM, &sa, NULL);
    sigaction(SIGINT, &sa, NULL);
    sigaction(SIGHUP, &sa, NULL);

    sigset_t block_set, old_set;
    sigemptyset(&block_set);
    sigaddset(&block_set, SIGTERM);
    sigaddset(&block_set, SIGINT);
    sigaddset(&block_set, SIGHUP);
    sigprocmask(SIG_BLOCK, &block_set, &old_set);

    posix_spawnattr_t attr;
    int attr_rc = posix_spawnattr_init(&attr);
    if (attr_rc != 0) {
        sigprocmask(SIG_SETMASK, &old_set, NULL);
        fprintf(stderr, "AIDeskServer: posix_spawnattr_init failed: %s\n", strerror(attr_rc));
        free(spawn_argv);
        return 1;
    }
    posix_spawnattr_setflags(&attr, POSIX_SPAWN_SETSIGMASK | POSIX_SPAWN_SETSIGDEF);
    posix_spawnattr_setsigmask(&attr, &old_set);
    posix_spawnattr_setsigdefault(&attr, &block_set);

    pid_t pid = -1;
    int rc = posix_spawn(&pid, target, NULL, &attr, spawn_argv, environ);
    posix_spawnattr_destroy(&attr);
    if (rc != 0) {
        sigprocmask(SIG_SETMASK, &old_set, NULL);
        fprintf(stderr, "AIDeskServer: posix_spawn(%s) failed: %s\n", target, strerror(rc));
        free(spawn_argv);
        return 127;
    }
    g_child_pid = (sig_atomic_t)pid;
    sigprocmask(SIG_SETMASK, &old_set, NULL);

    int status = 0;
    pid_t waited = -1;
    do {
        waited = waitpid(pid, &status, 0);
    } while (waited == -1 && errno == EINTR);

    int wait_err = errno;
    free(spawn_argv);

    if (waited == -1) {
        fprintf(stderr, "AIDeskServer: waitpid failed: %s\n", strerror(wait_err));
        return 1;
    }
    if (WIFEXITED(status)) {
        return WEXITSTATUS(status);
    }
    if (WIFSIGNALED(status)) {
        return 128 + WTERMSIG(status);
    }
    return 1;
}
