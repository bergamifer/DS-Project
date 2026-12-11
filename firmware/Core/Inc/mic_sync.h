/**
 * @file mic_sync.h
 * @brief Qué muestras del micrófono de banco corresponden a cada mitad del ADC.
 *
 * EL PROBLEMA. El micrófono de banco de la DS12 (MK1, en I2S2) y el AK5538
 * (SAI3) llegan por dos DMA distintos. Los dos relojes salen del MISMO PLL3, así
 * que corren exactamente a la misma velocidad: por cada mitad del ADC (480
 * muestras) entran exactamente 480 tramas del micrófono, siempre. Lo único que
 * no se sabe es la FASE entre las dos tramas, y ésa se fija una vez al arrancar.
 *
 * LA SOLUCIÓN. El DMA del micrófono escribe en un anillo, sin interrupciones.
 * Cada vez que se procesa una mitad del ADC se pregunta en qué trama va el DMA,
 * PERO esa lectura no se usa directamente: la interrupción del ADC llega con
 * unos microsegundos de demora variable, y una trama dura 20,8 µs, así que la
 * lectura salta ±1 trama según dónde caiga. Usada tal cual, dos capturas
 * seguidas del mismo parlante darían retardos distintos en 7 mm.
 *
 * Además Process_ADC_Half no corre en la interrupción sino en el lazo
 * principal, que puede llegar milisegundos tarde. Ese atraso se mide con el
 * DMA del ADC (cuántas tramas lleva escritas de la mitad siguiente) y se le
 * descuenta a la lectura del micrófono: los dos DMA van con el mismo reloj, así
 * que lo que avanzó uno avanzó el otro.
 *
 * Entonces: la primera lectura "engancha" (con un margen de MIC_MARGEN tramas
 * hacia atrás, para no leer nunca una trama que el DMA todavía no terminó), y
 * de ahí en más la posición se AVANZA de a n tramas, contando, sin volver a
 * mirar el DMA más que para comprobar que las tramas que se van a leer siguen
 * en el anillo. Mientras la placa no se reinicie, el desfasaje entre el ADC y el
 * micrófono es una constante: comparar capturas entre sí es exacto. Entre un
 * arranque y otro la constante cambia a lo sumo en una trama (20,8 µs, 7 mm).
 *
 * Se re-engancha sólo si las tramas que tocan ya no están: o el DMA todavía no
 * llegó (se reinició), o ya las pisó (la mitad del ADC llegó con más atraso del
 * que cabe en el anillo). Un atraso normal de la interrupción —un guardado de
 * EEPROM bloquea ~12 ms— NO re-engancha: los datos siguen ahí.
 *
 * Sin HAL, para el test de host (tests/test_mic_sync.c).
 */

#ifndef __MIC_SYNC_H
#define __MIC_SYNC_H

#include <stdint.h>

/* Tramas de distancia que se dejan detrás del DMA al enganchar. Tiene que ser
 * mayor que el salto de la lectura (±1): con 0, a veces se lee la trama que el
 * DMA está escribiendo. */
#ifndef MIC_MARGEN
#define MIC_MARGEN  2u
#endif

/* Atraso máximo tolerado, en tramas, antes de dar los datos por pisados: el
 * anillo menos la mitad que se va a leer, menos la trama que el DMA está
 * pisando ahora. MIC_ATRASO_TOPE existe sólo para romperlo en el test. */
#ifdef MIC_ATRASO_TOPE
#define MIC__ATRASO_MAX(anillo, n)  (MIC_ATRASO_TOPE)
#else
#define MIC__ATRASO_MAX(anillo, n)  ((anillo) - (n) - 1u)
#endif

/* Sólo para el test: volver a leer el DMA en cada mitad, que es justo lo que
 * este módulo existe para no hacer; y no descontar el atraso del ADC. */
#ifndef MIC_SIEMPRE_RELEE
#define MIC_SIEMPRE_RELEE  0
#endif
#ifndef MIC_IGNORA_ATRASO
#define MIC_IGNORA_ATRASO  0
#endif

typedef struct {
  uint32_t anillo;       /* tramas del anillo */
  uint32_t fin;          /* trama siguiente a la última que corresponde a la mitad en curso */
  uint8_t  enganchado;
  uint16_t reenganches;  /* telemetría: sin contar el primero */
} mic_sync_t;

static inline void mic_sync_init(mic_sync_t *s, uint32_t anillo)
{
  s->anillo = anillo; s->fin = 0; s->enganchado = 0; s->reenganches = 0;
}

/** Una mitad del ADC de n muestras. `pos` es la trama que el DMA del micrófono
 *  va a escribir ahora, en [0, anillo); `atraso_adc`, cuántas tramas de la mitad
 *  SIGUIENTE lleva ya escritas el DMA del ADC (lo tarde que se está procesando
 *  ésta). Devuelve la trama donde empiezan las n tramas del micrófono que van
 *  con esta mitad (el índice ya está en el anillo). */
static inline uint32_t mic_sync_paso(mic_sync_t *s, uint32_t pos, uint32_t n,
                                     uint32_t atraso_adc)
{
  const uint32_t A = s->anillo;
  if (s->enganchado) {
    s->fin = (s->fin + n) % A;
    /* Cuántas tramas lleva escritas el DMA después de `fin`. Si el DMA no llegó
     * (se reinició, o algo raro), esto da un número cerca de A. */
    uint32_t atraso = (pos + A - s->fin) % A;
    if (atraso > MIC__ATRASO_MAX(A, n) || MIC_SIEMPRE_RELEE) {
      s->enganchado = 0;
      if (s->reenganches < 0xFFFFu) s->reenganches++;
    }
  }
  if (!s->enganchado) {
    if (MIC_IGNORA_ATRASO || atraso_adc >= A) atraso_adc = 0;
    s->fin = (pos + 2u * A - atraso_adc - MIC_MARGEN) % A;
    s->enganchado = 1;
  }
  return (s->fin + A - n) % A;
}

#endif /* __MIC_SYNC_H */
