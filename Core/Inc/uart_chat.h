/**
 * @file uart_chat.h
 * @brief Приём текста по USART1 и вывод его в поле ввода (диалог с хостом).
 *
 * Входящие байты копятся в кольцевом буфере из прерывания, а разбираются и
 * попадают в LVGL из главного цикла (chat_poll) — LVGL не потокобезопасен,
 * поэтому из ISR звать его нельзя.
 */

#ifndef UART_CHAT_H
#define UART_CHAT_H

#include "lvgl.h"

#ifdef __cplusplus
extern "C" {
#endif

/* Включает приём по прерываниям. Вызывать после MX_USART1_UART_Init(). */
void chat_init(void);

/* Поле ввода, в которое попадают принятые строки (правое окно). */
void chat_set_sink(lv_obj_t *ta);

/* Разбор принятого. Вызывать из главного цикла. */
void chat_poll(void);

/* Показать строку в текущем текстовом окне (без UART) — для автономного демо. */
void chat_show_text(const char *text);

/* Отправить строку хосту в виде "MSG: <text>\r\n". */
void chat_send(const char *text);

#ifdef __cplusplus
}
#endif

#endif /* UART_CHAT_H */
