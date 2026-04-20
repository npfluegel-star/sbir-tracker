#!/bin/bash
echo "=== Initializing SBIR Tracker git repo ==="

# Initialize git
git init

# Set main as default branch
git branch -M main

# Stage everything (.gitignore will exclude .env and db)
git add .

# Confirm what's being committed (so user can verify .env is excluded)
echo ""
echo "=== Files staged for first commit ==="
git status
echo ""

# Commit
git commit -m "Initial commit: SBIR tracker pipeline"

echo ""
echo "=== Done. Next steps printed below ==="
echo "1. Go to github.com and create a new PRIVATE repo called sbir-tracker"
echo "2. Copy the repo URL (ends in .git)"
echo "3. Run: git remote add origin YOUR_URL_HERE"
echo "4. Run: git push -u origin main"
echo "5. Then add your ANTHROPIC_API_KEY as a GitHub secret"
