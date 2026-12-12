# Seguimiento de Trading Bot 3.0

## Evidencia al 10 de diciembre de 2026

- `main` auditado en `17c253a31d811e8e90977b149bd8ba1b4129fd7a`. El [backtest #107](https://github.com/andertrading/Trading-bot/actions/runs/48434548347) terminó correctamente. Se verificó el SHA-256 del artefacto `16348908732` y la coherencia de las tasas binarias exportadas.
- El perfil del backtest contiene 10 de 10 series diarias del universo core. La cobertura histórica de 24 combinaciones mencionada en el traspaso no equivale a admisión en este backtest. CNDX y CSPX permanecen fuera del core diario de esta evaluación por las limitaciones documentadas en [el análisis de proveedores de ETF](ETF_PROVIDER_OVERLAP_FINDINGS.md). Las series de 15m requieren su propia aceptación.
- El [PR #328](https://github.com/andertrading/Trading-bot/pull/328) acredita el ajuste por splits de cinco acciones en Twelve Data. La evidencia de ajuste histórico no acredita costes ni precios de ejecución.
- La suite base pasó 1.213 pruebas y 237 subpruebas. El [endpoint de salud en Render](https://trading-bot-kjm4.onrender.com/health) respondió `healthy`, `PAPER_ONLY` y `telegram_alerts_enabled: true`. El indicador de Telegram confirma configuración declarada. La entrega efectiva y el ciclo de vida de mensajes requieren evidencia aparte.

## Recuperación de diagnósticos de spread

De 19 capturas exitosas revisadas en GitHub se recuperaron cuatro resúmenes con detalle por activo. Esos registros se capturaron entre el 10 de diciembre de 2026 a las 00:50 y el 11 de diciembre a las 01:55, hora de Madrid. Cada cripto tuvo cuatro observaciones recientes. Las observaciones de acciones recuperadas se tomaron fuera de su sesión regular. Son recuentos de capturas disponibles, sin deduplicar cotizaciones, y no completan la muestra para estimar spread por sesión.

El workflow conserva durante siete días el JSON depurado que ya muestra en el log. El archivo ayuda a reconstruir la cobertura sin volver a consultar eToro. El análisis de spread con timestamps de cotización y cruces bid/ask sigue usando el registro de Upstash. La comisión de cierre y el historial de precios ejecutables siguen pendientes en [la incidencia #222](https://github.com/andertrading/Trading-bot/issues/222).

El [informe de solo lectura](https://github.com/andertrading/Trading-bot/actions/runs/48690674829) recuperó desde Upstash las 19 capturas completas sin consultar eToro. Se verificó el SHA-256 del artefacto `16476716913`. AAPL, MSFT, NVDA, TSLA y TTWO aportaron cuatro cotizaciones únicas por activo dentro de sesión regular. Sus medianas de spread oscilaron entre 1,45 y 9,95 pb. Cripto aportó entre 14 y 19 cotizaciones únicas por activo. Ningún activo alcanzó el umbral de 100 muestras en su sesión pertinente. El informe de alineación leyó las mismas 19 capturas y encontró cero señales almacenadas que cruzar. La muestra sirve para medir cobertura y todavía no confirma el coste de ejecución.

Las ejecuciones posteriores fijan una única hora de corte para el informe de spread y el de alineación con señales. Los JSON incluyen los dos límites de la consulta. Así, una captura con un timestamp posterior al corte queda fuera de ambos informes aunque entre en Upstash mientras se están generando.

La [verificación en GitHub](https://github.com/andertrading/Trading-bot/actions/runs/48695358422) confirmó que ambos archivos usan la misma ventana de siete días, del 4 al 11 de diciembre de 2026 a las 02:05:41 UTC. Se comprobó el SHA-256 del ZIP y la coincidencia del recuento de 19 capturas. El informe de alineación registró cero señales. Para las 19 ejecuciones exitosas observadas, la separación mediana entre inicios fue de 93,7 minutos (rango de 54,5 a 134,3), frente al cron configurado cada 15 minutos. Esta medición describe la frecuencia observada en ese tramo y no permite predecir cuándo se alcanzarán 100 muestras por sesión.

La ventana predeterminada del informe manual se amplió de 30 a 60 días. Como referencia, las ventanas terminadas el 11 de diciembre de 2026 contienen 21 y 43 sesiones regulares de Nueva York, respectivamente. Al ritmo observado de 3,5–4 cotizaciones por sesión y activo, 30 días reunirían aproximadamente 74–84 muestras. Con 60 días habría margen para alcanzar 100 si el ritmo se sostiene. El cálculo usa solo dos sesiones observadas y no garantiza la cobertura futura. La ventana de 60 días cabe bajo la retención de 10.000 capturas aun con una captura cada 15 minutos. El cambio amplía la lectura del historial guardado y no cambia la frecuencia de captura.

Los dos informes exportan también la huella SHA-256 del contenido de las capturas leídas, independiente del orden. GitHub verifica la coincidencia de esa huella y de los límites temporales. Si difieren, la ejecución queda marcada como fallida para revisión.

## Cobertura archivada para investigar ETF

Se inspeccionó el artefacto `16235766006` del [replay de universo completo](https://github.com/andertrading/Trading-bot/actions/runs/48198667949) tras verificar el SHA-256. Los dos ETF, CNDX y CSPX, figuran como `MISSING` en cobertura diaria y `MISSING_HISTORY_BOUNDS` en el calendario. El ZIP no contiene sus series diarias. Por eso esta ejecución no amplía la cobertura del backtest #107. Se mantiene la exigencia de un histórico OHLC cuya calidad y correspondencia con el proveedor operativo estén comprobadas antes de probar una regla basada en ATR o en stops y objetivos. No se consultaron proveedores ni se leyeron resultados del período reservado.

## Cobertura de eToro en el tramo de desarrollo

Se comprobó el SHA-256 del archivo de velas `16400175973` del [workflow histórico de eToro](https://github.com/andertrading/Trading-bot/actions/runs/48532632143). Antes del corte de desarrollo del 10 de octubre de 2023, ninguna cripto ni CSPX tiene velas. CNDX tiene 218 velas y cada una de las cinco acciones tiene 224. Para la regla diaria actual, el replay requiere 220 velas para inicializar indicadores y reserva hasta 60 para resolver las salidas. Esa cobertura no alcanza para repetir la regla en eToro usando solo desarrollo.

El archivo contiene OHLC de gráfico, con sesiones esperadas ausentes y sin histórico bid/ask. Los datos posteriores al corte se dejaron fuera del replay y se conservan para el uso ya previsto. Esta comprobación solo usó metadatos y fechas, sin evaluar precios ni resultados del tramo reservado.

## Evidencia pendiente para PAPER

`python -m asset_economic_registry` agrupa los bloqueos por tipo y muestra qué activos afecta cada uno. En el registro actual, los 12 activos carecen de confirmación de comisión de ida y vuelta, tratamiento del spread, modelo histórico de spread y correspondencia con precios ejecutables. El mínimo no es un bloqueo del registro. La [captura de elegibilidad](https://github.com/andertrading/Trading-bot/actions/runs/45195086845) ya documenta USD 10 y cantidad fraccionaria para los 12 activos en el contexto observado.

### Comisión de cripto indicada por el asistente de eToro

Una captura facilitada el 11 de diciembre de 2026 del asistente de atención al cliente de eToro indica una comisión Bronze para compras manuales de cripto real x1 de BTC, ETH, SOL, XLM y XRP. Indica un 1% sobre el importe de apertura y un 1% sobre el valor de cierre. Para USD 100 al abrir y USD 110 al cerrar, el ejemplo de eToro es USD 1,00 y USD 1,10, respectivamente. La respuesta describe el spread como incorporado en los precios de compra y venta y separado de la comisión. La posible conversión es otro coste. No especifica un mínimo de comisión ni verifica el tramo mensual.

Se adopta el 1% por lado como supuesto de trabajo respaldado por esta respuesta para el caso manual Bronze. La captura no acredita un cargo ejecutado, no resuelve el spread histórico ni la correspondencia con los precios de ejecución y no cambia la habilitación de PAPER. El replay existente de ruptura de 55 velas en cripto a esa tarifa y 20 pb de spread perdió USD 2,42 en 41 operaciones de desarrollo. Las tarifas inferiores siguen siendo sensibilidades y la regla queda fuera de validación.

## Cobertura de Coinbase a 15 minutos

El backtest #107 solo produjo calendario y diagnósticos diarios. Para revisar qué datos intradía se pueden reutilizar, se verificó el SHA-256 de los ZIP de [la captura del 23 de noviembre](https://github.com/andertrading/Trading-bot/actions/runs/45233527066) y [la del 8 de diciembre](https://github.com/andertrading/Trading-bot/actions/runs/48181316704).

La comparación de calidad usó un tramo común del primer 50% de filas de cada serie, del 7 de enero de 2025 a las 22:45 UTC al 8 de diciembre de 2025 a las 23:15 UTC, ambos incluidos. Se cruzaron los CSV por activo y timestamp. Coincidieron los cinco campos OHLCV y el timestamp Unix de las 160.698 velas compartidas. En la captura reciente aparecieron 23 velas adicionales por activo entre las 15:15 y las 20:45 UTC del 25 de octubre de 2025. ETH también tenía dos velas adicionales el 25 de abril a las 07:30 y 07:45 UTC. Las 117 velas adicionales tenían volumen cero y sus cuatro precios eran iguales dentro de cada vela.

La captura reciente aporta continuidad temporal para BTC, ETH, SOL, XLM y XRP en ese tramo. Para cualquier replay posterior, las velas de volumen cero deben conservarse al medir la cobertura y distinguirse de velas con actividad al evaluar entradas y ejecuciones. La comparación no evalúa rentabilidad ni acredita ejecución en eToro. No se hicieron nuevas consultas a proveedores ni se evaluaron resultados de validación o prueba final.

El motor de backtest permite exigir volumen positivo en la vela de entrada con `run_backtest(..., require_positive_entry_volume=True)`. Conserva la vela en el calendario y registra `ENTRY_VOLUME_UNAVAILABLE` si la entrada prevista coincide con volumen cero o no disponible. La candidata se descarta sin desplazar su entrada. La regla usa el volumen de la vela cerrada como comprobación retrospectiva de ejecución, no como dato disponible al abrirla. Se probó con velas sintéticas. El replay de este tramo, con 32.163 velas por activo y procedencia de volumen de Coinbase, ejecutó la estrategia base de `backtest_v3.py` con y sin la comprobación. El registro de 3.445 operaciones coincidió íntegramente (BTC 745, ETH 729, SOL 706, XLM 593 y XRP 672). Hubo dos rechazos por volumen en ETH que en la ejecución de referencia ya quedaban fuera, uno por RR y otro por solapamiento. Tres operaciones atravesaron velas sin volumen. Una posición de ETH cerró por tiempo máximo a las 16:15 UTC del 25 de octubre de 2025 en una vela de volumen cero y registró −0,1333 R simulado. Esa salida requiere una regla de ejecución explícita antes de usar este replay como evidencia de rentabilidad. Se verificaron los datos de volumen numéricos con NumPy para reducir el coste del replay y se conservó la validación por valor para otros tipos.

La comprobación opcional `require_positive_exit_volume=True` para cripto a 15m ignora ejecuciones en velas sin volumen positivo sin quitarlas del calendario. Si vence el tiempo de tenencia en una de esas velas, mantiene la posición hasta la apertura de la siguiente vela con actividad. Si esa apertura está en el stop o por debajo, registra `STOP_GAP`. Para las salidas demoradas, `exit_delayed_bars` indica el retraso. Si el tramo termina sin una salida posible, el replay devuelve un error y no publica un registro parcial. El volumen se comprueba retrospectivamente y no acredita que el precio de apertura hubiera estado disponible en eToro.

La repetición del mismo tramo con ambas comprobaciones descontó los mismos candidatos y conservó el número de operaciones. El cierre de ETH pasó de las 18:15 a las 23:00 en Madrid el 25 de octubre de 2025, un retraso de 19 velas. Su resultado bruto pasó de −0,1333 R a −0,0606 R. Sirve para comprobar el supuesto de ejecución, sin inferir una ventaja ni justificar promoción.

### Cartera de desarrollo con los supuestos de eToro

```sh
python -m research.coinbase_development_net coinbase-only-ohlcv-48181316704.zip coinbase-development-net.csv
```

La estrategia base de 15m se descarta para esta fase. Con ambas comprobaciones de volumen, la referencia sin costes perdió 19,33% y admitió 2.612 operaciones. Con el supuesto de comisión del 1% por lado y 0–20 pb de spread, las cuatro carteras con reserva neta perdieron más de USD 999,99 de los USD 1.000 iniciales. El profit factor neto osciló entre 0,030 y 0,039. No hubo avisos de exceso del límite agregado del 3%. El número de operaciones (3.445 con costes) incluye tamaños decrecientes que pueden ser inferiores al mínimo real de negociación. La referencia sin costes recalcula su propia asignación y se usa como referencia descriptiva.

Se usó la captura archivada de Coinbase, con costes hipotéticos de eToro y sin deslizamiento adicional. El resultado mide sensibilidad bajo esos supuestos. No verifica precios ejecutables ni costes aplicables a la cuenta. Los períodos de validación y prueba final siguen reservados.

### Sensibilidad al importe mínimo de una orden

El mismo comando compara mínimos hipotéticos de USD 0, 10, 25 y 50. El simulador aplica el mínimo al importe de entrada calculado y descarta las órdenes pequeñas antes de cobrar costes o abrir exposición. El remanente no se redistribuye entre candidatas de la misma tanda. Las tandas posteriores usan el saldo resultante. Con mínimo cero, las métricas anteriores se reprodujeron exactamente.

Con 20 pb de spread y 1% de comisión por lado, USD 10 dejó 878 operaciones y una pérdida de USD 968,91. USD 25 dejó 616 operaciones y una pérdida de USD 922,28. USD 50 dejó 414 operaciones y una pérdida de USD 844,65. Los doce escenarios con mínimo positivo terminaron en pérdidas. Los umbrales son supuestos de sensibilidad y el análisis no verifica el mínimo aplicable en eToro. Se mantiene el descarte de esta estrategia base y la reserva de validación y prueba final.

### Pasos para promover una estrategia intradía

1. Evaluar nuevas candidatas en desarrollo con entradas y salidas sujetas a volumen, y con reserva de costes al stop. Revisar esperanza neta, tamaño efectivo de muestra, drawdown y dependencia de activos.
2. Antes de promover una candidata, cerrar la evidencia de precios ejecutables y costes de ida y vuelta aplicables al instrumento en [la incidencia #222](https://github.com/andertrading/Trading-bot/issues/222). Congelar reglas, costes y criterios antes de evaluar la validación cronológica.
3. Reservar la prueba final para la evaluación definitiva. Las alertas operativas requieren superar los criterios de estrategia y comprobar el envío de una oportunidad en PAPER.

## Revisión conjunta de candidatas de desarrollo

Se cruzaron los CSV de las siete reglas diarias, las cuatro reglas y controles de baja rotación, las dos rupturas de 20 y 55 velas, las dos reglas de retroceso de tres sesiones, el cruce EMA200, la recuperación de hueco y el control semanal de 6 ATR con y sin filtro de tendencia. Total de 19 reglas distintas con ocho escenarios eToro cada una, USD 1.000 iniciales y reserva neta al stop. Se excluyeron las referencias a coste cero y las pruebas de sensibilidad que duplican una regla.

Dos reglas terminaron en positivo en alguna combinación. La ruptura con volumen llegó a USD 14,48 (22 operaciones como mínimo por escenario) y el cruce EMA200 a USD 2,65 (45 operaciones). Ambas perdieron en otros escenarios. De las cinco reglas que admitieron al menos 100 operaciones en todos los escenarios, la más cercana al equilibrio fue la ruptura de 55 velas, con resultados entre −USD 216,07 y −USD 7,88. Ninguna regla fue rentable en los ocho escenarios. Los resultados son descriptivos sobre carteras con composiciones y fechas distintas y no permiten declarar una ganadora. Se conserva el período final y se mantiene el criterio de exigir margen neto, muestra y estabilidad antes de validar.

## Diagnóstico de entradas en desarrollo

Ejecutar desde la raíz con el CSV del artefacto:

```sh
python research/development_net_rr_summary.py strategy_research_net_rr_by_trade.csv development_net_rr_summary.csv
```

El backtest #107 produjo 928 grupos por estrategia, activo, temporalidad, escenario de bróker y spread. Las 7.632 filas de desarrollo incluyen 7.544 diagnósticos con recompensa neta positiva y tasa de equilibrio calculable, y 88 filas de activos fuera de su escenario de costes. Las 5.376 filas de validación se excluyeron del resumen. Estos recuentos se repiten entre escenarios y no representan operaciones independientes. La mediana de las medianas de grupo de la tasa binaria pasó de 44,14% a 45,26% entre 0 y 20 puntos básicos, sobre los escenarios exportados. La tasa usa el riesgo neto a stop y el beneficio neto a objetivo; una salida real o simulada también puede producirse por tiempo o salto de precio. Todavía no se ha seleccionado un filtro.

Una comprobación de enlace por estrategia, activo, temporalidad, hora de entrada, entrada, stop y objetivo encontró 477 entradas de desarrollo con diagnóstico disponible en al menos un escenario. Cada entrada coincidió con una única operación del CSV. De ellas, 465 cerraron estrictamente antes del inicio de validación del calendario sincronizado. Las otras 12 quedan fuera de cualquier ajuste basado en resultados de desarrollo. Esta comprobación solo usó la fecha de salida.

## Comparación de filtros con resultados de desarrollo

```sh
python -m research.development_net_rr_replay resultados-backtest-v3.zip development_net_rr_replay.csv
```

El [backtest #107](https://github.com/andertrading/Trading-bot/actions/runs/48434548347) produjo 7.352 combinaciones de operación y escenario para 465 operaciones cerradas en desarrollo. Se comparó la misma población de referencia dentro de cada escenario con umbrales de RR neto de 1,0, 1,5 y 2,0. Se conservó la cantidad del diagnóstico y se recalculó la comisión más medio spread en el precio de salida simulado. La media en USD y la media en unidades del riesgo neto planificado son por operación. El cálculo no modela asignación simultánea de cartera, deslizamiento adicional ni costes verificados. Las filas de validación y prueba final quedan fuera.

En la estrategia base diaria, con cripto al 1% por lado y acciones a USD 1 por lado, el umbral 1,5 cambió la media de −0,25 a +1,30 USD por operación a 10 pb de spread. La muestra cayó de 143 a 30 operaciones repartidas en cinco acciones. Con USD 2 por lado quedaron 7 operaciones a ese spread. Con USD 1 por lado, al excluir el activo de mayor contribución, la media volvió a ser negativa a 0 y 5 pb (−0,02 y −0,33 USD). Un umbral de 2,0 dejó como máximo 21 operaciones en cualquier combinación agregada de estrategia y escenario. Los escenarios reutilizan operaciones.

**Decisión:** conservar el umbral 1,5 como hipótesis de investigación. La reducción de muestra y la sensibilidad a concentración impiden promoverlo a validación confirmatoria por ahora. La comprobación de estabilidad de esta hipótesis se recoge abajo.

## Estabilidad temporal de RR 1,5

```sh
python -m research.development_net_rr_stability resultados-backtest-v3.zip development_net_rr_stability.json
```

Se mantuvo fijo el RR 1,5 y se auditaron ocho combinaciones eToro de comisión y spread de la estrategia base diaria. La división del calendario de desarrollo se fijó en su punto medio (11 de marzo de 2022, 12:00 UTC). En los ocho escenarios la primera mitad dio media negativa y la segunda positiva. Con USD 1 por lado en acciones y spread de 10 pb, la primera mitad tuvo 19 operaciones y −0,83 USD por operación, frente a 11 operaciones y +4,97 USD en la segunda. Las 30 operaciones ocuparon 26 semanas de entrada y 17 operaciones formaron 11 pares solapados de duración positiva.

Se remuestrearon las 166 semanas de desarrollo en bloques circulares compartidos entre activos, incluyendo semanas vacías y usando las mismas extracciones para la población filtrada y la referencia. Con bloques de cuatro semanas, el intervalo percentil descriptivo al 95% de la media filtrada fue [−3,11; +6,12] USD y el de su diferencia frente a la referencia [−2,09; +5,81] USD en el escenario anterior. Con ocho semanas ambos intervalos también cruzaron cero. La repetición por semanas conserva parte de la dependencia, pero no convierte este análisis exploratorio en una prueba confirmatoria ni determina cuántas operaciones son independientes. **No se promueve RR 1,5 a validación.**

## Cribado de estrategias diarias sin umbral de RR neto

```sh
python -m research.development_daily_strategy_screen resultados-backtest-v3.zip development_daily_strategy_screen.csv
```

Se reutilizaron las operaciones cerradas en desarrollo del [backtest #107](https://github.com/andertrading/Trading-bot/actions/runs/48434548347) sin ajustar parámetros ni imponer el RR 1,5. El criterio exploratorio exige al menos 100 operaciones por estrategia y escenario, media neta positiva en ambas mitades del calendario y media positiva tras excluir individualmente cualquier activo. Debe cumplirse con USD 1 y USD 2 por lado en acciones, cripto al 1% por lado y spreads de 0, 5, 10 y 20 pb. El mínimo de 100 sirve como filtro de tamaño de muestra, sin implicar independencia estadística. Los resultados son escenarios hipotéticos calculados por operación y no incorporan asignación de cartera.

Ninguna de las siete estrategias con operaciones cerradas pasó. Seis tuvieron media neta negativa en los ocho escenarios. La ruptura diaria confirmada por volumen tuvo media positiva en ambas mitades y en los ocho escenarios, pero solo registró **22 operaciones** en seis activos (14 en la primera mitad y 8 en la segunda). Con USD 2 por lado y 20 pb, la media global fue +0,43 USD, la de la segunda mitad fue +0,06 USD y la peor media al retirar un activo fue −0,89 USD. La estrategia queda como hipótesis de investigación. La muestra y la concentración impiden promoverla a validación confirmatoria.

El [protocolo prospectivo](VALIDACION_PROSPECTIVA.md) congela las reglas de la ruptura por volumen, fija un corte por recuento y documenta el solapamiento y la incertidumbre observados. La captura específica de la hipótesis queda pendiente.

## Cartera hipotética para la ruptura diaria por volumen

```sh
python -m research.development_volume_portfolio resultados-backtest-v3.zip development_volume_portfolio.csv
```

Se simularon las 22 operaciones ya cerradas en desarrollo de la hipótesis congelada, con USD 1.000, límites de 1% y 3%, efectivo sin apalancamiento y los ocho escenarios eToro del cribado. El asignador histórico usa equity tras costes y reserva efectivo, aunque aplica los límites al riesgo **bruto** al stop. Se añadió una medición posterior de la exposición al stop con costes de ida y vuelta. Conserva el orden de entradas antes de salidas en un mismo instante. Esta asignación histórica difiere del libro PAPER verificado, que usa riesgo neto para admitir operaciones.

Los ocho escenarios aceptaron las 22 operaciones. En el escenario de USD 2 por lado en acciones, cripto al 1% por lado y 20 pb de spread, el P&L neto hipotético fue +USD 8,93, el profit factor fue 1,10 y el drawdown realizado fue 3,16%. El máximo abierto al stop fue USD 15,15 antes de costes y **USD 28,16 incluyéndolos**. La mayor exposición individual después de costes fue USD 9,57. Una salida por salto de precio quedó registrada con una pérdida bruta de 1,083 veces su riesgo al stop. La diferencia de exposición muestra la importancia de distinguir ambos cálculos. La muestra sigue siendo la exploratoria, sin costes confirmados, sin drawdown intraposición y sin validación fuera de muestra.

La misma comparación ofrece una variante optativa que incluye comisión y spread de entrada y salida al stop en el presupuesto de riesgo. Conserva la reserva de efectivo al objetivo y calcula el coste de cierre al precio simulado. En el escenario de USD 2 por lado y 20 pb, aceptó las mismas 22 operaciones, con −USD 73,46 de P&L neto hipotético, 7,35% de drawdown realizado y USD 14,19 de riesgo neto máximo simultáneo. Con USD 1 por lado y 20 pb, el neto hipotético fue +USD 7,58. Las comisiones fijas absorben una mayor fracción del resultado al reducirse la cantidad para caber en el presupuesto. Esta comparación mantiene las reglas de selección históricas para aislar el efecto del tamaño. El libro PAPER verificado aplica además su propio filtro de beneficio neto al objetivo y sus reglas de orden. Los resultados siguen siendo exploratorios y no justifican promover la estrategia.

Al medir el beneficio neto al objetivo con las cantidades asignadas, en el escenario de comisión de USD 2 por lado y 20 pb solo **3 de 22** operaciones conservaban un objetivo neto positivo con la reserva neta. Las otras 19 habrían quedado fuera de una comprobación equivalente a la condición de beneficio positivo de PAPER. Las tres restantes sumaron −USD 14,43 al reproducir sus salidas con sus cantidades originales. Ese subtotal describe las operaciones a tamaño fijo y no simula la reasignación de efectivo ni riesgo después de excluir las 19. Con USD 1 por lado y el mismo spread, las 22 conservaban un objetivo positivo. Esta sensibilidad a la comisión de cierre refuerza el bloqueo por falta de evidencia de coste.

## Evidencia de costes ya disponible

Las hipótesis de comisiones eToro ya están inventariadas en la [evidencia publicada](../research/ETORO_PUBLISHED_FEE_EVIDENCE_2026-11-23.json) y el [modelo de costes](../PRICE_ADJUSTMENTS_AND_ETORO_COSTS.md). El [registro histórico de configuración](https://github.com/andertrading/Trading-bot/commit/a9f8798dd737f62d11350b58a256145e5f1d484f) recoge USD 1 por lado para acciones estadounidenses en una cuenta española como tarifa publicada pendiente de verificar en el instrumento. Los análisis en desarrollo ya compararon USD 1 y USD 2 por lado en acciones, cripto base al 1% y escenarios de spread. Las 48 estimaciones archivadas de USD 100 aportan evidencia específica de apertura hipotética. No se repiten revisiones de esos importes con los mismos datos.

La [incidencia #222](https://github.com/andertrading/Trading-bot/issues/222) documenta qué falta para pasar de escenarios a costes verificados. En el repositorio, el registro económico sigue sin confirmar la comisión aplicable de ida y vuelta por activo, el tratamiento histórico del spread y la correspondencia entre precios históricos y ejecutables. Las estimaciones de apertura no completan esos campos. Si existe evidencia adicional ya compartida, se incorpora desde su referencia original, respetando su fecha y alcance. Mientras tanto, el análisis reutiliza los escenarios existentes y el libro PAPER verificado conserva sus controles.

## Comparación de carteras de desarrollo con reserva neta

```sh
python -m research.development_volume_portfolio resultados-backtest-v3.zip development_daily_portfolios.csv --all-daily
```

La comparación se extendió a las siete estrategias con operaciones diarias cerradas en desarrollo. Cada estrategia usa una cartera independiente de USD 1.000, la misma cohorte histórica y los ocho escenarios eToro ya definidos. Conserva los 16 resultados previos de ruptura por volumen al ejecutar el informe sin la opción. Con reserva de costes al stop hubo 56 combinaciones de estrategia y escenario. Seis estrategias terminaron con P&L negativo en las ocho combinaciones que les correspondían. Por ejemplo, el mejor escenario de la base perdió USD 106,93 y el mejor de Donchian, USD 81,74. Solo la ruptura confirmada por volumen acabó en positivo en cuatro escenarios con USD 1 por lado y negativo en los cuatro de USD 2 por lado. Ninguna estrategia superó todos los escenarios.

El informe mantiene las reglas de selección y las salidas archivadas. Modela el tamaño y los costes hipotéticos. La columna de exceso de riesgo registra eventos sobre el equity observado, incluidos cambios posteriores al cierre de otras posiciones, y requiere mantención de su contexto para interpretarla. No se usó validación ni el período final reservado.

El simulador con costes comprueba el límite en USD con la tolerancia de dimensionamiento y admite el redondeo de la suma de posiciones abiertas. En los 112 escenarios de desarrollo, los avisos pasaron de 150 a cero y el resto de columnas coincidió con la ejecución anterior. Una prueba con un salto de precio comprueba que un exceso real tras una caída del equity sigue generando un aviso.

### Sensibilidad de la ruptura por volumen al excluir un activo

```sh
python -m research.development_volume_portfolio resultados-backtest-v3.zip development_volume_concentration.csv --leave-one-asset-out
```

Con el artefacto #107, se repitieron los ocho escenarios de reserva neta usando la cohorte completa y excluyendo cada uno de los seis activos por turno. Cada cartera vuelve a calcular tamaños y efectivo desde USD 1.000. Con USD 1 por lado y 20 pb de spread, la cohorte completa ganó USD 7,58 en 22 operaciones. Sin AAPL perdió USD 7,96 en 17, y sin TSLA perdió USD 5,38 en 19. Sin AAPL fue negativa incluso con 0 pb de spread. Con USD 2 por lado, las siete carteras perdieron en los cuatro niveles de spread. No se usaron las exclusiones para elegir activos. Estos resultados no justifican promover la regla a validación y el período final reservado sigue intacto.

## Hipótesis mensual de momentum

```sh
python -m research.monthly_momentum resultados-backtest-v3.zip development_monthly_momentum.csv
```

El commit de la hipótesis se creó antes de ejecutar el replay. En el primer cierre diario del mes UTC, la regla exige cierre por encima de EMA200 y del cierre de hace 126 velas del activo. El control usa el mismo calendario sin esos filtros. Ambos mantienen los límites de volatilidad y riesgo y las reglas de ejecución del replay semanal. Se usó únicamente el tramo de desarrollo del artefacto #107.

El filtro admitió 54 operaciones en cada escenario y perdió en los ocho. Con USD 1 por lado en acciones, cripto al 1% por lado y 20 pb de spread, perdió USD 117,91 en 54 operaciones (USD 2,18 por operación), frente a USD 209,89 en 90 (USD 2,33 por operación) del control. Con USD 2 por lado y el mismo spread, la media de la hipótesis fue −USD 3,38 y la del control −USD 3,29. Reducir la frecuencia de decisión y exigir momentum a 126 velas no produjo una candidata apta para validación con estas reglas de salida. Se mantuvieron reservados validación y prueba final.

### Atribución de costes en las reglas de baja rotación

```sh
python -m research.low_turnover_cost_attribution resultados-backtest-v3.zip low-turnover-cost-attribution.csv
```

El informe añade una referencia sin costes a las dos reglas y sus controles, sin ajustar parámetros ni usar validación. La referencia usa el mismo simulador y vuelve a dimensionar con costes cero. Los 32 resultados de los escenarios anteriores coincidieron exactamente.

El momentum mensual perdió USD 28,02 incluso sin costes (54 operaciones). El retroceso semanal ganó USD 20,99 sin costes (21 operaciones). Con el escenario de USD 1 por lado en acciones, cripto al 1% por lado y 0 pb de spread, las posiciones realmente admitidas por ese escenario generaron USD 12,56 brutos y consumieron USD 38,49 en costes, para un neto de −USD 25,93. El control semanal ganó USD 237,27 sin costes (249 operaciones). En el mismo escenario con costes, generó USD 89,30 brutos en 233 operaciones y consumió USD 374,39 en costes. El beneficio bruto de la referencia sin costes y el bruto de las posiciones del escenario tienen tamaños distintos. El descarte de las reglas se mantiene. El resultado orienta la búsqueda hacia reglas con margen bruto suficiente para el coste de sus órdenes.

### Sensibilidad al ampliar el objetivo semanal

```sh
python -m research.weekly_wider_target resultados-backtest-v3.zip development_weekly_wider_target.csv
```

Antes de ejecutar el replay se fijó un objetivo alternativo de 6 ATR, frente a los 3 ATR del control semanal. Ambas reglas generan candidatas en el primer cierre diario de la semana y comparten el stop a 1,5 ATR, el filtro de volatilidad y el tiempo máximo. Los precios de entrada y las operaciones admitidas pueden diferir por el filtro de RR y los solapamientos, que dependen de la salida. El control de 3 ATR reprodujo sus nueve resultados anteriores.

El objetivo de 6 ATR redujo la pérdida en los ocho escenarios de costes y perdió en todos. Con USD 1 por lado en acciones, cripto al 1% por lado y 20 pb de spread, perdió USD 248,47 en 229 operaciones. El objetivo de 3 ATR perdió USD 314,60 en 233 operaciones. En la referencia sin costes, la ganancia bajó de USD 237,27 a USD 220,61 al ampliar el objetivo. Se mantiene el descarte de ambas variantes para validación. El período final queda reservado.

### Filtro previo por recompensa y riesgo después de costes

```sh
python -m research.weekly_cost_screen resultados-backtest-v3.zip development_weekly_cost_screen.csv
```

Antes de ejecutar se fijó un umbral de RR neto de 1,5 para la variante semanal de 6 ATR. Se calcula al cierre que genera la señal, con el precio de referencia, stop y objetivo de la candidata, sobre USD 1.000 de capital de referencia y bajo el escenario fijo de USD 2 por lado en acciones, 1% por lado en cripto y 20 pb de spread. La misma selección se evalúa en todos los escenarios y la cartera vuelve a calcular tamaños con la reserva neta. El RR estimado describe los dos precios previstos y no la probabilidad de alcanzarlos.

Las métricas coincidieron exactamente con las de la variante sin filtro en los nueve escenarios, incluida la referencia sin costes. En el escenario de costes usado para el filtro se admitieron 164 operaciones y se perdieron USD 275,61. El umbral probado no cambió el resultado y la variante sigue fuera de validación. No se buscaron umbrales alternativos tras ver este resultado. La prueba final sigue reservada.

### Coste por orden dimensionada y universo de cinco acciones

```sh
python -m research.weekly_allocated_cost_screen resultados-backtest-v3.zip development_weekly_allocated_cost.csv
```

Antes de ejecutar se fijaron el universo de cinco acciones estadounidenses (AAPL, MSFT, NVDA, TSLA y TTWO), el mínimo de USD 10 y un filtro que descarta una orden si el coste estimado de abrir y cerrar al mismo precio supera el 25% de su riesgo neto reservado al stop. El filtro usa el tamaño calculado con saldo, efectivo y riesgo de la cartera antes de la entrada, sin consultar el precio futuro de salida. Los descartes no redistribuyen el riesgo de la tanda. Se comparó con la misma regla semanal de 6 ATR sin el filtro en ambos universos y en los ocho escenarios de costes hipotéticos.

Con USD 1 por lado en acciones, 1% por lado en cripto y 20 pb de spread, el universo completo sin filtro admitió 223 operaciones, tuvo un tamaño mediano de USD 48,47 y perdió USD 230,15. Las cinco acciones admitieron 149, tuvieron un tamaño mediano de USD 50,56 y perdieron USD 218,41. La subida mediana para cubrir costes pasó del 2,37% al 4,16%. Cambia la composición de activos y de tarifas. Esta comparación no aísla un efecto causal de concentración.

Con el filtro, la cartera completa admitió 45 operaciones y perdió USD 45,27 en ese escenario. La cartera de solo acciones no admitió ninguna operación en los ocho escenarios. La puntuación 85 asigna el 0,5% de riesgo (USD 5 al inicio), de modo que el presupuesto inicial del filtro es como máximo USD 1,25, inferior a los USD 2 de comisión de ida y vuelta del escenario más barato para acciones. El criterio elegido es un supuesto de desarrollo y no está calibrado para producción. Ninguna variante operada terminó en positivo. La prueba final sigue reservada.

### Mínimos de USD 100 y USD 150

```sh
python -m research.weekly_allocated_cost_screen resultados-backtest-v3.zip development_weekly_minimum_100.csv --minimum-order-usd 100
python -m research.weekly_allocated_cost_screen resultados-backtest-v3.zip development_weekly_minimum_150.csv --minimum-order-usd 150
```

El mínimo descarta las órdenes cuyo tamaño calculado es inferior al importe indicado. Con USD 1 por lado en acciones, 1% por lado en cripto y 20 pb de spread, el universo completo sin el filtro adicional de costes pasó de 223 operaciones y −USD 230,15 con mínimo USD 10 a 14 y −USD 28,05 con mínimo USD 100, y a dos y −USD 9,97 con mínimo USD 150. Con USD 2 por lado en acciones, a 0, 5 y 10 pb el mínimo USD 100 dejó dos operaciones en el universo completo y ganancias entre USD 4,63 y USD 4,93. A 20 pb no admitió ninguna. La cartera de cinco acciones con mínimo USD 100 no obtuvo un resultado positivo en ningún escenario. El tamaño de muestra no justifica adoptar estos mínimos. El valor predeterminado de USD 10 reprodujo el CSV anterior byte por byte.

### Riesgo por operación con mínimo de USD 100

Sobre el mismo tramo de desarrollo y la misma cohorte semanal, se mantuvieron las puntuaciones, USD 1.000 iniciales, la reserva neta y el tope agregado del 3%. Para comparar tamaños se sustituyó únicamente la fracción de riesgo solicitada por operación en el replay por 0,5%, 0,75% y 1%. El 1% es el tope absoluto, por encima del 0,75% del nivel A configurado. No se modificó la política operativa.

Con USD 1 por lado en acciones, cripto al 1% por lado y 20 pb de spread, las variantes admitieron respectivamente 14, 93 y 109 operaciones. El tamaño mediano pasó de USD 114,30 a USD 127,82 y USD 143,40. La pérdida subió de USD 28,05 a USD 100,73 y USD 173,43, y el drawdown máximo realizado pasó de 3,78% a 18,82% y 28,14%. Con USD 2 por lado y 20 pb se admitieron 0, 39 y 97 operaciones. Las dos variantes con riesgo superior al 0,5% perdieron en los ocho escenarios. Aumentar el presupuesto facilitó órdenes de USD 100 y no justificó promover la estrategia. Se mantuvo reservado el período final.

### Filtro semanal de tendencia sin retroceso

```sh
python -m research.weekly_trend_only resultados-backtest-v3.zip development_weekly_trend_only.csv
```

Antes de ejecutar se fijó un único filtro para el calendario semanal de 6 ATR. Exige que el cierre y EMA50 estén por encima de EMA200. El stop, las reglas de ejecución y la reserva de riesgo son los del control. El artefacto #107 se comprobó por SHA-256 y solo se evaluó el tramo de desarrollo. Las nueve filas del control coincidieron exactamente con el informe anterior.

Con USD 1 por lado en acciones, 1% por lado en cripto y 20 pb de spread, el filtro perdió USD 195,32 en 163 operaciones, frente a USD 248,47 en 229 del control. La pérdida media pasó de USD 1,09 a USD 1,20 por operación. La referencia sin costes ganó USD 174,84 con el filtro y USD 220,61 sin él. El filtro perdió en los ocho escenarios de costes y queda fuera de validación. La prueba final sigue reservada.

## Rupturas de 20 y 55 velas con objetivo de 6 ATR

```sh
python -m research.donchian_development resultados-backtest-v3.zip development_donchian_20_55.csv
```

Antes de ejecutar se fijó la primera ruptura al cierre sobre el máximo de las 20 o 55 velas anteriores, con el cierre previo por debajo o igual a su propio umbral. Ambas variantes mantienen stop a 1,5 ATR, objetivo a 6 ATR, el filtro de volatilidad y el mismo dimensionamiento con reserva de costes. La comparación usa solo desarrollo del artefacto #107 verificado.

La variante de 55 velas ganó USD 301,66 en la referencia sin costes (102 operaciones). A USD 1 por lado en acciones, 1% por lado en cripto y 0 pb de spread generó USD 167,96 brutos y consumió USD 175,84 en costes, para un neto de −USD 7,88 en 101 operaciones. Con 20 pb, esos importes fueron USD 157,19, USD 188,65 y −USD 31,46, respectivamente. La variante de 20 velas perdió USD 43,63 en 144 operaciones en ese segundo escenario. Las dos perdieron en los ocho escenarios de costes y quedan fuera de validación. El período final sigue reservado.

### Atribución de la ruptura de 55 velas por clase de activo

Con USD 1 por lado en acciones, 1% por lado en cripto y 20 pb de spread, las acciones aportaron −USD 30,22 y cripto −USD 1,24 al neto de −USD 31,46 de la cartera mixta. Esas cifras conservan el tamaño y las operaciones de la cartera mixta. Al recalcular cada clase como una cartera separada de USD 1.000, acciones perdió USD 30,53 en 62 operaciones y cripto perdió USD 2,42 en 41.

La cartera separada de cripto ganó USD 3,47 a 0 pb, USD 1,96 a 5 pb y USD 0,48 a 10 pb. Las acciones perdieron en los ocho escenarios. El resultado cripto depende del spread y usa solo 41 operaciones de desarrollo. Esta atribución no selecciona activos para validación ni modifica la regla. La prueba final sigue reservada.

### Sensibilidad a la comisión de cripto

Con la misma ruptura de 55 velas y la cartera de cripto, se variaron solo la comisión hipotética por lado (1%, 0,75% y 0,5%) y los cuatro spreads ya definidos. Se volvió a dimensionar con reserva neta en todos los casos y se verificó el SHA-256 del artefacto #107. Se mantuvieron 41 operaciones en todos los escenarios.

A 20 pb de spread, el neto fue −USD 2,42 al 1%, +USD 13,07 al 0,75% y +USD 31,50 al 0,5%. Las dos tarifas inferiores produjeron ganancias en los cuatro spreads probados. Son supuestos, y sigue pendiente verificar la tarifa real aplicable. La muestra y el carácter exploratorio de esta comprobación no justifican promover la regla a validación. La prueba final sigue reservada.

### Dependencia por activo con comisiones cripto hipotéticas

Se volvió a dimensionar la cartera de ruptura de 55 velas excluyendo por turno cada cripto con operaciones cerradas en desarrollo (BTC, ETH, XLM y XRP). Se conservaron los USD 1.000, el spread de 20 pb y las comisiones ya probadas. Con 0,75% por lado, la cartera completa ganó USD 13,07 en 41 operaciones. Sin XRP perdió USD 7,35 en 38 operaciones. Con 0,5% por lado, las cuatro exclusiones terminaron en positivo, con entre 20 y 38 operaciones. Las exclusiones son un diagnóstico de concentración y no se usaron para seleccionar el universo de validación.

Las estimaciones archivadas de apertura de cripto a USD 100 registran USD 0,99 de comisión para los cinco activos. La comisión aplicable de cierre y cualquier descuento de la cuenta siguen sin verificarse. La evidencia disponible no permite adoptar el supuesto del 0,75% ni del 0,5%. Se conservó el período final.

### Estabilidad temporal de la ruptura de 55 velas en cripto

Se dividió el tramo de desarrollo por su punto medio de calendario, el 11 de marzo de 2022 a las 00:00 UTC. Se contaron operaciones con entrada y salida dentro de cada mitad, sin usar filas posteriores al final de desarrollo. Las 41 operaciones quedaron repartidas en 25 y 16. Cada mitad inició una cartera independiente de USD 1.000 con la misma reserva neta y el supuesto Bronze de 1% por lado.

La primera mitad ganó entre USD 28,41 y USD 32,76 en los escenarios de 0 a 20 pb. La segunda perdió entre USD 28,36 y USD 29,98 en los mismos escenarios. El cambio de signo se observa en los cuatro spreads. Los importes de las mitades no se suman para reconciliar la cartera completa porque se reinició el saldo al corte. La regla sigue fuera de validación y la prueba final sigue reservada.

## Retroceso de tres sesiones en acciones

```sh
python -m research.three_day_pullback resultados-backtest-v3.zip development_three_day_pullback.csv
```

Antes de ejecutar se fijó una compra tras tres cierres consecutivos a la baja mientras el último siga por encima de EMA200. Se probó en AAPL, MSFT, NVDA, TSLA y TTWO. El stop se mantuvo en 1,5 ATR, el objetivo en 3 ATR y se aplicó la reserva neta. El replay usó exclusivamente el desarrollo del artefacto #107 verificado.

La referencia sin costes ganó USD 70,55 en 45 operaciones. Las ocho carteras con costes admitieron 45 operaciones y perdieron en todos los escenarios. Con USD 1 por lado en acciones, la pérdida pasó de USD 52,05 sin spread a USD 61,51 con 20 pb. Con USD 2 por lado y 20 pb llegó a USD 176,33. La hipótesis queda fuera de validación y la prueba final sigue reservada.

### Primera entrada de la racha con objetivo más amplio

```sh
python -m research.three_day_pullback resultados-backtest-v3.zip development_fewer_pullbacks.csv --compare-fewer-entries
```

Antes de ejecutar se fijó una variante que solo genera señal al tercer cierre consecutivo a la baja y amplía el objetivo de 3 a 6 ATR. Se conservó el stop a 1,5 ATR. Con USD 1 por lado y 20 pb de spread, la pérdida media pasó de USD 1,37 a USD 0,49 y el neto pasó de −USD 61,51 a −USD 27,79. La variante generó menos candidatas (114 frente a 166) y tuvo menos rechazos por RR (1 frente a 102), por lo que acabó ejecutando más operaciones (57 frente a 45). Generar menos señales no garantizó menos ejecuciones.

La variante perdió en los ocho escenarios. Con USD 2 por lado y 20 pb, la pérdida total aumentó de USD 176,33 a USD 205,85. Las nueve filas de control coincidieron con el análisis anterior. El experimento cambió simultáneamente la frecuencia de señal y el objetivo, por lo que no aísla sus efectos. Se mantuvo reservado el período final.

## Prueba acotada del cruce alcista de EMA200

```sh
python -m research.ema200_cross_development resultados-backtest-v3.zip development_ema200_cross.csv
```

Antes de ejecutar se fijó la entrada tras un primer cierre por encima de EMA200, con stop a 1,5 ATR y objetivo a 6 ATR. El criterio de parada exige al menos 30 operaciones cerradas y P&L neto positivo en ambos escenarios de comisión a 20 pb. Solo si se supera esa primera fase se evalúa la estabilidad en ambas mitades de desarrollo.

La prueba admitió 45 operaciones y ganó USD 117,96 sin costes. Con 20 pb y cripto al 1% por lado, perdió USD 4,49 con USD 1 por lado en acciones y USD 62,79 con USD 2. Se activó el criterio de parada, no se evaluaron las mitades y no se ajustó la regla. Validación y prueba final siguen reservadas.

## Recuperación de un hueco bajista en acciones

```sh
python -m research.gap_recovery_development resultados-backtest-v3.zip development_gap_recovery.csv
```

Antes de ejecutar se fijó una sola regla diaria. Busca acciones que abren al menos medio ATR por debajo de su cierre anterior y recuperan ese cierre al terminar la sesión. La entrada simulada es en la siguiente apertura, con stop a 1,5 ATR y objetivo a 6 ATR. El criterio de desarrollo exige 30 operaciones cerradas y P&L neto positivo en ambos escenarios de comisión con 20 pb de spread.

El resultado fue de 32 operaciones y −USD 16,10 sin costes. A 20 pb perdió USD 76,13 con USD 1 por lado y USD 129,69 con USD 2. Se activó el criterio de parada y no se ajustó el umbral. Se usó solo desarrollo del artefacto #107. Validación y prueba final siguen reservadas.

## Hipótesis semanal de retroceso en tendencia

```sh
python -m research.weekly_trend_pullback resultados-backtest-v3.zip development_weekly_trend_pullback.csv
```

La decisión se fijó antes de calcular resultados. En el primer cierre diario de cada semana UTC, se considera compra si EMA50 supera a EMA200, el cierre supera a EMA200, el cierre ha subido respecto a la sesión anterior y sigue igual o por debajo del cierre de hace cinco sesiones. Se conserva el tope de volatilidad del 5%, puntuación 85, stop a 1,5 ATR y objetivo a 3 ATR. El motor aplica sus reglas de entrada y salida, evita solapamiento por activo y exige hasta 60 barras disponibles para resolver cada candidata antes del corte. Los datos anteriores al desarrollo solo inicializan indicadores.

El replay verificó el SHA-256 del artefacto #107. Se recortaron las series antes de calcular indicadores al 10 de octubre de 2023 a las 00:00 UTC, y la evaluación empezó el 11 de agosto de 2020. Los ocho escenarios eToro de la cartera con reserva neta admitieron 21 operaciones. Todos perdieron. El resultado más favorable fue −USD 25,93 con USD 1 por lado en acciones y 0 pb de spread. Con USD 2 por lado y 20 pb, perdió USD 71,04. La hipótesis se descarta para esta fase y los períodos de validación y prueba final quedan reservados.

La opción `--calendar-control` compara esa regla con un control sin filtro de tendencia ni retroceso. Ambos evalúan el primer cierre de la semana con el mismo límite de volatilidad, stop, objetivo, efectivo y reserva neta. El control perdió en los ocho escenarios. Con USD 1 por lado en acciones y 20 pb, la media neta por operación fue de −USD 1,35 en el control (233 operaciones), frente a −USD 1,41 en la hipótesis (21 operaciones). Con USD 2 por lado y 20 pb, las medias fueron −USD 2,15 y −USD 3,38, respectivamente. La regla redujo el número de operaciones, pero su media por operación fue inferior a la del control en los ocho escenarios. Son carteras con fechas y tamaños de muestra diferentes. La comparación es descriptiva y no mide un efecto causal. Se reconciliaron los ocho resultados de la hipótesis previa y se mantuvo su descarte.

## Evidencia operativa

- El [contraste de costes de eToro](../PRICE_ADJUSTMENTS_AND_ETORO_COSTS.md#archived-etoro-opening-cost-evidence) amplió la evidencia a 48 estimaciones de apertura de cuatro fechas, con integridad del artefacto verificada. El componente de comisión reportado se repitió para el mismo nominal de USD 100. Ningún registro confirma el coste de ida y vuelta. Se reutilizaron informes existentes y no se cambió la elegibilidad económica.

- El informe de alineación excluye marcas de tiempo con bid/ask contradictorio para el mismo activo y publica su recuento. Si el mismo bid/ask se captura varias veces, conserva la primera recepción. Las pruebas verifican que un conflicto no puede crear una entrada ni simular un stop y que una cotización posterior inequívoca sigue disponible para evaluar la salida.

- El informe de alineación ordena las cotizaciones por el instante en que estaban disponibles, usando la mayor de la hora de captura y la hora de origen. Una entrada debe estar disponible antes del cierre de su ventana. Para observar stop u objetivo, tanto la emisión como la recepción de la siguiente cotización deben ser posteriores a la disponibilidad de la entrada. Se probó que una recepción en el instante exacto de caducidad no abre una entrada y que un BID anterior a la recepción de la entrada no la cierra.

- La captura forward registra la hora de recepción de la respuesta de eToro. Esa hora es la referencia para calcular la antigüedad y ubicar la captura. El análisis sigue usando la hora propia de la cotización para su sesión de mercado. Una prueba simula nueve segundos de consulta y confirma que una cotización emitida durante la espera queda con un segundo de antigüedad. Los datos se someten a los mismos límites de frescura.

- El colector publica causas acotadas para cotizaciones rechazadas, como antigüedad con el mercado abierto, fecha ajena a la última sesión, marca temporal inválida o bid/ask incoherente. El diagnóstico excluye precios y texto de errores del proveedor. Las capturas antiguas conservan su compatibilidad y muestran causa sin clasificar si no disponen del código. Se verificaron los casos con respuestas simuladas.

- La auditoría del [workflow de capturas](https://github.com/andertrading/Trading-bot/actions/workflows/etoro_quote_tape.yml) encontró nueve ejecuciones programadas exitosas entre el 9 de diciembre a las 21:45 UTC y el 10 de diciembre a las 10:30 UTC. Las nueve se ejecutaron fuera de la sesión regular estadounidense. La mediana entre inicios de ejecución fue de 104 minutos y la separación máxima de 134 minutos, frente a los 15 minutos nominales del cron. La [última captura revisada](https://github.com/andertrading/Trading-bot/actions/runs/48525546566) confirmó nueve registros retenidos y ocho cotizaciones frescas en esa captura. Parte de los logs individuales no estaba disponible, así que los tiempos de ejecución se usaron para medir cadencia y no para inferir la hora exacta de cada cotización. La muestra aún no permite estimar un spread representativo de la sesión regular.

- El informe calcula mediana, percentil 90, máximo y tamaño de muestra **por sesión de la cotización**, además de contar cobertura por la hora de captura. Una cotización emitida antes del cierre y guardada al cierre conserva la sesión regular en la distribución. El umbral del informe se aplica por grupo. Las cotizaciones fuera de horario no completan la muestra regular. Se verificó el caso límite con un cierre anticipado simulado.

- El informe de cotizaciones separa la cobertura por sesión regular, fuera de sesión, mercado continuo y calendario desconocido. Usa la hora de captura y el calendario bursátil, incluidos festivos y cierres anticipados. En la [captura de las 01:02 UTC](https://github.com/andertrading/Trading-bot/actions/runs/48444985695) las cinco cotizaciones frescas fueron de cripto y los cinco rechazos correspondieron a acciones fuera de sesión regular. La coincidencia temporal explica por qué conviene separar las muestras; por sí sola no determina la causa de cada rechazo ni acredita precios ejecutables.

- En la [prueba manual 1d](https://github.com/andertrading/Trading-bot/actions/runs/48444263719), las cinco acciones recibieron HTTP 404 al enviar filtros de bolsa/MIC y devolvieron identidad NASDAQ XNGS válida al repetir la consulta solo por símbolo. Para esas cinco acciones, la descarga diaria estándar ahora usa directamente la consulta que funcionó. Se mantiene la comprobación de símbolo, bolsa, MIC, tipo, zona horaria, divisa, ajuste y calendario. Esto evitaría cinco llamadas fallidas si se repite el patrón observado. La vela de TTWO en festivo sigue excluyendo esa serie. El cambio se verificó con respuestas simuladas, sin una nueva descarga.

- El escáner y el libro PAPER con costes verificados comprueban que el objetivo deje un resultado neto positivo para el tamaño candidato. El libro vuelve a calcularlo con el precio de entrada simulado. Si faltan costes verificables, se bloquea por falta de evidencia. Si el resultado al objetivo es cero o negativo, se bloquea por economía de la operación. El diagnóstico bruto conserva su alcance y un objetivo positivo por sí solo no demuestra esperanza matemática positiva.

- El informe de Telegram para una oportunidad aprobada muestra el tamaño simulado, el riesgo neto reservado al stop, el resultado estimado al objetivo tras costes y su cociente. Se usan el tamaño aprobado y los costes verificados del registro. Si falta evidencia, el informe indica que la rentabilidad neta no se puede calcular. La prueba cubre ambos casos con valores simulados. Las cifras dependen de alcanzar los precios de referencia.

- Se alineó la estimación de costes para el cálculo de tamaño con el libro PAPER verificado. La reserva de riesgo usa los costes de entrada y salida al precio de stop. Antes, el escáner valoraba la salida al objetivo mientras el libro la valoraba al stop. Una regresión comprueba que una entrada de USD 100, stop en USD 95 y objetivo en USD 110 solicita el coste para la salida a USD 95. Los saltos de precio se contabilizan aparte al simular el cierre.

- Una prueba de integración ejecutó el escáner con una oportunidad diaria ficticia, un almacén en memoria y la API de Telegram simulada. Comprobó que el informe y los avisos de caducidad o invalidación técnica usan el mismo identificador, que el gráfico se renderiza como PNG y que repetir los escaneos no envía duplicados. Una evaluación sin vela nueva conserva la señal pendiente. Esta prueba complementa la recepción real del texto de diagnóstico. El envío automático de una oportunidad de mercado sigue pendiente de validación.

- Se preparó el [workflow manual de Telegram](https://github.com/andertrading/Trading-bot/actions/workflows/telegram_connection_check.yml). Con confirmación explícita, puede enviar un único texto de diagnóstico al chat configurado para comprobar la conexión sin escaneo ni alertas de estrategia. La [ejecución autorizada del 10 de diciembre](https://github.com/andertrading/Trading-bot/actions/runs/48447748562) confirmó la aceptación de Telegram y el usuario confirmó que recibió el texto en el chat.

- El transporte de Telegram exige una respuesta `ok: true` y un resultado con identificador de mensaje entero antes de dar el envío por aceptado. Se probó el contrato de texto y gráfico con respuestas simuladas, incluidos un cuerpo inválido y un rechazo cuya descripción no debe aparecer en los logs. La aceptación de la API no comprueba que el usuario haya recibido o leído el mensaje.

- Se probó en simulación el reintento de la alerta inicial de Telegram. El escáner comprueba que el candidato conserva el identificador de la vela y los niveles de entrada, stop y objetivo de la señal pendiente. Una vela nueva puede generar su propia señal y no hereda el identificador anterior. La prueba usa un transporte simulado. Una respuesta ambigua de Telegram tras aceptar un mensaje sigue sin garantizar entrega exactamente una vez.

- La [cuarta captura programada de eToro](https://github.com/andertrading/Trading-bot/actions/runs/48444985695) reportó cuatro capturas retenidas, cinco cotizaciones frescas y cinco ausentes o rechazadas en esa ejecución. Con cuatro capturas, ningún activo puede alcanzar todavía el mínimo de 100 observaciones del informe por defecto. El informe cuenta cotizaciones por hora de origen y activo, excluye horas con bid/ask contradictorio y muestra cuántos días UTC contienen observaciones. Cien observaciones permiten revisar el spread, pero por sí solas no acreditan diversidad de sesiones, comisiones o precios de ejecución.

- La [prueba manual 1d](https://github.com/andertrading/Trading-bot/actions/runs/48444263719) completó el workflow en 2 min 31 s. Se intentaron 10 análisis, con datos utilizables en 9, cero candidatos y cero alertas. TTWO quedó bloqueado por una vela de Twelve Data el 25/12/2025. El histórico de TTWO del [backtest #107](https://github.com/andertrading/Trading-bot/actions/runs/48434548347) contiene el 24 y el 26 de diciembre, sin vela el 25. Esa comparación no permite determinar el origen de la fila de Twelve Data ni comprobar si existen más anomalías. Se mantiene la comprobación estricta del calendario. El resumen del escáner ahora muestra qué activos tenían datos válidos, inválidos o no disponibles con el mercado cerrado.

- Se recuperó el artefacto de eToro del 9 de diciembre, se verificó su SHA-256 y se documentaron las estimaciones de apertura para los 12 activos. La comisión estimada fue USD 1 en acciones y USD 0,99 en cripto para un nominal de USD 100. Siguen pendientes los costes de cierre, la tarifa aplicable y la base de ejecución histórica. Ver [evidencia archivada](../PRICE_ADJUSTMENTS_AND_ETORO_COSTS.md#archived-etoro-opening-cost-evidence).
- Se ampliaron los escenarios hipotéticos de spread de la estrategia base diaria a 25, 50 y 75 pb, frente al máximo anterior de 20 pb. Se regeneraron los diagnósticos de entrada con `_net_rr_trade_diagnostic_rows` sobre las entradas de desarrollo del backtest #107 y se recalcularon las salidas con `replay`, conservando USD 1 por lado en acciones y 1% en cripto. A 25, 50 y 75 pb, la media sin filtro fue −0,46, −0,80 y −1,15 USD sobre 143 operaciones. Con RR 1,5 fue +0,95, +1,42 y +0,58 USD, con 26, 17 y 11 operaciones, respectivamente. Son poblaciones distintas en cada escenario, lo que explica que una media filtrada pueda subir al aumentar el coste. La sensibilidad refuerza la decisión de mantener el filtro fuera de validación.

- El [colector eToro](https://github.com/andertrading/Trading-bot/actions/runs/48434119604) informó 10 de 10 cotizaciones frescas en su tercera captura retenida. Tres capturas permiten comprobar la recolección, pero no caracterizar spreads por activo, sesión y régimen ni confirmar fills, comisiones o deslizamiento.
- Las últimas cuatro ejecuciones programadas del [escáner](https://github.com/andertrading/Trading-bot/actions/workflows/scheduled_scan.yml) consultadas se omitieron. La API devolvió HTTP 403 al consultar las variables del repositorio, así que no se pudo atribuir la omisión a una condición concreta. Se corrigió [la documentación del escáner](SCHEDULED_AUTOMATION.md) para reflejar el cron diario y el consentimiento de créditos que aplica el workflow. La puerta de estrategia permanece desactivada.

## Estado y puertas de aceptación

| Frente | Estado y evidencia requerida |
| --- | --- |
| Repositorio y workflows | Auditoría inicial completada con revisión, artefacto y pruebas identificados. |
| Costes netos | Escenarios hipotéticos reproducibles. Pendiente acreditar tipo de ejecución, tarifa aplicable, spread, compatibilidad del OHLC con la ejecución y deslizamiento. Ver [ajustes y costes](../PRICE_ADJUSTMENTS_AND_ETORO_COSTS.md). |
| Estrategias, filtros y robustez | Comparación con y sin filtros completada en desarrollo diario. El RR 1,5 no superó el diagnóstico de estabilidad y concentración. Las hipótesis siguientes requieren criterios de muestra y dependencia definidos antes de su evaluación. |
| Validación y exclusiones | Existen backtests de validación. Pendiente validar reglas nuevas congeladas, descartar las que fallen y mantener el 15% final reservado. |
| Cartera y riesgo | Ya hay simulación con USD 1.000 y límites configurados de 1% y 3%. Auditar conjuntamente pérdida neta al stop, exposición y efectos de gaps antes de aceptar estrategias. |
| Oportunidades y Telegram | Entrega de texto de diagnóstico confirmada de extremo a extremo. Pendiente verificar una oportunidad automática con contenido, gráfico, caducidad, cancelación y deduplicación antes de aceptar el producto. Ver [automatización](SCHEDULED_AUTOMATION.md). |
| Render, pruebas y documentación | Salud pública verificada y suite local ejecutada. Pendiente comprobar operación integral en simulación y registrar criterios cuantitativos de aceptación para cada estrategia candidata. |

## Trading Bot 4

La [prueba inicial](../trading_bot_4/README.md) se desarrolla en una rama separada. La regla Bitvavo de 40 semanas activó el criterio de parada en desarrollo.
