/**
 * @file ui_demo.h
 * @brief Автономное демо: плата сама проходит сценарий (без ПК и UART).
 */

#ifndef UI_DEMO_H
#define UI_DEMO_H

#ifdef __cplusplus
extern "C" {
#endif

void ui_demo_start(void);
void ui_demo_stop(void);
int  ui_demo_active(void);
int  ui_demo_busy(void);   /* 1 — демо само переключает экран */

#ifdef __cplusplus
}
#endif

#endif /* UI_DEMO_H */
