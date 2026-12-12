# Trading Bot 4

Prueba inicial de investigación en BTC/EUR y ETH/EUR, al contado y sin apalancamiento. La rama del Bot 4 conserva el motor de cartera del Bot 3. No se conecta a cuentas ni envía alertas.

## Regla congelada antes del replay

- Fuente pública Bitvavo. Velas diarias desde enero de 2020 para inicializar indicadores. Solo se evaluarán entradas entre el 11 de agosto de 2020 y el 9 de octubre de 2023 UTC. El tramo posterior queda reservado.
- Cruce del cierre semanal UTC por encima de su SMA de 40 semanas para entrar en la apertura del lunes. Salida en la siguiente apertura semanal tras cerrar por debajo de la media. Stop fijo a tres ATR diarios de 14 velas, medido desde el cierre de la señal. Un salto por debajo del stop se liquida a la apertura si ya había posición. Si el primer precio no permite respetar el stop, se descarta la entrada. Tras un stop se espera un nuevo cruce.
- Cartera virtual de USD 1.000, precios EUR expresados en USD a una paridad de investigación fija de 1,12 USD/EUR. La tasa fija es una unidad de cálculo y no representa una conversión ejecutada. Sin apalancamiento. El riesgo al stop incluye costes. Se usan el nivel de riesgo de puntuación 85 (0,5%) y los topes de 1% por orden y 3% agregado. Se aplica el mínimo nominal de EUR 5.
- Comisión publicada del 0,25% por lado. Escenarios de fricción adicional de 10 y 30 puntos básicos por lado que cubren conjuntamente spread y deslizamiento como supuestos. Las posiciones pendientes se liquidan al cierre del último día de cada tramo para reconciliar la cartera.
- Se informa como referencia una cartera pasiva 50/50 de los dos pares, con los mismos costes por lado y sin rebalanceo. La comparación es descriptiva porque la exposición y el riesgo son diferentes.
- Para pasar a la fase siguiente, se requieren al menos 30 operaciones cerradas entre las dos mitades de desarrollo y patrimonio final superior al inicial en las dos mitades con 30 puntos básicos adicionales por lado. El punto medio se fija por calendario UTC, sin elegirlo por rendimiento. Si falla, se detiene esta hipótesis sin modificar sus parámetros ni abrir validación.
