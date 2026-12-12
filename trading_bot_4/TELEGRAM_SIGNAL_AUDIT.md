# Trading Bot 4 · Auditoría exploratoria de señales públicas

Muestra recogida el 12 de diciembre de 2026. Se usaron vistas públicas de
Telegram y consultas de mercado de solo lectura.

## Crypto Signals

El canal enlazado desde [su web](https://cryptosignals.org/) publicó 100
mensajes visibles entre el 3 de noviembre y el 11 de diciembre UTC en las
cinco páginas consultadas. En el texto de 19 mensajes se encontraron
instrumento, dirección, entrada, stop y objetivo. Al conservar la primera
publicación visible de cada combinación idéntica de esos cinco campos
quedaron 15 configuraciones. Las 11 publicaciones sin texto quedaron fuera
del recuento de señales legibles. Las repeticiones podrían corresponder a
intentos separados. Esta deduplicación sirve para la comprobación de
calidad, no para calcular un retorno histórico.

- Dos configuraciones de JCTUSDT tenían niveles incoherentes con la
  dirección. En el corto, el objetivo quedaba por encima de la entrada.
  En el largo, el stop quedaba por encima de la entrada. [Corto](https://t.me/cryptosignals0rg/19876) · [Largo](https://t.me/cryptosignals0rg/19895)
- En el corto de AKEUSDT, los niveles publicados daban unos 2,18 a 1
  antes de costes, frente al 3 a 1 anunciado. [Señal](https://t.me/cryptosignals0rg/19918)
- Para las 13 configuraciones con niveles ordenados, se intentó consultar
  las 15 primeras velas completas de un minuto posteriores a la
  publicación en perpetuos USD-M de Binance. Doce tuvieron velas:
  10 entradas anunciadas quedaron fuera del rango de todas esas velas.
  Binance devolvió HTTP 400 para BEAMUSDT. Que dos entradas sí aparecieran
  en el rango solo confirma un precio observado en ese mercado.
- Ejemplo: el largo instantáneo de LSKUSDT publicó 0,27 USDT. La primera
  vela completa posterior abrió cerca de 0,159 USDT en perpetuos Binance
  y Bybit. [Publicación](https://t.me/cryptosignals0rg/19917) · [API Binance](https://fapi.binance.com/fapi/v1/klines?symbol=LSKUSDT&interval=1m&startTime=1794461400000&limit=1)

Los identificadores revisados para la comprobación de precio fueron 19872,
19873, 19874, 19876, 19893, 19895, 19896, 19917, 19918, 19919, 19921,
19942, 19943, 19952 y 19953. Los dos mensajes de niveles incoherentes
quedan fuera del denominador de entradas alcanzables. La plaza exacta y
la ejecución original no estaban publicadas en los mensajes examinados.
Este contraste detecta discrepancias contra una referencia independiente,
pero no atribuye ganancias ni pérdidas al canal.

## Otros canales

- Binance Killers anunció cerca del 400% mensual tras seis señales VIP.
  La publicación y su imagen no aportan un libro de las seis operaciones
  con entradas, salidas, riesgo, capital y costes verificables.
  [Publicación](https://t.me/binancekillers/22227)
- Wolf of Trading publicó una idea larga en ONTUSDT basada en un retesteo
  de directriz y doble suelo. El texto y el gráfico consultados no aportan
  un conjunto inequívoco de entrada, stop, objetivo e invalidación que
  permita reproducir ese ejemplo como regla. [Publicación](https://t.me/wolfoftrading/6608)
- La vista de noticias de FxPremiere contenía comentarios de mercado. La
  vista pública de su grupo de prueba no permitió leer un historial.
  [Noticias](https://t.me/s/fxpremierenews) · [Grupo de prueba](https://t.me/s/forexsignalstrialgroup)

## Decisión

Ninguno de los ejemplos comprobados respalda incorporar una estrategia.
Para investigar una fuente futura se necesita una captura contemporánea
de las publicaciones, una plaza e instrumento inequívocos, niveles
coherentes y reglas para órdenes sin llenar, cambios, cancelaciones y
vencimiento. La prueba PAPER deberá reconciliar PnL sobre el patrimonio
después de spread, comisiones y financiación si aplica. Una ventana pública
retrospectiva no garantiza que estén incluidas publicaciones editadas o
eliminadas. El histórico reservado de Trading Bot 4 permanece fuera de
este estudio.
