/* PyAV の wheel に入っている動画用の x264・x265（GPL）の代わりに入れる、何もしないライブラリ。
   このアプリは音声しか扱わないので使わないが、libavcodec が起動時に名前を探すため、名前だけ用意する。
   動画を書き出そうとすると、エンコーダーを開けずに失敗する。packaging/build_app.sh と
   packaging/windows/build_installer.ps1 が作る。 */
#include <stddef.h>

#define NOTHING(name) void *name(void) { return NULL; }

#ifdef X264
const char x264_levels[256] = {0}; /* 表の終わり（level_idc が 0）だけ */
NOTHING(x264_encoder_open_165)
NOTHING(x264_encoder_close)
NOTHING(x264_encoder_delayed_frames)
NOTHING(x264_encoder_encode)
NOTHING(x264_encoder_headers)
NOTHING(x264_encoder_maximum_delayed_frames)
NOTHING(x264_encoder_reconfig)
NOTHING(x264_param_apply_fastfirstpass)
NOTHING(x264_param_apply_profile)
NOTHING(x264_param_cleanup)
NOTHING(x264_param_default)
NOTHING(x264_param_default_preset)
NOTHING(x264_param_parse)
NOTHING(x264_picture_init)
#endif

#ifdef X265
NOTHING(x265_api_get_217)
#endif
