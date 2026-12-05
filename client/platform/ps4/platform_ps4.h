#ifndef COMPANION_PLATFORM_PS4_H
#define COMPANION_PLATFORM_PS4_H

#define COMPANION_DIR "/data/cloud_companion"
#define COMPANION_TMP_DIR COMPANION_DIR "/tmp"

void platform_ps4_start_restore_clock(void);
int platform_ps4_prepare_dirs(void);
int platform_ps4_http_context(void);
void platform_ps4_http_shutdown(void);


#endif
