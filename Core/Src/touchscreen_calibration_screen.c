/**
 * @file touchscreen_calibration_screen.c
 * @brief Touchscreen calibration screen implementation
 */

#include "lvgl.h"
#include "config.h"
#include "ili9341.h"

#if CURRENT_SCREEN_ID == SCREEN_ID_TOUCHSCREEN_CALIBRATION

/**
 * @brief Create touchscreen calibration screen
 * Simple screen with solid background that draws dots on touch
 */
void create_touchscreen_calibration_screen(void) {
    lv_obj_t *scr = lv_screen_active();

    // Set solid background color (light gray)
    lv_obj_set_style_bg_color(scr, lv_color_make(200, 200, 200), 0);

    // Create title label
    lv_obj_t *title = lv_label_create(scr);
    lv_label_set_text(title, "Touchscreen Calibration");
    lv_obj_set_style_text_font(title, &lv_font_montserrat_14, 0);
    lv_obj_set_style_text_color(title, lv_color_black(), 0);
    lv_obj_align(title, LV_ALIGN_TOP_MID, 0, 10);

    // Create instructions label
    lv_obj_t *instr = lv_label_create(scr);
    lv_label_set_text(instr, "Touch screen to draw dots");
    lv_obj_set_style_text_font(instr, &lv_font_montserrat_14, 0);
    lv_obj_set_style_text_color(instr, lv_color_make(100, 100, 100), 0);
    lv_obj_align(instr, LV_ALIGN_BOTTOM_MID, 0, -30);

    // Draw some reference marks (optional)
    // Corner marks - draw small crosses
    ILI9341_WritePixelRotated(10, 10, 0x0000);      // Black dots in corners
    ILI9341_WritePixelRotated(11, 10, 0x0000);
    ILI9341_WritePixelRotated(10, 11, 0x0000);

    ILI9341_WritePixelRotated(DISPLAY_WIDTH-11, 10, 0x0000);
    ILI9341_WritePixelRotated(DISPLAY_WIDTH-10, 10, 0x0000);
    ILI9341_WritePixelRotated(DISPLAY_WIDTH-11, 11, 0x0000);

    ILI9341_WritePixelRotated(10, DISPLAY_HEIGHT-11, 0x0000);
    ILI9341_WritePixelRotated(11, DISPLAY_HEIGHT-11, 0x0000);
    ILI9341_WritePixelRotated(10, DISPLAY_HEIGHT-10, 0x0000);

    ILI9341_WritePixelRotated(DISPLAY_WIDTH-11, DISPLAY_HEIGHT-11, 0x0000);
    ILI9341_WritePixelRotated(DISPLAY_WIDTH-10, DISPLAY_HEIGHT-11, 0x0000);
    ILI9341_WritePixelRotated(DISPLAY_WIDTH-11, DISPLAY_HEIGHT-10, 0x0000);

    // Center mark - draw cross
    ILI9341_WritePixelRotated(DISPLAY_WIDTH/2, DISPLAY_HEIGHT/2, 0x0000);
    ILI9341_WritePixelRotated(DISPLAY_WIDTH/2+1, DISPLAY_HEIGHT/2, 0x0000);
    ILI9341_WritePixelRotated(DISPLAY_WIDTH/2-1, DISPLAY_HEIGHT/2, 0x0000);
    ILI9341_WritePixelRotated(DISPLAY_WIDTH/2, DISPLAY_HEIGHT/2+1, 0x0000);
    ILI9341_WritePixelRotated(DISPLAY_WIDTH/2, DISPLAY_HEIGHT/2-1, 0x0000);
}

#endif /* CURRENT_SCREEN_ID == SCREEN_ID_TOUCHSCREEN_CALIBRATION */
