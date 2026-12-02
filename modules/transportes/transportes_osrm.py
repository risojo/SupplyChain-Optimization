"""Ruta por carretera con OSRM, sin cambiar el orden de la secuencia.

OSRM Route Service solo convierte las coordenadas recibidas en un recorrido
sobre las calles. No reordena clientes ni arma un clúster nuevo.
"""
from __future__ import annotations

import json
import math
import os
import urllib.error
import urllib.request

# Servidor propio en operación. El público de demostración solo sirve para esta etapa de prueba.
OSRM_BASE = os.environ.get("OSRM_BASE_URL", "https://router.project-osrm.org")
OSRM_PERFIL = "driving"


def ruta_en_orden(
    puntos: list[tuple[float, float]],
    base_url: str = OSRM_BASE,
    timeout: float = 30,
) -> dict:
    """Recorre ``puntos`` (lat, lon) en el orden recibido.

    El primer punto es el centro de distribución. La respuesta parte la
    geometría en la salida hasta el primer cliente y el resto del recorrido.
    """
    vacio = {
        "ok": False,
        "distancia_km": 0.0,
        "minutos": 0.0,
        "salida": [],
        "recorrido": [],
        "instrucciones": [],
        "tramos": [],
        "avisos": [],
        "http": None,
        "codigo": "",
        "puntos_enviados": len(puntos),
        "puntos_geometria": 0,
        "error": "",
    }
    if len(puntos) < 2:
        vacio["codigo"] = "No consultado"
        vacio["error"] = "La secuencia no tiene suficientes puntos."
        return vacio
    if any(not _coordenada_valida(p) for p in puntos):
        vacio["codigo"] = "No consultado"
        vacio["error"] = "Hay coordenadas inválidas. No se consultó OSRM."
        return vacio

    coords = ";".join(f"{lon:.6f},{lat:.6f}" for lat, lon in puntos)
    url = (
        f"{base_url.rstrip('/')}/route/v1/{OSRM_PERFIL}/{coords}"
        "?overview=full&geometries=geojson&steps=true&alternatives=false"
    )
    pedido = urllib.request.Request(url, headers={"User-Agent": "LRI-Transportes-PRO"})
    try:
        with urllib.request.urlopen(pedido, timeout=timeout) as respuesta:
            vacio["http"] = int(getattr(respuesta, "status", 200) or 200)
            cuerpo = respuesta.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detalle = ""
        codigo = ""
        try:
            detalle = exc.read().decode("utf-8", errors="replace")
            cuerpo_error = json.loads(detalle)
            mensaje = cuerpo_error.get("message") or detalle
            codigo = str(cuerpo_error.get("code") or "")
        except (json.JSONDecodeError, OSError):
            mensaje = detalle or str(exc.reason)
        vacio["http"] = int(exc.code)
        vacio["codigo"] = codigo
        vacio["error"] = f"OSRM respondió {exc.code}: {mensaje}"
        return vacio
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        vacio["codigo"] = "Sin respuesta"
        vacio["error"] = f"No hay conexión con OSRM ({exc})."
        return vacio

    try:
        data = json.loads(cuerpo)
    except json.JSONDecodeError:
        vacio["codigo"] = "JSON inválido"
        vacio["error"] = "OSRM no devolvió un JSON válido."
        return vacio
    vacio["codigo"] = str(data.get("code") or "")
    if data.get("code") != "Ok" or not data.get("routes"):
        vacio["error"] = str(data.get("message") or data.get("code") or "OSRM no armó la ruta.")
        return vacio

    ruta = data["routes"][0]
    geometria = (ruta.get("geometry") or {}).get("coordinates") or []
    if len(geometria) < 2:
        vacio["error"] = "OSRM no devolvió la geometría de las calles."
        return vacio

    waypoints = data.get("waypoints") or []
    if len(waypoints) >= 2 and waypoints[1].get("location"):
        corte = _vertice_cercano(geometria, waypoints[1]["location"])
    else:
        corte = max(1, len(geometria) // 10)
    salida = [_latlon(p) for p in geometria[: corte + 1]]
    resto = [_latlon(p) for p in geometria[corte:]]
    return {
        "ok": True,
        "distancia_km": float(ruta.get("distance") or 0) / 1000.0,
        "minutos": float(ruta.get("duration") or 0) / 60.0,
        "salida": salida,
        "recorrido": resto if len(resto) >= 2 else [],
        "instrucciones": _instrucciones(ruta.get("legs") or []),
        "tramos": _tramos(ruta.get("legs") or []),
        "avisos": _avisos_ajuste(data.get("waypoints") or []),
        "http": vacio["http"],
        "codigo": vacio["codigo"],
        "puntos_enviados": len(puntos),
        "puntos_geometria": len(geometria),
        "error": "",
    }


_LADO = {
    "uturn": "en U",
    "sharp right": "cerrado a la derecha",
    "right": "a la derecha",
    "slight right": "ligeramente a la derecha",
    "straight": "derecho",
    "slight left": "ligeramente a la izquierda",
    "left": "a la izquierda",
    "sharp left": "cerrado a la izquierda",
}


def _frase(tipo: str, lado: str, salida: object) -> str:
    """Traduce la maniobra de OSRM. No agrega nombres de calle."""
    if tipo == "depart":
        return "Salir"
    if tipo == "arrive":
        return "Llegar al destino"
    if tipo == "turn":
        return f"Girar {lado}".strip()
    if tipo in ("continue", "new name", "notification"):
        return "Continuar" if not lado or lado == "derecho" else f"Continuar {lado}"
    if tipo == "merge":
        return "Incorporarse" if not lado or lado == "derecho" else f"Incorporarse {lado}"
    if tipo == "on ramp":
        return "Tomar la entrada" if not lado else f"Tomar la entrada {lado}"
    if tipo == "off ramp":
        return "Tomar la salida" if not lado else f"Tomar la salida {lado}"
    if tipo == "fork":
        return f"En la bifurcación, ir {lado}" if lado else "En la bifurcación, seguir de frente"
    if tipo == "end of road":
        return f"Al final de la vía, girar {lado}".strip()
    if tipo in ("roundabout", "rotary", "exit roundabout", "exit rotary"):
        if salida:
            return f"En la rotonda, tomar la salida {salida}"
        return "Entrar a la rotonda"
    return "Continuar"


def _instruccion_paso(paso: dict) -> tuple[str, str]:
    maniobra = paso.get("maneuver") or {}
    tipo = str(maniobra.get("type") or "")
    lado = _LADO.get(str(maniobra.get("modifier") or ""), "")
    via = str(paso.get("name") or "").strip()
    ref = str(paso.get("ref") or "").strip()
    carretera = via
    if ref and ref not in via:
        carretera = f"{via} ({ref})".strip() if via else ref
    texto = _frase(tipo, lado, maniobra.get("exit"))
    if via:
        if tipo in ("depart", "continue", "new name", "merge", "on ramp", "off ramp", "fork", "notification"):
            texto = f"{texto} por {via}"
        elif tipo in ("turn", "end of road"):
            texto = f"{texto} hacia {via}"
    return carretera, texto


def _instrucciones(legs: list[dict]) -> list[dict]:
    """Una fila por maniobra de OSRM. Varias filas pueden compartir la misma parada."""
    filas: list[dict] = []
    for i, tramo in enumerate(legs):
        pasos = tramo.get("steps") or []
        if not pasos:
            filas.append(
                {
                    "parada": i + 1,
                    "destino_indice": i + 1,
                    "carretera": str(tramo.get("summary") or "").strip(),
                    "instruccion": "",
                    "km": float(tramo.get("distance") or 0) / 1000.0,
                    "minutos": float(tramo.get("duration") or 0) / 60.0,
                }
            )
            continue
        for j, paso in enumerate(pasos):
            tipo = str((paso.get("maneuver") or {}).get("type") or "")
            carretera, texto = _instruccion_paso(paso)
            if i == 0 and j == 0 and tipo == "depart":
                parada: str | int = "Salida"
                destino = 0
            else:
                parada = i + 1
                destino = i + 1
            filas.append(
                {
                    "parada": parada,
                    "destino_indice": destino,
                    "carretera": carretera,
                    "instruccion": texto,
                    "km": float(paso.get("distance") or 0) / 1000.0,
                    "minutos": float(paso.get("duration") or 0) / 60.0,
                }
            )
    return filas


def _tramos(legs: list[dict]) -> list[dict]:
    """Un tramo por cliente, con vías y maniobras que devolvió OSRM."""
    instrucciones = _instrucciones(legs)
    filas: list[dict] = []
    km_acum = 0.0
    min_acum = 0.0
    for i, tramo in enumerate(legs):
        km = float(tramo.get("distance") or 0) / 1000.0
        minutos = float(tramo.get("duration") or 0) / 60.0
        km_acum += km
        min_acum += minutos
        vias: list[str] = []
        for paso in tramo.get("steps") or []:
            nombre = str(paso.get("name") or "").strip()
            if nombre and nombre not in vias:
                vias.append(nombre)
        if i == 0:
            pasos = [fila for fila in instrucciones if fila.get("destino_indice") in (0, 1)]
        else:
            pasos = [fila for fila in instrucciones if fila.get("destino_indice") == i + 1]
        filas.append(
            {
                "parada": i + 1,
                "km": km,
                "minutos": minutos,
                "km_acum": km_acum,
                "min_acum": min_acum,
                "vias": vias,
                "pasos": pasos,
            }
        )
    return filas


def _avisos_ajuste(waypoints: list[dict], limite_m: float = 400) -> list[dict]:
    """Avisa si OSRM pega el punto a una calle demasiado lejos de la coordenada original."""
    avisos = []
    for i, punto in enumerate(waypoints):
        try:
            metros = float(punto.get("distance") or 0)
        except (TypeError, ValueError):
            continue
        if metros > limite_m:
            avisos.append({"indice": i, "metros": metros})
    return avisos


def _coordenada_valida(punto: tuple[float, float]) -> bool:
    try:
        lat, lon = float(punto[0]), float(punto[1])
    except (TypeError, ValueError):
        return False
    return math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180


def _latlon(punto: list[float]) -> list[float]:
    return [float(punto[1]), float(punto[0])]


def _vertice_cercano(geometria: list[list[float]], destino: list[float]) -> int:
    """Índice del vértice de la calle más cercano al primer cliente (lon, lat)."""
    mejor_i = 1
    mejor = math.inf
    dlon, dlat = float(destino[0]), float(destino[1])
    for i, punto in enumerate(geometria):
        dist = (float(punto[0]) - dlon) ** 2 + (float(punto[1]) - dlat) ** 2
        if dist < mejor:
            mejor = dist
            mejor_i = i
    if mejor_i <= 0:
        return 1
    if mejor_i >= len(geometria) - 1:
        return len(geometria) - 1
    return mejor_i
