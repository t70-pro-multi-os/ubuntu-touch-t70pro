// apexd's detached sysfs mount, as Waydroid's system/apex 0001 makes it ("old") and as the fix
// makes it ("new"), used by several threads at once the way apexd's APEX activation threads use
// it. Each round runs in a fresh network namespace whose first sysfs mount is read-only, which
// is how LXC's "sys:ro" leaves a container: the sysfs superblock itself is read-only until
// somebody reconfigures it.
//
//   g++ -O2 -pthread -o sysfs_race_test waydroid/tests/apexd-sysfs-race-test.cpp
//   sudo ./sysfs_race_test old|new <rounds> <threads> <gap-us> [walk]
//
// gap-us is the time between a thread's attempts (apexd sets a loop device up in between).
// "walk" adds a thread that reads through /sys/devices meanwhile, as ueventd's cold boot does.
// Prints the rounds in which a thread got EROFS for an O_RDWR open through the mount, and the
// rounds in which one got it on all three attempts (apexd then gives the APEX up).
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/mount.h>
#include <pthread.h>
#include <sched.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mount.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/wait.h>
#include <unistd.h>

#include <atomic>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

static const char* kAttr = "devices/virtual/net/lo/tx_queue_len";

// --- old: Waydroid's 0001, statement for statement (PLOG(FATAL) is abort) ---
static int sysfs_mntfd = -1;

static void OpenSysfsMount() {
    int fsfd;

    if ((fsfd = syscall(__NR_fsopen, "sysfs", FSOPEN_CLOEXEC)) == -1) abort();

    syscall(__NR_fsconfig, fsfd, FSCONFIG_CMD_CREATE, NULL, NULL, 0);

    if ((sysfs_mntfd = syscall(__NR_fsmount, fsfd, FSMOUNT_CLOEXEC, 0)) == -1) abort();

    // Remount sysfs in read-write mode
    if (close(fsfd), (fsfd = syscall(__NR_fspick, sysfs_mntfd, "", FSPICK_EMPTY_PATH)) == -1) abort();

    syscall(__NR_fsconfig, fsfd, FSCONFIG_SET_FLAG, "rw", NULL, 0);
    syscall(__NR_fsconfig, fsfd, FSCONFIG_CMD_RECONFIGURE, NULL, NULL, 0);
    close(fsfd);
}

static int OldMount() {
    if (sysfs_mntfd == -1) OpenSysfsMount();
    return sysfs_mntfd;
}

// --- new: the fix ---
static int SysfsMount() {
    static std::once_flag once;
    static int mntfd = -1;
    std::call_once(once, []() {
        int fsfd = static_cast<int>(syscall(__NR_fsopen, "sysfs", FSOPEN_CLOEXEC));
        if (fsfd == -1) abort();
        if (syscall(__NR_fsconfig, fsfd, FSCONFIG_CMD_CREATE, nullptr, nullptr, 0) == -1) abort();
        int mnt = static_cast<int>(syscall(__NR_fsmount, fsfd, FSMOUNT_CLOEXEC, 0));
        if (mnt == -1) abort();
        close(fsfd);
        int pick = static_cast<int>(
                syscall(__NR_fspick, mnt, "", FSPICK_EMPTY_PATH | FSPICK_CLOEXEC));
        if (pick == -1) abort();
        if (syscall(__NR_fsconfig, pick, FSCONFIG_SET_FLAG, "rw", nullptr, 0) == -1 ||
            syscall(__NR_fsconfig, pick, FSCONFIG_CMD_RECONFIGURE, nullptr, nullptr, 0) == -1) {
            perror("switch sysfs to read-write");
        }
        close(pick);
        mntfd = mnt;
    });
    return mntfd;
}

static void Walk(int dfd, std::atomic<bool>& stop, int depth) {
    DIR* d = fdopendir(dfd);
    if (!d) {
        close(dfd);
        return;
    }
    char buf[256];
    int fd = openat(dfd, "uevent", O_RDONLY | O_CLOEXEC);
    if (fd >= 0) {
        if (read(fd, buf, sizeof(buf)) < 0) {
        }
        close(fd);
    }
    while (dirent* de = readdir(d)) {
        if (stop.load()) break;
        if (de->d_type != DT_DIR || de->d_name[0] == '.' || depth > 12) continue;
        int sub = openat(dfd, de->d_name, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
        if (sub >= 0) Walk(sub, stop, depth + 1);
    }
    closedir(d);
}

// One round, in the child: 0 no EROFS, 1 some thread got EROFS, 3 some thread got it on all
// three attempts, 2 the set-up is not as assumed.
static int Round(bool use_new, int threads, int gap_us, bool walk, const char* ro_sys) {
    if (unshare(CLONE_NEWNET | CLONE_NEWNS) == -1) {
        perror("unshare");
        return 2;
    }
    mount(nullptr, "/", nullptr, MS_REC | MS_PRIVATE, nullptr);
    // The first sysfs mount of this network namespace, read-only: LXC's sys:ro.
    if (mount("sysfs", ro_sys, "sysfs", MS_RDONLY, nullptr) == -1) {
        perror("mount sysfs ro");
        return 2;
    }
    pthread_barrier_t barrier;
    pthread_barrier_init(&barrier, nullptr, threads);
    std::atomic<int> erofs{0}, erofs3{0}, other{0};
    std::atomic<bool> stop{false};
    std::thread walker;
    if (walk) {
        walker = std::thread([&] {
            while (!stop.load()) {
                int dfd = open((std::string(ro_sys) + "/devices").c_str(),
                               O_RDONLY | O_DIRECTORY | O_CLOEXEC);
                if (dfd < 0) break;
                Walk(dfd, stop, 0);
            }
        });
        usleep(2000);
    }
    std::vector<std::thread> pool;
    for (int i = 0; i < threads; i++) {
        pool.emplace_back([&] {
            pthread_barrier_wait(&barrier);
            // apexd: ConfigureScheduler (a failure is only a warning), then ConfigureReadAhead
            // (a failure ends the attempt); three attempts per APEX.
            for (int attempt = 0; attempt < 3; attempt++) {
                int mnt = use_new ? SysfsMount() : OldMount();
                int fd = openat(mnt, kAttr, O_RDWR | O_CLOEXEC);
                if (fd >= 0) {
                    close(fd);
                    return;
                }
                if (errno == EROFS) {
                    erofs++;
                    if (attempt == 2) erofs3++;
                } else {
                    other++;
                    return;
                }
                if (gap_us) usleep(gap_us);
            }
        });
    }
    for (auto& t : pool) t.join();
    stop = true;
    if (walker.joinable()) walker.join();
    if (other.load()) return 2;
    return erofs3.load() ? 3 : erofs.load() ? 1 : 0;
}

int main(int argc, char** argv) {
    if (argc < 5) {
        fprintf(stderr, "usage: %s old|new <rounds> <threads> <gap-us> [walk]\n", argv[0]);
        return 2;
    }
    bool use_new = !strcmp(argv[1], "new");
    int rounds = atoi(argv[2]), threads = atoi(argv[3]), gap_us = atoi(argv[4]);
    bool walk = argc > 5 && !strcmp(argv[5], "walk");
    char ro_sys[] = "/tmp/sysfs-race-XXXXXX";
    if (!mkdtemp(ro_sys)) {
        perror("mkdtemp");
        return 2;
    }

    // The assumption, checked once: after a read-only first mount, a second (detached) mount
    // of the same superblock that nobody reconfigured refuses O_RDWR with EROFS.
    pid_t pid = fork();
    if (pid == 0) {
        if (unshare(CLONE_NEWNET | CLONE_NEWNS) == -1) _exit(2);
        mount(nullptr, "/", nullptr, MS_REC | MS_PRIVATE, nullptr);
        if (mount("sysfs", ro_sys, "sysfs", MS_RDONLY, nullptr) == -1) _exit(2);
        int fsfd = syscall(__NR_fsopen, "sysfs", FSOPEN_CLOEXEC);
        syscall(__NR_fsconfig, fsfd, FSCONFIG_CMD_CREATE, NULL, NULL, 0);
        int mnt = syscall(__NR_fsmount, fsfd, FSMOUNT_CLOEXEC, 0);
        if (mnt == -1) _exit(2);
        int fd = openat(mnt, kAttr, O_RDWR | O_CLOEXEC);
        int e = errno;
        int rd = openat(mnt, kAttr, O_RDONLY | O_CLOEXEC);
        _exit(fd == -1 && e == EROFS && rd >= 0 ? 0 : 3);
    }
    int st = 0;
    waitpid(pid, &st, 0);
    printf("assumption (detached mount of a read-only sysfs superblock gives EROFS): %s\n",
           WIFEXITED(st) && WEXITSTATUS(st) == 0 ? "holds" : "DOES NOT HOLD");
    if (!WIFEXITED(st) || WEXITSTATUS(st) != 0) return 2;

    int any = 0, fatal = 0, broken = 0;
    for (int r = 0; r < rounds; r++) {
        pid = fork();
        if (pid == 0) _exit(Round(use_new, threads, gap_us, walk, ro_sys));
        waitpid(pid, &st, 0);
        int rc = WIFEXITED(st) ? WEXITSTATUS(st) : 2;
        if (rc == 1 || rc == 3) any++;
        if (rc == 3) fatal++;
        if (rc == 2) broken++;
    }
    rmdir(ro_sys);
    printf("%s, %d threads, %d us between attempts%s: EROFS in %d of %d rounds, on all three "
           "attempts of a thread in %d%s\n",
           use_new ? "new" : "old", threads, gap_us, walk ? ", walker" : "", any, rounds, fatal,
           broken ? " (some rounds could not run)" : "");
    return broken ? 2 : (any ? 1 : 0);
}
