#!/usr/bin/env python
# coding: utf-8

# In[ ]:


import argparse
import csv
import os
import random
import re
import sys
import time
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlencode

import requests

# ── CONFIG ────────────────────────────────────────────────────────────────────
PROJECT_NAME = "InvestorAuthorityMapping/1.0"
CONTACT_EMAIL = "contact@example.com"  
USER_AGENT = f"{PROJECT_NAME} (+{CONTACT_EMAIL})"

API_BASE = "https://www.wikidata.org/w/api.php"
SEARCH_LIMIT = 6
REQUEST_TIMEOUT = 25
SLEEP_BETWEEN = (0.5, 0.75)  

LOG_PATH = "wikidata_lookup.log"
OUTPUT_CSV = "investor_matches.csv"

ORG_TERMS = [
    "company", "corporation", "bank", "group", "holding", "holdings",
    "limited", "ltd", "inc", "co.", "investment", "investments",
    "venture", "capital", "fund", "asset management", "insurance"
]

CSV_COLUMNS = [
    "investor_original",
    "investor_clean",
    "wikidata_id",
    "label_en",
    "description_en",
    "wikipedia_en",
    "wikipedia_zh",
    "chinese_name",
    "status",
    "match_method",
    "match_score",
    "error_message",
    "timestamp",
]

HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "application/json",
}

# ── UTILS ─────────────────────────────────────────────────────────────────────

#time stamps 
def now_utc() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")

#log formatting 
def log(level: str, msg: str) -> None:
    line = f"{now_utc()} | {level.upper():7s} | {msg}"
    print(line, flush=True)
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:
        pass
        
#pauses for rate limits
def polite_sleep():
    time.sleep(random.uniform(*SLEEP_BETWEEN))
    
#normalizing white spaces
WS_RE = re.compile(r"\s+", re.UNICODE)
def normalize_ws(s: Optional[str]) -> str:
    if s is None:
        return ""
    s = str(s)
    s = s.replace("\u00A0", " ").replace("\u200B", "")
    s = WS_RE.sub(" ", s)
    return s.strip()

#removing stuff in parenthesis
PARENS_RE = re.compile(r"\s*\([^)]*\)")
def strip_parens(s: str) -> str:
    return PARENS_RE.sub("", s).strip()

#lower case everything
def lower_norm(s: str) -> str:
    return normalize_ws(s).lower()

#checking if the org terms are present
def contains_org_terms(desc: str) -> bool:
    d = desc.lower()
    return any(term in d for term in ORG_TERMS)

# ── WIKIDATA API CALLS ────────────────────────────────────────────────────────

#get candidate matches
def wbsearchentities(name: str) -> Tuple[Optional[List[Dict]], Optional[str]]:
    """
    Returns (results, error_message)
    results is a list of dicts with keys: id, label, description, match? etc.
    """
    params = {
        "action": "wbsearchentities",
        "format": "json",
        "language": "en",
        "type": "item",
        "search": name,
        "limit": SEARCH_LIMIT,
    }
    try:
        r = requests.get(API_BASE, params=params, headers=HEADERS, timeout=REQUEST_TIMEOUT)
        polite_sleep()
        if r.status_code != 200:
            return None, f"HTTP {r.status_code}: {r.text[:200]}"
        data = r.json()
        return data.get("search", []), None
    except Exception as e:
        return None, str(e)

#enrich full labels, descriptions and wikipedia links
def wbgetentities(qid: str) -> Tuple[Optional[Dict], Optional[str]]:
    """
    Returns (entity, error_message) for a single QID.
    Fetch labels/descriptions in EN + Chinese variants; sitelinks with URLs.
    """
    langs = ["en", "zh", "zh-hans", "zh-hant", "zh-cn", "zh-tw", "zh-yue"]
    params = {
        "action": "wbgetentities",
        "format": "json",
        "ids": qid,
        "props": "labels|descriptions|sitelinks/urls",
        "languages": "|".join(langs),
        "sitefilter": "enwiki|zhwiki|zh_yuewiki",
    }
    try:
        r = requests.get(API_BASE, params=params, headers=HEADERS, timeout=REQUEST_TIMEOUT)
        polite_sleep()
        if r.status_code != 200:
            return None, f"HTTP {r.status_code}: {r.text[:200]}"
        data = r.json()
        entities = data.get("entities", {})
        return entities.get(qid), None
    except Exception as e:
        return None, str(e)

# ── RANKING / MATCHING ────────────────────────────────────────────────────────

#grading
def score_candidate(name_clean: str, cand: Dict) -> Tuple[float, str]:
    """
    Scoring with simple transparent rules:
    - exact label (case-insensitive) → 1.00 (exact_label)
    - near-exact (strip parentheses & compare) or substring containment → 0.95 (exact_label)
    - description contains org terms → 0.85 (org_description)
    - otherwise → 0.50 (fallback_first)
    """
    label = cand.get("label") or ""
    desc = cand.get("description") or ""

    n0 = lower_norm(name_clean)
    l0 = lower_norm(label)

    if n0 and l0 and n0 == l0:
        return 1.00, "exact_label"

    n1 = lower_norm(strip_parens(name_clean))
    l1 = lower_norm(strip_parens(label))
    if n1 and l1 and (n1 == l1 or n1 in l1 or l1 in n1):
        return 0.95, "exact_label"

    if desc and contains_org_terms(desc):
        return 0.85, "org_description"

    return 0.50, "fallback_first"

#choosing best grades
def choose_best(name_clean: str, results: List[Dict]) -> Tuple[Optional[Dict], str, float, List[Tuple[str,float,str]]]:
    """
    Returns: (best_candidate_or_None, match_method, match_score, alternates[(qid,score,label)...])
    Also returns alternates for ambiguity logging.
    """
    if not results:
        return None, "no_match", 0.0, []

    scored = []
    for r in results:
        sc, mm = score_candidate(name_clean, r)
        scored.append((sc, mm, r))

    scored.sort(key=lambda x: x[0], reverse=True)
    best_score, best_method, best = scored[0]
    alternates = [(c.get("id",""), s, c.get("label","")) for (s, _m, c) in scored[1:]]

    return best, best_method, best_score, alternates

# ── ENRICHMENT EXTRACTORS ─────────────────────────────────────────────────────

def extract_enrichment(qid: str, fallback_label: str = "", fallback_desc: str = "") -> Tuple[Dict, Optional[str]]:
    """
    Pulls label_en, description_en, chinese_name, wikipedia_en, wikipedia_zh
    from wbgetentities. Falls back to provided search label/desc if missing.
    """
    entity, err = wbgetentities(qid)
    if err or not entity:
        return {
            "label_en": fallback_label or "",
            "description_en": fallback_desc or "",
            "chinese_name": "",
            "wikipedia_en": "",
            "wikipedia_zh": "",
        }, err
#unpack fields from json
    labels = entity.get("labels", {}) or {}
    descs = entity.get("descriptions", {}) or {}
    sitelinks = entity.get("sitelinks", {}) or {}
    
#english label and description
    label_en = labels.get("en", {}).get("value") or fallback_label or ""
    description_en = descs.get("en", {}).get("value") or fallback_desc or ""

#chinese names
    chinese_name = ""
    for k in ["zh", "zh-hans", "zh-hant", "zh-cn", "zh-tw"]:
        v = labels.get(k, {})
        if v and v.get("value"):
            chinese_name = v["value"]
            break
            
#wikipedia links
    wikipedia_en = sitelinks.get("enwiki", {}).get("url", "") or ""
    wikipedia_zh = sitelinks.get("zhwiki", {}).get("url", "") or ""

    return {
        "label_en": label_en,
        "description_en": description_en,
        "chinese_name": chinese_name,
        "wikipedia_en": wikipedia_en,
        "wikipedia_zh": wikipedia_zh,
    }, None

# ── IO HELPERS ────────────────────────────────────────────────────────────────

def read_investor_names(input_path: str, colname: str) -> list[str]:
    """
    Robust CSV reader:
    - Tries csv.Sniffer
    - Falls back to common delimiters if header collapsed
    - Header match is case/whitespace-insensitive
    """

#setup
    import csv
    names = []
    with open(input_path, "r", encoding="utf-8", newline="") as f:
        sample = f.read(4096)
        f.seek(0)

        try:
            dialect = csv.Sniffer().sniff(sample)
            reader = csv.DictReader(f, dialect=dialect)
        except Exception:
            reader = csv.DictReader(f)  # default delimiter=','

        fieldnames = reader.fieldnames or []

        if len(fieldnames) == 1:
            raw = fieldnames[0]
            for delim in [",", ";", "\t", "|"]:
                if delim in raw:
                    f.seek(0)
                    reader = csv.DictReader(f, delimiter=delim)
                    fieldnames = reader.fieldnames or []
                    break

        norm = lambda s: (s or "").strip().lower()
        header_map = {norm(h): h for h in fieldnames}
        want = norm(colname)

        if want not in header_map:
            raise SystemExit(f"Input file missing column like '{colname}'. Found: {fieldnames}")

        real_col = header_map[want]
        for row in reader:
            names.append(row.get(real_col, "") or "")
    return names


# ── MAIN ──────────────────────────────────────────────────────────────────────

def process(input_csv: str, input_col: str, out_csv: str = OUTPUT_CSV):
    start_ts = now_utc()
    log("INFO", f"Start mapping | input={input_csv} col={input_col} out={out_csv}")

    names = read_investor_names(input_csv, input_col)

    with open(out_csv, "w", encoding="utf-8", newline="") as fout:
        w = csv.DictWriter(fout, fieldnames=CSV_COLUMNS)
        w.writeheader()

        for original in names:
            ts = now_utc()
            clean = normalize_ws(original)
            if not clean:
                w.writerow({
                    "investor_original": original,
                    "investor_clean": clean,
                    "wikidata_id": "",
                    "label_en": "",
                    "description_en": "",
                    "wikipedia_en": "",
                    "wikipedia_zh": "",
                    "chinese_name": "",
                    "status": "no_match",
                    "match_method": "",
                    "match_score": "",
                    "error_message": "",
                    "timestamp": ts,
                })
                continue

            # 1B: search
            results, err = wbsearchentities(clean)
            if err is not None:
                log("ERROR", f'API/network error for "{clean}": {err}')
                w.writerow({
                    "investor_original": original,
                    "investor_clean": clean,
                    "wikidata_id": "",
                    "label_en": "",
                    "description_en": "",
                    "wikipedia_en": "",
                    "wikipedia_zh": "",
                    "chinese_name": "",
                    "status": "api_error",
                    "match_method": "",
                    "match_score": "",
                    "error_message": err,
                    "timestamp": ts,
                })
                continue

            # choose best candidate
            best, method, score, alts = choose_best(clean, results or [])
            if not best:
                w.writerow({
                    "investor_original": original,
                    "investor_clean": clean,
                    "wikidata_id": "",
                    "label_en": "",
                    "description_en": "",
                    "wikipedia_en": "",
                    "wikipedia_zh": "",
                    "chinese_name": "",
                    "status": "no_match",
                    "match_method": "",
                    "match_score": "",
                    "error_message": "",
                    "timestamp": ts,
                })
                continue

            qid = best.get("id", "")
            label = best.get("label", "") or ""
            desc = best.get("description", "") or ""

            alt_close = [a for a in alts if a[1] >= (score - 0.05)]
            status = "ok" if not alt_close else "ambiguous"

            if status == "ok":
                log("INFO", f'Matched "{clean}" → wd:{qid} "{label}"')
            else:
                alts_str = ", ".join([f'{aid}:{alabel}({asc:.2f})' for (aid, asc, alabel) in alt_close[:5]])
                log("WARNING", f'Ambiguous: "{clean}" → kept {qid}; alternates=[{alts_str}]')

            # 1C: enrichment
            enrich, err2 = extract_enrichment(qid, fallback_label=label, fallback_desc=desc)
            if err2:
                log("ERROR", f'wbgetentities error for {qid}: {err2}')

            row = {
                "investor_original": original,
                "investor_clean": clean,
                "wikidata_id": qid,
                "label_en": enrich["label_en"],
                "description_en": enrich["description_en"],
                "wikipedia_en": enrich["wikipedia_en"],
                "wikipedia_zh": enrich["wikipedia_zh"],
                "chinese_name": enrich["chinese_name"],
                "status": status,
                "match_method": method,
                "match_score": f"{score:.2f}",
                "error_message": "" if not (err or err2) else (err2 or err),
                "timestamp": ts,
            }
            w.writerow(row)

    log("INFO", f"Finish mapping | wrote={out_csv} | log={LOG_PATH} | started={start_ts} ended={now_utc()}")

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True, help="Path to input CSV with an 'investor' column (or use --col)")
    ap.add_argument("--col", default="investor", help="Column name containing investor names (default: investor)")
    ap.add_argument("--output", default=OUTPUT_CSV, help=f"Output CSV path (default: {OUTPUT_CSV})")
    args = ap.parse_args()


    if "example.com" in CONTACT_EMAIL:
        log("WARNING", "Please set CONTACT_EMAIL in the script to a real contact address.")

    try:
        if os.path.exists(LOG_PATH):
            os.remove(LOG_PATH)
    except Exception:
        pass

    process(args.input, args.col, args.output)

if __name__ == "__main__":
    main()

