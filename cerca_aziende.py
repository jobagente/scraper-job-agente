import os
import sys
import json
import random
import time
import re
import requests
import gspread
from urllib.parse import urlparse
from google.oauth2.service_account import Credentials

# Forza la stampa immediata nei log di GitHub Actions
sys.stdout.reconfigure(line_buffering=True)

creds_json = os.environ.get('GCP_CREDENTIALS')
serper_api_key = os.environ.get('SERPER_API_KEY')

if not creds_json or not serper_api_key:
    raise ValueError("ERRORE: Variabili mancanti (GCP_CREDENTIALS o SERPER_API_KEY).")

creds_dict = json.loads(creds_json)
scopes = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive"
]
creds = Credentials.from_service_account_info(creds_dict, scopes=scopes)
gc = gspread.authorize(creds)
URL_FOGLIO = "https://docs.google.com/spreadsheets/d/15K6_SNBTB-QBNwFB2L6Qjrd56wZ7clD3Tm9zM-MI7zc/edit?gid=0#gid=0"

try:
    sh = gc.open_by_url(URL_FOGLIO)
    worksheet = sh.sheet1
    worksheet_prospect = sh.worksheet("Nuovi Prospect")
except Exception as e:
    print(f"Errore di connessione al foglio: {e}")
    sys.exit(1)

azioni = [
    '"lavora con noi" "agenti"',
    '"lavora con noi" "agente di commercio"',
    '"cerchiamo agenti"',
    '"ricerca agenti"',
    '"cercasi agenti"',
    '"selezioniamo agenti"',
    '"diventa nostro agente"',
    '"collabora con noi" "agenti"',
    '"agenti plurimandatari"',
    '"agenti monomandatari"',
    '"ricerca rappresentanti"',
    '"ricerca procacciatori"',
    '"ampliamento rete vendita"',
    '"mandato di agenzia" "lavora con noi"',
    '"inquadramento enasarco"',
    '"venditori a partita iva"',
    '"commerciali p.iva"',
    '"tecnico commerciale" "enasarco"',
    '"agente plurimandatario"',
    '"potenziamento rete vendita"',
    '"inserimento agenti"',
    'inurl:lavora-con-noi "agenti"',
    'inurl:lavora-con-noi "enasarco"',
    'inurl:collabora-con-noi "agenti"',
    'inurl:ricerca-agenti',
    'inurl:diventa-agente',
    'inurl:posizioni-aperte "agente"',
    'intitle:"lavora con noi" "agenti"',
    'intitle:"ricerca agenti"',
    'intitle:"cerchiamo agenti"'
]

settori = [
    "medicale", "software", "horeca", "edilizia", "industriale", "b2b",
    "automazione", "logistica", "alimentare", "servizi alle imprese",
    "arredamento", "impiantistica", "cosmesi", "meccanica", "agricoltura",
    "ferramenta", "packaging", "plastica", "chimica", "utensileria",
    "termoidraulica", "illuminazione", "serramenti", "antinfortunistica",
    "forniture industriali", "macchinari", "oleodinamica", "elettrotecnica",
    "carpenteria", "stampaggio", "automazione industriale", "detergenza",
    "estetica professionale", "ricambi", "componentistica", "bevande", "vini",
    "dispositivi medici", "ortopedia", "cartotecnica", "etichettificio", "vernici",
    "imballaggi", "refrigerazione", "climatizzazione", "pneumatica", "valvole",
    "rubinetteria", "ceramiche", "pavimenti", "rivestimenti", "isolanti",
    "colorificio", "adesivi", "sigillanti", "abrasivi", "saldatura",
    "compressori", "carrelli elevatori", "scaffalature", "arredo bagno",
    "arredo ufficio", "contract", "forniture alberghiere", "ristorazione",
    "surgelati", "panificazione", "pasticceria", "caffe", "torrefazione",
    "integratori", "nutraceutica", "farmaceutico", "forniture dentali",
    "prodotti veterinari", "pet food", "zootecnia", "fertilizzanti", "sementi",
    "enologia", "oleificio", "conserve", "salumificio", "caseificio",
    "tessile", "abbigliamento da lavoro", "calzaturificio", "pelletteria",
    "occhialeria", "galvanica", "fonderia", "torneria", "lavorazioni meccaniche",
    "lamiere", "profilati", "alluminio", "acciaio", "materie plastiche",
    "gomma", "guarnizioni", "cavi elettrici", "quadri elettrici", "sensoristica",
    "strumentazione", "laboratorio", "depurazione", "trattamento acque",
    "ecologia", "antincendio", "videosorveglianza", "controllo accessi",
    "gestionale", "erp", "stampa digitale", "flessografia", "espositori"
]

province = [
    "Milano", "Brescia", "Verona", "Torino", "Bologna", "Roma", "Padova", "Vicenza",
    "Treviso", "Bergamo", "Firenze", "Napoli", "Varese", "Monza", "Como", "Modena",
    "Parma", "Reggio Emilia", "Cuneo", "Udine", "Pordenone", "Lecco", "Novara",
    "Mantova", "Cremona", "Piacenza", "Rimini", "Ancona", "Bari", "Forlì", "Cesena",
    "Ravenna", "Ferrara", "Pesaro", "Macerata", "Ascoli Piceno", "Fermo", "Perugia",
    "Terni", "Arezzo", "Lucca", "Pisa", "Prato", "Pistoia", "Siena", "Genova",
    "Alessandria", "Asti", "Biella", "Vercelli", "Pavia", "Lodi", "Sondrio",
    "Trento", "Bolzano", "Belluno", "Rovigo", "Venezia", "Trieste", "Gorizia",
    "Pescara", "Chieti", "Teramo", "Latina", "Frosinone", "Viterbo", "Caserta",
    "Salerno", "Avellino", "Benevento", "Foggia", "Barletta", "Taranto", "Brindisi",
    "Lecce", "Catania", "Palermo", "Messina", "Ragusa", "Siracusa", "Cagliari",
    "Sassari", "Lombardia", "Veneto", "Emilia Romagna", "Piemonte", "Toscana",
    "Marche", "Friuli", "Puglia", "Campania", "Sicilia", "Abruzzo", "Umbria"
]

PAROLE_GEOGRAFICHE_O_GENERICHE = {p.lower() for p in province} | {
    'italia', 'nord', 'centro', 'sud', 'nord italia', 'centro italia', 'sud italia',
    'triveneto', 'emilia', 'romagna', 'trentino', 'alto adige', 'sardegna', 'liguria',
    'lazio', 'calabria', 'basilicata', 'molise', 'valle d\'aosta', 'estero',
    'l\'aquila', 'aquila', 'reggio calabria', 'monza e brianza', 'brianza',
    'pesaro e urbino', 'forli cesena', 'forlì-cesena', 'verbano', 'biella',
    'crotone', 'vibo valentia', 'enna', 'caltanissetta', 'agrigento', 'trapani',
    'nuoro', 'oristano', 'rovigo', 'sondrio', 'isernia', 'campobasso', 'matera',
    'potenza', 'rieti', 'apparecchiature', 'macchinari', 'attrezzature', 'prodotti',
    'servizi', 'forniture', 'settore', 'commerciale', 'vendite', 'vendita',
    'agente', 'agenti', 'plurimandatario', 'monomandatario', 'enasarco', 'b2b',
    'horeca', 'edilizia', 'medicale', 'industria', 'artigianato', 'provincia',
    'regione', 'zona', 'area', 'remoto', 'smart working', 'full time', 'partita iva'
}

AGENZIE_E_INTERMEDIARI = (
    'adecco', 'randstad', 'manpower', 'gi group', 'gigroup', 'synergie', 'umana',
    'openjobmetis', 'maw ', 'men at work', 'orienta', 'quojobis', 'lavoropiù',
    'lavoropiu', 'generazione vincente', 'ali spa', 'ali agenzia', 'etjca',
    'archimede', 'relizont', 'injob', 'during', 'samsic', 'page personnel',
    'michael page', 'hays', 'springs', 'grafton', 'badenoch', 'kelly services',
    'e-work', 'ework', 'tempor', 'artigiancassa', 'cercoagente', 'agentscout',
    'job agente', 'jobagente', 'venditori.it', 'agent321', 'sida group', 'sidagroup',
    'salesvalley', 'progetti del cuore', 'azienda leader', 'primaria azienda',
    'importante azienda', 'nota azienda', 'confidenziale', 'riservato',
    'ricerca e selezione', 'agenzia per il lavoro', 'apl ', 'head hunter',
    'headhunting', 'hr consulting', 'temporary', 'interinale', 'verisure',
    'vorwerk', 'folletto', 'bimby', 'just italia', 'herbalife', 'tecnocasa',
    'tempocasa', 'gabetti', 'remax', 're/max', 'engel & volkers', 'affida',
    'credipass', 'weunit', 'euroansa', 'generali', 'allianz', 'unipol',
    'alleanza assicurazioni', 'enel', 'plenitude', 'edison', 'illumia', 'iren',
    'a2a', 'sorgenia', 'tim ', 'vodafone', 'fastweb', 'windtre', 'iliad',
    'amazon', 'ebay', 'zalando', 'unieuro', 'mediaworld', 'original marines',
    'poste italiane', 'ferrovie', 'trenitalia', 'sammontana', 'shedir pharma'
)

# Controllato SOLO sul dominio (netloc), mai sul percorso interno dell'URL
domini_da_escludere = (
    'indeed.', 'infojobs.', 'linkedin.', 'subito.', 'cercoagente.', 'venditori.it',
    'venditori.com', 'bakeca.', 'glassdoor.', 'jooble.', 'monster.', 'wikihow.',
    'wikipedia.', 'youtube.', 'lavoro.it', 'jobeka.', 'applavoro.', 'jobsora.',
    'rappresentanti.it', 'startup.jobs', 'jobijoba.', 'trabajo.', 'gigroup.',
    'randstad.', 'grafton.', 'adecco.', 'manpower.', 'generazionevincente.',
    'trovolavoro.', 'corriere.', 'annunci.it', 'bancalavoro.', 'jobgratis.',
    'cornerjob.', 'aliagenzia.', 'synergie-', 'pagepersonnel.', 'michaelpage.',
    'hays.', 'quojobis.', 'orienta.net', 'maw.it', 'inhrgroup.', 'careerjet.',
    'impiego24.', 'lavorofacile.', 'ialweb.', 'bachecalavoro.', 'jobrapido.',
    'cercolavoro.', 'simplyhired.', 'altamiraweb.', 'inrecruiting.', 'niuma.',
    'cving.', 'talent.com', 'openjobmetis.', 'agentscout.', 'jobleads.',
    'whatjobs.', 'cercoagenti.', 'federagenti.', 'camcom.', 'ascom.', 'kijiji.',
    'mitula.', 'neuvoo.', 'adzuna.', 'trovit.', 'tuolavoro.', 'fashionjobs.',
    'fashionjob.it', 'risorse.it', 'lifein.', 'instagram.', 'facebook.', 'tiktok.',
    'bancaclv.', 'agenti.com', 'lavoropiu.', 'jobbydoo.', 'areajob.', 'clickajobs.',
    'jobsavior.', 'tuoagente.', 'ilcommerciale.', 'ucv.online', 'guru.jobs',
    'enasarco.it', 'fnaarc.', 'usarci', 'unimpiego.', 'fiscozen.', 'assolombarda.',
    'regione.', 'provincia.', 'comune.', 'agentitreviso.', 'inmatch.', 'allibo.',
    'cgil.', 'cisl.', 'uil.', 'confcommercio.', 'confartigianato.', 'confindustria.',
    'cna.it', 'jobiri.', 'livecareer.', 'onlinecv.', 'modelli-di-curriculum.',
    'ticonsiglio.', 'hrspecialistitalia.', 'profiliecarriere.', 'samsic-hr.',
    'lavorai.', 'joinrs.', 'intervieweb.', 'giurcost.', 'esselungajob.',
    'nettowork.', 'bebee.', 'umana.it', 'studiostella.', 'studiogiudice.',
    'saviglianoformazione.', 'telecomitalia.', 'expertini.', 'lavoroeconcorsi.',
    'jobssjob.', 'recruit.net', 'agentworkhub.', 'teamtailor.', 'oraclecloud.',
    'carusihr.', 'casa.it', 'immobiliare.', 'tecnocasa.', 'tempocasa.', 'gabetti.',
    'remax.', 'toscano.it', 'engelvoelkers.', 'paginebianche.', 'paginegialle.',
    'verisure.', 'venditoriadistanza.', 'x.com', 'twitter.com', 'just.it',
    'reddit.com', 'calameo.com', 'faciletrovare.', 'atoka.io', 'empresite.',
    'pornhub.', 'xhamster.', 'bokep', 'porndig.', 'assinews.', 'realemutua.',
    'groupama.', 'unipol', 'allianz.', 'generali.', 'grandiscuole.it',
    'cepulavoro.', 'issuu.com', 'archive.org', 'gowork.it', 'casagenti.it',
    'vorwerk.com', 'studocu.com', 'halleyweb.com', 'mondobirra.org', 'manstar',
    'kompass', 'europages', 'informazione-aziende', 'ufficiocamerale',
    'fatturatoitalia', 'fatturatoaziende.', 'aziende.it', 'registroaziende.',
    'companyreports.', 'nauticexpo.', 'worldwildlife.', 'businesspost.',
    'signalhire', 'rocketreach', 'zoominfo', 'dnb.com', 'crunchbase',
    '.edu.it', '.gov.it', 'unibo.it', 'unito.it', 'unipd.it', 'unisg.it',
    'uniroma', 'polimi.it', 'aulab.it', 'radiogold.it', 'radiopico.it',
    'foodcareer.it', 'lavoraconnoi.com', 'gazzettadellavoro.com', 'globelife.com',
    '360forma.com', 'xing.com', 'academia.edu', 'professioneagente.it',
    'go2sales.it', 'tutto626.it', 'claude.com', 'job4italy.com', 'trendsrl.net',
    'profili.it', 'gesacom.it', 'federprivacy.org', 'affida.credit',
    'credipass.it', 'sellapersonalcredit.it', 'vivienergia.it', 'jimdoweb.com',
    'webnode.it', 'webnode.page', 'wixsite.com', 'altervista.org',
    'made-in-china.com', 'alibaba.com', 'agriaffaires.', 'machineryzone.',
    'noleggiamoauto.it', 'senato.it', 'virgilio.it', 'leggo.it',
    'mattinopadova.it', 'elledecor.com', 'github.com', 'infobel.com',
    'openedition.org', 'legambiente.it', 'ny.gov', 'agent321.', 'freshplaza.it',
    'ricercaimprese.com', 'partitaiva24.it', 'italiaatavola.net',
    'informazionesenzafiltro.it', 'eventipress.com', 'studiolegale', 'avvocato',
    'commercialista', 'consulentedellavoro', 'studiodentistico', 'dentista',
    'clinicaveterinaria', 'veterinari', 'farmacia', 'parafarmacia',
    'centrodimedicina.', 'gdonews.it', 'infowine.com', 'mecspe.com',
    'wewelfare.it', 'repubblica.it', 'ilsole24ore.com', 'milano.zone', 'today.it',
    'brindisireport.', 'lavoroannunci.', 'cdcraee.it', 'fanpage.it', 'ansa.it',
    'adnkronos.com', 'art-er.it', 'clust-er.it', 'pharmapoint.it', 'benetton.com',
    'amazon.', 'ebay.', 'unieuro', 'originalmarines', 'sidagroup.', 'salesvalley.',
    'trustpilot.', 'greenhouse.io', 'workday.', 'lever.co', 'smartrecruiters.',
    'personio.', 'bamboohr.', 'recruitee.', 'factorialhr.', 'zohorecruit.',
    'workable.com', 'ncorehr.com', 'hrcapital.it', 'maggioli.it', 'starwebstudio.'
)

path_da_escludere = (
    '/sitemap', '/category/', '/product-category/', '/tag/', '/author/',
    '/rubriche/', '/rubrica/', '/palinsesto/', '/podcast/', '/radio/',
    '/economia/', '/cronaca/', '/politica/', '/elezioni/', '/incontri',
    '/cookie-policy', '/privacy-policy', '/cookie', '/privacy',
    '/termini-e-condizioni', '/condizioni-di-vendita', '/investors/',
    '/investor-relations/', '/shop/', '/carrello', '/checkout', '/product/',
    '/products/', '/catalogo/', '/case-study/', '/caso-studio/', '/punti-vendita',
    '/trova-rivendit', '/rivenditori', '/account/', '/login', '/register',
    '/magazine/', '/eventi/', '/evento/', '/fiere/', '/normativa', '/aliquote',
    '/calcolo-', '/guida-', '/come-diventare', '/chi-e-l-agente',
    '/companies/', '/aziende/', '/directory/', '/newsletter.php'
)

TLD_ESTERI_DA_BLOCCARE = (
    '.cn', '.ae', '.ru', '.in', '.tr', '.pl', '.ro', '.br', '.mx', '.uk', '.us', '.gov', '.edu'
)

def estrai_dominio(testo_url):
    if not testo_url:
        return ""
    t = testo_url.strip().lower()
    if "://" in t:
        netloc = urlparse(t).netloc
    else:
        netloc = t.split('/')[0]
    netloc = netloc.split(':')[0]
    return re.sub(
        r'^(?:(?:www\d*|it|careers|jobs|lavoro|b2b|shop|store|ecommerce|portal|app|s2|web)\.)+',
        '',
        netloc
    )

def dominio_valido_mandante(link):
    if not link or link.lower().endswith(('.pdf', '.doc', '.docx', '.xls', '.xlsx', '.ppt', '.zip')):
        return False
    parsed = urlparse(link.lower())
    netloc_raw = parsed.netloc.split(':')[0]
    path_url = parsed.path or '/'
    if not netloc_raw or netloc_raw.endswith(TLD_ESTERI_DA_BLOCCARE):
        return False
    if re.search(r'(?:^|\.)radio[a-z0-9\-]+\.(?:it|com|net|eu)$', netloc_raw):
        return False
    if any(dom_v in netloc_raw for dom_v in domini_da_escludere):
        return False
    if any(path_v in path_url for path_v in path_da_escludere):
        return False
    return True

def pulisci_nome_estratto_portale(raw_cand):
    """Pulisce prefissi incollati tipo 'AziendaCOMPUTER DESIGN SRL' o 'ME-CT-SR-RG presso Bios Line S.p.A'."""
    if not raw_cand:
        return ""
    c = str(raw_cand).strip()
    if re.search(r'(?i)\bpresso\s+', c):
        c = re.split(r'(?i)\bpresso\s+', c)[-1].strip()
    c = re.sub(r'(?i)^azienda[:\s]*', '', c).strip()
    return re.sub(r'\s+', ' ', c).strip(" -|.,:()[]")

def candidato_nome_azienda_valido(cand):
    """Scarta città, combinazioni di province, categorie generiche e agenzie."""
    c_norm = pulisci_nome_estratto_portale(cand)
    if len(c_norm) < 3 or len(c_norm) > 45:
        return False
    c_low = c_norm.lower()
    if c_low in PAROLE_GEOGRAFICHE_O_GENERICHE:
        return False
    parti_geo = [p.strip() for p in re.split(r'\s+(?:e|ed|o|/|\-|&|,)\s+', c_low) if p.strip()]
    if parti_geo and all(p in PAROLE_GEOGRAFICHE_O_GENERICHE for p in parti_geo):
        return False
    if any(ag in c_low for ag in AGENZIE_E_INTERMEDIARI):
        return False
    if re.search(
        r'(?i)^(agente|agenti|ricerca|cercasi|cerchiamo|venditore|venditori|commerciale|commerciali|'
        r'sales|area\s+manager|lavoro|offerta|annuncio|posizione|collaboratore|rappresentante|'
        r'addetto|funzionario|specialista|settore|provincia|regione|apparecchiature|macchinari|forniture)\b',
        c_norm
    ):
        return False
    return True

def ha_segnali_reali_ricerca_agenti(titolo, snippet, link):
    testo_completo = f"{titolo} {snippet} {link}".lower()

    pattern_esclusioni = (
        r'\b(agenti\s+ai|agente\s+ai|agenti\s+ia|agenti\s+digitali|agentic|'
        r'intelligenza\s+artificiale|agenti\s+patogeni|agenti\s+chimici|'
        r'agenti\s+cancerogeni|agenti\s+atmosferici|agenti\s+fisici|'
        r'agenti\s+sbiancanti|agente\s+sbiancante|agenti\s+infettivi|'
        r'agenti\s+addensanti|agenti\s+pulenti|agenti\s+esterni|'
        r'agenti\s+immobiliari|agente\s+immobiliare|mediazione\s+creditizia|'
        r'agente\s+in\s+attivit[aà]\s+finanziaria|agente\s+assicurativo|subagente|'
        r'aliquote\s+enasarco|calcolo\s+enasarco|aprire\s+partita\s+iva|'
        r'codice\s+ateco|concorso\s+pubblico|agenti\s+di\s+polizia|agenti\s+municipali|'
        r'sindacato\s+autonomo\s+di\s+polizia|elezioni\s+comunali|elezioni\s+regionali|'
        r'candidato\s+sindaco|liste\s+a\s+sostegno|cookie\s+policy|informativa\s+privacy|'
        r'aggiungi\s+al\s+carrello|spedizione\s+gratuita|sbiancamento\s+dentale|'
        r'focus\s+lavoro|rubrica\s+lavoro)\b'
    )
    if re.search(pattern_esclusioni, testo_completo):
        return False

    pattern_ruolo = (
        r'\b(agente|agenti|rappresentante|rappresentanti|procacciatore|procacciatori|'
        r'plurimandatario|plurimandatari|monomandatario|monomandatari|enasarco|'
        r'venditore|venditori|rete[\s\-]+vendita|forza[\s\-]+vendita|sales[\s\-]+agent)\b'
    )
    if not re.search(pattern_ruolo, testo_completo):
        return False

    pattern_selezione = (
        r'(lavora[\s\-]+con[\s\-]+noi|lavoraconnoi|collabora[\s\-]+con[\s\-]+noi|'
        r'cerchiamo|cercasi|ricerca[\s\-]+agent|ricerca[\s\-]+rappresentant|'
        r'ricerca[\s\-]+vendit|ricerchiamo|selezioniamo|selezione[\s\-]+agent|'
        r'candidatura|candidati|invia[\s\-]+il[\s\-]+cv|invia[\s\-]+curriculum|'
        r'curriculum|diventa[\s\-]+agente|diventa[\s\-]+nostro|posizioni[\s\-]+aperte|'
        r'opportunit[aà][\s\-]+di[\s\-]+lavoro|opportunit[aà][\s\-]+professional|'
        r'carriere|careers|ampliamento[\s\-]+rete|potenziamento[\s\-]+rete|'
        r'mandato[\s\-]+di[\s\-]+agenzia|inquadramento[\s\-]+enasarco)'
    )
    if not re.search(pattern_selezione, testo_completo):
        return False

    return True

def estrai_nomi_aziende_da_portali(headers, nomi_annunci_gia_visti, max_aziende=45):
    """
    FILONE 2 POTENZIATO:
    Scansiona ATS aziendali e LinkedIn Jobs saltando a monte le aziende inserzioniste
    già risolte nelle sessioni precedenti (evita l'effetto rimbalzo omonimi come 'RHINO').
    """
    url_search = "https://google.serper.dev/search"
    aree_campione = random.sample(province, k=min(10, len(province)))
    settori_campione = random.sample(settori, k=min(12, len(settori)))

    queries_portali = []
    ats_groups = [
        'site:inrecruiting.intervieweb.it OR site:cezanneondemand.intervieweb.it',
        'site:altamiraweb.it OR site:ncorehr.com',
        'site:teamtailor.com OR site:jobs.personio.de OR site:jobs.personio.com',
        'site:apply.workable.com OR site:recruitee.com OR site:factorialhr.com'
    ]
    for idx_s, sett in enumerate(settori_campione):
        ats_q = ats_groups[idx_s % len(ats_groups)]
        queries_portali.append((
            f'({ats_q}) ("agente di commercio" OR "enasarco" OR "plurimandatario" OR "agenti plurimandatari") {sett}',
            None
        ))

    for area in aree_campione[:8]:
        queries_portali.append((
            f'site:it.linkedin.com/jobs/view "sta cercando" ("agente di commercio" OR "enasarco" OR "plurimandatario") "{area}"',
            "qdr:m"
        ))

    aziende_trovate = {}

    for q_p, filtro_tempo in queries_portali:
        if len(aziende_trovate) >= max_aziende:
            break
        payload = {"q": q_p, "gl": "it", "hl": "it", "num": 15}
        if filtro_tempo:
            payload["tbs"] = filtro_tempo
        try:
            res = requests.post(url_search, headers=headers, data=json.dumps(payload), timeout=12)
            if res.status_code == 400 and "Not enough credits" in res.text:
                break
            if res.status_code != 200:
                continue
            for item in res.json().get('organic', []):
                titolo = (item.get('title') or '').strip()
                snippet = (item.get('snippet') or '').strip()
                link = (item.get('link') or '').lower()
                testo_chk = f"{titolo} {snippet}".lower()

                if any(ag in testo_chk for ag in AGENZIE_E_INTERMEDIARI):
                    continue
                if any(b in testo_chk for b in ('immobiliare', 'assicurativ', 'mediazione creditizia', 'luce e gas', 'energia', 'fotovoltaico residenziale', 'categorie protette', 'sales assistant')):
                    continue

                nome_az = None
                m_li1 = re.match(r'^([A-Z0-9À-Ÿ][A-Za-z0-9À-ÿ\s\.\&\'\-]{2,45}?)\s+(?:sta cercando|assume|assunzioni\b)', titolo)
                if m_li1:
                    cand = pulisci_nome_estratto_portale(m_li1.group(1))
                    if candidato_nome_azienda_valido(cand):
                        nome_az = cand

                if not nome_az:
                    parsed_ats = urlparse(link)
                    netloc_ats = parsed_ats.netloc
                    path_parts = [p for p in parsed_ats.path.split('/') if p]
                    if any(ats in netloc_ats for ats in ('altamiraweb.it', 'intervieweb.it', 'teamtailor.com', 'personio.', 'recruitee.com', 'factorialhr.com')):
                        sub_ats = netloc_ats.split('.')[0]
                        if sub_ats not in ('www', 'inrecruiting', 'cezanneondemand', 'jobs', 'career', 'careers', 'app') and len(sub_ats) >= 4:
                            cand_sub = pulisci_nome_estratto_portale(sub_ats.replace('-', ' ').upper())
                            if candidato_nome_azienda_valido(cand_sub):
                                nome_az = cand_sub
                    elif 'apply.workable.com' in netloc_ats and path_parts:
                        cand_wk = pulisci_nome_estratto_portale(path_parts[0].replace('-', ' ').upper())
                        if candidato_nome_azienda_valido(cand_wk):
                            nome_az = cand_wk

                if not nome_az:
                    m_rag = re.search(
                        r'\b([A-Z][A-Za-z0-9À-ÿ\.\&\'\- ]{2,35}?\s+(?:S\.?r\.?l\.?|S\.?p\.?A\.?|SRL|SPA|S\.?n\.?c\.?))\b',
                        f"{titolo} | {snippet}"
                    )
                    if m_rag:
                        cand_rag = pulisci_nome_estratto_portale(m_rag.group(1))
                        if candidato_nome_azienda_valido(cand_rag):
                            nome_az = cand_rag

                if nome_az and candidato_nome_azienda_valido(nome_az):
                    nome_norm = pulisci_nome_estratto_portale(nome_az)
                    chiave = nome_norm.lower()
                    if chiave in nomi_annunci_gia_visti:
                        continue
                    if chiave not in aziende_trovate:
                        aziende_trovate[chiave] = {
                            "nome": nome_norm,
                            "ruolo_annuncio": titolo[:90]
                        }
            time.sleep(0.6)
        except Exception as e_p:
            print(f"Errore scansione portale: {e_p}")

    return list(aziende_trovate.values())

def risolvi_sito_ufficiale_mandante(info_azienda, headers, domini_inseriti):
    """
    Risale al sito ufficiale della mandante.
    REGOLA ANTI-RIMBALZO OMONIMI: Se il PRIMO sito ufficiale coerente su Google è già presente
    in `domini_inseriti`, si ferma subito restituendo None senza scorrere a siti omonimi!
    """
    url_search = "https://google.serper.dev/search"
    nome_az = info_azienda["nome"]
    q_sito = (
        f'"{nome_az}" ("lavora con noi" OR "contatti" OR "chi siamo" OR "p.iva") '
        f'-linkedin -indeed -infojobs -amazon -fatturatoaziende -companyreports -ufficiocamerale -fatturatoitalia -informazione-aziende -kompass'
    )
    try:
        res = requests.post(
            url_search, headers=headers,
            data=json.dumps({"q": q_sito, "gl": "it", "hl": "it", "num": 8}),
            timeout=10
        )
        if res.status_code != 200:
            return None
        candidato_home = None
        parole_nome = [
            w for w in re.split(r'\W+', nome_az.lower())
            if len(w) >= 3 and w not in ('srl', 'spa', 'group', 'italia', 'snc', 'srls', 'societa')
        ]
        if not parole_nome:
            return None

        primo_dominio_coerente = None
        for item in res.json().get('organic', []):
            lnk = (item.get('link') or '').strip()
            if not dominio_valido_mandante(lnk):
                continue
            dom = estrai_dominio(lnk)
            if not dom:
                continue
            dom_e_titolo = f"{dom} {item.get('title', '')}".lower()
            if not any(w in dom_e_titolo for w in parole_nome):
                continue

            if primo_dominio_coerente is None:
                if dom in domini_inseriti:
                    return None
                primo_dominio_coerente = dom

            if dom != primo_dominio_coerente:
                continue

            etichetta = f"[Annuncio Attivo] {nome_az} - {info_azienda['ruolo_annuncio']}"[:100]
            if any(k in lnk.lower() for k in ('lavora', 'agent', 'collabora', 'carrier', 'career', 'job', 'posizion')):
                return [etichetta, lnk, dom]
            if not candidato_home:
                parsed = urlparse(lnk)
                home_clean = f"{parsed.scheme}://{parsed.netloc}/"
                candidato_home = [etichetta, home_clean, dom]
        return candidato_home
    except Exception:
        return None

def main():
    TARGET_NUOVI_ANNUNCI = 120
    MAX_QUERIES_STATICHE = 95

    headers_serper = {
        'X-API-KEY': serper_api_key,
        'Content-Type': 'application/json'
    }

    try:
        righe_usate_f1 = len(worksheet.col_values(2))
        if worksheet.row_count - righe_usate_f1 < 250:
            worksheet.add_rows(1000)
            print("Griglia Foglio1 espansa automaticamente di +1000 righe.")
    except Exception:
        pass

    colonna_a_master = worksheet.col_values(1)
    colonna_b_master = worksheet.col_values(2)
    colonna_b_prospect = worksheet_prospect.col_values(2)

    domini_inseriti = set()
    for link in colonna_b_master[1:] + colonna_b_prospect[1:]:
        if link:
            dominio = estrai_dominio(link)
            if dominio:
                domini_inseriti.add(dominio)

    nomi_annunci_gia_visti = set()
    for tit_a in colonna_a_master[1:]:
        if tit_a and tit_a.startswith("[Annuncio Attivo]"):
            resto = tit_a.replace("[Annuncio Attivo]", "", 1).strip()
            nome_estr = pulisci_nome_estratto_portale(resto.split(" - ")[0])
            if nome_estr:
                nomi_annunci_gia_visti.add(nome_estr.lower())

    print(f"Domini storici già in archivio (anti-duplicato): {len(domini_inseriti)}")
    print(f"Inserzionisti Filone 2 già in archivio: {len(nomi_annunci_gia_visti)}")

    dati_da_inserire = []

    # FILONE 2: Annunci Attivi da ATS Aziendali e LinkedIn Jobs -> Sito Ufficiale Mandante
    print("--- Avvio Filone 2: Intercettazione Aziende da ATS e Annunci Attivi ---")
    aziende_da_portali = estrai_nomi_aziende_da_portali(
        headers_serper, nomi_annunci_gia_visti, max_aziende=45
    )
    print(f"Individuate {len(aziende_da_portali)} nuove aziende inserzioniste. Risalgo ai siti ufficiali...")

    trovati_filone2 = 0
    for info_az in aziende_da_portali:
        ris_sito = risolvi_sito_ufficiale_mandante(info_az, headers_serper, domini_inseriti)
        if ris_sito:
            titolo_f2, url_f2, dom_f2 = ris_sito
            dati_da_inserire.append([titolo_f2, url_f2])
            domini_inseriti.add(dom_f2)
            nomi_annunci_gia_visti.add(info_az['nome'].lower())
            trovati_filone2 += 1
            print(f"   + [Filone Annunci Attivi] {info_az['nome']} -> {url_f2}")
        time.sleep(0.5)
        if len(dati_da_inserire) >= 50:
            break

    print(f"Filone 2 completato: {trovati_filone2} nuovi siti ufficiali di mandanti attive.")

    # FILONE 1: Ricerca Diretta Pagine Statiche Siti Aziendali
    print("--- Avvio Filone 1: Ricerca Diretta Pagine Statiche Siti Aziendali ---")
    combinazioni_usate = set()
    esclusioni_q = '-immobiliare -assicurazioni -luce -gas -subito -indeed -linkedin -"agenti ai"'

    for idx_q in range(1, MAX_QUERIES_STATICHE + 1):
        if len(dati_da_inserire) >= TARGET_NUOVI_ANNUNCI:
            break

        azione = random.choice(azioni)
        settore = random.choice(settori)
        provincia = random.choice(province)
        pagina = random.choice([1, 1, 2, 3])
        usa_filtro_data = (random.random() < 0.25)

        modalita = random.choice([1, 2, 3, 4, 5])
        if modalita == 1:
            query_base = f'{azione} {settore}'
        elif modalita == 2:
            query_base = f'{azione} {provincia}'
        elif modalita == 3:
            query_base = f'{azione} {settore} {provincia}'
        elif modalita == 4:
            query_base = f'{azione} {provincia} (srl OR spa)'
        else:
            query_base = f'site:.it {azione} {settore}'

        chiave_combo = f"{query_base}_{pagina}_{usa_filtro_data}"
        if chiave_combo in combinazioni_usate:
            continue
        combinazioni_usate.add(chiave_combo)

        query = f'{query_base} {esclusioni_q}'
        print(f"[{idx_q}/{MAX_QUERIES_STATICHE}] Query (Pag. {pagina}): {query}")

        url = "https://google.serper.dev/search"
        payload_dict = {
            "q": query,
            "gl": "it",
            "hl": "it",
            "num": 20
        }
        if pagina > 1:
            payload_dict["page"] = pagina
        if usa_filtro_data:
            payload_dict["tbs"] = "qdr:y"

        try:
            response = requests.post(url, headers=headers_serper, data=json.dumps(payload_dict), timeout=15)

            if response.status_code == 400 and "Not enough credits" in response.text:
                print("Crediti Serper esauriti. Interrompo la ricerca.")
                break

            if response.status_code == 400 and any(k in payload_dict for k in ("page", "num", "tbs")):
                payload_dict.pop("num", None)
                payload_dict.pop("page", None)
                payload_dict.pop("tbs", None)
                response = requests.post(url, headers=headers_serper, data=json.dumps(payload_dict), timeout=15)

            response.raise_for_status()
            data = response.json()

            risultati = data.get('organic', [])
            if not risultati:
                time.sleep(0.7)
                continue

            for item in risultati:
                titolo = (item.get('title') or 'Sito Aziendale').strip()
                snippet = (item.get('snippet') or '').strip()
                link_originale = (item.get('link') or '').strip()
                link = link_originale.lower()

                if not dominio_valido_mandante(link):
                    continue

                dominio_estratto = estrai_dominio(link)
                if not dominio_estratto or dominio_estratto in domini_inseriti:
                    continue

                if not ha_segnali_reali_ricerca_agenti(titolo, snippet, link):
                    continue

                dati_da_inserire.append([titolo, link_originale])
                domini_inseriti.add(dominio_estratto)

                if len(dati_da_inserire) >= TARGET_NUOVI_ANNUNCI:
                    break

        except requests.exceptions.HTTPError as err:
            print(f"Errore HTTP da Serper: {err}")
        except Exception as e:
            print(f"Errore ricerca: {e}")

        time.sleep(0.8)

    if dati_da_inserire:
        try:
            worksheet.append_rows(dati_da_inserire, value_input_option='RAW')
            print(f"Aggiunti con successo {len(dati_da_inserire)} nuovi siti (di cui {trovati_filone2} da Annunci Attivi)!")
        except Exception as e_sheet:
            print(f"Errore durante il salvataggio su Google Sheet: {e_sheet}")
    else:
        print("Nessun nuovo prospect trovato in questa sessione.")

if __name__ == "__main__":
    main()
