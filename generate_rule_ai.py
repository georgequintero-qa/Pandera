import json
import re
import os

# ------------------------------------------
# GPT opcional (se usa si está disponible)
# ------------------------------------------
try:
    from openai import OpenAI
    OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
    client = OpenAI(api_key=OPENAI_API_KEY) if OPENAI_API_KEY else None
except:
    client = None


# ==========================================================
#   🚀 MOTOR LOCAL — FORMATO OFICIAL + REGLAS INTELIGENTES
# ==========================================================
def local_ai_rule(column, text):
    original = text.strip()
    text = text.lower()

    # ---------------------------------------------------------
    # PLANTILLA OFICIAL DE REGLAS (ESTÁNDAR PARA rules.json)
    # ---------------------------------------------------------
    rule = {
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
            "description": original
        }
    }

    # ======================================================
    # 1. NOT NULL
    # ======================================================
    if any(k in text for k in [
        "obligatorio", "obligatoria", "requerido", "requerida",
        "no nulo", "no debe ser nulo", "no puede ser nulo",
        "campo obligatorio", "no debe estar vacío", "no vacio"
    ]):
        rule[column]["nullable"] = False

    # ======================================================
    # 2. UNIQUE
    # ======================================================
    if "único" in text or "unico" in text:
        rule[column]["unique"] = True

    # ======================================================
    # 3. SOLO NÚMEROS
    # ======================================================
    if any(k in text for k in [
        "solo números", "solo numeros", "solo digitos", "solo dígitos",
        "numérico", "numerico", "es numerico", "es numérico",
        "solo acepta numeros", "solo valores numericos"
    ]):
        rule[column]["regex"] = r"^[0-9]+$"

    # ======================================================
    # 4. SOLO TEXTO
    # ======================================================
    if any(k in text for k in [
        "solo texto", "solo letras", "alfabetico",
        "alfabético", "solo caracteres alfabeticos"
    ]):
        rule[column]["regex"] = r"^[A-Za-zÁÉÍÓÚÜÑáéíóúüñ ]+$"

    # Campos típicos de texto (nombres)
    if any(k in text for k in ["nombre", "infractor", "persona"]):
        if rule[column]["regex"] is None:
            rule[column]["regex"] = r"^[A-Za-zÁÉÍÓÚÜÑáéíóúüñ ]+$"

    # ======================================================
    # 5. LONGITUD (mínimo / máximo)
    # ======================================================
    min_len = re.search(r"mínimo\s*(\d+)", text)
    if min_len:
        rule[column]["min_length"] = int(min_len.group(1))

    max_len = re.search(r"máximo\s*(\d+)", text)
    if max_len:
        rule[column]["max_length"] = int(max_len.group(1))

    # "tener 7 caracteres"
    exact_len = re.search(r"tener\s*(\d+)\s*car", text)
    if exact_len:
        n = int(exact_len.group(1))
        rule[column]["min_length"] = n
        rule[column]["max_length"] = n

    # "entre 5 y 10 caracteres"
    range_len = re.search(r"entre\s*(\d+)\s*(y|-|a)\s*(\d+)\s*car", text)
    if range_len:
        rule[column]["min_length"] = int(range_len.group(1))
        rule[column]["max_length"] = int(range_len.group(3))

    # ======================================================
    # 6. EMAIL
    # ======================================================
    if "correo" in text or "email" in text or "@" in original:
        rule[column]["regex"] = r"^[\w\.-]+@[\w\.-]+\.\w{2,}$"

    # ======================================================
    # 7. FECHA (YYYY-MM-DD)
    # ======================================================
    if any(k in text for k in [
        "fecha", "aaaa-mm-dd", "yyyy-mm-dd", "fecha válida", "fecha valida"
    ]):
        rule[column]["regex"] = r"^\d{4}-\d{2}-\d{2}$"

    # ======================================================
    # 8. SET DE VALORES
    # ======================================================
    set_values = re.search(r"set\s*=\s*\[(.*?)\]", text)
    if set_values:
        valores = [v.strip(" '\"") for v in set_values.group(1).split(",")]
        rule[column]["allowed_values"] = valores

    # ======================================================
    # 9. REGEX explícito del usuario (prioridad máxima)
    # ======================================================
    regex_explicit = re.search(r"regex[: ]+\s*([^\s]+)", original, flags=re.IGNORECASE)
    if regex_explicit:
        rule[column]["regex"] = regex_explicit.group(1).strip()

    return rule



# ==========================================================
#   🚀 GPT (si existe API)
# ==========================================================
def gpt_ai_rule(column, text):
    prompt = f"""
    Convierte esta regla en JSON siguiendo exactamente este formato:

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

    No agregues nada adicional.
    Responde SOLO JSON válido.
    """

    response = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[{"role": "user", "content": prompt}],
        temperature=0
    )

    return json.loads(response.choices[0].message.content)



# ==========================================================
#   🚀 MOTOR HÍBRIDO — GPT si existe, si no LOCAL
# ==========================================================
def generate_rule(column, text):
    if client:
        try:
            return gpt_ai_rule(column, text)
        except:
            pass

    return local_ai_rule(column, text)
