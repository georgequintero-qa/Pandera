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
LOGO_PATH = "./assets/logo.png"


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
        "description": rule.get("description", "Regla aplicada."),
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
    body {{
        background: #FFFFFF;
        color: #111827;
        -webkit-print-color-adjust: exact;
        print-color-adjust: exact;
    }}
    #themeToggleContainer {{
        display: none;
    }}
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
        <button class="btn-pdf" onclick="window.print()">📄 Exportar PDF</button>
        {('<img src="data:image/png;base64,' + logo_base64 + '" height="50">') if logo_base64 else ""}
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

<div class="card">
    <h2>Información general</h2>
    <p><strong>Archivo validado:</strong> {FILE_PATH}</p>
    <p><strong>Fecha:</strong> {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}</p>
    <p><strong>Total registros:</strong> {total_rows}</p>
</div>

<div class="card {'success' if is_valid else 'error'}" style="text-align:center;font-size:18px;">
    {"✔ VALIDACIÓN COMPLETADA — Todos los datos cumplen." if is_valid else f"❌ VALIDACIÓN FALLÓ — {invalid_rows} registros no cumplen las reglas."}
</div>

</div>


<!-- TAB: GRAFICOS -->
<div id="tab-graficos" class="tab-content">

<div class="card">
    <h2>📊 Resumen gráfico</h2>

    <div style="display:flex;gap:50px;flex-wrap:wrap;align-items:center;justify-content:center;">

        <canvas id="donutChart" width="250" height="250"></canvas>

        <div class="card" style="min-width:230px;max-width:260px;margin:0;">
            <h3>Resumen numérico</h3>
            <p>✔ Válidos: {valid_rows} ({pct_valid}%)</p>
            <p>❌ Inválidos: {invalid_rows} ({pct_invalid}%)</p>
            <p>Total: {total_rows}</p>
        </div>

        <canvas id="barChart" width="300" height="250"></canvas>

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

    html += f"""
<div class="ge-box">
    <div style="display:flex;justify-content:space-between;">
        <div class="ge-title">{exp['col']}</div>
        <div style="font-size:22px;color:{color};">{icon}</div>
    </div>

    <table>
        <tr>
            <th>Status</th>
            <th>Expectation</th>
            <th>Observed</th>
        </tr>
        <tr>
            <td style="color:{color};font-weight:bold;text-align:center;">{icon}</td>
            <td>{exp['description']}</td>
            <td style="color:{color};font-weight:bold;">
                {exp['unexpected_pct']}% ({exp['unexpected_count']} de {exp['total']})
            </td>
        </tr>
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

// Gráficos
new Chart(document.getElementById('donutChart'), {{
    type: 'doughnut',
    data: {{
        labels: ['Válidos','Inválidos'],
        datasets: [{{
            data: [{valid_rows},{invalid_rows}],
            backgroundColor: ['#22C55E','#EF4444']
        }}]
    }},
    options: {{
        cutout: '55%',
        plugins: {{ legend: {{ labels: {{ color:'white' }} }} }}
    }}
}});

new Chart(document.getElementById('barChart'), {{
    type: 'bar',
    data: {{
        labels: ['Válidos','Inválidos'],
        datasets: [{{
            data: [{valid_rows},{invalid_rows}],
            backgroundColor: ['#3B82F6','#EF4444']
        }}]
    }},
    options: {{
        plugins: {{ legend: {{ display:false }} }},
        scales: {{
            x: {{ ticks: {{ color:'white' }} }},
            y: {{ ticks: {{ color:'white' }} }}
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
