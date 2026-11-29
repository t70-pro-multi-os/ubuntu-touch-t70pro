/*
 * t70-vk-probe: what the T70 Pro's Vulkan ICD gives Mesa's Zink, and whether
 * its Wayland and X11 swapchains work, without putting anything on screen.
 *
 * - Lists the physical devices, their type and API version, and the device
 *   features and extensions Zink checks for each OpenGL level.
 * - Wayland: a wl_surface that never gets a role (so the compositor never
 *   shows it), a 64x64 swapchain, and a few acquire/clear/present rounds.
 * - X11: the same on a window that is never mapped.
 *
 * SPDX-License-Identifier: MIT
 */
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <wayland-client.h>
#include <xcb/xcb.h>
#define VK_USE_PLATFORM_WAYLAND_KHR
#define VK_USE_PLATFORM_XCB_KHR
#include <vulkan/vulkan.h>

#define CHECK(expr) do { VkResult r_ = (expr); if (r_ != VK_SUCCESS) { \
   printf("  FAIL %s = %d\n", #expr, r_); return r_; } } while (0)

static bool
has_ext(const VkExtensionProperties *e, uint32_t n, const char *name)
{
   for (uint32_t i = 0; i < n; i++)
      if (!strcmp(e[i].extensionName, name))
         return true;
   return false;
}

static const char *
type_name(VkPhysicalDeviceType t)
{
   switch (t) {
   case VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU: return "integrated GPU";
   case VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU: return "discrete GPU";
   case VK_PHYSICAL_DEVICE_TYPE_VIRTUAL_GPU: return "virtual GPU";
   case VK_PHYSICAL_DEVICE_TYPE_CPU: return "CPU";
   default: return "other";
   }
}

static void
report_zink_needs(VkPhysicalDevice pd)
{
   uint32_t n = 0;
   vkEnumerateDeviceExtensionProperties(pd, NULL, &n, NULL);
   VkExtensionProperties *e = calloc(n, sizeof(*e));
   vkEnumerateDeviceExtensionProperties(pd, NULL, &n, e);

   VkPhysicalDeviceRobustness2FeaturesEXT rb2 = {
      .sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_ROBUSTNESS_2_FEATURES_EXT };
   VkPhysicalDeviceVulkan12Features f12 = {
      .sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VULKAN_1_2_FEATURES, .pNext = &rb2 };
   VkPhysicalDeviceFeatures2 f = {
      .sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_FEATURES_2, .pNext = &f12 };
   vkGetPhysicalDeviceFeatures2(pd, &f);

   /* Zink: hard requirements (zink_screen.c) and docs/drivers/zink.rst. */
   printf("  zink hard requirements: nullDescriptor=%d timelineSemaphore=%d\n",
          rb2.nullDescriptor, f12.timelineSemaphore || has_ext(e, n, "VK_KHR_timeline_semaphore"));
   printf("  GL 2.1: logicOp=%d fillModeNonSolid=%d alphaToOne=%d shaderClipDistance=%d "
          "scalarBlockLayout=%d\n", f.features.logicOp, f.features.fillModeNonSolid,
          f.features.alphaToOne, f.features.shaderClipDistance, f12.scalarBlockLayout);
   static const char *gl21[] = {
      "VK_KHR_maintenance1", "VK_KHR_create_renderpass2", "VK_KHR_imageless_framebuffer",
      "VK_EXT_custom_border_color", "VK_EXT_provoking_vertex", "VK_EXT_line_rasterization",
      "VK_KHR_swapchain_mutable_format", "VK_EXT_border_color_swizzle",
      "VK_KHR_descriptor_update_template", "VK_KHR_external_memory",
      "VK_KHR_swapchain", NULL };
   static const char *gl3x[] = {
      "VK_EXT_transform_feedback", "VK_EXT_conditional_rendering",
      "VK_EXT_depth_clip_enable", "VK_EXT_vertex_attribute_divisor",
      "VK_KHR_vertex_attribute_divisor", NULL };
   printf("  GL 2.1 extensions missing:");
   for (const char **x = gl21; *x; x++)
      if (!has_ext(e, n, *x))
         printf(" %s", *x);
   printf("\n  GL 3.0-3.3: independentBlend=%d geometryShader=%d depthClamp=%d dualSrcBlend=%d;"
          " extensions missing:", f.features.independentBlend, f.features.geometryShader,
          f.features.depthClamp, f.features.dualSrcBlend);
   for (const char **x = gl3x; *x; x++)
      if (!has_ext(e, n, *x))
         printf(" %s", *x);
   printf("\n");
   free(e);
}

struct ctx {
   VkInstance inst;
   VkPhysicalDevice pd;
   VkDevice dev;
   VkQueue queue;
   uint32_t qf;
};

static VkResult
swapchain_rounds(struct ctx *c, VkSurfaceKHR surf, const char *what)
{
   VkBool32 ok = VK_FALSE;
   CHECK(vkGetPhysicalDeviceSurfaceSupportKHR(c->pd, c->qf, surf, &ok));
   if (!ok) {
      printf("  FAIL %s: queue family cannot present\n", what);
      return VK_ERROR_FEATURE_NOT_PRESENT;
   }
   VkSurfaceCapabilitiesKHR caps;
   CHECK(vkGetPhysicalDeviceSurfaceCapabilitiesKHR(c->pd, surf, &caps));
   uint32_t nf = 0;
   CHECK(vkGetPhysicalDeviceSurfaceFormatsKHR(c->pd, surf, &nf, NULL));
   VkSurfaceFormatKHR *fmts = calloc(nf, sizeof(*fmts));
   CHECK(vkGetPhysicalDeviceSurfaceFormatsKHR(c->pd, surf, &nf, fmts));
   printf("  %s: %u formats, first %d; images %u..%u\n", what, nf, fmts[0].format,
          caps.minImageCount, caps.maxImageCount);

   /* The surface is never shown, so the compositor never sends frame
    * callbacks or vblank events: FIFO would wait for them forever. */
   uint32_t npm = 0;
   CHECK(vkGetPhysicalDeviceSurfacePresentModesKHR(c->pd, surf, &npm, NULL));
   VkPresentModeKHR *pms = calloc(npm, sizeof(*pms));
   CHECK(vkGetPhysicalDeviceSurfacePresentModesKHR(c->pd, surf, &npm, pms));
   VkPresentModeKHR mode = VK_PRESENT_MODE_FIFO_KHR;
   for (uint32_t i = 0; i < npm; i++)
      if (pms[i] == VK_PRESENT_MODE_IMMEDIATE_KHR ||
          (pms[i] == VK_PRESENT_MODE_MAILBOX_KHR && mode != VK_PRESENT_MODE_IMMEDIATE_KHR))
         mode = pms[i];
   free(pms);
   if (mode == VK_PRESENT_MODE_FIFO_KHR) {
      printf("  SKIP %s presents: only FIFO, which needs a visible surface\n", what);
      return VK_SUCCESS;
   }

   uint32_t count = caps.minImageCount + 1;
   if (caps.maxImageCount && count > caps.maxImageCount)
      count = caps.maxImageCount;
   VkSwapchainCreateInfoKHR sci = {
      .sType = VK_STRUCTURE_TYPE_SWAPCHAIN_CREATE_INFO_KHR,
      .surface = surf,
      .minImageCount = count,
      .imageFormat = fmts[0].format,
      .imageColorSpace = fmts[0].colorSpace,
      .imageExtent = { 64, 64 },
      .imageArrayLayers = 1,
      .imageUsage = VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT | VK_IMAGE_USAGE_TRANSFER_DST_BIT,
      .imageSharingMode = VK_SHARING_MODE_EXCLUSIVE,
      .preTransform = VK_SURFACE_TRANSFORM_IDENTITY_BIT_KHR,
      .compositeAlpha = (caps.supportedCompositeAlpha & VK_COMPOSITE_ALPHA_OPAQUE_BIT_KHR) ?
         VK_COMPOSITE_ALPHA_OPAQUE_BIT_KHR : VK_COMPOSITE_ALPHA_INHERIT_BIT_KHR,
      .presentMode = mode,
      .clipped = VK_TRUE,
   };
   free(fmts);
   VkSwapchainKHR sc;
   CHECK(vkCreateSwapchainKHR(c->dev, &sci, NULL, &sc));
   uint32_t ni = 0;
   CHECK(vkGetSwapchainImagesKHR(c->dev, sc, &ni, NULL));
   VkImage *imgs = calloc(ni, sizeof(*imgs));
   CHECK(vkGetSwapchainImagesKHR(c->dev, sc, &ni, imgs));

   VkCommandPool pool;
   CHECK(vkCreateCommandPool(c->dev, &(VkCommandPoolCreateInfo){
      .sType = VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO,
      .flags = VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT,
      .queueFamilyIndex = c->qf }, NULL, &pool));
   VkCommandBuffer cb;
   CHECK(vkAllocateCommandBuffers(c->dev, &(VkCommandBufferAllocateInfo){
      .sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO, .commandPool = pool,
      .level = VK_COMMAND_BUFFER_LEVEL_PRIMARY, .commandBufferCount = 1 }, &cb));
   VkSemaphore acq, done;
   VkSemaphoreCreateInfo semi = { .sType = VK_STRUCTURE_TYPE_SEMAPHORE_CREATE_INFO };
   CHECK(vkCreateSemaphore(c->dev, &semi, NULL, &acq));
   CHECK(vkCreateSemaphore(c->dev, &semi, NULL, &done));
   VkFence fence;
   CHECK(vkCreateFence(c->dev, &(VkFenceCreateInfo){
      .sType = VK_STRUCTURE_TYPE_FENCE_CREATE_INFO }, NULL, &fence));

   const int rounds = 4;
   for (int i = 0; i < rounds; i++) {
      uint32_t idx;
      CHECK(vkAcquireNextImageKHR(c->dev, sc, 2000000000ull, acq, VK_NULL_HANDLE, &idx));
      CHECK(vkBeginCommandBuffer(cb, &(VkCommandBufferBeginInfo){
         .sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO,
         .flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT }));
      VkImageSubresourceRange range = { VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1 };
      VkImageMemoryBarrier b = {
         .sType = VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER,
         .dstAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT,
         .oldLayout = VK_IMAGE_LAYOUT_UNDEFINED,
         .newLayout = VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,
         .srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
         .dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
         .image = imgs[idx], .subresourceRange = range };
      vkCmdPipelineBarrier(cb, VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT,
                           VK_PIPELINE_STAGE_TRANSFER_BIT, 0, 0, NULL, 0, NULL, 1, &b);
      VkClearColorValue col = { .float32 = { i & 1 ? 1.0f : 0.0f, 0.5f, 0.0f, 1.0f } };
      vkCmdClearColorImage(cb, imgs[idx], VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, &col, 1, &range);
      b.srcAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT;
      b.dstAccessMask = 0;
      b.oldLayout = VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL;
      b.newLayout = VK_IMAGE_LAYOUT_PRESENT_SRC_KHR;
      vkCmdPipelineBarrier(cb, VK_PIPELINE_STAGE_TRANSFER_BIT,
                           VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT, 0, 0, NULL, 0, NULL, 1, &b);
      CHECK(vkEndCommandBuffer(cb));
      VkPipelineStageFlags stage = VK_PIPELINE_STAGE_TRANSFER_BIT;
      CHECK(vkQueueSubmit(c->queue, 1, &(VkSubmitInfo){
         .sType = VK_STRUCTURE_TYPE_SUBMIT_INFO,
         .waitSemaphoreCount = 1, .pWaitSemaphores = &acq, .pWaitDstStageMask = &stage,
         .commandBufferCount = 1, .pCommandBuffers = &cb,
         .signalSemaphoreCount = 1, .pSignalSemaphores = &done }, fence));
      VkResult pr = vkQueuePresentKHR(c->queue, &(VkPresentInfoKHR){
         .sType = VK_STRUCTURE_TYPE_PRESENT_INFO_KHR,
         .waitSemaphoreCount = 1, .pWaitSemaphores = &done,
         .swapchainCount = 1, .pSwapchains = &sc, .pImageIndices = &idx });
      if (pr != VK_SUCCESS && pr != VK_SUBOPTIMAL_KHR) {
         printf("  FAIL vkQueuePresentKHR = %d\n", pr);
         return pr;
      }
      CHECK(vkWaitForFences(c->dev, 1, &fence, VK_TRUE, 2000000000ull));
      CHECK(vkResetFences(c->dev, 1, &fence));
      CHECK(vkResetCommandBuffer(cb, 0));
   }
   vkDeviceWaitIdle(c->dev);
   printf("  OK %s: %u-image swapchain, %d frames presented (%s)\n", what, ni, rounds,
          mode == VK_PRESENT_MODE_IMMEDIATE_KHR ? "immediate" : "mailbox");
   vkDestroyFence(c->dev, fence, NULL);
   vkDestroySemaphore(c->dev, acq, NULL);
   vkDestroySemaphore(c->dev, done, NULL);
   vkDestroyCommandPool(c->dev, pool, NULL);
   vkDestroySwapchainKHR(c->dev, sc, NULL);
   free(imgs);
   return VK_SUCCESS;
}

static void
wl_global(void *data, struct wl_registry *reg, uint32_t name, const char *iface, uint32_t v)
{
   if (!strcmp(iface, wl_compositor_interface.name))
      *(struct wl_compositor **)data = wl_registry_bind(reg, name, &wl_compositor_interface, 1);
}

static void
wl_global_remove(void *data, struct wl_registry *reg, uint32_t name)
{
}

static const struct wl_registry_listener reg_listener = { wl_global, wl_global_remove };

static int
test_wayland(struct ctx *c)
{
   struct wl_display *d = wl_display_connect(NULL);
   if (!d) {
      printf("  SKIP Wayland: no WAYLAND_DISPLAY\n");
      return 0;
   }
   struct wl_compositor *comp = NULL;
   struct wl_registry *reg = wl_display_get_registry(d);
   wl_registry_add_listener(reg, &reg_listener, &comp);
   wl_display_roundtrip(d);
   if (!comp) {
      printf("  FAIL Wayland: no wl_compositor\n");
      return 1;
   }
   /* No xdg_toplevel or any other role: the compositor never maps it. */
   struct wl_surface *ws = wl_compositor_create_surface(comp);
   VkSurfaceKHR surf;
   VkResult r = vkCreateWaylandSurfaceKHR(c->inst, &(VkWaylandSurfaceCreateInfoKHR){
      .sType = VK_STRUCTURE_TYPE_WAYLAND_SURFACE_CREATE_INFO_KHR,
      .display = d, .surface = ws }, NULL, &surf);
   int ret = 1;
   if (r == VK_SUCCESS) {
      ret = swapchain_rounds(c, surf, "Wayland (role-less wl_surface)") != VK_SUCCESS;
      vkDestroySurfaceKHR(c->inst, surf, NULL);
   } else {
      printf("  FAIL vkCreateWaylandSurfaceKHR = %d\n", r);
   }
   wl_surface_destroy(ws);
   wl_compositor_destroy(comp);
   wl_registry_destroy(reg);
   wl_display_disconnect(d);
   return ret;
}

static int
test_xcb(struct ctx *c)
{
   if (!getenv("DISPLAY")) {
      printf("  SKIP X11: no DISPLAY\n");
      return 0;
   }
   xcb_connection_t *conn = xcb_connect(NULL, NULL);
   if (xcb_connection_has_error(conn)) {
      printf("  FAIL X11: cannot connect\n");
      return 1;
   }
   xcb_screen_t *s = xcb_setup_roots_iterator(xcb_get_setup(conn)).data;
   xcb_window_t w = xcb_generate_id(conn);
   /* Never mapped. */
   xcb_create_window(conn, XCB_COPY_FROM_PARENT, w, s->root, 0, 0, 64, 64, 0,
                     XCB_WINDOW_CLASS_INPUT_OUTPUT, s->root_visual, 0, NULL);
   xcb_flush(conn);
   VkSurfaceKHR surf;
   VkResult r = vkCreateXcbSurfaceKHR(c->inst, &(VkXcbSurfaceCreateInfoKHR){
      .sType = VK_STRUCTURE_TYPE_XCB_SURFACE_CREATE_INFO_KHR,
      .connection = conn, .window = w }, NULL, &surf);
   int ret = 1;
   if (r == VK_SUCCESS) {
      ret = swapchain_rounds(c, surf, "X11 (unmapped window)") != VK_SUCCESS;
      vkDestroySurfaceKHR(c->inst, surf, NULL);
   } else {
      printf("  FAIL vkCreateXcbSurfaceKHR = %d\n", r);
   }
   xcb_destroy_window(conn, w);
   xcb_disconnect(conn);
   return ret;
}

int
main(void)
{
   struct ctx c = {0};
   const char *iext[] = { "VK_KHR_surface", "VK_KHR_wayland_surface", "VK_KHR_xcb_surface" };
   VkResult r = vkCreateInstance(&(VkInstanceCreateInfo){
      .sType = VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO,
      .pApplicationInfo = &(VkApplicationInfo){
         .sType = VK_STRUCTURE_TYPE_APPLICATION_INFO, .pApplicationName = "t70-vk-probe",
         .apiVersion = VK_API_VERSION_1_2 },
      .enabledExtensionCount = 3, .ppEnabledExtensionNames = iext }, NULL, &c.inst);
   if (r != VK_SUCCESS) {
      printf("FAIL vkCreateInstance = %d\n", r);
      return 1;
   }
   uint32_t n = 0;
   vkEnumeratePhysicalDevices(c.inst, &n, NULL);
   if (!n) {
      printf("FAIL no Vulkan physical devices\n");
      return 1;
   }
   VkPhysicalDevice *pds = calloc(n, sizeof(*pds));
   vkEnumeratePhysicalDevices(c.inst, &n, pds);
   for (uint32_t i = 0; i < n; i++) {
      VkPhysicalDeviceDriverProperties drv = {
         .sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_DRIVER_PROPERTIES };
      VkPhysicalDeviceProperties2 p = {
         .sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_PROPERTIES_2, .pNext = &drv };
      vkGetPhysicalDeviceProperties2(pds[i], &p);
      printf("device %u: %s (%s), Vulkan %u.%u.%u, driver %s %s\n", i,
             p.properties.deviceName, type_name(p.properties.deviceType),
             VK_API_VERSION_MAJOR(p.properties.apiVersion),
             VK_API_VERSION_MINOR(p.properties.apiVersion),
             VK_API_VERSION_PATCH(p.properties.apiVersion), drv.driverName, drv.driverInfo);
      report_zink_needs(pds[i]);
   }
   c.pd = pds[0];

   uint32_t nq = 0;
   vkGetPhysicalDeviceQueueFamilyProperties(c.pd, &nq, NULL);
   VkQueueFamilyProperties *qp = calloc(nq, sizeof(*qp));
   vkGetPhysicalDeviceQueueFamilyProperties(c.pd, &nq, qp);
   for (c.qf = 0; c.qf < nq && !(qp[c.qf].queueFlags & VK_QUEUE_GRAPHICS_BIT); c.qf++)
      ;
   const char *dext[] = { "VK_KHR_swapchain" };
   r = vkCreateDevice(c.pd, &(VkDeviceCreateInfo){
      .sType = VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO,
      .queueCreateInfoCount = 1,
      .pQueueCreateInfos = &(VkDeviceQueueCreateInfo){
         .sType = VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO, .queueFamilyIndex = c.qf,
         .queueCount = 1, .pQueuePriorities = (float[]){ 1.0f } },
      .enabledExtensionCount = 1, .ppEnabledExtensionNames = dext }, NULL, &c.dev);
   if (r != VK_SUCCESS) {
      printf("FAIL vkCreateDevice = %d\n", r);
      return 1;
   }
   vkGetDeviceQueue(c.dev, c.qf, 0, &c.queue);
   printf("swapchains on device 0:\n");
   int fails = test_wayland(&c) + test_xcb(&c);
   vkDestroyDevice(c.dev, NULL);
   vkDestroyInstance(c.inst, NULL);
   printf("%s\n", fails ? "RESULT: swapchain failures" : "RESULT: ok");
   return fails != 0;
}
