# ===============================
# Literature Finder
# ===============================
# Features:
# - Crossref search with strict, group-based keyword logic
# - Main keyword (and synonyms) REQUIRED
# - Optional groups: (set min groups to match)
# - Year filtering, pagination, retries
# - (Optional) Enrich with Semantic Scholar by DOI (abstracts, citations)
# - Export CSV, Excel, BibTeX; trend plot (matplotlib)
# ===============================

import requests, time, re, math, json
import pandas as pd
from datetime import datetime
import matplotlib.pyplot as plt
from typing import List, Optional, Tuple, Dict, Any
from pathlib import Path

CROSSREF_URL = "https://api.crossref.org/works"
S2_BATCH_URL = "https://api.semanticscholar.org/graph/v1/paper/batch"

CONFIG_PATH = "config_keywords.json"

# ==========
# Config loader (from JSON)
# ==========
def load_config_json(
    path: str | Path = CONFIG_PATH,
) -> Tuple[List[List[str]], List[List[str]], Dict[str, Any]]:
    
    path = Path(path)
    with path.open("r", encoding="utf-8") as f:
        raw = json.load(f)

    kw = raw["keyword_groups"]
    cfg = raw["config"]

    required_any_groups: List[List[str]] = kw["required_any"]

    opt = kw["optional"]
    optional_groups: List[List[str]] = [
        opt["iot"],
        opt["blockchain"],
        opt["sec_priv"],
        opt["wsn"],
    ]

    return required_any_groups, optional_groups, cfg


# Load config at import time
REQUIRED_ANY_GROUPS, OPTIONAL_GROUPS, _CFG = load_config_json()

MIN_OPTIONAL_GROUPS_MATCH: int = _CFG["min_optional_groups_match"]
MIN_YEAR: Optional[int] = _CFG["min_year"]
MAX_YEAR: Optional[int] = _CFG["max_year"]
ROWS_PER_PAGE: int = _CFG["rows_per_page"]
MAX_RESULTS: int = _CFG["max_results"]
SLEEP: float = _CFG["sleep"]

# ==========
# Utilities
# ==========
def _clean_text(x: Optional[str]) -> str:
    if not x:
        return ""
    # Crossref abstracts can be JATS XML
    x = re.sub(r"<[^>]+>", " ", x)
    x = re.sub(r"\s+", " ", x).strip()
    return x


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "")).strip().lower()


def _authors_list(item) -> List[str]:
    out = []
    for a in item.get("author", []) or []:
        given = a.get("given", "")
        family = a.get("family", "")
        # "Family, Given"
        name = f"{family}, {given}".strip(", ")
        if name:
            out.append(name)
    return out


def _year_from_item(item) -> Optional[int]:
    for key in ("published-print", "published-online", "issued"):
        date = item.get(key, {})
        parts = date.get("date-parts", [])
        if parts and parts[0]:
            y = parts[0][0]
            if isinstance(y, int):
                return y
    return None


def _dedup_by_doi(rows: List[dict]) -> List[dict]:
    seen = set()
    out = []
    for r in rows:
        doi = (r.get("doi") or "").lower()
        if doi and doi in seen:
            continue
        if doi:
            seen.add(doi)
        out.append(r)
    return out

# ==========
# Matching logic
# ==========
def _group_match(haystack: str, terms: List[str]) -> bool:
    """Return True if ANY term in group appears in haystack."""
    for t in terms:
        t = _norm(t)
        if not t:
            continue
        if t in haystack:
            return True
    return False


def _passes_filters(
    haystack: str,
    required_any_groups: List[List[str]],
    optional_groups: List[List[str]],
    min_optional_groups_match: int,
) -> bool:
    # required: each group must match at least one of its terms
    for grp in required_any_groups:
        if not _group_match(haystack, grp):
            return False
    # optional: count how many groups match
    opt_hits = sum(1 for grp in optional_groups if _group_match(haystack, grp))
    return opt_hits >= min_optional_groups_match

# ==========
# Crossref search with cursor pagination and strict post-filtering
# ==========
def crossref_search_filtered(
    required_any_groups: List[List[str]],
    optional_groups: List[List[str]],
    min_optional_groups_match: int = 1,
    min_year: Optional[int] = None,
    max_year: Optional[int] = None,
    rows_per_page: int = 100,          # Crossref max 100
    max_results: int = 1000,           # overall cap
    sleep: float = 0.15,               # politeness
    max_attempts: int = 5,
) -> pd.DataFrame:
    # Build a broad seed query to recall candidates (strictness applied locally)
    seed_terms = []
    for grp in (required_any_groups + optional_groups):
        # include just a few from each group to avoid over-long query
        seed_terms.extend(grp[:3])
    loose_query = " ".join(sorted(set(seed_terms)))

    params = {
        "query": loose_query,
        "rows": rows_per_page,
        "sort": "score",
        "order": "desc",
        "cursor": "*",
    }
    fltrs = []
    if min_year:
        fltrs.append(f"from-pub-date:{min_year}-01-01")
    if max_year:
        fltrs.append(f"until-pub-date:{max_year}-12-31")
    if fltrs:
        params["filter"] = ",".join(fltrs)

    results = []
    fetched = 0

    while True:
        # Retry/backoff loop
        for attempt in range(1, max_attempts + 1):
            r = requests.get(CROSSREF_URL, params=params, timeout=30)
            if r.status_code == 429:
                # Rate-limited
                time.sleep(1.2 * attempt)
                continue
            try:
                r.raise_for_status()
            except Exception:
                # transient server error?
                if r.status_code >= 500:
                    time.sleep(1.2 * attempt)
                    continue
                else:
                    raise
            break

        data = r.json()
        items = data.get("message", {}).get("items", [])
        if not items:
            break

        for it in items:
            title = (it.get("title") or [""])[0]
            abstract = _clean_text(it.get("abstract", ""))
            subjects = " ".join(it.get("subject", []) or [])
            venue = " ".join(it.get("container-title", []) or [])
            haystack = _norm(" ".join([title, abstract, subjects, venue]))

            if not _passes_filters(
                haystack,
                required_any_groups,
                optional_groups,
                min_optional_groups_match,
            ):
                continue

            row = {
                "title": title,
                "authors": "; ".join(_authors_list(it)),
                "venue": venue,
                "publisher": it.get("publisher", ""),
                "type": it.get("type", ""),
                "year": _year_from_item(it),
                "doi": it.get("DOI", ""),
                "url": it.get("URL") or (f"https://doi.org/{it.get('DOI','')}"),
                "abstract": abstract,
                "reference_count": it.get("references-count"),
                "is_referenced_by_count": it.get("is-referenced-by-count"),
                "score": it.get("score"),
                "source": "crossref",
            }
            results.append(row)
            fetched += 1
            if fetched >= max_results:
                break

        if fetched >= max_results:
            break

        # advance cursor
        params["cursor"] = data.get("message", {}).get("next-cursor")
        if not params["cursor"]:
            break

        time.sleep(sleep)

    results = _dedup_by_doi(results)
    df = pd.DataFrame(results)

    # Post year-filter in case Crossref item lacked pub-date fields
    if not df.empty and min_year:
        df = df[df["year"].fillna(0).astype(int) >= int(min_year)]
    if not df.empty and max_year:
        df = df[df["year"].fillna(9999).astype(int) <= int(max_year)]

    return df.reset_index(drop=True)

# ==========
# Semantic Scholar enrichment (by DOI)
# ==========
def enrich_with_semantic_scholar_by_doi(
    df: pd.DataFrame,
    s2_api_key: str = "",
    batch_size: int = 100,
    sleep: float = 0.2,
) -> pd.DataFrame:
    """
    Enrich rows that have a DOI using Semantic Scholar /paper/batch.
    Adds: s2_abstract, s2_citation_count, s2_url, s2_venue
    """
    if df.empty or "doi" not in df.columns:
        return df

    headers = {"Content-Type": "application/json", "User-Agent": "lit-collector/1.0"}
    if s2_api_key:
        headers["x-api-key"] = s2_api_key

    dois = [d for d in df["doi"].fillna("").tolist() if d]
    if not dois:
        return df

    # Prepare mapping from DOI -> enrichment
    enrich = {}

    # Batch POST
    for i in range(0, len(dois), batch_size):
        batch = dois[i:i + batch_size]
        ids = [f"DOI:{d}" for d in batch]

        payload = {
            "ids": ids,
            "fields": "title,abstract,year,citationCount,venue,url,externalIds,authors"
        }
        for attempt in range(1, 6):
            resp = requests.post(S2_BATCH_URL, json=payload, headers=headers, timeout=45)
            if resp.status_code == 429:
                time.sleep(1.2 * attempt); continue
            try:
                resp.raise_for_status()
            except Exception:
                if resp.status_code >= 500:
                    time.sleep(1.2 * attempt); continue
                else:
                    raise
            break

        data = resp.json()
        # data is a list of paper dicts (may contain None entries for unknown DOIs)
        if not isinstance(data, list):
            time.sleep(sleep)
            continue

        for p in data:
            if not p:
                continue
            # pull DOI from externalIds if present
            ext = p.get("externalIds") or {}
            doi = ext.get("DOI", "")
            if not doi:
                # sometimes S2 returns normalized IDs; try to recover from url or skip
                continue
            abstr = _clean_text(p.get("abstract", "") or "")
            enrich[doi.lower()] = {
                "s2_abstract": abstr,
                "s2_citation_count": p.get("citationCount"),
                "s2_url": p.get("url"),
                "s2_venue": p.get("venue"),
            }

        time.sleep(sleep)

    if enrich:
        df = df.copy()
        df["doi_lower"] = df["doi"].str.lower().fillna("")
        df["s2_abstract"] = df["doi_lower"].map(lambda d: enrich.get(d, {}).get("s2_abstract"))
        df["s2_citation_count"] = df["doi_lower"].map(lambda d: enrich.get(d, {}).get("s2_citation_count"))
        df["s2_url"] = df["doi_lower"].map(lambda d: enrich.get(d, {}).get("s2_url"))
        df["s2_venue"] = df["doi_lower"].map(lambda d: enrich.get(d, {}).get("s2_venue"))
        # Prefer S2 abstract if Crossref abstract missing
        df["abstract"] = df.apply(
            lambda r: r["abstract"] if (isinstance(r["abstract"], str) and r["abstract"].strip())
            else (r["s2_abstract"] if isinstance(r.get("s2_abstract"), str) else r["abstract"]),
            axis=1
        )
        df = df.drop(columns=["doi_lower"])
    return df

# ==========
# Exports
# ==========
def export_csv(df: pd.DataFrame, path: str) -> None:
    df.to_csv(path, index=False)


def export_excel(df: pd.DataFrame, path: str) -> None:
    try:
        df.to_excel(path, index=False)
    except Exception:
        pass  # openpyxl optional


def export_bibtex(df: pd.DataFrame, path: str) -> None:
    with open(path, "w", encoding="utf-8") as f:
        for i, r in df.reset_index(drop=True).iterrows():
            year = str(r.get("year") or datetime.now().year)
            first_author = (r.get("authors") or "").split(";")[0].strip()
            last = re.sub(
                r"\W+",
                "",
                (first_author.split(",")[0] if "," in first_author else first_author).lower()
            ) or "anon"
            key = f"{last}{year}{i}"
            entry_type = "@article"
            v = (r.get("venue") or "").lower()
            if any(w in v for w in ["conf", "conference", "proc", "proceedings"]):
                entry_type = "@inproceedings"
            fields = {
                "title": r.get("title", ""),
                "author": r.get("authors", ""),
                "year": year,
                ("journal" if entry_type == "@article" else "booktitle"): r.get("venue", ""),
                "publisher": r.get("publisher", ""),
                "url": r.get("url", ""),
                "doi": r.get("doi", ""),
            }
            f.write(f"{entry_type}{{{key},\n")
            for k, v in fields.items():
                if v:
                    v = str(v).replace("\\", "\\\\").replace("\n", " ")
                    f.write(f"  {k} = {{{v}}},\n")
            f.write("}\n\n")

# ==========
# Trend plot
# ==========
def plot_papers_per_year(df: pd.DataFrame, title: str = "Papers per Year") -> None:
    if df.empty or "year" not in df.columns:
        print("No year data to plot.")
        return
    ser = df.dropna(subset=["year"]).copy()
    if ser.empty:
        print("No year data to plot.")
        return
    ser["year"] = ser["year"].astype(int)
    counts = ser.groupby("year").size().sort_index()
    plt.figure()
    counts.plot(kind="bar")
    plt.title(title)
    plt.xlabel("Year")
    plt.ylabel("Count")
    plt.show()

# ==========
# Semantic Scholar (optional) – get a free key: https://www.semanticscholar.org/product/api
# ==========
S2_API_KEY = ""                 # put your key here to enrich abstracts/citations (recommended)

# Output files
BASENAME = "SearchedArticles_UsingLiteratureFinder"
CSV_PATH = f"{BASENAME}.csv"
XLSX_PATH = f"{BASENAME}.xlsx"
BIB_PATH = f"{BASENAME}.bib"

# ==========
# Run
# ==========
if __name__ == "__main__":
    print("Searching Crossref (this may take a bit, using cursor pagination)...")
    df = crossref_search_filtered(
        required_any_groups=REQUIRED_ANY_GROUPS,
        optional_groups=OPTIONAL_GROUPS,
        min_optional_groups_match=MIN_OPTIONAL_GROUPS_MATCH,
        min_year=MIN_YEAR,
        max_year=MAX_YEAR,
        rows_per_page=ROWS_PER_PAGE,
        max_results=MAX_RESULTS,
        sleep=SLEEP,
    )
    print(f"Crossref results (after filtering & dedupe): {len(df)}")
    if not df.empty:
        print(df.head(10))

    # Enrich with Semantic Scholar (optional but recommended for abstracts)
    if S2_API_KEY:
        print("Enriching with Semantic Scholar by DOI...")
        df = enrich_with_semantic_scholar_by_doi(df, s2_api_key=S2_API_KEY)
        print("Enrichment complete.")

    # Exports
    if not df.empty:
        export_csv(df, CSV_PATH)
        export_excel(df, XLSX_PATH)
        export_bibtex(df, BIB_PATH)
        print(f"Saved: {CSV_PATH}, {XLSX_PATH}, {BIB_PATH}")
        plot_papers_per_year(df, title="LLM + (IoT/Blockchain/Security/WSN) — Papers per Year")
    else:
        print("No results matched your filters. Try lowering strictness or widening years.")