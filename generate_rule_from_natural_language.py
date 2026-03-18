from openai import OpenAI
import json

client = OpenAI(api_key="TU_API_KEY")

def interpretar_regla(columna, texto_regla):
    prompt = f"""
    Eres un generador de reglas de calidad de datos.
    El usuario definió una regla en lenguaje natural para la columna '{columna}'.

    Regla: "{texto_regla}"

    Devuelve únicamente un JSON válido con esta estructura:

    {{
        "{columna}": {{
            "nullable": true/false,
            "regex": "expresión_regular_si_aplica_o_null",
            "description": "texto corto explicando la regla"
        }}
    }}

    Si pide 'solo números', usa regex ^[0-9]+$.
    Si pide 'solo letras', usa ^[A-Za-zÁÉÍÓÚÑáéíóúñ ]+$.
    Si pide 'no nulo', nullable = false.
    """

    response = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[{"role": "user", "content": prompt}]
    )

    return json.loads(response.choices[0].message.content)
