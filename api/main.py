"""Creates the FastAPI application. Run from the repository root:

    uvicorn api.main:app --reload

Swagger (automatic documentation): http://localhost:8000/docs
"""
import logging

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

load_dotenv()  # .env at the repository root (NIM and database settings, used by the real agents)

from api.endpoints import incidents  # noqa: E402  (after load_dotenv, so the settings are already read)
from api.errors import register_error_handlers  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

# Libraries that write too much at INFO level (every HTTP call, the embedding progress bars). Only their
# warnings and errors are shown, so the terminal shows the line of each agent clearly.
for noisy in ("httpx", "httpx2", "huggingface_hub", "sentence_transformers"):
    logging.getLogger(noisy).setLevel(logging.WARNING)

app = FastAPI(
    title="Incident Copilot API",
    description="Receives the description of an incident and returns the report of the agents.",
    version="0.1.0",
)

# CORS: the React frontend runs on another address (Vite uses port 5173) than this API (port 8000).
# Without this, the browser blocks the calls from the frontend to the API.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["*"],
)

register_error_handlers(app)  # which HTTP answer each error of the API gets (errors.py)
app.include_router(incidents.router, prefix="/api/v1")


@app.get("/api/v1/health", tags=["health"], summary="Checks that the API is running")
def health() -> dict:
    return {"status": "ok"}
