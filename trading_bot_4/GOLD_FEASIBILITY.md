# Trading Bot 4 · Viabilidad de oro físico cotizado

Comprobación del 12 de diciembre de 2026, limitada a los datos de mercado
hasta el 9 de octubre de 2023 para el análisis. Este diagnóstico cuantifica
el solapamiento con los dos ETF seleccionados, sin probar una estrategia.

## Instrumentos y evidencia de mercado

- **Xetra-Gold (4GLD.DE, ISIN DE000A0S9GB0)** cotiza en EUR en Xetra. Es
  un ETC estructurado como título de deuda que da un derecho de entrega
  de un gramo de oro por título, según el emisor. Tiene 1.467 sesiones
  entre enero de 2018 y el corte de desarrollo, en las mismas fechas que
  IUSQ y EUNA. En 722 sesiones comunes, la diferencia absoluta entre el
  último precio diario publicado por el emisor y el cierre de Yahoo tuvo
  una mediana de 0,42 puntos básicos y percentil 95 de 0,98 puntos básicos.
  Se contrastaron cierres, sin inferir cotizaciones de compra o venta.
- **iShares Physical Gold ETC (PPFB.DE, ISIN IE00B4ND3602)** también
  cotiza en EUR en Xetra. El emisor publica un TER del 0,12%. La serie
  consultada empieza el 16 de julio de 2021: solo 574 sesiones de
  desarrollo y ninguna en el primer tramo fijado. Esta cotización
  queda fuera de una comparación que exija ambos tramos.

| Correlación diaria de Pearson de 4GLD | 2019–2020 (505 sesiones) | 2021–9 oct. 2023 (710 sesiones) |
| --- | ---: | ---: |
| Con IUSQ, renta variable global | 0,066 | −0,045 |
| Con EUNA, bonos globales cubiertos a EUR | 0,157 | 0,290 |

Se usan retornos de cierre ajustado a cierre ajustado en EUR. Las
correlaciones son descriptivas y específicas de estos tramos. Con EUR
446,43 y la misma hipótesis de costes de entrada en Xetra del estudio
de ETF, el diagnóstico de lotes de 4GLD en 58 primeras aperturas
mensuales arroja entre 7 y 12 títulos y un remanente mediano del 5,83%.
El cálculo de apertura da una idea de granularidad y no presupone que
el broker admita la orden con esos costes.

## Coste pendiente y decisión

Xetra-Gold publica una tarifa de custodia del 0,025% mensual a nivel
del depositario. El importe trasladado al cliente, más el IVA si
corresponde, depende de su entidad. La tabla general de IBKR para
Alemania no verifica aquí la tarifa aplicable a este ETC, ni el cargo
efectivo de custodia, el spread o la elegibilidad en una cuenta concreta.
La estructura como título de deuda también incorpora el riesgo del
emisor descrito en la documentación.

4GLD pasa la comprobación de cobertura histórica, escala de precios y
granularidad para considerar una exposición adicional. El coste de
tenencia específico sigue pendiente antes de tratarlo como instrumento
ejecutable. No se formuló ni evaluó una regla nueva con oro.

## Fuentes

- [Ficha de Xetra-Gold, estructura y custodia](https://www.xetra-gold.com/en/investing-in-gold/faqs/)
- [Tabla histórica enlazada desde el emisor](https://charts3.equitystory.com/chart/dbcommodities_new/English/history/)
- [Serie Yahoo 4GLD.DE acotada al desarrollo](https://query1.finance.yahoo.com/v8/finance/chart/4GLD.DE?period1=1483228800&period2=1696896000&interval=1d&events=div%2Csplits)
- [Ficha del iShares Physical Gold ETC](https://www.ishares.com/uk/individual/en/products/258441/ishares-physical-gold-etc-fund)
- [Serie Yahoo PPFB.DE acotada al desarrollo](https://query1.finance.yahoo.com/v8/finance/chart/PPFB.DE?period1=1483228800&period2=1696896000&interval=1d&events=div%2Csplits)

## Alternativa con cargo anual publicado

Invesco Physical Gold ETC (8PSG.DE, ISIN **IE00B579F325**) es un certificado
respaldado por oro físico que cotiza en EUR en Xetra. La ficha del emisor
indica un cargo fijo **del 0,12% anual**, deducido del valor del certificado.
Si un estudio emplea los precios históricos de este producto, ese cargo
del emisor no se resta una segunda vez. Falta verificar si una cuenta
concreta aplica cargos adicionales y cuáles serían los costes efectivos
de negociación y el spread.

La serie de desarrollo reporta **1.467 sesiones comunes** con IUSQ, EUNA
y 4GLD. La correlación diaria entre 8PSG y 4GLD fue 0,90 usando los cierres
ajustados, una comprobación de exposición y no de precios de ejecución.
Las consultas de acciones corporativas de Yahoo no devolvieron
desdoblamientos de 8PSG en las ventanas consultadas.

El coste del emisor es explícito, pero el precio por participación
empeora la granularidad histórica. Con EUR 446,43 y el mismo escenario de
estrés de entrada, en las 58 primeras aperturas mensuales de desarrollo
se compraban **2–4 títulos**, frente a 7–12 de 4GLD. La mediana de efectivo
restante fue **24,56%**, frente a **5,83%** de 4GLD. En 45 de las 58
aperturas quedaba más del 10% en efectivo, frente a 7 en 4GLD.

**Decisión.** Conservar 8PSG como alternativa investigable por la
transparencia del cargo del emisor. Para simulaciones con EUR 446,43 por
tramo, 4GLD ofrece mejor granularidad, condicionado a verificar su
custodia y negociación. 8PSG no resuelve a la vez el problema de costes
verificados y el de lotes pequeños. La comparación no evalúa una
estrategia ni usa el tramo final para medir rentabilidad.

- [Ficha oficial de Invesco](https://www.invesco.com/content/dam/invesco/emea/en/product-documents/etf/share-class/factsheet/IE00B579F325_factsheet_en.pdf)
- [Serie Yahoo 8PSG.DE acotada al desarrollo](https://query1.finance.yahoo.com/v8/finance/chart/8PSG.DE?period1=1483228800&period2=1696896000&interval=1d&events=div%2Csplits)
