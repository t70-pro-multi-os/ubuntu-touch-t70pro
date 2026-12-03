# Login shells (adb, ssh) in graphics mode K get the session's video
# environment: the V4L2 decoders before gst-hybris
# (/usr/libexec/t70pro/kms-video). Nothing in mode H.
if [ -x /usr/libexec/t70pro/kms-video ]; then
    for _t70_video in $(/usr/libexec/t70pro/kms-video env); do
        export "$_t70_video"
    done
    unset _t70_video
fi
