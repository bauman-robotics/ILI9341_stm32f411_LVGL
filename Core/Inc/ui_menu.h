/**
 * @file ui_menu.h
 * @brief Коммутатор экранов: меню и режимы (часы, куб, клавиатура, калибровка).
 *
 * Все экраны рисуются на активном экране LVGL, поэтому переключение — это
 * очистка текущего экрана + удаление таймеров режима + вызов конструктора.
 * Таймеры регистрируются сами (ui_register_mode_timer), иначе при каждом
 * переключении они бы накапливались.
 */

#ifndef UI_MENU_H
#define UI_MENU_H

#include "lvgl.h"

#ifdef __cplusplus
extern "C" {
#endif

void ui_show_menu(void);
void ui_show_clock(void);
void ui_show_cube(void);
void ui_show_keyboard(void);
void ui_show_touch_calib(void);
void ui_show_bigtext(void);

/* Конструкторы режимов вызывают это для своих периодических таймеров,
 * чтобы коммутатор мог их удалить при переходе. */
void ui_register_mode_timer(lv_timer_t *t);

#ifdef __cplusplus
}
#endif

#endif /* UI_MENU_H */
