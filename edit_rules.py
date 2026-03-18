from flask import Flask, render_template, request, redirect
import json
import pandas as pd
import os
import subprocess
import webbrowser
from generate_rule_ai import generate_rule

app = Flask(__name__)

CSV_FILE = "multas-transito-migration.debt.csv"
RULES_FILE = "rules.json"


# -------------------------------------------------------
# Cargar columnas del CSV
# -------------------------------------------------------
def load_columns():
    df = pd.read_csv(CSV_FILE, sep=",", dtype=str, engine="python", on_bad_lines="skip")
    return list(df.columns)


# -------------------------------------------------------
# Cargar reglas existentes
# -------------------------------------------------------
def load_rules():
    if not os.path.exists(RULES_FILE):
        return {}
    with open(RULES_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


# -------------------------------------------------------
# Guardar reglas
# -------------------------------------------------------
def save_rules(rules):
    with open(RULES_FILE, "w", encoding="utf-8") as f:
        json.dump(rules, f, indent=4, ensure_ascii=False)


# -------------------------------------------------------
# RUTAS WEB
# -------------------------------------------------------
@app.route("/")
def index():
    columns = load_columns()
    rules = load_rules()
    return render_template("rules_editor.html", columns=columns, rules=rules)


@app.route("/save", methods=["POST"])
def save():
    column = request.form["column"]
    natural_rule = request.form["natural_rule"]

    new_rule = generate_rule(column, natural_rule)

    rules = load_rules()
    rules.update(new_rule)

    save_rules(rules)

    return redirect("/")


# -------------------------------------------------------
# ELIMINAR REGLA
# -------------------------------------------------------
@app.route("/delete", methods=["POST"])
def delete():
    column = request.form["column"]
    rules = load_rules()
    rules.pop(column, None)
    save_rules(rules)
    return redirect("/")


# -------------------------------------------------------
# BOTÓN: Ejecutar validate.py
# -------------------------------------------------------
@app.route("/run_validate")
def run_validate():
    try:
        subprocess.run(["python", "validate.py"], check=True)
        return "<h2>✔ Validación ejecutada correctamente.</h2><br><a href='/'>Volver</a>"
    except Exception as e:
        return f"<h2>❌ Error ejecutando validate.py</h2><pre>{e}</pre>"


# -------------------------------------------------------
# BOTÓN: Abrir reporte HTML
# -------------------------------------------------------
@app.route("/open_report")
def open_report():
    report_path = os.path.abspath("reporte_validacion.html")
    webbrowser.open(f"file:///{report_path}")
    return "<h2>📄 Reporte abierto en navegador.</h2><br><a href='/'>Volver</a>"


# -------------------------------------------------------
# INICIAR SERVIDOR
# -------------------------------------------------------
if __name__ == "__main__":
    app.run(debug=True)
