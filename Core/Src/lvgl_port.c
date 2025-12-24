/**
 * @file lvgl_port.c
 * @brief LVGL HAL port for STM32F411 with ILI9341 display (LVGL v9.0.0)
 */

#include "lvgl.h"
#include "ili9341.h"
#include "config.h"
#include "main.h"
#include "spi.h"  // For hspi1
#include <stdio.h>  // For sprintf
#include "config_clock.h"  // Clock configuration

// Display buffers for LVGL
#define DISP_BUF_SIZE (DISPLAY_WIDTH * 20)  // 20 lines buffer
static lv_color_t disp_buf1[DISP_BUF_SIZE];
static lv_color_t disp_buf2[DISP_BUF_SIZE];

// Tick increment function (called from TIM interrupt)
void lvgl_tick_inc(uint32_t tick_period_ms) {
    lv_tick_inc(tick_period_ms);
}

// Flush function for LVGL display driver
static void lvgl_flush_cb(lv_display_t *disp, const lv_area_t *area, uint8_t *px_map) {
    uint32_t width = area->x2 - area->x1 + 1;
    uint32_t height = area->y2 - area->y1 + 1;

    // Set display window
    ILI9341_SetWindow(area->x1, area->y1, area->x2, area->y2);

    // Write data to GRAM
    LCD_WR_REG(0x2C);  // Memory write command
    HAL_GPIO_WritePin(DC_GPIO_Port, DC_Pin, GPIO_PIN_SET);  // DC_H()

    // Send pixel data via SPI
    uint32_t total_pixels = width * height;
    HAL_SPI_Transmit(&hspi1, px_map, total_pixels * 2, HAL_MAX_DELAY);

    // Notify LVGL that flushing is done
    lv_display_flush_ready(disp);
}

// Initialize LVGL
void lvgl_init(void) {
    // Initialize LVGL
    lv_init();

    // Create display
    lv_display_t *disp = lv_display_create(DISPLAY_WIDTH, DISPLAY_HEIGHT);
    lv_display_set_flush_cb(disp, lvgl_flush_cb);

    // Set display buffers (double buffering)
    lv_display_set_buffers(disp, disp_buf1, disp_buf2, sizeof(disp_buf1), LV_DISPLAY_RENDER_MODE_PARTIAL);
}

// Global variables for clock
static lv_obj_t *clock_label;
static uint8_t hours = CLOCK_START_TIME_HOURS;
static uint8_t minutes = CLOCK_START_TIME_MINUTES;
static uint8_t seconds = CLOCK_START_TIME_SECONDS;

// Create Hello World screen (for testing)
void create_hello_world_screen(void) {
    // Get active screen
    lv_obj_t *scr = lv_screen_active();

    // Set background color to white
    lv_obj_set_style_bg_color(scr, lv_color_white(), 0);

    // Create label with Hello World
    lv_obj_t *label = lv_label_create(scr);
    lv_label_set_text(label, "Hello World!");
    lv_obj_set_style_text_font(label, &lv_font_montserrat_14, 0);  // Use available font
    lv_obj_set_style_text_color(label, lv_color_black(), 0);

    // Center the label
    lv_obj_center(label);
}

// Update clock display
static void update_clock_display(void) {
    char time_str[9];  // HH:MM:SS\0
    sprintf(time_str, "%02d:%02d:%02d", hours, minutes, seconds);
    lv_label_set_text(clock_label, time_str);
}

// Set clock scaling factor
static void clock_set_scale(lv_obj_t *obj, int scale_factor) {
    // LVGL scale factor: 256 = 1.0x, 512 = 2.0x, 1024 = 4.0x
    lv_obj_set_style_transform_scale(obj, scale_factor, 0);

    // Set pivot point to top-left corner for proper scaling
    lv_obj_set_style_transform_pivot_x(obj, 0, 0);
    lv_obj_set_style_transform_pivot_y(obj, 0, 0);

    // Update object to apply transformation
    lv_obj_update_layout(obj);
}

// Timer callback to update time every second
static void clock_timer_cb(lv_timer_t *timer) {
    seconds++;
    if (seconds >= 60) {
        seconds = 0;
        minutes++;
        if (minutes >= 60) {
            minutes = 0;
            hours++;
            if (hours >= 24) {
                hours = 0;
            }
        }
    }
    update_clock_display();
}

// Create clock screen
void create_clock_screen(void) {
    // Get active screen
    lv_obj_t *scr = lv_screen_active();

    // Set background color from configuration
    lv_obj_set_style_bg_color(scr, CLOCK_BG_COLOR, 0);

    // Create main clock label
    clock_label = lv_label_create(scr);

    // Set font from configuration
    lv_obj_set_style_text_font(clock_label, CLOCK_FONT, 0);

    // Set text color from configuration
    lv_obj_set_style_text_color(clock_label, CLOCK_TEXT_COLOR, 0);

    // Set text alignment to center
    lv_obj_set_style_text_align(clock_label, LV_TEXT_ALIGN_CENTER, 0);

    // Set position from configuration
    lv_obj_set_pos(clock_label, CLOCK_POS_X, CLOCK_POS_Y);

    // Set size from configuration (auto size by default)
    lv_obj_set_size(clock_label, CLOCK_WIDTH, CLOCK_HEIGHT);

    // Apply scaling from configuration
    clock_set_scale(clock_label, CLOCK_SCALE_FACTOR);

    // Initialize time from configuration
    hours = CLOCK_START_TIME_HOURS;
    minutes = CLOCK_START_TIME_MINUTES;
    seconds = CLOCK_START_TIME_SECONDS;

    // Update display
    update_clock_display();

    // Create timer to update clock with configured interval
    lv_timer_create(clock_timer_cb, CLOCK_UPDATE_INTERVAL_MS, NULL);
}
