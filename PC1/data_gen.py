"""
ThermoShock PC-1
Generador de datos fisiológicos en tiempo real para shock séptico.

Este módulo NO dibuja nada. Solo genera, en cada llamada a generate_all_signals():

- T_corporal(t): temperatura corporal [°C] — modelo de Coiffard et al.
- PAM(t): presión arterial media [mmHg] — modelo de Relouw et al.
- FC(t): frecuencia cardiaca [lat/min] — modelo de Relouw et al.
- FR(t): frecuencia respiratoria [resp/min] — modelo de Relouw et al.
- indice_inflamatorio(t): índice inflamatorio adimensional [0–1] — modelo de Relouw et al.

Compatibles con client.py:
- CONFIG_DEFAULTS
- t_global
- generate_all_signals(config)
- reset_time()
"""

import math
import numpy as np

# ---------------------------------------------------------------------
# Parámetros generales de simulación
# ---------------------------------------------------------------------

FS = 20.0            # 20 datos por segundo
DT = 1.0 / FS        # paso de tiempo efectivo

# ---------------------------------------------------------------------
# Parámetros del modelo inflamatorio (Relouw et al.)
# ---------------------------------------------------------------------

INFL_PAR = dict(
    kL=0.03,
    kM=0.20,
    KL=0.5,
    dM=0.03,
    pTNF=0.20,
    dTNF=0.10,
    pIL6=0.15,
    dIL6=0.08,
    pIL10=0.10,
    dIL10=0.05,
    w1=1.0,
    w2=0.8,
    w3=0.6,
    S=1.0
)

# ---------------------------------------------------------------------
# Parámetros del modelo de temperatura (Coiffard et al.)
# ---------------------------------------------------------------------

TEMP_PAR = dict(
    M0=36.8,         # temperatura basal sana
    A0=0.3,          # amplitud circadiana pequeña
    P=24 * 3600.0,   # periodo de 24 h (en segundos)
    phi=0.0,
    sigma=0.03,      # ruido suave
    kM_T=1.0,        # cuánto sube el mesor con la inflamación
    kA_T=0.8         # cuánto aumenta la amplitud con la inflamación
)

# ---------------------------------------------------------------------
# Parámetros hemodinámicos simplificados (Relouw et al.)
# ---------------------------------------------------------------------

HEMO_PAR = dict(
    P0=80.0,        # MAP basal [mmHg]
    HR0=85.0,       # FC basal [lat/min]
    kP_drop=25.0,   # caída máxima de PAM con indice_inflamatorio ≈ 1
    kHR_rise=45.0,  # aumento máximo de FC con indice_inflamatorio ≈ 1
    tau_P=8.0,      # constante de tiempo de PAM (respuesta lenta)
    tau_H=6.0,      # constante de tiempo de FC (respuesta algo más rápida)
    sigma_P=1.0,    # ruido en PAM
    sigma_H=1.5     # ruido en FC
)

# ---------------------------------------------------------------------
# Parámetros respiratorios (Relouw atribuido)
# ---------------------------------------------------------------------

RESP_PAR = dict(
    rr0=18.0,      # FR basal [resp/min]
    kRR=20.0,      # subida máxima de FR con indice_inflamatorio ≈ 1
    tau=5.0,       # constante de tiempo para FR
    sigma_rr=0.3   # ruido en FR
)

# ---------------------------------------------------------------------
# Modelo inflamatorio – Relouw et al.
# ---------------------------------------------------------------------

class InflammationRelouw2024:
    """
    Modelo inflamatorio reducido de Relouw et al.
    Salida: indice_inflamatorio en [0, 1].
    """
    def __init__(self, p: dict):
        self.p = p
        self.L    = 1.0
        self.M    = 0.0
        self.TNF  = 0.0
        self.IL6  = 0.0
        self.IL10 = 0.0
        self.t    = 0.0

    def u(self, t: float) -> float:
        """
        Estímulo tipo bolo de LPS.
        Activo solo durante los primeros 20 s.
        """
        return 0.5 if t < 20.0 else 0.0

    def step(self, dt: float) -> float:
        p = self.p

        dL    = -p["kL"] * self.L + self.u(self.t)
        dM    = p["kM"] * (self.L / (p["KL"] + self.L)) - p["dM"] * self.M
        dTNF  = p["pTNF"]  * self.M - p["dTNF"]  * self.TNF
        dIL6  = p["pIL6"]  * self.M - p["dIL6"]  * self.IL6
        dIL10 = p["pIL10"] * (self.TNF + self.IL6) - p["dIL10"] * self.IL10

        self.L    += dL   * dt
        self.M    += dM   * dt
        self.TNF  += dTNF * dt
        self.IL6  += dIL6 * dt
        self.IL10 += dIL10* dt
        self.t    += dt

        I_raw = p["w1"] * self.TNF + p["w2"] * self.IL6 - p["w3"] * self.IL10
        I_bio = max(0.0, min(1.0, I_raw / p["S"]))
        return I_bio

# ---------------------------------------------------------------------
# Modelo de temperatura – Coiffard et al.
# ---------------------------------------------------------------------

class TempCosinorCoiffard2023:
    """
    Modelo de temperatura de Coiffard et al.
    T_corporal(t) = M_eff + A_eff * cos(2π t / P - phi) + ruido
    donde M_eff y A_eff dependen del indice_inflamatorio.
    """
    def __init__(self, p: dict, fs: float = FS):
        self.p = p
        self.dt = 1.0 / fs
        self.t = 0.0

    def step(self, indice_inflamatorio: float) -> float:
        p = self.p

        M_eff = p["M0"] + p["kM_T"] * indice_inflamatorio
        A_eff = max(0.0, p["A0"] + p["kA_T"] * indice_inflamatorio)

        base  = M_eff + A_eff * math.cos(2.0 * math.pi * self.t / p["P"] - p["phi"])
        ruido = np.random.normal(0.0, p["sigma"])
        T = base + ruido

        self.t += self.dt
        return T

# ---------------------------------------------------------------------
# Modelo de frecuencia respiratoria – Relouw atribuido
# ---------------------------------------------------------------------

class RespRelouw:
    """
    Frecuencia respiratoria FR(t) atribuida al modelo de Relouw et al.

    Más inflamación → FR más alta, con respuesta relativamente rápida.
    """
    def __init__(self, p: dict = RESP_PAR, fs: float = FS):
        self.p = p
        self.dt = 1.0 / fs
        self.FR = p["rr0"]

    def step(self, indice_inflamatorio: float) -> float:
        p = self.p

        FR_target = p["rr0"] + p["kRR"] * indice_inflamatorio
        dFR = (FR_target - self.FR) / p["tau"]
        ruido = np.random.normal(0.0, p["sigma_rr"])

        self.FR += dFR * self.dt + ruido
        self.FR = float(np.clip(self.FR, 8.0, 45.0))
        return self.FR

# ---------------------------------------------------------------------
# Modelo hemodinámico simple – Relouw et al.
# ---------------------------------------------------------------------

class HemoRelouwSimple:
    """
    Modelo hemodinámico simple basado en Relouw et al.

      - indice_inflamatorio alto → PAM_target más baja
      - indice_inflamatorio alto → FC_target más alta

    La señal se mueve de forma suave hacia esos objetivos.
    """
    def __init__(self, p: dict = HEMO_PAR, fs: float = FS):
        self.p = p
        self.dt = 1.0 / fs
        self.P  = p["P0"]
        self.HR = p["HR0"]

    def step(self, indice_inflamatorio: float, FR: float):
        p = self.p

        P_target  = p["P0"] - p["kP_drop"]  * indice_inflamatorio
        HR_target = p["HR0"] + p["kHR_rise"] * indice_inflamatorio

        dP  = (P_target  - self.P)  / p["tau_P"]
        dHR = (HR_target - self.HR) / p["tau_H"]

        ruidoP  = np.random.normal(0.0, p["sigma_P"])
        ruidoHR = np.random.normal(0.0, p["sigma_H"])

        self.P  += dP  * self.dt + ruidoP
        self.HR += dHR * self.dt + ruidoHR

        self.P  = float(np.clip(self.P, 35.0, 120.0))
        self.HR = float(np.clip(self.HR, 45.0, 170.0))

        return self.P, self.HR

# ---------------------------------------------------------------------
# API para PC1 (usada por client.py)
# ---------------------------------------------------------------------

# Configuración por defecto que PC2 puede modificar
CONFIG_DEFAULTS = {
    "severidad": 1.0,           # 0.0–2.0 → intensidad global del shock
    "soporte_vasopresor": 0.0,  # 0 = sin soporte, 1 = soporte máximo
    "factor_tiempo": 1.0,       # 1.0 = tiempo normal; >1 acelera la dinámica

    # Perillas por variable
    "offset_T": 0.0,            # ajuste directo de T_corporal [°C]
    "offset_PAM": 0.0,          # ajuste directo de PAM [mmHg]
    "offset_FC": 0.0,           # ajuste directo de FC [lat/min]
    "offset_FR": 0.0,           # ajuste directo de FR [resp/min]
    "factor_Ibio": 1.0          # factor multiplicador del índice inflamatorio (0–2)
}

# Contador global de muestras (lo usa client.py)
t_global = 0

# Instancias globales de los modelos para la generación continua
_infl = InflammationRelouw2024(INFL_PAR)
_temp = TempCosinorCoiffard2023(TEMP_PAR, fs=FS)
_resp = RespRelouw(RESP_PAR, fs=FS)
_hemo = HemoRelouwSimple(HEMO_PAR, fs=FS)

# Última config usada, solo para log de cambios
_last_config_for_log = None


def reset_time():
    """
    Reinicia el tiempo y el estado de todos los modelos.
    """
    global t_global, _infl, _temp, _resp, _hemo, _last_config_for_log
    t_global = 0
    _infl = InflammationRelouw2024(INFL_PAR)
    _temp = TempCosinorCoiffard2023(TEMP_PAR, fs=FS)
    _resp = RespRelouw(RESP_PAR, fs=FS)
    _hemo = HemoRelouwSimple(HEMO_PAR, fs=FS)
    _last_config_for_log = None


def _log_config_changes_if_any(config):
    """
    Imprime en la terminal del PC1 un mensaje cuando alguna
    perilla de configuración cambia, usando nombres clínicos.
    """
    global _last_config_for_log

    nombres_clinicos = {
        "severidad": "Severidad del shock séptico",
        "soporte_vasopresor": "Nivel de soporte vasopresor",
        "factor_tiempo": "Velocidad de evolución del cuadro",
        "offset_T": "Ajuste de fiebre (ΔT)",
        "offset_PAM": "Ajuste de PAM objetivo",
        "offset_FC": "Ajuste de tono simpático (FC)",
        "offset_FR": "Ajuste de drive respiratorio (FR)",
        "factor_Ibio": "Amplificación de la respuesta inflamatoria"
    }

    if _last_config_for_log is None:
        _last_config_for_log = config.copy()
        return

    for key, new_val in config.items():
        old_val = _last_config_for_log.get(key)
        if old_val != new_val:
            nombre = nombres_clinicos.get(key, key)
            print(f"Instrucción recibida: {nombre} cambió de {old_val} a {new_val}.")

    _last_config_for_log = config.copy()


def generate_all_signals(config=None):
    """
    Genera UNA muestra de todas las señales fisiológicas para enviar a PC2.

    config: diccionario con parámetros enviados por PC2:
        - severidad (0.0–2.0)
        - soporte_vasopresor (0.0–1.0)
        - factor_tiempo (0.25–4.0)
        - offset_T (°C)
        - offset_PAM (mmHg)
        - offset_FC (lat/min)
        - offset_FR (resp/min)
        - factor_Ibio (0.0–2.0)

    Devuelve un dict con:
        - indice_tiempo
        - T_corporal
        - PAM
        - FC
        - FR
        - indice_inflamatorio
    """
    global t_global, _infl, _temp, _resp, _hemo

    # Mezclar la configuración recibida con los valores por defecto
    if config is None:
        config = CONFIG_DEFAULTS.copy()
    else:
        cfg = CONFIG_DEFAULTS.copy()
        cfg.update(config)
        config = cfg

    # Log de cambios (para que veas en la terminal qué perilla cambió)
    _log_config_changes_if_any(config)

    severidad = float(config.get("severidad", 1.0))
    severidad = max(0.0, min(2.0, severidad))

    soporte_vasopresor = float(config.get("soporte_vasopresor", 0.0))
    soporte_vasopresor = max(0.0, min(1.0, soporte_vasopresor))

    factor_tiempo = float(config.get("factor_tiempo", 1.0))
    factor_tiempo = max(0.25, min(4.0, factor_tiempo))
    dt_efectivo = DT * factor_tiempo

    # Nuevas perillas por variable
    offset_T = float(config.get("offset_T", 0.0))
    offset_PAM = float(config.get("offset_PAM", 0.0))
    offset_FC = float(config.get("offset_FC", 0.0))
    offset_FR = float(config.get("offset_FR", 0.0))
    factor_Ibio = float(config.get("factor_Ibio", 1.0))
    factor_Ibio = max(0.0, min(2.0, factor_Ibio))

    # 1) Inflamación (Relouw)
    indice_modelo = _infl.step(dt_efectivo)
    indice_inflamatorio = max(0.0, min(1.0, indice_modelo * severidad * factor_Ibio))

    # 2) Respiración (Relouw atribuido)
    FR = _resp.step(indice_inflamatorio) + offset_FR

    # 3) Temperatura corporal (Coiffard)
    T_corporal = _temp.step(indice_inflamatorio) + offset_T

    # 4) Hemodinámica (Relouw) con posible soporte vasopresor
    indice_hemo = indice_inflamatorio * (1.0 - soporte_vasopresor)
    PAM, FC = _hemo.step(indice_hemo, FR)
    PAM += offset_PAM
    FC += offset_FC

    muestra = {
        "indice_tiempo": int(t_global),
        "T_corporal": float(T_corporal),
        "PAM": float(PAM),
        "FC": float(FC),
        "FR": float(FR),
        "indice_inflamatorio": float(indice_inflamatorio)
    }

    t_global += 1
    return muestra


if __name__ == "__main__":
    # Pequeña prueba rápida desde consola
    for _ in range(5):
        print(generate_all_signals())
