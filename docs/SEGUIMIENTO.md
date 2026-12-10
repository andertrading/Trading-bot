# Seguimiento de Trading Bot 3.0

## Evidencia al 10 de diciembre de 2026

- `main` auditado en `17c253a31d811e8e90977b149bd8ba1b4129fd7a`. El [backtest #107](https://github.com/andertrading/Trading-bot/actions/runs/48434548347) terminó correctamente. Se verificó el SHA-256 del artefacto `16348908732` y la coherencia de las tasas binarias exportadas.
- El perfil del backtest contiene 10 de 10 series diarias del universo core. La cobertura histórica de 24 combinaciones mencionada en el traspaso no equivale a admisión en este backtest. CNDX y CSPX permanecen fuera del core diario de esta evaluación por las limitaciones documentadas en [el análisis de proveedores de ETF](ETF_PROVIDER_OVERLAP_FINDINGS.md). Las series de 15m requieren su propia aceptación.
- El [PR #328](https://github.com/andertrading/Trading-bot/pull/328) acredita el ajuste por splits de cinco acciones en Twelve Data. La evidencia de ajuste histórico no acredita costes ni precios de ejecución.
- La suite base pasó 1.213 pruebas y 237 subpruebas. El [endpoint de salud en Render](https://trading-bot-kjm4.onrender.com/health) respondió `healthy`, `PAPER_ONLY` y `telegram_alerts_enabled: true`. El indicador de Telegram confirma configuración declarada. La entrega efectiva y el ciclo de vida de mensajes requieren evidencia aparte.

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

**Decisión:** conservar el umbral 1,5 como hipótesis de investigación. La reducción de muestra y la sensibilidad a concentración impiden promoverlo a validación confirmatoria por ahora. El siguiente paso es comprobar estabilidad temporal y dependencia entre operaciones solo en desarrollo, con criterios de muestra definidos de antemano y sin ajustar el umbral en validación.

## Estado y puertas de aceptación

| Frente | Estado y evidencia requerida |
| --- | --- |
| Repositorio y workflows | Auditoría inicial completada con revisión, artefacto y pruebas identificados. |
| Costes netos | Escenarios hipotéticos reproducibles. Pendiente acreditar tipo de ejecución, tarifa aplicable, spread, compatibilidad del OHLC con la ejecución y deslizamiento. Ver [ajustes y costes](../PRICE_ADJUSTMENTS_AND_ETORO_COSTS.md). |
| Estrategias, filtros y robustez | Comparación con y sin filtros completada en desarrollo diario. Pendiente comprobar estabilidad temporal y dependencia, y fijar criterios de muestra, concentración y régimen antes de congelar reglas. |
| Validación y exclusiones | Existen backtests de validación. Pendiente validar reglas nuevas congeladas, descartar las que fallen y mantener el 15% final reservado. |
| Cartera y riesgo | Ya hay simulación con USD 1.000 y límites configurados de 1% y 3%. Auditar conjuntamente pérdida neta al stop, exposición y efectos de gaps antes de aceptar estrategias. |
| Oportunidades y Telegram | Hay componentes de escaneo programado y ciclo de vida. Pendiente verificar entrega automática, contenido, gráfico, caducidad, cancelación y deduplicación con evidencia de integración antes de aceptar el producto. Ver [automatización](SCHEDULED_AUTOMATION.md). |
| Render, pruebas y documentación | Salud pública verificada y suite local ejecutada. Pendiente comprobar operación integral en simulación y registrar criterios cuantitativos de aceptación para cada estrategia candidata. |
