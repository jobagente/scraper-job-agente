import json
import os
import time
from typing import List
import gspread
import requests
from google.oauth2.service_account import Credentials
from google import genai
from google.genai import types

from config_taxonomy import (
    BASEROW_POSIZIONI_TARGET,
    BASEROW_REGIONI,
    BASEROW_SETTORI,
    PROVINCIA_TO_REGIONE,
    SHEET_HEADERS,
    compute_uid,
    normalize_email,
    normalize_italian_phone,
    normalize_linkedin_url,
    to_upper_clean,
    today_iso,
)


class GeminiKeyPool:
    def __init__(self):
        raw_keys = os.getenv("GEMINI_API_KEY", "")
        self.keys = [k.strip() for k in raw_keys.split(",") if k.strip()]
        if not self.keys:
            raise ValueError("Variabile GEMINI_API_KEY mancante o vuota.")
        self.idx = 0
        self.model = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
        self.fallback_model = os.getenv("GEMINI_FALLBACK_MODEL", "").strip()

    def _call_model(self, client: genai.Client, model_name: str, prompt: str, response_schema: dict) -> dict:
        cfg = types.GenerateContentConfig(
            temperature=0.1,
            response_mime_type="application/json",
            response_schema=response_schema,
        )
        try:
            resp = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config=cfg,
            )
        except Exception as inner_err:
            err_str = str(inner_err)
            if "400" in err_str or "INVALID_ARGUMENT" in err_str:
                resp = client.models.generate_content(
                    model=model_name,
                    contents=prompt + "\nRispondi SOLO con JSON valido.",
                    config=types.GenerateContentConfig(
                        temperature=0.1,
                        response_mime_type="application/json",
                    ),
                )
            else:
                raise inner_err
        return json.loads(resp.text)

    def generate_json(self, prompt: str, response_schema: dict) -> dict:
        last_err = None
        max_attempts = max(len(self.keys) * 3, 6)
        models_to_try = [self.model] + (
            [self.fallback_model]
            if self.fallback_model and self.fallback_model != self.model
            else []
        )

        for attempt in range(max_attempts):
            key = self.keys[self.idx % len(self.keys)]
            self.idx += 1
            client = genai.Client(api_key=key)

            for model_name in models_to_try:
                try:
                    return self._call_model(client, model_name, prompt, response_schema)
                except Exception as e:
                    last_err = e
                    err_str = str(e)
                    is_transient = any(
                        code in err_str
                        for code in ("503", "UNAVAILABLE", "429", "RESOURCE_EXHAUSTED")
                    )
                    if not is_transient and model_name == self.model:
                        break

            sleep_s = min(2 ** min(attempt, 4), 20) + (attempt % 3) * 0.7
            time.sleep(sleep_s)

        raise RuntimeError(f"Pool chiavi Gemini esaurito o in errore: {last_err}")


EXTRACTION_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "is_target_b2b_piva": {"type": "BOOLEAN"},
        "discard_reason": {"type": "STRING"},
        "cognome": {"type": "STRING"},
        "nome": {"type": "STRING"},
        "posizione": {"type": "STRING"},
        "settori": {"type": "ARRAY", "items": {"type": "STRING"}},
        "citta": {"type": "STRING"},
        "provincia": {"type": "STRING"},
        "regione": {"type": "STRING"},
        "telefono_raw": {"type": "STRING"},
        "email_raw": {"type": "STRING"},
        "sintesi_note": {"type": "STRING"},
    },
    "required": [
        "is_target_b2b_piva", "discard_reason", "cognome", "nome",
        "posizione", "settori", "citta", "provincia", "regione",
        "telefono_raw", "email_raw", "sintesi_note",
    ],
}


def build_classification_prompt(title: str, snippet: str, url: str, extra_text: str = "") -> str:
    return f"""Sei un selezionatore senior specializzato in Agenti di Commercio B2B in Italia.
Valuta il profilo seguente e stabilisci se è una persona fisica che opera come venditore autonomo B2B con Partita IVA:
- IN TARGET (is_target_b2b_piva = true): Agente di commercio Enasarco, Plurimandatario, Monomandatario, Procacciatore d'affari B2B, Titolare/Socio di Agenzia di rappresentanza.
- FUORI TARGET (is_target_b2b_piva = false): Dipendenti puri senza P.IVA, addetti vendita negozio/retail/GDO/showroom, operatori call center/telemarketing, incaricati MLM/network marketing/porta a porta B2C, pagine aziendali o annunci di offerta lavoro.

REGOLE RIGOROSE DI COMPILAZIONE (TUTTO IN MAIUSCOLO):
1. "cognome" e "nome": solo nome e cognome reali della persona in MAIUSCOLO (rimuovi titoli come DOTT., RAG., AGENTE).
2. "posizione": scegli ESCLUSIVAMENTE UNO tra {json.dumps(BASEROW_POSIZIONI_TARGET)}.
3. "settori": scegli da 0 a 3 settori ESCLUSIVAMENTE da questa lista chiusa:
{json.dumps(BASEROW_SETTORI)}
Non inventare etichette fuori lista.
4. "provincia": sigla italiana a 2 lettere in MAIUSCOLO (es. MI, VA, TO, BO, RM, NA, BA) oppure stringa vuota.
5. "regione": scegli ESCLUSIVAMENTE UNO tra {json.dumps(BASEROW_REGIONI)} oppure stringa vuota.
6. "telefono_raw" / "email_raw": estrai solo contatti reali presenti nel testo (NON inserire numeri di Partita IVA a 11 cifre come telefono).
7. "sintesi_note": sintesi fattuale in MAIUSCOLO (max 220 caratteri: zone coperte, canali/prodotti trattati, inquadramento).

DATI DA ANALIZZARE:
URL: {url}
TITOLO: {title}
SNIPPET: {snippet}
TESTO DOCUMENTO: {extra_text[:6500]}
"""


ROTATING_QUERY_POOL = [
    'site:it.linkedin.com/in ("agente di commercio" OR "agente enasarco") ("plurimandatario" OR "monomandatario") ("Lombardia" OR "Milano" OR "Brescia" OR "Bergamo" OR "Varese" OR "Monza") -HR -recruiter -CEO -CFO -COO -"direttore generale" -"project manager" -biologo -geologo -psicologo -progettista -dipendente',
    'site:it.linkedin.com/in ("agente di commercio" OR "plurimandatario" OR "enasarco") ("Piemonte" OR "Torino" OR "Novara" OR "Cuneo" OR "Alessandria" OR "Liguria" OR "Genova") -HR -recruiter -CEO -CFO -COO -"direttore generale" -"project manager" -biologo -geologo -psicologo -progettista -dipendente',
    'site:it.linkedin.com/in ("agente di commercio" OR "agente enasarco") ("Veneto" OR "Padova" OR "Verona" OR "Treviso" OR "Vicenza" OR "Venezia" OR "Friuli" OR "Trentino") -HR -recruiter -CEO -CFO -COO -"direttore generale" -"project manager" -biologo -geologo -psicologo -progettista -dipendente',
    'site:it.linkedin.com/in ("agente di commercio" OR "plurimandatario" OR "monomandatario") ("Emilia Romagna" OR "Bologna" OR "Modena" OR "Parma" OR "Reggio Emilia" OR "Rimini") -HR -recruiter -CEO -CFO -COO -"direttore generale" -"project manager" -biologo -geologo -psicologo -progettista -dipendente',
    'site:it.linkedin.com/in ("agente di commercio" OR "agente enasarco" OR "plurimandatario") ("Toscana" OR "Firenze" OR "Prato" OR "Pisa" OR "Umbria" OR "Perugia" OR "Marche" OR "Ancona") -HR -recruiter -CEO -CFO -COO -"direttore generale" -"project manager" -biologo -geologo -psicologo -progettista -dipendente',
    'site:it.linkedin.com/in ("agente di commercio" OR "agente enasarco" OR "plurimandatario") ("Lazio" OR "Roma" OR "Latina" OR "Frosinone" OR "Abruzzo" OR "Pescara") -HR -recruiter -CEO -CFO -COO -"direttore generale" -"project manager" -biologo -geologo -psicologo -progettista -dipendente',
    'site:it.linkedin.com/in ("agente di commercio" OR "agente enasarco" OR "plurimandatario") ("Campania" OR "Napoli" OR "Salerno" OR "Puglia" OR "Bari" OR "Lecce" OR "Calabria") -HR -recruiter -CEO -CFO -COO -"direttore generale" -"project manager" -biologo -geologo -psicologo -progettista -dipendente',
    'site:it.linkedin.com/in ("agente di commercio" OR "agente enasarco" OR "plurimandatario") ("Sicilia" OR "Palermo" OR "Catania" OR "Sardegna" OR "Cagliari") -HR -recruiter -CEO -CFO -COO -"direttore generale" -"project manager" -biologo -geologo -psicologo -progettista -dipendente',
    'site:it.linkedin.com/in ("agente di commercio" OR "plurimandatario" OR "enasarco") ("arredamento" OR "illuminazione" OR "design" OR "abbigliamento" OR "ottica" OR "accessori") -HR -recruiter -CEO -CFO -COO -"direttore generale" -"project manager" -biologo -geologo -psicologo -progettista -dipendente',
    'site:it.linkedin.com/in ("procacciatore d\'affari" OR "agenzia di rappresentanza") ("partita iva" OR "enasarco" OR "B2B") ("telecomunicazioni" OR "utilities" OR "energia" OR "IT" OR "sicurezza") -HR -recruiter -CEO -CFO -COO -"direttore generale" -"project manager" -biologo -geologo -psicologo -progettista -dipendente',
    'filetype:pdf ("curriculum vitae" OR "cv") ("agente di commercio" OR "enasarco") ("plurimandatario" OR "monomandatario") ("@gmail.com" OR "@libero.it" OR "+39" OR "cellulare") -bando -facsimile',
    'filetype:pdf ("curriculum" OR "cv") ("agente plurimandatario" OR "agente enasarco" OR "procacciatore") ("partita iva" OR "p.iva") -concorso -modulo -facsimile',
    'site:it.linkedin.com/in ("agente di commercio" OR "plurimandatario" OR "enasarco") ("@gmail.com" OR "@libero.it" OR "@hotmail" OR "+39 3" OR "cell.") -HR -recruiter -CEO -CFO -COO -"direttore generale" -"project manager" -biologo -geologo -psicologo -progettista -dipendente',
]


def serper_search(query: str, num: int = 10, page: int = 1) -> List[dict]:
    api_key = os.getenv("SERPER_API_KEY")
    if not api_key:
        raise ValueError("SERPER_API_KEY mancante.")
    resp = requests.post(
        "https://google.serper.dev/search",
        headers={"X-API-KEY": api_key, "Content-Type": "application/json"},
        json={"q": query, "gl": "it", "hl": "it", "num": num, "page": page},
        timeout=25,
    )
    resp.raise_for_status()
    return resp.json().get("organic", [])


def get_staging_worksheet():
    creds_json = json.loads(os.environ["GCP_CREDENTIALS"])
    scopes = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]
    creds = Credentials.from_service_account_info(creds_json, scopes=scopes)
    gc = gspread.authorize(creds)
    sh = gc.open_by_key(os.environ["STAGING_SHEET_ID"])
    tab_name = os.getenv("STAGING_TAB_NAME", "Staging_Agenti")
    try:
        ws = sh.worksheet(tab_name)
    except gspread.WorksheetNotFound:
        ws = sh.add_worksheet(title=tab_name, rows=500, cols=len(SHEET_HEADERS))
        ws.update(values=[SHEET_HEADERS], range_name="A1", value_input_option="RAW")
        return ws

    first_row = ws.row_values(1)
    if not first_row:
        ws.update(values=[SHEET_HEADERS], range_name="A1", value_input_option="RAW")
    return ws


def append_rows_raw(ws, new_rows: List[List[str]]):
    if not new_rows:
        return
    existing_count = len(ws.get_all_values())
    needed_rows = existing_count + len(new_rows) + 25
    if needed_rows > ws.row_count:
        ws.add_rows(needed_rows - ws.row_count)
    ws.update(values=new_rows, range_name=f"A{existing_count + 1}", value_input_option="RAW")


def sanitize_gemini_result(parsed: dict, raw_context: str, li_url: str) -> dict:
    pos = to_upper_clean(parsed.get("posizione", ""))
    if pos == "AGENZIA DI RAPPRESENTANZA":
        pos = "AGENZIA DI RAPPRESENTANZA"
    if pos not in BASEROW_POSIZIONI_TARGET:
        pos = "PLURIMANDATARIO"

    settori_validi = [
        to_upper_clean(s)
        for s in parsed.get("settori", [])
        if to_upper_clean(s) in BASEROW_SETTORI
    ]

    prov = to_upper_clean(parsed.get("provincia", ""))
    if prov not in PROVINCIA_TO_REGIONE:
        prov = ""

    reg = to_upper_clean(parsed.get("regione", ""))
    if not reg and prov:
        reg = PROVINCIA_TO_REGIONE[prov]
    if reg not in BASEROW_REGIONI:
        reg = ""

    phone = normalize_italian_phone(parsed.get("telefono_raw", ""), raw_context)
    email = normalize_email(parsed.get("email_raw", ""))

    note_base = to_upper_clean(parsed.get("sintesi_note", ""))
    li_tag = f"[LI: {li_url.upper()}]" if li_url else ""
    if li_tag and li_tag not in note_base:
        note_final = f"{note_base} {li_tag}".strip()
    else:
        note_final = note_base

    return {
        "cognome": to_upper_clean(parsed.get("cognome", "")),
        "nome": to_upper_clean(parsed.get("nome", "")),
        "posizione": pos,
        "settori": ",".join(dict.fromkeys(settori_validi)),
        "citta": to_upper_clean(parsed.get("citta", "")),
        "regione": reg,
        "provincia": prov,
        "telefono": phone,
        "email": email,
        "note": note_final,
    }


def run_discovery():
    ws = get_staging_worksheet()
    records = ws.get_all_records()

    seen_uids = {str(r.get("uid_hash", "")).strip() for r in records if r.get("uid_hash")}
    seen_li = {normalize_linkedin_url(str(r.get("linkedin_url", ""))) for r in records if r.get("linkedin_url")}
    seen_emails = {normalize_email(str(r.get("email", ""))) for r in records if r.get("email")}
    seen_phones = {str(r.get("telefono", "")).strip() for r in records if r.get("telefono")}
    seen_synced_names = {(str(r.get("cognome", "")).strip().upper(), str(r.get("nome", "")).strip().upper()) for r in records if str(r.get("status_pipeline", "")).strip() == "4_SYNCED_BASEROW"}

    gemini = GeminiKeyPool()
    rows_to_append = []

    day_of_year = int(time.strftime("%j"))
    page_num = ((day_of_year // len(ROTATING_QUERY_POOL)) % 2) + 1
    queries_today = [
        ROTATING_QUERY_POOL[(day_of_year * 8 + offset) % len(ROTATING_QUERY_POOL)]
        for offset in range(8)
    ]

    for q in queries_today:
        results = serper_search(q, num=20, page=page_num)
        for item in results:
            link = item.get("link", "").strip()
            title = item.get("title", "").strip()
            snippet = item.get("snippet", "").strip()

            is_pdf = link.lower().endswith(".pdf")
            li_url = normalize_linkedin_url(link) if "linkedin.com/in/" in link.lower() else ""

            if not is_pdf and not li_url:
                continue
            if li_url and li_url in seen_li:
                continue

            prompt = build_classification_prompt(title, snippet, link)
            parsed = gemini.generate_json(prompt, EXTRACTION_SCHEMA)
            clean = sanitize_gemini_result(parsed, f"{title} {snippet}", li_url)

            if not clean["cognome"] or not clean["nome"]:
                continue
            if clean["email"] and clean["email"] in seen_emails:
                continue
            if clean["telefono"] and clean["telefono"] in seen_phones:
                continue

            uid = compute_uid(li_url, clean["email"], clean["telefono"], clean["cognome"], clean["nome"])
            if uid in seen_uids:
                continue

            cv_source = link if is_pdf else ""
            has_gate_info = bool(clean["email"] or clean["telefono"] or cv_source)

            if not parsed.get("is_target_b2b_piva"):
                status = "3_DISCARDED"
            elif has_gate_info:
                status = "2_READY_FOR_BASEROW"
            else:
                status = "1_QUALIFIED_WEB"

            row = [
                uid,
                status,
                "SERPER_PDF" if is_pdf else "SERPER_LI",
                clean["cognome"],
                clean["nome"],
                li_url,
                clean["telefono"],
                clean["email"],
                clean["posizione"],
                clean["settori"],
                clean["citta"],
                clean["regione"],
                clean["provincia"],
                clean["note"],
                cv_source,
                "",
                "",
                today_iso(),
                to_upper_clean(parsed.get("discard_reason", "")) if status == "3_DISCARDED" else "",
            ]
            rows_to_append.append(row)
            seen_uids.add(uid)
            if li_url:
                seen_li.add(li_url)
            if clean["email"]:
                seen_emails.add(clean["email"])
            if clean["telefono"]:
                seen_phones.add(clean["telefono"])

    append_rows_raw(ws, rows_to_append)
    print(f"Discovery completata (pagina Serper {page_num}). Nuove righe nello Sheet: {len(rows_to_append)}")


if __name__ == "__main__":
    run_discovery()
