/**
 * @file ui_menu.c
 * @brief Меню выбора режима + коммутация экранов.
 */

#include "ui_menu.h"
#include "lvgl.h"
#include "config.h"
#include "usart.h"

#include "lvgl_port.h"          /* create_clock_screen, create_hello_world_screen */
#include "anim_test_screen.h"   /* create_anim_cube_screen */
#include "keyboard_screen.h"    /* create_keyboard_screen */
#include "touch_calib.h"        /* create_touch_calib_screen */

#include <stdio.h>
#include <string.h>

LV_FONT_DECLARE(lv_font_cyr14);

#define UI_TIMERS_MAX 8
static lv_timer_t *mode_timers[UI_TIMERS_MAX];

static lv_font_t menu_font;
static uint8_t   menu_font_ready;

void ui_register_mode_timer(lv_timer_t *t)
{
    if (t == NULL) return;
    for (int i = 0; i < UI_TIMERS_MAX; i++) {
        if (mode_timers[i] == NULL) { mode_timers[i] = t; return; }
    }
}

static void ui_reset_screen(void)
{
    for (int i = 0; i < UI_TIMERS_MAX; i++) {
        if (mode_timers[i]) {
            lv_timer_delete(mode_timers[i]);
            mode_timers[i] = NULL;
        }
    }
    lv_obj_t *scr = lv_screen_active();
    if (scr) lv_obj_clean(scr);
}

static void ui_log(const char *name)
{
    char b[64];
    int n = snprintf(b, sizeof(b), "[UI] t=%lu -> %s\r\n",
                     (unsigned long)HAL_GetTick(), name);
    if (n > 0) HAL_UART_Transmit(&huart1, (uint8_t *)b, (uint16_t)n, 50);
}

/* --------------------------------------------------------------------------
 * Меню
 * ------------------------------------------------------------------------ */
static void menu_item_cb(lv_event_t *e)
{
    intptr_t id = (intptr_t)lv_event_get_user_data(e);
    switch (id) {
        case 0: ui_show_clock();       break;
        case 1: ui_show_cube();        break;
        case 2: ui_show_keyboard();    break;
        case 3: ui_show_touch_calib(); break;
        default: break;
    }
}

static lv_obj_t *menu_add_item(lv_obj_t *parent, const char *text, intptr_t id, int32_t y)
{
    lv_obj_t *btn = lv_button_create(parent);
    lv_obj_set_size(btn, 260, 34);
    lv_obj_set_pos(btn, 30, y);
    lv_obj_add_event_cb(btn, menu_item_cb, LV_EVENT_CLICKED, (void *)id);

    lv_obj_t *lbl = lv_label_create(btn);
    lv_label_set_text(lbl, text);
    lv_obj_set_style_text_font(lbl, menu_font_ready ? &menu_font : &lv_font_montserrat_14, 0);
    lv_obj_center(lbl);
    return btn;
}

void ui_show_menu(void)
{
    ui_reset_screen();
    ui_log("MENU");

    if (!menu_font_ready) {
        memcpy(&menu_font, &lv_font_cyr14, sizeof(menu_font));
        menu_font.fallback = &lv_font_montserrat_14;
        menu_font_ready = 1;
    }

    lv_obj_t *scr = lv_screen_active();
    lv_obj_set_style_bg_color(scr, lv_color_black(), 0);
    lv_obj_set_style_bg_opa(scr, LV_OPA_COVER, 0);

    lv_obj_t *title = lv_label_create(scr);
    lv_label_set_text(title, "Выбор режима");
    lv_obj_set_style_text_font(title, &menu_font, 0);
    lv_obj_set_style_text_color(title, lv_color_white(), 0);
    lv_obj_align(title, LV_ALIGN_TOP_MID, 0, 6);

    menu_add_item(scr, "Часы",      0, 36);
    menu_add_item(scr, "Куб (3D)",  1, 74);
    menu_add_item(scr, "Клавиатура", 2, 112);
    menu_add_item(scr, "Калибровка тача", 3, 150);
}

/* --------------------------------------------------------------------------
 * Режимы
 * ------------------------------------------------------------------------ */
/* Небольшая кнопка «меню» в углу: с часов и куба иначе не вернуться —
 * галочка есть только на клавиатуре. */
static void menu_btn_cb(lv_event_t *e)
{
    (void)e;
    ui_show_menu();
}

static void add_menu_button(void)
{
    lv_obj_t *scr = lv_screen_active();
    lv_obj_t *btn = lv_button_create(scr);
    lv_obj_set_size(btn, 62, 22);
    lv_obj_align(btn, LV_ALIGN_TOP_RIGHT, -4, 4);
    lv_obj_set_style_bg_opa(btn, LV_OPA_50, 0);
    lv_obj_add_event_cb(btn, menu_btn_cb, LV_EVENT_CLICKED, NULL);

    lv_obj_t *lbl = lv_label_create(btn);
    lv_label_set_text(lbl, "меню");
    lv_obj_set_style_text_font(lbl, menu_font_ready ? &menu_font : &lv_font_montserrat_14, 0);
    lv_obj_center(lbl);
}

void ui_show_clock(void)
{
    ui_reset_screen();
    ui_log("CLOCK");
    create_clock_screen();
    add_menu_button();
}

void ui_show_cube(void)
{
    ui_reset_screen();
    ui_log("CUBE");
    create_anim_cube_screen();
    add_menu_button();
}

void ui_show_keyboard(void)
{
    ui_reset_screen();
    ui_log("KEYBOARD");
    create_keyboard_screen();
}

void ui_show_touch_calib(void)
{
    ui_reset_screen();
    ui_log("TOUCH_CALIB");
    create_touch_calib_screen();
}
