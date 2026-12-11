
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from pathlib import Path
from typing import List, Optional
import secrets
import os
import httpx

app = FastAPI(title="Buna KENO API")
http_client = None


@app.on_event("startup")
async def startup_event():
    global http_client
    http_client = httpx.AsyncClient(timeout=20.0)


@app.on_event("shutdown")
async def shutdown_event():
    global http_client
    if http_client:
        await http_client.aclose()
        http_client = None
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


# SUPABASE CONNECTION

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

    headers = kwargs.pop("headers", {})
    headers.update({
        "apikey": key,
        "Authorization": f"Bearer {key}"
    })

    response = await http_client.request(
        method,
        f"{url}/rest/v1/{path}",
        headers=headers,
        **kwargs
    )

    if response.status_code >= 400:
        raise HTTPException(
            status_code=400,
            detail=response.text[:500]
        )

    if not response.text:
        return None

    return response.json()




async def get_current_round_id():
    result = await supabase_request(
        "POST",
        "rpc/get_or_create_demo_round",
        json={}
    )

    return int(result)


# REQUEST MODELS

class PlayerRequest(BaseModel):
    player_code: str = Field(min_length=16, max_length=100)
    display_name: str = Field(default="Player", max_length=40)


class TicketRequest(BaseModel):
    player_code: str = Field(min_length=16, max_length=100)
    display_name: str = Field(default="Player", max_length=40)
    numbers: List[int] = Field(min_length=1, max_length=10)
    bet_amount: int = Field(ge=2)


# BASIC ROUTES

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


# TEST DATABASE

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
            "message": "Supabase connection failed",
            "details": str(error.detail)
        }


# REGISTER PLAYER

@app.post("/api/player/register")
async def register_player(data: PlayerRequest):
    player = await supabase_request(
        "POST",
        "players",
        params={"on_conflict": "player_code"},
        headers={
            "Prefer": "resolution=merge-duplicates,return=representation"
        },
        json={
            "player_code": data.player_code,
            "display_name": data.display_name.strip() or "Player"
        }
    )

    return {
        "success": True,
        "player": player[0] if player else None
    }


# GET PLAYER BALANCE

@app.get("/api/player/balance")
async def player_balance(player_code: str):
    rows = await supabase_request(
        "GET",
        "players",
        params={
            "select": "player_code,display_name,demo_balance",
            "player_code": f"eq.{player_code}",
            "limit": "1"
        }
    )

    if not rows:
        raise HTTPException(
            status_code=404,
            detail="Player not found"
        )

    return {
        "success": True,
        "balance": rows[0]["demo_balance"],
        "display_name": rows[0]["display_name"]
    }


# GET CURRENT ROUND

@app.get("/api/round/current")
async def current_round():
    round_id = await get_current_round_id()

    rows = await supabase_request(
        "GET",
        "game_rounds",
        params={
            "select": "id,round_number,status,starts_at,ends_at",
            "id": f"eq.{round_id}",
            "limit": "1"
        }
    )

    return {
        "success": True,
        "round": rows[0] if rows else None
    }


# PLACE TICKET

@app.post("/api/tickets/place")
async def place_ticket(data: TicketRequest):

    result = await supabase_request(
        "POST",
        "rpc/place_demo_ticket",
        json={
            "p_player_code": data.player_code,
            "p_display_name": data.display_name,
            "p_numbers": data.numbers,
            "p_bet_amount": data.bet_amount
        }
    )

    return result


# GET ALL TICKETS OR ONE PLAYER'S TICKETS


@app.get("/api/tickets")
async def get_tickets(
    scope: str = "all",
    player_code: Optional[str] = None,
    round_id: Optional[int] = None
):
    if scope not in ["all", "mine"]:
        raise HTTPException(
            status_code=400,
            detail="Invalid ticket scope"
        )

    if scope == "mine" and not player_code:
        raise HTTPException(
            status_code=400,
            detail="Player code is required"
        )

    if round_id is None:
        round_id = await get_current_round_id()

    params = {
        "select": "id,ticket_number,bet_amount,numbers,created_at,players(display_name)",
        "round_id": f"eq.{round_id}",
        "order": "created_at.desc"
    }

    if scope == "mine":
        players = await supabase_request(
            "GET",
            "players",
            params={
                "select": "id",
                "player_code": f"eq.{player_code}",
                "limit": "1"
            }
        )

        if not players:
            return {
                "success": True,
                "round_id": round_id,
                "tickets": []
            }

        params["player_id"] = f"eq.{players[0]['id']}"

    rows = await supabase_request(
        "GET",
        "tickets",
        params=params
    )

    tickets = []

    for row in rows:
        player_data = row.get("players") or {}

        if isinstance(player_data, list):
            name = (
                player_data[0].get("display_name", "Player")
                if player_data else "Player"
            )
        else:
            name = player_data.get("display_name", "Player")

        masked_name = (
            name[:1] + "***"
            if scope == "all" else name
        )

        tickets.append({
            "id": row["id"],
            "ticket_number": row["ticket_number"],
            "bet_amount": row["bet_amount"],
            "numbers": row["numbers"],
            "created_at": row["created_at"],
            "player_name": masked_name
        })

    return {
        "success": True,
        "round_id": round_id,
        "tickets": tickets
    }



# MY BET SUMMARY

@app.get("/api/tickets/summary")
async def ticket_summary(player_code: str):

    round_id = await get_current_round_id()

    players = await supabase_request(
        "GET",
        "players",
        params={
            "select": "id",
            "player_code": f"eq.{player_code}",
            "limit": "1"
        }
    )

    if not players:
        return {
            "success": True,
            "ticket_count": 0,
            "total_bet": 0
        }

    rows = await supabase_request(
        "GET",
        "tickets",
        params={
            "select": "bet_amount",
            "round_id": f"eq.{round_id}",
            "player_id": f"eq.{players[0]['id']}"
        }
    )

    return {
        "success": True,
        "ticket_count": len(rows),
        "total_bet": sum(
            row["bet_amount"] for row in rows
        )
    }


# GET PERSONAL HISTORY - PREVIOUS 20 ROUNDS

@app.get("/api/history")
async def get_history(player_code: str):

    # Find the player
    players = await supabase_request(
        "GET",
        "players",
        params={
            "select": "id,player_code,display_name",
            "player_code": f"eq.{player_code}",
            "limit": "1"
        }
    )

    if not players:
        return {
            "success": True,
            "rounds": []
        }

    player_id = players[0]["id"]

    # Get the latest 20 finished rounds
    rounds = await supabase_request(
        "GET",
        "game_rounds",
        params={
            "select": "id,round_number,status,drawn_numbers,starts_at,ends_at",
            "status": "eq.finished",
            "drawn_numbers": "not.is.null",
            "order": "round_number.desc",
            "limit": "20"
        }
    )

    if not rounds:
        return {
            "success": True,
            "rounds": []
        }

    # Get only this player's tickets in those rounds
    round_ids = [str(round["id"]) for round in rounds]

    tickets = await supabase_request(
        "GET",
        "tickets",
        params={
            "select": "id,round_id,ticket_number,numbers,bet_amount,created_at",
            "player_id": f"eq.{player_id}",
            "round_id": f"in.({','.join(round_ids)})",
            "order": "created_at.desc"
        }
    )

    # Group tickets by round
    history = []

    for round_data in rounds:
        round_tickets = [
            {
                "id": ticket["id"],
                "ticket_number": ticket["ticket_number"],
                "numbers": ticket["numbers"],
                "bet_amount": ticket["bet_amount"],
                "created_at": ticket["created_at"]
            }
            for ticket in tickets
            if ticket["round_id"] == round_data["id"]
        ]

        history.append({
            "round_id": round_data["id"],
            "round_number": round_data["round_number"],
            "status": round_data["status"],
            "drawn_numbers": round_data["drawn_numbers"],
            "tickets": round_tickets
        })

    return {
        "success": True,
        "total_rounds": len(history),
        "rounds": history
    }


# SAVED DRAW ENDPOINT

@app.post("/api/draw")
async def draw():
    result = await supabase_request(
        "POST",
        "rpc/complete_demo_round",
        json={}
    )

    if not isinstance(result, dict) or not result.get("success"):
        raise HTTPException(
            status_code=400,
            detail="Unable to complete round"
        )

    return result

