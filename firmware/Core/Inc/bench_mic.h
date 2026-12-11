/**
 * @file bench_mic.h
 * @brief Micrófono de banco de la DS12 (MK1, MSM261S4030H0R, DNP) en I2S2.
 *
 * QUÉ ES. Un micrófono MEMS digital soldado en la placa, que no se monta en
 * fábrica (DNP): se suelda a mano en las placas que se usen para medir. Sirve
 * para que la placa se escuche a sí misma sin un micrófono externo enchufado
 * en J9 — chequear parlantes, medir retardos, comparar placas.
 *
 * LO QUE LO HACE ÚTIL. El reloj del I2S2 sale del MISMO PLL3 que el audio
 * (24,576 MHz → 48 kHz exactos), así que cada muestra del micrófono cae siempre
 * a la misma distancia de las del ADC y de las de los parlantes. Por eso el
 * micrófono entra como un NOVENO CANAL de la captura remota (GET /capture), en
 * la misma escala de 24 bits que las ocho entradas del AK5538: el retardo entre
 * "lo que salió" y "lo que se oyó" se mide dentro de una sola captura.
 *
 * CÓMO ANDA.
 *  - I2S2 maestro receptor, Philips, tramas de 2 × 32 bits, SCK = 3,072 MHz
 *    (la hoja del micrófono: 1–4 MHz, 3,072 nominal). Patas PB12 (WS), PB13
 *    (CK) y PB14 (SDI), AF5. Las mismas redes salen a J5.5/J6.1/J6.2.
 *  - DMA2_Stream7 circular a un anillo en RAM_D2, SIN interrupciones: el audio
 *    no se entera. Prioridad baja y otro controlador de DMA que el del audio.
 *  - El micrófono tiene L/R a GND: habla en el canal izquierdo. El derecho queda
 *    en 0 por el 100 kΩ de SD a GND. El firmware no supone cuál es cuál: mira
 *    cuál de las dos ranuras trae algo (BenchMic_Ranura()).
 *  - Qué tramas del anillo van con cada mitad del ADC: mic_sync.h.
 *
 * Sin el micrófono soldado, el noveno canal sale en cero y el log lo dice.
 * Todo vive detrás de BOARD_HAS_BENCH_MIC: en la DS11 no existe.
 */

#ifndef __BENCH_MIC_H
#define __BENCH_MIC_H

#include <stdint.h>
#include "board/board.h"

#if BOARD_HAS_BENCH_MIC

#define BENCH_MIC_ANILLO  2048u   /* tramas: 42,7 ms, 16 kB en RAM_D2 */

/** Reloj, patas, DMA y arranque del I2S2. Va después de PeriphCommonClock_Config
 *  (PLL3 andando). No bloquea. */
void BenchMic_Init(void);

/** Lo llama Process_ADC_Half en CADA mitad, haya captura o no: mantiene el
 *  enganche y el medidor de nivel. `atraso_adc`: tramas de la mitad siguiente
 *  que el DMA del ADC ya escribió (lo tarde que llega el lazo principal).
 *  Devuelve la trama del anillo donde empiezan las n tramas de esta mitad. */
uint32_t BenchMic_MitadAdc(uint32_t n, uint32_t atraso_adc);

/** Muestra de la trama `trama` (cualquier entero: se reduce al anillo), en
 *  escala de 24 bits con signo, de la ranura que trae el micrófono. */
int32_t BenchMic_Muestra(uint32_t trama);

/** Nivel desde la última llamada: pico de todo el período y RMS de sus primeros
 *  2 s, en cuentas de 24 bits, y si hubo alguna muestra distinta de cero (sin
 *  micrófono soldado: 0). Lo resetea. */
void BenchMic_Nivel(int32_t *pico, int32_t *rms, uint8_t *presente);

/** Telemetría: ranura en uso (0 izquierda, 1 derecha, 0xFF sin señal todavía),
 *  re-enganches del alineado y desbordes del I2S. */
uint8_t  BenchMic_Ranura(void);
uint16_t BenchMic_Reenganches(void);
uint32_t BenchMic_Desbordes(void);

#endif /* BOARD_HAS_BENCH_MIC */
#endif /* __BENCH_MIC_H */
