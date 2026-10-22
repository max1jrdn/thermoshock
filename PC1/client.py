# client.py
import os
import socket
import sys
import time
import json

import requests         # Librería HTTP para hablar con Flask en PC2
import data_gen         # Módulo de generación de datos fisiológicos (data_gen.py)

# ---------------------------------------------------------------------
# Configuración de conexión
# ---------------------------------------------------------------------

# Si vas a probar todo en el mismo PC, usa 127.0.0.1.
# Si usas 2 PCs, aquí debe ir la IP del PC2 (la Dirección IPv4 de ipconfig).
HOST_TCP = os.environ.get('THERMOSHOCK_HOST', '127.0.0.1')   # IP del PC2
# Para dos computadores:  export THERMOSHOCK_HOST=192.168.x.x
# o editar directamente el valor por defecto de arriba.
PORT_TCP = 65432              # Puerto TCP
HOST_FLASK = HOST_TCP         # Mismo host para Flask
PORT_FLASK = 5000             # Puerto de la web (Flask)

# Frecuencia de muestreo (envío de datos) → 50 ms = 20 Hz
SAMPLE_RATE_MS = 50

# Cada cuántas muestras se consulta la configuración al servidor
CONFIG_CHECK_RATE = 10        # Chequea cada 10 iteraciones

# ---------------------------------------------------------------------
# Función para pedir configuración al servidor Flask (PC2)
# ---------------------------------------------------------------------

def get_config_from_server():
    """Pide la configuración actual al servidor Flask."""
    try:
        url = f"http://{HOST_FLASK}:{PORT_FLASK}/get_config"
        response = requests.get(url)
        response.raise_for_status()
        return response.json()
    except requests.exceptions.ConnectionError:
        print("Error: No se puede conectar con el servidor Flask para obtener la configuración.")
        return None
    except Exception as e:
        print(f"Error al obtener config: {e}")
        return None

# ---------------------------------------------------------------------
# Conexión TCP al servidor (PC2)
# ---------------------------------------------------------------------

try:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.connect((HOST_TCP, PORT_TCP))
    print(f"Conexión TCP exitosa con {HOST_TCP}:{PORT_TCP}. Iniciando envío de señales.")
except Exception as e:
    print(f"No se pudo establecer una conexión TCP con el servidor: {e}")
    sys.exit(0)

# ---------------------------------------------------------------------
# Inicializar configuración local con los valores por defecto de data_gen
# ---------------------------------------------------------------------

current_config = data_gen.CONFIG_DEFAULTS.copy()
last_server_config = current_config.copy()

# ---------------------------------------------------------------------
# Bucle principal de envío de datos
# ---------------------------------------------------------------------

while True:
    try:
        # 1. Chequeo de configuración periódica (cada N ciclos)
        if data_gen.t_global % CONFIG_CHECK_RATE == 0:
            new_config = get_config_from_server()

            # Si llega una nueva configuración diferente a la última aplicada
            if new_config and new_config != last_server_config:
                print("Configuración recibida desde PC2. Aplicando cambios.")
                current_config.update(new_config)
                last_server_config = current_config.copy()
                # Si quisieras reiniciar la simulación con cada cambio grande:
                # data_gen.reset_time()

        # 2. Generar los datos fisiológicos (una muestra)
        signals_data_dict = data_gen.generate_all_signals(current_config)

        # 3. Convertir a JSON
        json_data = json.dumps(signals_data_dict)

        # 4. Enviar por el socket TCP (terminado en '\n' como delimitador)
        sock.sendall(str.encode(json_data + '\n'))

        # 5. Respetar la frecuencia de muestreo
        time.sleep(SAMPLE_RATE_MS / 1000)

    except KeyboardInterrupt:
        print("\nCliente detenido por el usuario.")
        break
    except Exception as e:
        print(f"Error o desconexión del servidor: {e}")
        break

sock.close()
