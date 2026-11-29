/*
 * t70-gtk-probe: can GTK 4's GPU renderers work in this session, without a
 * window? For each renderer (gl, vulkan, cairo) it realizes the renderer
 * on the default display, renders a small node tree into a texture and
 * reads one pixel back. It also prints what OpenGL implementation GDK got.
 *
 * SPDX-License-Identifier: MIT
 */
#include <ctype.h>
#include <epoxy/gl.h>
#include <gtk/gtk.h>
#include <signal.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

/* libepoxy abort()s on a GL_VERSION it cannot parse; report it and exit
 * without leaving a core dump behind. */
static void
on_abort(int sig)
{
   static const char msg[] = "ABORTED (SIGABRT)\n";
   fflush(stdout);
   if (write(1, msg, sizeof(msg) - 1) < 0)
      _exit(134);
   _exit(134);
}

static int
try_renderer(const char *name, GskRenderer *r, GdkDisplay *d)
{
   GError *err = NULL;
   if (!gsk_renderer_realize_for_display(r, d, &err)) {
      printf("  %-6s FAIL realize: %s\n", name, err ? err->message : "?");
      g_clear_error(&err);
      g_object_unref(r);
      return 1;
   }
   GdkRGBA red = { 1, 0, 0, 1 };
   graphene_rect_t box = GRAPHENE_RECT_INIT(0, 0, 32, 32);
   GskRenderNode *node = gsk_color_node_new(&red, &box);
   GdkTexture *t = gsk_renderer_render_texture(r, node, &box);
   guchar px[32 * 32 * 4];
   gdk_texture_download(t, px, 32 * 4);
   /* GDK_MEMORY_DEFAULT is B8G8R8A8 premultiplied in memory order. */
   int ok = px[0] == 0 && px[1] == 0 && px[2] == 255 && px[3] == 255;
   printf("  %-6s %s (%s), pixel %02x%02x%02x%02x\n", name, ok ? "OK" : "WRONG PIXEL",
          G_OBJECT_TYPE_NAME(r), px[2], px[1], px[0], px[3]);
   g_object_unref(t);
   gsk_render_node_unref(node);
   gsk_renderer_unrealize(r);
   g_object_unref(r);
   return !ok;
}

int
main(int argc, char **argv)
{
   signal(SIGABRT, on_abort);
   setvbuf(stdout, NULL, _IOLBF, 0);
   gtk_init();
   GdkDisplay *d = gdk_display_get_default();
   if (!d) {
      printf("FAIL: no display\n");
      return 1;
   }
   printf("display: %s\n", G_OBJECT_TYPE_NAME(d));

   GError *err = NULL;
   GdkGLContext *ctx = gdk_display_create_gl_context(d, &err);
   if (ctx && gdk_gl_context_realize(ctx, &err)) {
      gdk_gl_context_make_current(ctx);
      printf("GDK OpenGL: %s / %s / %s\n", (const char *)glGetString(GL_VENDOR),
             (const char *)glGetString(GL_RENDERER), (const char *)glGetString(GL_VERSION));
      /* glibc's ctype table, which libepoxy's GL_VERSION parser uses. */
      printf("isdigit('O')=%d isdigit('p')=%d isdigit('3')=%d\n",
             !!isdigit('O'), !!isdigit('p'), !!isdigit('3'));
      gdk_gl_context_clear_current();
   } else {
      printf("GDK OpenGL: FAIL %s\n", err ? err->message : "?");
      g_clear_error(&err);
   }
   g_clear_object(&ctx);

   const char *only = argc > 1 ? argv[1] : NULL;
   int fails = 0;
   printf("renderers:\n");
   if (!only || !strcmp(only, "gl"))
      fails += try_renderer("gl", gsk_gl_renderer_new(), d);
#ifdef GDK_RENDERING_VULKAN
   if (!only || !strcmp(only, "vulkan"))
      fails += try_renderer("vulkan", gsk_vulkan_renderer_new(), d);
#endif
   if (!only || !strcmp(only, "cairo"))
      fails += try_renderer("cairo", gsk_cairo_renderer_new(), d);
   printf("RESULT: %s\n", fails ? "some renderers failed" : "ok");
   return fails != 0;
}
