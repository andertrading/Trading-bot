# Trading Bot 3.0

- Continúa desde el estado de GitHub, preserva modificaciones concurrentes y comprueba la rama, los workflows y los artefactos antes de repetir una auditoría. Actualiza [el seguimiento](docs/SEGUIMIENTO.md) con resultados, decisiones y bloqueos verificables.
- El bot y todas las integraciones deben operar exclusivamente en simulación. Usa credenciales de eToro solo para lectura y excluye la cartera personal real de cualquier decisión. Protege los secretos.
- Usa USD, capital virtual inicial de 1.000 USD, riesgo planificado máximo por operación de 1% y riesgo agregado simultáneo máximo de 3%. Informa por separado las pérdidas por saltos de precio y sus efectos sobre el riesgo.
- Universo inicial: AAPL, BTC, CNDX, CSPX, ETH, MSFT, NVDA, SOL, TSLA, TTWO, XLM y XRP en 15m y 1d. Documenta cualquier exclusión. Las comunicaciones al usuario son en español y las horas operativas se expresan en Europe/Madrid.
- Ajusta filtros solo en desarrollo. Congela las reglas antes de evaluar validación cronológica y reserva la prueba final para la evaluación definitiva. Comprueba sesgos temporales, tamaño efectivo de muestra, esperanza neta, profit factor, drawdown y sensibilidad a costes.
- Distingue hipótesis de costes de evidencia verificada. Incluye comisiones, spread, deslizamiento y demás costes aplicables antes de sustentar una ventaja neta. El punto de equilibrio binario es un umbral teórico y nunca una estimación de probabilidad.
- Para habilitar alertas de oportunidades validadas, exige evidencia suficiente y verifica caducidad, cancelación y deduplicación. Incluye entrada, stop, objetivo, RR neto, riesgo, beneficio potencial, fundamento técnico, evidencia histórica, horizonte, gráfico y probabilidad solo cuando esté respaldada.
- Ejecuta pruebas antes de publicar cambios. Documenta los resultados con referencia a la revisión probada. Usa `[skip render]` para cambios de investigación o documentación sin despliegue.
