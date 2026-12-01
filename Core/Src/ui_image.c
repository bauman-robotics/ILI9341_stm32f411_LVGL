/**
 * @file ui_image.c
 * @brief Построчный приём картинки и вывод полосами на канву LVGL.
 *
 * Приём: байты копятся в буфере полосы; когда полоса набрана, она рисуется
 * на канве, инвалидируется и немедленно уходит на экран (lv_refr_now ждёт
 * окончания SPI-DMA). Затем буфер используется заново — полный кадр
 * в памяти не держится.
 */

#include "ui_image.h"
#include "config.h"

#include <string.h>

static lv_obj_t *img_canvas;                  /* канва полосы              */
static lv_obj_t *img_root;                    /* экран                     */
static uint8_t   img_band[IMG_BAND_BYTES] __attribute__((aligned(4)));
static int       img_w, img_h;                /* размеры картинки          */
static int       img_y_next;                  /* первая строка след. полосы*/
static int       img_filled;                  /* байт в текущей полосе     */
static int       img_active;

int ui_image_active(void) { return img_active; }

int ui_image_begin(int w, int h)
{
    if (w <= 0 || h <= 0 || w > 320 || h > 240) return -1;

    ui_image_end();

    img_w = w;
    img_h = h;
    img_y_next = 0;
    img_filled = 0;
    img_active = 1;

    img_root = lv_obj_create(NULL);
    lv_obj_set_style_bg_color(img_root, lv_color_black(), 0);
    lv_obj_set_style_bg_opa(img_root, LV_OPA_COVER, 0);
    lv_obj_set_style_border_width(img_root, 0, 0);
    lv_obj_set_style_pad_all(img_root, 0, 0);
    lv_obj_clear_flag(img_root, LV_OBJ_FLAG_SCROLLABLE);

    img_canvas = lv_canvas_create(img_root);
    /* Буфер сразу: канва без буфера при отрисовке падает */
    memset(img_band, 0, (size_t)img_w * 2);
    lv_canvas_set_buffer(img_canvas, img_band, img_w, 1, LV_COLOR_FORMAT_RGB565);
    lv_obj_set_pos(img_canvas, 0, 0);
    lv_obj_set_style_pad_all(img_canvas, 0, 0);
    lv_obj_set_style_border_width(img_canvas, 0, 0);

    lv_screen_load(img_root);
    return 0;
}

/* Показать накопленную полосу (rows строк) и дождаться вывода. */
static void img_show_band(int rows)
{
    if (rows <= 0) return;

    lv_canvas_set_buffer(img_canvas, img_band, img_w, rows,
                         LV_COLOR_FORMAT_RGB565);
    lv_obj_set_pos(img_canvas, 0, img_y_next);

    img_y_next += rows;
    img_filled = 0;

    lv_obj_invalidate(img_canvas);
    lv_refr_now(lv_display_get_default());
}

int ui_image_feed(const uint8_t *data, int len)
{
    if (!img_active || data == NULL || len <= 0) return 0;

    const int row_bytes  = img_w * 2;
    const int band_bytes = row_bytes * IMG_BAND_H;
    const int total      = row_bytes * img_h;
    int consumed = 0;

    while (consumed < len) {
        int done  = img_y_next * row_bytes + img_filled;   /* уже принято байт */
        if (done >= total) break;                          /* картинка целиком */

        int space = band_bytes - img_filled;
        if (space > total - done) space = total - done;     /* хвост короче полосы */

        int take = len - consumed;
        if (take > space) take = space;

        memcpy(&img_band[img_filled], &data[consumed], (size_t)take);
        img_filled += take;
        consumed   += take;

        done = img_y_next * row_bytes + img_filled;
        if (img_filled >= band_bytes || done >= total) {
            img_show_band((img_filled + row_bytes - 1) / row_bytes);
        }
    }
    return consumed;
}

void ui_image_end(void)
{
    if (!img_active) return;
    if (img_filled > 0) {
        img_show_band((img_filled + img_w * 2 - 1) / (img_w * 2));
    }
    img_active = 0;
    img_canvas = NULL;
    img_root = NULL;
}
