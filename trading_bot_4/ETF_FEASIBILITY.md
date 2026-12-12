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

## Regla de estudio congelada antes del replay

- Capital inicial EUR 892,86 (USD 1.000 a la paridad de investigación de
  1,12), dos tramos de igual tamaño inicial, sin transferencias entre ellos.
  Sin apalancamiento ni interés en efectivo. Usar unidades continuas
  ajustadas para este estudio preliminar. La comprobación de lotes enteros
  se pospone hasta disponer de precios históricos de ejecución verificados.
- Para cada ETF, invertir su tramo si el cierre ajustado del último mes
  completo supera su media simple de 10 cierres mensuales, incluido ese
  último cierre. Si no, conservar el tramo en efectivo. Ejecutar solo
  cambios de estado, a la apertura de la primera sesión del mes siguiente.
  Aproximar apertura ajustada como apertura por cierre ajustado / cierre.
- Referencia pasiva con los mismos tramos y el mismo capital, sin rebalanceo.
  Compra en la apertura inicial. Ambas carteras arrancan en efectivo al
  comienzo de cada tramo y liquidan al cierre final con costes. Valorar
  ambas a cierre diario, incluyendo capital inicial y liquidación.
- Los dos tramos se fijan en 1-ene-2019 a 31-dic-2020 y 1-ene-2021 a
  9-oct-2023. El año 2018 inicializa la media. El 10-oct-2023 marca el
  inicio del histórico reservado.
- Escenario de estrés por lado: comisión de 0,05% con mínimo EUR 1,25,
  EUR 0,90 de plaza, EUR 0,02 de compensación más 0,0008% del nominal y
  10 puntos básicos de fricción adicional. Comparar también el escenario
  inferior con la misma comisión y 5 puntos básicos de fricción, sin
  cargos adicionales de plaza ni compensación. Ambos son supuestos.
- Para avanzar, la caída máxima bajo estrés debe ser al menos 20% menor
  que la pasiva en cada mitad, y la rentabilidad anualizada de cada mitad
  debe quedar a no más de 2 puntos porcentuales por debajo de la pasiva.
  Si falla alguno de los dos requisitos en cualquiera de los tramos,
  se cierra la regla. El estudio de exposición no constituye una señal
  operativa ni certifica los límites de riesgo por operación del Bot 4.

## Resultado del estudio mensual

El replay usa los JSON archivados `SPYI` y `EUNA` en la carpeta de
trabajo. Si se necesita volver a consultar el proveedor, la ventana queda
acotada por HTTP al 10 de octubre de 2023 UTC, excluido. El informe emite
las huellas SHA-256 para detectar cambios en las respuestas.

```bash
mkdir -p etf-archive
for symbol in SPYI EUNA; do
  curl -fsS -A 'Mozilla/5.0' \
    "https://query1.finance.yahoo.com/v8/finance/chart/${symbol}.DE?period1=1483228800&period2=1696896000&interval=1d" \
    -o "etf-archive/$symbol"
done
python -m trading_bot_4.etf_monthly etf-archive
```

| Tramo | Rentabilidad anualizada de la regla | Rentabilidad anualizada pasiva | Caída máxima de la regla | Caída máxima pasiva |
| --- | ---: | ---: | ---: | ---: |
| 2019–2020 | 5,12% | 10,45% | 9,30% | 20,86% |
| 2021–9 oct 2023 | 1,22% | 0,44% | 9,48% | 14,10% |

Resultados netos con costes de estrés. La regla redujo la caída máxima
en ambos periodos y cumplió la puerta en el segundo. En el primero cedió
5,33 puntos de rentabilidad anualizada frente a los 2 permitidos. El
escenario de costes inferiores dio la misma decisión. La regla ejecutó
6 y 14 órdenes, respectivamente, incluidas las liquidaciones de cierre.

Decisión `STOP_HYPOTHESIS`. No se ajusta la ventana de media ni se abre la
prueba final. Los resultados son de una simulación con precios diarios y
unidades continuas, sin verificación de ejecución por lotes.
