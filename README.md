# Wikidata Investor Enrichment

A Python script that searches Wikidata for investor names and adds entity details, Chinese names, and English and Chinese Wikipedia links. It flags uncertain matches for review.

## Requirements

Install the required package:

```bash
pip install requests
```

## Input

Prepare a CSV file with a column containing investor names. The default column name is `investor`.

## Run

```bash
python investor_wiki.py --input path/to/investors.csv --output investor_matches.csv
```

If your column has a different name, specify it with `--col`:

```bash
python investor_wiki.py --input path/to/investors.csv --col Investor --output investor_matches.csv
```

The script writes a match-results CSV and a log file. Review results marked `ambiguous` before relying on them.

## Data

The original tracker, investor list, match results, and logs are not included in this repository. Use an input file you’re authorized to process.
