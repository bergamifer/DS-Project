/**
 * @file tests/test_mic_sync.c
 * @brief Test de host del alineado micrófono ↔ ADC (Core/Inc/mic_sync.h).
 *
 * Simula los dos DMA con el mismo reloj (como el PLL3 de verdad): el ADC
 * termina una mitad cada n tramas y su interrupción llega con un atraso
 * variable; el DMA del micrófono escribe en un anillo con una fase cualquiera.
 * En cada mitad se revisa, contra la historia verdadera del DMA:
 *
 *   1. SEGURIDAD: las n tramas que el módulo manda leer ya están escritas y
 *      todavía no fueron pisadas.
 *   2. CONSTANCIA: el desfasaje entre lo que se lee y lo que el ADC capturó en
 *      la misma mitad es el mismo en toda la corrida (salvo un re-enganche
 *      legítimo). Es lo que hace comparables dos capturas.
 *   3. Un atraso normal de la interrupción no re-engancha; un DMA reiniciado sí.
 *
 *   4. Entre arranques, con el lazo principal llegando hasta 3 ms tarde, el
 *      desfasaje cambia a lo sumo en una trama.
 *
 * Mutantes: -DMIC_MARGEN=0u, -DMIC_ATRASO_TOPE=8u, -DMIC_SIEMPRE_RELEE=1,
 * -DMIC_IGNORA_ATRASO=1.
 */

#include <stdio.h>
#include <stdint.h>
#include "../Core/Inc/mic_sync.h"

/* Requisitos propios, no las macros del código. */
#define ANILLO   2048u
#define N        480u
#define TRAMA    1000LL          /* unidades de tiempo por trama (1 trama = 20,8 µs) */
#define LAT_MAX  240LL           /* 5 µs de atraso normal de la interrupción */

static int fallas = 0;
#define CHECK(cond, ...) do { if (!(cond)) { if (fallas < 12) { \
    printf("  FALLA %s:%d: ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } fallas++; } } while (0)

static uint32_t semilla = 12345u;
static uint32_t azar(uint32_t m) { semilla = semilla * 1103515245u + 12345u; return (semilla >> 8) % m; }

/* Tramas completas del micrófono en el instante t (fase: cuándo empezó la 0). */
static long long escritas(long long t, long long fase) { return t < fase ? 0 : (t - fase) / TRAMA; }

typedef struct {
  long long fase;        /* fase del micrófono respecto del ADC */
  long long reinicio;    /* si > 0: el DMA del micrófono se reinicia en ese instante */
  int       con_atrasos; /* interrupciones del ADC muy atrasadas, de a ratos */
  int       lat_patron;  /* 0 azar; 1 la primera con atraso máximo y después mínimo */
  long long lat_primera; /* si > 0: atraso de la primera mitad (el arranque) */
} escenario_t;

static long long ultimo_desfase;

/* Devuelve cuántos re-enganches hubo. */
static int correr(const char *nombre, const escenario_t *e, int mitades)
{
  mic_sync_t s; mic_sync_init(&s, ANILLO);
  long long desfase = 0; int con_desfase = 0;
  int falla_antes = fallas;
  for (int k = 1; k <= mitades; k++) {
    long long t_fin = (long long)k * N * TRAMA;        /* el ADC cerró la mitad k */
    long long lat;
    if (e->lat_patron == 1) lat = (k == 1) ? LAT_MAX : 0;
    else lat = azar((uint32_t)LAT_MAX + 1);
    if (e->con_atrasos && k % 37 == 0) lat = 720LL * TRAMA;   /* 15 ms (EEPROM) */
    if (k == 1 && e->lat_primera > 0) lat = e->lat_primera;
    long long t_isr = t_fin + lat;

    /* El DMA del micrófono: si se reinició, cuenta desde el reinicio. */
    long long fase = e->fase, base = 0;
    if (e->reinicio > 0 && t_isr >= e->reinicio) { fase = e->reinicio + 333; base = 0; }
    long long W = escritas(t_isr, fase) + base;
    uint32_t pos = (uint32_t)(W % ANILLO);

    uint16_t re_antes = s.reenganches;
    /* Lo que el DMA del ADC escribió de la mitad siguiente (fase del ADC = 0). */
    uint32_t atraso_adc = (uint32_t)(lat / TRAMA);
    uint32_t ini = mic_sync_paso(&s, pos, N, atraso_adc);
    uint32_t fin = (ini + N) % ANILLO;

    /* La trama absoluta que corresponde a `fin`: la congruente más cercana por
     * debajo de W + ANILLO/2. */
    long long fin_abs = W - (long long)((pos + ANILLO - fin) % ANILLO);
    if ((long long)((pos + ANILLO - fin) % ANILLO) > ANILLO / 2) fin_abs += ANILLO;

    CHECK(fin_abs <= W, "%s, mitad %d: lee la trama %lld y el DMA escribió hasta %lld",
          nombre, k, fin_abs - 1, W - 1);
    CHECK(fin_abs - (long long)N > W - (long long)ANILLO,
          "%s, mitad %d: lee tramas ya pisadas (desde %lld, el DMA va por %lld)",
          nombre, k, fin_abs - N, W);

    /* Constancia, sólo antes de un reinicio del DMA. */
    if (e->reinicio == 0 || t_isr < e->reinicio) {
      long long G = escritas(t_fin, e->fase);          /* lo que el ADC "vio" */
      long long d = G - fin_abs;
      if (!con_desfase) { desfase = d; con_desfase = 1; }
      CHECK(d == desfase, "%s, mitad %d: el desfasaje cambió de %lld a %lld tramas",
            nombre, k, desfase, d);
      CHECK(s.reenganches == re_antes, "%s, mitad %d: re-enganchó sin motivo", nombre, k);
    }
  }
  ultimo_desfase = desfase;
  printf("  %-40s %s (re-enganches: %u)\n", nombre, fallas == falla_antes ? "ok" : "FALLA",
         (unsigned)s.reenganches);
  return s.reenganches;
}

int main(void)
{
  printf("mic_sync:\n");
  for (int f = 0; f < 20; f++) {
    escenario_t e = { .fase = (long long)azar(1000), .reinicio = 0, .con_atrasos = 0, .lat_patron = 0 };
    char nom[64]; snprintf(nom, sizeof nom, "fase %lld, atraso al azar", e.fase);
    correr(nom, &e, 3000);
  }
  /* El caso que rompe un margen de 0: engancha con el máximo atraso y después
   * las interrupciones llegan sin atraso. Se barre la fase, que es lo que decide
   * si la lectura cae justo en el borde de una trama. */
  for (long long fase = 0; fase < 1000; fase += 50) {
    escenario_t e = { .fase = fase, .lat_patron = 1 };
    char nom[64]; snprintf(nom, sizeof nom, "fase %lld, engancha tarde", fase);
    correr(nom, &e, 50);
  }
  /* Arranques: el lazo principal procesa la primera mitad hasta 3 ms tarde. */
  {
    long long dmin = 1 << 30, dmax = -(1 << 30);
    for (int b = 0; b < 40; b++) {
      escenario_t e = { .fase = (long long)azar(1000), .lat_primera = 1 + (long long)azar(144 * TRAMA) };
      char nom[64]; snprintf(nom, sizeof nom, "arranque %d, primera %lld µs tarde", b, e.lat_primera * 20833 / 1000000);
      correr(nom, &e, 200);
      if (ultimo_desfase < dmin) dmin = ultimo_desfase;
      if (ultimo_desfase > dmax) dmax = ultimo_desfase;
    }
    CHECK(dmax - dmin <= 1, "entre arranques el desfasaje varió de %lld a %lld tramas", dmin, dmax);
  }
  {
    escenario_t e = { .fase = 417, .con_atrasos = 1 };
    correr("interrupciones atrasadas 15 ms", &e, 3000);
  }
  {
    escenario_t e = { .fase = 100, .reinicio = 500LL * N * TRAMA + 77 };
    int r = correr("el DMA del micrófono se reinicia", &e, 1000);
    CHECK(r >= 1, "con el DMA reiniciado tenía que re-enganchar");
  }
  if (fallas) { printf("✗ %d fallas\n", fallas); return 1; }
  printf("✓ mic_sync\n");
  return 0;
}
