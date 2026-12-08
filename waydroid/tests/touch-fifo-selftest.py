#!/usr/bin/env python3
"""Exercise the composer FIFO code against a hardware/waydroid checkout."""

import argparse
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory


PATCH = (Path(__file__).resolve().parents[1] / "patches"
         / "hardware-waydroid-hwcomposer-close-touch-fifo-on-resize.patch")


def function(source, name):
    declaration = re.search(rf"^(?:static )?(?:void|int)\n{name}\(.*?^\}}", source, re.M | re.S)
    if declaration is None:
        raise ValueError(f"Cannot find {name} in composer source")
    return declaration.group()


HEAD = r"""
#include <cassert>
#include <cerrno>
#include <cstdio>
#include <cstring>
#include <fcntl.h>
#include <future>
#include <mutex>
#include <sys/stat.h>
#include <thread>
#include <unistd.h>

#define ALOGE(...) std::fprintf(stderr, __VA_ARGS__)
struct input_event { int value; };
enum { INPUT_TOUCH };
static const char *INPUT_PIPE_NAME[1];
struct display {
    std::mutex input_mutex;
    int input_fd[1] = {-1};
};

static bool block_write;
static std::promise<void> entered;
static std::promise<void> release_write;

static void ensure_input_pipe(int input_type) {
    assert(mkfifo(INPUT_PIPE_NAME[input_type], 0600) == 0);
}

static ssize_t observed_write(int fd, const void *events, size_t size) {
    if (block_write) {
        entered.set_value();
        release_write.get_future().wait();
    }
    return write(fd, events, size);
}
#define write observed_write
"""

TEST = r"""
int main(int argc, char **argv) {
    assert(argc == 2);
    INPUT_PIPE_NAME[INPUT_TOUCH] = argv[1];
    ensure_input_pipe(INPUT_TOUCH);
    struct display state;
    const input_event input{42};

    for (int index = 0; index < 64; index++) {
        const int reader = open(argv[1], O_RDONLY | O_NONBLOCK);
        assert(reader >= 0);
        assert(ensure_pipe(&state, INPUT_TOUCH) == 0);
        const int old_writer = state.input_fd[INPUT_TOUCH];
        write_touch_events(&state, &input, sizeof(input));
        reset_input_pipe(&state, INPUT_TOUCH);
        assert(fcntl(old_writer, F_GETFD) == -1 && errno == EBADF);
        input_event received{};
        assert(read(reader, &received, sizeof(received)) == sizeof(received));
        assert(received.value == input.value);
        close(reader);
    }

    const int reader = open(argv[1], O_RDONLY | O_NONBLOCK);
    assert(reader >= 0);
    block_write = true;
    std::thread producer([&] { write_touch_events(&state, &input, sizeof(input)); });
    entered.get_future().wait();
    assert(!state.input_mutex.try_lock());
    const int old_writer = state.input_fd[INPUT_TOUCH];
    std::thread resizer([&] { reset_input_pipe(&state, INPUT_TOUCH); });
    release_write.set_value();
    producer.join();
    resizer.join();
    assert(fcntl(old_writer, F_GETFD) == -1 && errno == EBADF);
    close(reader);
}
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wayland_hwc_cpp", type=Path)
    args = parser.parse_args()
    source = args.wayland_hwc_cpp.read_text()
    with TemporaryDirectory() as tmp:
        directory = Path(tmp)
        if "write_touch_events(struct display*" not in source:
            target = directory / "hwcomposer/wayland-hwc.cpp"
            target.parent.mkdir()
            target.write_text(source)
            subprocess.run(["git", "apply", PATCH], cwd=directory, check=True)
            source = target.read_text()

        if source.count("write(display->input_fd[INPUT_TOUCH]") != 1:
            raise ValueError("Found a touch write outside of the serialized writer")

        unit = directory / "touch-fifo.cpp"
        functions = ["reset_input_pipe", "ensure_pipe_locked", "ensure_pipe", "write_touch_events"]
        unit.write_text(HEAD + "\n\n".join(function(source, name) for name in functions) + TEST)
        executable = directory / "touch-fifo"
        subprocess.run([os.environ.get("CXX", "c++"), "-std=c++17", "-Wall", "-Wextra", "-Werror",
                        "-pthread", unit, "-o", executable], check=True)
        subprocess.run([executable, directory / "touch-events"], check=True, timeout=10)


if __name__ == "__main__":
    main()
