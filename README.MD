# Literature Finder – Generic Keyword-Based Academic Paper Retriever

This project provides a **generic, configurable literature search tool** for retrieving academic papers from public APIs such as **Crossref** and optionally enriching them with metadata from **Semantic Scholar**.  
All search behavior—keywords, groups, year range, filtering strictness, and API request parameters—can be fully controlled via a **JSON configuration file**, making the tool reusable across many research domains.

---

## 🔍 Overview

The Literature Finder performs the following tasks:

1. **Queries the Crossref API** to retrieve papers matching broad search terms.
2. Applies **strict local filtering** based on:
   - keyword groups,
   - required and optional match criteria,
   - year range limits.
3. **Deduplicates** records based on DOI.
4. (Optional) Enriches results using the **Semantic Scholar API**:
   - abstract (more complete than Crossref),
   - citation count,
   - venue,
   - paper URL.
5. **Exports** results into:
   - CSV,
   - Excel,
   - BibTeX.
6. Produces simple **plots**, such as publication counts per year.

The project is suitable for **systematic literature reviews**, **survey papers**, **domain mapping**, or any task where group-based keyword screening is needed.

---

## ✨ Features

- Keyword-group–based filtering:
  - **Required groups**: all must match at least once.
  - **Optional groups**: customizable minimum number of groups needed.
- Configurable **year filtering** (min/max year).
- **Cursor-based pagination** for high recall.
- Robust **retry & backoff** behavior for API limits.
- JSON-based configuration to avoid editing Python files.
- Optional Semantic Scholar enrichment for more complete metadata.
- Multiple export formats.
- Standalone, no database needed.

---

## 📦 Project Structure

```text
.
├── literature_finder.py        # Main script (your code)
├── config_keywords.json        # Keyword groups + configuration
├── SearchedArticles_UsingLiteratureFinder.csv
├── SearchedArticles_UsingLiteratureFinder.xlsx
└── SearchedArticles_UsingLiteratureFinder.bib

---

## 🛠 Requirements to Run

- Python **3.9+**
- Required libraries:
  - `requests`
  - `pandas`
  - `matplotlib`
  - `openpyxl` (optional, for Excel)

Install them with:

```bash
pip install requests pandas matplotlib openpyxl


```bash
python literature_finder.py