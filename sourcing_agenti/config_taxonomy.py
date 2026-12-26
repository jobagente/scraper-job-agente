import hashlib
import os
import re
from datetime import datetime, timezone

# ==============================================================================
# TASSONOMIA ESATTA TABELLA BASEROW ("Worksheet - Griglia")
# ==============================================================================

BASEROW_POSIZIONI_TARGET = [
    "PLURIMANDATARIO",
    "MONOMANDATARIO",
    "PROCACCIATORE - CONSULENTE COMMERCIALE",
    "AGENZIA DI RAPPRESENTANZA",  # Spazio finale presente nella configurazione Baserow attuale
]

BASEROW_SETTORI = [
    "ABBIGLIAMENTO", "ACCESSORI MODA", "AGRICOLTURA", "AMMINISTRATORI CONDOMINIALI",
    "ARREDAMENTO IND E OUT", "ARREDAMENTO PA", "ARREDAMENTO UFFICI E RETAIL",
    "ARTE E COLLEZIONISMO", "ASSICURAZIONI", "ATTREZZATURE AUTOMOTIVE",
    "ATTREZZATURE EDILI", "ATTREZZATURE HORECA", "AUTOMAZIONE INDUSTRIALE", "B2C",
    "BEVERAGE DO/GDO", "BEVERAGE HORECA", "CARTOLERIA", "CARTOTECNICA", "CLEANING",
    "CONSULENZA IMPRESA", "COSMETICA", "DPI", "EFFICIENTAMENTO ENERGETICO",
    "ELETTRONICA DI CONSUMO", "ESTETICA", "EXPORT", "FARMACEUTICO", "FINANZIARIO",
    "FINITURE EDILI", "FOOD DO/GDO", "FOOD HORECA", "FORNITURE ALBERGHIERE",
    "FORNITURE INDUSTRIALI", "FORNITURE STRUTTURE SANITARIE", "FORNITURE VETERINARIE",
    "GARDEN", "GIOCATTOLERIA", "HAIRCARE", "IDROTERMOSANITARIO", "IMMOBILIARE",
    "IMPIANTI SPORTIVI", "INDUSTRIA BEVERAGE", "INSEGNE E ALLESTIMENTI", "IT",
    "LABORATORI", "LIBRERIE", "LOGISTICA", "LUBRIFICANTI", "MACCHINARI AGRICOLI",
    "MACCHINARI INDUSTRIALI", "MACCHINE ELEVATRICI", "MATERIALE EDILE",
    "MATERIALE ELETTRICO CIV E TERZ", "MATERIALE ELETTRICO INDUSTRIALE",
    "MATERIE PRIME INDUSTRIALI", "NOLEGGIO AUTO", "OCULISTI", "ODONTOIATRIA",
    "OFFICE", "OTTICA", "PACKAGING", "PELLETTERIA E ACCESSORI", "PET FOOD",
    "PNEUMATICI", "PRODOTTI PER DO/GDO", "PROMOZIONALE", "PUBBLICITARIO",
    "RICAMBI E ACCESSORI AUTO", "SCAFFALATURE", "SICUREZZA", "SMALTIMENTO RIFIUTI",
    "TABACCHI", "TELECOMUNICAZIONI", "TERMOIDRAULICA", "TESSUTI E ACCESSORI",
    "TRASPORTI", "UTENSILERIA INDUSTRIALE", "UTILITIES", "WEB AGENCY", "ZOOTECNICA",
]

BASEROW_REGIONI = [
    "ABRUZZO", "BASILICATA", "CALABRIA", "CAMPANIA", "EMILIA ROMAGNA", "FRIULI",
    "ITALIA", "LAZIO", "LIGURIA", "LOMBARDIA", "MARCHE", "MOLISE", "PIEMONTE",
    "PUGLIA", "SARDEGNA", "SICILIA", "SVIZZERA", "TOSCANA", "TRENTINO ALTO ADIGE",
    "UMBRIA", "VALLE D'AOSTA", "VENETO",
]

PROVINCIA_TO_REGIONE = {
    "AG": "SICILIA", "AL": "PIEMONTE", "AN": "MARCHE", "AO": "VALLE D'AOSTA",
    "AP": "MARCHE", "AQ": "ABRUZZO", "AR": "TOSCANA", "AT": "PIEMONTE",
    "AV": "CAMPANIA", "BA": "PUGLIA", "BT": "PUGLIA", "BL": "VENETO",
    "BN": "CAMPANIA", "BO": "EMILIA ROMAGNA", "BR": "PUGLIA", "BS": "LOMBARDIA",
    "BZ": "TRENTINO ALTO ADIGE", "CA": "SARDEGNA", "CB": "MOLISE", "CE": "CAMPANIA",
    "CH": "ABRUZZO", "CL": "SICILIA", "CN": "PIEMONTE", "CO": "LOMBARDIA",
    "CR": "LOMBARDIA", "CS": "CALABRIA", "CT": "SICILIA", "CZ": "CALABRIA",
    "EN": "SICILIA", "FC": "EMILIA ROMAGNA", "FE": "EMILIA ROMAGNA", "FG": "PUGLIA",
    "FI": "TOSCANA", "FM": "MARCHE", "FR": "LAZIO", "GE": "LIGURIA",
    "GO": "FRIULI", "GR": "TOSCANA", "IM": "LIGURIA", "IS": "MOLISE",
    "KR": "CALABRIA", "LC": "LOMBARDIA", "LE": "PUGLIA", "LI": "TOSCANA",
    "LO": "LOMBARDIA", "LT": "LAZIO", "LU": "TOSCANA", "MB": "LOMBARDIA",
    "MC": "MARCHE", "ME": "SICILIA", "MI": "LOMBARDIA", "MN": "LOMBARDIA",
    "MO": "EMILIA ROMAGNA", "MS": "TOSCANA", "MT": "BASILICATA", "NA": "CAMPANIA",
    "NO": "PIEMONTE", "NU": "SARDEGNA", "OR": "SARDEGNA", "PA": "SICILIA",
    "PC": "EMILIA ROMAGNA", "PD": "VENETO", "PE": "ABRUZZO", "PG": "UMBRIA",
    "PI": "TOSCANA", "PN": "FRIULI", "PO": "TOSCANA", "PR": "EMILIA ROMAGNA",
    "PT": "TOSCANA", "PU": "MARCHE", "PV": "LOMBARDIA", "PZ": "BASILICATA",
    "RA": "EMILIA ROMAGNA", "RC": "CALABRIA", "RE": "EMILIA ROMAGNA", "RG": "SICILIA",
    "RI": "LAZIO", "RM": "LAZIO", "RN": "EMILIA ROMAGNA", "RO": "VENETO",
    "SA": "CAMPANIA", "SI": "TOSCANA", "SO": "LOMBARDIA", "SP": "LIGURIA",
    "SR": "SICILIA", "SS": "SARDEGNA", "SU": "SARDEGNA", "SV": "LIGURIA",
    "TA": "PUGLIA", "TE": "ABRUZZO", "TN": "TRENTINO ALTO ADIGE", "TO": "PIEMONTE",
    "TP": "SICILIA", "TR": "UMBRIA", "TS": "FRIULI", "TV": "VENETO",
    "UD": "FRIULI", "VA": "LOMBARDIA", "VB": "PIEMONTE", "VC": "PIEMONTE",
    "VE": "VENETO", "VI": "VENETO", "VR": "VENETO", "VT": "LAZIO", "VV": "CALABRIA",
}

DEFAULT_BASEROW_FONTE = os.getenv("BASEROW_FONTE_CODE", "W").strip().upper()

SHEET_HEADERS = [
    "uid_hash",
    "status_pipeline",      # 1_QUALIFIED_WEB | 2_READY_FOR_BASEROW | 3_DISCARDED | 4_SYNCED_BASEROW
    "source_channel",       # SERPER_LI | SERPER_PDF | LOCAL_PDF
    "cognome",
    "nome",
    "linkedin_url",
    "telefono",
    "email",
    "posizione",
    "settori",
    "citta",
    "regione",
    "provincia",
    "note",
    "cv_source",
    "baserow_file_name",
    "baserow_row_id",
    "data_aggiornamento",
    "discard_reason",
]


def today_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def to_upper_clean(val) -> str:
    """Converte una stringa in MAIUSCOLO rimuovendo spazi multipli."""
    if val is None:
        return ""
    return re.sub(r"\s+", " ", str(val)).strip().upper()


def normalize_linkedin_url(url: str) -> str:
    if not url:
        return ""
    m = re.search(r"linkedin\.com/in/([A-Za-z0-9\-_%]+)", str(url).strip(), re.IGNORECASE)
    if not m:
        return ""
    slug = m.group(1).rstrip("/").lower()
    return f"https://www.linkedin.com/in/{slug}"


def is_italian_piva(digits: str) -> bool:
    """Verifica matematica (algoritmo di Luhn) per Partite IVA italiane a 11 cifre."""
    if not re.fullmatch(r"\d{11}", digits):
        return False
    prov_code = int(digits[7:10])
    if not (1 <= prov_code <= 100 or prov_code in (120, 121, 888, 999)):
        return False
    s = 0
    for i in range(10):
        n = int(digits[i])
        if i % 2 == 0:
            s += n
        else:
            d = 2 * n
            s += d - 9 if d > 9 else d
    check = (10 - (s % 10)) % 10
    return check == int(digits[10])


def normalize_italian_phone(raw_phone: str, context_text: str = "") -> str:
    """Normalizza i numeri italiani in +39... filtrando Partite IVA."""
    if not raw_phone:
        return ""
    cleaned = re.sub(r"[^\d+]", "", str(raw_phone))
    if cleaned.startswith("0039"):
        cleaned = "+39" + cleaned[4:]
    digits_only = re.sub(r"\D", "", cleaned)

    if cleaned.startswith("+39"):
        nat = digits_only[2:]
    elif digits_only.startswith("39") and len(digits_only) in (11, 12) and digits_only[2] == "3":
        nat = digits_only[2:]
    else:
        nat = digits_only

    if len(nat) == 11 and not cleaned.startswith("+39"):
        if is_italian_piva(nat):
            return ""
        if re.search(r"(p\.?\s*iva|partita\s*iva|c\.?\s*f\.?)\s*[:\-]?\s*" + re.escape(nat), context_text, re.I):
            return ""

    if re.fullmatch(r"3\d{8,9}", nat):
        return f"+39{nat}"
    if re.fullmatch(r"0\d{7,10}", nat) and not is_italian_piva(nat):
        return f"+39{nat}"
    return ""


def normalize_email(raw_email: str) -> str:
    """Valida la sintassi email e restituisce il valore in MAIUSCOLO."""
    if not raw_email:
        return ""
    email_low = str(raw_email).strip().lower().rstrip(".,;:")
    if not re.fullmatch(r"[a-z0-9._%+\-]+@[a-z0-9.\-]+\.[a-z]{2,}", email_low):
        return ""
    blacklist_domains = {"example.com", "linkedin.com", "sentry.io", "wixpress.com"}
    if email_low.split("@")[1] in blacklist_domains:
        return ""
    return email_low.upper()


def _canonical_li(url: str) -> str:
    u = normalize_linkedin_url(url or "").strip().lower()
    u = u.split("?")[0].split("#")[0].rstrip("/")
    for prefix in ("https://", "http://"):
        if u.startswith(prefix):
            u = u[len(prefix):]
    for host in ("www.", "m.", "it."):
        if u.startswith(host):
            u = u[len(host):]
    return u

def compute_uid(linkedin_url: str, email: str, phone: str, cognome: str, nome: str) -> str:
    li_norm = _canonical_li(linkedin_url)
    key = (
        li_norm
        or normalize_email(email)
        or phone
        or f"{to_upper_clean(cognome)}|{to_upper_clean(nome)}"
    )
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
