import json
import re
import os

# ------------------------------------------
# CLIENTES IA (se usan si están disponibles)
# ------------------------------------------
try:
    import anthropic
    ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY")
    claude_client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY) if ANTHROPIC_API_KEY else None
except:
    claude_client = None

try:
    from openai import OpenAI
    OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
    openai_client = OpenAI(api_key=OPENAI_API_KEY) if OPENAI_API_KEY else None
except:
    openai_client = None


# ==========================================================
#   PLANTILLA BASE DE REGLA
# ==========================================================
def base_rule(column, text):
    return {
        column: {
            "type": "string",
            "regex": None,
            "nullable": True,
            "unique": False,
            "min_length": None,
            "max_length": None,
            "allowed_values": None,
            "numeric_range": None,
            "date_min": None,
            "date_max": None,
            "business_rule": None,
            "conditional_rule": None,
            "description": text.strip()
        }
    }


# ==========================================================
#   MOTOR LOCAL — reglas por lenguaje natural en español
# ==========================================================
def local_ai_rule(column, text):
    original = text.strip()
    t = text.lower()

    rule = base_rule(column, original)
    r = rule[column]

    # --- NOT NULL ---
    if any(k in t for k in [
        "obligatorio", "obligatoria", "requerido", "requerida",
        "no nulo", "no debe ser nulo", "no puede ser nulo",
        "campo obligatorio", "no debe estar vacío", "no vacio", "no vacío"
    ]):
        r["nullable"] = False

    # --- UNIQUE ---
    if any(k in t for k in ["único", "unico", "no repetir", "no se repite", "sin duplicados"]):
        r["unique"] = True

    # --- SOLO NÚMEROS ---
    if any(k in t for k in [
        "solo números", "solo numeros", "solo digitos", "solo dígitos",
        "numérico", "numerico", "es numerico", "es numérico",
        "solo acepta numeros", "solo valores numericos"
    ]):
        r["regex"] = r"^[0-9]+$"

    # --- SOLO TEXTO ---
    if any(k in t for k in [
        "solo texto", "solo letras", "alfabetico",
        "alfabético", "solo caracteres alfabeticos"
    ]):
        r["regex"] = r"^[A-Za-zÁÉÍÓÚÜÑáéíóúüñ ]+$"

    # Campos típicos de nombre
    if any(k in t for k in ["nombre", "infractor", "persona"]):
        if r["regex"] is None:
            r["regex"] = r"^[A-Za-zÁÉÍÓÚÜÑáéíóúüñ ]+$"

    # --- LONGITUD MÍNIMA ---
    min_len = re.search(r"m[ií]nimo\s*(\d+)", t)
    if min_len:
        r["min_length"] = int(min_len.group(1))

    # --- LONGITUD MÁXIMA ---
    max_len = re.search(r"m[aá]ximo\s*(\d+)", t)
    if max_len:
        r["max_length"] = int(max_len.group(1))

    # "tener X caracteres" → longitud exacta
    exact_len = re.search(r"tener\s*(\d+)\s*car", t)
    if exact_len:
        n = int(exact_len.group(1))
        r["min_length"] = n
        r["max_length"] = n

    # "entre X y Y caracteres"
    range_len = re.search(r"entre\s*(\d+)\s*(?:y|-|a)\s*(\d+)\s*car", t)
    if range_len:
        r["min_length"] = int(range_len.group(1))
        r["max_length"] = int(range_len.group(2))

    # --- EMAIL ---
    if any(k in t for k in ["correo", "email", "@"]):
        r["regex"] = r"^[\w\.-]+@[\w\.-]+\.\w{2,}$"

    # --- FECHA (YYYY-MM-DD) ---
    if any(k in t for k in ["fecha", "aaaa-mm-dd", "yyyy-mm-dd", "fecha válida", "fecha valida"]):
        r["regex"] = r"^\d{4}-\d{2}-\d{2}$"

    # --- FECHA MÍNIMA: "posterior a YYYY-MM-DD" / "desde YYYY-MM-DD" ---
    date_min = re.search(
        r"(?:posterior a|desde|mayor a|después de|despues de|a partir de)\s*(\d{4}-\d{2}-\d{2})", t
    )
    if date_min:
        r["date_min"] = date_min.group(1)
        if r["regex"] is None:
            r["regex"] = r"^\d{4}-\d{2}-\d{2}$"

    # --- FECHA MÁXIMA: "anterior a YYYY-MM-DD" / "hasta YYYY-MM-DD" ---
    date_max = re.search(
        r"(?:anterior a|hasta|menor a|antes de)\s*(\d{4}-\d{2}-\d{2})", t
    )
    if date_max:
        r["date_max"] = date_max.group(1)
        if r["regex"] is None:
            r["regex"] = r"^\d{4}-\d{2}-\d{2}$"

    # --- RANGO NUMÉRICO: "entre X y Y" / "valor entre X y Y" ---
    num_range = re.search(r"(?:valor\s+)?entre\s*(\d+(?:\.\d+)?)\s*(?:y|-|a)\s*(\d+(?:\.\d+)?)", t)
    if num_range and "car" not in t[num_range.start():num_range.end()+10]:
        r["numeric_range"] = [float(num_range.group(1)), float(num_range.group(2))]

    # "mayor a X" / "mayor que X"
    num_min = re.search(r"(?:mayor\s+(?:a|que)|superior\s+a|al menos)\s*(\d+(?:\.\d+)?)", t)
    if num_min:
        val = float(num_min.group(1))
        r["numeric_range"] = [val, r["numeric_range"][1] if r.get("numeric_range") else None]

    # "menor a X" / "menor que X"
    num_max = re.search(r"(?:menor\s+(?:a|que)|inferior\s+a|como m[aá]ximo)\s*(\d+(?:\.\d+)?)", t)
    if num_max:
        val = float(num_max.group(1))
        prev_min = r["numeric_range"][0] if r.get("numeric_range") else None
        r["numeric_range"] = [prev_min, val]

    # --- SET DE VALORES ---
    set_values = re.search(r"set\s*=\s*\[(.*?)\]", t)
    if set_values:
        r["allowed_values"] = [v.strip(" '\"") for v in set_values.group(1).split(",")]

    # "puede ser X, Y o Z" / "valores: X, Y, Z"
    valores_pattern = re.search(
        r"(?:puede ser|valores?[:\s]+|solo permite?[:\s]+)([\w\s,\"'áéíóúüñÁÉÍÓÚÜÑ]+?)(?:\.|$)", t
    )
    if valores_pattern and r["allowed_values"] is None:
        raw = valores_pattern.group(1)
        valores = [v.strip(" '\"") for v in re.split(r",| o | y ", raw) if v.strip()]
        if len(valores) >= 2:
            r["allowed_values"] = valores

    # --- REGLA CONDICIONAL: "si COLUMNA = VALOR, ..." ---
    cond = re.search(r"si\s+(\w+)\s*[=:]\s*[\"']?(\w+)[\"']?,?\s*(.+)", t)
    if cond:
        r["conditional_rule"] = {
            "if_column": cond.group(1),
            "if_value": cond.group(2),
            "then": cond.group(3).strip()
        }

    # --- REGEX EXPLÍCITO (prioridad máxima) ---
    regex_explicit = re.search(r"regex[: ]+\s*([^\s]+)", original, flags=re.IGNORECASE)
    if regex_explicit:
        r["regex"] = regex_explicit.group(1).strip()

    return rule


# ==========================================================
#   CLAUDE (si existe API key de Anthropic)
# ==========================================================
def claude_ai_rule(column, text):
    prompt = f"""Convierte esta regla de calidad de datos en JSON. Responde SOLO el JSON, sin explicaciones.

Columna: "{column}"
Regla en lenguaje natural: "{text}"

Formato exacto a devolver:
{{
    "{column}": {{
        "type": "string",
        "regex": null,
        "nullable": true,
        "unique": false,
        "min_length": null,
        "max_length": null,
        "allowed_values": null,
        "numeric_range": null,
        "date_min": null,
        "date_max": null,
        "business_rule": null,
        "conditional_rule": null,
        "description": "{text}"
    }}
}}

Instrucciones:
- Si pide "obligatorio" o "no nulo": nullable = false
- Si pide "único": unique = true
- Si pide "solo números": regex = "^[0-9]+$"
- Si pide "solo letras": regex = "^[A-Za-zÁÉÍÓÚÜÑáéíóúüñ ]+$"
- Si pide "correo/email": regex = "^[\\w\\.-]+@[\\w\\.-]+\\.\\w{{2,}}$"
- Si pide "fecha": regex = "^\\d{{4}}-\\d{{2}}-\\d{{2}}$"
- Si pide rango numérico "entre X y Y": numeric_range = [X, Y]
- Si pide fecha mínima "posterior a YYYY-MM-DD": date_min = "YYYY-MM-DD"
- Si pide fecha máxima "anterior a YYYY-MM-DD": date_max = "YYYY-MM-DD"
- Si pide regla condicional "si columna = valor, ...": conditional_rule = {{"if_column": "...", "if_value": "...", "then": "..."}}
- Si pide valores permitidos: allowed_values = ["val1", "val2"]"""

    message = claude_client.messages.create(
        model="claude-haiku-4-5-20251001",
        max_tokens=1024,
        messages=[{"role": "user", "content": prompt}]
    )

    raw = message.content[0].text.strip()
    raw = re.sub(r"^```(?:json)?", "", raw).strip()
    raw = re.sub(r"```$", "", raw).strip()
    return json.loads(raw)


# ==========================================================
#   GPT (si existe API key de OpenAI)
# ==========================================================
def gpt_ai_rule(column, text):
    prompt = f"""Convierte esta regla en JSON siguiendo exactamente este formato:

    {{
        "{column}": {{
            "type": "string",
            "regex": null,
            "nullable": true,
            "unique": false,
            "min_length": null,
            "max_length": null,
            "allowed_values": null,
            "numeric_range": null,
            "date_min": null,
            "date_max": null,
            "business_rule": null,
            "conditional_rule": null,
            "description": "{text}"
        }}
    }}

    No agregues nada adicional. Responde SOLO JSON válido.
    Si pide rango numérico "entre X y Y": numeric_range = [X, Y]
    Si pide fecha mínima "posterior a YYYY-MM-DD": date_min = "YYYY-MM-DD"
    Si pide fecha máxima "anterior a YYYY-MM-DD": date_max = "YYYY-MM-DD"
    Si pide regla condicional "si columna = valor, ...": conditional_rule = {{"if_column": "...", "if_value": "...", "then": "..."}}
    Regla: "{text}"
    """

    response = openai_client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[{"role": "user", "content": prompt}],
        temperature=0
    )

    return json.loads(response.choices[0].message.content)


# ==========================================================
#   MOTOR HÍBRIDO — Claude > GPT > Local
# ==========================================================
def generate_rule(column, text):
    if claude_client:
        try:
            return claude_ai_rule(column, text)
        except Exception as e:
            print(f"[Claude] Error: {e}")

    if openai_client:
        try:
            return gpt_ai_rule(column, text)
        except Exception as e:
            print(f"[GPT] Error: {e}")

    return local_ai_rule(column, text)
