
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pathlib import Path
import secrets
import os
import httpx

app = FastAPI(title="Buna KENO API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.get("/")
async def home():
    html_file = Path(__file__).resolve().parent / "keno.html"

    if not html_file.is_file():
        return {"error": "keno.html not found"}

    return FileResponse(html_file)

@app.get("/health")
async def health():
    return {"status": "online"}

@app.get("/api/config")
async def config():
    return {
        "game": "Buna KENO",
        "min_bet": 2,
        "max_selections": 10,
        "draw_count": 20,
        "number_range": [1, 80],
        "selection_mode": "manual"
    }

@app.post("/api/draw")
async def draw():
    numbers = secrets.SystemRandom().sample(
        range(1, 81), 20
    )

    return {"success": True, "drawn_numbers": numbers}

@app.get("/api/db-test")
async def database_test():
    supabase_url = os.getenv("SUPABASE_URL")
    secret_key = os.getenv("SUPABASE_SECRET_KEY")

    if not supabase_url or not secret_key:
        return {
            "success": False,
            "message": "Supabase environment variables are missing"
        }

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.get(
                f"{supabase_url.rstrip('/')}/rest/v1/players",
                params={"select": "id", "limit": "1"},
                headers={
                    "apikey": secret_key
                }
            )

            response.raise_for_status()

        return {
            "success": True,
            "message": "Supabase database connected"
        }

    except httpx.HTTPStatusError as error:
        return {
            "success": False,
            "message": "Supabase rejected the request",
            "status_code": error.response.status_code,
            "details": error.response.text[:500]
        }

    except Exception as error:
        return {
            "success": False,
            "message": "Could not connect to Supabase",
            "details": str(error)[:300]
        }

