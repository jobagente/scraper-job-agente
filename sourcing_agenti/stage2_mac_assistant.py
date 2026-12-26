import argparse
import os
import random
import re
import shutil
import time
import webbrowser
from pathlib import Path
from dotenv import load_dotenv
from pypdf import PdfReader
from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

from config_taxonomy import (
    SHEET_HEADERS,
    compute_uid,
    normalize_linkedin_url,
    to_upper_clean,
    today_iso,
)
from stage1_cloud_discovery import (
    EXTRACTION_SCHEMA,
    GeminiKeyPool,
    append_rows_raw,
    build_classification_prompt,
    get_staging_worksheet,
    sanitize_gemini_result,
)
from sync_baserow import sync_ready_rows

load_dotenv()

BASE_DIR = Path(os.getenv("LOCAL_SOURCING_DIR", "~/JobAgente_Sourcing")).expanduser()
INBOX_DIR = BASE_DIR / "inbox_pdf"
PROCESSED_DIR = BASE_DIR / "processed_pdf"
DISCARDED_DIR = BASE_DIR / "discarded_pdf"


def ensure_dirs():
    for d in (INBOX_DIR, PROCESSED_DIR, DISCARDED_DIR):
        d.mkdir(parents=True, exist_ok=True)


def open_daily_batch(limit: int = 12):
    """Apre fino a 12-15 profili LinkedIn già qualificati nel browser predefinito del Mac."""
    limit = min(limit, 15)
    ws = get_staging_worksheet()
    all_values = ws.get_all_values()
    if len(all_values) <= 1:
        print("Nessun profilo in coda nello Sheet.")
        return

    col = {name: all_values[0].index(name) for name in SHEET_HEADERS}
    opened = 0

    for row_vals in all_values[1:]:
        if opened >= limit:
            break
        while len(row_vals) < len(SHEET_HEADERS):
            row_vals.append("")
        if row_vals[col["status_pipeline"]] == "1_QUALIFIED_WEB" and row_vals[col["linkedin_url"]]:
            url = row_vals[col["linkedin_url"]]
            print(f"[{opened + 1}/{limit}] Apertura: {row_vals[col['cognome']]} {row_vals[col['nome']]} -> {url}")
            webbrowser.open_new_tab(url)
            opened += 1
            if opened < limit:
                time.sleep(random.uniform(3.5, 7.5))

    print(f"\nAperti {opened} profili. Premi Cmd+P -> Salva come PDF dentro: {INBOX_DIR}")


def extract_pdf_text(pdf_path: Path) -> str:
    reader = PdfReader(str(pdf_path))
    return "\n".join(page.extract_text() or "" for page in reader.pages).strip()


def process_single_pdf(pdf_path: Path, gemini: GeminiKeyPool):
    time.sleep(1.5)
    if not pdf_path.exists() or pdf_path.name.startswith("."):
        return

    print(f"\n[PDF RILEVATO] Analisi in corso: {pdf_path.name}")
    raw_text = extract_pdf_text(pdf_path)
    if len(raw_text) < 40:
        print(f"[WARN] Testo non leggibile in {pdf_path.name} (PDF immagine privo di testo).")
        return

    text_for_url = re.sub(r"-\s*\n\s*", "-", raw_text)
    li_url = normalize_linkedin_url(text_for_url)
    if li_url and li_url.rstrip("/").endswith("-"):
        li_url = ""
    prompt = build_classification_prompt(
        title=pdf_path.stem,
        snippet="PROFILO COMPLETO O CV PDF ACQUISITO LOCALMENTE",
        url=li_url or pdf_path.name,
        extra_text=raw_text,
    )
    parsed = gemini.generate_json(prompt, EXTRACTION_SCHEMA)
    clean = sanitize_gemini_result(parsed, raw_text, li_url)

    if not parsed.get("is_target_b2b_piva") or not clean["cognome"]:
        dest = DISCARDED_DIR / pdf_path.name
        shutil.move(str(pdf_path), str(dest))
        try:
            ws = get_staging_worksheet()
            all_values = ws.get_all_values()
            col = {name: all_values[0].index(name) for name in SHEET_HEADERS}
            for idx, r in enumerate(all_values[1:], start=2):
                while len(r) < len(SHEET_HEADERS):
                    r.append("")
                if r[col["status_pipeline"]].strip() in ("4_SYNCED_BASEROW", "3_DISCARDED"):
                    continue
                same_li = bool(li_url and r[col["linkedin_url"]].strip() == li_url)
                same_name = bool(
                    clean["cognome"] and clean["nome"]
                    and to_upper_clean(r[col["cognome"]]) == clean["cognome"]
                    and to_upper_clean(r[col["nome"]]) == clean["nome"]
                )
                if same_li or same_name:
                    ws.update_cell(idx, col["status_pipeline"] + 1, "3_DISCARDED")
                    print(f"[SHEET AGGIORNATO] Riga {idx} -> 3_DISCARDED")
                    break
        except Exception as e:
            print(f"[WARN] Impossibile aggiornare stato 3_DISCARDED su Sheet: {e}")
        print(f"[FUORI TARGET] {pdf_path.name} ({parsed.get('discard_reason')}) -> spostato in discarded_pdf/")
        return

    safe_filename = f"CV_{clean['cognome']}_{clean['nome']}_{int(time.time())}.PDF".replace(" ", "_")
    final_pdf_path = PROCESSED_DIR / safe_filename
    shutil.move(str(pdf_path), str(final_pdf_path))

    ws = get_staging_worksheet()
    all_values = ws.get_all_values()
    col = {name: all_values[0].index(name) for name in SHEET_HEADERS}

    matched_row_num = None
    existing_row = None

    if li_url:
        for idx, r in enumerate(all_values[1:], start=2):
            while len(r) < len(SHEET_HEADERS):
                r.append("")
            row_cog = to_upper_clean(r[col["cognome"]])
            if clean["cognome"] and row_cog and row_cog != clean["cognome"]:
                continue
            if r[col["linkedin_url"]].strip() == li_url:
                matched_row_num = idx
                existing_row = r
                break

    if not matched_row_num and clean["email"]:
        for idx, r in enumerate(all_values[1:], start=2):
            while len(r) < len(SHEET_HEADERS):
                r.append("")
            if to_upper_clean(r[col["email"]]) == clean["email"]:
                matched_row_num = idx
                existing_row = r
                break

    if not matched_row_num and clean["cognome"] and clean["nome"]:
        for idx, r in enumerate(all_values[1:], start=2):
            while len(r) < len(SHEET_HEADERS):
                r.append("")
            st = r[col["status_pipeline"]].strip()
            if (
                st not in ("4_SYNCED_BASEROW", "3_DISCARDED")
                and to_upper_clean(r[col["cognome"]]) == clean["cognome"]
                and to_upper_clean(r[col["nome"]]) == clean["nome"]
            ):
                matched_row_num = idx
                existing_row = r
                break

    if matched_row_num and existing_row:
        same_cog = not clean["cognome"] or to_upper_clean(existing_row[col["cognome"]]) == clean["cognome"]
        same_url = bool(li_url and existing_row[col["linkedin_url"]].strip() == li_url and same_cog)
        keep_baserow_id = existing_row[col["baserow_row_id"]] if same_url else ""
        keep_baserow_file = ""

        updated_row = [
            existing_row[col["uid_hash"]],
            "2_READY_FOR_BASEROW",
            "LOCAL_PDF",
            clean["cognome"] or to_upper_clean(existing_row[col["cognome"]]),
            clean["nome"] or to_upper_clean(existing_row[col["nome"]]),
            li_url or existing_row[col["linkedin_url"]],
            clean["telefono"] or existing_row[col["telefono"]],
            clean["email"] or to_upper_clean(existing_row[col["email"]]),
            clean["posizione"] or to_upper_clean(existing_row[col["posizione"]]),
            clean["settori"] or to_upper_clean(existing_row[col["settori"]]),
            clean["citta"] or to_upper_clean(existing_row[col["citta"]]),
            clean["regione"] or to_upper_clean(existing_row[col["regione"]]),
            clean["provincia"] or to_upper_clean(existing_row[col["provincia"]]),
            clean["note"] or to_upper_clean(existing_row[col["note"]]),
            str(final_pdf_path),
            keep_baserow_file,
            keep_baserow_id,
            today_iso(),
            "",
        ]
        ws.update(range_name=f"A{matched_row_num}:S{matched_row_num}", values=[updated_row], value_input_option="RAW")
    else:
        uid = compute_uid(li_url, clean["email"], clean["telefono"], clean["cognome"], clean["nome"])
        new_row = [
            uid, "2_READY_FOR_BASEROW", "LOCAL_PDF",
            clean["cognome"], clean["nome"], li_url,
            clean["telefono"], clean["email"], clean["posizione"],
            clean["settori"], clean["citta"], clean["regione"], clean["provincia"],
            clean["note"], str(final_pdf_path), "", "", today_iso(), "",
        ]
        append_rows_raw(ws, [new_row])

    sync_ready_rows()


class PDFInboxHandler(FileSystemEventHandler):
    def __init__(self, gemini: GeminiKeyPool):
        self.gemini = gemini

    def on_created(self, event):
        if not event.is_directory and event.src_path.lower().endswith(".pdf"):
            process_single_pdf(Path(event.src_path), self.gemini)

    def on_moved(self, event):
        if not event.is_directory and event.dest_path.lower().endswith(".pdf"):
            process_single_pdf(Path(event.dest_path), self.gemini)


def start_watchdog():
    ensure_dirs()
    gemini = GeminiKeyPool()
    for existing_pdf in sorted(INBOX_DIR.glob("*.[pP][dD][fF]")):
        process_single_pdf(existing_pdf, gemini)

    observer = Observer()
    observer.schedule(PDFInboxHandler(gemini), str(INBOX_DIR), recursive=False)
    observer.start()
    print(f"Watchdog attivo su: {INBOX_DIR}\nSalva qui i PDF (Cmd+P da LinkedIn o CV ricevuti). Premi Ctrl+C per chiudere.")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        observer.stop()
    observer.join()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--open", type=int, default=0, help="Apre N profili LinkedIn qualificati nel browser")
    parser.add_argument("--watch", action="store_true", help="Avvia il Watchdog sulla cartella inbox_pdf")
    args = parser.parse_args()

    ensure_dirs()
    if args.open > 0:
        open_daily_batch(args.open)
    if args.watch:
        start_watchdog()
