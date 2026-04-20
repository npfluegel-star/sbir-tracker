# SBIR Tracker

Private pipeline for monitoring early-stage deep tech companies 
receiving SBIR/STTR grants before they appear in Crunchbase.

## What it does
- Pulls weekly from SBIR.gov across 5 technology domains
- Enriches abstracts with Claude AI (domain tagging, summaries)
- Detects signal patterns: multi-award companies, phase upgrades, 
  high-value single awards
- Exports ranked CSV for analysis

## Commands
python main.py init     # initialize database
python main.py pull     # fetch + enrich + detect signals  
python main.py show     # display top companies by signal score
python main.py export   # export CSV to /data/

## Domains tracked
healthcare_it, meddevice, industrial_auto, energy, defense_tech
