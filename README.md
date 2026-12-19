# sfactura · tus gastos entran solos, tus facturas salen en segundos

Una herramienta para autónomos con las dos mitades del papeleo de cada trimestre. Por un lado **entra**: haces una foto al tique de la gasolinera o subes el PDF de la imprenta, y la IA saca el proveedor, el NIF, el número, la fecha, el IVA y el total, y comprueba que cuadran. Por el otro **sale**: escribes «3 horas de diseño web a Ana López a 40 €» y tienes el borrador de la factura, que emites con su número correlativo y su registro VeriFactu. Al final del trimestre, el 303 y el 130 ya están calculados.

- **Lectura de gastos con IA**, en directo: los campos se van rellenando según el modelo los encuentra, y lo que ha leído se marca sobre el propio papel. Si haces clic en una palabra del documento, se copia en el campo en el que estés.
- **Comprobado en código, no a ojo**: la letra del NIF, que la fecha esté de verdad en el papel, que base + IVA − IRPF dé el total, y si ya tienes ese mismo gasto. Lo dudoso sale marcado en ámbar para que lo mires.
- **Sin IA también funciona**: si el modelo no responde, sfactura saca del texto el NIF, el número, la fecha y los importes por su cuenta.
- **Recuerda a tus proveedores**: al confirmar un gasto guarda su nombre bien escrito, la categoría y qué parte es deducible. La próxima vez, si todo cuadra, el tique se lee al momento sin llamar al modelo.
- **Varios a la vez**: arrastras diez PDF y se leen uno detrás de otro mientras sigues trabajando.
- **Cámara del móvil**: detecta el papel, puedes ajustar las esquinas y lo endereza antes de subirlo. Se instala como app (PWA). Las fotos HEIC del iPhone también valen.
- **Factura desde una frase**, con el cliente sacado de tu agenda, el IVA incluido o no, la retención y el vencimiento.
- **Editor con el papel en directo**: mientras escribes, a la derecha se ve la factura tal como saldrá en el PDF.
- **Emitir de verdad**: numeración correlativa por serie y año, factura simplificada o completa según toque, rectificativas, y una vez emitida no se puede cambiar ni borrar.
- **Cobros**: marcas cuándo te han pagado cada factura y ves lo que te deben y lo que ya ha vencido.
- **Facturas que se repiten** cada mes, trimestre o año: en su fecha aparece el borrador, con el mes cambiado en los conceptos.
- **Presupuestos** con su propia numeración y su PDF; cuando el cliente dice que sí, se convierten en factura con un clic.
- **Envío por correo** desde tu propia dirección, con el PDF adjunto.
- **El trimestre de un vistazo**: lo que ha salido y lo que ha entrado, día a día, el modelo 303, el 130 y en qué se te va el dinero. Y el libro de facturas y gastos en Excel.
- Todo cifrado por cuenta, modo claro y oscuro, móvil y escritorio.

## Cómo lee una factura de gasto

Son tres pasos, y solo uno usa el modelo:

1. **Leer el papel.** Si el PDF trae texto, se saca con `pdftotext` con la posición de cada palabra (una décima de segundo). Si es una foto o un escaneo, pasa por **Tesseract** en español dos veces: una buscando texto suelto (los importes de la columna derecha de un tique) y otra por bloques, y se juntan. Antes se corrige la orientación de la foto y, después, la inclinación de las filas, para que «TOTAL» y «59,82» queden en la misma línea aunque el tique esté torcido. Un tique fotografiado tarda unos 2 segundos.
2. **Entenderlo.** El texto, ordenado por filas, va a **qwen2.5:7b** (Ollama, en el mismo servidor) con un esquema JSON que Ollama obliga a seguir: proveedor, NIF, número, fecha, concepto, categoría, las bases con su tipo de IVA, la retención y el total. La respuesta llega por trozos y cada campo se enseña en cuanto está completo. Es una sola llamada por documento, a temperatura 0. En este servidor, sin GPU, tarda entre medio minuto y dos minutos según la carga.
3. **Comprobarlo.** El modelo propone y el código decide:
   - el NIF tiene que tener la letra de control bien y no puede ser el tuyo (en una factura de gasto tú eres el cliente); si no vale, se busca uno válido en el papel;
   - la fecha tiene que aparecer en el documento;
   - base + cuota − retención tiene que dar el total; si no cuadra, se intenta con los importes que hay escritos en el papel y se ajusta el tipo de IVA al más cercano de los que existen;
   - para cada dato se busca dónde está escrito, y ese recuadro es el que se ve sobre la imagen.

Lo que el código ha tenido que cambiar o no ha podido confirmar queda marcado para revisar. Por ejemplo, si el OCR lee «Ss.» donde pone «S.L.», el nombre se corrige y se marca. Un gasto solo cuenta en el trimestre cuando lo confirmas.

**Proveedores que ya conoces.** Al confirmar un gasto con NIF, sfactura guarda cómo se llama ese proveedor, su categoría y la parte deducible. En la base no queda el NIF en claro: se busca por una huella HMAC que solo sabe calcular tu cuenta, y los datos van cifrados. Cuando llega otro documento con ese NIF, el código intenta leerlo solo (número, fecha e importes) y, si cuadra, no se llama al modelo: tarda lo que el OCR. Si algo no encaja, lo lee el modelo como siempre, y el nombre y la categoría se toman de lo que ya sabía. Desde Ajustes se puede olvidar a un proveedor.

Los tiques sin tu NIF son facturas simplificadas: su IVA no se puede deducir, y sfactura lo pasa a gasto para el IRPF. También puedes indicar qué parte de un gasto es de la actividad (el 50 % del móvil, por ejemplo).

## Factura desde una frase

La frase va al mismo modelo con otro esquema: cliente, líneas (concepto, cantidad, precio, IVA), si los precios llevan el IVA dentro, la retención, la fecha y los días para pagar. Luego, otra vez, el código:

- busca el cliente en tu agenda aunque lo escribas sin tildes o a medias;
- si dices «IVA incluido», divide el precio para dejar la base (60 € con IVA → 49,5868 € + 21 %);
- un IVA del 0 % solo se acepta si la frase dice «exento»; si no, pone tu IVA habitual;
- si la frase no habla de retención, usa la de tus ajustes.

El resultado es siempre un **borrador**: lo revisas en el editor antes de emitirlo.

## Emitir y VeriFactu

Al emitir, la factura recibe el siguiente número de su serie en ese año (`2026-0001`, o `A2026-0001` con serie; las rectificativas llevan su propia serie, `R2026-0001`). La fecha no puede ser anterior a la de la última factura de la serie. Desde ese momento la factura no se puede cambiar ni borrar: si hay un error, se hace una rectificativa, que copia las líneas en negativo y guarda el motivo.

Cada factura emitida genera su **registro de alta** con el formato de VeriFactu (Real Decreto 1007/2023 y Orden HAC/1177/2024): la huella SHA-256 de sus datos encadenada a la del registro anterior, y un **código QR** en el PDF con la dirección de cotejo de la AEAT. En Ajustes se puede comprobar que la cadena está entera; si alguien tocara una factura del medio, se rompería ahí.

Es un **modelo de prueba**: los registros no se envían a la AEAT y el QR apunta a su entorno de pruebas. Así lo dice el propio PDF («Registro VeriFactu de prueba · no remitido a la AEAT»). Para usarlo de verdad haría falta el envío con certificado digital y darse de alta como sistema informático de facturación.

El PDF se escribe a mano, sin librerías: Helvetica con las medidas de cada letra para partir bien las líneas, la tabla de conceptos con saltos de página, los totales en el color que elijas y el QR dibujado como vectores.

## Cobros, facturas que se repiten y presupuestos

- **Cobros.** Una factura emitida está *por cobrar* hasta que la marcas como cobrada (con la fecha del pago), y *vencida* si ya pasó su vencimiento. Lo que se debe tiene en cuenta las rectificativas: si una la deja a cero, ya no se espera nada. El trimestre y el registro de facturas avisan de lo pendiente.
- **Repetir.** Desde una factura eliges *cada mes, cada trimestre o cada año* y la fecha de la próxima. Cuando llega el día, aparece un borrador con el mismo cliente y las mismas líneas, que revisas y emites tú: nunca se emite sola. Si un concepto dice el mes («Cuota de diciembre de 2026»), cada borrador pone el suyo. Se puede pausar o quitar.
- **Presupuestos.** Se numeran aparte (`P2026-001`), se preparan con el mismo editor o desde una frase, valen 30 días por defecto y tienen su propio PDF. Al convertirlo en factura, queda *aceptado* y se crea el borrador con una nota que lo cita.

## Envío por correo

Cada cuenta conecta su propio servidor de salida (SMTP con STARTTLS o SSL): las facturas y los presupuestos salen desde tu dirección, con el PDF adjunto, y las respuestas te llegan a ti. La contraseña se guarda cifrada con la clave de tu cuenta y el navegador nunca la vuelve a recibir. Solo se conecta a servidores de internet (nunca a la red interna del servidor) y hay un límite de envíos por hora. Sin correo conectado, el botón *Enviar* abre tu programa de correo con el mensaje escrito y descarga el PDF para adjuntarlo.

## El trimestre

- **Modelo 303**: el IVA de tus facturas menos el IVA deducible de los gastos confirmados, por tipo.
- **Modelo 130** (estimación directa): el 20 % del rendimiento acumulado desde enero, menos las retenciones que te han hecho y lo pagado en los trimestres anteriores.
- **Día a día**: las facturas por encima de la línea y los gastos por debajo, cada una en su fecha.
- **Libro en Excel** del trimestre o del año, con las facturas emitidas, los gastos y el resumen. El `.xlsx` también se escribe a mano.

Los cálculos son orientativos: conviene revisarlos con la gestoría antes de presentar nada.

## Cifrado por cuenta

Los datos de cada factura, de cada gasto, de los clientes, tu perfil fiscal y los documentos que subes se guardan cifrados con AES-256-GCM y una clave que es solo de tu cuenta. En claro solo quedan el correo, el nombre, las fechas, los estados y los números de factura (los necesita la numeración correlativa).

Esa clave no se guarda nunca tal cual. Va envuelta tres veces:

- con tu **contraseña** (PBKDF2-SHA256), para entrar;
- con una **clave de recuperación** que se enseña una sola vez al crear la cuenta;
- con el **token de cada sesión**, del que en la base solo queda la huella.

Con la base de datos sola no se puede leer nada. Al borrar la cuenta se borran también sus archivos. Desde Ajustes puedes descargar todo lo tuyo en JSON o en Excel.

## La base de datos

Usa **SBD**, un motor de base de datos propio con su lenguaje en español, embebido en la aplicación (sin servidor aparte). Las tablas se crean con migraciones en `api/migraciones/`; la numeración de facturas tiene una restricción única por serie y año, y la emisión va en una transacción.

## Ponerlo en marcha

Necesita Python 3.10 o posterior y:

- los paquetes `cryptography`, `Pillow` y `qrcode`;
- `tesseract-ocr` con el idioma español (`tesseract-ocr-spa`) y `poppler-utils`;
- `libheif-examples` para las fotos HEIC del iPhone (opcional);
- [Ollama](https://ollama.com) con el modelo `qwen2.5:7b`.

```bash
python3 servidor.py                      # http://127.0.0.1:8114, datos en ./datos
python3 servidor.py --puerto 9000 --datos /otra/carpeta
```

Otras opciones: `--publico` (detrás de un proxy con HTTPS), `--sin-registro` (no deja crear cuentas nuevas) y `--sin-copias`. El modelo y la dirección de Ollama se cambian con `SFACTURA_MODELO` y `SFACTURA_OLLAMA`.

En `despliegue/` están el servicio de systemd, la configuración de Apache (con la lectura en directo sin búfer) y el guion que lo instala.

## Pruebas

```bash
python3 -m unittest discover -s pruebas -t .     # núcleo fiscal, VeriFactu, lectura y la API entera
python3 pruebas/navegador.py                     # de punta a punta en Chromium (Playwright)
```

Las dos usan un Ollama falso (`pruebas/ollama_falso.py`), así que no hace falta el modelo, y el envío de correo se prueba con un SMTP falso (`pruebas/smtp_falso.py`). La del navegador crea una cuenta, sube un tique y una factura, confirma un gasto, comprueba que el mismo proveedor se lee después sin el modelo, emite una factura desde una frase, la cobra y la pone a repetir, convierte un presupuesto en factura, descarga el PDF, mira el trimestre y hace capturas en escritorio y móvil, en claro y oscuro. `pruebas/crear_ejemplos.py` vuelve a generar los documentos de ejemplo (todos inventados).

## Estructura

```
servidor.py            servidor HTTP, rutas de la API y archivos estáticos
api/
  sfactura.py          cuentas, gastos, facturas, emisión y trimestre
  extras.py            proveedores, cobros, repetidas, presupuestos y correo
  lectura.py           OCR y texto de los PDF, filas e inclinación
  extraer.py           el esquema para el modelo y las comprobaciones
  frase.py             la factura desde una frase
  fiscal.py            NIF, importes, fechas e IVA
  verifactu.py         registros de alta, huellas y QR
  pdf.py, metricas.py  el PDF de la factura
  xlsx.py              el libro en Excel
  trimestre.py         303, 130 y el día a día
  cifrado.py           las claves de cada cuenta
  migraciones/         las tablas en SBD
sbd/                   el motor de base de datos
web/                   la interfaz (HTML, CSS y JavaScript sin dependencias)
pruebas/               pruebas, Ollama falso y documentos de ejemplo
despliegue/            systemd y Apache
```

## Límites

- El modelo corre en CPU: leer un documento lleva de 30 segundos a 2 minutos. Mientras tanto se puede seguir trabajando.
- Hasta 15 MB por documento, 3 páginas por PDF, 5.000 gastos, 5.000 facturas, 3.000 presupuestos, 50 facturas que se repiten y 400 MB de archivos por cuenta.
- La lectura sin modelo de un proveedor conocido solo se usa si todo cuadra con un único tipo de IVA; las facturas con varios tipos pasan siempre por el modelo.
- Hasta 40 correos por hora y cuenta, a un máximo de 3 direcciones cada uno.
- VeriFactu es un modelo de prueba y no se comunica con la AEAT.
