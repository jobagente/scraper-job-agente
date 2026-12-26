import os
import re
from pathlib import Path
from typing import Optional
import requests

from config_taxonomy import (
    BASEROW_POSIZIONI_TARGET,
    BASEROW_REGIONI,
    BASEROW_SETTORI,
    DEFAULT_BASEROW_FONTE,
    SHEET_HEADERS,
    normalize_email,
    normalize_italian_phone,
    normalize_linkedin_url,
    to_upper_clean,
    today_iso,
)
from stage1_cloud_discovery import get_staging_worksheet

BASEROW_API_URL = os.getenv("BASEROW_API_URL", "https://api.baserow.io").rstrip("/")
BASEROW_TOKEN = os.getenv("BASEROW_TOKEN", "")
BASEROW_TABLE_ID = os.getenv("BASEROW_TABLE_ID", "")


def br_headers() -> dict:
    return {
        "Authorization": f"Token {BASEROW_TOKEN}",
        "Content-Type": "application/json",
    }


def is_blank(val) -> bool:
    if val is None:
        return True
    if isinstance(val, str):
        return val.strip() == ""
    if isinstance(val, dict):
        return not bool(val.get("value"))
    if isinstance(val, list):
        return len(val) == 0
    return False


def extract_linkedin_slug(url_or_text: str) -> str:
    cleaned = re.sub(r"-\s*\n\s*", "-", url_or_text or "")
    m = re.search(r"linkedin\.com/in/([A-Za-z0-9\-_%]+)", cleaned, re.IGNORECASE)
    if not m:
        return ""
    slug = m.group(1).rstrip("/").lower()
    if slug.endswith("-"):
        return ""
    return slug


def upload_cv_to_baserow(cv_source: str) -> Optional[dict]:
    """Carica un PDF/DOCX locale o URL pubblico su Baserow User Files API."""
    if not cv_source:
        return None

    if cv_source.lower().startswith(("http://", "https://")):
        resp = requests.post(
            f"{BASEROW_API_URL}/api/user-files/upload-via-url/",
            headers=br_headers(),
            json={"url": cv_source},
            timeout=45,
        )
        if resp.ok:
            return {"name": resp.json()["name"]}
        print(f"[WARN] Upload via URL fallito per {cv_source}: {resp.text}")
        return None

    path = Path(cv_source).expanduser()
    if not path.is_file():
        print(f"[WARN] File locale non trovato: {path}")
        return None

    upper_filename = path.stem.upper() + path.suffix.upper()
    with path.open("rb") as f:
        resp = requests.post(
            f"{BASEROW_API_URL}/api/user-files/upload-file/",
            headers={"Authorization": f"Token {BASEROW_TOKEN}"},
            files={"file": (upper_filename, f)},
            timeout=60,
        )
    if resp.ok:
        return {"name": resp.json()["name"]}
    print(f"[WARN] Upload file locale fallito per {path}: {resp.text}")
    return None


def find_existing_baserow_row(
    email: str,
    phone: str,
    li_url: str,
    cognome: str,
    nome: str,
    regione: str,
    provincia: str,
) -> Optional[dict]:
    """Ricerca anti-duplicato case-insensitive a 4 livelli sulla tabella Baserow."""
    base_endpoint = f"{BASEROW_API_URL}/api/database/rows/table/{BASEROW_TABLE_ID}/"

    # 1. Match su E-MAIL (case-insensitive)
    if email:
        r = requests.get(
            base_endpoint,
            headers=br_headers(),
            params={"user_field_names": "true", "filter__E-MAIL__contains": email.lower(), "size": 10},
            timeout=20,
        )
        if r.ok:
            for cand in r.json().get("results", []):
                if to_upper_clean(cand.get("E-MAIL")) == email.upper():
                    return cand

    # 2. Match su TELEFONO (ultime 7 cifre + confronto normalizzato E.164)
    if phone and len(phone) >= 9:
        tail = re.sub(r"\D", "", phone)[-7:]
        r = requests.get(
            base_endpoint,
            headers=br_headers(),
            params={"user_field_names": "true", "filter__TELEFONO__contains": tail, "size": 10},
            timeout=20,
        )
        if r.ok:
            for cand in r.json().get("results", []):
                cand_norm = normalize_italian_phone(str(cand.get("TELEFONO") or ""))
                if cand_norm and cand_norm == phone:
                    return cand

    # 3. Match su slug LinkedIn salvato in NOTE
    li_slug = extract_linkedin_slug(li_url)
    if li_slug:
        r = requests.get(
            base_endpoint,
            headers=br_headers(),
            params={"user_field_names": "true", "filter__NOTE__contains": li_slug, "size": 5},
            timeout=20,
        )
        if r.ok:
            for cand in r.json().get("results", []):
                if extract_linkedin_slug(str(cand.get("NOTE") or "")) == li_slug:
                    return cand

    # 4. Match su COGNOME + NOME (case-insensitive, con controllo coerenza territoriale)
    if cognome and nome:
        r = requests.get(
            base_endpoint,
            headers=br_headers(),
            params={
                "user_field_names": "true",
                "filter__COGNOME__contains": cognome,
                "filter__NOME__contains": nome,
                "size": 10,
            },
            timeout=20,
        )
        if r.ok:
            exact_matches = [
                c for c in r.json().get("results", [])
                if to_upper_clean(c.get("COGNOME")) == cognome
                and to_upper_clean(c.get("NOME")) == nome
            ]
            if len(exact_matches) == 1:
                cand = exact_matches[0]
                cand_prov = to_upper_clean(cand.get("PROVINCIA"))
                cand_reg_obj = cand.get("REGIONE")
                cand_reg = to_upper_clean(cand_reg_obj.get("value") if isinstance(cand_reg_obj, dict) else cand_reg_obj)
                if (not cand_prov and not cand_reg) or (provincia and cand_prov == provincia) or (regione and cand_reg == regione):
                    return cand
            elif len(exact_matches) > 1 and provincia:
                for cand in exact_matches:
                    if to_upper_clean(cand.get("PROVINCIA")) == provincia:
                        return cand

    return None


def _extract_baserow_text(val) -> str:
    if val is None:
        return ""
    if isinstance(val, dict):
        return to_upper_clean(str(val.get("value") or ""))
    if isinstance(val, list):
        parts = []
        for item in val:
            if isinstance(item, dict):
                parts.append(str(item.get("value") or ""))
            else:
                parts.append(str(item or ""))
        return to_upper_clean(" ".join(parts))
    return to_upper_clean(str(val))


def _sectors_match(ex_settore: str, in_settore: str) -> bool:
    if not ex_settore or not in_settore:
        return False
    if ex_settore == in_settore or ex_settore in in_settore or in_settore in ex_settore:
        return True
    stop = {"DI", "DA", "E", "ED", "IN", "PER", "CON", "DEL", "DELLA", "DEI", "DELLE", "AL", "ALL", "O"}
    ex_toks = {t for t in ex_settore.replace(",", " ").replace("/", " ").split() if len(t) >= 4 and t not in stop}
    in_toks = {t for t in in_settore.replace(",", " ").replace("/", " ").split() if len(t) >= 4 and t not in stop}
    return bool(ex_toks & in_toks)


def _is_same_candidate(
    existing_row: dict,
    cognome: str,
    nome: str,
    email: str,
    phone: str,
    li_url: str,
    settore: str = "",
    citta: str = "",
) -> bool:
    ex_cog = to_upper_clean(str(existing_row.get("COGNOME") or ""))
    ex_nom = to_upper_clean(str(existing_row.get("NOME") or ""))

    # 0. Blocco assoluto: cognomi entrambi valorizzati ma diversi -> mai stessa persona
    if cognome and ex_cog and ex_cog != cognome:
        return False

    ex_note = str(existing_row.get("NOTE") or "")
    ex_li_field = str(existing_row.get("LINKEDIN") or existing_row.get("LINKEDIN_URL") or "")
    ex_slug = extract_linkedin_slug(ex_note) or extract_linkedin_slug(ex_li_field)
    in_slug = extract_linkedin_slug(li_url)

    # Scarta slug incompleti che coincidono col solo nome proprio (es. "marco", "massimo")
    nom_low = (nome or "").strip().lower()
    if nom_low:
        if ex_slug == nom_low:
            ex_slug = ""
        if in_slug == nom_low:
            in_slug = ""

    # 1. Identificatori forti
    if ex_slug and in_slug:
        return ex_slug == in_slug

    ex_email = normalize_email(str((existing_row.get("E-MAIL") or existing_row.get("EMAIL")) or ""))
    if email and ex_email:
        return email == ex_email

    ex_phone = normalize_italian_phone(str(existing_row.get("TELEFONO") or ""))
    if phone and ex_phone:
        return phone == ex_phone

    # 2. Fallback: COGNOME + NOME + CITTÀ + SETTORE (entrambi valorizzati su tutti e due i lati)
    ex_cog = to_upper_clean(str(existing_row.get("COGNOME") or ""))
    ex_nom = to_upper_clean(str(existing_row.get("NOME") or ""))
    if cognome and nome and ex_cog == cognome and ex_nom == nome:
        ex_citta = (
            _extract_baserow_text(existing_row.get("CITTA'"))
            or _extract_baserow_text(existing_row.get("CITTA"))
            or _extract_baserow_text(existing_row.get("CITTÀ"))
            or _extract_baserow_text(existing_row.get("PROVINCIA"))
            or _extract_baserow_text(existing_row.get("LOCALITA"))
        )
        in_citta = to_upper_clean(citta)
        ex_settore = _extract_baserow_text(existing_row.get("SETTORE"))
        in_settore = to_upper_clean(settore)

        if ex_citta and in_citta and ex_citta == in_citta and _sectors_match(ex_settore, in_settore):
            return True

    return False


def sync_ready_rows():
    if not BASEROW_TOKEN or not BASEROW_TABLE_ID:
        raise ValueError("BASEROW_TOKEN e BASEROW_TABLE_ID devono essere configurati.")

    ws = get_staging_worksheet()
    all_values = ws.get_all_values()
    if len(all_values) <= 1:
        print("Nessuna riga presente nello Sheet di staging.")
        return

    headers = all_values[0]
    col_idx = {name: headers.index(name) for name in SHEET_HEADERS}

    synced_count = 0
    for sheet_row_num, row_vals in enumerate(all_values[1:], start=2):
        while len(row_vals) < len(SHEET_HEADERS):
            row_vals.append("")

        if row_vals[col_idx["status_pipeline"]] != "2_READY_FOR_BASEROW":
            continue

        cognome = to_upper_clean(row_vals[col_idx["cognome"]])
        nome = to_upper_clean(row_vals[col_idx["nome"]])
        email = normalize_email(row_vals[col_idx["email"]])
        phone = normalize_italian_phone(row_vals[col_idx["telefono"]])
        li_url = normalize_linkedin_url(row_vals[col_idx["linkedin_url"]])
        citta = to_upper_clean(row_vals[col_idx["citta"]])
        regione = to_upper_clean(row_vals[col_idx["regione"]])
        provincia = to_upper_clean(row_vals[col_idx["provincia"]])

        posizione = to_upper_clean(row_vals[col_idx["posizione"]])
        if posizione == "AGENZIA DI RAPPRESENTANZA":
            posizione = "AGENZIA DI RAPPRESENTANZA"

        settori_list = [
            to_upper_clean(s)
            for s in row_vals[col_idx["settori"]].split(",")
            if to_upper_clean(s) in BASEROW_SETTORI
        ]

        note_new = to_upper_clean(row_vals[col_idx["note"]])
        if li_url and extract_linkedin_slug(li_url) not in note_new.lower():
            note_new = f"{note_new} [LI: {li_url.upper()}]".strip()

        cv_source = row_vals[col_idx["cv_source"]].strip()
        existing_br_file = row_vals[col_idx["baserow_file_name"]].strip()

        uploaded_file_obj = None
        if existing_br_file:
            uploaded_file_obj = {"name": existing_br_file}
        elif cv_source:
            uploaded_file_obj = upload_cv_to_baserow(cv_source)
            if uploaded_file_obj:
                existing_br_file = uploaded_file_obj["name"]

        # GATE RIGOROSO: Almeno Email, Telefono o CV
        if not (email or phone or uploaded_file_obj):
            print(f"[SKIP] Riga {sheet_row_num} ({cognome} {nome}): mancano Email, Telefono e CV.")
            continue

        br_row_id = row_vals[col_idx["baserow_row_id"]].strip()
        existing = None

        if br_row_id:
            r = requests.get(
                f"{BASEROW_API_URL}/api/database/rows/table/{BASEROW_TABLE_ID}/{br_row_id}/?user_field_names=true",
                headers=br_headers(),
                timeout=20,
            )
            if r.ok:
                candidate = r.json()
                in_settore = row_vals[col_idx["settori"]].strip() if "settori" in col_idx else (row_vals[col_idx["settore"]].strip() if "settore" in col_idx else "")
                in_citta = (row_vals[col_idx["citta"]].strip() if "citta" in col_idx else "") or provincia
                if _is_same_candidate(candidate, cognome, nome, email, phone, li_url, settore=in_settore, citta=in_citta):
                    existing = candidate
                else:
                    print(f"[GUARD_SKIP_ID] {cognome} {nome}: ignorato Baserow ID {br_row_id} per mismatch identita/slug.")
                    br_row_id = ""

        if not existing:
            candidate = find_existing_baserow_row(
                email=email,
                phone=phone,
                li_url=li_url,
                cognome=cognome,
                nome=nome,
                regione=regione,
                provincia=provincia,
            )
            in_settore = row_vals[col_idx["settori"]].strip() if "settori" in col_idx else (row_vals[col_idx["settore"]].strip() if "settore" in col_idx else "")
            in_citta = (row_vals[col_idx["citta"]].strip() if "citta" in col_idx else "") or provincia
            if candidate and _is_same_candidate(candidate, cognome, nome, email, phone, li_url, settore=in_settore, citta=in_citta):
                existing = candidate
            elif candidate:
                print(f"[GUARD_SKIP_MATCH] {cognome} {nome}: ignorato match Baserow ID {candidate.get('id')} per mismatch identita/slug.")

        # ======================================================================
        # CASO A: CONTATTO ESISTENTE -> ARRICCHIMENTO + NORMALIZZAZIONE (ESCLUSE VECCHIE NOTE)
        # ======================================================================
        if existing:
            br_row_id = str(existing["id"])
            payload = {"DATA": today_iso()}

            # Fonte: se vuota mette "W", se presente la normalizza in MAIUSCOLO
            if is_blank(existing.get("Fonte")):
                payload["Fonte"] = DEFAULT_BASEROW_FONTE
            else:
                norm_fonte = to_upper_clean(existing.get("Fonte"))
                if existing.get("Fonte") != norm_fonte:
                    payload["Fonte"] = norm_fonte

            # Normalizza in MAIUSCOLO (o arricchisce se vuoti) i campi testuali esistenti
            for field_name, incoming_val in [
                ("COGNOME", cognome),
                ("NOME", nome),
                ("CITTA'", citta),
                ("PROVINCIA", provincia),
            ]:
                curr_raw = existing.get(field_name)
                if is_blank(curr_raw):
                    if incoming_val:
                        payload[field_name] = incoming_val
                else:
                    norm_curr = to_upper_clean(curr_raw)
                    if curr_raw != norm_curr:
                        payload[field_name] = norm_curr

            # E-MAIL: arricchisce se vuota, altrimenti normalizza in MAIUSCOLO quella esistente
            curr_email = existing.get("E-MAIL")
            if is_blank(curr_email):
                if email:
                    payload["E-MAIL"] = email
            else:
                norm_curr_email = to_upper_clean(curr_email)
                if curr_email != norm_curr_email:
                    payload["E-MAIL"] = norm_curr_email

            # TELEFONO: arricchisce se vuoto, altrimenti normalizza il formato esistente in +39...
            curr_tel = existing.get("TELEFONO")
            if is_blank(curr_tel):
                if phone:
                    payload["TELEFONO"] = phone
            else:
                norm_curr_tel = normalize_italian_phone(str(curr_tel))
                if norm_curr_tel and str(curr_tel).strip() != norm_curr_tel:
                    payload["TELEFONO"] = norm_curr_tel

            # Campi Single Select mancanti
            if is_blank(existing.get("REGIONE")) and regione in BASEROW_REGIONI:
                payload["REGIONE"] = regione
            if is_blank(existing.get("POSIZIONE")) and posizione in BASEROW_POSIZIONI_TARGET:
                payload["POSIZIONE"] = posizione

            # Unione settori (Multiple Select)
            old_settori = [
                opt["value"] if isinstance(opt, dict) else str(opt)
                for opt in (existing.get("SETTORE") or [])
            ]
            merged_settori = sorted(list(set(old_settori) | set(settori_list)))
            if merged_settori and set(merged_settori) != set(old_settori):
                payload["SETTORE"] = merged_settori

            # NOTE: mantiene INTATTE le vecchie note (senza convertirle in maiuscolo), accodando solo le nuove in MAIUSCOLO
            old_note_raw = existing.get("NOTE") or ""
            if note_new and note_new.upper() not in old_note_raw.upper():
                if old_note_raw.strip():
                    payload["NOTE"] = f"{old_note_raw.rstrip()}\n{note_new}"
                else:
                    payload["NOTE"] = note_new

            # CV: accoda eventuale nuovo allegato senza rimuovere i precedenti
            if uploaded_file_obj:
                old_files = [{"name": f["name"]} for f in (existing.get("CV") or []) if "name" in f]
                if not any(f["name"] == uploaded_file_obj["name"] for f in old_files):
                    payload["CV"] = old_files + [uploaded_file_obj]

            if isinstance(payload.get("POSIZIONE"), str): payload["POSIZIONE"] = payload["POSIZIONE"].strip()
            resp = requests.patch(
                f"{BASEROW_API_URL}/api/database/rows/table/{BASEROW_TABLE_ID}/{br_row_id}/?user_field_names=true",
                headers=br_headers(),
                json=payload,
                timeout=30,
            )
            if not resp.ok:
                print("BASEROW 400:", resp.text)
                print("PAYLOAD:", payload)
            resp.raise_for_status()
            action_label = "ENRICHED_EXISTING"

        # ======================================================================
        # CASO B: NUOVO CONTATTO -> CREAZIONE CON FONTE "W" E TUTTO IN MAIUSCOLO
        # ======================================================================
        else:
            payload = {
                "Fonte": DEFAULT_BASEROW_FONTE,  # "W"
                "COGNOME": cognome,
                "NOME": nome,
                "SETTORE": settori_list,
                "NOTE": note_new,
                "CITTA'": citta,
                "PROVINCIA": provincia,
                "TELEFONO": phone,
                "E-MAIL": email,
                "DATA": today_iso(),
            }
            if posizione in BASEROW_POSIZIONI_TARGET:
                payload["POSIZIONE"] = posizione
            if regione in BASEROW_REGIONI:
                payload["REGIONE"] = regione
            if uploaded_file_obj:
                payload["CV"] = [uploaded_file_obj]

            resp = requests.post(
                f"{BASEROW_API_URL}/api/database/rows/table/{BASEROW_TABLE_ID}/?user_field_names=true",
                headers=br_headers(),
                json=payload,
                timeout=30,
            )
            resp.raise_for_status()
            br_row_id = str(resp.json()["id"])
            action_label = "CREATED_NEW_W"

        ws.update(f"B{sheet_row_num}", [["4_SYNCED_BASEROW"]], value_input_option="RAW")
        ws.update(
            f"P{sheet_row_num}:R{sheet_row_num}",
            [[existing_br_file, br_row_id, today_iso()]],
            value_input_option="RAW",
        )
        synced_count += 1
        print(f"[{action_label}] {cognome} {nome} -> Baserow ID {br_row_id}")

    print(f"Sync Baserow terminato. Contatti sincronizzati: {synced_count}")


if __name__ == "__main__":
    sync_ready_rows()
