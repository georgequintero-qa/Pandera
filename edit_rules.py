from flask import Flask, render_template, request, redirect, jsonify, send_file
from werkzeug.utils import secure_filename
import json
import pandas as pd
import os
import glob
import subprocess
from generate_rule_ai import generate_rule

app = Flask(__name__)

CONFIG_FILE = "config.json"
RULES_FILE  = "rules.json"


# -------------------------------------------------------
# Config: archivo activo
# -------------------------------------------------------
def load_config():
    if not os.path.exists(CONFIG_FILE):
        return {"active_file": ""}
    with open(CONFIG_FILE, encoding="utf-8") as f:
        return json.load(f)

def save_config(cfg):
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=4, ensure_ascii=False)

def get_active_file():
    return load_config().get("active_file", "")

def read_csv_any_encoding(path, **kwargs):
    """Intenta leer el CSV con UTF-8, Latin-1 y cp1252 antes de fallar."""
    for enc in ("utf-8", "utf-8-sig", "latin-1", "cp1252", "iso-8859-1"):
        try:
            return pd.read_csv(path, sep=",", dtype=str, engine="python",
                               encoding=enc, on_bad_lines="skip", **kwargs)
        except UnicodeDecodeError:
            continue
    raise ValueError(f"No se pudo leer '{path}' con ninguna codificación conocida.")


def list_data_files():
    """Devuelve todos los CSV y Excel del directorio, excluyendo reportes/errores."""
    exclude = {"reporte_validacion.xlsx", "errores_validacion.csv"}
    files = []
    for pattern in ("*.csv", "*.xlsx"):
        for f in glob.glob(pattern):
            if f not in exclude:
                files.append(f)
    return sorted(files)


# -------------------------------------------------------
# Cargar columnas del archivo activo
# -------------------------------------------------------
def load_columns():
    path = get_active_file()
    if not path or not os.path.exists(path):
        return []
    try:
        if path.endswith(".xlsx"):
            df = pd.read_excel(path, dtype=str)
        else:
            df = read_csv_any_encoding(path)
        return list(df.columns)
    except Exception:
        return []


# -------------------------------------------------------
# Reglas — estructura por archivo: { "file.csv": { col: rule, ... } }
# -------------------------------------------------------
def _load_all_rules():
    if not os.path.exists(RULES_FILE):
        return {}
    with open(RULES_FILE, "r", encoding="utf-8") as f:
        return json.load(f)

def _save_all_rules(all_rules):
    with open(RULES_FILE, "w", encoding="utf-8") as f:
        json.dump(all_rules, f, indent=4, ensure_ascii=False)

def _migrate_if_needed():
    """Si rules.json tiene el formato plano antiguo, lo migra al nuevo."""
    if not os.path.exists(RULES_FILE):
        return
    with open(RULES_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not data:
        return
    first_val = next(iter(data.values()))
    if isinstance(first_val, dict) and "type" in first_val:
        active = get_active_file() or "default"
        _save_all_rules({active: data})

_migrate_if_needed()

def load_rules():
    active = get_active_file()
    if not active:
        return {}
    return _load_all_rules().get(active, {})

def save_rules(rules):
    active = get_active_file()
    if not active:
        return
    all_rules = _load_all_rules()
    all_rules[active] = rules
    _save_all_rules(all_rules)


# -------------------------------------------------------
# RUTAS WEB
# -------------------------------------------------------
@app.route("/")
def index():
    columns    = load_columns()
    rules      = load_rules()
    data_files = list_data_files()
    active     = get_active_file()
    return render_template("rules_editor.html",
                           columns=columns,
                           rules=rules,
                           data_files=data_files,
                           active_file=active)


@app.route("/set_file", methods=["POST"])
def set_file():
    cfg = load_config()
    cfg["active_file"] = request.form["active_file"]
    save_config(cfg)
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify({"ok": True})
    return redirect("/")


@app.route("/save", methods=["POST"])
def save():
    column       = request.form["column"]
    natural_rule = request.form["natural_rule"]
    new_rule     = generate_rule(column, natural_rule)
    new_col      = new_rule[column]
    rules        = load_rules()

    if column not in rules:
        # Columna nueva — guardar directamente
        rules[column] = new_col
        save_rules(rules)
        return redirect("/")

    existing = rules[column]

    # Comparar ignorando el campo description
    def _comparable(r):
        return {k: v for k, v in r.items() if k != "description"}

    if _comparable(existing) == _comparable(new_col):
        # Regla idéntica — no hacer nada
        return redirect("/?msg=duplicate")

    # Regla diferente — combinar campos no-nulos / no-default del nuevo
    merged = dict(existing)
    NONE_FIELDS = {"regex", "min_length", "max_length", "allowed_values",
                   "numeric_range", "date_min", "date_max", "business_rule", "conditional_rule"}

    for key, val in new_col.items():
        if key == "description":
            old_desc = merged.get("description", "") or ""
            new_desc = val or ""
            if new_desc and new_desc not in old_desc:
                merged["description"] = (old_desc + " | " + new_desc).strip(" | ")
        elif key in NONE_FIELDS and val is not None:
            merged[key] = val
        elif key == "nullable" and val is False:
            merged["nullable"] = False
        elif key == "unique" and val is True:
            merged["unique"] = True

    rules[column] = merged
    save_rules(rules)
    return redirect("/?msg=merged")


@app.route("/delete", methods=["POST"])
def delete():
    column = request.form["column"]
    rules  = load_rules()
    rules.pop(column, None)
    save_rules(rules)
    return redirect("/")


@app.route("/run_validate_ajax")
def run_validate_ajax():
    result = subprocess.run(
        ["python", "validate.py"],
        capture_output=True, text=True,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"}
    )
    if result.returncode == 0:
        return jsonify({"ok": True})
    else:
        return jsonify({"ok": False, "error": result.stderr or result.stdout})


@app.route("/columns")
def get_columns():
    return jsonify({"columns": load_columns()})


@app.route("/preview")
def preview():
    path = get_active_file()
    if not path or not os.path.exists(path):
        return jsonify({"error": "No hay archivo activo o no existe."})
    try:
        if path.endswith(".xlsx"):
            df_full = pd.read_excel(path, dtype=str)
        else:
            df_full = read_csv_any_encoding(path)
        total = len(df_full)
        df    = df_full.head(10).fillna("")
        return jsonify({
            "columns": list(df.columns),
            "rows":    df.values.tolist(),
            "total":   total
        })
    except Exception as e:
        return jsonify({"error": str(e)})


@app.route("/data")
def get_data():
    path = get_active_file()
    if not path or not os.path.exists(path):
        return jsonify({"error": "No hay archivo activo o no existe."})
    try:
        if path.endswith(".xlsx"):
            df = pd.read_excel(path, dtype=str)
        else:
            df = read_csv_any_encoding(path)
        df = df.fillna("")
        return jsonify({
            "columns": list(df.columns),
            "rows": df.values.tolist()
        })
    except Exception as e:
        return jsonify({"error": str(e)})


@app.route("/save_data", methods=["POST"])
def save_data():
    data    = request.get_json()
    columns = data.get("columns", [])
    rows    = data.get("rows", [])
    path    = get_active_file()
    if not path:
        return jsonify({"ok": False, "error": "No hay archivo activo."})
    try:
        df = pd.DataFrame(rows, columns=columns)
        if path.endswith(".xlsx"):
            df.to_excel(path, index=False)
        else:
            df.to_csv(path, index=False, encoding="utf-8-sig")
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)})


@app.route("/upload", methods=["POST"])
def upload():
    f = request.files.get("file")
    if not f or f.filename == "":
        return jsonify({"ok": False, "error": "No se recibió ningún archivo."})
    name = secure_filename(f.filename)
    if not (name.endswith(".csv") or name.endswith(".xlsx")):
        return jsonify({"ok": False, "error": "Solo se permiten archivos CSV o Excel (.xlsx)."})
    f.save(name)
    # Activar automáticamente el archivo subido
    cfg = load_config()
    cfg["active_file"] = name
    save_config(cfg)
    return jsonify({"ok": True, "filename": name})


@app.route("/report")
def open_report():
    return send_file(os.path.abspath("reporte_validacion.html"))


if __name__ == "__main__":
    app.run(debug=True, use_reloader=False)
