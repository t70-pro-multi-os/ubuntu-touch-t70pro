/* Types keys through zwp_virtual_keyboard_v1 with the standard evdev/pc105/us
 * keymap, so that the client, the compositor and an input method all decode
 * the same key codes. Usage: vkinject TOKENS...
 *   a token of lowercase letters, digits or spaces types them;
 *   {HANGUL} {ALTR} {SHIFTSPACE} {BS} {ENTER} are single keys. */
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <time.h>
#include <sys/mman.h>
#include <wayland-client.h>
#include <xkbcommon/xkbcommon.h>
#include "virtual-keyboard-unstable-v1-client-protocol.h"

static struct wl_seat *seat;
static struct zwp_virtual_keyboard_manager_v1 *manager;

static void global(void *data, struct wl_registry *reg, uint32_t name, const char *iface, uint32_t version)
{
    (void)data; (void)version;
    if (!strcmp(iface, wl_seat_interface.name))
        seat = wl_registry_bind(reg, name, &wl_seat_interface, 1);
    else if (!strcmp(iface, zwp_virtual_keyboard_manager_v1_interface.name))
        manager = wl_registry_bind(reg, name, &zwp_virtual_keyboard_manager_v1_interface, 1);
}
static void global_remove(void *d, struct wl_registry *r, uint32_t n) { (void)d; (void)r; (void)n; }
static const struct wl_registry_listener listener = {global, global_remove};

static uint32_t now_ms(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}

static struct wl_display *display;
static struct zwp_virtual_keyboard_v1 *vk;

static void key(int code, int pressed)
{
    zwp_virtual_keyboard_v1_key(vk, now_ms(), code, pressed ? WL_KEYBOARD_KEY_STATE_PRESSED : WL_KEYBOARD_KEY_STATE_RELEASED);
    wl_display_roundtrip(display);
    usleep(30000);
}
static void tap(int code) { key(code, 1); key(code, 0); }
static void mods(uint32_t depressed)
{
    zwp_virtual_keyboard_v1_modifiers(vk, depressed, 0, 0, 0);
    wl_display_roundtrip(display);
}

static int letter_code(char c)
{
    static const int codes[26] = {30, 48, 46, 32, 18, 33, 34, 35, 23, 36, 37, 38, 50,
                                  49, 24, 25, 16, 19, 31, 20, 22, 47, 17, 45, 21, 44};
    static const int digits[10] = {11, 2, 3, 4, 5, 6, 7, 8, 9, 10};
    if (c >= 'a' && c <= 'z') return codes[c - 'a'];
    if (c >= '0' && c <= '9') return digits[c - '0'];
    if (c == ' ') return 57;
    return -1;
}

int main(int argc, char **argv)
{
    display = wl_display_connect(NULL);
    if (!display) { fprintf(stderr, "no wayland display\n"); return 1; }
    struct wl_registry *reg = wl_display_get_registry(display);
    wl_registry_add_listener(reg, &listener, NULL);
    wl_display_roundtrip(display);
    if (!seat || !manager) { fprintf(stderr, "no seat or virtual keyboard manager\n"); return 1; }
    vk = zwp_virtual_keyboard_manager_v1_create_virtual_keyboard(manager, seat);

    struct xkb_context *ctx = xkb_context_new(XKB_CONTEXT_NO_FLAGS);
    struct xkb_rule_names names = {"evdev", "pc105", "us", "", ""};
    struct xkb_keymap *keymap = xkb_keymap_new_from_names(ctx, &names, XKB_KEYMAP_COMPILE_NO_FLAGS);
    char *str = xkb_keymap_get_as_string(keymap, XKB_KEYMAP_FORMAT_TEXT_V1);
    size_t size = strlen(str) + 1;
    int fd = memfd_create("keymap", MFD_CLOEXEC);
    if (fd < 0 || write(fd, str, size) != (ssize_t)size) { perror("keymap"); return 1; }
    zwp_virtual_keyboard_v1_keymap(vk, WL_KEYBOARD_KEYMAP_FORMAT_XKB_V1, fd, size);
    wl_display_roundtrip(display);
    usleep(200000);

    for (int i = 1; i < argc; i++)
    {
        const char *t = argv[i];
        if (!strcmp(t, "{HANGUL}")) tap(122);
        else if (!strcmp(t, "{ALTR}")) tap(100);
        else if (!strcmp(t, "{BS}")) tap(14);
        else if (!strcmp(t, "{ENTER}")) tap(28);
        else if (!strcmp(t, "{POWER}")) tap(116);
        else if (!strcmp(t, "{VOLUP}")) tap(115);
        else if (!strcmp(t, "{SHIFTSPACE}"))
        {
            key(42, 1); mods(1);
            tap(57);
            key(42, 0); mods(0);
        }
        else
            for (const char *c = t; *c; c++)
            {
                int code = letter_code(*c);
                if (code >= 0) tap(code);
            }
    }
    usleep(300000);
    zwp_virtual_keyboard_v1_destroy(vk);
    wl_display_roundtrip(display);
    wl_display_disconnect(display);
    return 0;
}
