"""LRI Inventarios — app Streamlit file-based (clave web compartida LRI).

Versión de trabajo del módulo de Inventarios. Reusa la lógica analítica del
proyecto original del freelance, pero leyendo directamente el Excel maestro en
``data/sources/perfilado.xlsx`` (hoja data + parametros).

Ejecutar:
    streamlit run modules/inventarios/inventario_app.py

    En el navegador: http://localhost:8501 (o el puerto que indique la terminal)
"""
from __future__ import annotations

import html
import io
import os
import sys
from textwrap import dedent
from typing import Callable

import pandas as pd
import numpy as np
import plotly.express as px
import streamlit as st

try:
    from audio_recorder_streamlit import audio_recorder

    _AUDIO_RECORDER_DISPONIBLE = True
except ImportError:
    audio_recorder = None  # type: ignore[misc, assignment]
    _AUDIO_RECORDER_DISPONIBLE = False

# Permite importar data_loader tanto si se ejecuta como script suelto
# (streamlit run modules/inventarios/inventario_app.py) como dentro del paquete.
_DIR_ACTUAL = os.path.dirname(os.path.abspath(__file__))
_RAIZ_PROYECTO = os.path.abspath(os.path.join(_DIR_ACTUAL, "..", ".."))
for _p in (_DIR_ACTUAL, _RAIZ_PROYECTO):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from core.auth import exigir_clave_web  # noqa: E402

import data_loader  # noqa: E402
import destruccion_valor  # noqa: E402
import analisis_chatgpt  # noqa: E402
import asistente_ui  # noqa: E402
import parametros  # noqa: E402
import scorecard  # noqa: E402
import skus_a_comprar  # noqa: E402
import ui_theme  # noqa: E402

ARCHIVO_DRIVERS_GUARDADO = scorecard.ARCHIVO_DRIVERS_GUARDADO

st.set_page_config(page_title="LRI Inventory Pro", page_icon="📦", layout="wide")
exigir_clave_web(titulo="LRI Inventory Pro")

ESCALA_INTERFAZ_PCT = 100
# Micrófono en sidebar: genera/reproduce requerimiento de compra (SKUs a comprar).
INV_CONTROL_VOZ_HABILITADO = True
_VOICE_PAUSA_SILENCIO_SEG = 3.0
_CLAVE_SKUS_REQ_CTX = "inv_skus_req_ctx"
_CLAVE_SKUS_REQ_AUDIO_HASH = "inv_skus_req_audio_hash"


def _tabla_font_px() -> int:
    """Tamaño de letra de campos (controlado por slider en sidebar)."""
    return ui_theme.font_campos_px()


def _limpiar_claves_widgets_parametros() -> None:
    parametros.limpiar_claves_widgets()


def _inyectar_css_ui() -> None:
    st.markdown(
        ui_theme.css_interfaz(ESCALA_INTERFAZ_PCT, _tabla_font_px()),
        unsafe_allow_html=True,
    )


PALETA = [
    "#2196f3", "#22c55e", "#eab308", "#ef4444", "#a855f7", "#06b6d4",
    "#f97316", "#84cc16", "#ec4899", "#14b8a6",
]


def _excel_disco_tiene_reposicion() -> bool:
    """True si perfilado.xlsx en disco trae alguna columna de pronóstico/reposición."""
    ruta = data_loader.ARCHIVO_EXCEL_PATH
    if not os.path.isfile(ruta):
        return False
    try:
        cols = [
            str(c).strip().lower()
            for c in pd.read_excel(ruta, sheet_name="data", nrows=0).columns
        ]
    except Exception:
        return False
    claves = ("pronostic", "desviacion", "stock seguridad", "forecast")
    return any(any(k in c for k in claves) for c in cols)


def _sesion_tiene_reposicion(df: pd.DataFrame | None) -> bool:
    if df is None or not isinstance(df, pd.DataFrame):
        return False
    return any(c in df.columns for c in data_loader.COLUMNAS_REPOSICION)


def _inicializar_datos_en_sesion() -> None:
    """Carga Excel + sincroniza hoja ``parametros`` → JSON la primera vez."""
    ruta = data_loader.ARCHIVO_EXCEL_PATH
    mtime = os.path.getmtime(ruta) if os.path.isfile(ruta) else None

    # Sesión vieja sin columnas nuevas, o Excel en disco más reciente → recargar.
    if "inv_df_datos" in st.session_state and not st.session_state.get("inv_upload_id"):
        prev = st.session_state.get("inv_excel_mtime_sync")
        df_ses = st.session_state.get("inv_df_datos")
        mtime_cambio = (
            prev is not None
            and mtime is not None
            and float(prev) != float(mtime)
        )
        falta_reposicion = _excel_disco_tiene_reposicion() and not _sesion_tiene_reposicion(
            df_ses if isinstance(df_ses, pd.DataFrame) else None
        )
        if mtime_cambio or falta_reposicion:
            _aplicar_parametros_y_recalcular_todo()
            return
        return

    if "inv_df_datos" in st.session_state:
        return

    df, err = _cargar_datos_con_cache()
    st.session_state["inv_df_datos"] = df
    st.session_state["inv_error_carga"] = err
    st.session_state["inv_nombre_archivo"] = (
        data_loader.NOMBRE_ARCHIVO_DEFECTO if df is not None else None
    )
    st.session_state.pop("inv_excel_bytes", None)
    # Fuente de verdad: hoja parametros de perfilado.xlsx → JSON (descarta JSON viejo).
    params = parametros.sincronizar_json_desde_excel()
    if df is not None:
        parametros.restaurar_en_session_state(params, df)
    else:
        parametros.restaurar_en_session_state(params, None)
    st.session_state["inv_excel_mtime_sync"] = mtime


@st.cache_data(show_spinner=False)
def _cargar_datos_con_cache() -> tuple[pd.DataFrame | None, str | None]:
    """Evita releer el Excel en cada rerun si el archivo no cambió."""
    ruta = data_loader.ARCHIVO_EXCEL_PATH
    if not os.path.isfile(ruta):
        return None, (
            f"No se encontró `{data_loader.NOMBRE_ARCHIVO_DEFECTO}` en data/sources. "
            "Suba un Excel con la misma estructura de columnas."
        )
    mtime = os.path.getmtime(ruta)
    return _cargar_excel_cached(ruta, mtime)


@st.cache_data(show_spinner=False)
def _cargar_excel_cached(ruta: str, mtime: float) -> tuple[pd.DataFrame | None, str | None]:
    del mtime  # clave de invalidación por fecha de modificación
    return data_loader.cargar_datos(ruta)


def _limpiar_estado_sesion_inventarios(*, incluir_datos: bool = True) -> None:
    """Quita claves de parámetros, drivers y (opcional) datos Excel de session_state."""
    prefixes = ("inv_param_", "inv_sc_drv_", "inv_asig_drv_")
    exactas = {
        "inv_parametros",
        "inv_params_excel_fp",
        "inv_widgets_param_ok",
        "inv_calc_fingerprint",
        "inv_upload_id",
        "inv_excel_bytes",
        "inv_asignacion_fingerprint",
        scorecard.CLAVE_EDITOR_ASIGNACION,
        scorecard.CLAVE_DF_ASIGNACION,
    }
    if incluir_datos:
        exactas |= {"inv_df_datos", "inv_error_carga", "inv_nombre_archivo"}
    for key in list(st.session_state.keys()):
        if not isinstance(key, str):
            continue
        if key in exactas or key.startswith(prefixes):
            del st.session_state[key]


def _borrar_persistencia_local_modulo() -> None:
    """Quita drivers locales al cambiar Excel. No borra base ni actuales."""
    if os.path.isfile(ARCHIVO_DRIVERS_GUARDADO):
        try:
            os.remove(ARCHIVO_DRIVERS_GUARDADO)
        except OSError:
            pass


def _restablecer_controles_gmroi() -> None:
    """Filtros y opciones GMROI a valores iniciales."""
    for clave, valor in (
        ("inv_gmroi_nivel", "codigo"),
        ("inv_gmroi_icc_por", "categoria"),
        ("inv_gmroi_mostrar_tabla", False),
        ("inv_gmroi_top_n", 20),
        ("inv_gmroi_pareto_set", "Desactivado (Paleta Azul)"),
        ("inv_gmroi_pareto_acumulado", False),
        ("inv_gmroi_filtro_categoria", "— Todas las categorías —"),
        ("inv_gmroi_filtro_subcategoria", "— Todas las subcategorías —"),
        ("inv_gmroi_filtro_codigo", "— Todos los códigos —"),
    ):
        st.session_state[clave] = valor


def _aplicar_parametros_y_recalcular_todo(*, file_bytes: bytes | None = None) -> None:
    """Guarda params desde Excel → JSON y fuerza recálculo de GMROI, EVAI y Scorecard."""
    _cargar_datos_con_cache.clear()
    _cargar_excel_cached.clear()
    parametros.invalidar_cache_calculados()
    parametros.limpiar_claves_widgets()

    claves_exactas = {
        "inv_parametros",
        "inv_params_excel_fp",
        "inv_widgets_param_ok",
        "inv_calc_fingerprint",
        "inv_asignacion_fingerprint",
        scorecard.CLAVE_EDITOR_ASIGNACION,
        scorecard.CLAVE_DF_ASIGNACION,
    }
    for key in list(st.session_state.keys()):
        if not isinstance(key, str):
            continue
        if key.startswith("inv_gmroi_font"):
            continue
        if (
            key in claves_exactas
            or key.startswith("inv_param_")
            or key.startswith("inv_sc_")
            or key.startswith("inv_asig_")
            or key.startswith("inv_gmroi_")
        ):
            del st.session_state[key]

    if file_bytes is not None:
        params = parametros.sincronizar_json_desde_excel(file_bytes=file_bytes)
        df, err = data_loader.cargar_datos_desde_upload(file_bytes)
        st.session_state["inv_excel_bytes"] = file_bytes
    else:
        params = parametros.sincronizar_json_desde_excel()
        df, err = _cargar_datos_con_cache()
        st.session_state["inv_nombre_archivo"] = (
            data_loader.NOMBRE_ARCHIVO_DEFECTO if df is not None else None
        )
        st.session_state.pop("inv_upload_id", None)
        st.session_state.pop("inv_excel_bytes", None)

    st.session_state["inv_df_datos"] = df
    st.session_state["inv_error_carga"] = err
    if df is not None:
        parametros.restaurar_en_session_state(params, df, file_bytes=file_bytes)
    else:
        parametros.restaurar_en_session_state(params, None, file_bytes=file_bytes)

    # Tras actualizar parámetros: Decisiones (GMROI/EVAI) se recalculan al instante.
    st.session_state["inv_vista"] = VISTA_PRINCIPAL
    _restablecer_controles_gmroi()
    ruta = data_loader.ARCHIVO_EXCEL_PATH
    st.session_state["inv_excel_mtime_sync"] = (
        os.path.getmtime(ruta) if os.path.isfile(ruta) else None
    )
    st.session_state["inv_params_refresco_ok"] = True


def _auto_refresco_si_excel_cambio() -> None:
    """Si el Excel en disco cambió, guarda params y recalcula toda la app."""
    ruta = data_loader.ARCHIVO_EXCEL_PATH
    if not os.path.isfile(ruta):
        return
    if st.session_state.get("inv_upload_id"):
        return
    mtime = os.path.getmtime(ruta)
    prev = st.session_state.get("inv_excel_mtime_sync")
    if prev is None:
        st.session_state["inv_excel_mtime_sync"] = mtime
        return
    if float(prev) == float(mtime):
        return
    _aplicar_parametros_y_recalcular_todo()
    st.rerun()


@st.fragment(run_every=3)
def _vigilante_actualizacion_parametros() -> None:
    """Cada 3 s revisa el Excel; si cambió, recalcula GMROI/EVAI/Scorecard solo."""
    ruta = data_loader.ARCHIVO_EXCEL_PATH
    if not os.path.isfile(ruta) or st.session_state.get("inv_upload_id"):
        return
    mtime = os.path.getmtime(ruta)
    prev = st.session_state.get("inv_excel_mtime_sync")
    if prev is None:
        st.session_state["inv_excel_mtime_sync"] = mtime
        return
    if float(prev) == float(mtime):
        return
    _aplicar_parametros_y_recalcular_todo()
    st.rerun()


def _activar_plantilla_demo() -> None:
    """``perfilado.xlsx`` (hoja data) + parámetros desde hoja parametros."""
    _limpiar_estado_sesion_inventarios(incluir_datos=True)
    _borrar_persistencia_local_modulo()
    _restablecer_controles_gmroi()
    _cargar_datos_con_cache.clear()
    _cargar_excel_cached.clear()

    df, err = _cargar_datos_con_cache()
    params = parametros.cargar_parametros_demo()
    st.session_state["inv_df_datos"] = df
    st.session_state["inv_error_carga"] = err
    st.session_state["inv_nombre_archivo"] = (
        data_loader.NOMBRE_ARCHIVO_DEFECTO if df is not None else None
    )
    st.session_state.pop("inv_upload_id", None)
    st.session_state.pop("inv_excel_bytes", None)
    if df is not None:
        parametros.restaurar_en_session_state(params, df)
    else:
        parametros.restaurar_en_session_state(params, None)


def _activar_archivo_subido(
    df: pd.DataFrame,
    *,
    nombre: str,
    upload_id: tuple[str, int],
    file_bytes: bytes,
) -> None:
    """Otro Excel: limpia todo y trabaja solo con ese archivo en la sesión."""
    _limpiar_estado_sesion_inventarios(incluir_datos=False)
    _borrar_persistencia_local_modulo()
    _restablecer_controles_gmroi()

    st.session_state["inv_excel_bytes"] = file_bytes
    params = parametros.cargar_parametros_archivo_subido(file_bytes)
    st.session_state["inv_df_datos"] = df
    st.session_state["inv_error_carga"] = None
    st.session_state["inv_upload_id"] = upload_id
    st.session_state["inv_nombre_archivo"] = nombre
    parametros.restaurar_en_session_state(params, df, file_bytes=file_bytes)


def _reiniciar_plantilla_completa() -> None:
    """Excel ``template_inventarios.xlsx`` + parámetros demo (botón en Parámetros)."""
    _activar_plantilla_demo()
    st.rerun()


def _sidebar_cargar_datos() -> None:
    """Subir Excel; si no hay archivo, usa ``perfilado.xlsx``."""
    st.markdown("##### 📁 Cargar datos")
    nombre_plantilla = data_loader.NOMBRE_ARCHIVO_DEFECTO
    archivo_subido = st.file_uploader(
        "Archivo Excel",
        type=["xlsx", "xls"],
        help=(
            f"Sin archivo subido se usa **{nombre_plantilla}** (hojas `data` + `parametros`). "
            "Si sube otro Excel con esas hojas, se usan en esta sesión."
        ),
    )
    if archivo_subido is not None:
        raw_bytes = archivo_subido.getvalue()
        upload_id = (archivo_subido.name, len(raw_bytes))
        if st.session_state.get("inv_upload_id") != upload_id:
            df_up, err_up = data_loader.cargar_datos_desde_upload(raw_bytes)
            if err_up:
                st.session_state["inv_error_carga"] = err_up
                st.error(err_up)
            else:
                _activar_archivo_subido(
                    df_up,
                    nombre=archivo_subido.name,
                    upload_id=upload_id,
                    file_bytes=raw_bytes,
                )
                st.rerun()
        st.caption(
            f"Archivo en sesión: **{archivo_subido.name}** "
            "(hoja `parametros` → JSON)"
        )
    else:
        if st.session_state.get("inv_upload_id") is not None:
            _activar_plantilla_demo()
            st.rerun()
        st.caption(f"Demo activo: **{nombre_plantilla}** (parámetros y drivers de plantilla)")


def _css_control_voz_sidebar() -> str:
    """Micrófono compacto en fila con el título (mismo patrón que profile1)."""
    return """
<style>
section[data-testid="stSidebar"] .lri-voz-row [data-testid="column"] {
    padding-top: 0 !important;
    padding-bottom: 0 !important;
}
section[data-testid="stSidebar"] .lri-voz-row [data-testid="stCustomComponent"] {
    margin: 0 !important;
    padding: 0 !important;
    background: transparent !important;
}
section[data-testid="stSidebar"] .lri-voz-row [data-testid="stCustomComponent"] iframe {
  height: 3.25rem !important;
  min-height: 3.25rem !important;
  max-height: 3.25rem !important;
  background: transparent !important;
  border: none !important;
}
section[data-testid="stSidebar"] .lri-voz-row [data-testid="stCustomComponent"] {
  background: transparent !important;
  border: none !important;
  box-shadow: none !important;
}
</style>
"""


def _transcribir_audio_es(audio_bytes: bytes) -> str:
    import io

    import speech_recognition as sr

    r = sr.Recognizer()
    with sr.AudioFile(io.BytesIO(audio_bytes)) as source:
        r.adjust_for_ambient_noise(source, duration=0.15)
        audio_data = r.record(source)
    return r.recognize_google(audio_data, language="es-CR")


def _render_control_voz_sidebar(_df: pd.DataFrame) -> None:
    """Micrófono: dicta categoría / subcategoría / proveedor → ChatGPT analiza SKUs a comprar."""
    if not INV_CONTROL_VOZ_HABILITADO:
        return
    if not _AUDIO_RECORDER_DISPONIBLE:
        st.caption("Micrófono no disponible (instale `audio-recorder-streamlit`).")
        return

    st.markdown(_css_control_voz_sidebar(), unsafe_allow_html=True)
    st.divider()
    st.markdown('<div class="lri-voz-row">', unsafe_allow_html=True)
    col_tit, col_mic = st.columns([1.2, 0.55], gap="small", vertical_alignment="center")
    with col_tit:
        st.markdown(
            dedent(
                """\
                <div style="color:#ffffff;line-height:1.25;">
                  <div style="font-size:1.02rem;font-weight:700;margin:0;">🎙️ Compras por voz</div>
                  <div style="font-size:0.78rem;font-weight:400;color:#e2e8f0;margin-top:2px;">
                    Digas SKU, categoría, subcategoría o proveedor
                  </div>
                </div>
                """
            ),
            unsafe_allow_html=True,
        )
    with col_mic:
        audio = audio_recorder(
            text="",
            pause_threshold=_VOICE_PAUSA_SILENCIO_SEG,
            energy_threshold=0.01,
            sample_rate=44100,
            neutral_color="#FFFFFF",
            recording_color="#22c55e",
            icon_name="microphone",
            icon_size="4x",
            key="inv_mic_console",
        )
        audio_bytes = audio.get("bytes") if isinstance(audio, dict) else audio

    st.markdown("</div>", unsafe_allow_html=True)

    en_skus = st.session_state.get("inv_contexto_decision") == skus_a_comprar.VISTA_NOMBRE
    tabla = st.session_state.get(skus_a_comprar.CLAVE_TABLA_COMPRAR)
    if not en_skus or not isinstance(tabla, pd.DataFrame) or tabla.empty:
        st.caption(
            "Abra **SKUs a comprar**. Ejemplos: «categoría alimentos», "
            "«proveedor Fleming», «SKU 46-020023», «artículo harina»."
        )
        return

    if audio_bytes:
        import hashlib

        audio_hash = hashlib.md5(audio_bytes, usedforsecurity=False).hexdigest()
        if audio_hash != st.session_state.get(_CLAVE_SKUS_REQ_AUDIO_HASH):
            st.session_state[_CLAVE_SKUS_REQ_AUDIO_HASH] = audio_hash
            try:
                dictado = _transcribir_audio_es(audio_bytes)
            except Exception as exc:
                st.sidebar.error(f"No se entendió el audio ({exc}). Intente de nuevo.")
                return

            st.session_state["inv_comando_voz_detectado"] = dictado
            parsed = skus_a_comprar.parsear_comando_voz_compra(dictado, tabla)
            if not parsed:
                st.sidebar.error(
                    f'No reconocí categoría/subcategoría/proveedor en: "{dictado}". '
                    "Ej.: «categoría alimentos» o «proveedor Fleming»."
                )
                return

            skus_a_comprar.aplicar_filtro_voz_en_sesion(parsed)
            filtrada, titulo = skus_a_comprar.filtrar_tabla_compra_por_nivel(
                tabla, parsed["nivel"], parsed.get("valor") or ""
            )
            if filtrada.empty:
                st.sidebar.warning(f"No hay SKUs a comprar para «{titulo}».")
                st.rerun()
                return

            rot = int(
                st.session_state.get(
                    skus_a_comprar.CLAVE_ROTACION,
                    skus_a_comprar._ROTACION_DESEADA_DEFAULT,
                )
            )
            dias = int(
                st.session_state.get(
                    skus_a_comprar.CLAVE_DIAS,
                    skus_a_comprar._DIAS_TRABAJO_DEFAULT,
                )
            )
            api_key = analisis_chatgpt.obtener_api_key()
            if not api_key:
                st.sidebar.error(
                    "Falta OPENAI_API_KEY (secrets.toml o panel ChatGPT)."
                )
                st.rerun()
                return

            with st.spinner(f"ChatGPT analizando compras · {titulo}…"):
                try:
                    hechos = analisis_chatgpt.hechos_requerimiento_compra(
                        filtrada,
                        titulo_vista=titulo,
                        rotacion=rot,
                        dias_trabajo=dias,
                        col_cantidad=skus_a_comprar.COL_CANTIDAD_COMPRAR,
                    )
                    # Texto completo (panel) + narración corta (voz).
                    texto = analisis_chatgpt.generar_requerimiento_compra(
                        hechos, api_key=api_key
                    )
                    narracion = analisis_chatgpt.generar_analisis_compra_hablado(
                        hechos, api_key=api_key
                    )
                    st.session_state[analisis_chatgpt.CLAVE_REQ_TEXTO] = texto
                    st.session_state[analisis_chatgpt.CLAVE_REQ_FP] = __import__(
                        "json"
                    ).dumps(hechos, ensure_ascii=False, sort_keys=True)
                    st.session_state[analisis_chatgpt.CLAVE_REQ_AUDIO] = None
                    try:
                        st.session_state[analisis_chatgpt.CLAVE_REQ_AUDIO] = (
                            analisis_chatgpt.sintetizar_voz_openai(
                                narracion, api_key=api_key
                            )
                        )
                    except Exception as exc_voz:
                        st.sidebar.warning(f"Análisis OK; audio no disponible: {exc_voz}")
                    st.session_state["inv_skus_req_ctx"] = {
                        "titulo": titulo,
                        "hechos": hechos,
                        "fingerprint": st.session_state[analisis_chatgpt.CLAVE_REQ_FP],
                        "rotacion": rot,
                        "dias": dias,
                    }
                    st.sidebar.success(
                        f'Filtro: **{parsed["nivel"]}** · "{parsed.get("valor") or "todos"}"'
                    )
                except Exception as exc:
                    st.sidebar.error(f"Error ChatGPT: {exc}")
            st.rerun()

    audio_out = st.session_state.get(analisis_chatgpt.CLAVE_REQ_AUDIO)
    if audio_out:
        st.caption("Audio del análisis de compra:")
        st.audio(audio_out, format="audio/mp3")

    if st.session_state.get("inv_comando_voz_detectado"):
        st.info(f'Dictado: *"{st.session_state["inv_comando_voz_detectado"]}"*')


def _fmt_moneda(v: float) -> str:
    return f"$ {v:,.0f}"


def _tarjeta_kpi(titulo: str, valor: str, clase_color: str) -> str:
    """Tarjeta KPI: título y valor centrados sobre un color de fondo."""
    return (
        f'<div class="lri-kpi-card {clase_color}">'
        f'<div class="lri-kpi-titulo">{html.escape(titulo)}</div>'
        f'<div class="lri-kpi-valor">{html.escape(valor)}</div>'
        "</div>"
    )


def _fila_kpis_gmroi(
    registros: str,
    gmroi: str,
    evai_pos: str,
    evai_neg: str,
    evai_neto: str,
) -> None:
    tarjetas = "".join(
        (
            _tarjeta_kpi("Registros", registros, "lri-kpi-azul"),
            _tarjeta_kpi("GMROI", gmroi, "lri-kpi-verde"),
            _tarjeta_kpi("EVAI+", evai_pos, "lri-kpi-naranja"),
            _tarjeta_kpi("EVAI-", evai_neg, "lri-kpi-gris"),
            _tarjeta_kpi("EVAI neto", evai_neto, "lri-kpi-azul-oscuro"),
        )
    )
    st.markdown(
        f'<div class="lri-kpi-row">{tarjetas}</div>',
        unsafe_allow_html=True,
    )


def _exportar_excel(df: pd.DataFrame, hoja: str = "datos") -> bytes:
    salida = io.BytesIO()
    with pd.ExcelWriter(salida, engine="openpyxl") as writer:
        df.to_excel(writer, sheet_name=hoja, index=False)
    salida.seek(0)
    return salida.getvalue()


def _formatos_tabla_completa(df: pd.DataFrame) -> dict[str, str]:
    """Formato por columna para la tabla completa (mismos nombres que Perfilado)."""
    fmt: dict[str, str] = {}
    for col in df.columns:
        if col not in df.select_dtypes(include="number").columns:
            continue
        cl = col.lower()
        if "demanda mes" in cl:
            fmt[col] = "{:,.0f}"
        elif cl in ("margen utilidad ventas", "factor escazes"):
            fmt[col] = "{:.0%}"
        elif cl in ("rotacion", "meses inventario"):
            fmt[col] = "{:.2f}" if col == "rotacion" else "{:.1f}"
        elif "cubicaje" in cl:
            fmt[col] = "{:.2f}"
        elif any(
            k in cl
            for k in (
                "ventas", "costo", "margen", "precio", "valor inventario",
                "inventario promedio", "inventario final", "transito",
            )
        ):
            fmt[col] = "$ {:,.2f}" if "precio" in cl or "costo unitario" in cl else "$ {:,.0f}"
        elif "empaque" in cl or "bultos tarima" in cl or "ordenes" in cl or "tiempo" in cl:
            fmt[col] = "{:,.0f}"
        else:
            fmt[col] = "{:,.2f}"
    return fmt


# ---------------------------------------------------------------------------
# Vistas
# ---------------------------------------------------------------------------
def vista_base_datos(df: pd.DataFrame, _params: dict) -> None:
    st.caption(
        "Tabla completa desde `perfilado.xlsx` (hoja data). "
        "Revise el paso 1 (parámetros) antes de analizar drivers."
    )

    st.markdown('<span class="lri-bd-kpis" hidden></span>', unsafe_allow_html=True)
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("SKUs", f"{df['codigo'].nunique():,}")
    c2.metric("Categorías", f"{df['categoria'].nunique():,}")
    c3.metric("Ventas totales", _fmt_moneda(df["ventas totales"].sum()))
    c4.metric("Margen bruto", _fmt_moneda(df["margen bruto total"].sum()))
    c5.metric("Valor inv. promedio", _fmt_moneda(df["valor inventario promedio"].sum()))

    st.divider()

    n_entrada = len(data_loader.COLUMNAS_NUMERICAS) + len(data_loader.COLUMNAS_TEXTO)
    n_calc = len(data_loader.COLUMNAS_CALCULADAS)
    st.caption(
        f"Tabla completa: **{len(df.columns)} columnas** "
        f"({n_entrada} de entrada + {n_calc} calculadas). "
        "Desplácese horizontalmente para ver demanda, inventarios y métricas financieras."
    )
    st.caption(
        "Columnas fijas: **código, categoría, subcategoría, descripción**. "
        "Los **títulos permanecen visibles** al desplazar vertical u horizontalmente. "
        "Desde **país** los datos van centrados."
    )

    fs = _tabla_font_px()
    fmt = _formatos_tabla_completa(df)
    ui_theme.mostrar_tabla_html(
        df.style.format(fmt),
        fs,
        n_filas=len(df),
        altura_px=ui_theme.altura_tabla_area_scroll(len(df), fs),
        layout="ancha",
        format_items=tuple(sorted(fmt.items())),
    )

    st.caption("Exportar la base transformada:")
    col_a, col_b = st.columns(2)
    col_a.download_button(
        "Descargar CSV",
        data=df.to_csv(index=False).encode("utf-8"),
        file_name="inventario_transformado.csv",
        use_container_width=True,
    )
    col_b.download_button(
        "Descargar Excel",
        data=_exportar_excel(df, "base_transformada"),
        file_name="inventario_transformado.xlsx",
        use_container_width=True,
    )


def _tabla_pivote(df: pd.DataFrame, dimension: str) -> pd.DataFrame:
    mapa = {
        "codigo": "count",
        "inventario promedio bultos": "sum",
        "bultos vendidos": "sum",
        "valor inventario promedio": "sum",
        "ventas totales": "sum",
        "margen bruto total": "sum",
        "cubicaje inventario": "sum",
        "ordenes anual": "sum",
    }
    pivote = pd.pivot_table(
        df, index=dimension, values=list(mapa.keys()), aggfunc=mapa, sort=False
    )
    pivote.columns = [f"{agg}({key})" for key, agg in mapa.items()]
    pivote = pivote.sort_values(by="sum(ventas totales)", ascending=False).round(0)
    return pivote


def _escuadron_drivers_resumen(
    pct: pd.DataFrame,
    dimension: str,
    *,
    cols_por_fila: int = 4,
) -> None:
    """Tarjetas por driver con la categoría líder y su participación."""
    st.markdown("**Escuadrón de drivers**")
    st.caption("Participación por driver: categoría con mayor peso en cada métrica.")
    drivers = list(pct.columns)
    for i in range(0, len(drivers), cols_por_fila):
        cols = st.columns(cols_por_fila, gap="medium")
        for j, col in enumerate(cols):
            idx = i + j
            if idx >= len(drivers):
                break
            driver = drivers[idx]
            serie = pct[driver]
            if serie.empty:
                continue
            top_idx = serie.idxmax()
            top_val = float(serie.max())
            acento = PALETA[idx % len(PALETA)]
            with col:
                with st.container(border=True):
                    st.markdown(
                        f'<div style="border-left:4px solid {acento};padding-left:8px;">'
                        f'<div style="font-size:14px;color:#94a3b8;">Driver</div>'
                        f'<div style="font-size:17px;font-weight:700;color:#f8fafc;">{driver}</div></div>',
                        unsafe_allow_html=True,
                    )
                    st.metric(
                        label=str(top_idx),
                        value=f"{top_val:.1%}",
                        help=f"Mayor participación en «{driver}» ({dimension})",
                    )


def vista_drivers(df: pd.DataFrame, params: dict) -> None:
    ventas = parametros.tag_a_dataframe(params, "gen_financieros_calculados")["Valor"].iloc[0]
    st.caption(
        f"Base transformada y parámetros del paso 1 "
        f"(ventas calculadas: $ {float(ventas):,.0f}). "
        "Use las ventanas laterales para comparar valores y participación."
    )
    col_ag, col_rd = st.columns([0.7, 2], vertical_alignment="center")
    with col_ag:
        _etiqueta_al_lado("Agrupar por")
    with col_rd:
        dimension = st.radio(
            "Agrupar por:",
            options=["categoria", "subcategoria"],
            format_func=lambda x: "Categoría" if x == "categoria" else "Subcategoría",
            horizontal=True,
            label_visibility="collapsed",
        )

    pivote = _tabla_pivote(df, dimension)
    fs = _tabla_font_px()

    fmt_abs = {
        "count(codigo)": "{:,.0f}",
        "sum(inventario promedio bultos)": "{:,.0f}",
        "sum(bultos vendidos)": "{:,.0f}",
        "sum(valor inventario promedio)": "$ {:,.0f}",
        "sum(ventas totales)": "$ {:,.0f}",
        "sum(margen bruto total)": "$ {:,.0f}",
        "sum(cubicaje inventario)": "{:,.0f} m³",
        "sum(ordenes anual)": "{:,.0f}",
    }

    pct = pivote.copy()
    pct.columns = [
        "% SKUs", "% inv prom/bult", "% bult vendidos", "% valor inv prom",
        "% ventas totales", "% margen bruto", "% cub inv prom", "% ordenes anual",
    ]
    pct = pct.div(pct.sum(axis=0), axis=1)

    col_abs, col_pct = st.columns(2, gap="large")
    with col_abs:
        st.markdown("**Valores absolutos**")
        ui_theme.mostrar_tabla_html(
            pivote.style.format(fmt_abs),
            fs,
            n_filas=len(pivote),
            altura_px=ui_theme.altura_tabla_px(len(pivote), fs, min_h=320, max_h=560),
        )
    with col_pct:
        st.markdown("**Participación % por driver**")
        ui_theme.mostrar_tabla_html(
            pct.style.format("{:.1%}"),
            fs,
            n_filas=len(pct),
            altura_px=ui_theme.altura_tabla_px(len(pct), fs, min_h=320, max_h=560),
        )

    _escuadron_drivers_resumen(pct, dimension)

    fig = px.bar(
        pct.reset_index().melt(id_vars=dimension, var_name="Driver", value_name="pct"),
        x="Driver",
        y="pct",
        color=dimension,
        barmode="group",
        title="Participación por driver",
        color_discrete_sequence=PALETA,
    )
    fig.update_layout(yaxis_tickformat=".0%", height=460)
    st.plotly_chart(fig, use_container_width=True)


def vista_asignacion_drivers(df: pd.DataFrame, params: dict) -> None:
    """Asignación de drivers a líneas contables (tabla única con scroll)."""
    st.caption(
        "Almacenaje e inventario en **una sola tabla**. Edite la columna **Driver** "
        "y revise **En archivo** antes de grabar al final."
    )

    tabla_valor = scorecard.tabla_pivote_valores(df, "categoria")
    tabla_pct = scorecard.tabla_pivote_porcentajes(tabla_valor)
    pct_sin_total = tabla_pct.drop(columns=["Total"], errors="ignore")

    inv_alm_n, _ = parametros.extraer_tag(params, "alm_inversiones")
    cost_alm_n, _ = parametros.extraer_tag(params, "alm_costosgastos")
    inv_inv_n, _ = parametros.extraer_tag(params, "inv_inversiones")
    inv_calc_n, _ = parametros.extraer_tag(params, "inv_inversiones_calculado")
    inv_cost_n, _ = parametros.extraer_tag(params, "inv_costosgastos")
    cost_inv_n = inv_calc_n[1:] + inv_cost_n

    scorecard.mostrar_asignacion_drivers_unificada(
        pct_sin_total,
        inv_alm_n,
        cost_alm_n,
        inv_inv_n,
        cost_inv_n,
    )

    st.divider()
    if st.button(
        "Grabar las nuevas asignaciones de drivers",
        type="primary",
        use_container_width=True,
        key="inv_btn_grabar_drivers",
    ):
        scorecard.guardar_asignacion_drivers(
            pct_sin_total,
            inv_alm_n,
            cost_alm_n,
            inv_inv_n,
            cost_inv_n,
        )
        st.success(
            "Asignación grabada en `drivers_guardados.json`. "
            "Permanece hasta que la cambie y vuelva a grabar."
        )
        st.rerun()

    if scorecard.existe_asignacion_guardada():
        st.caption(
            f"Última versión persistente: `{os.path.basename(scorecard.ARCHIVO_DRIVERS_GUARDADO)}`. "
            "**● cambio pendiente** = distinto al archivo; **✓ grabado** = coincide."
        )
    else:
        st.caption(
            "Aún no hay archivo guardado. Los cambios en sesión aplican al Scorecard; "
            "use el botón de arriba para conservarlos al cerrar la app."
        )


def _inicializar_controles_gmroi() -> None:
    """Valores por defecto de los controles GMROI/EVAI (sidebar)."""
    for clave, valor in (
        ("inv_gmroi_nivel", "codigo"),
        ("inv_gmroi_icc_por", "categoria"),
        ("inv_gmroi_mostrar_tabla", False),
        ("inv_gmroi_top_n", 20),
        ("inv_gmroi_pareto_set", "Desactivado (Paleta Azul)"),
        ("inv_gmroi_pareto_acumulado", False),
        ("inv_gmroi_filtro_categoria", "— Todas las categorías —"),
        ("inv_gmroi_filtro_subcategoria", "— Todas las subcategorías —"),
        ("inv_gmroi_filtro_codigo", "— Todos los códigos —"),
    ):
        if clave not in st.session_state:
            st.session_state[clave] = valor
    st.session_state["inv_gmroi_nivel"] = scorecard.normalizar_nivel_gmroi(
        str(st.session_state["inv_gmroi_nivel"])
    )


_CLAVE_TOGGLE_TABLA_GMROI = "_inv_gmroi_tabla_toggle_pendiente"


def _aplicar_toggle_tabla_gmroi_pendiente() -> None:
    """Aplica el toggle del botón 📋 antes de instanciar el checkbox de tabla."""
    if _CLAVE_TOGGLE_TABLA_GMROI in st.session_state:
        st.session_state["inv_gmroi_mostrar_tabla"] = st.session_state.pop(_CLAVE_TOGGLE_TABLA_GMROI)


def _on_cambio_nivel_gmroi() -> None:
    """Al presentar por categoría/subcategoría, alinear el ICC al mismo grano."""
    nivel = scorecard.normalizar_nivel_gmroi(str(st.session_state.get("inv_gmroi_nivel") or ""))
    if nivel == "subcategoria":
        st.session_state["inv_gmroi_icc_por"] = "subcategoria"
    elif nivel == "categoria":
        st.session_state["inv_gmroi_icc_por"] = "categoria"


def _etiqueta_al_lado(titulo: str) -> None:
    st.markdown(
        f"<div style='display:flex;align-items:center;height:2.4rem;margin:0;"
        f"font-weight:600;white-space:nowrap;'>{titulo}</div>",
        unsafe_allow_html=True,
    )


def _controles_opciones_gmroi() -> None:
    """Nivel de presentación (siempre visible) + ICC/Pareto/límite en expander."""
    col_tit, col_ctrl = st.columns([1.15, 2], vertical_alignment="center")
    with col_tit:
        _etiqueta_al_lado("Presentar GMROI y EVAI por")
    with col_ctrl:
        st.radio(
            "Presentar GMROI y EVAI por",
            options=list(scorecard._NIVELES_GMROI),
            format_func=lambda x: scorecard._ETIQUETAS_NIVEL[x],
            horizontal=True,
            key="inv_gmroi_nivel",
            label_visibility="collapsed",
            on_change=_on_cambio_nivel_gmroi,
            help="Código (SKU) · Categoría · Subcategoría. "
            "Al elegir categoría o subcategoría, el ICC se alinea automáticamente.",
        )
    with st.expander("Opciones (ICC, Pareto, límite de gráfico)", expanded=False):
        c1, c2 = st.columns(2)
        with c1:
            t1, b1 = st.columns([0.9, 1.4], vertical_alignment="center")
            with t1:
                _etiqueta_al_lado("Asignar ICC por")
            with b1:
                st.selectbox(
                    "Asignar ICC por",
                    options=["categoria", "subcategoria"],
                    format_func=lambda x: "Categoría" if x == "categoria" else "Subcategoría",
                    key="inv_gmroi_icc_por",
                    label_visibility="collapsed",
                    help="Grupo del scorecard para repartir el costo de mantener inventario. "
                    "Debe coincidir con el nivel de presentación para EVAI coherente.",
                )
            t2, b2 = st.columns([0.9, 1.4], vertical_alignment="center")
            with t2:
                _etiqueta_al_lado("Análisis Pareto")
            with b2:
                st.selectbox(
                    "Análisis Pareto",
                    options=scorecard.OPCIONES_PARETO_GMROI,
                    key="inv_gmroi_pareto_set",
                    label_visibility="collapsed",
                    help="Segmenta ítems en tramos (verde · amarillo · rojo) como en Perfilado.",
                )
        with c2:
            st.slider(
                "Máx. registros (solo nivel Código)",
                min_value=5,
                max_value=100,
                key="inv_gmroi_top_n",
                help="Con Categoría o Subcategoría se muestran todos los grupos. "
                "Este límite aplica solo al nivel Código sin filtro.",
            )
            if "Desactivado" not in st.session_state.get("inv_gmroi_pareto_set", ""):
                st.checkbox("Curva % acumulado", key="inv_gmroi_pareto_acumulado")
            st.checkbox(
                "Mostrar tabla detallada",
                key="inv_gmroi_mostrar_tabla",
                help="También puede abrirla con el botón Tabla de cálculos más abajo.",
            )


_OPCION_TODAS_CAT = "— Todas las categorías —"
_OPCION_TODAS_SUB = "— Todas las subcategorías —"
_OPCION_TODOS_COD = "— Todos los códigos —"


def _reset_filtros_gmroi_subcategoria() -> None:
    st.session_state["inv_gmroi_filtro_subcategoria"] = _OPCION_TODAS_SUB
    st.session_state["inv_gmroi_filtro_codigo"] = _OPCION_TODOS_COD


def _reset_filtros_gmroi_codigo() -> None:
    st.session_state["inv_gmroi_filtro_codigo"] = _OPCION_TODOS_COD


def _controles_filtro_gmroi(df: pd.DataFrame) -> tuple[str | None, str | None, str | None]:
    """Filtros superiores: categoría, subcategoría y código."""
    for clave, default in (
        ("inv_gmroi_filtro_categoria", _OPCION_TODAS_CAT),
        ("inv_gmroi_filtro_subcategoria", _OPCION_TODAS_SUB),
        ("inv_gmroi_filtro_codigo", _OPCION_TODOS_COD),
    ):
        if st.session_state.get(clave) in ("— Todas —", None):
            st.session_state[clave] = default

    categorias = [_OPCION_TODAS_CAT, *sorted(df["categoria"].dropna().astype(str).unique())]
    c1, c2, c3 = st.columns(3)
    with c1:
        t_cat, b_cat = st.columns([0.7, 1.5], vertical_alignment="center")
        with t_cat:
            _etiqueta_al_lado("Categoría")
        with b_cat:
            cat_sel = st.selectbox(
                "Categoría",
                categorias,
                key="inv_gmroi_filtro_categoria",
                label_visibility="collapsed",
                on_change=_reset_filtros_gmroi_subcategoria,
            )
    cat_filtro = cat_sel if cat_sel != _OPCION_TODAS_CAT else None

    if cat_filtro:
        mask_sub = df["categoria"].astype(str) == cat_filtro
    else:
        mask_sub = pd.Series(True, index=df.index)
    sub_opts = sorted(df.loc[mask_sub, "subcategoria"].dropna().astype(str).unique())

    with c2:
        t_sub, b_sub = st.columns([0.85, 1.4], vertical_alignment="center")
        with t_sub:
            _etiqueta_al_lado("Subcategoría")
        with b_sub:
            sub_sel = st.selectbox(
                "Subcategoría",
                [_OPCION_TODAS_SUB, *sub_opts],
                key="inv_gmroi_filtro_subcategoria",
                label_visibility="collapsed",
                on_change=_reset_filtros_gmroi_codigo,
            )
    sub_filtro = sub_sel if sub_sel != _OPCION_TODAS_SUB else None

    mask_cod = mask_sub
    if sub_filtro:
        mask_cod = mask_cod & (df["subcategoria"].astype(str) == sub_filtro)
    cod_opts = sorted(df.loc[mask_cod, "codigo"].dropna().astype(str).unique())

    with c3:
        t_cod, b_cod = st.columns([0.55, 1.6], vertical_alignment="center")
        with t_cod:
            _etiqueta_al_lado("Código")
        with b_cod:
            cod_sel = st.selectbox(
                "Código",
                [_OPCION_TODOS_COD, *cod_opts],
                key="inv_gmroi_filtro_codigo",
                label_visibility="collapsed",
                help="Un artículo específico: GMROI y EVAI de ese SKU.",
            )
    cod_filtro = cod_sel if cod_sel != _OPCION_TODOS_COD else None

    return cat_filtro, sub_filtro, cod_filtro


def _render_analisis_destruccion_valor(
    tabla_sku: pd.DataFrame,
    *,
    icc_por: str,
) -> None:
    """Bloque de hechos EVAI + análisis narrado por ChatGPT (voz OpenAI)."""
    analisis = destruccion_valor.analizar_destruccion_valor(
        tabla_sku,
        dimension_icc=icc_por,
    )
    gmroi_prom = None
    if "GMROI" in tabla_sku.columns and not tabla_sku.empty:
        gmroi_prom = float(tabla_sku["GMROI"].replace(0, np.nan).mean())

    titulo_expander = "Análisis: destrucción de valor (EVAI −)"
    if analisis.n_productos:
        titulo_expander += (
            f" — {analisis.n_productos} producto(s), "
            f"−${abs(analisis.monto_total):,.0f}"
        )

    with st.expander(titulo_expander, expanded=False):
        st.caption(
            "Hechos del filtro actual (EVAI negativo vs promedio del grupo ICC). "
            "ChatGPT narra solo un **resumen**; el detalle de códigos queda impreso abajo."
        )
        st.markdown(destruccion_valor.markdown_analisis(analisis))

    analisis_chatgpt.render_panel_chatgpt(
        analisis,
        tabla_sku=tabla_sku,
        icc_por=icc_por,
        gmroi_promedio=gmroi_prom,
    )


def vista_gmroi_evai(df: pd.DataFrame, params: dict) -> None:
    """Gráficos GMROI/EVAI por código, categoría o subcategoría; tabla opcional."""
    _inicializar_controles_gmroi()
    # Alinear ICC al grano de presentación ANTES de crear los widgets
    nivel_prev = scorecard.normalizar_nivel_gmroi(
        str(st.session_state.get("inv_gmroi_nivel") or "codigo")
    )
    if nivel_prev == "subcategoria":
        st.session_state["inv_gmroi_icc_por"] = "subcategoria"
    elif nivel_prev == "categoria":
        st.session_state["inv_gmroi_icc_por"] = "categoria"

    cat_filtro, sub_filtro, cod_filtro = _controles_filtro_gmroi(df)
    _controles_opciones_gmroi()
    nivel = scorecard.normalizar_nivel_gmroi(st.session_state["inv_gmroi_nivel"])
    icc_por = st.session_state["inv_gmroi_icc_por"]
    top_n = int(st.session_state["inv_gmroi_top_n"])
    mostrar_tabla = st.session_state["inv_gmroi_mostrar_tabla"]
    set_pareto = st.session_state["inv_gmroi_pareto_set"]
    pareto_acum = st.session_state.get("inv_gmroi_pareto_acumulado", False)
    etiqueta_nivel = scorecard._ETIQUETAS_NIVEL[nivel]
    etiqueta_icc = "cat." if icc_por == "categoria" else "subcat."
    pareto_txt = set_pareto if "Desactivado" not in set_pareto else "Paleta azul → blanco"

    filtro_txt = etiqueta_nivel
    if cat_filtro:
        filtro_txt += f" · {cat_filtro}"
    if sub_filtro:
        filtro_txt += f" · {sub_filtro}"
    if cod_filtro:
        filtro_txt += f" · {cod_filtro}"

    try:
        tabla_sku = scorecard.tabla_gmroi_evai_por_sku(df, params, icc_por)
        tabla_sku = scorecard.filtrar_tabla_gmroi_sku(
            tabla_sku,
            categoria=cat_filtro,
            subcategoria=sub_filtro,
            codigo=cod_filtro,
        )
        if tabla_sku.empty:
            st.warning("No hay productos para los filtros seleccionados.")
            return
        tabla = scorecard.tabla_gmroi_evai_resumen(tabla_sku, nivel)
        if tabla.empty:
            st.warning(
                f"No hay grupos de {etiqueta_nivel.lower()} con datos para graficar. "
                "Revise filtros o la columna subcategoría en la base."
            )
            return
    except Exception as exc:
        st.error(f"No se pudo calcular GMROI/EVAI: {exc}")
        return

    # Categoría y subcategoría: siempre todos los grupos. Top N solo en nivel Código.
    if nivel in ("categoria", "subcategoria"):
        mostrar_todos_graf = True
    else:
        mostrar_todos_graf = bool(cat_filtro or sub_filtro or cod_filtro)
    limite_txt = (
        f"todos ({len(tabla):,})"
        if mostrar_todos_graf
        else f"top {top_n}"
    )
    gmroi_max = float(tabla["GMROI"].max()) if not tabla.empty else 0.0
    st.caption(
        f"{filtro_txt} · ICC×{etiqueta_icc} · n={len(tabla):,} · "
        f"GMROI máx={gmroi_max:.2f} · "
        "Fórmula: GMROI = margen bruto ÷ valor inventario promedio (sum/sum al agrupar). "
        "Mismo dato en gráfico y tabla."
    )

    evai_vals = tabla_sku["EVAI"].astype(float)
    evai_pos = float(evai_vals[evai_vals > 0].sum())
    evai_neg = float(evai_vals[evai_vals < 0].sum())
    evai_neto = float(evai_vals.sum())
    gmroi_prom = tabla["GMROI"].replace(0, np.nan).mean()

    _fila_kpis_gmroi(
        f"{len(tabla):,}",
        f"{gmroi_prom:.2f}" if pd.notna(gmroi_prom) else "—",
        _fmt_moneda(evai_pos),
        _fmt_moneda(abs(evai_neg)),
        _fmt_moneda(evai_neto),
    )

    st.caption("Gráficos verticales — mayor a menor (desplácese horizontalmente si hay muchos códigos)")
    g1, g2 = st.columns(2, gap="large")
    with g1:
        scorecard.grafico_gmroi_barras(
            tabla,
            nivel=nivel,
            top_n=top_n,
            metrica="GMROI",
            set_pareto=set_pareto,
            mostrar_acumulado=pareto_acum,
            mostrar_todos=mostrar_todos_graf,
        )
    with g2:
        scorecard.grafico_gmroi_barras(
            tabla,
            nivel=nivel,
            top_n=top_n,
            metrica="EVAI",
            set_pareto=set_pareto,
            mostrar_acumulado=pareto_acum,
            mostrar_todos=mostrar_todos_graf,
        )

    _render_analisis_destruccion_valor(tabla_sku, icc_por=icc_por)

    st.divider()
    btn_col, txt_col = st.columns([1, 4], vertical_alignment="center")
    with btn_col:
        etiqueta_btn = "📋 Ocultar tabla" if mostrar_tabla else "📋 Tabla de cálculos"
        if st.button(
            etiqueta_btn,
            key="inv_toggle_tabla_gmroi",
            use_container_width=True,
            help="Muestra u oculta la tabla con todos los cálculos (útil para imprimir o exportar).",
        ):
            st.session_state[_CLAVE_TOGGLE_TABLA_GMROI] = not mostrar_tabla
            st.rerun()
    with txt_col:
        if mostrar_tabla:
            st.caption(
                "Tabla completa de **código** a **EVAI**: se muestran **25 filas**; "
                "use el scroll **dentro del recuadro** para ver el resto. Cabecera fija."
            )
        else:
            st.caption(
                "La tabla está colapsada. Use **Tabla de cálculos** para revisar o imprimir el detalle."
            )

    if mostrar_tabla:
        scorecard.render_tabla_gmroi_evai(tabla)
        export = scorecard.tabla_export_gmroi(tabla)
        st.caption("Exportar tabla:")
        col_a, col_b = st.columns(2)
        base = f"gmroi_evai_{nivel}"
        col_a.download_button(
            "Descargar CSV",
            data=export.to_csv(index=False).encode("utf-8-sig"),
            file_name=f"{base}.csv",
            use_container_width=True,
            key="gmroi_evai_dl_csv",
        )
        col_b.download_button(
            "Descargar Excel",
            data=_exportar_excel(export, "gmroi_evai"),
            file_name=f"{base}.xlsx",
            use_container_width=True,
            key="gmroi_evai_dl_xlsx",
        )


def vista_scorecard(df: pd.DataFrame, params: dict) -> None:
    """Tablero financiero / scorecard — solo resultados (drivers ya asignados)."""
    fs = _tabla_font_px()
    st.caption(
        "Tablero en tres niveles: **almacenaje**, **inventarios** y **resumen de métricas**. "
        "Los drivers se asignan en la vista *Drivers (tentativo)*."
    )
    col_ag, col_rd = st.columns([0.7, 2], vertical_alignment="center")
    with col_ag:
        _etiqueta_al_lado("Agrupar por")
    with col_rd:
        dimension = st.radio(
            "Agrupar por:",
            options=["categoria", "subcategoria"],
            format_func=lambda x: "Categoría" if x == "categoria" else "Subcategoría",
            horizontal=True,
            key="scorecard_dimension",
            label_visibility="collapsed",
        )

    tabla_valor = scorecard.tabla_pivote_valores(df, dimension)
    tabla_pct = scorecard.tabla_pivote_porcentajes(tabla_valor)
    pct_sin_total = tabla_pct.drop(columns=["Total"], errors="ignore")

    capital_pct = float(parametros.extraer_tag(params, "gen_financieros")[1][0])

    inv_alm_n, inv_alm_v = parametros.extraer_tag(params, "alm_inversiones")
    cost_alm_n, cost_alm_v = parametros.extraer_tag(params, "alm_costosgastos")
    # Montos íntegros: la suma por categorías debe igualar el parámetro (p. ej. 85 000).
    # El % de capital se aplica solo a inversiones dentro de scorecard_completo.
    cost_alm_vals = list(cost_alm_v)

    inv_inv_n, inv_inv_v = parametros.extraer_tag(params, "inv_inversiones")
    inv_calc_n, inv_calc_v = parametros.extraer_tag(params, "inv_inversiones_calculado")
    inv_cost_n, inv_cost_v = parametros.extraer_tag(params, "inv_costosgastos")
    # Omite activo de inventario; incluye costo financiero calculado + gastos.
    cost_inv_n = inv_calc_n[1:] + inv_cost_n
    cost_inv_v = inv_calc_v[1:] + inv_cost_v

    sc_alm_all = scorecard.scorecard_completo(
        pct_sin_total,
        scorecard.TABLA_DRIVERS_ALMACEN,
        inv_alm_n,
        inv_alm_v,
        capital_pct,
        cost_alm_n,
        cost_alm_vals,
    )
    sc_inv_all = scorecard.scorecard_completo(
        pct_sin_total,
        scorecard.TABLA_DRIVERS_INVENTARIO,
        inv_inv_n,
        inv_inv_v,
        capital_pct,
        cost_inv_n,
        cost_inv_v,
    )

    hdr_alm, _ = st.columns([5, 1], gap="small", vertical_alignment="center")
    with hdr_alm:
        ui_theme.titulo_seccion_scorecard(
            1,
            "Scorecard de almacenaje",
            subtitulo="Costos del almacén — inversiones y gastos de almacenaje por driver",
            font_px=fs,
        )
    alm_tabla = scorecard.mostrar_scorecard(
        pct_sin_total,
        scorecard.TABLA_DRIVERS_ALMACEN,
        inv_alm_n,
        cost_alm_n,
        sc_alm_all,
    )
    _, dl_alm = st.columns([5, 1], gap="small")
    with dl_alm:
        st.download_button(
            "Excel almacenaje",
            data=_exportar_excel(alm_tabla, "scorecard_almacen"),
            file_name=f"scorecard_almacen_{dimension}.xlsx",
            use_container_width=True,
            key="scorecard_dl_alm",
        )

    ui_theme.separador_scorecard()

    hdr_inv, _ = st.columns([5, 1], gap="small", vertical_alignment="center")
    with hdr_inv:
        ui_theme.titulo_seccion_scorecard(
            2,
            "Scorecard de inventarios",
            subtitulo="Costos del inventario — inversiones, oficina y control por driver",
            font_px=fs,
        )
    inv_tabla = scorecard.mostrar_scorecard(
        pct_sin_total,
        scorecard.TABLA_DRIVERS_INVENTARIO,
        inv_inv_n,
        cost_inv_n,
        sc_inv_all,
    )
    _, dl_inv = st.columns([5, 1], gap="small")
    with dl_inv:
        st.download_button(
            "Excel inventarios",
            data=_exportar_excel(inv_tabla, "scorecard_inventario"),
            file_name=f"scorecard_inventario_{dimension}.xlsx",
            use_container_width=True,
            key="scorecard_dl_inv",
        )

    # Control cruzado: Parámetros ↔ Costo Totales ↔ suma de categorías
    montos_esp = scorecard.montos_esperados_por_fila(params)
    ctrl_alm = scorecard.control_cruzado_scorecard(alm_tabla, montos_esp)
    ctrl_inv = scorecard.control_cruzado_scorecard(inv_tabla, montos_esp)
    ok_a, fail_a = scorecard.resumen_control_cruzado(ctrl_alm)
    ok_i, fail_i = scorecard.resumen_control_cruzado(ctrl_inv)
    with st.expander(
        "Control cruzado Parámetros ↔ Scorecard (Costo Totales)",
        expanded=(fail_a + fail_i) > 0,
    ):
        st.caption(
            "Gastos (incl. **Seguros del inventario**): **Costo Totales** = monto del parámetro "
            "(reparto solo por % driver, sin × capital). "
            "Inversiones de almacén (edificio, equipos, WMS, etc.): "
            "**Costo Totales** = parámetro × (% costo de capital). "
            "En ambos casos, la suma de categorías/subcategorías = **Costo Totales**."
        )
        if fail_a + fail_i == 0:
            st.success(
                f"Almacenaje: {ok_a}/{ok_a} OK · Inventarios: {ok_i}/{ok_i} OK. "
                "Totales alineados con parámetros."
            )
        else:
            st.error(
                f"Hay diferencias: almacenaje fallas={fail_a}, inventarios fallas={fail_i}."
            )
        c_a, c_i = st.columns(2)
        with c_a:
            st.markdown("**Almacenaje**")
            st.dataframe(ctrl_alm, use_container_width=True, hide_index=True)
        with c_i:
            st.markdown("**Inventarios**")
            st.dataframe(ctrl_inv, use_container_width=True, hide_index=True)

    total_df = scorecard.scorecard_total(alm_tabla, inv_tabla, tabla_valor)
    st.session_state["inv_scorecard_total"] = total_df

    ui_theme.separador_scorecard()

    hdr_kpi, _ = st.columns([5, 1], gap="small", vertical_alignment="center")
    with hdr_kpi:
        grano = "categoría" if dimension == "categoria" else "subcategoría"
        ui_theme.titulo_seccion_scorecard(
            3,
            "Resumen y métricas",
            subtitulo=f"ICC, ICR, rotación, GMROI, EVAI y ratios por {grano}",
            font_px=fs,
        )
    scorecard.mostrar_kpis_totales(total_df)
    _, dl_kpi = st.columns([5, 1], gap="small")
    with dl_kpi:
        st.download_button(
            "Excel KPI's",
            data=_exportar_excel(total_df.reset_index(names=["KPI"])),
            file_name=f"scorecard_total_{dimension}.xlsx",
            use_container_width=True,
            key="scorecard_dl_total",
        )

    with st.expander("Gráficos ICC / ICR", expanded=False):
        scorecard._grafico_barras_horizontal(alm_tabla, inv_tabla)
        total_df = st.session_state.get("inv_scorecard_total")
        if total_df is not None:
            col_g1, col_g2 = st.columns(2)
            with col_g1:
                scorecard._grafico_barras_valor_icc(total_df)
            with col_g2:
                scorecard._grafico_barras_icr(total_df)


def _parametros_calculados_setbox(
    params: dict,
    tag: str,
    titulo: str,
    *,
    layout: ui_theme.LayoutParametros | None = None,
    es_porcentaje: bool = False,
) -> None:
    """Parámetros del Excel: set box fijo (mismo formato que editables, solo lectura)."""
    fs = _tabla_font_px()
    tabla = parametros.tag_a_dataframe(params, tag)
    if layout is None:
        medidas = ui_theme.medidas_input_estandar(fs)
        layout = ui_theme.crear_layout_parametros(
            [str(x) for x in tabla["Parámetro"]],
            fs,
            grupo_id=tag,
            medidas_inp=medidas,
        )
    ui_theme.titulo_seccion_parametros(titulo, editable=False, font_px=fs, tag=tag)
    st.caption(
        "Valores **fijos** (rojo suave): desde la hoja Excel de parámetros o calculados "
        "desde la hoja de datos. Sin edición manual en pantalla."
    )
    ui_theme.editor_parametros_solo_lectura(
        tabla,
        tag,
        fs,
        layout=layout,
        es_porcentaje=es_porcentaje,
    )


def _editor_parametros(
    params: dict,
    tag: str,
    titulo: str,
    df: pd.DataFrame,
    formato: str | None = None,
    *,
    layout: ui_theme.LayoutParametros | None = None,
    medidas_inp: tuple[int, int, int, int] | None = None,
) -> dict:
    """Tabla editable de parámetros manuales; persiste en session_state."""
    fs = _tabla_font_px()
    base = parametros.tag_a_dataframe(params, tag)
    if layout is None:
        medidas = medidas_inp or ui_theme.medidas_input_estandar(fs)
        layout = ui_theme.crear_layout_parametros(
            [str(x) for x in base["Parámetro"]],
            fs,
            grupo_id=tag,
            medidas_inp=medidas,
        )
    ui_theme.titulo_seccion_parametros(titulo, editable=True, font_px=fs, tag=tag)
    editado = ui_theme.editor_parametros_compacto(
        base,
        tag,
        fs,
        es_porcentaje=formato is not None,
        layout=layout,
    )
    actualizado = parametros.dataframe_editable_a_tag(params, tag, editado, inplace=True)
    return actualizado


def vista_parametros_generales(df: pd.DataFrame, params: dict) -> None:
    """Solo lectura: valores desde hoja Excel ``parametros`` (escritos en JSON)."""
    ui_theme.leyenda_origen_parametros()
    st.info(
        "Los parámetros **ya no se editan en pantalla**. Se leen de la hoja **`parametros`** "
        f"del Excel (`{os.path.basename(parametros.ARCHIVO_EXCEL_PARAMETROS)}`) y se "
        "guardan en JSON. Al guardar/recargar, **toda la app se recalcula sola** "
        "(GMROI, EVAI, Scorecard). También se actualiza sola si cambia el Excel en disco."
    )

    col_sec, col_tab = st.columns([0.7, 2.6], vertical_alignment="center")
    with col_sec:
        _etiqueta_al_lado("Sección")
    with col_tab:
        pestaña = st.radio(
            "Sección de parámetros",
            ["Parámetros Almacenaje", "Parámetros Inventario", "Parámetros Generales"],
            horizontal=True,
            key="inv_pestaña_parametros",
            label_visibility="collapsed",
        )

    if pestaña == "Parámetros Almacenaje":
        _parametros_calculados_setbox(params, "alm_datos", "Datos (desde Excel parámetros)")
        ui_theme.separador_parametros()
        _parametros_calculados_setbox(
            params, "alm_costosgastos", "Costos y gastos (desde Excel parámetros)"
        )
        ui_theme.separador_parametros()
        _parametros_calculados_setbox(
            params, "alm_inversiones", "Inversiones (desde Excel parámetros)"
        )

    elif pestaña == "Parámetros Inventario":
        _parametros_calculados_setbox(params, "inv_datos_calculados", "Datos (calculados hoja data)")
        ui_theme.separador_parametros()
        _parametros_calculados_setbox(params, "inv_datos", "Datos (desde Excel parámetros)")
        ui_theme.separador_parametros()
        _parametros_calculados_setbox(
            params, "inv_costosgastos", "Costos y gastos (desde Excel parámetros)"
        )
        ui_theme.separador_parametros()
        _parametros_calculados_setbox(
            params, "inv_inversiones_calculado", "Inversiones (calculadas hoja data)"
        )
        ui_theme.separador_parametros()
        _parametros_calculados_setbox(
            params, "inv_inversiones", "Inversiones (desde Excel parámetros)"
        )

    else:
        _parametros_calculados_setbox(
            params, "gen_financieros_calculados", "Financieros (calculados hoja data)"
        )
        ui_theme.separador_parametros()
        _parametros_calculados_setbox(
            params, "gen_financieros", "Financieros (desde Excel parámetros)",
            es_porcentaje=True,
        )
        st.caption(
            "El «Costo de capital de la empresa %» aplica sobre la inversión en inventario. "
            "Si en Excel está como 0.12, el sistema lo convierte a 12%."
        )
        ui_theme.separador_parametros()
        _parametros_calculados_setbox(
            params, "gen_operativos", "Operativos (desde Excel parámetros)"
        )

    parametros.actualizar_calculados_si_necesario(params, df)
    st.session_state["inv_parametros"] = params

    if st.button("Recargar desde Excel", type="primary", use_container_width=True):
        bytes_up = st.session_state.get("inv_excel_bytes")
        _aplicar_parametros_y_recalcular_todo(
            file_bytes=bytes_up if bytes_up else None
        )
        st.rerun()

    st.caption(
        f"Fuente Excel: `{parametros.ARCHIVO_EXCEL_PARAMETROS}` · hoja `{parametros.HOJA_PARAMETROS}` · "
        f"JSON: `{parametros.DIR_ACTUALES}`"
    )
    st.caption(
        "Al recargar o al guardar el Excel, la app salta a **GMROI y EVAI** y recalcula "
        "también Scorecard con los nuevos parámetros."
    )


# Vista principal (Decisiones) y herramientas de soporte (una ventana a la vez).
VISTA_PRINCIPAL = "GMROI y EVAI"
VISTA_SKUS_COMPRAR = skus_a_comprar.VISTA_NOMBRE
VISTA_STOCK_SEGURIDAD = skus_a_comprar.HERRAMIENTA_STOCK_SEGURIDAD
VISTA_DEMANDA_TR = skus_a_comprar.HERRAMIENTA_DEMANDA_TR
VISTA_CANTIDAD_MINIMA = skus_a_comprar.HERRAMIENTA_CANTIDAD_MINIMA
VISTA_MESES_INVENTARIO = skus_a_comprar.HERRAMIENTA_MESES_INVENTARIO
VISTA_ASISTENTE_LRI = skus_a_comprar.HERRAMIENTA_ASISTENTE
DECISIONES_VISTA = [VISTA_PRINCIPAL, VISTA_SKUS_COMPRAR]
# Herramientas según la decisión activa (cambio radical de menú).
HERRAMIENTAS_GMROI = [
    "Base de datos",
    "Parámetros",
    "Scorecard",
    "Asignación de drivers",
    "Drivers (tentativo)",
]
HERRAMIENTAS_SKUS = list(skus_a_comprar.HERRAMIENTAS_MODO)
HERRAMIENTAS_VISTA = HERRAMIENTAS_GMROI  # compat / listado completo
_CLAVE_CONTEXTO_DECISION = "inv_contexto_decision"
_HERRAMIENTAS_SKUS_EXCLUSIVAS = (
    VISTA_STOCK_SEGURIDAD,
    VISTA_DEMANDA_TR,
    VISTA_CANTIDAD_MINIMA,
    VISTA_MESES_INVENTARIO,
    VISTA_ASISTENTE_LRI,
)
OPCIONES_VISTA = [
    *DECISIONES_VISTA,
    *HERRAMIENTAS_GMROI,
    VISTA_STOCK_SEGURIDAD,
    VISTA_DEMANDA_TR,
    VISTA_CANTIDAD_MINIMA,
    VISTA_MESES_INVENTARIO,
    VISTA_ASISTENTE_LRI,
]
_VISTAS_LEGACY = {
    "Parámetros generales": "Parámetros",
    "Drivers (DMD)": "Drivers (tentativo)",
    "Paso 4 — Scorecard (tablero financiero)": "Scorecard",
    "Artículos a comprar": VISTA_SKUS_COMPRAR,
}


def _vista_asistente_lri(df: pd.DataFrame, params: dict) -> None:
    """Herramienta: Asistente Inteligente de Inventarios LRI."""
    asistente_ui.render(df, params)


VISTAS: dict[str, Callable[[pd.DataFrame, dict], None]] = {
    "Parámetros": vista_parametros_generales,
    "Base de datos": vista_base_datos,
    "Drivers (tentativo)": vista_drivers,
    "Asignación de drivers": vista_asignacion_drivers,
    "Scorecard": vista_scorecard,
    VISTA_PRINCIPAL: vista_gmroi_evai,
    VISTA_SKUS_COMPRAR: skus_a_comprar.render,
    VISTA_STOCK_SEGURIDAD: skus_a_comprar.render_stock_seguridad,
    VISTA_DEMANDA_TR: skus_a_comprar.render_demanda_tiempo_entrega,
    VISTA_CANTIDAD_MINIMA: skus_a_comprar.render_cantidad_minima,
    VISTA_MESES_INVENTARIO: skus_a_comprar.render_meses_inventario,
    VISTA_ASISTENTE_LRI: _vista_asistente_lri,
}


def _contexto_decision_activo() -> str:
    """Decisión que manda el menú de herramientas (GMROI vs SKUs a comprar)."""
    ctx = st.session_state.get(_CLAVE_CONTEXTO_DECISION)
    if ctx in DECISIONES_VISTA:
        return str(ctx)
    vista = st.session_state.get("inv_vista", VISTA_PRINCIPAL)
    # Solo herramientas exclusivas de reposición (Base de datos es compartida).
    if vista == VISTA_SKUS_COMPRAR or vista in _HERRAMIENTAS_SKUS_EXCLUSIVAS:
        st.session_state[_CLAVE_CONTEXTO_DECISION] = VISTA_SKUS_COMPRAR
        return VISTA_SKUS_COMPRAR
    st.session_state[_CLAVE_CONTEXTO_DECISION] = VISTA_PRINCIPAL
    return VISTA_PRINCIPAL


def _herramientas_del_contexto() -> list[str]:
    if _contexto_decision_activo() == VISTA_SKUS_COMPRAR:
        return list(HERRAMIENTAS_SKUS)
    return list(HERRAMIENTAS_GMROI)


def _normalizar_inv_vista_sesion() -> None:
    """GMROI/EVAI por defecto; migrar nombres legacy; alinear con menú del contexto."""
    actual = st.session_state.get("inv_vista")
    if actual in _VISTAS_LEGACY:
        st.session_state["inv_vista"] = _VISTAS_LEGACY[actual]
        actual = st.session_state["inv_vista"]
    ctx = _contexto_decision_activo()
    permitidas = {ctx, *_herramientas_del_contexto()}
    if actual not in OPCIONES_VISTA or actual not in permitidas:
        # Si estaba en Scorecard/Parámetros y pasa a SKUs, volver a la decisión.
        st.session_state["inv_vista"] = ctx


def _render_navegacion_sidebar() -> None:
    """Decisiones + Herramientas contextuales (cambian con SKUs a comprar)."""
    _normalizar_inv_vista_sesion()
    vista = st.session_state["inv_vista"]
    ctx = _contexto_decision_activo()

    st.markdown("##### Decisiones")
    for nombre in DECISIONES_VISTA:
        activa_ctx = ctx == nombre
        help_txt = (
            "Vista principal: GMROI, EVAI, destrucción de valor y narración. "
            "Restaura el menú de herramientas clásico."
            if nombre == VISTA_PRINCIPAL
            else skus_a_comprar.VISTA_HELP
        )
        if st.button(
            nombre,
            key=f"inv_nav_dec_{nombre}",
            use_container_width=True,
            type="primary" if activa_ctx else "secondary",
            help=help_txt,
        ):
            st.session_state[_CLAVE_CONTEXTO_DECISION] = nombre
            st.session_state["inv_vista"] = nombre
            st.rerun()

    st.markdown("##### Herramientas")
    if ctx == VISTA_SKUS_COMPRAR:
        st.caption("Modo reposición · menú de SKUs a comprar")
    for nombre in _herramientas_del_contexto():
        activa = vista == nombre
        if nombre == VISTA_STOCK_SEGURIDAD:
            help_txt = (
                "Calcula «stock de seguridad» = pronóstico ajustado − pronóstico."
            )
        elif nombre == VISTA_DEMANDA_TR:
            help_txt = "Demanda en el TR = (pronóstico ÷ días trabajo) × tiempo entrega."
        elif nombre == VISTA_CANTIDAD_MINIMA:
            help_txt = (
                "Cantidad mínima = stock de seguridad + demanda en el TR."
            )
        elif nombre == VISTA_MESES_INVENTARIO:
            help_txt = (
                "Meses de inventario = inventario final bulto ÷ demanda promedio mensual en bultos."
            )
        else:
            help_txt = f"Abre la ventana «{nombre}»."
        if st.button(
            nombre,
            key=f"inv_nav_{ctx}_{nombre}",
            use_container_width=True,
            type="primary" if activa else "secondary",
            help=help_txt,
        ):
            st.session_state["inv_vista"] = nombre
            st.rerun()
        if nombre == "Drivers (tentativo)" and activa:
            st.caption(
                "Vista provisional; más adelante será una función oculta del módulo."
            )


def main() -> None:
    _inicializar_datos_en_sesion()
    _auto_refresco_si_excel_cambio()
    _vigilante_actualizacion_parametros()
    _inicializar_controles_gmroi()
    _aplicar_toggle_tabla_gmroi_pendiente()

    with st.sidebar:
        ui_theme.render_branding_sidebar()
        st.markdown(
            '<p class="lri-inv-sidebar-titulo">Inventory Pro</p>',
            unsafe_allow_html=True,
        )
        _sidebar_cargar_datos()

        df_sidebar = st.session_state.get("inv_df_datos")
        err_sidebar = st.session_state.get("inv_error_carga")
        if df_sidebar is not None:
            _render_control_voz_sidebar(df_sidebar)
        elif err_sidebar:
            st.warning(err_sidebar)

        st.divider()
        _render_navegacion_sidebar()

        st.divider()
        st.markdown("##### Ajustes de interfaz")
        st.session_state["inv_tabla_fontsize"] = st.slider(
            "Tamaño de letra tablas (px)",
            min_value=ui_theme.TABLA_FONT_SIZE_MIN,
            max_value=ui_theme.TABLA_FONT_SIZE_MAX,
            value=int(
                st.session_state.get(
                    "inv_tabla_fontsize",
                    ui_theme.TABLA_FONT_SIZE_DEFAULT,
                )
            ),
            step=1,
            key="inv_tabla_fontsize_ui",
            help="Aplica a tablas, parámetros y scorecard.",
        )
        st.session_state["inv_gmroi_font_ejes"] = st.slider(
            "Tamaño letras ejes X e Y (px)",
            min_value=8,
            max_value=24,
            value=int(st.session_state.get("inv_gmroi_font_ejes", 14)),
            step=1,
            key="inv_gmroi_font_ejes_ui",
            help="Etiquetas de los ejes en gráficos GMROI/EVAI.",
        )
        st.session_state["inv_gmroi_font_barras"] = st.slider(
            "Tamaño números en barras (px)",
            min_value=7,
            max_value=20,
            value=int(st.session_state.get("inv_gmroi_font_barras", 10)),
            step=1,
            key="inv_gmroi_font_barras_ui",
            help="Valores impresos sobre las barras de GMROI/EVAI.",
        )

    _inyectar_css_ui()
    ui_theme.cabecera_modulo_inventarios()

    if st.session_state.pop("inv_params_refresco_ok", False):
        st.success(
            "Parámetros actualizados → **GMROI, EVAI y Scorecard** recalculados automáticamente."
        )

    df = st.session_state.get("inv_df_datos")
    if df is None:
        st.error(
            st.session_state.get("inv_error_carga")
            or "Suba un Excel con la misma estructura de columnas que "
            f"`{data_loader.NOMBRE_ARCHIVO_DEFECTO}`."
        )
        if not data_loader.existe_archivo():
            st.info(
                f"Coloque `{data_loader.NOMBRE_ARCHIVO_DEFECTO}` en `data/sources/` "
                "o use el cargador del sidebar."
            )
        st.stop()

    inv_params = parametros.inicializar_parametros(df)
    seleccion = st.session_state.get("inv_vista", VISTA_PRINCIPAL)
    VISTAS[seleccion](df, inv_params)


if __name__ == "__main__":
    main()
