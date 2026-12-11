# Caja del array de parlantes (2 × 16) — planos para el carpintero

**[planos_carpintero.pdf](planos_carpintero.pdf)** es lo que se le entrega al carpintero:

| Hoja | Qué tiene |
|---|---|
| 1 | Lista de cortes: 7 piezas en 5 tipos (A–E), medidas finales, cantidad, m² de fenólico |
| 2–7 | Una hoja por tipo de pieza, con agujeros, calados y rebajes acotados. La hoja 3 es el detalle ampliado de un calado del frente (los 32 son iguales) |
| 8 | Ensamble: isométrica y tres vistas acotadas |
| 9 | Posición de cada pieza dentro del conjunto |

En `dxf/` hay un DXF por tipo de pieza, en mm, con una capa por profundidad
(`Z0`, `Z4_5`, `Z5`, `Z10`, `Z12`, medidas desde la cara de los rebajes), para
el que corte con CNC o haga plantillas.

## De dónde sale

El modelo es **Array parlantes longitudinal 2x16** en Fusion 360. El mecanismo
tiene dos pasos, porque Fusion no deja crear planos acotados desde un script:

1. **Dentro de Fusion** corre el script `tools/fusion/ListaCortes/` (se copia a
   `~/Library/Application Support/Autodesk/Autodesk Fusion 360/API/Scripts/` y se
   ejecuta con Shift+S → ListaCortes → Ejecutar). Recorre los cuerpos visibles y
   deja en `datos/cuerpos.json` cada arista (puntos, centro y radio de los
   círculos) y cada cara plana, más capturas del modelo.
2. **Fuera de Fusion**, `tools/planos_carpintero.py` lee ese JSON y dibuja el PDF:

```bash
python3 tools/planos_carpintero.py hardware/mueble/datos/cuerpos.json \
    -o hardware/mueble/planos_carpintero.pdf --material Fenólico --dxf hardware/mueble/dxf
```

Cómo interpreta la geometría, para saber cuándo desconfiar:

- **Medida de corte** = la caja más chica alineada con las caras de la pieza.
  El espesor es la dirección perpendicular a la cara plana más grande.
- **Agujero** = un círculo completo; la profundidad sale de dónde están sus dos
  bordes (si hay uno solo, la punta es cónica).
- **Calado oblongo** = dos medias circunferencias de igual radio enfrentadas.
- **Rebaje** = una cara plana paralela a la cara principal, a media profundidad.
- Las profundidades se miden desde la **cara de los rebajes**, que es también la
  cara desde la que se dibuja cada pieza. En el frente es la cara interior: el
  dibujo de la pieza A es el espejo de lo que se ve desde afuera.
- En Fusion todas las piezas tienen el material por defecto ("Steel"); el
  `--material Fenólico` lo reemplaza. Si algún día se asignan materiales en
  Fusion, se respetan.

## Lo que el modelo dice y conviene confirmar antes de cortar

- **El separador interno (D) mide 6 mm** en el modelo; el resto, 12 mm.
- **Los agujeros de Ø3 de los cuatro laterales atraviesan los 70 mm** de ancho:
  continúan los 28 pasantes del frente y de la placa trasera. Puede ser una
  varilla roscada M3 de lado a lado, o un "cortar todo" del modelo cuando la
  intención es un tornillo con agujero guía. Decide quien arma.
