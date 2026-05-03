import sys
import os

# Add the project root to sys.path so app.py can be imported
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import app
from mangum import Mangum

# Mangum wraps the ASGI FastAPI app to be compatible with
# Vercel's Lambda-based Python serverless runtime
handler = Mangum(app, lifespan="off")
