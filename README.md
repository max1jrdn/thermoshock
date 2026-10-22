# ThermoShock — simulador distribuido de shock séptico

Simulador fisiológico en tiempo real de la evolución de un shock séptico, repartido
entre dos computadores: uno genera las señales a partir de modelos publicados y el
otro las recibe, almacena y grafica en una interfaz web, desde la cual se pueden
modificar los parámetros de la simulación en caliente.

Proyecto de Ingeniería Civil Biomédica, Universidad de Valparaíso.

![Interfaz con el modelo de Relouw](docs/01-interfaz-relouw-hemodinamia.png)

*Cuadro de shock séptico en curso: PAM 55,7 mmHg (hipotensión, marcada en rojo),
FC 123,5 lpm (taquicardia) y FR 27,7 rpm (taquipnea), con severidad en 1,5 y soporte
vasopresor en 0,2.*

---

## Tabla de contenidos

- [Qué resuelve](#qué-resuelve)
- [Arquitectura](#arquitectura)
- [Modelos fisiológicos](#modelos-fisiológicos)
- [Decisiones de diseño](#decisiones-de-diseño)
- [Instalación](#instalación)
- [Uso](#uso)
- [Parámetros de la simulación](#parámetros-de-la-simulación)
- [Estructura del repositorio](#estructura-del-repositorio)
- [Limitaciones conocidas](#limitaciones-conocidas)
- [Referencias](#referencias)

---

## Qué resuelve

Entrenar o probar software de monitoreo clínico requiere señales fisiológicas que
evolucionen de forma realista, y un paciente en shock séptico evidentemente no es
una fuente de datos disponible para eso.

ThermoShock genera esas señales a partir de modelos matemáticos publicados, de modo
que la evolución temporal no es arbitraria: la fiebre, la caída de la presión arterial
media y la taquicardia aparecen acopladas entre sí a través de un índice inflamatorio
común, como ocurre fisiológicamente.

Las cinco variables simuladas son:

| Variable | Unidad | Modelo de origen |
|---|---|---|
| Temperatura corporal | °C | Coiffard et al. (cosinor modulado por inflamación) |
| Presión arterial media (PAM) | mmHg | Relouw et al. (Windkessel + barorreflejo) |
| Frecuencia cardíaca (FC) | lpm | Relouw et al. |
| Frecuencia respiratoria (FR) | rpm | Relouw et al. |
| Índice inflamatorio (I_bio) | adimensional, 0–1 | Relouw et al. (TNF, IL-6, IL-10) |

---

## Arquitectura

El sistema usa **dos canales de comunicación en sentidos opuestos**, y esa es su
decisión de diseño central:

```
        PC1  (generación)                        PC2  (recepción y visualización)
┌────────────────────────────┐          ┌────────────────────────────────────────┐
│  data_gen.py               │          │  server.py                             │
│   ├─ InflammationRelouw    │          │                                        │
│   ├─ TempCosinorCoiffard   │          │   ┌──────────────┐                     │
│   ├─ RespRelouw            │          │   │ hilo TCP     │ ──┐                 │
│   └─ HemoRelouwSimple      │          │   └──────────────┘   │                 │
│            │               │          │                      ▼                 │
│            ▼               │  JSON    │              queue.Queue               │
│  client.py  ───────────────┼─────────>│                      │                 │
│                            │ TCP:65432│                      ▼                 │
│                            │   20 Hz  │   ┌──────────────────────────┐         │
│                            │          │   │ hilo escritor → SQLite   │         │
│                            │          │   └──────────────────────────┘         │
│                            │          │                                        │
│   GET /get_config          │  HTTP    │   Flask  ──> index.html (Plotly)       │
│  <─────────────────────────┼──────────│   /get_signal  /set_config /get_config │
└────────────────────────────┘ Flask:5000└────────────────────────────────────────┘
```

**Canal de datos (PC1 → PC2):** socket TCP crudo en el puerto 65432. Cada muestra
viaja como un objeto JSON terminado en `\n`, a 20 Hz.

**Canal de control (PC2 → PC1):** HTTP sobre Flask. PC1 consulta `/get_config` cada
10 iteraciones y aplica los cambios en caliente, sin reiniciar la simulación.

---

## Modelos fisiológicos

El acoplamiento entre modelos es lo que hace que la simulación sea coherente y no
cinco señales independientes moviéndose en paralelo:

```
  InflammationRelouw2024  ──>  I_bio(t)  ──┬──>  TempCosinorCoiffard2023  ──>  T
         (TNF, IL-6, IL-10)                │
                                           ├──>  RespRelouw               ──>  FR
                                           │                                   │
                                           └──>  HemoRelouwSimple  <───────────┘
                                                                     ──>  PAM, FC
```

- **`InflammationRelouw2024`** integra un sistema reducido de ecuaciones
  diferenciales para TNF, IL-6 e IL-10 y los combina, con pesos `w1`, `w2`, `w3`, en
  un índice inflamatorio adimensional `I_bio(t)`. Este índice es el *driver* de todo
  lo demás.
- **`TempCosinorCoiffard2023`** modela la temperatura como un cosinor circadiano
  (periodo de 24 h) cuyo **mesor y amplitud efectivos varían en el tiempo** en función
  de `I_bio`. Esto reproduce un hallazgo clínico del trabajo original: en sepsis no
  solo cambia la temperatura media, también se aplana el ritmo circadiano.
- **`HemoRelouwSimple`** combina un modelo tipo Windkessel con barorreflejo: al caer
  la PAM, el barorreflejo eleva la FC, que es la respuesta compensatoria real.
- **`RespRelouw`** eleva la FR con la inflamación, reproduciendo la taquipnea.

---

## Decisiones de diseño

### Por qué TCP para los datos y HTTP para la configuración

Son dos problemas distintos y se resolvieron por separado:

- Los **datos** son un flujo continuo, unidireccional, a frecuencia fija. Un socket
  TCP tiene mucho menos overhead por muestra que una petición HTTP, y a 20 Hz esa
  diferencia importa. Además TCP garantiza orden y entrega, que es lo que se necesita
  para una serie temporal.
- La **configuración** es esporádica, bidireccional y la dispara un humano moviendo
  un control en el navegador. Ahí HTTP es lo natural, y permite que la interfaz web
  y el generador no tengan que compartir ningún protocolo propio.

### Delimitación por `\n` y buffer de reensamblado

TCP es un flujo de bytes, no de mensajes: un `recv()` puede devolver medio JSON, o
dos JSON pegados. El receptor acumula en un buffer y corta por `\n`, procesando solo
las líneas completas y conservando el resto para la siguiente lectura.

Ignorar esto es el error clásico en comunicación por sockets, y se manifiesta como
errores de decodificación JSON intermitentes bajo carga.

### Productor-consumidor para la escritura en base de datos

El hilo TCP **no escribe en SQLite**. Deposita cada muestra en una `queue.Queue` y un
hilo escritor dedicado consume de esa cola.

La razón es que una escritura en disco con `commit` tarda bastante más que el período
de muestreo de 50 ms. Si el hilo receptor escribiera directamente, el buffer del
socket se llenaría y se perderían muestras. Con la cola de por medio, la recepción
nunca se bloquea por el almacenamiento, y la cola absorbe los picos de latencia.

### Frecuencia de 20 Hz

Las variables simuladas son todas de dinámica lenta: temperatura, PAM, FC y FR
evolucionan en escalas de segundos a horas. 20 Hz excede con holgura lo necesario
para representarlas, y está elegido para que la interfaz se vea fluida —el ojo
percibe actualización continua sobre ~10 Hz— sin saturar el enlace ni la base de datos.

### Configuración mutable con lock

`current_config` en el servidor es accedido por el hilo de Flask (escritura desde la
web) y leído por el endpoint que consulta PC1. El acceso está protegido con
`threading.Lock()` para evitar que PC1 lea un diccionario a medio actualizar.

---

## Instalación

Clonar el repositorio en **ambos** computadores:

```bash
git clone https://github.com/max1jrdn/thermoshock.git
```

### PC2 (servidor, recepción y web)

```bash
cd PC2
pip install -r ../requirements.txt
python server.py
```

Anotar la dirección IP del PC2 en la red local (`ipconfig` en Windows,
`ifconfig` o `ip addr` en macOS/Linux).

### PC1 (generador)

Indicar la IP del PC2 mediante variable de entorno:

```bash
cd PC1
pip install -r ../requirements.txt

export THERMOSHOCK_HOST=192.168.x.x    # Windows: set THERMOSHOCK_HOST=192.168.x.x
python client.py
```

> Sin la variable de entorno, `client.py` usa `127.0.0.1`, de modo que todo el
> sistema corre en un solo computador sin modificar nada.

### Orden de arranque

**Primero PC2, después PC1.** `client.py` intenta conectar el socket al iniciar y
termina si no encuentra servidor.

---

## Uso

Abrir en el navegador:

```
http://<IP-del-PC2>:5000/
```

### Cómo está organizada la interfaz

La vista no muestra las cinco variables juntas, sino **dos paneles correspondientes a
los dos modelos**, que se alternan con el botón **Cambiar método**:

| Panel | Variables | Modelo |
|---|---|---|
| Temperatura corporal | TEMP | Coiffard et al. |
| Respuesta inflamatoria, hemodinamia y ventilación | PAM, FC, FR, I_bio | Relouw et al. |

Esa separación es coherente con el origen de los modelos: no mezcla en un mismo panel
variables que provienen de formulaciones distintas.

![Panel del modelo de Coiffard](docs/02-interfaz-coiffard-temperatura.png)

*Panel de temperatura, con la perilla de ajuste de fiebre (ΔT) y los controles globales
que viajan de PC2 a PC1.*

Cada variable tiene además **su propia perilla** junto al valor numérico —ajuste de
fiebre, PAM objetivo, tono simpático, drive respiratorio y amplificación de la
respuesta inflamatoria—, que actúan sobre esa variable sin alterar las demás. Los
controles globales de abajo (severidad, soporte vasopresor, velocidad de evolución)
afectan a todo el cuadro, y los **presets de escenario** —shock leve, moderado y
severo— fijan combinaciones predefinidas de esos parámetros en un clic.

El botón **Pausar** congela la visualización sin detener la adquisición, y el
encabezado informa el estado de la conexión con PC1 y el índice de tiempo de la
simulación.

Los datos quedan almacenados en `PC2/signals_data.db` (SQLite), en la tabla `signals`.

---

## Parámetros de la simulación

| Parámetro | Rango | Efecto |
|---|---|---|
| `severidad` | 0,0 – 2,0 | Intensidad global del cuadro séptico |
| `soporte_vasopresor` | 0,0 – 1,0 | Simula el efecto de vasopresores sobre la PAM |
| `factor_tiempo` | 0,25 – 4,0 | Acelera o ralentiza la dinámica temporal |
| `offset_T` | °C | Ajuste directo de temperatura |
| `offset_PAM` | mmHg | Ajuste directo de presión arterial media |
| `offset_FC` | lpm | Ajuste directo de frecuencia cardíaca |
| `offset_FR` | rpm | Ajuste directo de frecuencia respiratoria |
| `factor_Ibio` | 0,0 – 2,0 | Amplifica o atenúa el índice inflamatorio |

Además de ajustarlos a mano, la interfaz ofrece tres **presets de escenario**
—shock leve, moderado y severo— que fijan combinaciones predefinidas de estos
parámetros, de modo que la misma trayectoria clínica puede reproducirse de forma
consistente entre una demostración y otra.

El `factor_tiempo` es lo que hace usable la simulación: el shock séptico evoluciona
en horas, y acelerarlo permite observar la trayectoria completa en minutos.

---

## Estructura del repositorio

```
thermoshock/
├── PC1/                      Generación de señales
│   ├── data_gen.py           Modelos fisiológicos
│   └── client.py             Cliente TCP + consulta de configuración
├── PC2/                      Recepción, almacenamiento y web
│   ├── server.py             Servidor TCP + Flask + SQLite
│   └── templates/
│       └── index.html        Interfaz web (Plotly)
├── docs/                     Capturas e informe técnico (PDF y fuente LaTeX)
├── requirements.txt
└── README.md
```

---

## Autoría y alcance

El desarrollo partió de **código base entregado por el docente del curso** para el
cliente TCP, el servidor y la estructura inicial de la página web. Sobre esa base se
construyó lo siguiente, que constituye el aporte propio de este proyecto:

| Componente | Aporte |
|---|---|
| `PC1/data_gen.py` | **Escrito completo.** Las cuatro clases de modelos fisiológicos, su acoplamiento a través del índice inflamatorio y la función `generate_all_signals(config)` con sus parámetros ajustables |
| `PC1/client.py` | Consulta periódica de configuración al endpoint `/get_config`, integración con `data_gen` y envío de cada muestra en JSON por el socket |
| `PC2/server.py` | Parseo de los paquetes JSON con buffer de reensamblado, endpoints `/get_signal`, `/set_config` y `/get_config`, diccionario de configuración compartido y persistencia en SQLite mediante cola y hilo escritor |
| `PC2/templates/index.html` | Reorganización completa de la interfaz como monitor multiparámetro: panel negro, trazados coloreados, panel numérico lateral, perillas por variable y presets de escenario |

---

## Limitaciones conocidas

- **Un solo cliente.** `tcp_listener()` acepta una conexión y entra en su bucle de
  lectura. Si PC1 se cae, hay que reiniciar el servidor: no hay reconexión automática.
- **Estado global sin persistencia.** `current_config` y `current_data` viven en
  memoria; al reiniciar el servidor se pierde la configuración ajustada.
- **Sin autenticación.** El servidor escucha en `0.0.0.0` y cualquiera en la red local
  puede modificar la simulación. Es aceptable para una red de laboratorio, no para
  otra cosa.
- **Los modelos están simplificados** respecto de las publicaciones originales. El
  objetivo es reproducir la forma cualitativa de la evolución, no predecir valores
  en un paciente concreto.
- **No es un dispositivo médico** y no puede usarse con fines clínicos ni
  diagnósticos.

---

## Referencias

Los modelos implementados se basan en los trabajos de **Coiffard et al.**
(ritmo circadiano de temperatura corporal en sepsis) y **Relouw et al.**
(modelo inflamatorio y hemodinámico en shock séptico). Las referencias completas
están en el informe en `docs/informe-thermoshock-ieee.pdf`.

---

## Stack

`Python 3.11` · `Flask` · `sockets TCP` · `SQLite` · `NumPy` · `Plotly` ·
`HTML` · `JavaScript`
