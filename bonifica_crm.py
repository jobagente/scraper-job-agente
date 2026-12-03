#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
bonifica_crm.py (v3 - Auto-Discovery Proprietà HubSpot Referente + MAIUSCOLO Rigoroso)
Secondo workflow automatizzato per bonificare e arricchire su HubSpot i contatti
privi di email, telefono e referente presenti nel Google Sheet dedicato.
"""

import html
import json
import logging
import os
import re
import sys
import time
import unicodedata
from datetime import datetime
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import urljoin, urlparse

import gspread
import requests
import urllib3
from bs4 import BeautifulSoup
from google.oauth2.service_account import Credentials

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("bonifica_crm")

# ==============================================================================
# CONFIGURAZIONE GLOBALE
# ==============================================================================
SHEET_URL = os.getenv(
    "BONIFICA_SHEET_URL",
    "https://docs.google.com/spreadsheets/d/1ncCAYyV1TEhSHF8aSl-KB_uxPZqtk0Ufub-vg1e01G4/edit?gid=0#gid=0",
)
MAX_ENRICH_PER_RUN = int(os.getenv("MAX_ENRICH_PER_RUN", "80"))
MAX_RUNTIME_SECONDS = int(os.getenv("MAX_RUNTIME_SECONDS", "1500"))  # Stop di sicurezza a 25 min
MIN_FREE_ROWS = 250
EXPAND_ROWS_CHUNK = 500
MAX_HTML_BYTES = 1_500_000  # Max 1.5 MB per pagina HTML scaricata

EXPECTED_HEADERS = [
    "Nome Azienda",       # Colonna A (idx 0)
    "Sito Web",           # Colonna B (idx 1)
    "Città",              # Colonna C (idx 2)
    "Email Azienda",      # Colonna D (idx 3)
    "Referente",          # Colonna E (idx 4)
    "Email Referente",    # Colonna F (idx 5)
    "Telefono Outbound",  # Colonna G (idx 6)
    "Stato HubSpot",      # Colonna H (idx 7)
    "Data Bonifica",      # Colonna I (idx 8)
]

HTTP_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "it-IT,it;q=0.9,en-US;q=0.7,en;q=0.6",
}

PERSONAL_EMAIL_DOMAINS: Set[str] = {
    "gmail.com", "googlemail.com", "me.com", "mac.com", "icloud.com",
    "libero.it", "virgilio.it", "alice.it", "tin.it", "tim.it",
    "tiscali.it", "fastwebnet.it", "hotmail.com", "hotmail.it",
    "outlook.com", "outlook.it", "live.com", "live.it", "msn.com",
    "yahoo.com", "yahoo.it", "ymail.com", "protonmail.com", "proton.me",
    "email.it", "inwind.it", "katamail.com", "blu.it", "aol.com", "gmx.com",
}

PEC_FRAGMENTS = (
    "@pec.", ".pec.", "legalmail.it", "arubapec.it", "postecert.it",
    "registerpec.it", "namirialpec.it", "sicurezzapostale.it", "gigapec.it",
    "cert.cna.it", "confcommerciopec.it", "pecimprese.it", "pcert.", "pec.it",
)

FAKE_EMAIL_FRAGMENTS = (
    "example.", "dominio.", "tuodominio", "yourdomain", "domain.",
    "sentry.io", "wixpress.com", "wordpress.", "schema.org", "w3.org",
    "fontawesome", "bootstrap", "cloudflare", "googleapis", "email@email",
    "nome@cognome", "info@sito", "test@", "user@", "noreply", "no-reply",
    "donotreply", "postmaster@", "hostmaster@", "abuse@", "webmaster@",
    "privacy@", "dpo@", "gdpr@", "iubenda.com", "cookiebot",
    ".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".js", ".css",
)

ROLE_LOCAL_PARTS: Set[str] = {
    "info", "contatti", "contact", "contacts", "commerciale", "vendite", "sales",
    "export", "amministrazione", "admin", "segreteria", "ufficio", "ordini",
    "orders", "acquisti", "hr", "risorseumane", "lavoro", "jobs", "careers",
    "assistenza", "support", "supporto", "help", "service", "marketing",
    "comunicazione", "press", "privacy", "dpo", "gdpr", "pec", "fatture",
    "fatturazione", "contabilita", "logistica", "magazzino", "produzione",
    "tecnico", "ufficiotecnico", "qualita", "direzione", "reception", "ced",
    "web", "shop", "store", "ecommerce", "clienti", "servizioclienti", "welcome",
    "hello", "ciao", "mail", "posta", "preventivi", "gare", "uff.acquisti",
}

PORTAL_OR_SOCIAL_DOMAINS = (
    "facebook.com", "fb.com", "instagram.com", "linkedin.com",
    "autoscout24.it", "subito.it", "paginegialle.it", "paginebianche.it",
    "ufficiocamerale.it", "fatturatoitalia.it", "informazione-aziende.it",
    "registroimprese.it", "registroaziende.it", "reportaziende.it",
    "misterimprese.it", "reteimprese.it", "imprese-italia.it", "trova-aziende.it",
    "elenco-aziende.com", "visureitalia.com", "atoka.io", "cribis.com",
    "cerved.com", "dnb.com", "verifiche.info", "creditsafe.com", "cylex-italia.it",
    "kompass.com", "europages.", "trustpilot.com", "youtube.com", "youtu.be",
    "tiktok.com", "linktr.ee", "google.com", "google.it", "tripadvisor.",
    "yelp.", "amazon.", "ebay.", "trovaprezzi.it", "pagineaziende.it",
    "aziendeitalia.com", "wikipedia.org", "concessionari.", "distillering.com",
    "tannico.it", "xtrawine.com", "callmewine.com", "vivino.com", "iubenda.com",
)

DIRECTORY_HOST_REGEX = re.compile(
    r"(paginegialle|paginebianche|ufficiocamerale|fatturatoitalia|registroaziend|"
    r"registroimpres|reportaziend|informazione-aziend|misterimpres|reteimpres|"
    r"trova-aziend|elencoaziend|visure|tuttocoop|aziende\.it|aziendeitalia)",
    re.IGNORECASE,
)

NON_URL_PHRASES = (
    "non trovato", "non presente", "no sito", "non hanno sito",
    "nn trovo", "nn ho trovato", "non me lo apre", "non mi fa aprire",
    "sito in costruzione", "no mail", "contratto di lavoro",
    "negozio di telefonia", "ce l'hanno ma",
)

TECHNICAL_SUBDOMAINS = {
    "www", "www2", "web", "shop", "store", "ecommerce", "ecommerceweb2",
    "b2b", "it", "en", "home", "app", "portal", "portale", "m",
}

SURNAME_PARTICLES = {
    "di", "de", "del", "della", "dello", "dei", "degli", "delle",
    "da", "dal", "dalla", "dallo", "dai", "dagli", "dalle",
    "lo", "la", "le", "li", "van", "von", "san", "sant", "santa",
}

ITALIAN_PROVINCES = {
    "agrigento", "alessandria", "ancona", "aosta", "arezzo", "ascoli piceno", "asti",
    "avellino", "bari", "barletta", "andria", "trani", "belluno", "benevento", "bergamo",
    "biella", "bologna", "bolzano", "brescia", "bresca", "brindisi", "cagliari", "caltanissetta",
    "campobasso", "caserta", "catania", "catanzaro", "chieti", "como", "cosenza", "cremona",
    "crotone", "cuneo", "enna", "fermo", "ferrara", "firenze", "foggia", "forli", "cesena",
    "frosinone", "genova", "gorizia", "grosseto", "imperia", "isernia", "l'aquila", "aquila",
    "la spezia", "latina", "lecce", "lecco", "livorno", "lodi", "lucca", "macerata", "mantova",
    "massa", "carrara", "matera", "messina", "milano", "modena", "monza", "brianza", "napoli",
    "novara", "nuoro", "oristano", "padova", "palermo", "parma", "pavia", "perugia", "pesaro",
    "urbino", "pescara", "piacenza", "pisa", "pistoia", "pordenone", "potenza", "prato",
    "ragusa", "ravenna", "reggio calabria", "reggio emilia", "rieti", "rimini", "roma",
    "rovigo", "salerno", "sassari", "savona", "siena", "siracusa", "sondrio", "sud sardegna",
    "taranto", "teramo", "terni", "torino", "trapani", "trento", "treviso", "trieste", "udine",
    "varese", "venezia", "verbania", "vercelli", "verona", "vibo valentia", "vicenza", "viterbo",
}

SECTOR_SPLIT_WORDS = (
    "logistica", "trasporti", "spedizioni", "vetrerie", "impianti", "farmaceutici",
    "cosmetics", "cosmetici", "alimentare", "alimentari", "salumi", "caffe",
    "bevande", "packaging", "imballaggi", "serramenti", "infissi", "edilizia",
    "costruzioni", "informatica", "software", "digital", "sistemi", "tecnologie",
    "energia", "rinnovabili", "solare", "ambiente", "servizi", "service",
    "group", "holding", "italia", "ricambi", "gomme", "auto", "mobility",
    "arredamenti", "arreda", "design", "grafica", "stampa", "editoria",
    "agricoltura", "agricola", "vini", "cantine", "medical", "diagnostica",
)

EXCLUDED_ROLE_KEYWORDS = (
    "area manager", "capo area", "capoarea", "district manager",
    "regional manager", "store manager",
)

GENERIC_ALIAS_STOPWORDS = {
    "VETRERE E CRISTALLERIE", "VETRERIE E CRISTALLERIE", "SISTEMI PER L'IMBALLAGGIO",
    "SERVIZI E TRASPORTI", "NUOVE INIZIATIVE IN AGRICOLTURA", "TUSCANY WINE TOURS & SHOP",
}

FUORI_TARGET_PATTERNS = [
    # Agenzie immobiliari
    r"\b(tecnocasa|tecnorete|tempocasa|gabetti|remax|re/max|engel\s*&?\s*v[oö]e?lkers|toscano\s+immobiliare|grimaldi\s+immobiliare|stimacasa|rockagent|dove\.it|immobiliare\.it|casa\.it|agenzia\s+immobiliare|studio\s+immobiliare|mediazioni\s+immobiliari)\b",
    r"(tecnocasaimpresa\.it|tecnocasa\.it|tempocasa\.it|gabetti\.it|remax\.it|engelvoelkers\.com)",
    # Assicurazioni
    r"\b(unipol|unipolsai|generali\s+italia|ag\.?\s*generali|allianz|alleanza\s+assicurazioni|axa\s+assicurazioni|zurich|reale\s+mutua|cattolica\s+assicurazioni|vittoria\s+assicurazioni|sara\s+assicurazioni|groupama|prima\s+assicurazioni|assicurazioni\s+spa|agenzia\s+assicurativa|broker\s+assicurativ[oi])\b",
    r"(unipol\.it|unipolsai\.it|generali\.it|allianz\.it|reale\.it|sara\.it|groupama\.it)",
    # Utility luce/gas/telefonia/consumer
    r"\b(enel\s+energia|eni\s+plenitude|plenitude|edison\s+energia|a2a\s+energia|iren\s+mercato|hera\s+comm|sorgenia|acea\s+energia|illumia|optima\s+italia|tim\s+spa|telecom\s+italia|vodafone|windtre|wind\s*tre|fastweb|iliad|eolo\s+spa|linkem|verisure|sky\s+italia|negozio\s+di\s+telefonia)\b",
    r"(^|[./])(enel\.it|eniplenitude\.com|edison\.it|sorgenia\.it|vodafone\.it|windtre\.it|fastweb\.it|iliad\.it|eolo\.it|verisure\.it)(/|$)",
    # Agenzie per il lavoro / interinali (senza falsi positivi su PMI come 'Umanatec')
    r"\b(adecco|randstad|manpower|gi\s*group|synergie\s+italia|umana\s+s\.?p\.?a|openjobmetis|lavoropi[uù]|etjca|orienta\s+spa|michael\s+page|pagegroup|hays|kelly\s+services|agenzia\s+per\s+il\s+lavoro|lavoro\s+interinale|somministrazione\s+lavoro)\b",
    r"(^|[./])(adecco\.it|randstad\.it|manpower\.it|gigroup\.it|synergie-italia\.it|umana\.it|openjobmetis\.it|maw\.it)(/|$)",
    # Multinazionali / grandi gruppi quotati
    r"\b(san\s*pellegrino\s+spa|nestl[eé]|edenred|wolters\s*kluwer|metro\s+italia|yamaha\s+motor|hilti\s+italia|w[uü]rth|coca[\s\-]?cola|unilever|procter\s*&\s*gamble|poste\s+italiane)\b",
    r"(sanpellegrino-corporate\.it|edenred\.it|wolterskluwer|metro\.it|yamaha-motor\.eu|hilti\.it|wurth\.it)",
    # Network marketing / vendita diretta porta a porta
    r"\b(vorwerk|folletto|bimby|herbalife|amway|chogan|stanhome|avon\s+cosmetics|tupperware|forever\s+living|just\s+italia)\b",
]
FUORI_TARGET_RE = re.compile("|".join(FUORI_TARGET_PATTERNS), re.IGNORECASE)

LEGAL_SUFFIX_RE = re.compile(
    r"\b("
    r"s\.?\s*r\.?\s*l\.?\s*s\.?|s\.?\s*u\.?\s*r\.?\s*l\.?|s\.?\s*r\.?\s*l\.?|"
    r"s\.?\s*p\.?\s*a\.?|s\.?\s*a\.?\s*p\.?\s*a\.?|s\.?\s*a\.?\s*s\.?|"
    r"s\.?\s*n\.?\s*c\.?|s\.?\s*c\.?\s*a\.?\s*r\.?\s*l\.?|s\.?\s*s\.?|"
    r"soc\.?\s*coop\.?|societ[aà]\s+cooperativa|societ[aà]\s+benefit|"
    r"societ[aà]\s+agricola|soc\.?\s*agricola|unipersonale|in\s+liquidazione|"
    r"e\s+c\.?|&\s*c\.?"
    r")(\b|\.)",
    re.IGNORECASE,
)


# ==============================================================================
# HELPER DI PULIZIA AZIENDA, ALIAS, CITTA', P.IVA, URL ED EMAIL
# ==============================================================================
def is_fuori_target(nome_azienda: str, sito_web: str) -> bool:
    return bool(FUORI_TARGET_RE.search(f"{nome_azienda or ''} | {sito_web or ''}"))


def _strip_legal_forms(text: str) -> str:
    if not text:
        return ""
    s = LEGAL_SUFFIX_RE.sub(" ", text)
    s = re.sub(r"\bDI\s+[A-ZÀ-Ú']+(?:\s+[A-ZÀ-Ú']+){1,3}$", " ", s, flags=re.IGNORECASE)
    s = re.sub(r"\s+", " ", s).strip(" .,-/()")
    return s


def clean_company_name(raw_name: str) -> str:
    """Restituisce il nome azienda principale pulito (senza forme societarie o duplicazioni)."""
    if not raw_name:
        return ""
    aliases = extract_company_aliases(raw_name, "")
    if aliases:
        return aliases[0]
    return _strip_legal_forms(raw_name) or raw_name.strip()


def extract_owner_from_company_name(raw_name: str) -> Optional[str]:
    """Intercetta il titolare/socio accomandatario scritto nelle ragioni sociali es. 'SAS DI ROSSI MARIO'."""
    if not raw_name:
        return None
    m = re.search(
        r"\b(?:S\.?A\.?S\.?|S\.?N\.?C\.?|DITTA)\s+DI\s+([A-ZÀ-Ú']+(?:\s+[A-ZÀ-Ú']+){1,3})",
        raw_name.upper(),
    )
    if m:
        cand = re.sub(r"\b(E\s+C\.?|&\s*C\.?)\b.*$", "", m.group(1)).strip(" .,-")
        if 2 <= len(cand.split()) <= 4:
            return cand.upper()
    return None


def humanize_domain_stem(corporate_domain: str) -> List[str]:
    """Ricava varianti leggibili dalla radice del dominio (es. transarnologisticasrl.it -> 'transarno logistica')."""
    if not corporate_domain or "." not in corporate_domain:
        return []
    stem = corporate_domain.split(".")[0].lower().strip()
    stem = re.sub(r"(srl|srls|surl|spa|sas|snc)$", "", stem).strip("-")
    if len(stem) < 3:
        return []

    variants: List[str] = []
    spaced = stem.replace("-", " ").strip()
    if len(spaced) >= 3:
        variants.append(spaced)

    for kw in SECTOR_SPLIT_WORDS:
        if kw in stem and stem != kw:
            idx = stem.find(kw)
            left = stem[:idx].strip("-")
            right = stem[idx + len(kw):].strip("-")
            parts = [p for p in (left, kw, right) if p]
            if len(parts) >= 2 and all(len(p) >= 2 for p in parts):
                human = " ".join(parts).strip()
                if human not in variants:
                    variants.insert(0, human)
                break
    return variants[:2]


def extract_company_aliases(raw_name: str, corporate_domain: str = "") -> List[str]:
    """
    Divide ragioni sociali composte con '-' o '(...)' in alias puliti e distinti,
    aggiungendo la radice del dominio per neutralizzare refusi nel CRM (es. TRANSAMO vs TRANSARNO).
    """
    aliases: List[str] = []

    def add_alias(val: str) -> None:
        v = _strip_legal_forms(val)
        # Evita ripetizioni adiacenti es. 'DAMAS DAMAS IMPIANTI'
        words: List[str] = []
        for w in v.split():
            if not words or words[-1].upper() != w.upper():
                words.append(w)
        v = " ".join(words).strip(" .,-")
        if len(v) < 2 or v.upper() in GENERIC_ALIAS_STOPWORDS:
            return
        if v.upper() not in {a.upper() for a in aliases}:
            aliases.append(v)

    if raw_name:
        paren_items = re.findall(r"\(([^)]+)\)", raw_name)
        base = re.sub(r"\([^)]*\)", " ", raw_name)
        # Splitta su ' - ', 'SRL-', 'SAS-', '/' ma preserva trattini interni tipo 'E-POWER'
        chunks = re.split(r"\s+[\-–—/]\s*|\s*[\-–—/]\s+|(?<=\bSRL)[\-–—]|(?<=\bSAS)[\-–—]|(?<=\bSPA)[\-–—]|(?<=\bSNC)[\-–—]", base, flags=re.IGNORECASE)
        if len(chunks) > 1:
            cleaned_chunks = [
                _strip_legal_forms(c) for c in chunks
                if _strip_legal_forms(c) and _strip_legal_forms(c).upper() not in GENERIC_ALIAS_STOPWORDS
            ]
            # Se il primo pezzo è una singola parola contenuta nel secondo (es. 'DAMAS' vs 'DAMAS IMPIANTI'), metti per primo quello specifico
            if (
                len(cleaned_chunks) >= 2
                and len(cleaned_chunks[0].split()) == 1
                and cleaned_chunks[0].upper() in cleaned_chunks[1].upper().split()
            ):
                cleaned_chunks = [cleaned_chunks[1], cleaned_chunks[0]] + cleaned_chunks[2:]
            for c in cleaned_chunks:
                add_alias(c)
        else:
            add_alias(base)

        for p in paren_items:
            add_alias(p)

    for dom_var in humanize_domain_stem(corporate_domain):
        add_alias(dom_var)

    return aliases[:4]


def parse_city_components(raw_city: str) -> Tuple[str, str]:
    """
    Separa il comune dal capoluogo di provincia accodato (es. 'GUIDONIA MONTICELLO ROMA' -> ('GUIDONIA MONTICELLO', 'ROMA'))
    senza mai forzare virgolette esatte che rompono Google Search in presenza di refusi.
    """
    if not raw_city:
        return "", ""
    c = re.sub(r"\([^)]*\)", " ", str(raw_city))
    c = re.split(r"\bE\s+ALTRE\s+SEDI\b|\bE\b|/|,", c, maxsplit=1, flags=re.IGNORECASE)[0]
    tokens = [t for t in c.strip().split() if t]
    if len(tokens) >= 2 and re.fullmatch(r"[A-Za-z]{2}", tokens[-1]):
        tokens = tokens[:-1]
    if not tokens:
        return "", ""
    if len(tokens) == 1:
        only = "Brescia" if tokens[0].lower() == "bresca" else tokens[0]
        return only, only

    last_two = " ".join(tokens[-2:]).lower()
    last_one = tokens[-1].lower()
    if len(tokens) >= 3 and last_two in ITALIAN_PROVINCES:
        return " ".join(tokens[:-2]), " ".join(tokens[-2:])
    if len(tokens) >= 2 and last_one in ITALIAN_PROVINCES:
        prov = "Brescia" if last_one == "bresca" else tokens[-1]
        return " ".join(tokens[:-1]), prov
    return " ".join(tokens), tokens[-1]


def clean_city_for_query(raw_city: str) -> str:
    comune, prov = parse_city_components(raw_city)
    if comune and prov and comune.lower() != prov.lower():
        return f"{comune} {prov}"
    return comune or prov


def is_italian_piva(digits: str) -> bool:
    """Checksum matematico ufficiale Agenzia delle Entrate per Partita IVA italiana a 11 cifre."""
    if not re.fullmatch(r"\d{11}", digits) or digits == "00000000000":
        return False
    prov = int(digits[7:10])
    if not ((1 <= prov <= 110) or prov in (120, 121, 888, 999)):
        return False
    odd_sum = sum(int(digits[i]) for i in range(0, 10, 2))
    even_sum = 0
    for i in range(1, 10, 2):
        doubled = int(digits[i]) * 2
        even_sum += doubled - 9 if doubled > 9 else doubled
    expected_check = (10 - ((odd_sum + even_sum) % 10)) % 10
    return int(digits[10]) == expected_check


def normalize_italian_phone(raw_phone: str) -> Optional[str]:
    """Normalizza fissi/mobili italiani in '+39 <cifre>' escludendo Partite IVA che iniziano per 0."""
    if not raw_phone:
        return None
    s = raw_phone.strip()
    s = re.sub(r"^(tel\.?|telefono|phone|mob\.?|cell\.?|whatsapp)[:\s]*", "", s, flags=re.IGNORECASE)
    s = re.sub(r"\(\s*0\s*\)", "0", s)
    has_plus = s.lstrip().startswith("+")
    digits = re.sub(r"\D", "", s)
    if not digits:
        return None

    if has_plus and not digits.startswith("39"):
        return None
    if digits.startswith("0039"):
        digits = digits[4:]
    elif digits.startswith("39") and len(digits) >= 11:
        cand = digits[2:]
        if cand.startswith(("0", "3")) and 8 <= len(cand) <= 11:
            digits = cand

    if digits.startswith(("800", "803", "840", "848", "199", "892", "895", "899")):
        return None

    if digits.startswith("0"):
        if not (8 <= len(digits) <= 11):
            return None
        if len(digits) == 11 and is_italian_piva(digits):
            return None
    elif digits.startswith("3"):
        if not (9 <= len(digits) <= 10):
            return None
    else:
        return None

    if len(set(digits[2:])) <= 1 or "1234567" in digits:
        return None

    return f"+39 {digits}"


def is_portal_or_social_host(host: str) -> bool:
    h = (host or "").lower().split(":")[0].strip(".")
    if not h:
        return True
    if DIRECTORY_HOST_REGEX.search(h):
        return True
    return any(h == p.strip(".") or h.endswith("." + p.strip(".")) or p in h for p in PORTAL_OR_SOCIAL_DOMAINS)


def is_portal_or_social_url(url: str) -> bool:
    if not url:
        return True
    return is_portal_or_social_host(urlparse(url).netloc or "")


def sanitize_and_classify_url(raw_url: str) -> Tuple[Optional[str], bool, Optional[str]]:
    """
    Corregge refusi URL e identifica celle vuote / 'non trovato' / social / portali / directory.
    Restituisce: (clean_url_o_None, richiede_serper, telefono_recuperato_da_col_B).
    """
    if not raw_url or not str(raw_url).strip():
        return None, True, None

    s = str(raw_url).strip()
    low = s.lower()

    stripped_proto = re.sub(r"^https?://", "", s, flags=re.IGNORECASE).strip()
    if re.fullmatch(r"[\d\s\+\-\./()]{8,18}", stripped_proto):
        rescued = normalize_italian_phone(stripped_proto)
        if rescued:
            return None, True, rescued

    if any(phrase in low for phrase in NON_URL_PHRASES):
        return None, True, None

    embedded = list(re.finditer(r"(?:h?ttps?://|www\.)[^\s\t\"'<>]+", s, flags=re.IGNORECASE))
    if len(embedded) >= 2:
        s = embedded[-1].group(0)
    elif len(embedded) == 1 and " " in s:
        s = embedded[0].group(0)

    s = re.sub(r"^https?://h?ttps?://", "https://", s, flags=re.IGNORECASE)
    s = re.sub(r"^ttps://", "https://", s, flags=re.IGNORECASE)
    s = re.sub(r"^ttp://", "http://", s, flags=re.IGNORECASE)
    s = re.sub(r"^(https?:)/{3,}", r"\1//", s, flags=re.IGNORECASE)

    if " " not in s and "," in s:
        s = s.replace(",", ".")
    if " " in s:
        return None, True, None
    if not re.match(r"^https?://", s, flags=re.IGNORECASE):
        s = "https://" + s.lstrip("/")

    try:
        parsed = urlparse(s)
        host = (parsed.netloc or "").lower().split(":")[0].strip(".")
        tld = host.rsplit(".", 1)[-1] if "." in host else ""
        if not host or "." not in host or not re.fullmatch(r"[a-z]{2,18}", tld):
            return None, True, None
        if is_portal_or_social_host(host):
            return None, True, None
        path = parsed.path if parsed.path else "/"
        return f"{parsed.scheme.lower()}://{host}{path}", False, None
    except Exception:
        return None, True, None


def extract_corporate_domain(url_or_host: str, verified_company_email: Optional[str] = None) -> str:
    if verified_company_email and "@" in verified_company_email:
        mail_dom = verified_company_email.split("@", 1)[1].lower().strip()
        if (
            mail_dom
            and mail_dom not in PERSONAL_EMAIL_DOMAINS
            and not any(p in mail_dom for p in PEC_FRAGMENTS)
            and not is_portal_or_social_host(mail_dom)
        ):
            return mail_dom
    if not url_or_host:
        return ""
    cand = url_or_host if "://" in url_or_host else f"https://{url_or_host}"
    host = (urlparse(cand).netloc or "").lower().split(":")[0].strip(".")
    parts = [p for p in host.split(".") if p]
    while len(parts) > 2 and parts[0] in TECHNICAL_SUBDOMAINS:
        parts.pop(0)
    domain = ".".join(parts)
    if domain in PERSONAL_EMAIL_DOMAINS or is_portal_or_social_host(domain):
        return ""
    return domain


def is_valid_corporate_email(email: str) -> bool:
    if not email or "@" not in email:
        return False
    e = email.strip().lower().strip(".,;:()[]<>\"'")
    if not re.fullmatch(r"[a-z0-9._%+\-]+@[a-z0-9.\-]+\.[a-z]{2,15}", e):
        return False
    local, dom = e.split("@", 1)
    if len(local) < 2 or dom in PERSONAL_EMAIL_DOMAINS:
        return False
    if is_portal_or_social_host(dom):
        return False
    if any(p in e for p in PEC_FRAGMENTS):
        return False
    if any(f in e for f in FAKE_EMAIL_FRAGMENTS):
        return False
    return True


def is_generic_role_email(email: str) -> bool:
    if not email or "@" not in email:
        return False
    local = email.split("@", 1)[0].lower().strip()
    if local in ROLE_LOCAL_PARTS:
        return True
    return any(
        local.startswith(pref)
        for pref in ("info", "commercial", "vendit", "amm", "segret", "contatt", "ordini", "uff", "clienti", "export", "sales", "hr", "assistenza")
    )


def decode_cfemail(hex_str: str) -> str:
    """Decodifica gli indirizzi email offuscati da Cloudflare (__cf_email__ / data-cfemail)."""
    try:
        r = int(hex_str[:2], 16)
        return "".join(
            chr(int(hex_str[i:i + 2], 16) ^ r)
            for i in range(2, len(hex_str), 2)
        )
    except Exception:
        return ""


def extract_all_valid_emails_from_text(raw_text: str) -> Set[str]:
    if not raw_text:
        return set()
    unescaped = html.unescape(raw_text)
    deobf = re.sub(
        r"\s*(?:\[at\]|\(at\)|\[chiocciola\]|\(chiocciola\))\s*",
        "@",
        unescaped,
        flags=re.IGNORECASE,
    )
    deobf = re.sub(r"\s*(?:\[dot\]|\(dot\)|\[punto\])\s*", ".", deobf, flags=re.IGNORECASE)
    found: Set[str] = set()
    for m in re.findall(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,12}", deobf):
        clean_m = m.lower().strip(".,;:()[]<>\"'")
        if is_valid_corporate_email(clean_m):
            found.add(clean_m)
    return found


def strip_accents(text: str) -> str:
    norm = unicodedata.normalize("NFKD", text)
    return "".join(c for c in norm if not unicodedata.combining(c))


def split_italian_person_name(full_name: str) -> Tuple[str, str]:
    """Separa Nome (anche doppio, tutto attaccato) e Cognome (anche con Di/De/Della/D', tutto attaccato)."""
    if not full_name:
        return "", ""
    cleaned = strip_accents(full_name.lower())
    cleaned = re.sub(r"['’`\-]", " ", cleaned)
    cleaned = re.sub(r"[^a-z\s]", " ", cleaned)
    titles = {"dott", "dottssa", "dr", "ing", "avv", "rag", "geom", "arch", "sig", "sigra", "prof", "cav", "mr", "ms", "rag"}
    tokens = [t for t in cleaned.split() if t not in titles and (len(t) > 1 or t == "d")]
    if len(tokens) < 2:
        return "", ""

    merged: List[str] = []
    idx = 0
    while idx < len(tokens):
        if tokens[idx] == "d" and idx + 1 < len(tokens):
            merged.append("d" + tokens[idx + 1])
            idx += 2
        else:
            merged.append(tokens[idx])
            idx += 1

    if len(merged) < 2:
        return "", ""

    surname_start = len(merged) - 1
    while surname_start > 1 and merged[surname_start - 1] in SURNAME_PARTICLES:
        surname_start -= 1

    return "".join(merged[:surname_start]), "".join(merged[surname_start:])


_MX_CACHE: Dict[str, bool] = {}


def domain_has_mx_or_mail(domain: str) -> bool:
    """Verifica rapida DNS-over-HTTPS (Google DNS) che il dominio abbia record MX o A attivi."""
    dom = (domain or "").lower().strip()
    if not dom or "." not in dom:
        return False
    if dom in _MX_CACHE:
        return _MX_CACHE[dom]
    try:
        resp = requests.get(
            "https://dns.google/resolve",
            params={"name": dom, "type": "MX"},
            timeout=4,
        )
        if resp.status_code == 200:
            data = resp.json()
            answers = data.get("Answer") or []
            if answers:
                _MX_CACHE[dom] = True
                return True
            # Se NXDOMAIN (Status == 3), il dominio non esiste proprio
            if data.get("Status") == 3:
                _MX_CACHE[dom] = False
                return False
    except Exception:
        pass
    # Fallback conservativo in caso di timeout DNS temporaneo
    _MX_CACHE[dom] = True
    return True


def resolve_best_referente_email(
    full_name: str,
    corporate_domain: str,
    observed_emails: Set[str],
    ai_suggested_email: Optional[str] = None,
) -> Optional[str]:
    """
    Motore a 3 livelli per determinare la miglior Email Referente:
    1. Match reale verificato tra le email osservate sul sito/web o suggerita dal testo.
    2. Adattamento automatico allo schema email nominativo usato dall'azienda (es. n.cognome@ vs nome.cognome@).
    3. Costruzione standard nome.cognome@dominio_aziendale previa verifica DNS MX del dominio.
    """
    dom = (corporate_domain or "").lower().strip()
    if not dom or dom in PERSONAL_EMAIL_DOMAINS or any(p in dom for p in PEC_FRAGMENTS) or is_portal_or_social_host(dom):
        return None

    nome, cognome = split_italian_person_name(full_name)
    if not nome or not cognome:
        return None

    same_dom_emails = {
        e.lower().strip()
        for e in observed_emails
        if is_valid_corporate_email(e) and e.lower().strip().endswith("@" + dom)
    }

    if ai_suggested_email and "@" in ai_suggested_email:
        cand_ai = ai_suggested_email.lower().strip()
        if (
            is_valid_corporate_email(cand_ai)
            and cand_ai.endswith("@" + dom)
            and not is_generic_role_email(cand_ai)
        ):
            same_dom_emails.add(cand_ai)

    # Livello 1: Verifica se l'email reale del referente è già apparsa sul sito o su Google
    direct_candidates = [
        f"{nome}.{cognome}@{dom}",
        f"{nome[0]}.{cognome}@{dom}",
        f"{nome}{cognome}@{dom}",
        f"{nome[0]}{cognome}@{dom}",
        f"{cognome}.{nome}@{dom}",
        f"{cognome}@{dom}",
        f"{nome}@{dom}",
        f"{nome}_{cognome}@{dom}",
        f"{nome}-{cognome}@{dom}",
    ]
    for dc in direct_candidates:
        if dc in same_dom_emails:
            return dc

    if len(cognome) >= 4:
        for obs in same_dom_emails:
            loc = obs.split("@", 1)[0]
            if not is_generic_role_email(obs) and cognome in loc:
                rem = loc.replace(cognome, "").strip("._-")
                if rem in ("", nome, nome[0]):
                    return obs

    if not domain_has_mx_or_mail(dom):
        return None

    # Livello 2: Clona lo schema email aziendale osservato su altri dipendenti dello stesso dominio
    personal_locals = [
        e.split("@", 1)[0]
        for e in same_dom_emails
        if not is_generic_role_email(e)
    ]
    for loc in personal_locals:
        if re.fullmatch(r"[a-z]\.[a-z]{3,}", loc):
            cand = f"{nome[0]}.{cognome}@{dom}"
            return cand if is_valid_corporate_email(cand) else None
        if re.fullmatch(r"[a-z]{2,}\.[a-z]{2,}", loc):
            cand = f"{nome}.{cognome}@{dom}"
            return cand if is_valid_corporate_email(cand) else None
        if re.fullmatch(r"[a-z]_[a-z]{3,}", loc):
            cand = f"{nome[0]}_{cognome}@{dom}"
            return cand if is_valid_corporate_email(cand) else None
        if re.fullmatch(r"[a-z]{2,}_[a-z]{2,}", loc):
            cand = f"{nome}_{cognome}@{dom}"
            return cand if is_valid_corporate_email(cand) else None

    # Livello 3: Default nome.cognome@dominio_aziendale tutto attaccato senza spazi
    default_cand = f"{nome}.{cognome}@{dom}"
    return default_cand if is_valid_corporate_email(default_cand) else None


def build_direct_referente_email(full_name: str, corporate_domain: str) -> str:
    return resolve_best_referente_email(full_name, corporate_domain, set()) or ""


# ==============================================================================
# CLIENT SERPER.DEV (SEARCH + KNOWLEDGE GRAPH + GOOGLE MAPS)
# ==============================================================================
class SerperClient:
    def __init__(self, api_key: str) -> None:
        self.api_key = api_key.strip()
        self.session = requests.Session()
        self.session.headers.update({
            "X-API-KEY": self.api_key,
            "Content-Type": "application/json",
        })

    def _post(self, endpoint: str, query: str, num: int = 8) -> Dict[str, Any]:
        if not self.api_key or not query.strip():
            return {}
        try:
            resp = self.session.post(
                f"https://google.serper.dev/{endpoint}",
                json={"q": query, "gl": "it", "hl": "it", "num": num},
                timeout=12,
            )
            if resp.status_code == 200:
                return resp.json()
            logger.warning("Serper %s HTTP %s per query '%s'", endpoint, resp.status_code, query)
        except Exception as exc:
            logger.warning("Errore Serper %s '%s': %s", endpoint, query, exc)
        return {}

    def search(self, query: str, num: int = 8) -> Dict[str, Any]:
        return self._post("search", query, num=num)

    def maps(self, query: str) -> Dict[str, Any]:
        return self._post("maps", query, num=5)

    def discover_official_site_and_phone(
        self, nome_azienda: str, citta: str
    ) -> Tuple[Optional[str], Optional[str], Set[str]]:
        """Cerca il vero dominio ufficiale (escludendo directory/marketplace), telefono e email da snippet."""
        aliases = extract_company_aliases(nome_azienda, "")
        primary_name = aliases[0] if aliases else nome_azienda
        comune, prov = parse_city_components(citta)
        city_hint = f"{comune} {prov}".strip() if (comune or prov) else ""

        queries: List[str] = []
        if city_hint:
            queries.append(f'"{primary_name}" {city_hint} contatti telefono')
        queries.append(f'"{nome_azienda}" contatti telefono')

        found_url: Optional[str] = None
        found_phone: Optional[str] = None
        snippet_emails: Set[str] = set()

        for q in queries:
            data = self.search(q, num=8)
            if not data:
                continue

            kg = data.get("knowledgeGraph") or {}
            if not found_phone and kg.get("phoneNumber"):
                found_phone = normalize_italian_phone(str(kg["phoneNumber"]))
            if not found_url and kg.get("website"):
                u, bad, _ = sanitize_and_classify_url(str(kg["website"]))
                if u and not bad and not is_portal_or_social_url(u):
                    found_url = u

            for place in data.get("places") or []:
                if not found_phone and place.get("phoneNumber"):
                    found_phone = normalize_italian_phone(str(place["phoneNumber"]))
                if not found_url and place.get("website"):
                    u, bad, _ = sanitize_and_classify_url(str(place["website"]))
                    if u and not bad and not is_portal_or_social_url(u):
                        found_url = u

            for item in data.get("organic") or []:
                link = item.get("link") or ""
                snippet = item.get("snippet") or ""
                snippet_emails.update(extract_all_valid_emails_from_text(snippet))
                if not found_url:
                    u, bad, _ = sanitize_and_classify_url(link)
                    if u and not bad and not is_portal_or_social_url(u):
                        parsed = urlparse(u)
                        found_url = f"{parsed.scheme}://{parsed.netloc}/"
                if not found_phone and snippet:
                    found_phone = extract_best_phone_from_text(snippet)

            if found_url:
                break

        if not found_url or not found_phone:
            maps_q = f"{primary_name} {prov or comune}".strip()
            maps_data = self.maps(maps_q)
            for place in maps_data.get("places") or []:
                if not found_phone and place.get("phoneNumber"):
                    found_phone = normalize_italian_phone(str(place["phoneNumber"]))
                if not found_url and place.get("website"):
                    u, bad, _ = sanitize_and_classify_url(str(place["website"]))
                    if u and not bad and not is_portal_or_social_url(u):
                        found_url = u
                if found_url and found_phone:
                    break

        return found_url, found_phone, snippet_emails


# ==============================================================================
# SCRAPER WEB PROFONDO (HOME, CONTATTI, CHI SIAMO/TEAM, PRIVACY/IUBENDA, CLOUDFLARE)
# ==============================================================================
def safe_fetch_html(session: requests.Session, url: str) -> Tuple[str, str]:
    if not url or re.search(r"\.(pdf|zip|rar|jpg|jpeg|png|gif|mp4|mp3|doc|docx|xls|xlsx)(\?|$)", url, re.I):
        return "", url
    for verify_ssl in (True, False):
        try:
            with session.get(
                url,
                headers=HTTP_HEADERS,
                timeout=(6, 10),
                allow_redirects=True,
                stream=True,
                verify=verify_ssl,
            ) as resp:
                if resp.status_code >= 400:
                    return "", resp.url
                ctype = (resp.headers.get("Content-Type") or "").lower()
                if ctype and not any(t in ctype for t in ("text/html", "application/xhtml", "text/plain")):
                    return "", resp.url
                chunks: List[bytes] = []
                total = 0
                for chunk in resp.iter_content(chunk_size=32768):
                    if not chunk:
                        continue
                    chunks.append(chunk)
                    total += len(chunk)
                    if total >= MAX_HTML_BYTES:
                        break
                raw_bytes = b"".join(chunks)
                enc = resp.encoding or "utf-8"
                try:
                    html_str = raw_bytes.decode(enc, errors="replace")
                except LookupError:
                    html_str = raw_bytes.decode("utf-8", errors="replace")
                return html_str, resp.url
        except requests.exceptions.SSLError:
            if not verify_ssl:
                return "", url
            continue
        except Exception:
            return "", url
    return "", url


def extract_best_phone_from_text(text: str) -> Optional[str]:
    if not text:
        return None
    pattern = re.compile(
        r"(?:\+39|0039)?[\s\.\-]*(?:0\d{1,3}|3\d{2})[\s\.\-/]*\d{2,4}[\s\.\-/]*\d{3,6}"
    )
    prioritized: List[str] = []
    regular: List[str] = []

    for match in pattern.finditer(text):
        start = match.start()
        prefix_ctx = text[max(0, start - 30):start].lower()
        if any(bad in prefix_ctx for bad in ("p.iva", "p. iva", "partita iva", "iva", "c.f", "cod. fisc", "fax", "rea", "cap. soc")):
            continue
        norm = normalize_italian_phone(match.group(0))
        if not norm:
            continue
        if any(good in prefix_ctx for good in ("tel", "chiama", "cell", "mob", "sede", "uffici", "contatt")):
            prioritized.append(norm)
        else:
            regular.append(norm)

    if prioritized:
        return prioritized[0]
    if regular:
        return regular[0]
    return None


def rank_corporate_emails(emails: Set[str], site_domain: str) -> Optional[str]:
    valid = [e for e in emails if is_valid_corporate_email(e)]
    if not valid:
        return None

    preferred_prefixes = (
        "info@", "commerciale@", "vendite@", "sales@",
        "contatti@", "segreteria@", "amministrazione@", "ufficio@", "ordini@",
    )

    def score(email: str) -> Tuple[int, int, int, int]:
        _, dom = email.split("@", 1)
        same_dom = 1 if (site_domain and (dom == site_domain or dom.endswith("." + site_domain))) else 0
        pref = 1 if any(email.startswith(p) for p in preferred_prefixes) else 0
        is_role = 1 if is_generic_role_email(email) else 0
        return (same_dom, pref, is_role, -len(email))

    valid.sort(key=score, reverse=True)
    return valid[0]


def _extract_jsonld_people_and_contacts(soup: BeautifulSoup) -> Tuple[List[str], Set[str], List[str]]:
    """Estrae founder, employee, member, email e telephone dai blocchi JSON-LD schema.org."""
    excerpts: List[str] = []
    emails: Set[str] = set()
    phones: List[str] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for key in ("email",):
                val = node.get(key)
                if isinstance(val, str):
                    emails.update(extract_all_valid_emails_from_text(val))
            for key in ("telephone",):
                val = node.get(key)
                if isinstance(val, str):
                    p = normalize_italian_phone(val)
                    if p:
                        phones.append(p)
            for role_key in ("founder", "founders", "employee", "employees", "member", "author", "legalName"):
                val = node.get(role_key)
                if isinstance(val, str) and len(val.strip()) >= 3:
                    excerpts.append(f"{role_key}: {val.strip()[:120]}")
                elif isinstance(val, dict) and val.get("name"):
                    job = val.get("jobTitle") or role_key
                    excerpts.append(f"{val.get('name')} ({job})")
                elif isinstance(val, list):
                    for sub in val:
                        if isinstance(sub, dict) and sub.get("name"):
                            job = sub.get("jobTitle") or role_key
                            excerpts.append(f"{sub.get('name')} ({job})")
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    for script in soup.find_all("script", type=re.compile(r"ld\+json", re.I)):
        raw = script.string or script.get_text() or ""
        if not raw.strip():
            continue
        try:
            walk(json.loads(raw))
        except Exception:
            continue
    return excerpts[:5], emails, phones


def scrape_site_contacts_and_legal(base_url: str) -> Dict[str, Any]:
    """
    Visita Homepage, Contatti, Chi Siamo/Team e Privacy/Iubenda estraendo:
    - Email Azienda generica
    - Tutte le email aziendali osservate (incluse Cloudflare data-cfemail) per inferenza pattern
    - Telefono Outbound normalizzato
    - Estratti ricchi su Titolare / Amministratore / Team Commerciale
    """
    result: Dict[str, Any] = {
        "final_url": base_url,
        "email_azienda": None,
        "all_emails": set(),
        "phone": None,
        "page_title": None,
        "legal_excerpt": "",
    }
    if not base_url:
        return result

    session = requests.Session()
    home_html, final_home_url = safe_fetch_html(session, base_url)
    if not home_html:
        return result

    if final_home_url and not is_portal_or_social_url(final_home_url):
        parsed_final = urlparse(final_home_url)
        result["final_url"] = f"{parsed_final.scheme}://{parsed_final.netloc}/"
    site_root = result["final_url"] or base_url
    site_domain = extract_corporate_domain(site_root)
    site_netloc = urlparse(site_root).netloc.lower()

    contact_urls: List[str] = []
    about_team_urls: List[str] = []
    privacy_urls: List[str] = []

    soup_home = BeautifulSoup(home_html, "html.parser")
    if soup_home.title and soup_home.title.string:
        result["page_title"] = soup_home.title.string.strip()[:120]

    for a in soup_home.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        full_u = urljoin(site_root, href)
        u_netloc = urlparse(full_u).netloc.lower()
        low_h = (href + " " + a.get_text(" ", strip=True)).lower()

        # Cattura anche privacy policy Iubenda ospitate esternamente ma linkate nel footer aziendale
        if "iubenda.com/privacy-policy/" in full_u.lower() and full_u not in privacy_urls:
            privacy_urls.append(full_u)
            continue

        if u_netloc != site_netloc:
            continue

        if any(k in low_h for k in ("contatt", "contact", "sede", "dove-siamo")) and full_u not in contact_urls:
            contact_urls.append(full_u)
        elif any(k in low_h for k in ("team", "chi-siamo", "chisiamo", "about", "azienda", "company", "management", "persone", "staff", "organigramma")) and full_u not in about_team_urls:
            about_team_urls.append(full_u)
        elif any(k in low_h for k in ("privacy", "note-legali", "legal", "impressum", "dati-societari")) and full_u not in privacy_urls:
            privacy_urls.append(full_u)

    pages_to_scan = [(site_root, home_html)]
    candidate_subpages: List[str] = []
    candidate_subpages.extend(contact_urls[:1] or [urljoin(site_root, "/contatti")])
    candidate_subpages.extend(about_team_urls[:2] or [urljoin(site_root, "/chi-siamo")])
    candidate_subpages.extend(privacy_urls[:1] or [urljoin(site_root, "/privacy-policy")])
    for fallback_p in (urljoin(site_root, "/contatti"), urljoin(site_root, "/privacy-policy")):
        if fallback_p not in candidate_subpages:
            candidate_subpages.append(fallback_p)

    visited = {site_root.rstrip("/")}
    for sub_u in candidate_subpages[:5]:
        norm_u = sub_u.rstrip("/")
        if norm_u in visited:
            continue
        visited.add(norm_u)
        sub_html, _ = safe_fetch_html(session, sub_u)
        if sub_html:
            pages_to_scan.append((sub_u, sub_html))

    emails_found: Set[str] = set()
    tel_href_candidates: List[str] = []
    text_phone_candidates: List[str] = []
    governance_snippets: List[str] = []

    gov_kw_re = re.compile(
        r"(direttore\s+commerciale|responsabile\s+commerciale|responsabile\s+vendite|"
        r"sales\s+manager|sales\s+director|export\s+manager|hr\s+manager|risorse\s+umane|"
        r"legale\s+rappresentante|amministratore\s+unico|amministratore\s+delegato|"
        r"amministratore|titolare\s+del\s+trattamento|presidente|ceo|fondatore|founder|socio)",
        re.IGNORECASE,
    )

    for page_u, html_doc in pages_to_scan:
        is_external_iubenda = "iubenda.com" in page_u.lower()
        soup = BeautifulSoup(html_doc, "html.parser")

        j_excerpts, j_emails, j_phones = _extract_jsonld_people_and_contacts(soup)
        for je in j_excerpts:
            if je not in governance_snippets:
                governance_snippets.append(je)
        if not is_external_iubenda:
            emails_found.update(j_emails)
            for jp in j_phones:
                if jp not in tel_href_candidates:
                    tel_href_candidates.append(jp)

        # Decodifica Cloudflare Email Protection (__cf_email__ / data-cfemail)
        for cf_tag in soup.find_all(attrs={"data-cfemail": True}):
            decoded = decode_cfemail(str(cf_tag.get("data-cfemail") or ""))
            if is_valid_corporate_email(decoded):
                emails_found.add(decoded.lower())

        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            if "/cdn-cgi/l/email-protection#" in href:
                cf_hex = href.split("#", 1)[1].strip()
                decoded = decode_cfemail(cf_hex)
                if is_valid_corporate_email(decoded):
                    emails_found.add(decoded.lower())
            elif href.lower().startswith("mailto:"):
                raw_m = html.unescape(href[7:].split("?", 1)[0]).strip()
                if is_valid_corporate_email(raw_m):
                    emails_found.add(raw_m.lower())
            elif href.lower().startswith("tel:") and not is_external_iubenda:
                norm_p = normalize_italian_phone(href[4:])
                if norm_p and norm_p not in tel_href_candidates:
                    tel_href_candidates.append(norm_p)

        for tag in soup(["script", "style", "noscript", "svg"]):
            tag.decompose()

        visible_text = soup.get_text("\n", strip=True)
        emails_found.update(extract_all_valid_emails_from_text(visible_text))

        if not is_external_iubenda:
            p_cand = extract_best_phone_from_text(visible_text)
            if p_cand and p_cand not in text_phone_candidates:
                text_phone_candidates.append(p_cand)

        # Estrae finestre di contesto fino a 450 caratteri intorno alle keyword di ruolo/governance
        flat_text = re.sub(r"\s+", " ", visible_text)
        for m in gov_kw_re.finditer(flat_text):
            start = max(0, m.start() - 120)
            end = min(len(flat_text), m.end() + 280)
            win = flat_text[start:end].strip()
            if len(win) >= 20 and win not in governance_snippets:
                governance_snippets.append(win)
                if len(governance_snippets) >= 8:
                    break

    result["all_emails"] = emails_found
    result["email_azienda"] = rank_corporate_emails(emails_found, site_domain)
    result["phone"] = (
        tel_href_candidates[0]
        if tel_href_candidates
        else (text_phone_candidates[0] if text_phone_candidates else None)
    )
    result["legal_excerpt"] = " | ".join(governance_snippets[:6])[:1200]
    return result


# ==============================================================================
# POOL MULTI-CHIAVE GEMINI FLASH CON ROTAZIONE E THINKING_BUDGET=0
# ==============================================================================
class GeminiFlashPool:
    DEFAULT_FLASH_MODELS = [
        "gemini-2.5-flash",
        "gemini-2.5-flash-lite",
        "gemini-2.0-flash",
        "gemini-2.0-flash-lite",
    ]

    def __init__(self) -> None:
        self.keys = self._load_api_keys()
        if not self.keys:
            raise RuntimeError("Nessuna chiave GEMINI_API_KEY trovata nelle variabili d'ambiente.")
        self.session = requests.Session()
        self.models = self._discover_flash_models(self.keys[0])
        self.slots: List[Tuple[str, str]] = [
            (k, m) for m in self.models for k in self.keys
        ]
        self.cursor = 0
        logger.info(
            "Pool Gemini pronto: %d chiavi x %d modelli flash (%s)",
            len(self.keys),
            len(self.models),
            ", ".join(self.models),
        )

    @staticmethod
    def _load_api_keys() -> List[str]:
        seen: Set[str] = set()
        ordered: List[str] = []

        for part in os.getenv("GEMINI_API_KEY", "").split(","):
            k = part.strip()
            if k and k not in seen:
                seen.add(k)
                ordered.append(k)

        for i in range(2, 15):
            for part in os.getenv(f"GEMINI_API_KEY_{i}", "").split(","):
                k = part.strip()
                if k and k not in seen:
                    seen.add(k)
                    ordered.append(k)

        return ordered

    def _discover_flash_models(self, sample_key: str) -> List[str]:
        try:
            resp = self.session.get(
                f"https://generativelanguage.googleapis.com/v1beta/models?key={sample_key}",
                timeout=10,
            )
            if resp.status_code == 200:
                items = resp.json().get("models") or []
                available: List[str] = []
                for m in items:
                    name = (m.get("name") or "").replace("models/", "")
                    methods = m.get("supportedGenerationMethods") or []
                    low = name.lower()
                    if "generateContent" not in methods or "flash" not in low:
                        continue
                    if any(excl in low for excl in ("tts", "image", "audio", "vision", "live", "thinking")):
                        continue
                    available.append(name)
                if available:
                    ranked = [m for m in self.DEFAULT_FLASH_MODELS if m in available]
                    extras = [m for m in available if m not in ranked]
                    return (ranked + extras)[:6]
        except Exception as exc:
            logger.warning("Discovery modelli Gemini non riuscita, uso fallback statico: %s", exc)
        return list(self.DEFAULT_FLASH_MODELS)

    def generate_single_decision_maker(self, prompt: str) -> str:
        total_slots = len(self.slots)
        attempts = min(total_slots, 24)

        for _ in range(attempts):
            api_key, model = self.slots[self.cursor % total_slots]
            self.cursor = (self.cursor + 1) % total_slots

            gen_config: Dict[str, Any] = {
                "temperature": 0.1,
                "maxOutputTokens": 140,
                "thinkingConfig": {"thinkingBudget": 0},
            }
            payload = {
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": gen_config,
            }
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
            try:
                resp = self.session.post(url, json=payload, timeout=18)
                if resp.status_code == 200:
                    candidates = resp.json().get("candidates") or []
                    if candidates:
                        parts = (candidates[0].get("content") or {}).get("parts") or []
                        text = "".join(p.get("text", "") for p in parts).strip()
                        if text:
                            return text
                elif resp.status_code == 400:
                    payload["generationConfig"].pop("thinkingConfig", None)
                    resp2 = self.session.post(url, json=payload, timeout=18)
                    if resp2.status_code == 200:
                        candidates = resp2.json().get("candidates") or []
                        if candidates:
                            parts = (candidates[0].get("content") or {}).get("parts") or []
                            text = "".join(p.get("text", "") for p in parts).strip()
                            if text:
                                return text
                elif resp.status_code in (429, 500, 503):
                    time.sleep(0.5)
                    continue
            except Exception as exc:
                logger.warning("Errore chiamata Gemini (%s): %s", model, exc)
                continue

        return "NESSUNO | NESSUNO | NESSUNA"


# ==============================================================================
# RICERCA DECISION MAKER POTENZIATA (TRIPLA SERPER + 1 SOLA CHIAMATA GEMINI)
# ==============================================================================
def find_decision_maker_and_enrich(
    serper: SerperClient,
    gemini: GeminiFlashPool,
    nome_azienda: str,
    corporate_domain: str,
    citta: str,
    legal_excerpt: str,
    observed_emails: Set[str],
) -> Tuple[bool, Optional[str], Optional[str], Set[str], Optional[str]]:
    """
    Esegue ricerche mirate LinkedIn + Camerali/Web + Footprint '@dominio', poi 1 sola chiamata Gemini.
    Restituisce: (is_fuori_target_ai, referente_display, email_referente, tutte_email_osservate, extra_phone).
    """
    aliases = extract_company_aliases(nome_azienda, corporate_domain)
    primary_name = aliases[0] if aliases else clean_company_name(nome_azienda)
    comune, prov = parse_city_components(citta)
    # Località MAI tra virgolette esatte così eventuali refusi nei comuni non azzerano Google
    safe_loc = prov if prov else comune

    alias_terms = [f'"{a}"' for a in aliases[:3] if len(a) >= 3]
    if corporate_domain:
        alias_terms.append(f'"{corporate_domain}"')
    company_or_clause = "(" + " OR ".join(dict.fromkeys(alias_terms)) + ")" if alias_terms else f'"{primary_name}"'

    # Per nomi molto corti/ambigui (es. ARCHIMEDE, SCAR, DIA) aggiungiamo la provincia non quotata su LinkedIn
    is_short_ambiguous = len(primary_name) <= 9 and len(primary_name.split()) == 1
    li_loc_clause = f" {safe_loc}" if (is_short_ambiguous and safe_loc) else ""

    # 1. Query LinkedIn prioritaria (Commerciale / Sales / Export / HR / Vertice)
    q_li_roles = (
        f"site:linkedin.com/in {company_or_clause}{li_loc_clause} "
        f'("Direttore Commerciale" OR "Responsabile Commerciale" OR "Responsabile Vendite" '
        f'OR "Sales" OR "Export" OR "HR" OR "Risorse Umane" '
        f'OR "CEO" OR "Titolare" OR "Amministratore" OR "Presidente" OR "Founder" OR "Socio" OR "Owner")'
    )
    li_organic = (serper.search(q_li_roles, num=8).get("organic")) or []

    # Fallback LinkedIn largo se l'azienda è piccola e i profili non elencano job title standard
    if len(li_organic) < 2 and primary_name:
        q_li_broad = f"site:linkedin.com/in {company_or_clause} {safe_loc}".strip()
        for item in (serper.search(q_li_broad, num=6).get("organic")) or []:
            if item.get("link") not in {x.get("link") for x in li_organic}:
                li_organic.append(item)

    # 2. Query Web / Camerali / Visure pubbliche (UfficioCamerale, RegistroAziende, Stampa, Associazioni)
    q_web_gov = (
        f"{company_or_clause} {safe_loc} "
        f'("Amministratore Unico" OR "Amministratore Delegato" OR "Legale Rappresentante" '
        f'OR "Titolare" OR "Direttore Commerciale" OR "Responsabile Commerciale" OR "Presidente" OR "Socio")'
    ).strip()
    web_organic = (serper.search(q_web_gov, num=8).get("organic")) or []

    # 3. Query Footprint Email sul dominio aziendale ('@dominio.it') per intercettare email dirette reali e formato
    dom_organic: List[Dict[str, Any]] = []
    if corporate_domain:
        q_dom_mail = f'"@{corporate_domain}" OR ("{corporate_domain}" ("direttore" OR "commerciale" OR "amministratore" OR "titolare"))'
        dom_organic = (serper.search(q_dom_mail, num=6).get("organic")) or []

    all_observed = set(observed_emails)
    extra_phone: Optional[str] = None
    snippets: List[str] = []

    owner_in_name = extract_owner_from_company_name(nome_azienda)
    if owner_in_name:
        snippets.append(f"[RAGIONE SOCIALE UFFICIALE] Socio Accomandatario / Titolare indicato nella denominazione: {owner_in_name}")

    for item in li_organic[:8]:
        txt = f"{item.get('title', '')} — {item.get('snippet', '')}"
        snippets.append(f"[LINKEDIN] {txt}")
        all_observed.update(extract_all_valid_emails_from_text(txt))

    seen_links: Set[str] = set()
    for item in (web_organic[:7] + dom_organic[:5]):
        lk = item.get("link") or ""
        if lk in seen_links:
            continue
        seen_links.add(lk)
        snip = item.get("snippet") or ""
        txt = f"{item.get('title', '')} ({lk}) — {snip}"
        snippets.append(f"[WEB/CAMERALE] {txt}")
        all_observed.update(extract_all_valid_emails_from_text(snip))
        if not extra_phone and snip:
            extra_phone = extract_best_phone_from_text(snip)

    if legal_excerpt:
        snippets.append(f"[SITO UFFICIALE / PRIVACY / TEAM] {legal_excerpt}")

    same_dom_emails = sorted(
        e for e in all_observed
        if corporate_domain and e.endswith("@" + corporate_domain.lower())
    )
    if same_dom_emails:
        snippets.append(f"[EMAIL REALI TROVATE SUL DOMINIO @{corporate_domain}] {', '.join(same_dom_emails[:10])}")

    if not snippets:
        return False, None, None, all_observed, extra_phone

    context_block = "\n".join(snippets)[:5500]
    prompt = f"""Sei un analista B2B italiano esperto in ricerca Decision Maker di PMI italiane.
Dati azienda target:
- Ragione Sociale CRM: {nome_azienda}
- Alias / Brand / Dominio: {', '.join(aliases)} | Dominio: {corporate_domain or 'N/D'}
- Località / Provincia: {citta or 'N/D'}

FONTI RACCOLTE (LinkedIn, Dati Camerali pubblici, Sito Ufficiale, Email sul dominio):
{context_block}

REGOLE TASSATIVE:
1. CONTROLLO FUORI TARGET: rispondi `FUORI_TARGET | NESSUNO | NESSUNA` SOLO se questa specifica azienda è con certezza una grande multinazionale quotata, un'agenzia immobiliare, una compagnia/agenzia assicurativa, una utility nazionale luce/gas/telefonia, un'agenzia per il lavoro/interinale o network marketing porta a porta.
   ATTENZIONE: aziende manifatturiere, alimentari, distillerie/beverage, farmaceutiche/cosmetiche, trasporti/logistica, impiantistica, vetrerie, stampa, edilizia, informatica e commercio all'ingrosso B2B SONO SEMPRE IN TARGET!
2. SCELTA DEL REFERENTE: individua UN SOLO referente reale (Nome E Cognome completi, mai solo iniziale puntata) appartenente a QUESTA azienda (verifica coerenza con alias/dominio/provincia per escludere omonimi), seguendo rigorosamente questa priorità:
   - Priorità 1: Direttore Commerciale / Responsabile Commerciale / Responsabile Vendite / Sales Director / Sales Manager / Export Manager
   - Priorità 2: HR Manager / Responsabile Risorse Umane
   - Priorità 3: Titolare / Amministratore Unico / Amministratore Delegato / Legale Rappresentante / Presidente / CEO / Socio Accomandatario / Founder
   (I dati di Amministratore Unico / Legale Rappresentante / Socio riportati nei registri camerali o nella Privacy Policy del sito sono fonti valide e attendibili per la Priorità 3 quando mancano Priorità 1 e 2).
3. ESCLUDI TASSATIVAMENTE: Area Manager, Capo Area, District Manager, Regional Manager, Agenti di commercio, Store Manager.
4. NON inventare mai nomi: se nelle fonti sopra non compare alcun Nome e Cognome riconducibile con sicurezza all'azienda, rispondi `NESSUNO | NESSUNO | NESSUNA`.
5. Se nelle fonti compare già un'email diretta personale di quel referente sul dominio aziendale, indicala nel terzo campo, altrimenti scrivi `NESSUNA`.

Rispondi su UNA SOLA RIGA nel formato esatto:
NOME COGNOME | RUOLO | EMAIL_DIRETTA_REALE_O_NESSUNA"""

    raw_reply = gemini.generate_single_decision_maker(prompt)
    first_line = raw_reply.splitlines()[0].strip()
    parts = [p.strip() for p in first_line.split("|")]
    if len(parts) < 2:
        return False, None, None, all_observed, extra_phone

    nome_ref = parts[0].strip(" *\"'")
    ruolo_ref = parts[1].strip(" *\"'")
    email_from_ai = parts[2].strip(" *\"'") if len(parts) >= 3 else "NESSUNA"

    if "FUORI_TARGET" in nome_ref.upper() or "FUORI TARGET" in nome_ref.upper():
        return True, None, None, all_observed, extra_phone

    if nome_ref.upper() in ("NESSUNO", "NONE", "N/A", "ND", "") or len(nome_ref.split()) < 2:
        return False, None, None, all_observed, extra_phone

    # Scarta nomi con iniziale puntata (es. "M. Rossi") da cui non si può costruire nome.cognome affidabile
    first_tok = re.sub(r"[^A-Za-zÀ-ÿ]", "", nome_ref.split()[0])
    if len(first_tok) < 2:
        return False, None, None, all_observed, extra_phone

    if any(excl in ruolo_ref.lower() for excl in EXCLUDED_ROLE_KEYWORDS):
        return False, None, None, all_observed, extra_phone

    # Tutti i dati testuali arricchiti (esclusi email e URL) devono essere rigorosamente in MAIUSCOLO
    nome_upper = " ".join(nome_ref.split()).upper()
    ruolo_upper = " ".join(ruolo_ref.split()).upper() if ruolo_ref else ""
    if ruolo_upper and ruolo_upper not in ("NESSUNO", "N/A", "ND", "NONE"):
        referente_display = f"{nome_upper} ({ruolo_upper})"
    else:
        ruolo_upper = ""
        referente_display = nome_upper

    email_ref = resolve_best_referente_email(
        full_name=nome_upper,
        corporate_domain=corporate_domain,
        observed_emails=all_observed,
        ai_suggested_email=email_from_ai if email_from_ai.upper() != "NESSUNA" else None,
    )

    return False, referente_display, email_ref, all_observed, extra_phone


# ==============================================================================
# CLIENT HUBSPOT CRM v3 (SEARCH SENZA DUPLICATI + PATCH SOLO CAMPI MANCANTI)
# ==============================================================================
def split_referente_display_upper(referente_str: Optional[str]) -> Tuple[str, str, str]:
    """
    Da 'GIACOMO BIAGIONI (TITOLARE)' estrae:
    - full_upper: 'GIACOMO BIAGIONI (TITOLARE)'
    - name_only_upper: 'GIACOMO BIAGIONI'
    - role_only_upper: 'TITOLARE'
    """
    if not referente_str:
        return "", "", ""
    s = " ".join(referente_str.strip().split()).upper()
    m = re.match(r"^(.+?)\s*\(([^()]+)\)\s*$", s)
    if m:
        return s, m.group(1).strip(), m.group(2).strip()
    return s, s, ""


class HubSpotClient:
    BASE_URL = "https://api.hubapi.com"
    BASE_READ_PROPS = [
        "email", "hs_additional_emails", "phone", "mobilephone",
        "website", "company", "firstname", "lastname", "jobtitle",
    ]

    def __init__(self, access_token: str) -> None:
        self.token = access_token.strip()
        self.session = requests.Session()
        self.session.headers.update({
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
        })
        self.all_contact_props: Set[str] = set()
        self.custom_referente_props: List[str] = []
        self.custom_ruolo_props: List[str] = []
        self._discover_contact_properties()

    def _discover_contact_properties(self) -> None:
        """
        Interroga lo schema reale delle proprietà Contatto su HubSpot per scoprire:
        - qualsiasi proprietà custom dedicata al Referente (per internal name o label, es. 'referente', 'nome_referente', ecc.)
        - qualsiasi proprietà custom dedicata al Ruolo Referente
        - se 'referente' non esiste ancora su HubSpot, tenta di crearla automaticamente (se il token ha lo scope schemas)
          e popola sempre anche le proprietà standard visibili in scheda ('lastname' e 'jobtitle').
        """
        url = f"{self.BASE_URL}/crm/v3/properties/contacts"
        try:
            resp = self.session.get(url, timeout=15)
            if resp.status_code == 200:
                results = resp.json().get("results") or []
                for p in results:
                    name = (p.get("name") or "").strip()
                    label = (p.get("label") or "").strip().lower()
                    field_type = (p.get("fieldType") or "").strip().lower()
                    modification = p.get("modificationMetadata") or {}
                    read_only = bool(modification.get("readOnlyValue"))
                    if not name or read_only:
                        continue
                    self.all_contact_props.add(name)

                    # Accetta solo campi testuali liberi per evitare errori su dropdown/enumeration
                    if field_type not in ("text", "textarea"):
                        continue
                    low_name = name.lower()
                    if any(excl in low_name for excl in ("email", "mail", "phone", "tel", "cell", "id", "owner", "hubspot")):
                        continue

                    if "ruolo" in low_name or "ruolo" in label:
                        if "referent" in low_name or "referent" in label:
                            self.custom_ruolo_props.append(name)
                    elif (
                        low_name in ("referente", "nome_referente", "referente_aziendale", "contatto_referente", "decision_maker")
                        or "referente" in low_name
                        or "referente" in label
                    ):
                        self.custom_referente_props.append(name)

                logger.info(
                    "Schema HubSpot rilevato: %d proprietà scrivibili | Campi custom Referente=%s | Ruolo=%s",
                    len(self.all_contact_props),
                    self.custom_referente_props or "nessuno (uso lastname + jobtitle)",
                    self.custom_ruolo_props or "jobtitle standard",
                )

                # Se non esiste alcuna proprietà custom 'referente', prova a crearla (non bloccante se manca scope)
                if not self.custom_referente_props:
                    self._try_create_referente_property()
            else:
                logger.warning("Impossibile leggere schema proprietà HubSpot (HTTP %s). Uso fallback standard.", resp.status_code)
        except Exception as exc:
            logger.warning("Errore discovery proprietà HubSpot: %s", exc)

    def _try_create_referente_property(self) -> None:
        url = f"{self.BASE_URL}/crm/v3/properties/contacts"
        payload = {
            "name": "referente",
            "label": "Referente",
            "type": "string",
            "fieldType": "text",
            "groupName": "contactinformation",
            "description": "Nome e ruolo del referente aziendale (in MAIUSCOLO)",
        }
        try:
            resp = self.session.post(url, json=payload, timeout=10)
            if resp.status_code in (200, 201):
                self.all_contact_props.add("referente")
                self.custom_referente_props.append("referente")
                logger.info("Creata automaticamente la proprietà custom 'referente' su HubSpot!")
        except Exception:
            pass

    @property
    def read_props(self) -> List[str]:
        return list(dict.fromkeys(self.BASE_READ_PROPS + self.custom_referente_props + self.custom_ruolo_props))

    def _search_contacts(self, filter_groups: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        if not filter_groups:
            return []
        url = f"{self.BASE_URL}/crm/v3/objects/contacts/search"
        payload = {
            "filterGroups": filter_groups[:5],
            "properties": self.read_props,
            "limit": 10,
        }
        for attempt in range(3):
            try:
                resp = self.session.post(url, json=payload, timeout=15)
                if resp.status_code == 200:
                    return resp.json().get("results") or []
                if resp.status_code == 429:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                logger.warning("HubSpot search HTTP %s: %s", resp.status_code, resp.text[:200])
                return []
            except Exception as exc:
                logger.warning("Errore HubSpot search: %s", exc)
                time.sleep(1)
        return []

    def find_existing_contact(
        self,
        raw_company_name: str,
        clean_name: str,
        domains_to_check: List[str],
    ) -> Optional[Dict[str, Any]]:
        valid_domains = [d for d in dict.fromkeys(domains_to_check) if d and "." in d]
        if valid_domains:
            fg_domains = [
                {"filters": [{"propertyName": "website", "operator": "CONTAINS_TOKEN", "value": f"*{dom}*"}]}
                for dom in valid_domains[:5]
            ]
            res = self._search_contacts(fg_domains)
            if res:
                return self._pick_best_contact(res)

        candidates_eq = list(dict.fromkeys([
            raw_company_name.strip(),
            raw_company_name.strip().upper(),
        ]))
        fg_eq: List[Dict[str, Any]] = []
        for val in candidates_eq:
            if val:
                fg_eq.append({"filters": [{"propertyName": "company", "operator": "EQ", "value": val}]})
                fg_eq.append({"filters": [{"propertyName": "firstname", "operator": "EQ", "value": val}]})
        if fg_eq:
            res = self._search_contacts(fg_eq[:5])
            if res:
                return self._pick_best_contact(res)

        sig_tokens = [
            t for t in re.split(r"[^A-Za-z0-9À-ÿ]+", clean_name.upper())
            if len(t) >= 3 and t not in {"SRL", "SPA", "SAS", "SNC", "SRLS", "GROUP", "ITALIA", "SOCIETA"}
        ]
        if sig_tokens:
            top_tokens = sig_tokens[:3]
            fg_tokens = [
                {
                    "filters": [
                        {"propertyName": "company", "operator": "CONTAINS_TOKEN", "value": tok}
                        for tok in top_tokens
                    ]
                },
                {
                    "filters": [
                        {"propertyName": "firstname", "operator": "CONTAINS_TOKEN", "value": tok}
                        for tok in top_tokens
                    ]
                },
            ]
            res = self._search_contacts(fg_tokens)
            verified = []
            for r in res:
                props = r.get("properties") or {}
                hay = f"{props.get('company') or ''} {props.get('firstname') or ''}".upper()
                hay_words = set(re.split(r"[^A-Z0-9À-Ÿ]+", hay))
                if all(tok in hay_words for tok in top_tokens):
                    verified.append(r)
            if verified:
                return self._pick_best_contact(verified)

        return None

    @staticmethod
    def _pick_best_contact(results: List[Dict[str, Any]]) -> Dict[str, Any]:
        without_email = [
            r for r in results if not ((r.get("properties") or {}).get("email") or "").strip()
        ]
        return without_email[0] if without_email else results[0]

    def patch_missing_fields(
        self,
        contact: Dict[str, Any],
        email_azienda: Optional[str],
        referente: Optional[str],
        email_referente: Optional[str],
        phone: Optional[str],
        website: Optional[str],
    ) -> Tuple[bool, str]:
        contact_id = contact["id"]
        props = contact.get("properties") or {}
        updates: Dict[str, str] = {}

        existing_email = (props.get("email") or "").strip().lower()
        existing_add = (props.get("hs_additional_emails") or "").strip().lower()

        # Indirizzi email sempre in minuscolo
        distinct_emails: List[str] = []
        for candidate in (email_referente, email_azienda):
            if candidate and candidate.strip().lower() not in distinct_emails:
                distinct_emails.append(candidate.strip().lower())

        if not existing_email and distinct_emails:
            updates["email"] = distinct_emails[0]
            if len(distinct_emails) > 1 and distinct_emails[1] not in existing_add:
                updates["hs_additional_emails"] = (
                    f"{existing_add};{distinct_emails[1]}" if existing_add else distinct_emails[1]
                )
        elif existing_email and distinct_emails:
            extras = [e for e in distinct_emails if e != existing_email and e not in existing_add]
            if extras and not existing_add:
                updates["hs_additional_emails"] = ";".join(extras)

        # Telefono in MAIUSCOLO (cifre e prefisso +39)
        if not (props.get("phone") or "").strip() and phone:
            updates["phone"] = phone.strip().upper()

        # Referente e Ruolo rigorosamente in MAIUSCOLO sia su campi custom sia su campi standard visibili
        full_ref_up, name_only_up, role_only_up = split_referente_display_upper(referente)
        if full_ref_up:
            # 1) Tutte le proprietà custom Referente trovate nello schema HubSpot (es. 'referente', 'nome_referente')
            target_ref_props = self.custom_referente_props if self.custom_referente_props else ["referente"]
            for r_prop in target_ref_props:
                if not (props.get(r_prop) or "").strip():
                    updates[r_prop] = full_ref_up

            # 2) Eventuali proprietà custom Ruolo Referente
            if role_only_up:
                for ruolo_prop in self.custom_ruolo_props:
                    if not (props.get(ruolo_prop) or "").strip():
                        updates[ruolo_prop] = role_only_up

            # 3) Proprietà standard HubSpot sempre visibili nell'intestazione scheda contatto:
            #    Nel tuo HubSpot 'firstname' contiene il NOME AZIENDA in maiuscolo, quindi 'lastname' è vuoto
            #    e 'jobtitle' (Qualifica / Job Title) mostra il ruolo subito sotto!
            if (not self.all_contact_props or "lastname" in self.all_contact_props) and not (props.get("lastname") or "").strip():
                updates["lastname"] = f"- {name_only_up}" if (props.get("firstname") or "").strip() else full_ref_up

            if role_only_up and (not self.all_contact_props or "jobtitle" in self.all_contact_props) and not (props.get("jobtitle") or "").strip():
                updates["jobtitle"] = role_only_up

        # URL sito web sempre in minuscolo
        curr_web = (props.get("website") or "").strip()
        _, curr_web_invalid, _ = sanitize_and_classify_url(curr_web)
        if website and (not curr_web or curr_web_invalid):
            updates["website"] = website.strip()

        if not updates:
            return True, "ARRICCHITO IN HUBSPOT"

        return self._execute_patch_with_fallbacks(contact_id, updates)

    def _execute_patch_with_fallbacks(self, contact_id: str, updates: Dict[str, str]) -> Tuple[bool, str]:
        url = f"{self.BASE_URL}/crm/v3/objects/contacts/{contact_id}"
        payload_props = dict(updates)

        for _ in range(6):
            if not payload_props:
                return True, "ARRICCHITO IN HUBSPOT"
            resp = self.session.patch(url, json={"properties": payload_props}, timeout=15)
            if resp.status_code == 200:
                return True, "ARRICCHITO IN HUBSPOT"

            body = resp.text or ""
            logger.warning("HubSpot PATCH %s HTTP %s: %s", contact_id, resp.status_code, body[:300])

            # Se una specifica proprietà non esiste nello schema HubSpot, rimuove solo quella e riprova
            if "PROPERTY_DOESNT_EXIST" in body:
                removed_any = False
                for k in list(payload_props.keys()):
                    if k in body and k not in ("email", "phone", "website"):
                        payload_props.pop(k, None)
                        removed_any = True
                if not removed_any and "referente" in payload_props:
                    payload_props.pop("referente", None)
                    removed_any = True
                if removed_any:
                    continue

            if "hs_additional_emails" in payload_props and ("hs_additional_emails" in body or resp.status_code in (400, 409)):
                payload_props.pop("hs_additional_emails", None)
                continue

            if "CONFLICT" in body or "already has that value" in body or resp.status_code == 409:
                sec = updates.get("hs_additional_emails", "").split(";")[0].strip()
                if payload_props.get("email") and sec and payload_props["email"] != sec:
                    payload_props["email"] = sec
                    payload_props.pop("hs_additional_emails", None)
                    continue
                payload_props.pop("email", None)
                payload_props.pop("hs_additional_emails", None)
                continue
            break

        return False, "ERRORE PATCH HUBSPOT"


# ==============================================================================
# GOOGLE SHEETS HELPER (value_input_option='RAW' SEMPRE OBBLIGATORIO)
# ==============================================================================
def connect_worksheet() -> gspread.Worksheet:
    raw_creds = os.getenv("GCP_CREDENTIALS", "").strip()
    if not raw_creds:
        raise RuntimeError("Secret GCP_CREDENTIALS mancante.")
    creds_dict = json.loads(raw_creds)
    scopes = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]
    creds = Credentials.from_service_account_info(creds_dict, scopes=scopes)
    gc = gspread.authorize(creds)
    sh = gc.open_by_url(SHEET_URL)
    return sh.get_worksheet(0)


def ensure_sheet_structure_and_capacity(ws: gspread.Worksheet, current_used_rows: int) -> None:
    if ws.col_count < 9:
        ws.add_cols(9 - ws.col_count)

    header_row = ws.row_values(1)
    padded_headers = header_row + [""] * max(0, 9 - len(header_row))
    if padded_headers[:9] != EXPECTED_HEADERS:
        ws.update(
            range_name="A1:I1",
            values=[EXPECTED_HEADERS],
            value_input_option="RAW",
        )
        logger.info("Intestazioni A1:I1 create/aggiornate in modalità RAW.")

    free_rows = ws.row_count - current_used_rows
    if free_rows < MIN_FREE_ROWS:
        ws.add_rows(EXPAND_ROWS_CHUNK)
        logger.info("Griglia auto-espansa di +%d righe (righe libere erano %d).", EXPAND_ROWS_CHUNK, free_rows)


def write_row_result_raw(
    ws: gspread.Worksheet,
    row_num: int,
    new_website: Optional[str],
    email_azienda: Optional[str],
    referente: Optional[str],
    email_referente: Optional[str],
    phone: Optional[str],
    stato_hubspot: str,
    data_bonifica: str,
) -> None:
    """
    Scrive in modalità RAW garantendo che:
    - Email (D, F) e URL Sito Web (B) siano in minuscolo
    - Tutti gli altri campi arricchiti (Referente E, Telefono G, Stato H, Data I) siano in MAIUSCOLO.
    """
    updates = [
        {
            "range": f"D{row_num}:I{row_num}",
            "values": [[
                (email_azienda or "").strip().lower(),
                (referente or "").strip().upper(),
                (email_referente or "").strip().lower(),
                (phone or "").strip().upper(),
                (stato_hubspot or "").strip().upper(),
                (data_bonifica or "").strip().upper(),
            ]],
        }
    ]
    if new_website:
        updates.append({
            "range": f"B{row_num}",
            "values": [[new_website.strip()]],
        })
    ws.batch_update(updates, value_input_option="RAW")


# ==============================================================================
# MAIN LOOP
# ==============================================================================
def main() -> None:
    start_ts = time.time()

    serper_key = os.getenv("SERPER_API_KEY", "").strip()
    hubspot_token = os.getenv("HUBSPOT_ACCESS_TOKEN", "").strip()
    if not serper_key or not hubspot_token:
        raise RuntimeError("SERPER_API_KEY e HUBSPOT_ACCESS_TOKEN sono obbligatori.")

    ws = connect_worksheet()
    all_rows = ws.get_all_values()
    total_data_rows = len(all_rows)
    ensure_sheet_structure_and_capacity(ws, total_data_rows)

    serper = SerperClient(serper_key)
    gemini = GeminiFlashPool()
    hubspot = HubSpotClient(hubspot_token)

    start_row_num: Optional[int] = None
    for idx in range(1, total_data_rows):
        row = all_rows[idx]
        stato_h = row[7].strip() if len(row) > 7 else ""
        if not stato_h:
            start_row_num = idx + 1
            break

    if start_row_num is None:
        logger.info("Tutte le %d righe risultano già processate in colonna H.", total_data_rows - 1)
        return

    logger.info("Avvio bonifica v2 dalla riga %d su %d.", start_row_num, total_data_rows)

    enriched_api_count = 0
    fuori_target_count = 0

    for row_num in range(start_row_num, total_data_rows + 1):
        if time.time() - start_ts >= MAX_RUNTIME_SECONDS:
            logger.info("Raggiunto limite temporale (%ds). Chiusura pulita del job.", MAX_RUNTIME_SECONDS)
            break
        if enriched_api_count >= MAX_ENRICH_PER_RUN:
            logger.info("Raggiunto limite di %d contatti arricchiti per run. Stop.", MAX_ENRICH_PER_RUN)
            break

        if ws.row_count - row_num < MIN_FREE_ROWS:
            ws.add_rows(EXPAND_ROWS_CHUNK)
            logger.info("Griglia auto-espansa dinamicamente di +%d righe.", EXPAND_ROWS_CHUNK)

        row = all_rows[row_num - 1]
        stato_corrente = row[7].strip() if len(row) > 7 else ""
        if stato_corrente:
            continue

        nome_azienda = (row[0] if len(row) > 0 else "").strip()
        raw_sito = (row[1] if len(row) > 1 else "").strip()
        citta = (row[2] if len(row) > 2 else "").strip()
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M")

        if not nome_azienda and not raw_sito:
            write_row_result_raw(ws, row_num, None, None, None, None, None, "RIGA VUOTA", now_str)
            continue

        # 1. Filtro preventivo FUORI TARGET a costo zero API
        if is_fuori_target(nome_azienda, raw_sito):
            logger.info("[Riga %d] FUORI TARGET preventivo (0 API): %s", row_num, nome_azienda)
            write_row_result_raw(ws, row_num, None, None, None, None, None, "FUORI TARGET", now_str)
            fuori_target_count += 1
            continue

        enriched_api_count += 1
        logger.info("[Riga %d] Elaborazione: %s | %s | %s", row_num, nome_azienda or "(Senza nome)", raw_sito, citta)

        # 2. Recupero Sito Ufficiale, Email Aziendale e Telefono Outbound (proteggendo domini già validi)
        clean_url, needs_serper_site, rescued_phone = sanitize_and_classify_url(raw_sito)
        had_valid_corporate_url = bool(clean_url and not needs_serper_site)
        original_domain = extract_corporate_domain(clean_url) if clean_url else ""
        updated_sheet_url: Optional[str] = clean_url if (clean_url and clean_url != raw_sito) else None
        kg_phone: Optional[str] = rescued_phone
        serper_emails: Set[str] = set()

        if needs_serper_site and nome_azienda:
            discovered_url, serper_phone, s_emails = serper.discover_official_site_and_phone(nome_azienda, citta)
            serper_emails.update(s_emails)
            if serper_phone and not kg_phone:
                kg_phone = serper_phone
            if discovered_url:
                clean_url = discovered_url
                updated_sheet_url = discovered_url

        if clean_url and is_fuori_target(nome_azienda, clean_url):
            logger.info("[Riga %d] FUORI TARGET rilevato da dominio ufficiale (%s)", row_num, clean_url)
            write_row_result_raw(ws, row_num, updated_sheet_url, None, None, None, None, "FUORI TARGET", now_str)
            fuori_target_count += 1
            continue

        scrape_data = scrape_site_contacts_and_legal(clean_url) if clean_url else {
            "final_url": None, "email_azienda": None, "all_emails": set(),
            "phone": None, "page_title": None, "legal_excerpt": "",
        }

        # Se il sito originale era irraggiungibile, cerca telefono/email via Serper MA non sovrascrivere il dominio valido in col B!
        if clean_url and not scrape_data.get("email_azienda") and not scrape_data.get("phone") and nome_azienda:
            discovered_url, serper_phone, s_emails = serper.discover_official_site_and_phone(nome_azienda, citta)
            serper_emails.update(s_emails)
            if serper_phone and not kg_phone:
                kg_phone = serper_phone
            if not had_valid_corporate_url and discovered_url and discovered_url.rstrip("/") != clean_url.rstrip("/"):
                clean_url = discovered_url
                updated_sheet_url = discovered_url
                scrape_data = scrape_site_contacts_and_legal(clean_url)

        final_site = scrape_data.get("final_url") or clean_url
        if not had_valid_corporate_url and final_site and final_site != raw_sito:
            updated_sheet_url = final_site

        observed_emails: Set[str] = set(scrape_data.get("all_emails") or set()) | serper_emails
        corporate_domain = extract_corporate_domain(final_site or "", scrape_data.get("email_azienda"))

        effective_company_name = nome_azienda
        if not effective_company_name and corporate_domain:
            effective_company_name = corporate_domain.split(".")[0].upper()

        # 3. Ricerca Referente Decision Maker + Email Diretta (1 sola chiamata Gemini)
        ai_fuori_target, referente, email_referente, all_observed_after, extra_phone = find_decision_maker_and_enrich(
            serper=serper,
            gemini=gemini,
            nome_azienda=effective_company_name,
            corporate_domain=corporate_domain,
            citta=citta,
            legal_excerpt=scrape_data.get("legal_excerpt") or "",
            observed_emails=observed_emails,
        )

        if ai_fuori_target:
            logger.info("[Riga %d] FUORI TARGET rilevato da analisi Gemini: %s", row_num, effective_company_name)
            write_row_result_raw(ws, row_num, updated_sheet_url, None, None, None, None, "FUORI TARGET", now_str)
            fuori_target_count += 1
            continue

        # Se lo scraping non aveva trovato Email Azienda o Telefono ma le query Serper sul dominio sì, recuperali!
        email_azienda = scrape_data.get("email_azienda")
        if not email_azienda and corporate_domain:
            dom_generic_pool = {
                e for e in all_observed_after
                if e.endswith("@" + corporate_domain.lower()) and e != (email_referente or "").lower()
            }
            email_azienda = rank_corporate_emails(dom_generic_pool, corporate_domain)

        phone_outbound = scrape_data.get("phone") or kg_phone or extra_phone

        # 4. Aggiornamento HubSpot senza duplicati
        clean_comp = clean_company_name(effective_company_name)
        domains_for_hs = [d for d in (corporate_domain, original_domain) if d]

        hs_contact = hubspot.find_existing_contact(
            raw_company_name=nome_azienda or effective_company_name,
            clean_name=clean_comp,
            domains_to_check=domains_for_hs,
        )

        if hs_contact:
            _, hs_status = hubspot.patch_missing_fields(
                contact=hs_contact,
                email_azienda=email_azienda,
                referente=referente,
                email_referente=email_referente,
                phone=phone_outbound,
                website=final_site,
            )
        else:
            hs_status = "NON TROVATO IN HUBSPOT (DATI ESTRATTI)"

        write_row_result_raw(
            ws=ws,
            row_num=row_num,
            new_website=updated_sheet_url,
            email_azienda=email_azienda,
            referente=referente,
            email_referente=email_referente,
            phone=phone_outbound,
            stato_hubspot=hs_status,
            data_bonifica=now_str,
        )
        logger.info(
            "[Riga %d] OK -> %s | EmailAz: %s | Ref: %s | EmailRef: %s | Tel: %s",
            row_num, hs_status, email_azienda or "-", referente or "-", email_referente or "-", phone_outbound or "-",
        )
        time.sleep(0.4)

    logger.info(
        "Run completato: %d contatti lavorati via API, %d marcati FUORI TARGET.",
        enriched_api_count,
        fuori_target_count,
    )


if __name__ == "__main__":
    try:
        main()
    except Exception as fatal_exc:
        logger.exception("Errore critico durante l'esecuzione di bonifica_crm.py: %s", fatal_exc)
        sys.exit(1)
