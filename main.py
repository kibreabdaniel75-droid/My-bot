
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pathlib import Path
import secrets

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

    return {
        "success": True,
        "drawn_numbers": sorted(numbers)
    }
