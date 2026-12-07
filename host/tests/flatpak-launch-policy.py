#!/usr/bin/env python3
"""Compile and exercise the launch-policy functions from patched Flatpak 1.16.6."""
import argparse
from pathlib import Path
import shlex
import subprocess
from tempfile import TemporaryDirectory


STUBS = r'''
#include <glib.h>
#include <glib/gstdio.h>
#include <json-glib/json-glib.h>

#define FLATPAK_CONTEXT_DEVICE_DRI (1 << 0)
#define FLATPAK_CONTEXT_DEVICE_ALL (1 << 1)
#define FLATPAK_METADATA_GROUP_EXTENSION_OF "ExtensionOf"
#define FLATPAK_METADATA_KEY_REF "ref"

typedef struct {
  char **envp;
} FlatpakBwrap;

typedef struct {
  unsigned devices, devices_valid;
  GHashTable *env_vars;
} FlatpakContext;

typedef struct {
  const char *id, *installed_id, *commit, *directory, *add_ld_path;
  const char *subdir_suffix, *files_path, *ref;
  gboolean is_unmaintained;
} FlatpakExtension;

static const char *
flatpak_decomposed_get_branch (const char *ref)
{
  return ref;
}

static const char **
flatpak_get_gl_drivers (void)
{
  static const char *drivers[] = { "default", "host", NULL };
  return drivers;
}

static const char *flatpak_get_gtk_theme (void) { return "arc"; }
static gboolean flatpak_get_have_intel_gpu (void) { return FALSE; }
static gboolean flatpak_get_have_kernel_module (const char *name)
{
  return g_str_equal (name, "panfrost");
}
'''

FIXTURE = r'''
static void
write_file (const char *path, const char *contents)
{
  g_autofree char *directory = g_path_get_dirname (path);
  g_assert_cmpint (g_mkdir_with_parents (directory, 0700), ==, 0);
  g_assert_true (g_file_set_contents (path, contents, -1, NULL));
}

int
main (int argc, char **argv)
{
  g_autoptr(GHashTable) overrides = g_hash_table_new (g_str_hash, g_str_equal);
  g_auto(GStrv) bare = g_new0 (char *, 1);
  g_auto(GStrv) unset_opt_in = g_environ_setenv (g_strdupv (bare), T70_PANVK_OPT_IN, "0", TRUE);
  g_auto(GStrv) inherited_opt_in = g_environ_setenv (g_strdupv (bare), T70_PANVK_OPT_IN, "1", TRUE);
  FlatpakContext app = { .devices = FLATPAK_CONTEXT_DEVICE_DRI, .env_vars = overrides };
  FlatpakBwrap run = { bare };
  FlatpakExtension mesa = {
    .id = "org.freedesktop.Platform.GL", .installed_id = T70_GL_EXTENSION,
    .commit = "installed", .directory = T70_GL_DIR, .add_ld_path = "lib",
    .files_path = "extension/files", .ref = "26.08",
  };
  FlatpakExtension other = { .id = "org.freedesktop.Platform.Locale" };
  g_autoptr(GList) extensions = g_list_append (NULL, &mesa);
  /* The harness simulates sysfs relationships inside a private directory. */
  g_assert_cmpint (argc, ==, 1);
  g_assert_nonnull (argv);
  g_unsetenv ("FLATPAK_GL_DRIVERS");
  g_assert_false (t70_gl_allowed (&run, &app, "aarch64"));
  write_file ("host/mode", "hwc\n");
  write_file ("host/drm/renderD128/device/driver-target", "");
  write_file ("host/dev/renderD128", "");
  g_assert_cmpint (symlink ("../mali", "host/drm/renderD128/device/driver"), ==, 0);
  g_assert_false (t70_has_panfrost_render_node ("host/drm", "host/dev"));
  g_assert_cmpint (g_unlink ("host/drm/renderD128/device/driver"), ==, 0);
  g_assert_cmpint (symlink ("../panfrost", "host/drm/renderD128/device/driver"), ==, 0);
  g_assert_false (t70_gl_allowed (&run, &app, "aarch64"));
  write_file ("host/mode", "kms\n");
  g_assert_true (t70_gl_allowed (&run, &app, "aarch64"));
  g_assert_false (t70_gl_allowed (&run, &app, "x86_64"));
  app.devices = 0;
  g_assert_false (t70_gl_allowed (&run, &app, "aarch64"));
  app.devices = FLATPAK_CONTEXT_DEVICE_ALL;
  g_assert_true (t70_gl_allowed (&run, &app, "aarch64"));
  app.devices_valid = FLATPAK_CONTEXT_DEVICE_DRI;
  g_assert_false (t70_gl_allowed (&run, &app, "aarch64"));
  app.devices_valid = 0;
  g_hash_table_insert (overrides, "VK_DRIVER_FILES", "/app/explicit.json");
  g_assert_false (t70_gl_allowed (&run, &app, "aarch64"));
  g_hash_table_replace (overrides, "VK_DRIVER_FILES", NULL);
  g_assert_false (t70_gl_allowed (&run, &app, "aarch64"));
  g_hash_table_remove_all (overrides);
  g_setenv ("FLATPAK_GL_DRIVERS", "", TRUE);
  g_assert_false (t70_gl_allowed (&run, &app, "aarch64"));
  g_unsetenv ("FLATPAK_GL_DRIVERS");
  run.envp = unset_opt_in;
  g_assert_false (t70_gl_allowed (&run, &app, "aarch64"));
  run.envp = inherited_opt_in;
  g_assert_true (t70_gl_allowed (&run, &app, "aarch64"));
  g_assert_cmpint (g_unlink ("host/dev/renderD128"), ==, 0);
  g_assert_false (t70_gl_allowed (&run, &app, "aarch64"));

  g_assert_false (t70_gl_extension_usable (NULL));
  g_assert_false (t70_gl_extension_usable (extensions));
  write_file ("extension/metadata",
              "[ExtensionOf]\nref=runtime/org.freedesktop.Platform/aarch64/25.08\n");
  write_file ("extension/files/lib/libvulkan_panfrost.so", "");
  write_file ("extension/files/lib/libEGL_mesa.so.0", "");
  write_file ("extension/files/lib/libGLX_mesa.so.0", "");
  write_file ("extension/files/lib/libgbm.so.1", "");
  write_file ("extension/files/lib/dri/panfrost_dri.so", "");
  write_file ("extension/files/lib/gbm/dri_gbm.so", "");
  write_file ("extension/files/" T70_VULKAN_ICD,
              "{\"ICD\":{\"library_path\":\"/usr/" T70_GL_DIR "/lib/libvulkan_panfrost.so\"}}");
  write_file ("extension/files/" T70_EGL_VENDOR,
              "{\"ICD\":{\"library_path\":\"/usr/" T70_GL_DIR "/lib/libEGL_mesa.so.0\"}}");
  g_assert_false (t70_gl_extension_usable (extensions));
  write_file ("extension/metadata",
              "[ExtensionOf]\nref=runtime/org.freedesktop.Platform/aarch64/26.08\n");
  g_assert_true (t70_gl_extension_usable (extensions));
  extensions = g_list_append (extensions, &other);
  g_assert_true (t70_gl_extension_usable (extensions));
  mesa.is_unmaintained = TRUE;
  g_assert_false (t70_gl_extension_usable (extensions));
  mesa.is_unmaintained = FALSE;
  other = mesa;
  g_assert_false (t70_gl_extension_usable (extensions));
  other.id = "org.freedesktop.Platform.Locale";
  write_file ("extension/files/" T70_EGL_VENDOR, "{\"ICD\":{\"library_path\":\"libEGL_mesa.so.0\"}}");
  g_assert_false (t70_gl_extension_usable (extensions));
  write_file ("extension/files/" T70_EGL_VENDOR, "{\"ICD\":{\"library_path\":7}}");
  g_assert_false (t70_gl_extension_usable (extensions));

  g_assert_true (flatpak_extension_matches_reason_with_gl_driver (
    T70_GL_EXTENSION, "active-gl-driver", TRUE, "t70"));
  g_assert_false (flatpak_extension_matches_reason_with_gl_driver (
    T70_GL_EXTENSION, "active-gl-driver", TRUE, NULL));
  g_assert_true (flatpak_extension_matches_reason_with_gl_driver (
    "org.freedesktop.Platform.GL.default", "active-gl-driver", TRUE, NULL));
  g_assert_false (flatpak_extension_matches_reason_with_gl_driver (
    "org.freedesktop.Platform.GL.default", "active-gl-driver", TRUE, "t70"));
  g_assert_true (flatpak_extension_matches_reason_with_gl_driver (
    "org.example.Theme.arc", "active-gl-driver;active-gtk-theme", FALSE, "t70"));
  g_assert_true (flatpak_extension_matches_reason_with_gl_driver (
    "org.example.Test.driver", "have-kernel-module-panfrost;active-gl-driver", FALSE, "t70"));

  g_print ("PASS Flatpak T70 launch policy, permissions, explicit overrides, runtime ABI, and artifact fallback\n");
  return 0;
}
'''


def get_test_source(tree):
    run = (tree / 'common' / 'flatpak-run.c').read_text()
    utils = (tree / 'common' / 'flatpak-utils.c').read_text()
    policy = run[run.index('#define T70_GL_EXTENSION'):
                 run.index('static gboolean\nflatpak_run_add_extension_args_with_context')]
    for actual, simulated in [('/run/t70pro/gfx-mode', 'host/mode'),
                              ('/sys/class/drm', 'host/drm'),
                              ('/dev/dri', 'host/dev')]:
        literal = f'"{actual}"'
        if policy.count(literal) != 1:
            raise ValueError(f'Unexpected launch policy path: {actual}')
        policy = policy.replace(literal, f'"{simulated}"')

    gl_matcher = utils[utils.index('gboolean\nflatpak_extension_matches_reason_with_gl_driver'):
                       utils.index('gboolean\nflatpak_extension_matches_reason (')]
    return '#include <unistd.h>\n' + STUBS + policy + gl_matcher + FIXTURE


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('flatpak_source', type=Path)
    parser.add_argument('--emit-c', type=Path, help='emit the same fixture for an isolated ARM64 build')
    args = parser.parse_args()
    source = get_test_source(args.flatpak_source)
    if args.emit_c:
        args.emit_c.write_text(source)
        return

    flags = shlex.split(subprocess.check_output(
        ['pkg-config', '--cflags', '--libs', 'glib-2.0', 'gio-2.0', 'json-glib-1.0'],
        text=True))
    with TemporaryDirectory(prefix='t70-flatpak-policy-') as scratch:
        directory = Path(scratch)
        (directory / 'fixture.c').write_text(source)
        subprocess.run(['cc', '-Wall', '-Wextra', '-Werror', 'fixture.c', '-o', 'fixture',
                        *flags], cwd=directory, check=True)
        subprocess.run(['./fixture'], cwd=directory, check=True)


if __name__ == '__main__':
    main()
