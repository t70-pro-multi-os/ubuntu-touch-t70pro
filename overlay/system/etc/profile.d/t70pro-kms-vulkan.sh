# Match the desktop graphics preferences in login shells as well.
if [ -x /usr/libexec/t70pro/kms-vulkan ]; then
    for _t70_vk in $(/usr/libexec/t70pro/kms-vulkan defaults); do
        export "$_t70_vk"
    done
    unset _t70_vk
fi
