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

## Contraste independiente de escala por participación

El histórico de Yahoo para SPYI está expresado en unidades posteriores al
desdoblamiento 25:1 del 23 de febrero de 2026. El archivo oficial de State
Street confirma que el número de participaciones en circulación se
multiplicó exactamente por 25 entre el 20 y el 23 de febrero, junto con
una reducción del NAV por participación en torno a ese factor. La fecha
coincide con el evento corporativo de Yahoo. Se consultó ese evento para
reconstruir unidades, sin evaluar rentabilidades en el tramo reservado.

Para el contraste de desarrollo se convirtieron los NAV diarios en USD de
SPYI a EUR con el cambio de referencia del BCE del mismo día. En 1.461
sesiones comunes del 2 de enero de 2018 al 9 de octubre de 2023, la mediana
del cociente cierre Yahoo / NAV fue 0,04006. Tras multiplicar el cierre
Yahoo por 25, la mediana queda en 1,00155. Ejemplo del 9 de octubre de
2023: el cierre de EUR 6,9752 equivale a EUR 174,38 por participación de
entonces, frente a un NAV convertido de EUR 175,04.

Para EUNA se comparó el NAV publicado en EUR por iShares con el cierre de
Yahoo en 1.443 sesiones comunes del mismo periodo. El cociente mediano fue
1,00086. El 9 de octubre de 2023 se observó un cierre de EUR 4,4776 y un
NAV de EUR 4,45725. No apareció un evento de desdoblamiento posterior al
periodo en la consulta de Yahoo de EUNA.

**Consecuencia para una futura prueba con lotes:** en un tramo de EUR
446,43, el cierre de SPYI de ese día equivale a dos participaciones enteras
antes de comisiones. Tratar EUR 6,9752 como precio histórico unitario
permitiría simular 64 y distorsionaría el efectivo remanente. Las series
quedan contrastadas en escala, con NAV y FX diario como referencias. Esto
no verifica aperturas ejecutables, spreads ni profundidad de Xetra. El
desdoblamiento no cambia la decisión del replay descartado con unidades
continuas.

- [Histórico oficial de NAV de SPYI en USD](https://www.ssga.com/library-content/products/fund-data/etfs/emea/navhist-emea-en-spyi-gy.xlsx)
- [Histórico de NAV de EUNA en la ficha de iShares](https://www.ishares.com/uk/individual/en/products/291770/ishares-core-global-aggregate-bond-ucits-etf)
- [Serie de referencia diaria EUR/USD del BCE](https://data.ecb.europa.eu/data/datasets/EXR/EXR.D.USD.EUR.SP00.A)

## Efecto de los lotes con USD 1.000 virtuales

`python -m trading_bot_4.etf_lot_diagnostics etf-archive` dimensiona compras
hipotéticas en la primera apertura de los 58 meses de desarrollo entre
enero de 2019 y octubre de 2023. Cada apertura se calcula por separado con
EUR 446,43 por activo, unidades enteras y el coste de entrada de estrés
ya documentado. Se usa el precio de apertura reportado por Yahoo y se
restaura el factor 25 para SPYI. No es un replay de una regla de inversión.

| ETF | Participaciones asequibles | Mediana del efectivo sobrante | Máximo | Meses con más de 10% en efectivo |
| --- | ---: | ---: | ---: | ---: |
| SPYI | 2–4 | 20,74% | 32,44% | 51 de 58 |
| EUNA | 82–98 | 0,57% | 1,17% | 0 de 58 |

Con ese presupuesto, simular unidades continuas en SPYI puede sobrestimar
de forma material la exposición históricamente asequible. Cualquier futura
prueba con estos tramos deberá aplicar el lote real y el efectivo sobrante a
la regla y a su referencia. Se trata de fricción histórica, no de un
pronóstico sobre el tamaño de lote después del desdoblamiento. Las aperturas
del proveedor y los costes de estrés siguen siendo aproximaciones de
ejecución. El diagnóstico conserva el tramo reservado y no vuelve a evaluar
la media mensual descartada.

## Alternativa de renta variable con menor precio unitario

El ETF iShares MSCI ACWI UCITS ETF USD (Acc), ISIN **IE00B6R52259**,
cotiza en EUR en Xetra como IUSQ. El emisor publica un TER de 0,20%.
Sigue al MSCI ACWI, con empresas de capitalización grande y mediana.
SPYI sigue la versión IMI del índice, que incluye empresas de
capitalización pequeña.

El histórico IUSQ.DE validó 1.467 sesiones de desarrollo, con el mismo
calendario de EUNA. En 1.443 fechas comunes, el cociente mediano del
cierre de Yahoo sobre el NAV del emisor convertido con el cambio del BCE
fue 1,00064. En las consultas de acciones corporativas de Yahoo no
aparecieron desdoblamientos para IUSQ en los periodos examinados.

Con EUR 446,43 y el mismo escenario de costes por orden, IUSQ permitió
comprar entre 6 y 11 participaciones. En las 58 aperturas mensuales, el
efectivo sobrante mediano fue **5,42%**, frente al **20,74%** de SPYI.
Quedó más del 10% sin invertir en 9 de 58 aperturas, frente a 51 de 58.
La decisión es priorizar **IUSQ como candidato de renta variable** para
futuras pruebas de baja rotación con lotes enteros en este presupuesto.
La selección se basa en granularidad y cobertura histórica. No se
compararon rentabilidades ni se recuperó la regla mensual descartada.
Los precios y costes siguen siendo aproximaciones de ejecución.

A los archivos de SPYI y EUNA se añade la respuesta IUSQ de desarrollo:

```bash
curl -fsS -A 'Mozilla/5.0' \
  'https://query1.finance.yahoo.com/v8/finance/chart/IUSQ.DE?period1=1483228800&period2=1696896000&interval=1d&events=div%2Csplits' \
  -o etf-archive/IUSQ
python -m trading_bot_4.etf_lot_diagnostics etf-archive --include-iusq
```

- [Ficha oficial de iShares](https://www.ishares.com/uk/individual/en/products/251850/ishares-msci-acwi-ucits-etf)
- [Serie de IUSQ.DE](https://finance.yahoo.com/quote/IUSQ.DE/history/)
