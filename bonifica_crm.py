#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
bonifica_crm.py
Secondo workflow automatizzato per bonificare e arricchire su HubSpot i contatti
privi di email, telefono e referente presenti nel Google Sheet dedicato.
"""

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
    "privacy@", "dpo@", "gdpr@", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp",
)

PORTAL_OR_SOCIAL_DOMAINS = (
    "facebook.com", "fb.com", "instagram.com", "linkedin.com",
    "autoscout24.it", "subito.it", "paginegialle.it", "paginebianche.it",
    "ufficiocamerale.it", "fatturatoitalia.it", "informazione-aziende.it",
    "registroimprese.it", "reportaziende.it", "kompass.com", "europages.",
    "trustpilot.com", "youtube.com", "youtu.be", "tiktok.com", "linktr.ee",
    "google.com", "google.it", "tripadvisor.", "yelp.", "amazon.", "ebay.",
    "trovaprezzi.it", "pagineaziende.it", "aziendeitalia.com", "wikipedia.org",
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

EXCLUDED_ROLE_KEYWORDS = (
    "area manager", "capo area", "capoarea", "district manager",
    "regional manager", "store manager",
)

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


# ==============================================================================
# HELPER DI NORMALIZZAZIONE E VALIDAZIONE MATEMATICA
# ==============================================================================
def is_fuori_target(nome_azienda: str, sito_web: str) -> bool:
    return bool(FUORI_TARGET_RE.search(f"{nome_azienda or ''} | {sito_web or ''}"))


def clean_company_name(raw_name: str) -> str:
    """Rimuove forme societarie puntate e non (S.r.l., S.p.A., S.u.r.l., S.a.s., ecc.)."""
    if not raw_name:
        return ""
    name = raw_name.strip()
    no_parens = re.sub(r"\([^)]*\)", " ", name).strip()
    if len(no_parens) >= 3:
        name = no_parens
    legal_re = re.compile(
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
    name = legal_re.sub(" ", name)
    name = re.sub(r"\bDI\s+[A-ZÀ-Ú']+(?:\s+[A-ZÀ-Ú']+){1,3}$", " ", name, flags=re.IGNORECASE)
    name = re.sub(r"[\-–—/]+", " ", name)
    name = re.sub(r"\s+", " ", name).strip(" .,-")
    return name or raw_name.strip()


def clean_city_for_query(raw_city: str) -> str:
    """Pulisce stringhe composte tipo 'TERRANOVA BRACCIOLINI AREZZO AR' o 'RIMINI E ALTRE SEDI'."""
    if not raw_city:
        return ""
    city = re.sub(r"\([^)]*\)", " ", raw_city)
    city = re.split(r"\bE\s+ALTRE\s+SEDI\b|\bE\b|/|,", city, maxsplit=1, flags=re.IGNORECASE)[0]
    tokens = city.strip().split()
    if len(tokens) >= 2 and re.fullmatch(r"[A-Za-z]{2}", tokens[-1]):
        tokens = tokens[:-1]
    return " ".join(tokens).strip()


def is_italian_piva(digits: str) -> bool:
    """Checksum matematico ufficiale Agenzia delle Entrate per Partita IVA a 11 cifre."""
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


def sanitize_and_classify_url(raw_url: str) -> Tuple[Optional[str], bool, Optional[str]]:
    """
    Corregge refusi URL (ttps://, http://ttps://, virgole nei domini, testo misto)
    e identifica celle vuote / 'non trovato' / social / portali.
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
        if any(host == p.strip(".") or host.endswith("." + p.strip(".")) or p in host for p in PORTAL_OR_SOCIAL_DOMAINS):
            return None, True, None
        path = parsed.path if parsed.path else "/"
        return f"{parsed.scheme.lower()}://{host}{path}", False, None
    except Exception:
        return None, True, None


def is_portal_or_social_url(url: str) -> bool:
    if not url:
        return True
    host = (urlparse(url).netloc or "").lower().split(":")[0]
    return any(host == p.strip(".") or host.endswith("." + p.strip(".")) or p in host for p in PORTAL_OR_SOCIAL_DOMAINS)


def extract_corporate_domain(url_or_host: str, verified_company_email: Optional[str] = None) -> str:
    if verified_company_email and "@" in verified_company_email:
        mail_dom = verified_company_email.split("@", 1)[1].lower().strip()
        if mail_dom and mail_dom not in PERSONAL_EMAIL_DOMAINS and not any(p in mail_dom for p in PEC_FRAGMENTS):
            return mail_dom
    if not url_or_host:
        return ""
    cand = url_or_host if "://" in url_or_host else f"https://{url_or_host}"
    host = (urlparse(cand).netloc or "").lower().split(":")[0].strip(".")
    parts = [p for p in host.split(".") if p]
    while len(parts) > 2 and parts[0] in TECHNICAL_SUBDOMAINS:
        parts.pop(0)
    domain = ".".join(parts)
    if domain in PERSONAL_EMAIL_DOMAINS or any(p in domain for p in PORTAL_OR_SOCIAL_DOMAINS):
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
    if any(p in e for p in PEC_FRAGMENTS):
        return False
    if any(f in e for f in FAKE_EMAIL_FRAGMENTS):
        return False
    return True


def strip_accents(text: str) -> str:
    norm = unicodedata.normalize("NFKD", text)
    return "".join(c for c in norm if not unicodedata.combining(c))


def build_direct_referente_email(full_name: str, corporate_domain: str) -> str:
    """Costruisce nome.cognome@dominio_aziendale tutto attaccato senza spazi anche nei doppi nomi."""
    if not full_name or not corporate_domain:
        return ""
    dom = corporate_domain.lower().strip()
    if dom in PERSONAL_EMAIL_DOMAINS or any(p in dom for p in PEC_FRAGMENTS) or "." not in dom:
        return ""

    cleaned = strip_accents(full_name.lower())
    cleaned = re.sub(r"['’`\-]", " ", cleaned)
    cleaned = re.sub(r"[^a-z\s]", " ", cleaned)
    titles = {"dott", "dottssa", "dr", "ing", "avv", "rag", "geom", "arch", "sig", "sigra", "prof", "cav", "mr", "ms"}
    tokens = [t for t in cleaned.split() if t not in titles and (len(t) > 1 or t == "d")]
    if len(tokens) < 2:
        return ""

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
        return ""

    surname_start = len(merged) - 1
    while surname_start > 1 and merged[surname_start - 1] in SURNAME_PARTICLES:
        surname_start -= 1

    nome = "".join(merged[:surname_start])
    cognome = "".join(merged[surname_start:])
    if not nome or not cognome:
        return ""

    candidate = f"{nome}.{cognome}@{dom}"
    return candidate if is_valid_corporate_email(candidate) else ""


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
        if not self.api_key:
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
    ) -> Tuple[Optional[str], Optional[str]]:
        nome_clean = clean_company_name(nome_azienda)
        citta_clean = clean_city_for_query(citta)

        queries = []
        if citta_clean:
            queries.append(f'"{nome_azienda}" "{citta_clean}" contatti telefono')
            if nome_clean.lower() != nome_azienda.lower():
                queries.append(f'"{nome_clean}" {citta_clean} contatti telefono')
        else:
            queries.append(f'"{nome_azienda}" contatti telefono')

        found_url: Optional[str] = None
        found_phone: Optional[str] = None

        for q in queries:
            data = self.search(q, num=8)
            if not data:
                continue

            kg = data.get("knowledgeGraph") or {}
            if not found_phone and kg.get("phoneNumber"):
                found_phone = normalize_italian_phone(str(kg["phoneNumber"]))
            if not found_url and kg.get("website"):
                u, bad, _ = sanitize_and_classify_url(str(kg["website"]))
                if u and not bad:
                    found_url = u

            for place in data.get("places") or []:
                if not found_phone and place.get("phoneNumber"):
                    found_phone = normalize_italian_phone(str(place["phoneNumber"]))
                if not found_url and place.get("website"):
                    u, bad, _ = sanitize_and_classify_url(str(place["website"]))
                    if u and not bad:
                        found_url = u

            for item in data.get("organic") or []:
                link = item.get("link") or ""
                snippet = item.get("snippet") or ""
                if not found_url:
                    u, bad, _ = sanitize_and_classify_url(link)
                    if u and not bad and not is_portal_or_social_url(u):
                        parsed = urlparse(u)
                        found_url = f"{parsed.scheme}://{parsed.netloc}/"
                if not found_phone and snippet:
                    found_phone = extract_best_phone_from_text(snippet)

            if found_url:
                break

        # Fallback su Google Maps API di Serper se manca ancora sito o telefono
        if not found_url or not found_phone:
            maps_q = f"{nome_clean or nome_azienda} {citta_clean}".strip()
            maps_data = self.maps(maps_q)
            for place in maps_data.get("places") or []:
                if not found_phone and place.get("phoneNumber"):
                    found_phone = normalize_italian_phone(str(place["phoneNumber"]))
                if not found_url and place.get("website"):
                    u, bad, _ = sanitize_and_classify_url(str(place["website"]))
                    if u and not bad:
                        found_url = u
                if found_url and found_phone:
                    break

        return found_url, found_phone


# ==============================================================================
# SCRAPER WEB SICURO (HOMEPAGE, /CONTATTI, /PRIVACY-POLICY)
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
                    html = raw_bytes.decode(enc, errors="replace")
                except LookupError:
                    html = raw_bytes.decode("utf-8", errors="replace")
                return html, resp.url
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
        "contatti@", "segreteria@", "amministrazione@", "ufficio@",
    )

    def score(email: str) -> Tuple[int, int, int]:
        _, dom = email.split("@", 1)
        same_dom = 1 if (site_domain and (dom == site_domain or dom.endswith("." + site_domain))) else 0
        pref = 1 if any(email.startswith(p) for p in preferred_prefixes) else 0
        return (same_dom, pref, -len(email))

    valid.sort(key=score, reverse=True)
    return valid[0]


def scrape_site_contacts_and_legal(base_url: str) -> Dict[str, Optional[str]]:
    result: Dict[str, Optional[str]] = {
        "final_url": base_url,
        "email_azienda": None,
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

    discovered_contact_urls: List[str] = []
    discovered_privacy_urls: List[str] = []

    soup_home = BeautifulSoup(home_html, "html.parser")
    if soup_home.title and soup_home.title.string:
        result["page_title"] = soup_home.title.string.strip()[:120]

    for a in soup_home.find_all("a", href=True):
        href = a["href"].strip()
        full_u = urljoin(site_root, href)
        if urlparse(full_u).netloc.lower() != urlparse(site_root).netloc.lower():
            continue
        low_h = (href + " " + a.get_text(" ", strip=True)).lower()
        if any(k in low_h for k in ("contatt", "contact", "sede", "dove-siamo")) and full_u not in discovered_contact_urls:
            discovered_contact_urls.append(full_u)
        elif any(k in low_h for k in ("privacy", "note-legali", "legal", "chi-siamo", "company")) and full_u not in discovered_privacy_urls:
            discovered_privacy_urls.append(full_u)

    pages_to_scan = [(site_root, home_html)]
    target_subpages: List[str] = [
        urljoin(site_root, "/contatti"),
        urljoin(site_root, "/privacy-policy"),
    ]
    for u in discovered_contact_urls[:1] + discovered_privacy_urls[:1]:
        if u not in target_subpages:
            target_subpages.insert(0, u)

    visited = {site_root.rstrip("/")}
    for sub_u in target_subpages[:4]:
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
    legal_lines: List[str] = []

    email_re = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,12}")
    legal_kw_re = re.compile(
        r"(legale\s+rappresentante|amministratore|titolare\s+del\s+trattamento|presidente|ceo|direttore\s+commerciale)",
        re.IGNORECASE,
    )

    for _, html in pages_to_scan:
        soup = BeautifulSoup(html, "html.parser")
        for tag in soup(["script", "style", "noscript", "svg"]):
            tag.decompose()

        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            if href.lower().startswith("mailto:"):
                raw_m = href[7:].split("?", 1)[0].strip()
                if is_valid_corporate_email(raw_m):
                    emails_found.add(raw_m.lower())
            elif href.lower().startswith("tel:"):
                norm_p = normalize_italian_phone(href[4:])
                if norm_p and norm_p not in tel_href_candidates:
                    tel_href_candidates.append(norm_p)

        visible_text = soup.get_text("\n", strip=True)
        deobfuscated = re.sub(r"\s*\[at\]\s*|\s*\(at\)\s*", "@", visible_text, flags=re.IGNORECASE)
        for m in email_re.findall(deobfuscated):
            if is_valid_corporate_email(m):
                emails_found.add(m.lower())

        p_cand = extract_best_phone_from_text(visible_text)
        if p_cand and p_cand not in text_phone_candidates:
            text_phone_candidates.append(p_cand)

        for line in visible_text.splitlines():
            line_s = line.strip()
            if 15 <= len(line_s) <= 260 and legal_kw_re.search(line_s):
                if line_s not in legal_lines:
                    legal_lines.append(line_s)

    result["email_azienda"] = rank_corporate_emails(emails_found, site_domain)
    result["phone"] = (
        tel_href_candidates[0]
        if tel_href_candidates
        else (text_phone_candidates[0] if text_phone_candidates else None)
    )
    result["legal_excerpt"] = " | ".join(legal_lines[:5])[:700]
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
                "maxOutputTokens": 120,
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
                    # Fallback per modelli flash legacy che non supportano thinkingConfig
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
# RICERCA REFERENTE DECISION MAKER (1 SOLA CHIAMATA GEMINI PER CONTATTO)
# ==============================================================================
def find_decision_maker(
    serper: SerperClient,
    gemini: GeminiFlashPool,
    nome_azienda: str,
    corporate_domain: str,
    citta: str,
    legal_excerpt: str,
) -> Tuple[bool, Optional[str], Optional[str]]:
    nome_pulito = clean_company_name(nome_azienda)
    citta_pulita = clean_city_for_query(citta)

    dom_clause = f' OR "{corporate_domain}"' if corporate_domain else ""
    city_clause = f' "{citta_pulita}"' if citta_pulita else ""

    q_linkedin = (
        f'site:linkedin.com/in ("{nome_pulito}"{dom_clause}){city_clause} '
        f'("Direttore Commerciale" OR "Responsabile Vendite" OR "Sales" OR "Export" '
        f'OR "HR" OR "Risorse Umane" OR "Titolare" OR "CEO" OR "Amministratore" OR "Presidente")'
    )
    li_organic = (serper.search(q_linkedin, num=6).get("organic")) or []
    if not li_organic and nome_pulito:
        li_organic = (serper.search(f'site:linkedin.com/in "{nome_pulito}" {citta_pulita}'.strip(), num=6).get("organic")) or []

    q_web = (
        f'("{nome_pulito}"{dom_clause}){city_clause} '
        f'("Amministratore" OR "Legale Rappresentante" OR "Titolare" OR "CEO" '
        f'OR "Direttore Commerciale" OR "Responsabile Vendite" OR "Presidente")'
    )
    web_organic = (serper.search(q_web, num=6).get("organic")) or []

    snippets: List[str] = []
    for item in li_organic[:6]:
        snippets.append(f"[LINKEDIN] {item.get('title', '')} — {item.get('snippet', '')}")
    for item in web_organic[:6]:
        snippets.append(f"[WEB] {item.get('title', '')} ({item.get('link', '')}) — {item.get('snippet', '')}")
    if legal_excerpt:
        snippets.append(f"[SITO UFFICIALE / NOTE LEGALI] {legal_excerpt}")

    if not snippets:
        return False, None, None

    context_block = "\n".join(snippets)[:4500]
    prompt = f"""Sei un analista B2B italiano rigoroso. Analizza i seguenti risultati per l'azienda:
- Ragione Sociale: {nome_azienda} (Nome pulito: {nome_pulito})
- Dominio ufficiale: {corporate_domain or 'N/D'}
- Città/Sede: {citta or 'N/D'}

CONTESTO DI RICERCA:
{context_block}

ISTRUZIONI TASSATIVE:
1. Se dal contesto emerge chiaramente che l'azienda è una multinazionale/grande gruppo quotato, agenzia immobiliare, compagnia/agenzia assicurativa, utility luce/gas/telefonia, agenzia per il lavoro/interinale o network marketing porta a porta, rispondi ESATTAMENTE:
FUORI_TARGET | NESSUNO | NESSUNA
2. Altrimenti individua UN SOLO referente reale appartenente con certezza a QUESTA azienda (verifica corrispondenza di nome azienda, dominio e città per evitare omonimi), seguendo questa priorità:
   Priorità 1: Direttore Commerciale / Responsabile Vendite / Sales Director / Sales Manager / Export Manager
   Priorità 2: HR Manager / Responsabile Risorse Umane
   Priorità 3: Titolare / Amministratore Delegato / Amministratore Unico / Legale Rappresentante / CEO / Presidente
3. ESCLUDI TASSATIVAMENTE: Area Manager, Capo Area, District Manager, Regional Manager, Agenti, Store Manager.
4. NON inventare mai nomi. Se nessun referente reale e verificabile emerge dal contesto, rispondi:
NESSUNO | NESSUNO | NESSUNA
5. Rispondi su UNA SOLA RIGA nel formato esatto:
NOME COGNOME | RUOLO | EMAIL_DIRETTA_SE_PRESENTE_NEL_TESTO_O_NESSUNA"""

    raw_reply = gemini.generate_single_decision_maker(prompt)
    first_line = raw_reply.splitlines()[0].strip()
    parts = [p.strip() for p in first_line.split("|")]
    if len(parts) < 2:
        return False, None, None

    nome_ref = parts[0]
    ruolo_ref = parts[1]
    email_from_ai = parts[2] if len(parts) >= 3 else "NESSUNA"

    if "FUORI_TARGET" in nome_ref.upper() or "FUORI TARGET" in nome_ref.upper():
        return True, None, None

    if nome_ref.upper() in ("NESSUNO", "NONE", "N/A", "ND", "") or len(nome_ref.split()) < 2:
        return False, None, None

    if any(excl in ruolo_ref.lower() for excl in EXCLUDED_ROLE_KEYWORDS):
        return False, None, None

    nome_clean = " ".join(w.capitalize() if not w.isupper() or len(w) > 2 else w.title() for w in nome_ref.split())
    referente_display = f"{nome_clean} ({ruolo_ref})" if ruolo_ref and ruolo_ref.upper() != "NESSUNO" else nome_clean

    email_ref: Optional[str] = None
    if (
        email_from_ai
        and "@" in email_from_ai
        and is_valid_corporate_email(email_from_ai)
        and not email_from_ai.lower().startswith(("info@", "contatti@", "segreteria@", "amministrazione@", "commerciale@", "vendite@"))
    ):
        if not corporate_domain or email_from_ai.lower().endswith("@" + corporate_domain) or email_from_ai.lower().endswith("." + corporate_domain):
            email_ref = email_from_ai.lower().strip()

    if not email_ref and corporate_domain:
        built = build_direct_referente_email(nome_clean, corporate_domain)
        if built:
            email_ref = built

    return False, referente_display, email_ref


# ==============================================================================
# CLIENT HUBSPOT CRM v3 (SEARCH SENZA DUPLICATI + PATCH SOLO CAMPI MANCANTI)
# ==============================================================================
class HubSpotClient:
    BASE_URL = "https://api.hubapi.com"
    READ_PROPS = [
        "email", "hs_additional_emails", "phone", "mobilephone",
        "website", "company", "firstname", "lastname", "referente",
    ]

    def __init__(self, access_token: str) -> None:
        self.token = access_token.strip()
        self.session = requests.Session()
        self.session.headers.update({
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
        })

    def _search_contacts(self, filter_groups: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        if not filter_groups:
            return []
        url = f"{self.BASE_URL}/crm/v3/objects/contacts/search"
        payload = {
            "filterGroups": filter_groups[:5],
            "properties": self.READ_PROPS,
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
        # 1. Ricerca per website con wildcard *dominio*
        valid_domains = [d for d in dict.fromkeys(domains_to_check) if d and "." in d]
        if valid_domains:
            fg_domains = [
                {"filters": [{"propertyName": "website", "operator": "CONTAINS_TOKEN", "value": f"*{dom}*"}]}
                for dom in valid_domains[:5]
            ]
            res = self._search_contacts(fg_domains)
            if res:
                return self._pick_best_contact(res)

        # 2. Ricerca esatta EQ su company e firstname (valorizzati col Nome Azienda in maiuscolo)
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

        # 3. Ricerca CONTAINS_TOKEN sul nome azienda pulito (su company e firstname)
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

        distinct_emails: List[str] = []
        for candidate in (email_referente, email_azienda):
            if candidate and candidate.lower() not in distinct_emails:
                distinct_emails.append(candidate.lower())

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

        if not (props.get("phone") or "").strip() and phone:
            updates["phone"] = phone

        if not (props.get("referente") or "").strip() and referente:
            updates["referente"] = referente

        curr_web = (props.get("website") or "").strip()
        _, curr_web_invalid, _ = sanitize_and_classify_url(curr_web)
        if website and (not curr_web or curr_web_invalid):
            updates["website"] = website

        if not updates:
            return True, "Arricchito in HubSpot"

        return self._execute_patch_with_fallbacks(contact_id, updates)

    def _execute_patch_with_fallbacks(self, contact_id: str, updates: Dict[str, str]) -> Tuple[bool, str]:
        url = f"{self.BASE_URL}/crm/v3/objects/contacts/{contact_id}"
        payload_props = dict(updates)

        for _ in range(4):
            if not payload_props:
                return True, "Arricchito in HubSpot"
            resp = self.session.patch(url, json={"properties": payload_props}, timeout=15)
            if resp.status_code == 200:
                return True, "Arricchito in HubSpot"

            body = resp.text or ""
            logger.warning("HubSpot PATCH %s HTTP %s: %s", contact_id, resp.status_code, body[:250])

            if "PROPERTY_DOESNT_EXIST" in body and "referente" in payload_props:
                payload_props.pop("referente", None)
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

        return False, "Errore PATCH HubSpot"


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
    updates = [
        {
            "range": f"D{row_num}:I{row_num}",
            "values": [[
                email_azienda or "",
                referente or "",
                email_referente or "",
                phone or "",
                stato_hubspot,
                data_bonifica,
            ]],
        }
    ]
    if new_website:
        updates.append({
            "range": f"B{row_num}",
            "values": [[new_website]],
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

    # Riprendi sempre dalla prima riga con colonna H ('Stato HubSpot', indice 7) vuota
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

    logger.info("Avvio bonifica dalla riga %d su %d.", start_row_num, total_data_rows)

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

        # 2. Recupero Sito Ufficiale, Email Aziendale e Telefono Outbound a costo zero Gemini
        clean_url, needs_serper_site, rescued_phone = sanitize_and_classify_url(raw_sito)
        original_domain = extract_corporate_domain(clean_url) if clean_url else ""
        updated_sheet_url: Optional[str] = clean_url if (clean_url and clean_url != raw_sito) else None
        kg_phone: Optional[str] = rescued_phone

        if needs_serper_site and nome_azienda:
            discovered_url, serper_phone = serper.discover_official_site_and_phone(nome_azienda, citta)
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
            "final_url": None, "email_azienda": None, "phone": None, "page_title": None, "legal_excerpt": ""
        }

        # Fallback Serper se il dominio nel foglio era irraggiungibile/scaduto
        if clean_url and not scrape_data.get("email_azienda") and not scrape_data.get("phone") and not scrape_data.get("page_title") and nome_azienda:
            discovered_url, serper_phone = serper.discover_official_site_and_phone(nome_azienda, citta)
            if serper_phone and not kg_phone:
                kg_phone = serper_phone
            if discovered_url and discovered_url.rstrip("/") != clean_url.rstrip("/"):
                clean_url = discovered_url
                updated_sheet_url = discovered_url
                scrape_data = scrape_site_contacts_and_legal(clean_url)

        final_site = scrape_data.get("final_url") or clean_url
        if final_site and final_site != raw_sito:
            updated_sheet_url = final_site

        email_azienda = scrape_data.get("email_azienda")
        phone_outbound = scrape_data.get("phone") or kg_phone

        effective_company_name = nome_azienda
        if not effective_company_name and final_site:
            dom_tmp = extract_corporate_domain(final_site, email_azienda)
            effective_company_name = dom_tmp.split(".")[0].upper() if dom_tmp else ""

        corporate_domain = extract_corporate_domain(final_site or "", email_azienda)

        # 3. Ricerca Referente Decision Maker (1 sola chiamata Gemini)
        ai_fuori_target, referente, email_referente = find_decision_maker(
            serper=serper,
            gemini=gemini,
            nome_azienda=effective_company_name,
            corporate_domain=corporate_domain,
            citta=citta,
            legal_excerpt=scrape_data.get("legal_excerpt") or "",
        )

        if ai_fuori_target:
            logger.info("[Riga %d] FUORI TARGET rilevato da analisi Gemini: %s", row_num, effective_company_name)
            write_row_result_raw(ws, row_num, updated_sheet_url, None, None, None, None, "FUORI TARGET", now_str)
            fuori_target_count += 1
            continue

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
            hs_status = "Non trovato in HubSpot (Dati estratti)"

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
