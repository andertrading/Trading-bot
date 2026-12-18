# Trading Bot 4 · Rebalanceo por bandas

## Protocolo congelado antes del replay

**Hipótesis.** Vender parte del activo que más se ha encarecido y comprar
el otro solo tras una desviación amplia podría mejorar el resultado neto
frente a mantener los dos activos. La regla regula el peso relativo entre
activos, sin filtro de tendencia.

- Universo fijo de IUSQ (renta variable global) y EUNA (bonos globales
  cubiertos a EUR), en Xetra, sin apalancamiento. EUR 892,86 iniciales,
  equivalentes a USD 1.000 a la paridad de investigación. Usar
  participaciones enteras y contabilizar el remanente en efectivo sin
  interés. Los dos ETF son de acumulación.
- Cada tramo empieza desde cero. En la primera apertura, comprar por
  separado el máximo número entero de participaciones que quepa en
  EUR 446,43 por activo, después del coste de entrada. Combinar en la
  cuenta los sobrantes. La referencia pasiva compra las mismas cantidades
  en la misma sesión y mantiene hasta el cierre de tramo.
- En el último cierre de cada mes completo, calcular el peso de IUSQ
  sobre el valor conjunto de los dos ETF, excluyendo el efectivo.
  Solo ordenar un rebalanceo si el peso es inferior al 40% o superior al
  60%. Fijar las cantidades objetivo al cierre como el entero inferior
  del 50% del patrimonio total (incluido efectivo) dividido por el precio
  de cierre de cada ETF.
- Simular la ejecución en la siguiente apertura. Vender primero los
  excesos sobre la cantidad objetivo y comprar después las participaciones
  que falten. Si el coste de los objetivos de compra supera el efectivo
  disponible, priorizar el ETF más infraponderado según el cierre de
  señal (IUSQ primero ante empate), y reducir las compras a los lotes
  enteros que permita el saldo neto tras las ventas. No elevar la
  cantidad objetivo usando la apertura ni emitir orden cuando el
  tamaño ejecutable sea cero. Si una venta no cubre su propio coste,
  omitirla. Contar como evento de rebalanceo solo una señal que genere
  al menos una orden ejecutada.
- Usar aperturas y cierres por participación reportados por el proveedor,
  sin acumular una segunda vez el TER o el ingreso ya incluido en los dos
  fondos. Este es un ensayo de exposición de cartera; sus aperturas
  diarias aproximan la ejecución y no certifican el spread ni los límites de
  riesgo operativo por orden.
- Coste de estrés por orden en ambos sentidos: 0,05% con mínimo EUR 1,25,
  EUR 0,90 de plaza, EUR 0,02 más 0,0008% de compensación y fricción
  adicional de 10 puntos básicos sobre el nominal. Aplicar el mismo
  coste a la regla y a la referencia, incluidas compras iniciales y
  liquidación al cierre final. Medir patrimonio a cierre diario y
  caída máxima incluyendo patrimonio inicial y liquidación.
- Tramos fijos: 1-ene-2019 a 31-dic-2020 y 1-ene-2021 a 9-oct-2023.
  Una decisión del último mes parcial que necesitaría una apertura
  fuera del tramo no se simula. El histórico desde el 10-oct-2023
  queda reservado.
- Para avanzar, en cada tramo la regla debe ejecutar al menos un evento
  de rebalanceo, superar el patrimonio final neto de la referencia y
  presentar una caída máxima igual o menor que la de la referencia.
  Si falla algún requisito, se detiene la hipótesis sin ajustar bandas,
  fechas ni costes. Registrar eventos y órdenes por separado.

Fuentes y verificación de lotes en [ETF_FEASIBILITY.md](ETF_FEASIBILITY.md).

## Resultado en desarrollo

```bash
python -m trading_bot_4.etf_band_rebalance etf-archive
```

El comando usa las respuestas de Yahoo para IUSQ y EUNA indicadas en la
guía de viabilidad y emite sus huellas SHA-256.

| Tramo | Rebalanceos ejecutados | Patrimonio neto final, regla / pasiva | Caída máxima, regla / pasiva |
| --- | ---: | ---: | ---: |
| 2019–2020 | 0 | EUR 1.078,04 / EUR 1.078,04 | 19,19% / 19,19% |
| 2021–9 oct 2023 | 0 | EUR 903,87 / EUR 903,87 | 13,84% / 13,84% |

Cada cartera pagó cuatro órdenes de entrada y liquidación por tramo. No
hubo rebalanceos y las carteras terminaron con el mismo patrimonio neto.
La decisión fue `STOP_HYPOTHESIS` según la puerta fijada antes del replay.
No se modifican las bandas y no se abre el tramo reservado.
