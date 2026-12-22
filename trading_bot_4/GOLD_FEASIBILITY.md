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

## Alternativa sin cargo recurrente del emisor

EUWAX Gold II (EWG2.SG, ISIN **DE000EWG2LD7**) es un título de deuda
respaldado por oro físico. Se negocia en Stuttgart en EUR y representa
un gramo de oro por título. Su emisor publica que no cobra gastos
recurrentes del producto, custodia propia ni seguro. El intermediario
puede cobrar por negociar o mantener el valor. El emisor advierte que
la entrada y el spread pueden ser mayores que en EUWAX Gold Core.

Yahoo identificó Stuttgart y EUR y devolvió 1.467 sesiones de desarrollo
con las mismas fechas que 4GLD. Todas presentan apertura y cierre. Se
detectaron 24 sesiones con volumen reportado igual a cero. La mediana
del cociente de cierres EWG2/4GLD fue 1,01456; esa diferencia de nivel
entre dos productos no mide el spread de ninguno.

Con EUR 446,43 y el mismo supuesto de estrés usado para comparar lotes
(se aplica aquí solo como control común), se podían comprar 7–12 títulos
y quedaba una mediana del **6,74%** en efectivo en las 58 aperturas
mensuales. La cifra comparable fue 5,83% para 4GLD y 24,56% para 8PSG.

IBKR publica condiciones diferenciadas para Stuttgart. El mínimo del
plan fijo con enrutamiento directo a esa plaza es EUR 6,00 por orden en
la tabla alemana. Dos mínimos suman EUR 12,00, o 2,69% sobre EUR 446,43,
antes del spread. La tarifa de plaza distingue categorías, entre ellas
productos de inversión y Easy Euwax. No se verificó la categoría
efectiva del instrumento, la disponibilidad en IBKR para una cuenta
concreta ni una cotización bid/ask ejecutable en sesión. El coste fijo
directo sirve para identificar una ruta cara, no como tarifa confirmada
para EWG2.

**Decisión.** EWG2 queda como candidato alternativo de oro para investigar:
tiene buena granularidad y elimina la incertidumbre sobre cargos
recurrentes del emisor. La prioridad para decidir entre EWG2 y 4GLD es
verificar los costes de entrada y salida por plaza y la custodia del
intermediario. No se probó rentabilidad ni se evaluó el tramo reservado.

- [Ficha del emisor de EUWAX Gold II](https://bscommodities.de/ewg2ld/)
- [Ficha de Börse Stuttgart](https://www.boerse-stuttgart.de/de-de/produkte/etps/etcs/stuttgart/ewg2ld-euwax-gold-ii)
- [Tarifas de IBKR en Alemania](https://www.interactivebrokers.com/en/pricing/commissions-stocks.php)
- [Tarifas de plaza de Stuttgart](https://www.interactivebrokers.com/en/accounts/fees/SWBStkFees.php?nhf=T)
- [Serie Yahoo EWG2.SG acotada al desarrollo](https://query1.finance.yahoo.com/v8/finance/chart/EWG2.SG?period1=1514764800&period2=1696896000&interval=1d&events=div%2Csplits)

## Costes de entrada y salida en los documentos PRIIPs

Se contrastó la ficha comercial de ambos productos con la sección 4
del documento oficial de datos fundamentales (KID). Para un ejemplo
de EUR 10.000 y salida al año, los emisores publican:

| Producto | Entrada incluida en el precio | Salida del ejemplo | Coste total ilustrado |
| --- | ---: | ---: | ---: |
| EUWAX Gold II | EUR 59 | EUR 30 (0,30%) | EUR 89 (impacto anual 0,90%) |
| Xetra-Gold | EUR 4 | EUR 0 en composición de costes | EUR 7 (impacto anual 0,07%) |

En Xetra-Gold, las cifras desglosadas del documento no suman el total
ilustrativo. Además, el KID señala EUR 0,02 por título cuando procede un
reembolso en efectivo por impedimento legal para recibir el oro. Esa
cláusula corresponde al reembolso, sin establecer la comisión de venta
en bolsa. Para EUWAX Gold II el documento publica EUR 59 de entrada y
0,30% de salida en el ejemplo. El 0,90% es el impacto anual ilustrado
por el emisor, no la comisión del broker ni un spread medido.

La ausencia de un cargo recurrente del emisor para EUWAX Gold II
convive con costes de entrada y salida. Las cifras del KID no se
extrapolan a EUR 446,43 como cotización ejecutable. Una futura
simulación que use bid/ask observados evitará sumar de nuevo los costes
ya incluidos en esos precios. Custodia del intermediario y corretaje
se tratan aparte.

**Decisión.** Los costes ilustrados refuerzan la prioridad de 4GLD para
la siguiente comprobación de ejecución. Quedan por verificar spread,
tarifa de negociación y custodia efectiva del intermediario. No se
evaluó una estrategia de oro.

- [KID de EUWAX Gold II, sección 4](https://bscommodities.de/files/2026/10/bib_ewg_ii.pdf)
- [KID de Xetra-Gold, sección 4](https://www.xetra-gold.com/fileadmin/backup/en/DE000A0S9GB0.pdf)

## Comprobación de cotización en sesión del 14 de diciembre de 2026

Durante la sesión regular, la ficha pública de Deutsche Börse identificó
el instrumento DE000A0S9GB0 y la plaza Xetra (MIC XETR). Mostró un último
cruce de EUR 110,35 a las 10:22:34 CET. En la consulta, alrededor de las
10:38 CET, ese dato tenía unos 15 minutos de antigüedad. La ficha no
proporcionó dos lados válidos ni tamaños, por lo que ese cruce no permite
estimar el spread de Xetra.

Para el mismo ISIN, el libro público de **Tradegate BSX** mostró EUR
110,39 de bid y EUR 110,42 de ask, con 3.000 títulos en cada lado. La
página marcaba la actualización general de cotizaciones a las **10:38:32
CET** y las identificaba como de tiempo real. No se disponía de un sello
de tiempo específico para ambos lados del instrumento. La diferencia
de EUR 0,03 equivale a **2,72 puntos básicos** sobre el punto medio.
Es una instantánea de Tradegate, con costes y liquidez propios de esa plaza.

A ese ask, cuatro títulos representan EUR 441,68. Usando como supuesto
EUR 1,25 de comisión IBKR por lado y EUR 0,12 de spread para cuatro
títulos, la ida y vuelta ilustrativa en Tradegate suma EUR 2,62
(**0,59%** sobre el nominal de compra). La tabla pública de IBKR para
Tradegate indica tarifa de plaza de EUR 0,00 al añadir o retirar liquidez.
La comisión base depende del plan y del enrutamiento, y ninguna de esas
tablas confirma el coste final de esta orden para una cuenta concreta.
El cálculo excluye custodia y no equivale a un precio garantizado.
El 0,025% mensual de custodia publicado para Xetra-Gold sigue siendo
un cargo a nivel depositario con repercusión al cliente sin verificar.

**Decisión.** Tradegate aporta una referencia observable para una
comparación de plazas. El spread de Xetra y la custodia efectiva siguen
pendientes. No se realizó ninguna operación ni se evaluó una estrategia.

- [Ficha pública de Xetra](https://live.deutsche-boerse.com/etf/xetra-gold-etc)
- [Libro público de Tradegate](https://www.tradegate.de/orderbuch.php?isin=DE000A0S9GB0)
- [Tarifa de plaza de Tradegate publicada por IBKR](https://www.interactivebrokers.com/en/accounts/fees/TRADEGATEStkFees.php?nhf=T)
- [Comisiones de IBKR en Alemania](https://www.interactivebrokers.com/en/pricing/commissions-stocks.php)

## Primera observación de bid/ask de Xetra

El 15 de diciembre de 2026, Onvista publicó dos lados para Xetra
(4GLD, DE000A0S9GB0). El bid fue **EUR 110,51** y el ask **EUR 110,54**,
con **1.217 títulos por lado**. Los sellos de las dos cotizaciones
fueron las **16:50:25 CET** (separados 0,51 segundos). La consulta se
hizo a las 17:05:26 CET y el proveedor marcaba ambos lados como
retrasados (DLY). El spread de EUR 0,03 equivale a **2,71 puntos
básicos** del punto medio. Es una observación de precio y tamaño
en sesión, sin garantía de ejecución en el momento de consulta.

Cuatro títulos suponían EUR 442,16 antes de costes. Con la comisión
mínima de IBKR asumida de EUR 1,25 por lado, el supuesto de plaza
estándar de EUR 0,90 y compensación de EUR 0,02 más 0,0008% por lado,
el coste total de ida y vuelta sumaría **EUR 4,47 (1,01%)** si se
aplica el spread observado. La tarifa de plaza se toma del ejemplo
general de ETF como supuesto para este ETC. Se excluye la custodia,
la latencia y el deslizamiento adicional. La tarifa efectiva para
el contrato y la cuenta sigue sin confirmar. Una observación
retrasada no basta para reducir el escenario de estrés.

- [Observación archivada](4gld_xetra_20261215.json)
- [Ficha de cotizaciones públicas de Onvista](https://www.onvista.de/derivate/ETCs/18869269-A0S9GB-DE000A0S9GB0)
- [Tarifas de Xetra publicadas por IBKR](https://www.interactivebrokers.com/en/accounts/fees/IBIS-StkFees.php?nhf=T)

## Custodia del intermediario y del depositario

IBKR indica en su página pública de tarifas que no cobra custodia propia
y que terceros pueden repercutir sus cargos. La información pública
consultada el 18 de diciembre de 2026 no especifica si se traslada al
titular de 4GLD el 0,025% mensual que publica el emisor para su
depositario, ni cómo se aplicaría el IVA en esa cuenta.

Para dimensionar ese cargo incierto, cuatro títulos valorados en EUR
442,16 constantes representarían EUR 0,11 al mes y EUR 1,33 en doce
meses si se trasladara íntegramente el 0,025% mensual, antes de IVA.
Es una sensibilidad del coste de tenencia. La estimación de EUR 4,47
de ida y vuelta anterior corresponde a la negociación. La consulta de
Onvista se hizo fuera de sesión y no contenía bid ni ask para Xetra.
La observación archivada del 15 de diciembre sigue siendo la referencia
disponible para el spread.

- [Política pública de otros cargos y custodia de IBKR](https://www.interactivebrokers.com/en/pricing/other-fees.php)
- [Custodia del depositario en las preguntas frecuentes de Xetra-Gold](https://www.xetra-gold.com/en/investing-in-gold/faqs/)

## Segunda observación de bid/ask de Xetra

El 21 de diciembre de 2026, Onvista mostró para 4GLD en Xetra un bid
de EUR 109,57 y un ask de EUR 109,60, con 1.187 títulos por lado.
Los sellos correspondían a las 10:17:32 y 10:17:31 CET, respectivamente.
La consulta fue a las 10:52:13 CET. El proveedor marcaba ambos lados
como retrasados (DLY) y tenían unos 35 minutos de antigüedad.
El spread era de EUR 0,03, o 2,74 puntos básicos sobre el punto medio.

Con los mismos supuestos de corretaje, plaza y compensación, la ida
y vuelta de cuatro títulos costaría EUR 4,47 sobre un nominal de EUR
438,40, aproximadamente un 1,02% antes de custodia. La tarifa efectiva
del contrato y la cuenta sigue pendiente de confirmación. Las dos
observaciones muestran una diferencia nominal similar en el libro, con
un alcance limitado para estimar ejecución y deslizamiento.

- [Segunda observación archivada](4gld_xetra_20261221.json)
- [Ficha pública de Onvista](https://www.onvista.de/derivate/ETCs/18869269-A0S9GB-DE000A0S9GB0)

## Tercera observación de bid/ask de Xetra

El 22 de diciembre de 2026 a las 10:32:13 CET, Onvista registró para
4GLD en Xetra un bid de EUR 107,82 (1.179 títulos) y un ask de EUR
107,86 (2.947 títulos). La consulta de las 10:47:16 CET marcaba la
cotización como retrasada (DLY). El spread fue de EUR 0,04, o
3,71 puntos básicos sobre el punto medio, frente a EUR 0,03 en las dos
observaciones anteriores.

Cuatro títulos representaban EUR 431,44 al ask. Con los supuestos de
corretaje, plaza y compensación ya descritos, la ida y vuelta costaría
EUR 4,51 (1,04%) antes de custodia. Las tres observaciones retrasadas
muestran un spread de EUR 0,03–0,04. La tarifa efectiva para el contrato
y la cuenta sigue pendiente de confirmación, por lo que se conserva el
escenario de estrés.

- [Tercera observación archivada](4gld_xetra_20261222.json)
- [Ficha pública de Onvista](https://www.onvista.de/derivate/ETCs/18869269-A0S9GB-DE000A0S9GB0)
