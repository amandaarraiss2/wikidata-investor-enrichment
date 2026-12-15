# Wikidata Investor Enrichment

A Python script that searches Wikidata for investor names and adds entity details, Chinese names, and English and Chinese Wikipedia links. It flags uncertain matches for review.

## Requirements

Install the required package:

```bash
pip install requests

## Input

Prepare a CSV file with a column containing investor names. The default column name is `investor`.

## Run

```bash
python investor_wiki.py --input path/to/investors.csv --output investor_matches.csv
