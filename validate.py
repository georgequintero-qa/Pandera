import json
import pandas as pd
import pandera.pandas as pa
from pandera import Check, Column, DataFrameSchema
from datetime import datetime
import base64
import os

# ---------------------------------------------------------
# CONFIG
# ---------------------------------------------------------
import json as _json

def _get_active_file():
    try:
        with open("config.json", encoding="utf-8") as _f:
            return _json.load(_f).get("active_file", "multas-transito-migration.debt.csv")
    except Exception:
        return "multas-transito-migration.debt.csv"

FILE_PATH = _get_active_file()
REPORT_FILE = "reporte_validacion.html"
ERROR_EXPORT = "errores_validacion.csv"
EXCEL_EXPORT = "reporte_validacion.xlsx"
LOGO_PATH = "./images.png"


# ---------------------------------------------------------
# LECTURA ROBUSTA (CSV con detección de encoding, o Excel)
# ---------------------------------------------------------
def _read_file(path):
    if path.endswith(".xlsx"):
        return pd.read_excel(path, dtype=str)
    # CSV — prueba codificaciones en orden
    for enc in ("utf-8", "utf-8-sig", "latin-1", "cp1252", "iso-8859-1"):
        try:
            return pd.read_csv(
                path,
                sep=",",
                dtype=str,
                engine="python",
                encoding=enc,
                quotechar=None,
                quoting=3,
                escapechar="\\",
                keep_default_na=False,
                na_values=[],
                on_bad_lines="skip"
            )
        except UnicodeDecodeError:
            continue
    raise ValueError(f"No se pudo leer '{path}' con ninguna codificación conocida.")

df = _read_file(FILE_PATH)

df = df.astype(str)

# Evitar strip en expedient_number
for c in df.columns:
    if c != "expedient_number":
        df[c] = df[c].str.strip()

df = df.fillna("")


# ---------------------------------------------------------
# CARGAR REGLAS — por archivo activo
# ---------------------------------------------------------
if not os.path.exists("rules.json"):
    raise Exception("[FAIL] ERROR: rules.json no existe.")

with open("rules.json", encoding="utf-8") as f:
    _all_rules = json.load(f)

# Detectar formato: plano (legado) vs por archivo (nuevo)
_first = next(iter(_all_rules.values()), {}) if _all_rules else {}
if isinstance(_first, dict) and "type" in _first:
    # Formato legado — reglas planas sin clave de archivo
    rules = _all_rules
else:
    # Formato nuevo — reglas indexadas por nombre de archivo
    rules = _all_rules.get(FILE_PATH, {})

if not rules:
    raise Exception(f"[FAIL] No hay reglas definidas para '{FILE_PATH}'.")


# ---------------------------------------------------------
# ARMAR SCHEMA PANDERA
# ---------------------------------------------------------
schema_cols = {}

for col, rule in rules.items():

    checks = []

    if rule.get("regex"):
        checks.append(Check.str_matches(rule["regex"]))

    if rule.get("min_length"):
        checks.append(Check.str_length(min_value=rule["min_length"]))

    if rule.get("max_length"):
        checks.append(Check.str_length(max_value=rule["max_length"]))

    if rule.get("allowed_values"):
        checks.append(Check.isin(rule["allowed_values"]))

    if rule.get("numeric_range"):
        lo, hi = rule["numeric_range"]
        if lo is not None and hi is not None:
            checks.append(Check(
                lambda s, a=lo, b=hi: s.apply(
                    lambda x: str(x).replace(",", "").strip() == "" or
                    (lambda v: a <= v <= b)(float(str(x).replace(",", "")))
                ),
                name=f"numeric_range[{lo},{hi}]"
            ))
        elif lo is not None:
            checks.append(Check(
                lambda s, a=lo: s.apply(
                    lambda x: str(x).strip() == "" or float(str(x).replace(",", "")) >= a
                ),
                name=f"numeric_min[{lo}]"
            ))
        elif hi is not None:
            checks.append(Check(
                lambda s, b=hi: s.apply(
                    lambda x: str(x).strip() == "" or float(str(x).replace(",", "")) <= b
                ),
                name=f"numeric_max[{hi}]"
            ))

    if rule.get("date_min"):
        from datetime import date
        dmin = rule["date_min"]
        checks.append(Check(
            lambda s, d=dmin: s.apply(
                lambda x: str(x).strip() == "" or str(x) >= d
            ),
            name=f"date_min[{dmin}]"
        ))

    if rule.get("date_max"):
        dmax = rule["date_max"]
        checks.append(Check(
            lambda s, d=dmax: s.apply(
                lambda x: str(x).strip() == "" or str(x) <= d
            ),
            name=f"date_max[{dmax}]"
        ))

    if rule.get("unique"):
        checks.append(Check(lambda s: s.is_unique, name="unique"))

    schema_cols[col] = Column(
        dtype=str,
        nullable=rule.get("nullable", True),
        checks=checks
    )

schema = DataFrameSchema(schema_cols, strict=False, coerce=True)


# ---------------------------------------------------------
# VALIDACIÓN
# ---------------------------------------------------------
errors = None
is_valid = True

try:
    schema.validate(df, lazy=True)
except pa.errors.SchemaErrors as e:
    errors = e.failure_cases
    is_valid = False
    errors.to_csv(ERROR_EXPORT, index=False, encoding="utf-8")


# ---------------------------------------------------------
# LOGO
# ---------------------------------------------------------
logo_base64 = ""
if os.path.exists(LOGO_PATH):
    with open(LOGO_PATH, "rb") as img:
        logo_base64 = base64.b64encode(img.read()).decode()


# ---------------------------------------------------------
# MÉTRICAS
# ---------------------------------------------------------
total_rows = len(df)
invalid_rows = len(errors) if errors is not None else 0
valid_rows = total_rows - invalid_rows

pct_valid = round(valid_rows / total_rows * 100, 2) if total_rows else 0
pct_invalid = round(invalid_rows / total_rows * 100, 2) if total_rows else 0


# ---------------------------------------------------------
# ESTADO POR REGLA (PASS/FAIL)
# ---------------------------------------------------------
reglas_estado = []

if errors is not None and not errors.empty:

    for col, rule in rules.items():
        errs_col = errors[errors["column"] == col]

        def count_fail(s):
            if errs_col.empty:
                return 0
            mask = errs_col["check"].astype(str).str.contains(s, na=False)
            return mask.sum()

        if rule.get("regex"):
            fails = count_fail("str_matches")
            reglas_estado.append({
                "col": col,
                "tipo": f"Regex: {rule['regex']}",
                "estado": "PASS" if fails == 0 else f"FAIL ({fails})"
            })

        if rule.get("min_length"):
            fails = count_fail("str_length")
            reglas_estado.append({
                "col": col,
                "tipo": f"Longitud mínima: {rule['min_length']}",
                "estado": "PASS" if fails == 0 else f"FAIL ({fails})"
            })

        if rule.get("max_length"):
            fails = count_fail("str_length")
            reglas_estado.append({
                "col": col,
                "tipo": f"Longitud máxima: {rule['max_length']}",
                "estado": "PASS" if fails == 0 else f"FAIL ({fails})"
            })

        if rule.get("allowed_values"):
            fails = count_fail("isin")
            reglas_estado.append({
                "col": col,
                "tipo": "Valores permitidos",
                "estado": "PASS" if fails == 0 else f"FAIL ({fails})"
            })

        if rule.get("unique"):
            fails = count_fail("unique")
            reglas_estado.append({
                "col": col,
                "tipo": "Único",
                "estado": "PASS" if fails == 0 else f"FAIL ({fails})"
            })


# ---------------------------------------------------------
# ESTRUCTURA ESTILO GE POR COLUMNA
# ---------------------------------------------------------

def _build_expectation(rule):
    """Construye HTML visual con badges de colores para cada constraint."""
    TAG_DESC  = 'style="display:inline-block;padding:3px 10px;border-radius:6px;font-size:12px;font-weight:500;background:rgba(99,102,241,0.18);color:#A5B4FC;border:1px solid rgba(99,102,241,0.35);margin:3px 4px 3px 0;"'
    TAG_REGEX = 'style="display:inline-block;padding:3px 10px;border-radius:6px;font-size:12px;font-weight:500;background:rgba(234,179,8,0.15);color:#FDE047;border:1px solid rgba(234,179,8,0.35);font-family:monospace;margin:3px 4px 3px 0;"'
    TAG_LEN   = 'style="display:inline-block;padding:3px 10px;border-radius:6px;font-size:12px;font-weight:500;background:rgba(20,184,166,0.15);color:#5EEAD4;border:1px solid rgba(20,184,166,0.35);margin:3px 4px 3px 0;"'
    TAG_VALS  = 'style="display:inline-block;padding:3px 10px;border-radius:6px;font-size:12px;font-weight:500;background:rgba(34,197,94,0.15);color:#86EFAC;border:1px solid rgba(34,197,94,0.35);margin:3px 4px 3px 0;"'
    TAG_NUM   = 'style="display:inline-block;padding:3px 10px;border-radius:6px;font-size:12px;font-weight:500;background:rgba(59,130,246,0.15);color:#93C5FD;border:1px solid rgba(59,130,246,0.35);margin:3px 4px 3px 0;"'
    TAG_WARN  = 'style="display:inline-block;padding:3px 10px;border-radius:6px;font-size:12px;font-weight:500;background:rgba(239,68,68,0.15);color:#FCA5A5;border:1px solid rgba(239,68,68,0.35);margin:3px 4px 3px 0;"'

    badges = []
    if rule.get("description"):
        badges.append(f'<span {TAG_DESC}>{rule["description"]}</span>')
    if rule.get("regex"):
        badges.append(f'<span {TAG_REGEX}>&#x1F50D; {rule["regex"]}</span>')
    if rule.get("min_length") is not None:
        badges.append(f'<span {TAG_LEN}>Longitud mín: {rule["min_length"]}</span>')
    if rule.get("max_length") is not None:
        badges.append(f'<span {TAG_LEN}>Longitud máx: {rule["max_length"]}</span>')
    if rule.get("allowed_values"):
        vals = ", ".join(str(v) for v in rule["allowed_values"][:5])
        extra = f" +{len(rule['allowed_values'])-5}" if len(rule["allowed_values"]) > 5 else ""
        badges.append(f'<span {TAG_VALS}>Valores: {vals}{extra}</span>')
    if rule.get("numeric_range"):
        lo, hi = rule["numeric_range"]
        if lo is not None and hi is not None:
            badges.append(f'<span {TAG_NUM}>Rango: {lo} – {hi}</span>')
        elif lo is not None:
            badges.append(f'<span {TAG_NUM}>Mín: {lo}</span>')
        elif hi is not None:
            badges.append(f'<span {TAG_NUM}>Máx: {hi}</span>')
    if rule.get("date_min"):
        badges.append(f'<span {TAG_NUM}>Fecha desde: {rule["date_min"]}</span>')
    if rule.get("date_max"):
        badges.append(f'<span {TAG_NUM}>Fecha hasta: {rule["date_max"]}</span>')
    if not rule.get("nullable", True):
        badges.append(f'<span {TAG_WARN}>Obligatorio</span>')
    if rule.get("unique"):
        badges.append(f'<span {TAG_VALS}>Único</span>')
    return '<div style="line-height:2;">' + "".join(badges) + "</div>" if badges else "<span style='color:#6B7280;'>—</span>"


expectations_ge = []

for col, rule in rules.items():

    total_col = len(df[col]) if col in df.columns else total_rows

    if errors is not None:
        errs_col = errors[errors["column"] == col]
        unexpected_count = errs_col["index"].nunique() if "index" in errs_col.columns else len(errs_col)
    else:
        errs_col = pd.DataFrame()
        unexpected_count = 0

    unexpected_pct = round((unexpected_count / total_col) * 100, 4) if total_col else 0

    samples = []
    if unexpected_count > 0 and not errs_col.empty:
        for _, row in errs_col.head(10).iterrows():
            idx = row.get("index", None)
            value = df.loc[idx, col] if idx in df.index else ""
            samples.append({
                "index": idx,
                "value": value,
                "failure": row["failure_case"],
                "check": row["check"]
            })

    expectations_ge.append({
        "col": col,
        "expectation": _build_expectation(rule),
        "unexpected_count": unexpected_count,
        "unexpected_pct": unexpected_pct,
        "total": total_col,
        "samples": samples
    })


# ---------------------------------------------------------
# HTML COMPLETO (CON TABS + SWITCH TEMA + BOTÓN PDF)
# ---------------------------------------------------------
html = f"""
<!DOCTYPE html>
<html>
<head>
<meta charset="UTF-8">
<title>Reporte Calidad de Datos</title>

<script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
<script src="https://code.jquery.com/jquery-3.7.1.min.js"></script>
<script src="https://cdn.datatables.net/1.13.6/js/jquery.dataTables.js"></script>
<link rel="stylesheet" href="https://cdn.datatables.net/1.13.6/css/jquery.dataTables.css">

<style>

/* ---------------------- VARIABLES DE TEMA ---------------------- */

:root {{
    --bg: #0D1117;
    --text: #E5E7EB;
    --card-bg: rgba(255,255,255,0.05);
    --border: rgba(59,130,246,0.3);
    --th-bg: rgba(255,255,255,0.05);
    --th-text: #93C5FD;
    --success-bg: rgba(34,197,94,0.3);
    --error-bg: rgba(239,68,68,0.3);
}}

.light-mode {{
    --bg: #FFFFFF;
    --text: #1F2937;
    --card-bg: #F3F4F6;
    --border: #CBD5E1;
    --th-bg: #E2E8F0;
    --th-text: #1E3A8A;
    --success-bg: #DCFCE7;
    --error-bg: #FEE2E2;
}}

body {{
    font-family: 'Segoe UI', sans-serif;
    margin: 0;
    padding: 40px;
    background: var(--bg);
    color: var(--text);
}}

.card {{
    background: var(--card-bg);
    border-radius: 12px;
    padding: 20px;
    margin-bottom: 25px;
    border: 1px solid var(--border);
}}

/* ---------------------- TABS ---------------------- */
.tabs {{
    display: flex;
    gap: 12px;
    margin: 25px 0;
    border-bottom: 1px solid rgba(59,130,246,0.35);
    padding-bottom: 10px;
}}
.tab-btn {{
    padding: 10px 18px;
    background: rgba(255,255,255,0.05);
    border: 1px solid rgba(59,130,246,0.35);
    border-radius: 8px;
    cursor: pointer;
    color: var(--text);
    transition: .25s;
    font-size: 13px;
}}
.tab-btn:hover {{
    background: rgba(59,130,246,0.25);
}}
.tab-btn.active {{
    background: rgba(59,130,246,0.55);
    color: white;
    box-shadow: 0 0 12px rgba(59,130,246,0.6);
}}
.tab-content {{
    display: none;
}}
.tab-content.active {{
    display: block;
}}

/* GE BOX */
.ge-box {{
    background: rgba(15,23,42,0.75);
    padding: 20px;
    border-radius: 12px;
    border-left: 4px solid #3B82F6;
    margin-bottom: 22px;
}}

.light-mode .ge-box {{
    background: #E5E7EB;
}}

.ge-title {{
    font-size: 20px;
    color: white !important;
}}
.light-mode .ge-title {{
    color: #111827 !important;
}}

table {{
    width: 100%;
    border-collapse: collapse;
    margin-top: 15px;
    font-size: 13px;
}}

th {{
    padding: 10px;
    background: var(--th-bg);
    color: var(--th-text);
}}

td {{
    padding: 10px;
    border-bottom: 1px solid rgba(255,255,255,0.06);
}}

.light-mode td {{
    border-bottom: 1px solid #E5E7EB;
}}

.success {{
    background: var(--success-bg);
}}

.error {{
    background: var(--error-bg);
}}

/* Botón Exportar PDF */
.btn-pdf {{
    padding: 8px 16px;
    border-radius: 999px;
    border: 1px solid var(--border);
    background: linear-gradient(90deg,#2563EB,#1D4ED8);
    color: white;
    font-size: 13px;
    cursor: pointer;
}}
.btn-pdf:hover {{
    opacity: 0.9;
}}

/* ---------------------- SWITCH TEMA ---------------------- */
.switch {{
    position: relative;
    display: inline-block;
    width: 52px;
    height: 28px;
}}

.switch input {{ display:none; }}

.slider {{
    position: absolute;
    cursor: pointer;
    top: 0;
    left: 0;
    right: 0;
    bottom: 0;
    background-color: #777;
    border-radius: 34px;
    transition: .4s;
}}

.slider:before {{
    position: absolute;
    content: "";
    height: 22px;
    width: 22px;
    left: 3px;
    bottom: 3px;
    background-color: white;
    border-radius: 50%;
    transition: .4s;
}}

input:checked + .slider {{
    background-color: #2196F3;
}}

input:checked + .slider:before {{
    transform: translateX(24px);
}}

/* Modo impresión para PDF */
@media print {{
    @page {{
        size: A4;
        margin: 14mm 12mm;
    }}
    body {{
        background: #FFFFFF !important;
        color: #111827 !important;
        padding: 0 !important;
        font-size: 10.5pt;
        -webkit-print-color-adjust: exact;
        print-color-adjust: exact;
    }}
    /* Ocultar controles interactivos */
    #themeToggleContainer,
    .btn-pdf,
    .tabs,
    .dataTables_wrapper .dataTables_filter,
    .dataTables_wrapper .dataTables_length,
    .dataTables_wrapper .dataTables_paginate,
    .dataTables_wrapper .dataTables_info {{
        display: none !important;
    }}
    /* Mostrar TODAS las pestañas */
    .tab-content {{
        display: block !important;
    }}
    /* Salto de página entre secciones */
    #tab-graficos {{ page-break-before: always; }}
    #tab-columnas {{ page-break-before: always; }}
    #tab-reglas   {{ page-break-before: always; }}
    #tab-errores  {{ page-break-before: always; }}
    /* Encabezado de sección por cada pestaña */
    #tab-graficos::before {{
        content: "Gráficos de Calidad";
        display: block; font-size: 16pt; font-weight: 700;
        color: #1E3A8A; border-bottom: 2px solid #1E3A8A;
        padding-bottom: 6px; margin-bottom: 14px;
    }}
    #tab-columnas::before {{
        content: "Validaciones por Columna";
        display: block; font-size: 16pt; font-weight: 700;
        color: #1E3A8A; border-bottom: 2px solid #1E3A8A;
        padding-bottom: 6px; margin-bottom: 14px;
    }}
    #tab-reglas::before {{
        content: "Reglas Aplicadas";
        display: block; font-size: 16pt; font-weight: 700;
        color: #1E3A8A; border-bottom: 2px solid #1E3A8A;
        padding-bottom: 6px; margin-bottom: 14px;
    }}
    #tab-errores::before {{
        content: "Registros con Error";
        display: block; font-size: 16pt; font-weight: 700;
        color: #1E3A8A; border-bottom: 2px solid #1E3A8A;
        padding-bottom: 6px; margin-bottom: 14px;
    }}
    /* Cards modo claro */
    .card {{
        background: #F8FAFC !important;
        border: 1px solid #CBD5E1 !important;
        page-break-inside: avoid;
    }}
    .ge-box {{
        background: #EFF6FF !important;
        border-left: 4px solid #1E40AF !important;
        page-break-inside: avoid;
    }}
    .ge-title {{ color: #111827 !important; }}
    h1, h2 {{ color: #1E3A8A !important; }}
    /* Tablas */
    th {{
        background: #1E3A8A !important;
        color: #FFFFFF !important;
    }}
    td {{
        border-bottom: 1px solid #E2E8F0 !important;
        color: #111827 !important;
    }}
    .success {{ background: #DCFCE7 !important; }}
    .error   {{ background: #FEE2E2 !important; }}
    /* Expandir details automáticamente */
    details, details > * {{ display: block !important; }}
}}

</style>

</head>
<body>

<!-- SWITCH MODO CLARO/OSCURO -->
<div id="themeToggleContainer" style="position:fixed;top:20px;right:20px;z-index:999;">
    <label class="switch">
        <input type="checkbox" id="themeToggle">
        <span class="slider"></span>
    </label>
</div>


<!-- HEADER -->
<div class="card" style="display:flex;align-items:center;justify-content:space-between;gap:16px;flex-wrap:wrap;">
    <div>
        <h1>📘 Reporte de Validación de Datos</h1>
        <p style="color:#9CA3AF;">Motor: Pandera · Estilo: Great Expectations · Modo corporativo</p>
    </div>
    <div style="display:flex;align-items:center;gap:12px;">
        <button class="btn-pdf" onclick="exportarPDF()">📄 Exportar PDF</button>
        {('<img src="data:image/png;base64,' + logo_base64 + '" height="50" style="background:#fff;border-radius:10px;padding:5px;object-fit:contain;">') if logo_base64 else ""}
    </div>
</div>


<!-- TABS -->
<div class="tabs">
    <button id="btn-tab-resumen" class="tab-btn" onclick="openTab('tab-resumen')">🏠 Resumen</button>
    <button id="btn-tab-graficos" class="tab-btn" onclick="openTab('tab-graficos')">📊 Gráficos</button>
    <button id="btn-tab-columnas" class="tab-btn" onclick="openTab('tab-columnas')">📄 Columnas</button>
    <button id="btn-tab-reglas" class="tab-btn" onclick="openTab('tab-reglas')">🧪 Reglas</button>
    <button id="btn-tab-errores" class="tab-btn" onclick="openTab('tab-errores')">❌ Errores</button>
</div>


<!-- TAB: RESUMEN -->
<div id="tab-resumen" class="tab-content">

<!-- KPI CARDS -->
<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:16px;margin-bottom:22px;">

    <div class="card" style="text-align:center;padding:22px 16px;margin:0;border-color:rgba(59,130,246,0.4);">
        <div style="font-size:13px;color:#9CA3AF;margin-bottom:6px;text-transform:uppercase;letter-spacing:.05em;">Score General</div>
        <div style="font-size:42px;font-weight:800;color:{'#22C55E' if pct_valid==100 else ('#F59E0B' if pct_valid>=80 else '#EF4444')};">{pct_valid}%</div>
        <div style="font-size:12px;color:#6B7280;margin-top:4px;">calidad de datos</div>
    </div>

    <div class="card" style="text-align:center;padding:22px 16px;margin:0;border-color:rgba(99,102,241,0.4);">
        <div style="font-size:13px;color:#9CA3AF;margin-bottom:6px;text-transform:uppercase;letter-spacing:.05em;">Registros</div>
        <div style="font-size:42px;font-weight:800;color:#A5B4FC;">{total_rows:,}</div>
        <div style="font-size:12px;color:#6B7280;margin-top:4px;">total en archivo</div>
    </div>

    <div class="card" style="text-align:center;padding:22px 16px;margin:0;border-color:rgba(34,197,94,0.4);">
        <div style="font-size:13px;color:#9CA3AF;margin-bottom:6px;text-transform:uppercase;letter-spacing:.05em;">Registros Válidos</div>
        <div style="font-size:42px;font-weight:800;color:#86EFAC;">{valid_rows:,}</div>
        <div style="font-size:12px;color:#6B7280;margin-top:4px;">{pct_valid}% del total</div>
    </div>

    <div class="card" style="text-align:center;padding:22px 16px;margin:0;border-color:rgba(239,68,68,0.4);">
        <div style="font-size:13px;color:#9CA3AF;margin-bottom:6px;text-transform:uppercase;letter-spacing:.05em;">Registros con Error</div>
        <div style="font-size:42px;font-weight:800;color:#FCA5A5;">{invalid_rows:,}</div>
        <div style="font-size:12px;color:#6B7280;margin-top:4px;">{pct_invalid}% del total</div>
    </div>

    <div class="card" style="text-align:center;padding:22px 16px;margin:0;border-color:rgba(20,184,166,0.4);">
        <div style="font-size:13px;color:#9CA3AF;margin-bottom:6px;text-transform:uppercase;letter-spacing:.05em;">Columnas Validadas</div>
        <div style="font-size:42px;font-weight:800;color:#5EEAD4;">{len(rules)}</div>
        <div style="font-size:12px;color:#6B7280;margin-top:4px;">con reglas activas</div>
    </div>

</div>

<!-- INFO + BANNER -->
<div class="card" style="display:flex;gap:20px;flex-wrap:wrap;align-items:center;justify-content:space-between;">
    <div>
        <p style="font-size:13px;color:#9CA3AF;margin-bottom:4px;">📁 <strong style="color:var(--text);">{FILE_PATH}</strong></p>
        <p style="font-size:12px;color:#6B7280;">🕐 {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}</p>
    </div>
    <div style="padding:10px 22px;border-radius:8px;font-size:15px;font-weight:700;
        background:{'rgba(34,197,94,0.15)' if is_valid else 'rgba(239,68,68,0.15)'};
        border:1px solid {'rgba(34,197,94,0.4)' if is_valid else 'rgba(239,68,68,0.4)'};
        color:{'#86EFAC' if is_valid else '#FCA5A5'};">
        {"✔ TODOS LOS DATOS CUMPLEN" if is_valid else f"❌ {invalid_rows:,} REGISTROS NO CUMPLEN"}
    </div>
</div>

</div>


<!-- TAB: GRAFICOS -->
<div id="tab-graficos" class="tab-content">

<!-- FILA 1: GAUGE + DONUT + MINI STATS -->
<div style="display:grid;grid-template-columns:220px 220px 1fr;gap:14px;margin-bottom:14px;align-items:start;">

    <div class="card" style="text-align:center;padding:16px 12px;">
        <div style="font-size:11px;color:#9CA3AF;text-transform:uppercase;letter-spacing:.06em;margin-bottom:10px;">Score de Calidad</div>
        <div style="position:relative;display:inline-block;width:160px;">
            <canvas id="gaugeChart" width="160" height="90"></canvas>
            <div style="position:absolute;bottom:2px;left:50%;transform:translateX(-50%);font-size:22px;font-weight:800;white-space:nowrap;
                color:{'#22C55E' if pct_valid==100 else ('#F59E0B' if pct_valid>=80 else '#EF4444')};">{pct_valid}%</div>
        </div>
        <p style="font-size:11px;color:#6B7280;margin-top:6px;">{'Excelente' if pct_valid==100 else ('Aceptable' if pct_valid>=80 else 'Requiere atención')}</p>
    </div>

    <div class="card" style="text-align:center;padding:16px 12px;">
        <div style="font-size:11px;color:#9CA3AF;text-transform:uppercase;letter-spacing:.06em;margin-bottom:10px;">Válidos vs Inválidos</div>
        <canvas id="donutChart" width="160" height="160"></canvas>
    </div>

    <div class="card" style="padding:16px;">
        <div style="font-size:11px;color:#9CA3AF;text-transform:uppercase;letter-spacing:.06em;margin-bottom:14px;">Resumen rápido</div>
        <div style="display:flex;flex-direction:column;gap:10px;">
            <div style="display:flex;justify-content:space-between;align-items:center;padding:8px 12px;border-radius:6px;background:rgba(34,197,94,0.1);border:1px solid rgba(34,197,94,0.25);">
                <span style="font-size:13px;color:#86EFAC;">✔ Registros válidos</span>
                <span style="font-size:16px;font-weight:700;color:#86EFAC;">{valid_rows:,}</span>
            </div>
            <div style="display:flex;justify-content:space-between;align-items:center;padding:8px 12px;border-radius:6px;background:rgba(239,68,68,0.1);border:1px solid rgba(239,68,68,0.25);">
                <span style="font-size:13px;color:#FCA5A5;">✖ Con errores</span>
                <span style="font-size:16px;font-weight:700;color:#FCA5A5;">{invalid_rows:,}</span>
            </div>
            <div style="display:flex;justify-content:space-between;align-items:center;padding:8px 12px;border-radius:6px;background:rgba(99,102,241,0.1);border:1px solid rgba(99,102,241,0.25);">
                <span style="font-size:13px;color:#A5B4FC;">📋 Total registros</span>
                <span style="font-size:16px;font-weight:700;color:#A5B4FC;">{total_rows:,}</span>
            </div>
            <div style="display:flex;justify-content:space-between;align-items:center;padding:8px 12px;border-radius:6px;background:rgba(20,184,166,0.1);border:1px solid rgba(20,184,166,0.25);">
                <span style="font-size:13px;color:#5EEAD4;">⚙ Columnas validadas</span>
                <span style="font-size:16px;font-weight:700;color:#5EEAD4;">{len(rules)}</span>
            </div>
        </div>
    </div>

</div>

<!-- FILA 2: CALIDAD POR COLUMNA + TOP ERRORES -->
<div style="display:grid;grid-template-columns:1fr 1fr;gap:14px;">

    <div class="card" style="padding:16px;">
        <div style="font-size:11px;color:#9CA3AF;text-transform:uppercase;letter-spacing:.06em;margin-bottom:12px;">Calidad por Columna (%)</div>
        <canvas id="colQualityChart"></canvas>
    </div>

    <div class="card" style="padding:16px;">
        <div style="font-size:11px;color:#9CA3AF;text-transform:uppercase;letter-spacing:.06em;margin-bottom:12px;">Top Errores por Columna</div>
        <canvas id="topErrChart"></canvas>
    </div>

</div>

</div>


<!-- TAB: COLUMNAS -->
<div id="tab-columnas" class="tab-content">

<div class="card">
    <h2>📄 Validaciones por columna</h2>
    <p style="color:#9CA3AF;">Resultados estilo Great Expectations</p>
</div>

"""

# GE POR COLUMNA
for exp in expectations_ge:

    icon = "✔" if exp["unexpected_count"] == 0 else "✖"
    color = "#22C55E" if exp["unexpected_count"] == 0 else "#EF4444"

    valid_col   = exp["total"] - exp["unexpected_count"]
    pct_ok      = round((valid_col / exp["total"]) * 100, 1) if exp["total"] else 100
    pct_fail    = round(100 - pct_ok, 1)
    bar_color   = "#22C55E" if pct_ok == 100 else ("#F59E0B" if pct_ok >= 80 else "#EF4444")

    html += f"""
<div class="ge-box">
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;">
        <div class="ge-title">{exp['col']}</div>
        <div style="font-size:22px;color:{color};">{icon}</div>
    </div>

    <!-- BARRA DE CALIDAD -->
    <div style="margin-bottom:14px;">
        <div style="display:flex;justify-content:space-between;font-size:12px;margin-bottom:5px;">
            <span style="color:#9CA3AF;">Calidad de datos</span>
            <span style="font-weight:700;color:{bar_color};">{pct_ok}% válido
                <span style="font-weight:400;color:#6B7280;"> &nbsp;({valid_col} de {exp['total']})</span>
            </span>
        </div>
        <div style="height:8px;border-radius:999px;background:rgba(255,255,255,0.08);overflow:hidden;">
            <div style="height:100%;width:{pct_ok}%;background:{bar_color};border-radius:999px;
                        transition:width .6s ease;box-shadow:0 0 8px {bar_color}55;"></div>
        </div>
        <div style="display:flex;justify-content:space-between;font-size:11px;margin-top:4px;color:#6B7280;">
            <span style="color:{bar_color};">✔ {pct_ok}% correctos</span>
            {f'<span style="color:#EF4444;">✖ {pct_fail}% con errores</span>' if pct_fail > 0 else ''}
        </div>
    </div>

    <table style="border-collapse:separate;border-spacing:0;width:100%;margin-top:14px;">
        <colgroup>
            <col style="width:80px;">
            <col>
            <col style="width:200px;">
        </colgroup>
        <thead>
        <tr>
            <th style="text-align:center;padding:10px 14px;background:rgba(255,255,255,0.06);color:#93C5FD;font-size:12px;font-weight:700;letter-spacing:.05em;border-bottom:2px solid rgba(59,130,246,0.4);border-right:1px solid rgba(255,255,255,0.08);">STATUS</th>
            <th style="text-align:left;padding:10px 18px;background:rgba(255,255,255,0.06);color:#93C5FD;font-size:12px;font-weight:700;letter-spacing:.05em;border-bottom:2px solid rgba(59,130,246,0.4);border-right:1px solid rgba(255,255,255,0.08);">EXPECTATION</th>
            <th style="text-align:center;padding:10px 14px;background:rgba(255,255,255,0.06);color:#93C5FD;font-size:12px;font-weight:700;letter-spacing:.05em;border-bottom:2px solid rgba(59,130,246,0.4);">OBSERVED</th>
        </tr>
        </thead>
        <tbody>
        <tr>
            <td style="text-align:center;padding:14px;font-size:22px;color:{color};border-right:1px solid rgba(255,255,255,0.08);vertical-align:middle;">{icon}</td>
            <td style="padding:14px 18px;border-right:1px solid rgba(255,255,255,0.08);vertical-align:middle;">{exp['expectation']}</td>
            <td style="text-align:center;padding:14px;color:{color};font-weight:700;font-size:15px;vertical-align:middle;">
                {exp['unexpected_pct']}%<br>
                <span style="font-size:12px;font-weight:400;color:#9CA3AF;">({exp['unexpected_count']} de {exp['total']})</span>
            </td>
        </tr>
        </tbody>
    </table>
"""

    if exp["unexpected_count"] > 0:
        html += """
    <details>
        <summary>Mostrar ejemplos...</summary>
        <table style="margin-top:10px;font-size:12px;">
            <tr><th>Index</th><th>Valor</th><th>Failure</th><th>Check</th></tr>
"""
        for s in exp["samples"]:
            html += f"""
            <tr>
                <td>{s['index']}</td>
                <td>{s['value']}</td>
                <td>{s['failure']}</td>
                <td>{s['check']}</td>
            </tr>
"""
        html += """
        </table>
    </details>
"""

    html += "</div>"



# TAB: REGLAS
html += """
</div>
<div id="tab-reglas" class="tab-content">

<div class="card">
    <h2>🧪 Estado de todas las reglas</h2>

    <table id="reglasTable">
        <thead>
            <tr>
                <th>Columna</th>
                <th>Regla</th>
                <th>Estado</th>
            </tr>
        </thead>
        <tbody>
"""

for r in reglas_estado:
    col = "#22C55E" if "PASS" in r["estado"] else "#EF4444"
    html += f"""
    <tr>
        <td>{r["col"]}</td>
        <td>{r["tipo"]}</td>
        <td style="color:{col};font-weight:bold;">{r["estado"]}</td>
    </tr>
"""

html += """
        </tbody>
    </table>
</div>

</div>
"""


# TAB: ERRORES
html += """
<div id="tab-errores" class="tab-content">

<div class="card">
    <h2>❌ Detalle de errores</h2>

    <table id="erroresTable">
        <thead>
            <tr>
                <th>Columna</th>
                <th>Valor inválido</th>
                <th>Regla</th>
            </tr>
        </thead>
        <tbody>
"""

if errors is not None:
    for _, er in errors.iterrows():
        html += f"""
        <tr>
            <td>{er['column']}</td>
            <td>{er['failure_case']}</td>
            <td>{er['check']}</td>
        </tr>
"""

html += """
        </tbody>
    </table>
</div>

</div>
"""


# -----------------------------------------
# SCRIPT DE TABS, TEMA Y GRÁFICOS
# -----------------------------------------
html += f"""
<script>

function exportarPDF() {{
    // Forzar modo claro para impresión profesional
    const wasLight = document.body.classList.contains("light-mode");
    document.body.classList.add("light-mode");
    window.print();
    if (!wasLight) document.body.classList.remove("light-mode");
}}

function openTab(tabId) {{
    document.querySelectorAll(".tab-content").forEach(t => t.classList.remove("active"));
    document.querySelectorAll(".tab-btn").forEach(b => b.classList.remove("active"));
    document.getElementById(tabId).classList.add("active");
    document.getElementById("btn-" + tabId).classList.add("active");
}}

document.addEventListener("DOMContentLoaded", () => {{
    // Tab por defecto
    openTab("tab-resumen");

    // Tema claro/oscuro
    const toggle = document.getElementById("themeToggle");
    if (toggle) {{
        const saved = localStorage.getItem("theme");
        if (saved === "light") {{
            document.body.classList.add("light-mode");
            toggle.checked = true;
        }}
        toggle.addEventListener("change", () => {{
            if (toggle.checked) {{
                document.body.classList.add("light-mode");
                localStorage.setItem("theme","light");
            }} else {{
                document.body.classList.remove("light-mode");
                localStorage.setItem("theme","dark");
            }}
        }});
    }}
}});

// ---- DATOS POR COLUMNA ----
const colLabels  = {json.dumps([e['col'] for e in expectations_ge])};
const colPctOk   = {json.dumps([round((e['total']-e['unexpected_count'])/e['total']*100,1) if e['total'] else 100 for e in expectations_ge])};
const colErrors  = {json.dumps([e['unexpected_count'] for e in expectations_ge])};
const colColors  = colPctOk.map(p => p===100 ? '#22C55E' : p>=80 ? '#F59E0B' : '#EF4444');

// ---- GAUGE ----
new Chart(document.getElementById('gaugeChart'), {{
    type: 'doughnut',
    data: {{
        datasets: [{{
            data: [{pct_valid}, {100-pct_valid}],
            backgroundColor: [
                '{('#22C55E' if pct_valid==100 else '#F59E0B' if pct_valid>=80 else '#EF4444')}',
                'rgba(255,255,255,0.06)'
            ],
            borderWidth: 0,
            borderRadius: 4
        }}]
    }},
    options: {{
        circumference: 180,
        rotation: -90,
        cutout: '72%',
        responsive: false,
        plugins: {{ legend: {{ display:false }}, tooltip: {{ enabled:false }} }}
    }}
}});

// ---- DONUT VÁLIDOS/INVÁLIDOS ----
new Chart(document.getElementById('donutChart'), {{
    type: 'doughnut',
    data: {{
        labels: ['Válidos','Inválidos'],
        datasets: [{{
            data: [{valid_rows},{invalid_rows}],
            backgroundColor: ['#22C55E','#EF4444'],
            borderWidth: 2,
            borderColor: '#0D1117'
        }}]
    }},
    options: {{
        cutout: '60%',
        responsive: false,
        plugins: {{
            legend: {{ position:'bottom', labels: {{ color:'#E5E7EB', font:{{ size:11 }}, boxWidth:12, padding:10 }} }},
            tooltip: {{ callbacks: {{ label: ctx => ` ${{ctx.label}}: ${{ctx.raw.toLocaleString('es-CO')}}` }} }}
        }}
    }}
}});

// ---- CALIDAD POR COLUMNA (horizontal bar) ----
new Chart(document.getElementById('colQualityChart'), {{
    type: 'bar',
    data: {{
        labels: colLabels,
        datasets: [{{
            label: '% Válido',
            data: colPctOk,
            backgroundColor: colColors,
            borderRadius: 5,
            borderSkipped: false
        }}]
    }},
    options: {{
        indexAxis: 'y',
        plugins: {{
            legend: {{ display:false }},
            tooltip: {{ callbacks: {{ label: ctx => ` ${{ctx.raw}}% válido` }} }}
        }},
        scales: {{
            x: {{ min:0, max:100, ticks:{{ color:'#9CA3AF', callback: v=>v+'%' }}, grid:{{ color:'rgba(255,255,255,0.05)' }} }},
            y: {{ ticks:{{ color:'#E5E7EB', font:{{ size:12 }} }}, grid:{{ display:false }} }}
        }}
    }}
}});

// ---- TOP ERRORES ----
const sortedIdx = [...colErrors.keys()].sort((a,b)=>colErrors[b]-colErrors[a]).slice(0,10);
new Chart(document.getElementById('topErrChart'), {{
    type: 'bar',
    data: {{
        labels: sortedIdx.map(i=>colLabels[i]),
        datasets: [{{
            label: 'Errores',
            data: sortedIdx.map(i=>colErrors[i]),
            backgroundColor: '#EF4444',
            borderRadius: 5,
            borderSkipped: false
        }}]
    }},
    options: {{
        indexAxis: 'y',
        plugins: {{
            legend: {{ display:false }},
            tooltip: {{ callbacks: {{ label: ctx => ` ${{ctx.raw.toLocaleString('es-CO')}} registros con error` }} }}
        }},
        scales: {{
            x: {{ ticks:{{ color:'#9CA3AF' }}, grid:{{ color:'rgba(255,255,255,0.05)' }} }},
            y: {{ ticks:{{ color:'#E5E7EB', font:{{ size:12 }} }}, grid:{{ display:false }} }}
        }}
    }}
}});

// DataTables
$(document).ready(function() {{
    $('#erroresTable').DataTable({{ language: {{ url: "https://cdn.datatables.net/plug-ins/1.13.6/i18n/es-ES.json" }} }});
    $('#reglasTable').DataTable({{ language: {{ url: "https://cdn.datatables.net/plug-ins/1.13.6/i18n/es-ES.json" }} }});
}});

</script>

</body>
</html>
"""


# Guardar reporte HTML
with open(REPORT_FILE, "w", encoding="utf-8") as f:
    f.write(html)

# ---------------------------------------------------------
# EXPORTAR A EXCEL (3 HOJAS)
# ---------------------------------------------------------
try:
    with pd.ExcelWriter(EXCEL_EXPORT, engine="openpyxl") as writer:
        # Hoja 1: Resumen
        resumen_df = pd.DataFrame([
            {"Métrica": "Total registros", "Valor": total_rows},
            {"Métrica": "Registros válidos", "Valor": valid_rows},
            {"Métrica": "Registros inválidos", "Valor": invalid_rows},
            {"Métrica": "% válidos", "Valor": pct_valid},
            {"Métrica": "% inválidos", "Valor": pct_invalid},
            {"Métrica": "Archivo", "Valor": FILE_PATH},
            {"Métrica": "Fecha ejecución", "Valor": datetime.now().strftime("%Y-%m-%d %H:%M:%S")},
        ])
        resumen_df.to_excel(writer, sheet_name="Resumen", index=False)

        # Hoja 2: Reglas
        if reglas_estado:
            reglas_df = pd.DataFrame(reglas_estado)
            reglas_df.to_excel(writer, sheet_name="Reglas", index=False)

        # Hoja 3: Errores
        if errors is not None and not errors.empty:
            errors.to_excel(writer, sheet_name="Errores", index=False)

    print("[OK] Resumen Excel generado:", EXCEL_EXPORT)
except Exception as ex:
    print("[WARN] No se pudo generar el Excel:", ex)

print("[OK] Reporte generado:", REPORT_FILE)
if not is_valid:
    print("[FAIL] Errores encontrados:", ERROR_EXPORT)
else:
    print("[OK] Todo valido.")
