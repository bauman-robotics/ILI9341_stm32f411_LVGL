/**
 * @file audio_screen.c
 * @brief Экран «Аудио»: осциллограмма с микрофона, в духе Winamp.
 *
 * Как работает:
 *   - экран создаётся один раз при входе (ui_show_audio);
 *   - таймер раз в AUD_PERIOD_MS забирает AUD_WIN свежих отсчётов
 *     из циклического DMA-буфера (MIC_GetWaveform) и перестраивает ломаную
 *     из AUD_POINTS точек;
 *   - амплитуда масштабируется автоматически: держим пик около 60 px,
 *     но с медленным спадом, чтобы картинка не «дёргалась» на каждом кадре.
 *
 * Выход — кнопка «меню» в углу (её добавление общее для всех режимов).
 */

#include "audio_screen.h"
#include "ui_menu.h"
#include "mic_i2s.h"
#include "config.h"

#include "lvgl.h"

#include <stdio.h>

#if ENABLE_I2S_MIC

#define AUD_POINTS     150     /* точек в ломаной */
#define AUD_WIN        160     /* окно ~9.5 мс: 5-6 периодов тона 613 Гц
                                  * или один период голоса ~110 Гц */
#define AUD_PERIOD_MS  40      /* 25 кадров/с — экран успевает отрисовать */

#define AUD_X0         10
#define AUD_Y0         46
#define AUD_W          300
#define AUD_H          150
#define AUD_MID        (AUD_Y0 + AUD_H / 2)
#define AUD_AMP        (AUD_H / 2 - 6)

/* Палитра как в остальном интерфейсе (тёмно-зелёный терминал). */
#define AUD_BG         lv_color_black()
#define AUD_FRAME      lv_color_make(24, 60, 28)
#define AUD_GRID       lv_color_make(16, 40, 18)
#define AUD_WAVE       lv_color_make(0, 255, 102)
#define AUD_TEXT       lv_color_make(102, 187, 106)
#define AUD_ALERT      lv_color_make(255, 80, 60)

/* Точки ломаной берём из кучи LVGL (там ~29 КБ свободно), а не из .bss:
 * 150 точек по 8 байт — это 1200 байт статической RAM, а её в обрез. */
static lv_point_precise_t *aud_pts;
static lv_obj_t   *aud_line;
static lv_obj_t   *aud_lvl;
static int16_t     aud_buf[AUD_WIN];
static int32_t     aud_scale = 200;   /* текущий «полный размах» в отсчётах */
static uint32_t    aud_tick;

static void aud_timer_cb(lv_timer_t *t)
{
    (void)t;
    if (aud_line == NULL) return;

    uint16_t n = MIC_GetWaveform(aud_buf, AUD_WIN);

    /* Пик по кадру и плавная подстройка масштаба. */
    int32_t peak = 0;
    for (uint16_t i = 0; i < n; i++) {
        int32_t v = aud_buf[i];
        int32_t a = (v < 0) ? -v : v;
        if (a > peak) peak = a;
    }
    if (peak > aud_scale) aud_scale = peak;              /* мгновенно вверх */
    else aud_scale = (aud_scale * 97) / 100;             /* плавно вниз */
    if (aud_scale < 60) aud_scale = 60;                  /* ниже шума не лезем */

    if (n < 2) {
        /* нет данных — рисуем ровную линию по центру */
        for (int i = 0; i < AUD_POINTS; i++) {
            aud_pts[i].x = AUD_X0 + (AUD_W * i) / (AUD_POINTS - 1);
            aud_pts[i].y = AUD_MID;
        }
        lv_line_set_points(aud_line, aud_pts, AUD_POINTS);
        lv_obj_invalidate(aud_line);
        if ((++aud_tick & 7) == 0) lv_label_set_text(aud_lvl, "нет данных");
        return;
    }

    /* Триггер по фронту: начинаем рисовать от первого перехода через ноль
     * снизу вверх в первой половине окна. Без него картинка «плывёт»,
     * и вместо формы сигнала видна мешанина. */
    uint16_t start = 0;
    uint16_t half = (uint16_t)(n / 2);
    for (uint16_t i = 1; i < half; i++) {
        if (aud_buf[i - 1] < 0 && aud_buf[i] >= 0) { start = i; break; }
    }
    uint16_t avail = (uint16_t)(n - start);
    if (avail < 2) { start = 0; avail = n; }

    /* Один отсчёт — одна точка: так видно настоящую форму, а не прореживание. */
    for (int i = 0; i < AUD_POINTS; i++) {
        uint32_t idx = start + (uint32_t)((uint32_t)i * (avail - 1)) / (AUD_POINTS - 1);
        int32_t v = aud_buf[idx];
        int32_t y = (v * AUD_AMP) / aud_scale;
        if (y >  AUD_AMP) y =  AUD_AMP;
        if (y < -AUD_AMP) y = -AUD_AMP;
        aud_pts[i].x = AUD_X0 + (AUD_W * i) / (AUD_POINTS - 1);
        aud_pts[i].y = AUD_MID - y;
    }
    lv_line_set_points(aud_line, aud_pts, AUD_POINTS);
    lv_obj_invalidate(aud_line);

    /* Уровень обновляем реже, чтобы не дёргать лишний раз отрисовку текста. */
    if ((++aud_tick & 7) == 0) {
        char b[64];
        snprintf(b, sizeof(b), "пик %ld  масштаб %ld", (long)peak, (long)aud_scale);
        lv_label_set_text(aud_lvl, b);
    }
}

/* Вертикальная линия сетки. */
static void aud_vline(lv_obj_t *parent, int x, lv_color_t color, int w)
{
    lv_obj_t *ln = lv_line_create(parent);
    static lv_point_precise_t p[2];
    p[0].x = AUD_X0 + x; p[0].y = AUD_Y0;
    p[1].x = AUD_X0 + x; p[1].y = AUD_Y0 + AUD_H;
    lv_line_set_points(ln, p, 2);
    lv_obj_set_style_line_width(ln, w, 0);
    lv_obj_set_style_line_color(ln, color, 0);
}

/* Вспомогательная линия (сетка/нулевая ось). */
static void aud_hline(lv_obj_t *parent, int y, lv_color_t color, int w)
{
    lv_obj_t *ln = lv_line_create(parent);
    static lv_point_precise_t p[2];
    p[0].x = AUD_X0; p[0].y = y;
    p[1].x = AUD_X0 + AUD_W; p[1].y = y;
    lv_line_set_points(ln, p, 2);
    lv_obj_set_style_line_width(ln, w, 0);
    lv_obj_set_style_line_color(ln, color, 0);
}

void ui_show_audio(void)
{
    ui_reset_screen();

    lv_obj_t *scr = lv_screen_active();

    /* Заголовок */
    lv_obj_t *title = lv_label_create(scr);
    lv_label_set_text(title, "АУДИО");
    lv_obj_set_style_text_color(title, AUD_WAVE, 0);
    lv_obj_align(title, LV_ALIGN_TOP_LEFT, AUD_X0, 10);

    /* Уровень справа под кнопкой «меню» */
    aud_lvl = lv_label_create(scr);
    lv_label_set_text(aud_lvl, "…");
    lv_obj_set_style_text_color(aud_lvl, AUD_TEXT, 0);
    lv_obj_align(aud_lvl, LV_ALIGN_TOP_LEFT, AUD_X0, 28);

    /* Рамка области графика */
    lv_obj_t *box = lv_obj_create(scr);
    lv_obj_set_size(box, AUD_W + 2, AUD_H + 2);
    lv_obj_align(box, LV_ALIGN_TOP_LEFT, AUD_X0 - 1, AUD_Y0 - 1);
    lv_obj_set_style_bg_color(box, AUD_BG, 0);
    lv_obj_set_style_bg_opa(box, LV_OPA_COVER, 0);
    lv_obj_set_style_border_width(box, 1, 0);
    lv_obj_set_style_border_color(box, AUD_FRAME, 0);
    lv_obj_set_style_radius(box, 4, 0);
    lv_obj_set_style_pad_all(box, 0, 0);
    lv_obj_clear_flag(box, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_clear_flag(box, LV_OBJ_FLAG_CLICKABLE);

    /* Сетка: нулевая ось и две линии по четвертям */
    /* Сетка: несколько линий, а не сотни объектов-точек. Каждый объект LVGL
     * это ~100 байт кучи, и 300 точек роняли плату (куча 40 КБ). */
    aud_hline(box, AUD_H / 2, AUD_FRAME, 1);       /* нулевая ось ярче */
    aud_hline(box, AUD_H / 4, AUD_GRID, 1);
    aud_hline(box, 3 * AUD_H / 4, AUD_GRID, 1);
    aud_vline(box, AUD_W / 4, AUD_GRID, 1);
    aud_vline(box, AUD_W / 2, AUD_GRID, 1);
    aud_vline(box, 3 * AUD_W / 4, AUD_GRID, 1);

    /* Сама осциллограмма */
    aud_line = lv_line_create(box);
    lv_obj_set_style_line_width(aud_line, 2, 0);
    lv_obj_set_style_line_color(aud_line, AUD_WAVE, 0);
    lv_obj_set_style_line_rounded(aud_line, true, 0);
    for (int i = 0; i < AUD_POINTS; i++) {
        aud_pts[i].x = AUD_X0 + (AUD_W * i) / (AUD_POINTS - 1);
        aud_pts[i].y = AUD_MID;
    }
    lv_line_set_points(aud_line, aud_pts, AUD_POINTS);

    if (aud_pts == NULL) aud_pts = lv_malloc(sizeof(lv_point_precise_t) * AUD_POINTS);
    if (aud_pts == NULL) {          /* куча кончилась — рисовать нечем */
        lv_obj_t *err = lv_label_create(scr);
        lv_label_set_text(err, "нет памяти");
        lv_obj_set_style_text_color(err, AUD_ALERT, 0);
        lv_obj_align(err, LV_ALIGN_CENTER, 0, 0);
        ui_add_menu_button();
        return;
    }

    ui_add_menu_button();

    /* Без запущенного приёма показывать нечего — включаем такт сами. */
    if (!MIC_RunActive()) MIC_Run(1);

    aud_scale = 200;
    aud_tick = 0;
    ui_register_mode_timer(lv_timer_create(aud_timer_cb, AUD_PERIOD_MS, NULL));
}

#else  /* ENABLE_I2S_MIC == 0 */

void ui_show_audio(void) { }

#endif /* ENABLE_I2S_MIC */
