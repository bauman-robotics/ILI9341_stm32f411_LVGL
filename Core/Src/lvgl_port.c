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
#include "ui_menu.h"
#include "usart.h"         // huart1 — телеметрия производительности

/* LVGL отдаёт RGB565 младшим байтом вперёд, панель по SPI ждёт старший первым.
 * Проверено экраном-тестом (8 эталонных цветов): без этой перестановки
 * красный показывался синим и т.д. */
extern void lv_draw_sw_rgb565_swap(void *buf, uint32_t buf_size_px);

/* ==========================================================================
 * Профилирование перерисовки: DWT->CYCCNT (96 тактов на микросекунду).
 * Раз в секунду печатает по UART1, раз в 3 с инвалидирует весь экран,
 * чтобы получить замер полного кадра.
 * ========================================================================== */
/* 1 = не отправлять данные в панель (замер чистого рендера), 0 = как есть */
#define PERF_NULL_FLUSH 0

static uint32_t p_us_now(void)
{
    return DWT->CYCCNT / (SystemCoreClock / 1000000U);
}

static volatile uint32_t st_xfer_us;     // суммарное время передач, мкс
static volatile uint32_t st_px;          // пикселей передано
static volatile uint32_t st_cnt;         // вызовов flush
static volatile uint32_t st_xfer_start;  // начало текущей передачи, мкс
static volatile uint32_t st_fallback;    // сколько раз DMA не стартовал (HAL_BUSY)
static volatile uint32_t st_frames;      // завершённых кадров (последняя полоса экрана)

uint32_t lvgl_frame_count(void) { return st_frames; }
static volatile uint32_t st_flush_px;    // пикселей в текущей передаче

static volatile uint8_t  test_run;       // идёт замер полного кадра
static volatile uint32_t test_start_us;
static volatile uint32_t test_px;
static volatile uint32_t last_repaint_ms = 0xFFFFFFFFu;
static volatile uint32_t test_first_flush_us;   // момент старта первой полосы
static volatile uint32_t last_latency_ms;       // инвалидация -> первая полоса
static volatile uint32_t last_active_ms;        // первая полоса -> последний байт
static volatile uint32_t last_print_us;         // сколько заняла прошлая печать
static uint8_t           db_flag;               // двойная буферизация включена?

void lvgl_perf_init(void)
{
    CoreDebug->DEMCR |= CoreDebug_DEMCR_TRCENA_Msk;
    DWT->CYCCNT = 0;
    DWT->CTRL |= DWT_CTRL_CYCCNTENA_Msk;
}

/* Вызывается, когда полоса реально ушла в панель. */
static void perf_xfer_done(void)
{
    uint32_t dt = p_us_now() - st_xfer_start;
    st_xfer_us += dt;
    st_px += st_flush_px;
    st_cnt++;

    if (test_run) {
        test_px += st_flush_px;
        if (test_px >= (uint32_t)DISPLAY_WIDTH * DISPLAY_HEIGHT) {
            uint32_t now_us = p_us_now();
            last_repaint_ms = (now_us - test_start_us) / 1000U;
            last_latency_ms = test_first_flush_us ?
                              (test_first_flush_us - test_start_us) / 1000U : 0;
            last_active_ms = test_first_flush_us ?
                             (now_us - test_first_flush_us) / 1000U : 0;
            test_run = 0;
        }
    }
}

void lvgl_perf_tick(void)
{
    static uint32_t last_ms, last_test_ms;
    uint32_t now = HAL_GetTick();

    if ((now - last_ms) >= 1000U) {
        last_ms = now;
        uint32_t xus = st_xfer_us, px = st_px, cnt = st_cnt;
        st_xfer_us = 0; st_px = 0; st_cnt = 0;

        uint32_t mb100 = xus ? (uint32_t)(((uint64_t)px * 200ULL) / xus) : 0;
        char b[144];
        int n = snprintf(b, sizeof(b),
                         "[PERF] flush/s=%lu xfer_avg=%luus px/s=%lu MB/s=%lu.%02lu "
                         "repaint=%lums lat=%lums act=%lums db=%u fb=%lu print=%luus\r\n",
                         (unsigned long)cnt,
                         (unsigned long)(cnt ? xus / cnt : 0),
                         (unsigned long)px,
                         (unsigned long)(mb100 / 100),
                         (unsigned long)(mb100 % 100),
                         (unsigned long)last_repaint_ms,
                         (unsigned long)last_latency_ms,
                         (unsigned long)last_active_ms,
                         (unsigned)db_flag,
                         (unsigned long)st_fallback,
                         (unsigned long)last_print_us);
        if (n > 0) {
            uint32_t t0 = p_us_now();
            HAL_UART_Transmit(&huart1, (uint8_t *)b, (uint16_t)n, 50);
            last_print_us = p_us_now() - t0;
        }
    }

    /* тест запускаем ПОСЛЕ печати: UART блокирующий и иначе попадёт в замер */
    if (!test_run && (now - last_test_ms) >= 3000U) {
        last_test_ms = now;
        test_px = 0;
        test_first_flush_us = 0;
        test_start_us = p_us_now();
        test_run = 1;
        lv_obj_invalidate(lv_screen_active());
    }
}

// Display buffers for LVGL
// Полоса 30 строк, RGB565 — ровно 2 байта на пиксель (раньше был lv_color_t:
// в v9 это 3 байта, из-за чего sizeof буфера давал не то, что ожидалось)
#define DISP_BUF_SIZE (DISPLAY_WIDTH * 30)
static uint8_t disp_buf1[DISP_BUF_SIZE * 2];
static uint8_t disp_buf2[DISP_BUF_SIZE * 2];

static volatile uint8_t flush_active = 0;   // идёт DMA-передача полосы
static lv_display_t    *flush_disp = NULL;

/* Занят ли SPI1 передачей кадра: прямой доступ к панели в это время
 * испортит поток, поэтому такие записи надо пропускать. */
uint8_t lvgl_flush_busy(void)
{
    return flush_active;
}

// Tick increment function (called from TIM interrupt)
void lvgl_tick_inc(uint32_t tick_period_ms) {
    lv_tick_inc(tick_period_ms);
}

// Flush function for LVGL display driver
static void lvgl_flush_cb(lv_display_t *disp, const lv_area_t *area, uint8_t *px_map) {
    uint32_t width = area->x2 - area->x1 + 1;
    uint32_t height = area->y2 - area->y1 + 1;

    uint32_t total_pixels = width * height;
    st_flush_px = total_pixels;
    st_xfer_start = p_us_now();
    if (test_run && test_first_flush_us == 0) test_first_flush_us = st_xfer_start;

#if PERF_NULL_FLUSH
    /* экспериментальный режим: панель не трогаем, меряем только рендер */
    (void)px_map;
    perf_xfer_done();
    lv_display_flush_ready(disp);
    return;
#else
    // Set display window
    ILI9341_SetWindow(area->x1, area->y1, area->x2, area->y2);

    // Write data to GRAM
    LCD_WR_REG(0x2C);  // Memory write command
    HAL_GPIO_WritePin(DC_GPIO_Port, DC_Pin, GPIO_PIN_SET);  // DC_H()

    // Байтовый порядок: LL -> big-endian панели
    lv_draw_sw_rgb565_swap(px_map, total_pixels);

    // Send pixel data via SPI: DMA, CPU в это время рендерит следующую полосу
    flush_disp = disp;
    flush_active = 1;

    if (HAL_SPI_Transmit_DMA(&hspi1, px_map, total_pixels * 2) != HAL_OK) {
        /* не смогли начать DMA — откат на блокирующую передачу */
        st_fallback++;
        HAL_SPI_Transmit(&hspi1, px_map, total_pixels * 2, HAL_MAX_DELAY);
        flush_active = 0;
        perf_xfer_done();
        lv_display_flush_ready(disp);
    }
#endif /* PERF_NULL_FLUSH */
}

/* Вызывается из HAL_SPI_TxCpltCallback (ili9341.c), когда полоса ушла в панель. */
void lvgl_dma_tx_complete(void)
{
    if (!flush_active) return;
    flush_active = 0;
    if (flush_disp && lv_display_flush_is_last(flush_disp)) st_frames++;
    perf_xfer_done();
    if (flush_disp) lv_display_flush_ready(flush_disp);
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
    db_flag = lv_display_is_double_buffered(disp) ? 1 : 0;
}

// Global variables for clock
static lv_obj_t *clock_label;
static lv_obj_t *date_label;      /* дата под временем */
static int cd_day = 1, cd_month = 12, cd_year = 2026;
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
static void update_clock_display(void)
{
    if (clock_label == NULL) return;      /* экран часов не открыт */

    char time_str[9];  // HH:MM:SS\0
    sprintf(time_str, "%02d:%02d:%02d", hours, minutes, seconds);
    lv_label_set_text(clock_label, time_str);

    if (date_label) {
        char date_str[11];  // DD.MM.YYYY\0
        sprintf(date_str, "%02d.%02d.%04d", cd_day, cd_month, cd_year);
        lv_label_set_text(date_label, date_str);
    }
}

/* ---------------- установка времени и даты (по UART) ---------------- */
void clock_set_time(int h, int m, int s)
{
    hours   = (uint8_t)((h % 24 + 24) % 24);
    minutes = (uint8_t)((m % 60 + 60) % 60);
    seconds = (uint8_t)((s % 60 + 60) % 60);
    update_clock_display();
}

void clock_set_date(int d, int mo, int y)
{
    if (d < 1 || d > 31) return;
    if (mo < 1 || mo > 12) return;
    if (y < 2000 || y > 2099) return;
    cd_day = d;
    cd_month = mo;
    cd_year = y;
    update_clock_display();
}

void clock_get_datetime(int *h, int *m, int *s, int *d, int *mo, int *y)
{
    if (h)  *h  = hours;
    if (m)  *m  = minutes;
    if (s)  *s  = seconds;
    if (d)  *d  = cd_day;
    if (mo) *mo = cd_month;
    if (y)  *y  = cd_year;
}

void clock_screen_forget(void)
{
    clock_label = NULL;
    date_label  = NULL;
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
    /* scale=256 == 1.0: LVGL ведёт такой объект как отдельный слой
     * (медленный путь). Применяем только если масштаб реальный. */
    if (CLOCK_SCALE_FACTOR != 256) clock_set_scale(clock_label, CLOCK_SCALE_FACTOR);

    // Initialize time from configuration
    hours = CLOCK_START_TIME_HOURS;
    minutes = CLOCK_START_TIME_MINUTES;
    seconds = CLOCK_START_TIME_SECONDS;

    /* Дата под временем: привязка к метке часов, поэтому не зависит от
     * её позиции в конфиге. */
    date_label = lv_label_create(scr);
    lv_obj_set_style_text_font(date_label, &lv_font_montserrat_14, 0);
    lv_obj_set_style_text_color(date_label, CLOCK_TEXT_COLOR, 0);
    lv_obj_align_to(date_label, clock_label, LV_ALIGN_OUT_BOTTOM_MID, 0, 8);

    // Update display
    update_clock_display();

    // Create timer to update clock with configured interval
    ui_register_mode_timer(lv_timer_create(clock_timer_cb, CLOCK_UPDATE_INTERVAL_MS, NULL));
}
