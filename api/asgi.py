"""Entry point for uvicorn, the server that runs the API (like wsgi.py for the Flask pages).

    uvicorn api.asgi:app --port 8001

The settings (GEMINI_API_KEY, limits, DATA_FOLDER...) come from the same .env as the Flask app.
In Docker they come from docker-compose.yml (env_file: .env) and there is no .env file inside.
"""

from pathlib import Path

from dotenv import load_dotenv

from api.main import create_api

PROJECT_FOLDER = Path(__file__).resolve().parent.parent

load_dotenv(PROJECT_FOLDER / ".env")  # does nothing if the file is missing (as in Docker)

app = create_api()
