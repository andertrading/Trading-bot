# Trading Bot 4 · Viabilidad de ETF UCITS

Consulta del 12 de diciembre de 2026. Investigación con USD 1.000 virtuales.
Los dos ETF cotizan en EUR en Xetra y son de acumulación.

| Tramo | Instrumento | ISIN | TER publicado |
| --- | --- | --- | --- |
| Renta variable global | State Street SPDR MSCI All Country World Investable Market UCITS ETF, SPYI | IE00B3YLTY66 | 0,17% |
| Bonos globales con cobertura a EUR | iShares Core Global Aggregate Bond UCITS ETF EUR Hedged, EUNA | IE00BDBRDM35 | 0,10% |

- [Ficha de SPYI de State Street](https://www.ssga.com/de/en_gb/intermediary/etfs/state-street-spdr-msci-all-country-world-investable-market-ucits-etf-acc-spyi-gy)
- [Ficha de EUNA de iShares](https://www.ishares.com/uk/individual/en/products/291770/ishares-core-global-aggregate-bond-ucits-etf)

## Coste orientativo con IBKR

IBKR publica para Alemania una comisión tiered del 0,05% en el tramo
inicial, con mínimo de EUR 1,25 por orden. La plaza añade tarifas propias.
En Xetra, la tabla publica distintos cargos según el tipo de ejecución.
Para un ETF en ejecución estándar, publica 0,0072% con mínimo de EUR 0,90
en la fila general y 0,0040% con mínimo de EUR 0,50 en la fila retail.
La compensación figura como EUR 0,02 más 0,0008% del nominal. El coste real
depende del enrutamiento y del tipo de ejecución.

Para dimensionar la prueba, la paridad de investigación de 1,12 USD/EUR da
EUR 446,43 por tramo de USD 500. La comisión mínima de compra y venta suma
EUR 2,50, un 0,56% por tramo. Un escenario con el mínimo estándar general,
compensación y 10 puntos básicos adicionales por lado suma EUR 5,24 por
tramo, aproximadamente 1,17% de ida y vuelta. Los 10 puntos básicos son una
hipótesis de spread y deslizamiento. La conversión de divisa y la elegibilidad
de fracciones no están verificadas. La cuenta virtual de investigación puede
partir en EUR equivalentes, evitando imputar conversiones por operación.
Para cálculos con precios del fondo, no se resta el TER otra vez.

- [Comisiones de IBKR por país](https://www.interactivebrokers.com/en/pricing/commissions-stocks.php)
- [Tarifas de Xetra publicadas por IBKR](https://www.interactivebrokers.com/en/accounts/fees/IBIS-StkFees.php?nhf=T)

## Comprobación del histórico de desarrollo

La consulta a Yahoo Chart identificó ambos símbolos en Xetra y EUR. Entre
el 1 de enero de 2018 y el 9 de octubre de 2023 inclusive hay 1.467 sesiones
comunes, todas con apertura, cierre y cierre ajustado positivos. Yahoo
reporta volumen cero en 2 sesiones de SPYI y 53 de EUNA, principalmente en
la etapa inicial de EUNA. Solo una coincide con la primera sesión de un
mes: EUNA el 2 de enero de 2018. El tramo a partir del 10 de octubre de
2023 quedó fuera de las consultas de velas.

La existencia de precios positivos y una serie ajustada permite un estudio
exploratorio. Queda por contrastar con una fuente independiente si las
aperturas de Yahoo son comparables y si la escala histórica por participación
permite simular lotes enteros. También queda por observar el spread de ambos
ETF durante una sesión de Xetra antes de interpretar el escenario de costes
como ejecución verificable. Los precios de apertura diarios no proporcionan
spread ni profundidad.

- [Serie de SPYI.DE](https://finance.yahoo.com/quote/SPYI.DE/history/)
- [Serie de EUNA.DE](https://finance.yahoo.com/quote/EUNA.DE/history/)

## Decisión

Candidatos aptos para preparar un estudio mensual de referencia gravado por
costes. La ejecución con participaciones enteras y la fricción de mercado
siguen pendientes de contraste. Antes de evaluar retornos se fijarán la
regla, el tratamiento de dividendos y efectivo, el benchmark pasivo con
los mismos ETF y el criterio de mejora neta en varios tramos. La futura
regla de avisos también tendrá que reconciliar la exposición por tramos
con los límites de riesgo operativo del bot.
