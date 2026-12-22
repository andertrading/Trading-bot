# Trading Bot 4

Prueba inicial de investigación en BTC/EUR y ETH/EUR, al contado y sin apalancamiento. La rama del Bot 4 conserva el motor de cartera del Bot 3. No se conecta a cuentas ni envía alertas.

## Regla congelada antes del replay

- Fuente pública Bitvavo. Velas diarias desde enero de 2020 para inicializar indicadores. Solo se evaluarán entradas entre el 11 de agosto de 2020 y el 9 de octubre de 2023 UTC. El tramo posterior queda reservado.
- Cruce del cierre semanal UTC por encima de su SMA de 40 semanas para entrar en la apertura del lunes. Salida en la siguiente apertura semanal tras cerrar por debajo de la media. Stop fijo a tres ATR diarios de 14 velas, medido desde el cierre de la señal. Un salto por debajo del stop se liquida a la apertura si ya había posición. Si el primer precio no permite respetar el stop, se descarta la entrada. Tras un stop se espera un nuevo cruce.
- Cartera virtual de USD 1.000, precios EUR expresados en USD a una paridad de investigación fija de 1,12 USD/EUR. La tasa fija es una unidad de cálculo y no representa una conversión ejecutada. Sin apalancamiento. El riesgo al stop incluye costes. Se usan el nivel de riesgo de puntuación 85 (0,5%) y los topes de 1% por orden y 3% agregado. Se aplica el mínimo nominal de EUR 5.
- Comisión publicada del 0,25% por lado. Escenarios de fricción adicional de 10 y 30 puntos básicos por lado que cubren conjuntamente spread y deslizamiento como supuestos. Las posiciones pendientes se liquidan al cierre del último día de cada tramo para reconciliar la cartera.
- Se informa como referencia una cartera pasiva 50/50 de los dos pares, con los mismos costes por lado y sin rebalanceo. La comparación es descriptiva porque la exposición y el riesgo son diferentes.
- Para pasar a la fase siguiente, se requieren al menos 30 operaciones cerradas entre las dos mitades de desarrollo y patrimonio final superior al inicial en las dos mitades con 30 puntos básicos adicionales por lado. El punto medio se fija por calendario UTC, sin elegirlo por rendimiento. Si falla, se detiene esta hipótesis sin modificar sus parámetros ni abrir validación.

## Resultado de la primera prueba

```sh
python -m trading_bot_4.development development.json
```

El replay devuelve un JSON con las huellas SHA-256 de las series utilizadas, los costes supuestos y la decisión. Con 30 puntos básicos de fricción adicional por lado, la primera mitad perdió USD 1,27 en dos operaciones y la segunda perdió USD 24,60 en seis operaciones. La decisión fue `STOP_HYPOTHESIS`. Con 10 puntos básicos adicionales, ambas mitades también perdieron. La prueba se queda en desarrollo y no se cambia la regla.

La cartera pasiva terminó en USD 5.217,01 y USD 672,27 en las respectivas mitades del escenario de 30 puntos básicos. Su exposición fue muy distinta. El resultado del simulador mide equity realizado e incluye los cierres de fin de tramo. No acredita deslizamiento histórico real, profundidad del mercado ni la comisión aplicable a una cuenta concreta.

## Medición del coste de ejecución

`python -m trading_bot_4.book_costs` consulta una instantánea pública por par.
Simula comprar €100 y €200 y vender las mismas unidades en ese libro,
incluyendo el 0,25% taker sobre el importe de cada lado. El nominal excluye
la comisión de entrada. La simulación usa cantidades continuas y el libro
visible en un instante, sin modelar latencia ni redondeo del exchange.

La muestra del 12 de diciembre de 2026 a las 03:25 UTC dio 50,23 puntos
básicos de ida y vuelta en BTC-EUR y 51,04 en ETH-EUR, en ambos tamaños.
La comisión explica casi todo el coste de esta muestra. Mantener el
escenario de estrés hasta contar con observaciones en distintos horarios
y condiciones de liquidez. Conservar el tramo final reservado.

### Archivo de muestras y cobertura

Guardar el libro público completo permite recalcular los costes sin consultar la
API otra vez. Desde la raíz del repositorio:

```bash
python -m trading_bot_4.book_costs --save "trading_bot_4/book_samples/$(date -u +%Y%m%dT%H%M%SZ).json"
python -m trading_bot_4.book_costs --summary trading_bot_4/book_samples/*.json
```

El resumen informa mínimo, mediana, máximo y número de horas UTC distintas.
El campo `coverage_utc` cuenta las muestras por franja y tipo de día en UTC.
Un cero marca una combinación pendiente de observar, por mercado y tamaño.
Antes de reconsiderar el supuesto de costes, recoger muestras en tres franjas
horarias (00–08, 08–16 y 16–24 UTC), tanto entre semana como en fin de semana.
Esta cobertura exploratoria sirve para detectar variación del libro visible.
La latencia y los movimientos entre entrada y salida siguen fuera de la medición.

El primer archivo reproducible, del 12 de diciembre de 2026 a las 04:28 en
España peninsular, dio 50,74 y 50,94 puntos básicos para BTC-EUR (100 y 200 EUR)
y 50,07 para ambos tamaños en ETH-EUR. La lectura anterior cae en la misma hora,
así que estas observaciones no justifican reducir el coste de estrés.

### Recogida horaria

En Linux, `bash trading_bot_4/collect_hourly.sh DIRECTORIO` toma una muestra
al arrancar y otra al inicio de cada hora UTC durante un máximo de siete
días. Cada captura publica un archivo por hora con los dos libros públicos.
Tras una interrupción puede retomarse usando el mismo directorio. Las horas
perdidas quedan visibles en el archivo y no se rellenan con datos posteriores.
La continuidad depende de que el equipo que ejecuta el proceso siga activo.

Para analizar el archivo local junto con las muestras del repositorio:

```bash
python -m trading_bot_4.book_costs --summary trading_bot_4/book_samples/*.json DIRECTORIO/*.json
```

## Segunda hipótesis congelada antes del replay

La hipótesis es que una ruptura diaria con volumen puede capturar movimientos
de varios días en BTC/EUR y ETH/EUR que compensen el coste de ida y vuelta.

- Entrada larga si el cierre diario supera estrictamente el máximo de las 20
  velas previas y el volumen del día alcanza 1,5 veces la mediana de esas 20
  velas. La orden se simula a la siguiente apertura UTC.
- Stop fijo al cierre de señal menos tres ATR diarios de 14 velas. Si el stop
  queda fuera del intervalo entre cero y la apertura, se descarta la entrada.
  Para una posición abierta, un salto a través del stop se liquida a la apertura.
- Salida en la siguiente apertura si el cierre diario cae estrictamente por
  debajo del mínimo de las 10 velas previas. Una señal de entrada mientras hay
  posición se ignora. Se aplica el cierre de fin de tramo del motor.
- Mismos datos, fechas, riesgo, costes, referencia pasiva y puerta de 30
  operaciones con beneficio neto en ambas mitades bajo estrés que en la primera
  hipótesis. Si falla, se cierra sin ajustar periodos ni volumen. El histórico
  reservado queda fuera del replay.

### Resultado de la segunda prueba

```sh
python -m trading_bot_4.development --volume-breakout breakout.json
```

Con 30 puntos básicos de fricción adicional por lado, las dos mitades
sumaron 30 operaciones. La primera ganó USD 297,55 netos en 14 operaciones.
La segunda perdió USD 10,50 netos en 16 operaciones y ya perdía USD 2,83 antes
de costes sobre esas mismas posiciones. Los factores de beneficio fueron
8,01 y 0,73. La caída máxima de patrimonio realizado fue 1,53% y 2,13%,
respectivamente, sin salidas por salto a través del stop. Con 10 puntos
básicos adicionales, la segunda mitad también perdió (USD 7,65 netos).
Decisión `STOP_HYPOTHESIS`. No se abre el tramo reservado.

El campo `trade_attribution` audita las posiciones aceptadas por el motor.
En la primera mitad bajo estrés, BTC aportó USD 199,77 y ETH USD 97,78.
La mediana de la operación fue negativa en ambos pares (USD −3,54 y −1,87).
La mejor operación ganó USD 213,23. Las tres mejores concentraron el 96,43%
de la suma de ganancias de las operaciones ganadoras. En la segunda mitad
ambos pares perdieron (USD −10,13 en BTC y −0,36 en ETH). Esta descomposición
es descriptiva y mantiene los tamaños reales del replay. La decisión
`STOP_HYPOTHESIS` se mantiene.

## Tercera hipótesis congelada antes del replay

Reversión tras una caída diaria brusca dentro de una tendencia alcista.
Solo BTC/EUR y ETH/EUR, en largo al contado.

- Señal al cierre si el precio sigue estrictamente por encima de la SMA de 200
  cierres diarios y cae al menos dos ATR(14) en unidades de cotización EUR respecto
  al cierre previo, usando el ATR disponible al cierre previo.
- Entrada en la siguiente apertura UTC. Stop fijo a dos ATR(14) desde el
  cierre de señal, usando el ATR previo a la caída. Se descarta la entrada
  si la apertura queda en o por debajo del stop o el stop no es positivo.
- Salida a la apertura siete días después de la entrada, o antes por stop.
  Se aplica el tratamiento de saltos y cierre de fin de tramo del motor.
- Se mantienen los periodos de desarrollo, capital, riesgo y ambos escenarios
  de costes. La puerta exige 30 operaciones o más en total y beneficio neto
  positivo en cada mitad bajo estrés, incluso al restar a cada mitad su mejor
  operación ganadora. La resta se hace sobre las posiciones ya simuladas,
  sin reasignar tamaños. Si falla, se cierra sin ajustar la regla.

### Resultado de la tercera prueba

```sh
python -m trading_bot_4.development --shock-reversal reversal.json
```

Bajo estrés, la primera mitad perdió USD 1,92 netos en siete operaciones.
La segunda perdió USD 5,00 en una operación y USD 4,35 antes de costes
sobre esa misma posición. El saldo sin la mejor ganadora fue USD −4,29 y
USD −5,00, respectivamente. Con 10 puntos básicos adicionales por lado,
las pérdidas netas fueron USD 0,95 y USD 5,00. No hubo salidas por salto a
través del stop bajo estrés.

Decisión `STOP_HYPOTHESIS`. La regla falló por tamaño de muestra y resultado
neto en ambos tramos. El tramo final reservado sigue sin utilizarse.

## Dependencia entre BTC y ETH

`python -m trading_bot_4.universe_diagnostics` mide la correlación y la
coincidencia de caídas de los dos pares únicamente en desarrollo. En 1.155
sesiones diarias, la correlación de retornos fue 0,797 (0,759 y 0,873 en
las dos mitades) y ambos retornos tuvieron el mismo signo el 82,6% de los
días. En 82 de los 116 peores días de BTC, ETH también estuvo en su propio
peor decil. Los deciles se calculan dentro de cada tramo. Es un diagnóstico
de exposición común, sin inferir un tamaño de muestra efectivo para las
operaciones de una estrategia.

Con tres hipótesis descartadas y evidencia tan dependiente entre pares,
se pausa la búsqueda de nuevas reglas sobre este universo. Se continúa la
medición de costes. La siguiente vía de investigación es comprobar un
universo con motores de retorno distintos y evaluar, antes de probar reglas,
la disponibilidad de histórico con ajustes corporativos cuando procedan,
la cobertura de regímenes, los costes al tamaño simulado y la posibilidad
de separar desarrollo de una prueba cronológica reservada.

## Universo alternativo de ETF UCITS

El [estudio de viabilidad](ETF_FEASIBILITY.md) documenta la comprobación
de instrumentos, histórico de desarrollo y costes orientativos de IBKR
para una prueba mensual con SPYI y EUNA.

## Señales públicas como fuente de hipótesis

La [auditoría exploratoria de Telegram](TELEGRAM_SIGNAL_AUDIT.md) contrastó
niveles y precios independientes. Las muestras revisadas no justificaron
incorporar una regla externa a Trading Bot 4.

## Rebalanceo de dos ETF

El [protocolo de rebalanceo por bandas](ETF_BAND_REBALANCE.md) fija
antes del replay una prueba con IUSQ/EUNA y lotes enteros.

## Exposición alternativa a oro

La [comprobación de oro cotizado](GOLD_FEASIBILITY.md) documenta la
cobertura, el contraste de cierres y el coste de custodia pendiente.

### Primer bloque del recolector horario

El 12 de diciembre de 2026 se archivaron nueve capturas horarias del
recolector. Junto con la captura inicial, hay diez muestras por mercado
en nueve horas distintas, desde las 04:28 hasta las 12:00 en España
peninsular. La cobertura pasa a dos de seis combinaciones, ambas en fin
de semana (00–08 y 08–16 UTC). El coste observado de ida y vuelta,
incluyendo la comisión taker modelada y los dos lados del libro, estuvo
entre 50,23 y 51,08 puntos básicos en BTC/EUR y entre 50,07 y 51,98 en
ETH/EUR, considerando 100 y 200 EUR.

Sigue siendo una muestra de un solo sábado. Se conserva el escenario de
estrés y esta recogida no reabre las reglas cripto descartadas.

Se recuperaron seis muestras adicionales del mismo sábado, de 16:00 a
21:00 UTC. El archivo ahora contiene 16 muestras por mercado y cubre
las tres franjas de fin de semana. Las tres franjas laborables siguen
sin cobertura archivada. El recolector ya no estaba activo al comprobarlo.
Se mantienen los supuestos de estrés.

El 15 de diciembre a las 02:35 en España peninsular se archivó la primera
muestra laborable (00–08 UTC). El coste simulado de ida y vuelta fue de
50,24 puntos básicos en BTC/EUR y 50,93 en ETH/EUR, tanto para EUR 100
como para EUR 200. El archivo pasa a 17 muestras por mercado y cuatro de
seis franjas. Quedan pendientes las franjas laborables 08–16 y 16–24 UTC.
Una sola observación laborable no cambia el supuesto de estrés.

El 15 de diciembre se añadió la franja laborable 16–24 UTC. La nueva
captura de las 17:05 CET dio 50,72 puntos básicos en BTC/EUR y 50,47 en
ETH/EUR en ambos tamaños. Hay 18 muestras por mercado y cinco de seis
franjas cubiertas. Falta la franja laborable 08–16 UTC.

El 21 de diciembre a las 10:52 CET se cubrió la franja laborable 08–16 UTC
que faltaba. La ida y vuelta simulada dio 50,24 puntos básicos en BTC/EUR
y 50,07 en ETH/EUR en ambos tamaños. El archivo cubre las seis franjas
con 19 muestras por mercado. La cobertura laborable consta de una
observación por franja, por lo que se mantiene el supuesto de estrés.
