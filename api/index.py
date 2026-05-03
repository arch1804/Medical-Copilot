# Vercel serverless entry point — imports the FastAPI app from app.py
import sys
import os

# Make the project root importable
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import app  # noqa: F401 — Vercel needs this as 'app'
