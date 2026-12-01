/**
 * @file uart_chat.c
 * @brief Приём строк по USART1 и вывод в поле ввода LVGL.
 */

#include "uart_chat.h"
#include "usart.h"
#include "ui_menu.h"
#include "config.h"

#include <stdio.h>
#include <string.h>

#define RX_RING 256

static volatile uint8_t  ring[RX_RING];
static volatile uint16_t ring_head;
static volatile uint16_t ring_tail;
static uint8_t           rx_byte;

static lv_obj_t *sink_ta;
static volatile uint32_t rx_total;   /* принято байт */
static volatile uint32_t rx_errors;  /* ошибки UART (ORE/FE/NE) */

void chat_init(void)
{
    ring_head = ring_tail = 0;
    HAL_UART_Receive_IT(&huart1, &rx_byte, 1);
}

void HAL_UART_RxCpltCallback(UART_HandleTypeDef *huart)
{
    if (huart->Instance == USART1) {
        uint16_t next = (uint16_t)((ring_head + 1) % RX_RING);
        if (next != ring_tail) {          /* при переполнении байт теряем */
            ring[ring_head] = rx_byte;
            ring_head = next;
        }
        rx_total++;
        HAL_UART_Receive_IT(&huart1, &rx_byte, 1);
    }
}

/* Ошибки приёма (переполнение/кадрирование/шум): без этой обработки HAL
 * после первой же ошибки перестаёт принимать, и RX «умирает» молча. */
void HAL_UART_ErrorCallback(UART_HandleTypeDef *huart)
{
    if (huart->Instance == USART1) {
        rx_errors++;
        __HAL_UART_CLEAR_OREFLAG(huart);
        huart->ErrorCode = HAL_UART_ERROR_NONE;
        HAL_UART_Receive_IT(&huart1, &rx_byte, 1);
    }
}

void chat_set_sink(lv_obj_t *ta)
{
    sink_ta = ta;
}

/* Команды по UART: строка "CMD:<режим>" переключает экран.
 * Пишем в лог, чтобы было видно, что команда принята. */
static void handle_cmd(const char *cmd)
{
    const char *name = "?";
    if (strcmp(cmd, "menu") == 0)          { name = "menu";     ui_show_menu(); }
    else if (strcmp(cmd, "clock") == 0)    { name = "clock";    ui_show_clock(); }
    else if (strcmp(cmd, "cube") == 0)     { name = "cube";     ui_show_cube(); }
    else if (strcmp(cmd, "keyboard") == 0) { name = "keyboard"; ui_show_keyboard(); }
    else if (strcmp(cmd, "calib") == 0)    { name = "calib";    ui_show_touch_calib(); }
    else {
        static const char bad[] = "[CMD] unknown\r\n";
        HAL_UART_Transmit(&huart1, (uint8_t *)bad, sizeof(bad) - 1, 50);
        return;
    }
    char b[48];
    int n = snprintf(b, sizeof(b), "[CMD] %s\r\n", name);
    if (n > 0) HAL_UART_Transmit(&huart1, (uint8_t *)b, (uint16_t)n, 50);
}

void chat_poll(void)
{
    static char line[128];
    static int  len;

    /* диагностика приёма раз в 5 с: видно, доходят ли байты вообще */
    {
        static uint32_t diag_ts;
        uint32_t now = HAL_GetTick();
        if ((now - diag_ts) >= 5000U) {
            diag_ts = now;
            char b[80];
            int n = snprintf(b, sizeof(b), "[UART] rx=%lu err=%lu\r\n",
                             (unsigned long)rx_total, (unsigned long)rx_errors);
            if (n > 0) HAL_UART_Transmit(&huart1, (uint8_t *)b, (uint16_t)n, 50);
        }
    }

    while (ring_tail != ring_head) {
        char c = (char)ring[ring_tail];
        ring_tail = (uint16_t)((ring_tail + 1) % RX_RING);

        if (c == '\r') continue;

        if (c == '\n') {
            if (len > 0) {
                line[len] = '\0';
                if (strncmp(line, "CMD:", 4) == 0) {
                    handle_cmd(line + 4);
                    len = 0;
                    continue;
                }
                /* эхо принятого в лог: видно, что строка дошла и куда попала */
                {
                    char b[160];
                    int n = snprintf(b, sizeof(b), "[RX] t=%lu %s \"%s\"\r\n",
                                     (unsigned long)HAL_GetTick(),
                                     sink_ta ? "->ta" : "NO-SINK", line);
                    if (n > 0) HAL_UART_Transmit(&huart1, (uint8_t *)b, (uint16_t)n, 50);
                }
                if (sink_ta) {
                    lv_textarea_add_text(sink_ta, line);
                    lv_textarea_add_char(sink_ta, '\n');
                    /* прокручиваем к концу, чтобы новые строки были видны */
                    lv_textarea_set_cursor_pos(sink_ta, LV_TEXTAREA_CURSOR_LAST);
                }
                len = 0;
            }
            continue;
        }

        if (len < (int)sizeof(line) - 1) line[len++] = c;
    }
}

void chat_send(const char *text)
{
    static const char prefix[] = "MSG: ";
    static const char eol[] = "\r\n";
    HAL_UART_Transmit(&huart1, (uint8_t *)prefix, sizeof(prefix) - 1, 50);
    HAL_UART_Transmit(&huart1, (uint8_t *)text, (uint16_t)strlen(text), 300);
    HAL_UART_Transmit(&huart1, (uint8_t *)eol, sizeof(eol) - 1, 50);
}
