/**
 * @file audio_screen.h
 * @brief Экран «Аудио»: осциллограмма с микрофона INMP441 (как в Winamp).
 *
 * Экран живёт на общем активном экране LVGL и перерисовывается своим
 * таймером: раз в AUD_PERIOD_MS забирает свежие отсчёты из циклического
 * DMA-буфера микрофона и обновляет ломаную.
 */
#ifndef AUDIO_SCREEN_H
#define AUDIO_SCREEN_H

#ifdef __cplusplus
extern "C" {
#endif

void ui_show_audio(void);

#ifdef __cplusplus
}
#endif

#endif /* AUDIO_SCREEN_H */
