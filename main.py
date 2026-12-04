
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from pathlib import Path
import secrets
import os
import uuid
import httpx

app = FastAPI(title="Buna KENO API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ---------------------------------
# SUPABASE CONNECTION
# ---------------------------------

def get_supabase_settings():
    url = os.getenv("SUPABASE_URL")
    key = os.getenv("SUPABASE_SECRET_KEY")

    if not url or not key:
        raise HTTPException(
            status_code=500,
            detail="Supabase environment variables are missing"
        )

    return url.rstrip("/"), key


async def supabase_request(method, path, **kwargs):
    url, key = get_supabase_settings()

    headers = {
        "apikey": key,
        "Content-Type": "application/json"
    }

    if "headers" in kwargs:
        headers.update(kwargs.pop("headers"))

    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            response = await client.request(
                method,
                f"{url}/rest/v1/{path}",
                headers=headers,
                **kwargs
            )

        if response.status_code >= 400:
            raise HTTPException(
                status_code=response.status_code,
                detail=response.text[:500]
            )

        if response.text:
            return response.json()

        return None

    except httpx.RequestError:
        raise HTTPException(
            status_code=503,
            detail="Could not connect to Supabase"
        )


# ---------------------------------
# PLAYER NAME MASKING
# ---------------------------------

def mask_name(name):
    name = (name or "Player").strip()

    if len(name) <= 2:
        return name[0] + "***" if name else "Player"

    return name[0] + ("*" * min(len(name) - 2, 6)) + name[-1]


# ---------------------------------
# REQUEST MODELS
# ---------------------------------

class PlayerCreate(BaseModel):
    display_name: str = Field(default="Player", max_length=40)


class TicketCreate(BaseModel):
    player_code: str
    numbers: list[int]
    bet_amount: int = Field(ge=2)


# ---------------------------------
# MAIN PAGE
# ---------------------------------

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
        "max_tickets": 20,
        "draw_count": 20,
        "number_range": [1, 80],
        "selection_mode": "manual"
    }


# ---------------------------------
# DATABASE TEST
# ---------------------------------

@app.get("/api/db-test")
async def database_test():
    try:
        await supabase_request(
            "GET",
            "players",
            params={"select": "id", "limit": "1"}
        )

        return {
            "success": True,
            "message": "Supabase database connected"
        }

    except HTTPException as error:
        return {
            "success": False,
            "message": "Supabase request failed",
            "status_code": error.status_code,
            "details": str(error.detail)
        }


# ---------------------------------
# CREATE PLAYER
# ---------------------------------

@app.post("/api/player")
async def create_player(data: PlayerCreate):
    player_code = str(uuid.uuid4())
    display_name = data.display_name.strip() or "Player"

    result = await supabase_request(
        "POST",
        "players",
        params={"select": "id,player_code,display_name,demo_balance"},
        headers={"Prefer": "return=representation"},
        json={
            "player_code": player_code,
            "display_name": display_name
        }
    )

    if not result:
        raise HTTPException(
            status_code=500,
            detail="Could not create player"
        )

    player = result[0]

    return {
        "success": True,
        "player_code": player["player_code"],
        "display_name": player["display_name"],
        "demo_balance": player["demo_balance"]
    }


# ---------------------------------
# GET OR CREATE SHARED ROUND
# ---------------------------------

@app.get("/api/round")
async def get_round():
    result = await supabase_request(
        "POST",
        "rpc/get_or_create_round",
        json={}
    )

    if not result:
        raise HTTPException(
            status_code=500,
            detail="Could not get current round"
        )

    round_data = result[0] if isinstance(result, list) else result

    return {
        "success": True,
        "round": round_data
    }


# ---------------------------------
# PLACE TICKET
# ---------------------------------

@app.post("/api/tickets")
async def place_ticket(data: TicketCreate):

    if len(data.numbers) < 1 or len(data.numbers) > 10:
        raise HTTPException(
            status_code=400,
            detail="Select between 1 and 10 numbers"
        )

    if len(set(data.numbers)) != len(data.numbers):
        raise HTTPException(
            status_code=400,
            detail="Duplicate numbers are not allowed"
        )

    if any(number < 1 or number > 80 for number in data.numbers):
        raise HTTPException(
            status_code=400,
            detail="Numbers must be between 1 and 80"
        )

    result = await supabase_request(
        "POST",
        "rpc/place_demo_ticket",
        json={
            "p_player_code": data.player_code,
            "p_numbers": data.numbers,
            "p_bet": data.bet_amount
        }
    )

    return result


# ---------------------------------
# ALL TICKETS + PRIVATE COUNTERS
# ---------------------------------

@app.get("/api/tickets")
async def get_tickets(player_code: str):

    # Find the player
    players = await supabase_request(
        "GET",
        "players",
        params={
            "select": "id,player_code",
            "player_code": f"eq.{player_code}",
            "limit": "1"
        }
    )

    if not players:
        raise HTTPException(
            status_code=404,
            detail="Player not found"
        )

    player_id = players[0]["id"]

    # Get the shared current round
    round_result = await supabase_request(
        "POST",
        "rpc/get_or_create_round",
        json={}
    )

    if not round_result:
        raise HTTPException(
            status_code=500,
            detail="Could not get current round"
        )

    round_data = (
        round_result[0]
        if isinstance(round_result, list)
        else round_result
    )

    round_id = round_data["id"]

    # Load every ticket in the round
    all_tickets = await supabase_request(
        "GET",
        "tickets",
        params={
            "select": (
                "id,player_id,round_id,ticket_number,"
                "numbers,bet_amount,matches,"
                "player:players!tickets_player_id_fkey(display_name)"
            ),
            "round_id": f"eq.{round_id}",
            "order": "created_at.desc"
        }
    )

    # Own tickets first
    all_tickets.sort(
        key=lambda ticket: (
            ticket["player_id"] != player_id,
            -ticket["id"]
        )
    )

    my_tickets = [
        ticket for ticket in all_tickets
        if ticket["player_id"] == player_id
    ]

    my_bets = sum(
        ticket["bet_amount"] for ticket in my_tickets
    )

    public_tickets = []

    for ticket in all_tickets:

        is_mine = ticket["player_id"] == player_id

        player_info = ticket.get("player") or {}
        name = player_info.get("display_name", "Player")

        public_tickets.append({
            "id": ticket["id"],
            "ticket_number": ticket["ticket_number"],
            "numbers": ticket["numbers"],
            "bet_amount": ticket["bet_amount"],
            "matches": ticket["matches"],
            "is_mine": is_mine,
            "display_name": "My Ticket" if is_mine else mask_name(name),
            "status": "WAITING"
        })

    return {
        "success": True,
        "round_id": round_id,
        "all_count": len(all_tickets),
        "my_ticket_count": len(my_tickets),
        "my_bets": my_bets,
        "tickets": public_tickets
    }


# ---------------------------------
# RANDOM DRAW
# ---------------------------------

@app.post("/api/draw")
async def draw():
    numbers = secrets.SystemRandom().sample(
        range(1, 81), 20
    )

    return {
        "success": True,
        "drawn_numbers": numbers
    }
