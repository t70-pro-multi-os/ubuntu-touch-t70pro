// SPDX-License-Identifier: GPL-2.0
/*
 * /proc/ged as MediaTek's libged and libgralloc_extra use it for the
 * gralloc_extra (GE) per-buffer data. The request numbers, buffer sizes and
 * the region table below are the ones the stock user space sends (read from
 * its binaries, T70 Pro V1.08), not taken from the kernel header, so this
 * checks the module against that ABI; the header is used for the commands
 * the GE-only module only stubs.
 *
 *   ged_ge_test            all checks on /proc/ged
 *
 * Exit status 0 and a last line "GED_GE_TEST ok" when every check passed.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <dirent.h>
#include <unistd.h>
#include <sys/ioctl.h>
#include <sys/wait.h>
#include <linux/dma-heap.h>

#include "ged_bridge_id.h"

/* What libged puts in its ioctl calls (ged_ge_alloc, ged_ge_get, ...). */
#define BLOB_GE_ALLOC        0xc0286764u
#define BLOB_GE_GET          0xc0286765u
#define BLOB_GE_SET          0xc0286766u
#define BLOB_GE_INFO         0xc0286769u
#define BLOB_DMABUF_SET_NAME 0xc028676bu
#define BLOB_HINT_FORCE_MDP  0xc028670eu

/* libgralloc_extra's ge_alloc(): ged_ge_alloc(22, this table). */
static const uint32_t region_sizes[22] = {
	4, 272, 64, 24, 60, 224, 8, 16, 64, 16, 2572,
	4, 60, 4, 96, 1024, 120, 64, 4, 4, 8, 428,
};

static int failures;
static int checks;

#define CHECK(cond, ...) do { \
	checks++; \
	if (!(cond)) { \
		failures++; \
		printf("FAIL %s:%d: ", __func__, __LINE__); \
		printf(__VA_ARGS__); \
		printf(" (errno %d)\n", errno); \
	} \
} while (0)

/* libged's ged_bridge_call(): the package, then ioctl(fd, id, &package). */
static int bridge(int fd, uint32_t id, void *in, int in_size, void *out,
	int out_size)
{
	struct {
		uint32_t id;
		int32_t size;
		void *in;
		int32_t in_size;
		void *out;
		int32_t out_size;
	} package = { id, 40, in, in_size, out, out_size };

	_Static_assert(sizeof(package) == 40, "package");
	errno = 0;
	return ioctl(fd, id, &package);
}

static int ge_alloc(int fd)
{
	uint32_t in[1 + 22];
	int32_t out[2] = { -1, -1 };

	in[0] = 22;
	memcpy(in + 1, region_sizes, sizeof(region_sizes));
	if (bridge(fd, BLOB_GE_ALLOC, in, sizeof(in), out, sizeof(out)))
		return -1;
	return out[0];
}

/* Returns the reply's error, or -1 when the ioctl failed. */
static int ge_get(int fd, int ge_fd, int region, int offset, int count,
	uint32_t *data)
{
	int32_t in[4] = { ge_fd, region, offset, count };
	int out_size = 4 + 4 * count;
	int32_t *out = calloc(1, out_size);
	int ret;

	out[0] = 1;
	ret = bridge(fd, BLOB_GE_GET, in, sizeof(in), out, out_size);
	memcpy(data, out + 1, 4 * count);
	ret = ret ? -1 : out[0];
	free(out);
	return ret;
}

static int ge_set(int fd, int ge_fd, int region, int offset, int count,
	const uint32_t *data)
{
	int in_size = 16 + 4 * count;
	int32_t *in = calloc(1, in_size);
	int32_t out = 1;
	int ret;

	in[0] = ge_fd;
	in[1] = region;
	in[2] = offset;
	in[3] = count;
	memcpy(in + 4, data, 4 * count);
	ret = bridge(fd, BLOB_GE_SET, in, in_size, &out, sizeof(out));
	free(in);
	return ret ? -1 : out;
}

static int ge_info(int fd, int ge_fd, uint64_t *id)
{
	int32_t in = ge_fd;
	struct { uint64_t id; int32_t error; int32_t pad; } out = { 0, -1, 0 };

	_Static_assert(sizeof(out) == 16, "GE_INFO reply");
	if (bridge(fd, BLOB_GE_INFO, &in, sizeof(in), &out, sizeof(out)))
		return -1;
	*id = out.id;
	return out.error;
}

static uint32_t pattern(int region, int i)
{
	return 0x47450000u ^ ((uint32_t)region << 24) ^ (uint32_t)(i * 2654435761u);
}

static void test_numbers(void)
{
	CHECK(GED_BRIDGE_IO_GE_ALLOC == BLOB_GE_ALLOC, "GE_ALLOC number");
	CHECK(GED_BRIDGE_IO_GE_GET == BLOB_GE_GET, "GE_GET number");
	CHECK(GED_BRIDGE_IO_GE_SET == BLOB_GE_SET, "GE_SET number");
	CHECK(GED_BRIDGE_IO_GE_INFO == BLOB_GE_INFO, "GE_INFO number");
	CHECK(GED_BRIDGE_IO_DMABUF_SET_NAME == BLOB_DMABUF_SET_NAME,
		"DMABUF_SET_NAME number");
	CHECK(GED_BRIDGE_IO_HINT_FORCE_MDP == BLOB_HINT_FORCE_MDP,
		"HINT_FORCE_MDP number");
	CHECK(sizeof(struct GED_BRIDGE_IN_DMABUF_SET_NAME) == 52,
		"DMABUF_SET_NAME request is %zu",
		sizeof(struct GED_BRIDGE_IN_DMABUF_SET_NAME));
}

static void test_ge(int fd)
{
	uint32_t buf[2048], back[2048];
	char link[64], path[64];
	uint64_t id1 = 0, id2 = 0;
	int ge, ge2, r, i, n, err;
	ssize_t len;
	pid_t pid;

	ge = ge_alloc(fd);
	CHECK(ge >= 0, "GE_ALLOC gave %d", ge);
	if (ge < 0)
		return;
	snprintf(path, sizeof(path), "/proc/self/fd/%d", ge);
	len = readlink(path, link, sizeof(link) - 1);
	link[len > 0 ? len : 0] = 0;
	CHECK(!strcmp(link, "anon_inode:gralloc_extra"), "the GE file is %s", link);
	CHECK(fcntl(ge, F_GETFD) & FD_CLOEXEC, "the GE file is not close-on-exec");

	ge2 = ge_alloc(fd);
	CHECK(ge2 >= 0 && ge2 != ge, "second GE_ALLOC gave %d", ge2);
	CHECK(ge_info(fd, ge, &id1) == 0, "GE_INFO");
	CHECK(ge_info(fd, ge2, &id2) == 0, "GE_INFO of the second");
	CHECK(id1 != id2, "the two buffers have the same id %llu",
		(unsigned long long)id1);

	for (r = 0; r < 22; r++) {
		n = region_sizes[r] / 4;
		/* never written: zeros */
		memset(back, 0xff, sizeof(back));
		err = ge_get(fd, ge, r, 0, n, back);
		CHECK(err == 0, "region %d: first GE_GET gave %d", r, err);
		for (i = 0; i < n && !back[i]; i++)
			;
		CHECK(i == n, "region %d: not zero before the first write", r);

		for (i = 0; i < n; i++)
			buf[i] = pattern(r, i);
		err = ge_set(fd, ge, r, 0, n, buf);
		CHECK(err == 0, "region %d: GE_SET gave %d", r, err);
		memset(back, 0, sizeof(back));
		err = ge_get(fd, ge, r, 0, n, back);
		CHECK(err == 0 && !memcmp(buf, back, 4 * n),
			"region %d: read back differs (error %d)", r, err);
		/* past the end of the region */
		err = ge_get(fd, ge, r, n, 1, back);
		CHECK(err != 0, "region %d: a read past the end passed", r);
		err = ge_set(fd, ge, r, n, 1, buf);
		CHECK(err != 0, "region %d: a write past the end passed", r);
		/* the other buffer is untouched */
		err = ge_get(fd, ge2, r, 0, n, back);
		for (i = 0; i < n && !back[i]; i++)
			;
		CHECK(err == 0 && i == n, "region %d: leaked into another buffer", r);
	}

	/* part of a region: the last word of the HDR region, the first stays */
	n = region_sizes[10] / 4;
	buf[0] = 0xa5a5a5a5;
	CHECK(ge_set(fd, ge, 10, n - 1, 1, buf) == 0, "partial GE_SET");
	CHECK(ge_get(fd, ge, 10, 0, n, back) == 0 && back[n - 1] == 0xa5a5a5a5 &&
		back[0] == pattern(10, 0) && back[n - 2] == pattern(10, n - 2),
		"partial write");

	/* region 22 does not exist: GED_ERROR_VENDOR_NOT_SUPPORT in the reply */
	err = ge_get(fd, ge, 22, 0, 1, back);
	CHECK(err == 9, "region 22: GE_GET gave %d", err);
	/* not a GE file */
	CHECK(ge_get(fd, fd, 0, 0, 1, back) != 0, "GE_GET on /proc/ged passed");
	CHECK(ge_get(fd, 1000, 0, 0, 1, back) != 0, "GE_GET on a closed fd passed");

	/* another process with the file (as the mapper gets it over binder) */
	pid = fork();
	if (pid == 0) {
		int fd2 = open("/proc/ged", O_RDONLY);
		int bad = 0;

		for (r = 0; r < 22 && !bad; r++) {
			n = region_sizes[r] / 4;
			if (r == 10)
				continue;
			if (ge_get(fd2, ge, r, 0, n, back))
				bad = 1;
			for (i = 0; i < n && !bad; i++)
				bad = back[i] != pattern(r, i);
		}
		buf[0] = 0x600dcafe;
		if (ge_set(fd2, ge, 0, 0, 1, buf))
			bad = 1;
		_exit(bad);
	}
	i = -1;
	waitpid(pid, &i, 0);
	CHECK(WIFEXITED(i) && WEXITSTATUS(i) == 0, "the child read other data");
	CHECK(ge_get(fd, ge, 0, 0, 1, back) == 0 && back[0] == 0x600dcafe,
		"the child's write is not seen");

	/* a duplicate is the same buffer; it lives until the last one closes */
	i = dup(ge);
	close(ge);
	CHECK(ge_get(fd, i, 3, 0, 6, back) == 0 && back[5] == pattern(3, 5),
		"the duplicate lost the data");
	CHECK(ge_info(fd, i, &id2) == 0 && id2 == id1, "the duplicate's id");
	close(i);
	close(ge2);

	for (i = 0; i < 20000; i++) {
		ge = ge_alloc(fd);
		if (ge < 0)
			break;
		buf[0] = i;
		if (ge_set(fd, ge, 10, 0, 643, buf) || ge_set(fd, ge, 15, 0, 256, buf))
			break;
		close(ge);
	}
	CHECK(i == 20000, "allocate, write, close: stopped at %d", i);
}

static void test_dmabuf_name(int fd)
{
	struct dma_heap_allocation_data alloc = {
		.len = 4096, .fd_flags = O_RDWR | O_CLOEXEC,
	};
	struct GED_BRIDGE_IN_DMABUF_SET_NAME in;
	int32_t out = 1;
	char path[300], line[256], heap[256] = "";
	struct dirent *e;
	FILE *f;
	DIR *d;
	int hfd, found = 0;

	d = opendir("/dev/dma_heap");
	while (d && (e = readdir(d))) {
		if (e->d_name[0] == '.')
			continue;
		printf("  heap %s\n", e->d_name);
		if (!heap[0] || !strcmp(e->d_name, "system"))
			snprintf(heap, sizeof(heap), "%s", e->d_name);
	}
	if (d)
		closedir(d);
	CHECK(heap[0], "no dma-buf heap");
	if (!heap[0])
		return;
	snprintf(path, sizeof(path), "/dev/dma_heap/%s", heap);
	hfd = open(path, O_RDONLY | O_CLOEXEC);
	CHECK(hfd >= 0 && !ioctl(hfd, DMA_HEAP_IOCTL_ALLOC, &alloc),
		"no buffer from %s", path);
	if (hfd < 0 || !alloc.fd)
		return;

	memset(&in, 0, sizeof(in));
	in.share_fd = alloc.fd;
	snprintf(in.name, sizeof(in.name), "G:ged_ge_test");
	CHECK(bridge(fd, BLOB_DMABUF_SET_NAME, &in, 52, &out, 4) == 0 && out == 0,
		"DMABUF_SET_NAME: reply %d", out);
	snprintf(path, sizeof(path), "/proc/self/fdinfo/%d", alloc.fd);
	f = fopen(path, "r");
	while (f && fgets(line, sizeof(line), f)) {
		if (!strncmp(line, "name:", 5)) {
			printf("  %s: %s", heap, line);
			found = strstr(line, "G:ged_ge_test") != NULL;
		}
	}
	if (f)
		fclose(f);
	CHECK(found, "the dma-buf's name is not the one set");

	out = 1;
	in.share_fd = fd;
	CHECK(bridge(fd, BLOB_DMABUF_SET_NAME, &in, 52, &out, 4) == 0 && out != 0,
		"DMABUF_SET_NAME on a file that is no dma-buf: reply %d", out);
	close(alloc.fd);
	close(hfd);
}

static void test_force_mdp(int fd)
{
	int32_t in[2] = { fd, 1 };
	int32_t out[2] = { 1, -1 };

	CHECK(bridge(fd, BLOB_HINT_FORCE_MDP, in, 8, out, 8) == 0 && out[0] == 0,
		"set 1");
	in[1] = -1;
	out[0] = 1;
	CHECK(bridge(fd, BLOB_HINT_FORCE_MDP, in, 8, out, 8) == 0 && out[0] == 0 &&
		out[1] == 1, "read: %d", out[1]);
	in[1] = 0;
	CHECK(bridge(fd, BLOB_HINT_FORCE_MDP, in, 8, out, 8) == 0, "set 0");
	in[1] = -1;
	CHECK(bridge(fd, BLOB_HINT_FORCE_MDP, in, 8, out, 8) == 0 && out[1] == 0,
		"read: %d", out[1]);
}

#define STUB(cmd, type, in, out) \
	bridge(fd, GED_BRIDGE_IO_##cmd, &(in), sizeof(struct GED_BRIDGE_IN_##type), \
		&(out), sizeof(struct GED_BRIDGE_OUT_##type))

/* The GPU engine's commands: accepted, nothing done, nothing to report. */
static void test_stubs(int fd)
{
	union {
		struct GED_BRIDGE_IN_LOGBUFGET get;
		struct GED_BRIDGE_IN_LOGBUFWRITE write;
		struct GED_BRIDGE_IN_LOGBUFRESET reset;
		struct GED_BRIDGE_IN_BOOSTGPUFREQ boost;
		struct GED_BRIDGE_IN_MONITOR3DFENCE fence;
		struct GED_BRIDGE_IN_QUERY_INFO info;
		struct GED_BRIDGE_IN_NOTIFY_VSYNC vsync;
		struct GED_BRIDGE_IN_DVFS_PROBE probe;
		struct GED_BRIDGE_IN_DVFS_UM_RETURN um;
		struct GED_BRIDGE_IN_EVENT_NOTIFY event;
		struct GED_BRIDGE_IN_GPU_HINT_TO_CPU hint;
		struct GED_BRIDGE_IN_QUERY_DVFS_FREQ_PRED pred;
		struct GED_BRIDGE_IN_QUERY_GPU_DVFS_INFO dvfs;
		struct GED_BRIDGE_IN_HINT_FRAME_INFO frame;
		struct GED_BRIDGE_IN_GPU_TIMESTAMP ts;
		struct GED_BRIDGE_IN_GPU_TUNER_STATUS tuner;
		struct GED_BRIDGE_IN_CREATE_TIMELINE timeline;
	} in;
	struct GED_BRIDGE_OUT_LOGBUFGET get = { -1, 77 };
	struct GED_BRIDGE_OUT_LOGBUFWRITE write = { -1 };
	struct GED_BRIDGE_OUT_LOGBUFRESET reset = { -1 };
	struct GED_BRIDGE_OUT_BOOSTGPUFREQ boost = { -1 };
	struct GED_BRIDGE_OUT_MONITOR3DFENCE fence = { -1 };
	struct GED_BRIDGE_OUT_QUERY_INFO info = { 77 };
	struct GED_BRIDGE_OUT_NOTIFY_VSYNC vsync;
	struct GED_BRIDGE_OUT_DVFS_PROBE probe = { -1 };
	struct GED_BRIDGE_OUT_DVFS_UM_RETURN um = { -1 };
	struct GED_BRIDGE_OUT_EVENT_NOTIFY event = { -1 };
	struct GED_BRIDGE_OUT_GPU_HINT_TO_CPU hint = { -1, 77, 77 };
	struct GED_BRIDGE_OUT_QUERY_DVFS_FREQ_PRED pred = { -1, 7, 7, 7 };
	struct GED_BRIDGE_OUT_QUERY_GPU_DVFS_INFO dvfs = { -1, 7, 7, 7, 7, 7, 7, 7 };
	struct GED_BRIDGE_OUT_HINT_FRAME_INFO frame = { -1, 7, 7, 7 };
	struct GED_BRIDGE_OUT_GPU_TIMESTAMP ts = { -1, 77 };
	struct GED_BRIDGE_OUT_GPU_TUNER_STATUS tuner = { 77 };
	struct GED_BRIDGE_OUT_CREATE_TIMELINE timeline = { 77 };

	memset(&in, 0, sizeof(in));
	memset(&vsync, 0xff, sizeof(vsync));
	snprintf(in.get.acName, sizeof(in.get.acName), "HWC");

	CHECK(STUB(LOG_BUF_GET, LOGBUFGET, in, get) == 0 &&
		get.eError == GED_ERROR_FAIL && get.hLogBuf == 0,
		"LOG_BUF_GET %d %u", get.eError, get.hLogBuf);
	CHECK(STUB(LOG_BUF_WRITE, LOGBUFWRITE, in, write) == 0 &&
		write.eError == GED_OK, "LOG_BUF_WRITE %d", write.eError);
	CHECK(STUB(LOG_BUF_RESET, LOGBUFRESET, in, reset) == 0 &&
		reset.eError == GED_OK, "LOG_BUF_RESET %d", reset.eError);
	CHECK(STUB(BOOST_GPU_FREQ, BOOSTGPUFREQ, in, boost) == 0 &&
		boost.eError == GED_ERROR_FAIL, "BOOST_GPU_FREQ %d", boost.eError);
	CHECK(STUB(MONITOR_3D_FENCE, MONITOR3DFENCE, in, fence) == 0 &&
		fence.eError == GED_OK, "MONITOR_3D_FENCE %d", fence.eError);
	CHECK(STUB(QUERY_INFO, QUERY_INFO, in, info) == 0 && info.retrieve == 0,
		"QUERY_INFO %llu", (unsigned long long)info.retrieve);
	CHECK(STUB(NOTIFY_VSYNC, NOTIFY_VSYNC, in, vsync) == 0 &&
		vsync.eError == GED_ERROR_INTENTIONAL_BLOCK &&
		vsync.sQueryData.ui32GPULoading == 0,
		"NOTIFY_VSYNC %d", vsync.eError);
	CHECK(STUB(DVFS_PROBE, DVFS_PROBE, in, probe) == 0 &&
		probe.eError == GED_OK, "DVFS_PROBE %d", probe.eError);
	CHECK(STUB(DVFS_UM_RETURN, DVFS_UM_RETURN, in, um) == 0 &&
		um.eError == GED_ERROR_INTENTIONAL_BLOCK, "DVFS_UM_RETURN %d",
		um.eError);
	CHECK(STUB(EVENT_NOTIFY, EVENT_NOTIFY, in, event) == 0 &&
		event.eError == GED_OK, "EVENT_NOTIFY %d", event.eError);
	CHECK(STUB(GPU_HINT_TO_CPU, GPU_HINT_TO_CPU, in, hint) == 0 &&
		hint.eError == GED_OK && hint.boost_flag == 0 &&
		hint.boost_value == -1, "GPU_HINT_TO_CPU %d %d %d", hint.eError,
		hint.boost_flag, hint.boost_value);
	CHECK(STUB(QUERY_DVFS_FREQ_PRED, QUERY_DVFS_FREQ_PRED, in, pred) == 0 &&
		pred.eError == GED_OK && pred.gpu_freq_cur == 0 &&
		pred.gpu_freq_max == 0, "QUERY_DVFS_FREQ_PRED %d", pred.eError);
	CHECK(STUB(QUERY_GPU_DVFS_INFO, QUERY_GPU_DVFS_INFO, in, dvfs) == 0 &&
		dvfs.eError == GED_OK && dvfs.target_fps == 0,
		"QUERY_GPU_DVFS_INFO %d", dvfs.eError);
	CHECK(STUB(HINT_FRAME_INFO, HINT_FRAME_INFO, in, frame) == 0 &&
		frame.eError == GED_OK && frame.mainHead_fps_v == 0,
		"HINT_FRAME_INFO %d", frame.eError);
	CHECK(STUB(GPU_TIMESTAMP, GPU_TIMESTAMP, in, ts) == 0 &&
		ts.eError == GED_OK && ts.is_ged_kpi_enabled == 0,
		"GPU_TIMESTAMP %d %d", ts.eError, ts.is_ged_kpi_enabled);
	CHECK(STUB(GPU_TUNER_STATUS, GPU_TUNER_STATUS, in, tuner) == 0 &&
		tuner.feature == 0, "GPU_TUNER_STATUS %d", tuner.feature);
	CHECK(STUB(CREATE_TIMELINE, CREATE_TIMELINE, in, timeline) == 0 &&
		timeline.timeline_fd == -1, "CREATE_TIMELINE %d",
		timeline.timeline_fd);
}

/* What ged.ko refuses, refused the same way. */
static void test_refused(int fd)
{
	uint32_t in[1 + 22] = { 22 };
	int32_t out[2] = { -1, -1 };
	char big[9000];
	struct {
		uint32_t id;
		int32_t size;
		void *in;
		int32_t in_size;
		void *out;
		int32_t out_size;
	} package = { BLOB_GE_INFO, 40, in, 4, out, 16 };

	memcpy(in + 1, region_sizes, sizeof(region_sizes));
	memset(big, 0, sizeof(big));

	/* numbers ged.ko does not take: WAIT_HW_VSYNC, TARGET_FPS, 255 */
	CHECK(bridge(fd, GED_IOWR(10), in, 8, out, 8) == -1 && errno == EINVAL,
		"command 10");
	CHECK(bridge(fd, GED_IOWR(104), in, 8, out, 8) == -1 && errno == EINVAL,
		"command 104");
	CHECK(bridge(fd, GED_IOWR(255), in, 8, out, 8) == -1 && errno == EINVAL,
		"command 255");
	/* the right number with another direction or size */
	CHECK(bridge(fd, _IOR(GED_MAGIC, 100, struct GED_BRIDGE_PACKAGE), in,
		sizeof(in), out, 8) == -1 && errno == EINVAL, "GE_ALLOC as _IOR");
	CHECK(bridge(fd, _IOWR(GED_MAGIC, 100, struct GED_BRIDGE_PACKAGE_32), in,
		sizeof(in), out, 8) == -1 && errno == EINVAL,
		"GE_ALLOC with the 32-bit package size");
	/* the package names another command than the ioctl */
	errno = 0;
	CHECK(ioctl(fd, BLOB_GE_ALLOC, &package) == -1 && errno == EINVAL,
		"mismatched package");
	/* too short */
	CHECK(bridge(fd, BLOB_GE_ALLOC, in, sizeof(in) - 4, out, 8) == -1 &&
		errno == EFAULT, "GE_ALLOC with 21 sizes");
	CHECK(bridge(fd, BLOB_GE_ALLOC, in, sizeof(in), out, 4) == -1 &&
		errno == EFAULT, "GE_ALLOC with a short reply");
	CHECK(bridge(fd, BLOB_GE_INFO, in, 0, out, 16) == -1 && errno == EFAULT,
		"GE_INFO with no request");
	CHECK(bridge(fd, BLOB_GE_INFO, in, -4, out, 16) == -1 && errno == EFAULT,
		"GE_INFO with a negative size");
	/* longer than any command's */
	CHECK(bridge(fd, BLOB_GE_INFO, big, sizeof(big), out, 16) == -1 &&
		errno == EFAULT, "GE_INFO with 9000 bytes");
	/* a region size ged_ge.c refuses: no file */
	in[1 + 5] = 8196;
	out[0] = -1;
	CHECK(bridge(fd, BLOB_GE_ALLOC, in, sizeof(in), out, 8) == 0 &&
		out[0] == -1, "GE_ALLOC with a region of 8196 bytes gave %d", out[0]);
	/* bad pointers */
	CHECK(bridge(fd, BLOB_GE_INFO, (void *)8, 4, out, 16) == -1 &&
		errno == EFAULT, "request at 0x8");
	errno = 0;
	CHECK(ioctl(fd, BLOB_GE_INFO, (void *)8) == -1 && errno == EFAULT,
		"package at 0x8");
}

int main(void)
{
	char c;
	int fd = open("/proc/ged", O_RDONLY);

	setvbuf(stdout, NULL, _IOLBF, 0);
	CHECK(fd >= 0, "open /proc/ged");
	if (fd < 0)
		return 1;
	CHECK(read(fd, &c, 1) == 0, "reading /proc/ged is not empty");

	test_numbers();
	printf("GED_GE_TEST gralloc_extra\n");
	test_ge(fd);
	printf("GED_GE_TEST dma-buf name\n");
	test_dmabuf_name(fd);
	printf("GED_GE_TEST force MDP flag\n");
	test_force_mdp(fd);
	printf("GED_GE_TEST other commands\n");
	test_stubs(fd);
	printf("GED_GE_TEST refused requests\n");
	test_refused(fd);
	close(fd);

	printf("GED_GE_TEST %d checks, %d failed\n", checks, failures);
	if (failures)
		return 1;
	printf("GED_GE_TEST ok\n");
	return 0;
}
