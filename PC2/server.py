# server.py
import threading
from flask import Flask, render_template, jsonify, request
import socket
import time
import json
import sqlite3
import queue
import os  

# --- Configuración Global ---
HOST_TCP = '0.0.0.0'   # Escucha en todas las interfaces de red
PORT_TCP = 65432
PORT_WEB = 5000

# --- Definir la ruta absoluta de la BD ---
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DATABASE_FILE = os.path.join(SCRIPT_DIR, 'signals_data.db')

# --- Variables Globales de Datos (lo que recibe de PC1) ---
current_data = {
    "time_index": 0,
    "T_corporal": 37.0,
    "PAM": 80.0,
    "FC": 80.0,
    "FR": 18.0,
    "indice_inflamatorio": 0.0,
}
current_time_str = "Esperando..."

# --- Variables Globales de Configuración (PC2 → PC1) ---
# Coinciden con CONFIG_DEFAULTS en data_gen.py
current_config = {
    "severidad": 1.0,           # 0.0–2.0
    "soporte_vasopresor": 0.0,  # 0.0–1.0
    "factor_tiempo": 1.0,       # 0.25–4.0

    "offset_T": 0.0,            # ajuste T_corporal [°C]
    "offset_PAM": 0.0,          # ajuste PAM [mmHg]
    "offset_FC": 0.0,           # ajuste FC [lat/min]
    "offset_FR": 0.0,           # ajuste FR [resp/min]
    "factor_Ibio": 1.0          # factor índice inflamatorio [0–2]
}
config_lock = threading.Lock()

# --- Cola para la base de datos ---
db_queue = queue.Queue()

# --- Configuración del Servidor Web (Flask) ---
app = Flask(__name__)   # index.html debe estar en la carpeta "templates"

# ---------------------------------------------------------------------
# Rutas Flask
# ---------------------------------------------------------------------

@app.route('/')
def index():
    """
    Ruta principal que carga index.html.
    Le pasa:
      - initial_data: valores actuales de T, PAM, FC, FR, I_bio
      - initial_config: severidad, soporte_vasopresor, factor_tiempo, offsets...
    """
    return render_template(
        'index.html',
        initial_data=current_data,
        initial_config=current_config
    )

@app.route('/get_signal')
def get_signal():
    """
    Endpoint para que el frontend pida los datos más recientes.
    """
    global current_data, current_time_str

    data_packet = current_data.copy()
    data_packet['current_time_str'] = current_time_str
    return jsonify(data_packet)

@app.route('/set_config', methods=['POST'])
def set_config():
    """
    Endpoint para que el frontend (PC2) actualice la configuración
    que luego usará PC1 (client.py → data_gen.generate_all_signals).
    """
    global current_config

    data = request.json
    if not data:
        return jsonify({"status": "error", "message": "No data provided"}), 400

    with config_lock:
        current_config.update(data)

    print(f"[Config] Configuración actualizada desde la web: {data}")
    return jsonify({"status": "success", "message": "Configuración actualizada"})

@app.route('/get_config')
def get_config():
    """
    Endpoint para que el cliente (PC1) pida la configuración.
    """
    with config_lock:
        return jsonify(current_config)

# ---------------------------------------------------------------------
# Funciones de Base de Datos
# ---------------------------------------------------------------------

def setup_database():
    """
    Crea la tabla en la BD si no existe.
    Guarda:
      - time_index
      - T_corporal
      - PAM
      - FC
      - FR
      - indice_inflamatorio
    """
    try:
        conn = sqlite3.connect(DATABASE_FILE)
        c = conn.cursor()
        c.execute('''
            CREATE TABLE IF NOT EXISTS signals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                time_index INTEGER,
                T_corporal REAL,
                PAM REAL,
                FC REAL,
                FR REAL,
                indice_inflamatorio REAL
            )
        ''')
        conn.commit()
        conn.close()
        print(f"[DB] Base de datos inicializada correctamente en: {DATABASE_FILE}")
    except sqlite3.Error as e:
        print(f"[DB] ERROR al inicializar la base de datos en {DATABASE_FILE}: {e}")
        print("[DB] Verifica los permisos de escritura en esa carpeta.")

def database_writer_thread():
    """
    Hilo consumidor que espera datos en la cola y los escribe en la BD.
    """
    conn = None
    try:
        conn = sqlite3.connect(DATABASE_FILE)
        c = conn.cursor()
        print("[DB Writer] Hilo de escritura iniciado. Esperando datos...")

        while True:
            data = db_queue.get()

            if data is None:
                break

            c.execute(
                """
                INSERT INTO signals (
                    time_index, T_corporal, PAM, FC, FR, indice_inflamatorio
                )
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    data.get('time_index', 0),
                    data.get('T_corporal', 0.0),
                    data.get('PAM', 0.0),
                    data.get('FC', 0.0),
                    data.get('FR', 0.0),
                    data.get('indice_inflamatorio', 0.0),
                )
            )
            conn.commit()
            db_queue.task_done()

    except sqlite3.Error as e:
        print(f"[DB Writer] Error de SQLite: {e}")
    except Exception as e:
        print(f"[DB Writer] Error inesperado: {e}")
    finally:
        if conn:
            conn.close()
            print("[DB Writer] Hilo de escritura detenido y conexión cerrada.")

# ---------------------------------------------------------------------
# Hilo del Socket TCP (PC1 → PC2)
# ---------------------------------------------------------------------

def tcp_listener():
    """
    Hilo productor que escucha el socket TCP y actualiza current_data
    con los valores que envía PC1 (client.py → data_gen).
    """
    global current_data, current_time_str

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((HOST_TCP, PORT_TCP))
        s.listen()
        print(f"[TCP Listener] Escuchando en {HOST_TCP}:{PORT_TCP}")

        conn, addr = s.accept()
        with conn:
            print(f"[TCP Listener] Cliente conectado: {addr}")
            buffer = ""
            while True:
                try:
                    data_recv = conn.recv(1024)
                    if not data_recv:
                        break

                    buffer += data_recv.decode('utf-8')

                    while '\n' in buffer:
                        json_string, buffer = buffer.split('\n', 1)

                        try:
                            new_data = json.loads(json_string.strip())

                            # Adaptar nombres de claves desde PC1:
                            # PC1 envía "indice_tiempo" → aquí lo mapeamos a "time_index".
                            time_index = new_data.get("time_index")
                            if time_index is None:
                                time_index = new_data.get("indice_tiempo", 0)

                            mapped = {
                                "time_index": time_index,
                                "T_corporal": float(new_data.get("T_corporal", 0.0)),
                                "PAM": float(new_data.get("PAM", 0.0)),
                                "FC": float(new_data.get("FC", 0.0)),
                                "FR": float(new_data.get("FR", 0.0)),
                                "indice_inflamatorio": float(new_data.get("indice_inflamatorio", 0.0)),
                            }

                            current_data = mapped
                            current_time_str = time.strftime("%H:%M:%S")

                            # Enviar a la cola para guardar en BD
                            db_queue.put(mapped)

                        except json.JSONDecodeError:
                            print(f"[TCP Listener] Error decodificando JSON: {json_string}")

                except socket.error:
                    print(f"[TCP Listener] Cliente {addr} desconectado.")
                    break
                except Exception as e:
                    print(f"[TCP Listener] Error general: {e}")
                    break

# ---------------------------------------------------------------------
# Función Principal
# ---------------------------------------------------------------------

def main():
    setup_database()

    # Hilo que escribe en la BD
    db_writer = threading.Thread(target=database_writer_thread, daemon=True)
    db_writer.start()

    # Hilo que escucha al PC1
    tcp_thread = threading.Thread(target=tcp_listener, daemon=True)
    tcp_thread.start()

    print(f"\n[Web Server] Abierto en http://localhost:{PORT_WEB}/\n")
    app.run(host='0.0.0.0', port=PORT_WEB, threaded=True)

if __name__ == '__main__':
    main()
