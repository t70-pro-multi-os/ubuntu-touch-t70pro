# Login shells (adb, ssh) in graphics mode K get the session's Vulkan:
# PanVK only (/usr/libexec/t70pro/kms-vulkan). Nothing in mode H.
if [ -x /usr/libexec/t70pro/kms-vulkan ]; then
    for _t70_vk in $(/usr/libexec/t70pro/kms-vulkan env); do
        export "$_t70_vk"
    done
    unset _t70_vk
fi
