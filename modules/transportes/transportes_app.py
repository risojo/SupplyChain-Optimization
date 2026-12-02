"""LRI Transportes PRO — app Streamlit del módulo de transportes.

Sidebar al estilo Inventory Pro: una acción a la vez.
Acciones: Perfilado, Mapas (distrito / cantón / otros), Cluster (distrito o
cantón) y Rutas (distrito o cantón).

Ejecutar:
    streamlit run modules/transportes/transportes_app.py
"""
from __future__ import annotations

import os
import sys
import importlib
import math

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

_DIR_ACTUAL = os.path.dirname(os.path.abspath(__file__))
_RAIZ_PROYECTO = os.path.abspath(os.path.join(_DIR_ACTUAL, "..", ".."))
for _p in (_DIR_ACTUAL, _RAIZ_PROYECTO):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from core.auth import exigir_clave_web  # noqa: E402

import transportes_datos as datos  # noqa: E402
import transportes_osrm as vias  # noqa: E402

datos = importlib.reload(datos)
vias = importlib.reload(vias)

st.set_page_config(page_title="LRI Transportes PRO", page_icon="🚚", layout="wide")
exigir_clave_web(titulo="LRI Transportes PRO")

TITULO = "LRI Transportes PRO"

# Acciones del sidebar (mismo patrón que Decisiones en Inventory Pro).
ACCIONES: tuple[tuple[str, str, str], ...] = (
    (
        "base",
        "Base de datos",
        "Tabla completa de la hoja de clientes y rutas.",
    ),
    ("perfilado", "Perfilado", "Gráficos del perfil y mapa de los clientes de ese cruce."),
    (
        "mapas",
        "Mapas",
        "Se mantiene para el mapa de rutas.",
    ),
    (
        "cluster",
        "Cluster",
        "Agrupación de clientes cercanos, de 15 a 25 por segmento.",
    ),
    (
        "rutas",
        "Rutas",
        "Rutas existentes por distrito o cantón.",
    ),
)

CORTES: dict[str, tuple[str, ...]] = {
    "mapas": ("Distrito", "Cantón", "Otros"),
    "cluster": ("Distrito", "Cantón"),
    "rutas": ("Distrito", "Cantón"),
}

_PLOTLY_PAPER = "#051426"
_PLOTLY_TEXTO = "#FFFFFF"


def _cargar_tema() -> None:
    """Inyecta el tema azul. Solo apariencia."""
    ruta_css = os.path.join(_DIR_ACTUAL, "transportes_theme.css")
    try:
        with open(ruta_css, encoding="utf-8") as f:
            css = f.read()
    except OSError:
        return
    st.markdown(f"<style>\n{css}\n</style>", unsafe_allow_html=True)


def _logo_b64() -> str | None:
    import base64

    for ruta in (
        os.path.join(_RAIZ_PROYECTO, "assets", "LRI_logo.png"),
        os.path.join(_RAIZ_PROYECTO, "modules", "inventarios", "assets", "LRI_logo.png"),
    ):
        if os.path.isfile(ruta):
            with open(ruta, "rb") as f:
                return base64.b64encode(f.read()).decode("ascii")
    return None


def _render_marca_sidebar() -> None:
    logo = _logo_b64()
    if logo:
        st.markdown(
            '<div style="padding-top:8px;line-height:0;">'
            f'<img src="data:image/png;base64,{logo}" alt="LRI" '
            'style="height:96px;width:auto;max-width:100%;object-fit:contain;" />'
            "</div>",
            unsafe_allow_html=True,
        )
    st.markdown(
        '<p class="lri-tr-sidebar-titulo">LRI Transportes <span class="lri-app-pro">PRO</span></p>',
        unsafe_allow_html=True,
    )


def _cabecera(subtitulo: str) -> None:
    st.markdown(
        f"""<div class="lri-tr-titulo-main">
  <span class="lri-app-title">LRI Transportes <span class="lri-app-pro">PRO</span></span>
  <div class="lri-app-sub">{subtitulo}</div>
</div>""",
        unsafe_allow_html=True,
    )


def _inicializar_menu() -> None:
    st.session_state.setdefault("tr_accion", "perfilado")
    for accion, cortes in CORTES.items():
        st.session_state.setdefault(f"tr_corte_{accion}", cortes[0])
    st.session_state.setdefault("tr_otro", datos.COL_PROVINCIA)


def _render_menu() -> None:
    accion = st.session_state["tr_accion"]
    st.markdown("##### Acciones")
    for clave, etiqueta, ayuda in ACCIONES:
        if st.button(
            etiqueta,
            key=f"tr_nav_{clave}",
            width="stretch",
            type="primary" if accion == clave else "secondary",
            help=ayuda,
        ):
            st.session_state["tr_accion"] = clave
            st.rerun()

    cortes = CORTES.get(accion)
    if not cortes:
        return

    st.markdown("##### Corte")
    actual = st.session_state.get(f"tr_corte_{accion}", cortes[0])
    if actual not in cortes:
        actual = cortes[0]
        st.session_state[f"tr_corte_{accion}"] = actual
    for corte in cortes:
        if st.button(
            corte,
            key=f"tr_corte_{accion}_{corte}",
            width="stretch",
            type="primary" if actual == corte else "secondary",
            help=f"{etiqueta_accion(accion)} por {corte.lower()}.",
        ):
            st.session_state[f"tr_corte_{accion}"] = corte
            st.rerun()


def etiqueta_accion(clave: str) -> str:
    for c, etiqueta, _ayuda in ACCIONES:
        if c == clave:
            return etiqueta
    return clave


def _leer_datos() -> pd.DataFrame | None:
    archivo = st.session_state.get("tr_archivo_subido")
    if archivo is not None:
        try:
            df = datos.preparar(pd.read_excel(archivo, sheet_name=datos.HOJA_CLIENTES))
        except Exception as exc:
            st.session_state["tr_error_carga"] = (
                f"No se pudo leer la hoja «{datos.HOJA_CLIENTES}»: {exc}"
            )
            return None
        st.session_state["tr_error_carga"] = None
        return df

    if not datos.existe_archivo():
        st.session_state["tr_error_carga"] = (
            f"No está el archivo `{datos.NOMBRE_ARCHIVO}` en `modules/transportes/data/`."
        )
        return None
    try:
        df = datos.cargar_clientes()
    except Exception as exc:
        st.session_state["tr_error_carga"] = str(exc)
        return None
    st.session_state["tr_error_carga"] = None
    return df


def _sidebar_datos() -> None:
    with st.expander("Cargar datos", expanded=False):
        subido = st.file_uploader(
            "Excel de transportes",
            type=["xlsx"],
            key="tr_uploader",
            help=f"Debe incluir la hoja «{datos.HOJA_CLIENTES}».",
        )
        st.session_state["tr_archivo_subido"] = subido
        st.caption(f"Por defecto: `{datos.NOMBRE_ARCHIVO}`")


def _valores(df: pd.DataFrame, columna: str) -> list[str]:
    if columna not in df.columns:
        return []
    serie = df[columna].dropna().astype(str).str.strip()
    serie = serie[serie != ""]
    return sorted(serie.unique().tolist())


def _filtro_grupo(df: pd.DataFrame, columna: str, etiqueta: str) -> pd.DataFrame:
    opciones = ["Todos"] + _valores(df, columna)
    if len(opciones) == 1:
        st.warning(f"La base no trae la columna «{columna}».")
        return df.iloc[0:0]
    elegido = st.selectbox(etiqueta, opciones, key=f"tr_grupo_{columna}")
    if elegido == "Todos":
        return df
    return df[df[columna].astype(str).str.strip() == elegido]


def _columnas_clientes(df: pd.DataFrame) -> list[str]:
    return [
        c
        for c in (
            datos.COL_CLIENTE,
            datos.COL_NOMBRE,
            datos.COL_PROVINCIA,
            datos.COL_CANTON,
            datos.COL_DISTRITO,
            datos.COL_NOMBRE_RUTA,
            datos.COL_RUTA,
            datos.COL_KM,
        )
        if c in df.columns
    ]


def _distritos_del_clic(evento: object, puntos: pd.DataFrame) -> list[str]:
    """Distrito de cada punto pulsado en el mapa (customdata[0] = distrito)."""
    seleccion = getattr(evento, "selection", None)
    if seleccion is None:
        return []
    elegidos = seleccion.get("points") if hasattr(seleccion, "get") else None
    if not elegidos:
        return []
    vistos: list[str] = []
    for punto in elegidos:
        distrito = ""
        custom = punto.get("customdata") if isinstance(punto, dict) else None
        if isinstance(custom, (list, tuple)) and custom:
            distrito = str(custom[0]).strip()
        if not distrito and datos.COL_LATITUD in puntos.columns:
            lat = punto.get("lat") if isinstance(punto, dict) else None
            lon = punto.get("lon") if isinstance(punto, dict) else None
            if lat is not None and lon is not None:
                delta = (puntos[datos.COL_LATITUD] - float(lat)).abs() + (
                    puntos[datos.COL_LONGITUD] - float(lon)
                ).abs()
                distrito = str(puntos.loc[delta.idxmin(), datos.COL_DISTRITO]).strip()
        if distrito and distrito not in vistos:
            vistos.append(distrito)
    return vistos


def _render_clientes_distrito(df: pd.DataFrame, distritos: list[str]) -> None:
    """Lista, sobre fondo azul, los clientes del distrito pulsado en el mapa."""
    if datos.COL_DISTRITO not in df.columns:
        st.error("La base no trae la columna Distrito.")
        return
    if not distritos:
        with st.container(border=True):
            st.caption(
                "Haga clic en un cliente del mapa para ver los clientes de su distrito."
            )
        return
    columnas = _columnas_clientes(df)
    distrito_txt = df[datos.COL_DISTRITO].astype(str).str.strip()
    for distrito in distritos:
        grupo = df[distrito_txt == distrito]
        with st.container(border=True):
            st.markdown(f"##### Distrito {distrito}")
            st.caption(f"{len(grupo):,} clientes en la base de datos")
            if grupo.empty:
                st.info("Ese distrito no tiene clientes en la base.")
            else:
                st.dataframe(
                    grupo[columnas] if columnas else grupo,
                    width="stretch",
                    height=min(420, 56 + 32 * len(grupo)),
                )


def _formato_variable(variable: str) -> str:
    if variable in (datos.VARIABLE_CLIENTES, "Unidades vendidas"):
        return ",.0f"
    if variable == "% Distribución":
        return ".1%"
    return ",.1f"


def _rango_eje(valores: pd.Series) -> list[float]:
    """Eje Y con aire arriba y, si hay negativos (TVA), también debajo de cero."""
    nums = pd.to_numeric(valores, errors="coerce").dropna()
    if nums.empty:
        return [0, 1]
    ymax = float(nums.max())
    ymin = float(nums.min())
    arriba = ymax * 1.22 if ymax > 0 else 0.0
    abajo = ymin * 1.22 if ymin < 0 else 0.0
    if arriba == 0 and abajo == 0:
        return [0, 1]
    if abajo < 0 and arriba == 0:
        arriba = abs(abajo) * 0.08
    return [abajo, arriba]


def _texto_barra(valor: float, variable: str) -> str:
    if pd.isna(valor):
        return ""
    if variable == "% Distribución":
        return f"{valor:.1%}"
    if variable in (datos.VARIABLE_CLIENTES, "Unidades vendidas"):
        return f"{valor:,.0f}"
    return f"{valor:,.1f}"


# Celeste, rojo y blanco: se distinguen entre sí sobre el fondo oscuro.
_COLORES_VARIABLES = ("#00B7FF", "#E10600", "#FFFFFF")
_SIN_VARIABLE = "Ninguna"


def _estilo_valores_barras(
    n: int,
    n_var: int,
    textos: list[str],
    tamano: int,
) -> tuple[int, int, int]:
    """Ángulo y margen superior para el tamaño de número elegido.

    Quedan horizontales mientras caben. Si a ese tamaño se pegarían con el de
    al lado, giran -90° (vertical) para que cada dato se lea aparte.
    """
    mas_largo = max((len(str(texto)) for texto in textos), default=1)
    px_barra = 980 / max(n * max(n_var, 1), 1)
    ancho_texto = mas_largo * tamano * 0.62
    if ancho_texto <= px_barra * 0.9 and n * n_var <= 18:
        return tamano, 0, max(72, 24 + tamano)
    margen = max(120, 36 + int(mas_largo * tamano * 0.72))
    return tamano, -90, min(margen, 320)


def _grafico_barras_perfil(
    resumen: pd.DataFrame,
    nombre_x: str,
    variables: list[str],
    *,
    solo_tva_negativo: bool = False,
) -> None:
    """Barras de mayor a menor, ocupando el eje X, con la cantidad arriba de cada una."""
    if "tr_perfil_tamano_numeros" not in st.session_state:
        st.session_state["tr_perfil_tamano_numeros"] = 16
    if "tr_perfil_altura_eje" not in st.session_state:
        st.session_state["tr_perfil_altura_eje"] = 980
    elif (
        st.session_state.get("tr_perfil_altura_eje") == 720
        and not st.session_state.get("tr_perfil_altura_subida")
    ):
        st.session_state["tr_perfil_altura_eje"] = 980
        st.session_state["tr_perfil_altura_subida"] = True
    s1, s2 = st.columns(2)
    with s1:
        tamano = st.slider(
            "Tamaño de los números",
            min_value=8,
            max_value=32,
            step=1,
            key="tr_perfil_tamano_numeros",
            help="Tamaño de los números encima de cada barra.",
        )
    with s2:
        altura = st.slider(
            "Altura del eje Y",
            min_value=420,
            max_value=1600,
            step=20,
            key="tr_perfil_altura_eje",
            help="Estira el gráfico hacia arriba cuando las barras se ven muy angostas.",
        )
    resumen = resumen.sort_values(
        variables[0],
        ascending=solo_tva_negativo,
        kind="mergesort",
    )
    categorias = resumen[nombre_x].astype(str).tolist()
    n = len(resumen)
    n_var = len(variables)
    if n_var == 1:
        variable = variables[0]
        textos = [_texto_barra(v, variable) for v in resumen[variable]]
        fig = px.bar(resumen, x=nombre_x, y=variable, text=textos)
        color_barra = "#E10600" if solo_tva_negativo else _COLORES_VARIABLES[0]
        fig.update_traces(marker_color=color_barra, marker_line_width=0)
        fig.update_yaxes(
            title=variable,
            tickformat=_formato_variable(variable),
            range=_rango_eje(resumen[variable]),
        )
    else:
        largo = resumen.melt(
            id_vars=nombre_x,
            value_vars=variables,
            var_name="Variable",
            value_name="Valor",
        )
        textos = [
            _texto_barra(valor, variable)
            for valor, variable in zip(largo["Valor"], largo["Variable"])
        ]
        largo["Texto"] = textos
        fig = px.bar(
            largo,
            x=nombre_x,
            y="Valor",
            color="Variable",
            barmode="group",
            text="Texto",
            category_orders={nombre_x: categorias, "Variable": variables},
            color_discrete_sequence=list(_COLORES_VARIABLES[:n_var]),
        )
        fig.update_layout(
            barmode="group",
            bargroupgap=0.02,
            legend=dict(
                orientation="h",
                yanchor="bottom",
                y=1.08,
                font=dict(color="#FFFFFF", size=14),
            ),
        )
        fig.update_yaxes(
            title=" · ".join(variables),
            range=_rango_eje(largo["Valor"]),
        )

    size, angulo, margen_sup = _estilo_valores_barras(n, n_var, textos, int(tamano))
    fig.update_traces(
        textposition="outside",
        textangle=angulo,
        textfont=dict(color="#FFFFFF", size=size, family="Arial, sans-serif"),
        cliponaxis=False,
        constraintext="none",
    )
    fig.update_layout(
        paper_bgcolor=_PLOTLY_PAPER,
        plot_bgcolor=_PLOTLY_PAPER,
        font=dict(color=_PLOTLY_TEXTO, size=15),
        bargap=0.04 if n > 16 else 0.08,
        height=int(altura),
        dragmode="zoom",
        uniformtext=dict(minsize=size, mode="show"),
        margin=dict(l=64, r=72, t=margen_sup, b=130),
        modebar=dict(
            orientation="v",
            bgcolor="#041C38",
            color="#C5D8E8",
            activecolor="#008DFF",
        ),
    )
    fig.update_xaxes(
        title=nombre_x,
        type="category",
        categoryorder="array",
        categoryarray=categorias,
        tickangle=-60 if n > 8 else 0,
        tickfont=dict(color="#C5D8E8", size=14),
        title_font=dict(color="#C5D8E8", size=15),
        gridcolor="rgba(8, 118, 185, 0.22)",
        automargin=True,
    )
    fig.update_yaxes(
        tickfont=dict(color="#C5D8E8", size=14),
        title_font=dict(color="#C5D8E8", size=15),
        gridcolor="rgba(8, 118, 185, 0.22)",
    )
    _grafico_con_scroll(fig)
    st.caption(
        (
            f"{n} grupos con TVA negativo, del más negativo al menos. "
            if solo_tva_negativo
            else f"{n} grupos de {nombre_x} en una sola vista, de mayor a menor. "
        )
        + "Un TVA negativo baja de cero. "
        "La barra de la derecha sube y baja el gráfico sin mover las barras. "
        "Los íconos marcan una zona y vuelven al tamaño original."
    )


def _grafico_con_scroll(fig: go.Figure) -> None:
    """El gráfico tiene su propia barra vertical. La rueda no lo descuadra."""
    alto = 680
    html = fig.to_html(
        full_html=False,
        include_plotlyjs="cdn",
        config={
            "displayModeBar": True,
            "displaylogo": False,
            "scrollZoom": False,
            "modeBarButtonsToRemove": ["lasso2d", "select2d"],
        },
    )
    marco = f"""
    <style>
      .lri-scroll-grafico {{
        height: {alto}px;
        overflow-y: scroll;
        overflow-x: hidden;
        background: #051426;
        border: 1px solid #065A94;
        border-radius: 8px;
      }}
      .lri-scroll-grafico::-webkit-scrollbar {{ width: 16px; }}
      .lri-scroll-grafico::-webkit-scrollbar-track {{ background: #041C38; }}
      .lri-scroll-grafico::-webkit-scrollbar-thumb {{
        background: #008DFF;
        border-radius: 8px;
        border: 3px solid #041C38;
      }}
    </style>
    <div class="lri-scroll-grafico">{html}</div>
    """
    st.components.v1.html(marco, height=alto + 8, scrolling=False)


def _elegir_nombre(
    df: pd.DataFrame,
    etiqueta: str,
    filtros: dict[str, str],
    clave: str,
    rotulo: str,
    vacio: str = "Todos",
) -> str:
    """Lista todos los nombres del nivel. ``vacio`` es la opción de verlos todos."""
    opciones = [vacio] + datos.valores_atributo(df, etiqueta, filtros or None)
    if st.session_state.get(clave) not in opciones:
        st.session_state[clave] = vacio
    elegido = st.selectbox(rotulo, opciones, key=clave)
    return "" if elegido == vacio else elegido


def _atributos_de_hoja(hoja: str, acotar: dict[str, str], nivel: str) -> list[str]:
    """El gráfico muestra el peldaño actual. Si el padre ya está elegido, la barra lleva solo ese nombre."""
    if hoja == "Provincia":
        return ["Provincia"]
    if hoja == "Nombre del cliente":
        return ["Nombre del cliente", "Código de cliente"]
    if hoja == "Cantón":
        return ["Cantón"] if "Provincia" in acotar else ["Provincia", "Cantón"]
    if hoja == "Distrito":
        return ["Distrito"] if "Cantón" in acotar else ["Cantón", "Distrito"]
    if "Cantón" in acotar or nivel == "Distrito":
        return ["Distrito"]
    if "Provincia" in acotar or nivel == "Cantón":
        return ["Cantón", "Distrito"]
    return ["Provincia", "Cantón", "Distrito"]


def _relato_cascada(hoja: str, acotar: dict[str, str], variable: str = "") -> str:
    titulo = {"Provincia": "Provincias", "Cantón": "Cantones", "Distrito": "Distritos"}.get(
        hoja, "Clientes"
    )
    if hoja == "Distrito" and not acotar and variable in ("", datos.VARIABLE_CLIENTES):
        return "Número de clientes por distrito: cada barra es un distrito"
    if hoja == "Nombre del cliente" and not acotar:
        return "Clientes del distrito elegido"
    if not acotar:
        return f"{titulo} de todo el perfil"
    return f"{titulo} de " + " · ".join(acotar.values())


def _elegir_opcional(clave: str, opciones: list[str], vacio: str) -> None:
    if st.session_state.get(clave) not in opciones:
        st.session_state[clave] = vacio


def _render_perfilado(df: pd.DataFrame) -> None:
    _cabecera("Perfilado")
    opciones_x = datos.etiquetas_atributos(df)
    opciones_y = datos.etiquetas_variables(df)
    if not opciones_x or not opciones_y:
        st.error("La base no trae atributos o variables para el perfilado.")
        return

    if st.session_state.get("tr_perfil_y") not in opciones_y:
        st.session_state["tr_perfil_y"] = datos.VARIABLE_CLIENTES
    if st.session_state.get("tr_perfil_op") not in datos.OPS_CALCULO:
        st.session_state["tr_perfil_op"] = "Suma"
    _elegir_opcional("tr_perfil_y2", [_SIN_VARIABLE, *opciones_y], _SIN_VARIABLE)
    _elegir_opcional("tr_perfil_y3", [_SIN_VARIABLE, *opciones_y], _SIN_VARIABLE)

    niveles = [n for n in ("Provincia", "Cantón", "Distrito") if n in opciones_x]
    if not niveles:
        st.error("La base no trae provincia, cantón o distrito.")
        return
    if "Distrito" in niveles and not st.session_state.get("tr_perfil_inicio_clientes_distrito"):
        st.session_state["tr_perfil_nivel"] = "Distrito"
        st.session_state["tr_perfil_ver"] = "Distrito"
        st.session_state["tr_perfil_y"] = datos.VARIABLE_CLIENTES
        st.session_state["tr_perfil_y2"] = _SIN_VARIABLE
        st.session_state["tr_perfil_y3"] = _SIN_VARIABLE
        st.session_state["tr_perfil_provincia"] = "Todos"
        st.session_state["tr_perfil_nom_canton"] = "Todos"
        st.session_state["tr_perfil_nom_distrito"] = "Todos"
        st.session_state["tr_perfil_inicio_clientes_distrito"] = True
    if st.session_state.get("tr_perfil_nivel") not in niveles:
        st.session_state["tr_perfil_nivel"] = "Distrito" if "Distrito" in niveles else niveles[0]

    with st.container(border=True):
        c1, c2, c3 = st.columns(3)
        with c1:
            nivel = st.selectbox("Empezar por", niveles, key="tr_perfil_nivel")
        with c2:
            provincia = _elegir_nombre(
                df,
                "Provincia",
                {},
                "tr_perfil_provincia",
                "Nombre de la provincia",
                "Todos",
            )
        if st.session_state.get("tr_perfil_ver") not in ("Todos", "Cantón", "Distrito"):
            st.session_state["tr_perfil_ver"] = "Distrito"
        with c3:
            ver = st.selectbox(
                "Mostrar",
                ["Distrito", "Cantón", "Todos"],
                key="tr_perfil_ver",
                help=(
                    "Distrito: una barra por distrito y, con la variable Clientes, "
                    "cuántos clientes tiene. Cantón agrupa por cantón. "
                    "Todos sigue el nivel de «Empezar por»."
                ),
            )

        acotar: dict[str, str] = {}
        if provincia:
            acotar["Provincia"] = provincia
        d1, d2, d3 = st.columns(3)
        with d1:
            canton = _elegir_nombre(
                df,
                "Cantón",
                acotar,
                "tr_perfil_nom_canton",
                "Nombre del cantón",
                "Todos",
            )
        if canton:
            acotar["Cantón"] = canton
        with d2:
            distrito = _elegir_nombre(
                df,
                "Distrito",
                acotar,
                "tr_perfil_nom_distrito",
                "Nombre del distrito",
                "Todos",
            )
        if distrito:
            acotar["Distrito"] = distrito
        with d3:
            st.caption(
                "Distrito no es una variable: es el grupo de la barra. "
                "Clientes cuenta cuántos hay en cada distrito. "
                "Todos incluye todos los nombres; un nombre solo recorta a ese lugar."
            )

        if distrito:
            hoja = "Nombre del cliente"
        elif ver == "Distrito" or (ver == "Todos" and nivel == "Distrito") or canton:
            hoja = "Distrito"
        elif ver == "Cantón" or nivel == "Cantón" or provincia:
            hoja = "Cantón"
        else:
            hoja = "Provincia"
        atributos = _atributos_de_hoja(hoja, acotar, nivel)
        atributos_mapa = ["Distrito"] if hoja == "Nombre del cliente" else atributos
        st.caption(
            _relato_cascada(hoja, acotar, st.session_state.get("tr_perfil_y", ""))
        )

        v1, v2, v3, v4 = st.columns(4)
        with v1:
            variable = st.selectbox("Variable 1", opciones_y, key="tr_perfil_y")
        if st.session_state.get("tr_perfil_y2") == variable:
            st.session_state["tr_perfil_y2"] = _SIN_VARIABLE
        with v2:
            variable_2 = st.selectbox(
                "Variable 2",
                [_SIN_VARIABLE, *[v for v in opciones_y if v != variable]],
                key="tr_perfil_y2",
            )
        if st.session_state.get("tr_perfil_y3") in (variable, st.session_state.get("tr_perfil_y2")):
            st.session_state["tr_perfil_y3"] = _SIN_VARIABLE
        with v3:
            ya = {variable, variable_2}
            variable_3 = st.selectbox(
                "Variable 3",
                [_SIN_VARIABLE, *[v for v in opciones_y if v not in ya]],
                key="tr_perfil_y3",
            )
        variables = [
            v
            for v in (variable, variable_2, variable_3)
            if v not in (_SIN_VARIABLE, None)
        ]
        with v4:
            if any(v != datos.VARIABLE_CLIENTES for v in variables):
                operacion = st.radio(
                    "Cálculo",
                    datos.OPS_CALCULO,
                    horizontal=True,
                    key="tr_perfil_op",
                    help="Clientes siempre cuenta códigos. El cálculo aplica a las demás variables.",
                )
            else:
                operacion = "Suma"
                st.caption("Clientes cuenta códigos.")

        solo_tva = st.checkbox(
            "Graficar TVA negativos",
            key="tr_perfil_tva_neg",
            help="Deja solo los grupos cuyo TVA es menor que cero y los dibuja hacia abajo.",
        )
        variables_grafico = ["TVA"] if solo_tva else variables
        nombre_x = " · ".join(atributos)
        resumen = datos.agregar_perfil(
            df,
            atributos,
            variables_grafico,
            operacion,
            acotar=acotar,
        )
        grupos_negativos: set[str] | None = None
        if solo_tva and not resumen.empty and "TVA" in resumen.columns:
            resumen = resumen.loc[pd.to_numeric(resumen["TVA"], errors="coerce") < 0]
            grupos_negativos = set(resumen[nombre_x].astype(str))
        if resumen.empty:
            st.info(
                "Ningún grupo de este perfil tiene TVA negativo."
                if solo_tva
                else "No hay datos para ese cruce."
            )
        else:
            _grafico_barras_perfil(
                resumen,
                nombre_x,
                variables_grafico,
                solo_tva_negativo=solo_tva,
            )

    _mapa_perfil(df, atributos_mapa, acotar, grupos_negativos, atributos)


_COLORES_ZONA = (
    "#008DFF",
    "#22c55e",
    "#f59e0b",
    "#ef4444",
    "#a855f7",
    "#00B7FF",
    "#84cc16",
    "#fb7185",
    "#14b8a6",
    "#eab308",
    "#6366f1",
    "#f97316",
    "#2dd4bf",
    "#e879f9",
    "#38bdf8",
    "#779d40",
)

# Tonalidades separadas a propósito: negro con rojo, morado, azul oscuro, celeste.
# No van juntos un rojo y un rosado.
_COLORES_PUNTOS = (
    "#111111",
    "#E10600",
    "#5B21B6",
    "#0B3A82",
    "#38BDF8",
    "#F5C400",
    "#0E7C3A",
    "#FF6A00",
    "#7C2D12",
    "#064E3B",
    "#BE185D",
    "#1D4ED8",
)

# Un color distinto por clúster marcado: negro, rojo, verde, azul oscuro, y siguen
# tonalidades que no se parecen entre sí.
_COLORES_CLUSTER = (
    "#111111",
    "#E10600",
    "#0E7C3A",
    "#0B3A82",
    "#5B21B6",
    "#FF6A00",
    "#F5C400",
    "#38BDF8",
    "#7C2D12",
    "#BE185D",
    "#064E3B",
    "#1D4ED8",
)


def _rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _colores_separados(puntos: pd.DataFrame, zonas: list[str]) -> dict[str, str]:
    """Asigna un color lejano al de las zonas vecinas en el mapa."""
    centro: dict[str, tuple[float, float]] = {}
    for zona in zonas:
        grupo = puntos[puntos["Zona"].astype(str) == zona]
        centro[zona] = (
            float(grupo[datos.COL_LATITUD].mean()),
            float(grupo[datos.COL_LONGITUD].mean()),
        )
    orden = sorted(zonas, key=lambda zona: (round(centro[zona][0], 2), centro[zona][1]))
    asignado: dict[str, str] = {}
    for zona in orden:
        lat, lon = centro[zona]
        vecinos = sorted(
            asignado,
            key=lambda otra: (centro[otra][0] - lat) ** 2 + (centro[otra][1] - lon) ** 2,
        )[:4]
        usados = [_rgb(asignado[otra]) for otra in vecinos]
        libres = [color for color in _COLORES_PUNTOS if color not in asignado.values()]
        candidatos = libres or list(_COLORES_PUNTOS)

        def lejos(color: str) -> float:
            if not usados:
                return 0.0
            r, g, b = _rgb(color)
            return min((r - ur) ** 2 + (g - ug) ** 2 + (b - ub) ** 2 for ur, ug, ub in usados)

        asignado[zona] = max(candidatos, key=lejos)
    return asignado


def _rgba(hex_color: str, alpha: float) -> str:
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return f"rgba({r},{g},{b},{alpha})"


def _circulo(lat: float, lon: float, radio: float = 0.008, pasos: int = 18) -> list[tuple[float, float]]:
    coseno = max(0.25, math.cos(math.radians(lat)))
    anillo = []
    for i in range(pasos + 1):
        angulo = 2 * math.pi * i / pasos
        anillo.append((lat + radio * math.sin(angulo), lon + (radio * math.cos(angulo) / coseno)))
    return anillo


def _casco_convexo(puntos: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Anillo cerrado. Un punto o dos se dibujan como un borde alrededor."""
    unicos = sorted({(round(lat, 5), round(lon, 5)) for lat, lon in puntos})
    if not unicos:
        return []
    if len(unicos) == 1:
        return _circulo(unicos[0][0], unicos[0][1])
    if len(unicos) == 2:
        muestras = _circulo(unicos[0][0], unicos[0][1], 0.004) + _circulo(
            unicos[1][0], unicos[1][1], 0.004
        )
        unicos = sorted({(round(lat, 5), round(lon, 5)) for lat, lon in muestras})

    def cruz(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    inferior: list[tuple[float, float]] = []
    for p in unicos:
        while len(inferior) >= 2 and cruz(inferior[-2], inferior[-1], p) <= 0:
            inferior.pop()
        inferior.append(p)
    superior: list[tuple[float, float]] = []
    for p in reversed(unicos):
        while len(superior) >= 2 and cruz(superior[-2], superior[-1], p) <= 0:
            superior.pop()
        superior.append(p)
    anillo = inferior[:-1] + superior[:-1]
    if anillo[0] != anillo[-1]:
        anillo.append(anillo[0])
    return _engrosar(anillo)


def _engrosar(anillo: list[tuple[float, float]], minimo: float = 0.004) -> list[tuple[float, float]]:
    """Separa un poco el borde del centro para que un distrito estrecho se vea."""
    cuerpo = anillo[:-1] if anillo and anillo[0] == anillo[-1] else anillo
    if len(cuerpo) < 3:
        return anillo
    lat_c = sum(p[0] for p in cuerpo) / len(cuerpo)
    lon_c = sum(p[1] for p in cuerpo) / len(cuerpo)
    nuevo: list[tuple[float, float]] = []
    for lat, lon in cuerpo:
        dlat, dlon = lat - lat_c, lon - lon_c
        dist = math.hypot(dlat, dlon) or 1e-9
        extra = max(dist * 0.08, minimo)
        nuevo.append((lat_c + dlat / dist * (dist + extra), lon_c + dlon / dist * (dist + extra)))
    nuevo.append(nuevo[0])
    return nuevo


def _marca_centro(fig: go.Figure) -> None:
    """Triángulo rojo, más grande, con borde negro: de aquí salen las rutas."""
    base = dict(
        lat=[datos.LAT_CENTRO],
        lon=[datos.LON_CENTRO],
        mode="markers",
        text=[datos.NOMBRE_CENTRO],
        hovertemplate=datos.NOMBRE_CENTRO + "<br>De aquí salen las rutas<extra></extra>",
    )
    fig.add_trace(
        go.Scattermap(
            **base,
            marker=dict(size=28, color="#111111", symbol="triangle", allowoverlap=True),
            name=datos.NOMBRE_CENTRO,
            showlegend=False,
        )
    )
    fig.add_trace(
        go.Scattermap(
            **base,
            marker=dict(size=20, color="#E10600", symbol="triangle", allowoverlap=True),
            name=datos.NOMBRE_CENTRO,
        )
    )


def _mapa_perfil(
    df: pd.DataFrame,
    atributos: list[str],
    acotar: str | dict[str, str] | None,
    grupos: set[str] | None = None,
    atributos_grupo: list[str] | None = None,
) -> None:
    """Mapa de los clientes del cruce, con un borde de color por zona."""
    st.markdown("##### Mapa del perfil")
    if datos.COL_LATITUD not in df.columns or datos.COL_LONGITUD not in df.columns:
        st.error("La base no trae Latitud y Longitud.")
        return
    vista = datos.recorte_perfil(df, atributos, acotar)
    if grupos is not None and atributos_grupo:
        claves = datos.claves_grupo(vista, atributos_grupo)
        vista = vista.loc[claves.astype(str).isin(grupos)]
    puntos = vista.dropna(subset=[datos.COL_LATITUD, datos.COL_LONGITUD])
    if puntos.empty or "Zona" not in puntos.columns:
        st.info("No hay clientes con coordenada para este perfil.")
        return

    zonas = sorted(puntos["Zona"].astype(str).unique().tolist())
    modo = st.radio(
        "Ver el mapa",
        ["Zonas de color", "Puntos de color"],
        horizontal=True,
        key="tr_mapa_estilo",
        help="Zonas de color es el mapa actual. Puntos de color deja solo el punto, con tonalidades bien separadas.",
    )
    fig = go.Figure()
    if modo == "Puntos de color":
        color_de = _colores_separados(puntos, zonas)
        for zona in zonas:
            grupo = puntos[puntos["Zona"].astype(str) == zona]
            color = color_de[zona]
            fig.add_trace(
                go.Scattermap(
                    lat=grupo[datos.COL_LATITUD],
                    lon=grupo[datos.COL_LONGITUD],
                    mode="markers",
                    marker=dict(size=12, color=color),
                    name=zona,
                    text=grupo[datos.COL_NOMBRE] if datos.COL_NOMBRE in grupo.columns else zona,
                    hovertemplate="%{text}<br>" + zona + "<extra></extra>",
                )
            )
    else:
        color_de = {zona: _COLORES_ZONA[i % len(_COLORES_ZONA)] for i, zona in enumerate(zonas)}
        for zona in zonas:
            grupo = puntos[puntos["Zona"].astype(str) == zona]
            anillo = _casco_convexo(
                list(zip(grupo[datos.COL_LATITUD], grupo[datos.COL_LONGITUD], strict=False))
            )
            if len(anillo) < 3:
                continue
            color = color_de[zona]
            fig.add_trace(
                go.Scattermap(
                    lat=[p[0] for p in anillo],
                    lon=[p[1] for p in anillo],
                    mode="lines",
                    fill="toself",
                    fillcolor=_rgba(color, 0.28),
                    line=dict(color=color, width=2),
                    name=zona,
                    hoverinfo="name",
                    legendgroup=zona,
                )
            )
            fig.add_trace(
                go.Scattermap(
                    lat=grupo[datos.COL_LATITUD],
                    lon=grupo[datos.COL_LONGITUD],
                    mode="markers",
                    marker=dict(size=8, color=color),
                    name=zona,
                    text=grupo[datos.COL_NOMBRE] if datos.COL_NOMBRE in grupo.columns else zona,
                    hovertemplate="%{text}<br>" + zona + "<extra></extra>",
                    legendgroup=zona,
                    showlegend=False,
                )
            )

    span = max(
        float(puntos[datos.COL_LATITUD].max() - puntos[datos.COL_LATITUD].min()),
        float(puntos[datos.COL_LONGITUD].max() - puntos[datos.COL_LONGITUD].min()),
    )
    zoom = 8 if span > 0.8 else 10 if span > 0.25 else 13 if len(zonas) == 1 else 12
    fig.update_layout(
        map_style="open-street-map",
        map_center=dict(
            lat=float(puntos[datos.COL_LATITUD].mean()),
            lon=float(puntos[datos.COL_LONGITUD].mean()),
        ),
        map_zoom=zoom,
        height=560,
        margin=dict(l=0, r=0, t=0, b=0),
        paper_bgcolor=_PLOTLY_PAPER,
        legend=dict(
            font=dict(color="#FFFFFF"),
            bgcolor="rgba(4,14,26,0.82)",
        ),
        showlegend=len(zonas) <= 14 or modo == "Puntos de color",
    )
    _marca_centro(fig)
    st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})
    if modo == "Puntos de color":
        st.caption(
            f"{len(puntos):,} clientes · {len(zonas)} zonas. "
            "Solo puntos. Las zonas vecinas llevan tonalidades bien separadas."
        )
    else:
        st.caption(
            f"{len(puntos):,} clientes · {len(zonas)} zonas. "
            "El borde de color agrupa los clientes de cada distrito, cantón o provincia del perfil."
        )


def _render_base(df: pd.DataFrame) -> None:
    _cabecera("Base de datos")
    st.caption(
        f"Hoja «{datos.HOJA_CLIENTES}» · {len(df):,} filas · {len(df.columns)} columnas."
    )
    with st.container(border=True):
        st.dataframe(df, width="stretch", height=640, hide_index=True)


def _render_mapas(df: pd.DataFrame, corte: str) -> None:
    otro = st.session_state.get("tr_otro", datos.COL_PROVINCIA)
    if corte == "Otros":
        if st.session_state.get("tr_otro_radio") not in datos.CORTES_OTROS:
            st.session_state["tr_otro_radio"] = (
                otro if otro in datos.CORTES_OTROS else datos.COL_PROVINCIA
            )
        otro = st.radio(
            "Otro corte",
            datos.CORTES_OTROS,
            horizontal=True,
            key="tr_otro_radio",
        )
        st.session_state["tr_otro"] = otro
    columna = datos.columna_corte("mapas", corte, otro)
    titulo = "Mapas por otros" if corte == "Otros" else f"Mapas por {corte.lower()}"
    _cabecera(titulo)

    if datos.COL_LATITUD not in df.columns or datos.COL_LONGITUD not in df.columns:
        st.error("La base no trae Latitud y Longitud.")
        return

    with st.container(border=True):
        vista = _filtro_grupo(df, columna, corte if corte != "Otros" else columna)
        puntos = vista.dropna(subset=[datos.COL_LATITUD, datos.COL_LONGITUD]).reset_index(
            drop=True
        )
        st.caption(f"{len(puntos):,} clientes con coordenada · corte «{columna}».")
    if puntos.empty:
        st.info("No hay puntos para ese corte.")
        return

    centro_lat = float(puntos[datos.COL_LATITUD].mean())
    centro_lon = float(puntos[datos.COL_LONGITUD].mean())
    color = datos.COL_PROVINCIA if datos.COL_PROVINCIA in puntos.columns else None
    hover = [c for c in (datos.COL_NOMBRE_RUTA, columna) if c in puntos.columns and c != datos.COL_DISTRITO]
    fig = px.scatter_map(
        puntos,
        lat=datos.COL_LATITUD,
        lon=datos.COL_LONGITUD,
        hover_name=datos.COL_NOMBRE if datos.COL_NOMBRE in puntos.columns else None,
        hover_data=hover or None,
        custom_data=[datos.COL_DISTRITO] if datos.COL_DISTRITO in puntos.columns else None,
        color=color,
        center={"lat": centro_lat, "lon": centro_lon},
        zoom=10,
        height=520,
    )
    fig.update_traces(marker=dict(size=10))
    fig.update_layout(
        map_style="open-street-map",
        margin=dict(l=0, r=0, t=0, b=0),
        paper_bgcolor=_PLOTLY_PAPER,
        font=dict(color=_PLOTLY_TEXTO),
        legend=dict(font=dict(color=_PLOTLY_TEXTO)),
        clickmode="event+select",
    )
    _marca_centro(fig)
    evento = st.plotly_chart(
        fig,
        width="stretch",
        key=f"tr_mapa_{corte}",
        on_select="rerun",
        selection_mode="points",
    )
    _render_clientes_distrito(df, _distritos_del_clic(evento, puntos))


def _color_visible(hex_color: str) -> str:
    """Un blanco casi puro desaparece sobre el mapa; se cambia por negro."""
    rojo, verde, azul = _rgb(hex_color)
    if 0.299 * rojo + 0.587 * verde + 0.114 * azul > 210:
        return "#111111"
    return hex_color


def _linea_punteada(
    origen: tuple[float, float],
    destino: tuple[float, float],
    tramos: int = 28,
) -> tuple[list[float | None], list[float | None]]:
    """Segmentos negros separados: Scattermap no tiene línea punteada."""
    lats: list[float | None] = []
    lons: list[float | None] = []
    for i in range(tramos):
        if i % 2:
            continue
        t0 = i / tramos
        t1 = min(1.0, (i + 0.42) / tramos)
        lats.extend(
            [
                origen[0] + (destino[0] - origen[0]) * t0,
                origen[0] + (destino[0] - origen[0]) * t1,
                None,
            ]
        )
        lons.extend(
            [
                origen[1] + (destino[1] - origen[1]) * t0,
                origen[1] + (destino[1] - origen[1]) * t1,
                None,
            ]
        )
    return lats, lons


def _flechas_ruta(
    coords: list[tuple[float, float]],
    inicio: int | None = None,
) -> tuple[list[float | None], list[float | None]]:
    """Flecha negra de cada cliente al siguiente más cercano, hasta unirlos a todos."""
    orden = datos.orden_por_cercania(
        [p[0] for p in coords],
        [p[1] for p in coords],
        inicio=inicio,
    )
    lats: list[float | None] = []
    lons: list[float | None] = []
    for inicio, fin in zip(orden, orden[1:], strict=False):
        a, b = coords[inicio], coords[fin]
        lats.extend([a[0], b[0], None])
        lons.extend([a[1], b[1], None])
        dlat = (b[0] - a[0]) * 111.0
        coseno = max(0.2, math.cos(math.radians((a[0] + b[0]) / 2)))
        dlon = (b[1] - a[1]) * 111.0 * coseno
        dist = math.hypot(dlat, dlon) or 1e-6
        norte, este = dlat / dist, dlon / dist
        largo = min(0.28, dist * 0.32)
        ala = largo * 0.45
        base_lat = b[0] - (norte * largo) / 111.0
        base_lon = b[1] - (este * largo) / (111.0 * coseno)
        lats.extend(
            [
                base_lat + (este * ala) / 111.0,
                b[0],
                None,
                base_lat - (este * ala) / 111.0,
                b[0],
                None,
            ]
        )
        lons.extend(
            [
                base_lon - (norte * ala) / (111.0 * coseno),
                b[1],
                None,
                base_lon + (norte * ala) / (111.0 * coseno),
                b[1],
                None,
            ]
        )
    return lats, lons


def _km_mapa(a: tuple[float, float], b: tuple[float, float]) -> float:
    dlat = (a[0] - b[0]) * 111.0
    coseno = math.cos(math.radians((a[0] + b[0]) / 2.0))
    dlon = (a[1] - b[1]) * 111.0 * max(0.2, coseno)
    return math.hypot(dlat, dlon)


def _puntear_camino(
    camino: list[tuple[float, float]],
    paso_km: float = 0.16,
) -> tuple[list[float | None], list[float | None]]:
    """Parte un trazo de calles en trazos cortos para verse punteado."""
    if len(camino) < 2:
        return [], []
    muestras = [camino[0]]
    acumulado = 0.0
    for origen, destino in zip(camino, camino[1:], strict=False):
        restante = _km_mapa(origen, destino)
        cursor = origen
        while restante > 1e-6:
            if acumulado + restante < paso_km:
                acumulado += restante
                break
            falta = paso_km - acumulado
            t = falta / restante
            cursor = (
                cursor[0] + (destino[0] - cursor[0]) * t,
                cursor[1] + (destino[1] - cursor[1]) * t,
            )
            muestras.append(cursor)
            restante = _km_mapa(cursor, destino)
            acumulado = 0.0
    if muestras[-1] != camino[-1]:
        muestras.append(camino[-1])
    lats: list[float | None] = []
    lons: list[float | None] = []
    for i in range(0, len(muestras) - 1, 2):
        a = muestras[i]
        b = muestras[i + 1]
        lats.extend([a[0], b[0], None])
        lons.extend([a[1], b[1], None])
    return lats, lons


def _centro_cluster(grupo: pd.DataFrame) -> dict[str, object]:
    """El mismo centro del que ya sale la secuencia en el mapa."""
    despachos: list[str] = []
    if datos.COL_DESPACHO in grupo.columns:
        despachos = sorted(
            {
                str(v).strip()
                for v in grupo[datos.COL_DESPACHO]
                if str(v).strip() and str(v).strip().lower() != "nan"
            }
        )
    return {
        "id": datos.NOMBRE_CENTRO,
        "despachos": despachos,
        "lat": datos.LAT_CENTRO,
        "lon": datos.LON_CENTRO,
    }


def _filas_visita(grupo: pd.DataFrame) -> list[dict[str, object]]:
    """Secuencia actual del segmento: el más cercano al centro medido y luego el vecino."""
    origen = (datos.LAT_CENTRO, datos.LON_CENTRO)
    lat = grupo[datos.COL_LATITUD].astype(float).tolist()
    lon = grupo[datos.COL_LONGITUD].astype(float).tolist()
    if not lat:
        return []
    nombres = (
        grupo[datos.COL_NOMBRE].astype(str).tolist()
        if datos.COL_NOMBRE in grupo.columns
        else [""] * len(lat)
    )
    codigos = (
        grupo[datos.COL_CLIENTE].astype(str).tolist()
        if datos.COL_CLIENTE in grupo.columns
        else [""] * len(lat)
    )
    primero = datos.indice_mas_cercano(lat, lon, origen)
    orden = datos.orden_por_cercania(lat, lon, inicio=primero)
    return [
        {
            "Orden": n,
            "Código": codigos[i],
            "Cliente": nombres[i],
            "Latitud": lat[i],
            "Longitud": lon[i],
            "_i": i,
        }
        for n, i in enumerate(orden, start=1)
    ]


def _tabla_instrucciones(
    pasos: list[dict],
    visita: list[dict],
    centro: str = datos.NOMBRE_CENTRO,
) -> pd.DataFrame:
    """Une cada maniobra de OSRM con el cliente de esa parada."""
    destinos = {
        int(fila["Orden"]): f"{fila['Código']} · {fila['Cliente']}".strip(" ·")
        for fila in visita
    }
    filas = []
    for paso in pasos:
        indice = int(paso.get("destino_indice") or 0)
        if indice <= 0:
            destino = centro
        else:
            destino = destinos.get(indice, "")
        filas.append(
            {
                "Parada": paso.get("parada"),
                "Destino": destino,
                "Carretera o vía": paso.get("carretera") or "Vía sin nombre registrado",
                "Instrucción": paso.get("instruccion") or "",
                "Distancia km": round(float(paso.get("km") or 0), 2),
                "Minutos": round(float(paso.get("minutos") or 0), 1),
            }
        )
    return pd.DataFrame(filas)


def _clave_osrm(corte: str, objetivo: int, zona: str, puntos: list[tuple[float, float]]) -> str:
    coords = ";".join(f"{lat:.6f},{lon:.6f}" for lat, lon in puntos)
    return f"{corte}|{objetivo}|{datos.NOMBRE_CENTRO}|{zona}|v5|{coords}"


def _desplazar_camino(
    camino: list[tuple[float, float]],
    metros: float,
) -> list[tuple[float, float]]:
    """Separa unos metros las rutas que comparten calle, solo para poder verlas."""
    if len(camino) < 1 or abs(metros) < 1:
        return list(camino)
    coseno = math.cos(math.radians(camino[0][0]))
    dlon = metros / (111_320.0 * max(0.2, coseno))
    return [(punto[0], punto[1] + dlon) for punto in camino]


def _flechas_camino(
    camino: list[tuple[float, float]],
    cada_km: float = 2.8,
) -> tuple[list[float | None], list[float | None]]:
    """Flechas chicas sobre el trazo de la carretera, sin cambiar el recorrido."""
    lats: list[float | None] = []
    lons: list[float | None] = []
    if len(camino) < 2:
        return lats, lons
    recorrido = 0.0
    proximo = cada_km
    for origen, destino in zip(camino, camino[1:], strict=False):
        tramo = _km_mapa(origen, destino)
        if tramo < 1e-6:
            continue
        while recorrido + tramo >= proximo - 1e-9:
            t = min(1.0, max(0.0, (proximo - recorrido) / tramo))
            punta = (
                origen[0] + (destino[0] - origen[0]) * t,
                origen[1] + (destino[1] - origen[1]) * t,
            )
            coseno = math.cos(math.radians(punta[0]))
            dlat = (destino[0] - origen[0]) * 111.0
            dlon = (destino[1] - origen[1]) * 111.0 * max(0.2, coseno)
            largo = math.hypot(dlat, dlon) or 1.0
            norte, este = dlat / largo, dlon / largo
            retro, ala = 0.14, 0.055
            base = (
                punta[0] - norte * retro / 111.0,
                punta[1] - este * retro / (111.0 * max(0.2, coseno)),
            )
            lateral_lat = este * ala / 111.0
            lateral_lon = norte * ala / (111.0 * max(0.2, coseno))
            lats.extend([base[0] + lateral_lat, punta[0], base[0] - lateral_lat, None])
            lons.extend([base[1] - lateral_lon, punta[1], base[1] + lateral_lon, None])
            proximo += cada_km
        recorrido += tramo
    return lats, lons


def _render_cluster(df: pd.DataFrame, corte: str) -> None:
    columna = datos.columna_corte("cluster", corte)
    _cabecera(f"Cluster por {corte.lower()}")
    st.caption(
        "Segmentos de 15 a 25 clientes, lo más juntos posible por latitud y longitud. "
        f"Un {corte.lower()} que ya cae en ese rango se queda. "
        "Si tiene de más, se parte. Si tiene de menos, se pega al vecino más cercano."
    )
    if columna not in df.columns:
        st.error(f"La base no trae «{columna}».")
        return
    if datos.COL_LATITUD not in df.columns or datos.COL_LONGITUD not in df.columns:
        st.error("La base no trae Latitud y Longitud.")
        return
    objetivo = st.slider(
        "Clientes por segmento",
        min_value=datos.MIN_SEGMENTO,
        max_value=datos.MAX_SEGMENTO,
        value=20,
        key="tr_cluster_objetivo",
        help="Tamaño al que se apunta. El segmento queda entre 15 y 25 clientes.",
    )
    puntos, resumen = datos.segmentar_por_cercania(df, columna, int(objetivo))
    if resumen.empty:
        st.info("No hay clientes con coordenada para armar segmentos.")
        return
    en_rango = int(((resumen["Clientes"] >= datos.MIN_SEGMENTO) & (resumen["Clientes"] <= datos.MAX_SEGMENTO)).sum())
    debajo = int((resumen["Clientes"] < datos.MIN_SEGMENTO).sum())
    st.caption(
        f"{len(resumen)} segmentos · {en_rango} entre 15 y 25 · "
        f"{int((resumen['Forma'] == 'Partido por cercanía').sum())} salen de partir un {corte.lower()} · "
        f"{int((resumen['Forma'] == 'Unido al vecino').sum())} unen vecinos."
        + (f" {debajo} quedaron por debajo de 15 porque el vecino ya no tenía cupo." if debajo else "")
    )
    mapa = puntos.rename(columns={"Segmento": "Zona"})
    zonas = resumen.sort_values("Segmento")["Segmento"].astype(str).tolist()
    lugares = {
        str(fila["Segmento"]): str(fila["Lugares"])
        for _, fila in resumen.iterrows()
    }
    clientes_de = {
        str(fila["Segmento"]): int(fila["Clientes"])
        for _, fila in resumen.iterrows()
    }
    st.markdown("**Ver en el mapa**")
    st.caption("Marque uno o varios segmentos. Cada uno conserva su propia secuencia de visita.")
    columnas_check = st.columns(4)
    elegidos: list[str] = []
    for i, zona in enumerate(zonas):
        lugar = lugares.get(zona, zona).split(" · ")[0]
        with columnas_check[i % 4]:
            if st.checkbox(
                f"{zona} · {clientes_de.get(zona, 0)} · {lugar}",
                key=f"tr_cluster_ver_{corte}_{int(objetivo)}_{zona}",
            ):
                elegidos.append(zona)
    visibles = elegidos or zonas
    detalle = bool(elegidos)
    secuencias = {
        zona: _filas_visita(mapa[mapa["Zona"] == zona])
        for zona in elegidos
    }
    centros = {
        zona: _centro_cluster(mapa[mapa["Zona"] == zona])
        for zona in zonas
    }
    color_fijo = {
        zona: _COLORES_CLUSTER[i % len(_COLORES_CLUSTER)]
        for i, zona in enumerate(zonas)
    }
    clave_ruta = f"tr_ruta_general_{corte}_{int(objetivo)}"
    usar_vias = bool(st.session_state.get(clave_ruta, False))
    clave_destacar = f"tr_cluster_instruccion_{corte}_{int(objetivo)}"
    destacar = st.session_state.get(clave_destacar, "")
    if destacar not in elegidos:
        destacar = ""
    rutas_via: dict[str, dict] = {}
    fallos: dict[str, dict] = {}
    if usar_vias and elegidos:
        cache = st.session_state.setdefault("tr_osrm_cache", {})
        pendientes = []
        for zona in elegidos:
            filas = secuencias[zona]
            centro = centros[zona]
            puntos = [(float(centro["lat"]), float(centro["lon"]))] + [
                (float(fila["Latitud"]), float(fila["Longitud"])) for fila in filas
            ]
            clave = _clave_osrm(corte, int(objetivo), zona, puntos)
            if clave not in cache:
                pendientes.append((zona, puntos, clave))
        if pendientes:
            barra = st.progress(0.0, text="Rutas por carretera")
            for i, (zona, puntos, clave) in enumerate(pendientes):
                barra.progress(i / len(pendientes), text=f"Ruta por carretera · {zona}")
                cache[clave] = vias.ruta_en_orden(puntos)
            barra.progress(1.0, text="Rutas listas")
            barra.empty()
        for zona in elegidos:
            filas = secuencias[zona]
            centro = centros[zona]
            puntos = [(float(centro["lat"]), float(centro["lon"]))] + [
                (float(fila["Latitud"]), float(fila["Longitud"])) for fila in filas
            ]
            resultado = cache[_clave_osrm(corte, int(objetivo), zona, puntos)]
            if resultado["ok"]:
                rutas_via[zona] = resultado
            else:
                fallos[zona] = resultado
    if detalle:
        color_de = {zona: color_fijo[zona] for zona in visibles}
    else:
        color_de = {
            zona: _color_visible(color)
            for zona, color in _colores_separados(mapa, zonas).items()
        }
    fig = go.Figure()
    salida_lat: list[float | None] = []
    salida_lon: list[float | None] = []
    lats_mapa: list[float] = []
    lons_mapa: list[float] = []
    for n_ruta, zona in enumerate(visibles):
        grupo = mapa[mapa["Zona"] == zona]
        lat = grupo[datos.COL_LATITUD].astype(float).tolist()
        lon = grupo[datos.COL_LONGITUD].astype(float).tolist()
        if not lat:
            continue
        nombres = (
            grupo[datos.COL_NOMBRE].astype(str).tolist()
            if datos.COL_NOMBRE in grupo.columns
            else [zona] * len(lat)
        )
        codigos = (
            grupo[datos.COL_CLIENTE].astype(str).tolist()
            if datos.COL_CLIENTE in grupo.columns
            else [""] * len(lat)
        )
        centro = centros.get(zona) or {
            "id": datos.NOMBRE_CENTRO,
            "lat": datos.LAT_CENTRO,
            "lon": datos.LON_CENTRO,
        }
        origen_centro = (float(centro["lat"]), float(centro["lon"]))
        primero = datos.indice_mas_cercano(lat, lon, (datos.LAT_CENTRO, datos.LON_CENTRO))
        numeros = [""] * len(lat)
        if zona in secuencias:
            for fila in secuencias[zona]:
                numeros[int(fila["_i"])] = str(fila["Orden"])
        acum = {}
        for tramo in (rutas_via.get(zona) or {}).get("tramos") or []:
            acum[int(tramo["parada"])] = tramo
        textos = []
        for i in range(len(lat)):
            if numeros[i]:
                linea = f"Visita {numeros[i]} · {codigos[i]} · {nombres[i]}"
                dato = acum.get(int(numeros[i]))
                if dato:
                    linea += (
                        f"<br>{zona} · {centro['id']}"
                        f"<br>{float(dato['km_acum']):.1f} km · {float(dato['min_acum']):.0f} min"
                    )
                textos.append(linea)
            else:
                textos.append(nombres[i])
        activo = (not destacar) or zona == destacar
        ancho = 6 if zona == destacar else (3 if destacar else 5)
        if zona in rutas_via:
            desplazamiento = 0 if n_ruta == 0 else (14 if n_ruta % 2 else -14) * ((n_ruta + 1) // 2)
            salida = _desplazar_camino(
                [(p[0], p[1]) for p in rutas_via[zona]["salida"]],
                desplazamiento,
            )
            recorrido = _desplazar_camino(
                [(p[0], p[1]) for p in rutas_via[zona]["recorrido"]],
                desplazamiento,
            )
            for punto in salida + recorrido:
                lats_mapa.append(punto[0])
                lons_mapa.append(punto[1])
            p_lat, p_lon = _puntear_camino(salida)
            fig.add_trace(
                go.Scattermap(
                    lat=p_lat,
                    lon=p_lon,
                    mode="lines",
                    line=dict(color="#111111", width=5),
                    name=zona,
                    hoverinfo="skip",
                    showlegend=False,
                    legendgroup=zona,
                )
            )
            if len(recorrido) >= 2:
                fig.add_trace(
                    go.Scattermap(
                        lat=[p[0] for p in recorrido],
                        lon=[p[1] for p in recorrido],
                        mode="lines",
                        line=dict(color="#F4F7FB", width=ancho + 3),
                        hoverinfo="skip",
                        showlegend=False,
                        legendgroup=zona,
                    )
                )
                fig.add_trace(
                    go.Scattermap(
                        lat=[p[0] for p in recorrido],
                        lon=[p[1] for p in recorrido],
                        mode="lines",
                        line=dict(color=color_de[zona], width=ancho),
                        name=f"{zona} · {lugares.get(zona, zona).split(' · ')[0]}",
                        hoverinfo="skip",
                        legendgroup=zona,
                    )
                )
                fl_lat, fl_lon = _flechas_camino(recorrido)
                if fl_lat:
                    fig.add_trace(
                        go.Scattermap(
                            lat=fl_lat,
                            lon=fl_lon,
                            mode="lines",
                            line=dict(color=color_de[zona], width=2),
                            hoverinfo="skip",
                            showlegend=False,
                            legendgroup=zona,
                        )
                    )
        else:
            if not (usar_vias and zona in fallos):
                tramo_lat, tramo_lon = _linea_punteada(origen_centro, (lat[primero], lon[primero]))
                salida_lat.extend(tramo_lat)
                salida_lon.extend(tramo_lon)
            if detalle and not (usar_vias and zona in fallos):
                fl_lat, fl_lon = _flechas_ruta(
                    list(zip(lat, lon, strict=False)),
                    inicio=primero,
                )
                fig.add_trace(
                    go.Scattermap(
                        lat=fl_lat,
                        lon=fl_lon,
                        mode="lines",
                        line=dict(color="#111111", width=2),
                        name=zona,
                        hoverinfo="skip",
                        showlegend=False,
                    )
                )
        fig.add_trace(
            go.Scattermap(
                lat=lat,
                lon=lon,
                mode="markers+text" if detalle else "markers",
                marker=dict(size=18 if detalle else 11, color=color_de[zona]),
                name=zona,
                text=numeros if detalle else textos,
                textfont=dict(color="#FFFFFF", size=12),
                hovertemplate="%{customdata}<extra></extra>",
                customdata=textos,
                legendgroup=zona,
                showlegend=zona not in rutas_via,
            )
        )
        if detalle:
            fig.add_trace(
                go.Scattermap(
                    lat=lat,
                    lon=lon,
                    mode="markers",
                    marker=dict(size=7, color="#FFFFFF"),
                    hoverinfo="skip",
                    showlegend=False,
                    legendgroup=zona,
                )
            )
        lats_mapa.extend(lat)
        lons_mapa.extend(lon)
    lats_mapa.append(datos.LAT_CENTRO)
    lons_mapa.append(datos.LON_CENTRO)
    span = max(max(lats_mapa) - min(lats_mapa), max(lons_mapa) - min(lons_mapa))
    if span > 0.8:
        zoom = 8
    elif span > 0.25:
        zoom = 10
    elif span > 0.08:
        zoom = 12
    elif span > 0.03:
        zoom = 13
    else:
        zoom = 14
    fig.update_layout(
        map_style="open-street-map",
        map_center=dict(
            lat=(min(lats_mapa) + max(lats_mapa)) / 2,
            lon=(min(lons_mapa) + max(lons_mapa)) / 2,
        ),
        map_zoom=zoom,
        height=560,
        margin=dict(l=0, r=0, t=0, b=0),
        paper_bgcolor=_PLOTLY_PAPER,
        legend=dict(font=dict(color="#FFFFFF"), bgcolor="rgba(4,14,26,0.82)"),
        showlegend=len(visibles) <= 16,
    )
    if salida_lat:
        fig.add_trace(
            go.Scattermap(
                lat=salida_lat,
                lon=salida_lon,
                mode="lines",
                line=dict(color="#111111", width=4),
                name="Salida del centro",
                hovertemplate="Salida del centro de distribución<extra></extra>",
            )
        )
    _marca_centro(fig)
    st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})
    _espacio, _casilla = st.columns([4, 1])
    with _casilla:
        st.checkbox(
            "RUTA POR CARRETERA",
            key=clave_ruta,
            help="Convierte todos los segmentos marcados en recorridos por carretera, cada uno con su color.",
        )
    for zona, resultado in fallos.items():
        st.warning(
            f"{zona} no tiene recorrido por carretera. {resultado['error']} "
            "Ese segmento no se dibuja con línea recta mientras el check está activo."
        )
    if usar_vias and not elegidos:
        st.caption("Marque un segmento para calcular su ruta. Sin segmentos no se consulta OSRM.")
    if rutas_via:
        minutos = [float(rutas_via[z]["minutos"]) for z in elegidos if z in rutas_via]
        kilometros = [float(rutas_via[z]["distancia_km"]) for z in elegidos if z in rutas_via]
        st.markdown("**Resumen logístico**")
        m1, m2, m3, m4, m5 = st.columns(5)
        m1.metric("Rutas", len(rutas_via))
        m2.metric("Clientes", sum(len(secuencias[z]) for z in rutas_via))
        m3.metric("Centros", len({str(centros[z]["id"]) for z in rutas_via}))
        m4.metric("Kilómetros", f"{sum(kilometros):.1f}")
        m5.metric("Conducción acumulada", f"{sum(minutos):.0f} min")
        st.caption(
            f"Operación en paralelo: {max(minutos):.0f} min, si los vehículos salen al mismo tiempo. "
            "La conducción acumulada suma cada camión."
        )
        for zona in elegidos:
            if zona not in rutas_via:
                continue
            for aviso in rutas_via[zona].get("avisos") or []:
                indice = int(aviso["indice"])
                if indice <= 0:
                    quien = str(centros[zona]["id"])
                else:
                    visita_aviso = next(
                        (fila for fila in secuencias[zona] if int(fila["Orden"]) == indice),
                        None,
                    )
                    quien = (
                        f"{visita_aviso['Código']} · {visita_aviso['Cliente']}"
                        if visita_aviso
                        else f"parada {indice}"
                    )
                st.caption(
                    f"{zona}: {quien} quedó a {float(aviso['metros']):.0f} m de la calle que usó OSRM."
                )
        st.caption(
            "Cada color es un segmento. El tramo punteado negro sale del centro "
            "por la calle hasta el primer cliente. Después la línea es continua. No hay regreso al centro."
        )
        filas_tabla = []
        for zona in elegidos:
            if zona not in rutas_via:
                continue
            ruta = rutas_via[zona]
            filas_tabla.append(
                {
                    "Color": color_de[zona],
                    "Centro de distribución": centros[zona]["id"],
                    "Cluster": zona,
                    "Zona": lugares.get(zona, ""),
                    "Clientes": len(secuencias[zona]),
                    "Distancia km": round(float(ruta["distancia_km"]), 1),
                    "Minutos": round(float(ruta["minutos"]), 0),
                }
            )
        filas_tabla.append(
            {
                "Color": "",
                "Centro de distribución": "",
                "Cluster": "Total",
                "Zona": "",
                "Clientes": sum(int(fila["Clientes"]) for fila in filas_tabla),
                "Distancia km": round(sum(float(fila["Distancia km"]) for fila in filas_tabla), 1),
                "Minutos": round(sum(float(fila["Minutos"]) for fila in filas_tabla), 0),
            }
        )
        st.markdown("**Resumen de rutas**")
        st.dataframe(pd.DataFrame(filas_tabla), width="stretch", hide_index=True)
        st.markdown("**Instrucciones de conducción**")
        zona_inst = st.selectbox(
            "Ruta",
            [zona for zona in elegidos if zona in rutas_via],
            key=f"tr_cluster_instruccion_{corte}_{int(objetivo)}",
            help="Esa ruta se dibuja más gruesa. Las demás siguen en el mapa.",
        )
        visita = secuencias[zona_inst]
        por_orden = {int(fila["Orden"]): fila for fila in visita}
        filas_tramo = []
        for tramo in rutas_via[zona_inst].get("tramos") or []:
            parada = int(tramo["parada"])
            cliente = por_orden.get(parada)
            anterior = por_orden.get(parada - 1)
            if parada == 1:
                origen = str(centros[zona_inst]["id"])
            else:
                origen = (
                    f"{anterior['Código']} · {anterior['Cliente']}" if anterior else ""
                )
            destino = (
                f"{cliente['Código']} · {cliente['Cliente']}" if cliente else ""
            )
            vias_nom = tramo.get("vias") or []
            filas_tramo.append(
                {
                    "Parada": parada,
                    "Código": cliente["Código"] if cliente else "",
                    "Cliente": cliente["Cliente"] if cliente else "",
                    "Origen": origen,
                    "Destino": destino,
                    "Carreteras": ", ".join(vias_nom) if vias_nom else "Vía sin nombre registrado",
                    "Km tramo": round(float(tramo["km"]), 2),
                    "Km acumulados": round(float(tramo["km_acum"]), 2),
                    "Minutos tramo": round(float(tramo["minutos"]), 1),
                    "Minutos acumulados": round(float(tramo["min_acum"]), 1),
                }
            )
        st.dataframe(pd.DataFrame(filas_tramo), width="stretch", hide_index=True)
        for tramo in rutas_via[zona_inst].get("tramos") or []:
            parada = int(tramo["parada"])
            cliente = por_orden.get(parada)
            titulo = f"Parada {parada}"
            if cliente:
                titulo += f" · {cliente['Código']} · {cliente['Cliente']}"
            with st.expander(titulo):
                pasos = tramo.get("pasos") or []
                if not pasos:
                    st.caption("OSRM no devolvió maniobras de este tramo. No se inventan instrucciones.")
                else:
                    st.dataframe(
                        _tabla_instrucciones(pasos, visita, str(centros[zona_inst]["id"])),
                        width="stretch",
                        hide_index=True,
                    )
    else:
        st.caption(
            "La línea punteada negra sale del centro de distribución "
            "hasta el cliente más cercano de cada segmento."
        )
        if elegidos:
            st.caption(
                "Solo "
                + ", ".join(f"{zona} ({clientes_de.get(zona, 0)} clientes)" for zona in elegidos)
                + ". Desde ese primer cliente, la flecha negra sigue al más cercano."
            )
    with st.expander("Diagnóstico técnico"):
        if not elegidos:
            st.caption("Marque un segmento para ver por qué su ruta entra o no a OSRM.")
        else:
            filas_diag = []
            for zona in elegidos:
                centro = centros[zona]
                filas = secuencias[zona]
                validas = 0
                for fila in filas:
                    try:
                        lat = float(fila["Latitud"])
                        lon = float(fila["Longitud"])
                    except (TypeError, ValueError):
                        continue
                    if math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180:
                        validas += 1
                resultado = rutas_via.get(zona) or fallos.get(zona) or {}
                if not usar_vias:
                    estado = "Check apagado. No se consultó OSRM."
                elif zona in rutas_via:
                    estado = "Recorrido por carretera"
                else:
                    estado = "Sin recorrido por carretera"
                filas_diag.append(
                    {
                        "Cluster": zona,
                        "Centro": centro["id"],
                        "Despachos": ", ".join(centro.get("despachos") or []),
                        "Coordenadas del centro": f"{float(centro['lat']):.6f}, {float(centro['lon']):.6f}",
                        "Clientes": len(filas),
                        "Coordenadas válidas": validas,
                        "Puntos enviados": int(resultado.get("puntos_enviados") or 0),
                        "HTTP": resultado.get("http") if resultado.get("http") is not None else "",
                        "Código OSRM": resultado.get("codigo") or "",
                        "Error": resultado.get("error") or "",
                        "Tramos": len(resultado.get("tramos") or []),
                        "Puntos de geometría": int(resultado.get("puntos_geometria") or 0),
                        "Distancia km": round(float(resultado.get("distancia_km") or 0), 2),
                        "Estado": estado,
                    }
                )
            st.dataframe(pd.DataFrame(filas_diag), width="stretch", hide_index=True)
    with st.container(border=True):
        st.dataframe(resumen, width="stretch", height=420, hide_index=True)


def _render_rutas(df: pd.DataFrame, corte: str) -> None:
    columna = datos.columna_corte("rutas", corte)
    _cabecera(f"Rutas por {corte.lower()}")
    st.caption("Rutas ya cargadas en la base, vistas por el corte elegido.")
    if columna not in df.columns:
        st.error(f"La base no trae «{columna}».")
        return
    with st.container(border=True):
        vista = _filtro_grupo(df, columna, corte)
        columnas = [
            c
            for c in (
                columna,
                datos.COL_RUTA,
                datos.COL_NOMBRE_RUTA,
                datos.COL_NOMBRE,
                datos.COL_KM,
                datos.COL_DESPACHO,
            )
            if c in vista.columns
        ]
        st.dataframe(vista[columnas], width="stretch", height=480)


def main() -> None:
    _cargar_tema()
    _inicializar_menu()

    with st.sidebar:
        _render_marca_sidebar()
        _sidebar_datos()
        st.divider()
        _render_menu()

    df = _leer_datos()
    if df is None:
        _cabecera(TITULO)
        st.error(st.session_state.get("tr_error_carga") or "No hay datos de transportes.")
        st.stop()

    accion = st.session_state["tr_accion"]
    if accion == "base":
        _render_base(df)
        return
    if accion == "perfilado":
        _render_perfilado(df)
        return

    corte = st.session_state.get(f"tr_corte_{accion}", "Distrito")
    if accion == "mapas":
        _render_mapas(df, corte)
    elif accion == "cluster":
        _render_cluster(df, corte)
    else:
        _render_rutas(df, corte)


if __name__ == "__main__":
    main()
