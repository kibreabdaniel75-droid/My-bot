
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from pathlib import Path
from typing import List, Optional
import secrets
import os
import httpx
import json
import hmac
import hashlib
import time
from urllib.parse import parse_qsl
from fastapi import Header, Depends

app = FastAPI(title="Buna KENO API")
http_client = None

@app.on_event("startup")
async def startup_event():
    global http_client

    http_client = httpx.AsyncClient(
        timeout=httpx.Timeout(
            connect=10.0,
            read=20.0,
            write=10.0,
            pool=10.0
        ),
        limits=httpx.Limits(
            max_connections=50,
            max_keepalive_connections=20,
            keepalive_expiry=30.0
        )
    )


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
        print(
            "SUPABASE ERROR:",
            response.status_code,
            response.text[:500]
        )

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


async def verify_telegram_user(init_data: str):
    print("TELEGRAM INIT DATA LENGTH:", len(init_data or ""))

    bot_token = os.getenv("BOT_TOKEN")

    if not bot_token:
        raise HTTPException(
            status_code=500,
            detail="BOT_TOKEN is missing"
        )

    if not init_data:
        raise HTTPException(
            status_code=401,
            detail="Open Buna KENO through Telegram"
        )

    try:
        parsed = dict(parse_qsl(init_data, keep_blank_values=True))
        received_hash = parsed.pop("hash", None)

        if not received_hash:
            raise ValueError("Missing Telegram hash")

        data_check_string = "\n".join(
            f"{key}={value}"
            for key, value in sorted(parsed.items())
        )

        secret_key = hmac.new(
            b"WebAppData",
            bot_token.encode(),
            hashlib.sha256
        ).digest()

        calculated_hash = hmac.new(
            secret_key,
            data_check_string.encode(),
            hashlib.sha256
        ).hexdigest()

        if not hmac.compare_digest(calculated_hash, received_hash):
            raise ValueError("Invalid Telegram signature")

        auth_date = int(parsed.get("auth_date", "0"))

        if abs(time.time() - auth_date) > 86400:
            raise ValueError("Telegram session expired")

        user = json.loads(parsed["user"])

        if not user.get("id"):
            raise ValueError("Telegram user ID missing")

        return user

    except Exception:
        raise HTTPException(
            status_code=401,
            detail="Telegram verification failed. Reopen the game."
        )


async def wallet_request(method, path, **kwargs):
    url = os.getenv("WALLET_SUPABASE_URL")
    key = os.getenv("WALLET_SUPABASE_SECRET_KEY")

    if not url or not key:
        raise HTTPException(
            status_code=500,
            detail="Central wallet connection is missing"
        )

    headers = kwargs.pop("headers", {})
    headers.update({
        "apikey": key,
        "Authorization": f"Bearer {key}"
    })

    response = await http_client.request(
        method,
        f"{url.rstrip('/')}/rest/v1/{path}",
        headers=headers,
        **kwargs
    )

    if response.status_code >= 400:
        print("WALLET ERROR STATUS:", response.status_code)
        print("WALLET ERROR BODY:", response.text[:1000])

        raise HTTPException(
            status_code=502,
            detail="Central wallet request failed"
        )

    if not response.text:
        return None

    return response.json()

async def get_verified_wallet_player(
    x_telegram_init_data: str = Header(default="")
):
    telegram_user = await verify_telegram_user(
        x_telegram_init_data
    )

    telegram_id = telegram_user["id"]

    players = await wallet_request(
        "GET",
        "wallet_players",
        params={
            "select": "id,telegram_id,telegram_name,is_blocked",
            "telegram_id": f"eq.{telegram_id}",
            "limit": "1"
        }
    )

    if not players:
        raise HTTPException(
            status_code=403,
            detail="Register with Buna Game Zone first"
        )

    player = players[0]

    if player.get("is_blocked"):
        raise HTTPException(
            status_code=403,
            detail="Your Buna Game Zone account is blocked"
        )

    accounts = await wallet_request(
        "GET",
        "wallet_accounts",
        params={
            "select": "id,main_balance,bonus_balance",
            "player_id": f"eq.{player['id']}",
            "limit": "1"
        }
    )

    if not accounts:
        raise HTTPException(
            status_code=404,
            detail="Wallet account not found"
        )

    return {
        "telegram_id": telegram_id,
        "player": player,
        "account": accounts[0]
    }


# REQUEST MODELS

class PlayerRequest(BaseModel):
    player_code: str = Field(min_length=16, max_length=100)
    display_name: str = Field(default="Player", max_length=40)



class TicketRequest(BaseModel):
    numbers: List[int] = Field(min_length=1, max_length=10)
    bet_amount: int = Field(ge=2)
    request_id: str = Field(min_length=16, max_length=100)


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
async def register_player(
    data: PlayerRequest,
    wallet: dict = Depends(get_verified_wallet_player)
):
    telegram_id = wallet["telegram_id"]
    wallet_player_id = wallet["player"]["id"]

    # First, find an existing player linked to this Telegram account
    existing = await supabase_request(
        "GET",
        "players",
        params={
            "select": "*",
            "telegram_id": f"eq.{telegram_id}",
            "limit": "1"
        }
    )

    if existing:
        player = existing[0]

    else:
        # Check whether the old browser player code already exists
        old_player = await supabase_request(
            "GET",
            "players",
            params={
                "select": "*",
                "player_code": f"eq.{data.player_code}",
                "limit": "1"
            }
        )

        if old_player:
            player = old_player[0]

            # Never attach another Telegram account's player
            if player.get("telegram_id") not in (None, telegram_id):
                raise HTTPException(
                    status_code=409,
                    detail="This player code belongs to another account"
                )

            updated = await supabase_request(
                "PATCH",
                "players",
                params={
                    "id": f"eq.{player['id']}"
                },
                headers={"Prefer": "return=representation"},
                json={
                    "telegram_id": telegram_id,
                    "wallet_player_id": wallet_player_id,
                    "display_name": wallet["player"].get(
                        "telegram_name"
                    ) or "Player"
                }
            )

            player = updated[0] if updated else player

        else:
            created = await supabase_request(
                "POST",
                "players",
                headers={"Prefer": "return=representation"},
                json={
                    "player_code": data.player_code,
                    "display_name": wallet["player"].get(
                        "telegram_name"
                    ) or "Player",
                    "telegram_id": telegram_id,
                    "wallet_player_id": wallet_player_id
                }
            )

            player = created[0] if created else None

    return {
        "success": True,
        "player": player
    }




# GET PLAYER BALANCE

@app.get("/api/player/balance")
async def player_balance(
    wallet: dict = Depends(get_verified_wallet_player)
):
    account = wallet["account"]
    player = wallet["player"]

    return {
        "success": True,
        "balance": account["main_balance"],
        "display_name": player.get("telegram_name") or "Player"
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
async def place_ticket(
    data: TicketRequest,
    wallet: dict = Depends(get_verified_wallet_player)
):
    telegram_id = wallet["telegram_id"]
    wallet_player_id = wallet["player"]["id"]
    player_name = wallet["player"].get("telegram_name") or "Player"

    # Find the existing KENO player linked to this Telegram account
    players = await supabase_request(
        "GET",
        "players",
        params={
            "select": "id,player_code,telegram_id,wallet_player_id",
            "telegram_id": f"eq.{telegram_id}",
            "limit": "1"
        }
    )

    if not players:
        raise HTTPException(
            status_code=404,
            detail="KENO player registration not found"
        )

    player = players[0]

    if str(player["wallet_player_id"]) != str(wallet_player_id):
        raise HTTPException(
            status_code=403,
            detail="Wallet identity mismatch"
        )

    wallet_reference = f"keno_bet:{telegram_id}:{data.request_id}"
    refund_reference = f"keno_refund:{telegram_id}:{data.request_id}"

    # Check whether this request already created a ticket
    existing = await supabase_request(
        "GET",
        "tickets",
        params={
            "select": "id,ticket_number,bet_amount,numbers,wallet_reference",
            "wallet_reference": f"eq.{wallet_reference}",
            "limit": "1"
        }
    )

    if existing:
        return {
            "success": True,
            "duplicate": True,
            "ticket_id": existing[0]["id"],
            "ticket_number": existing[0]["ticket_number"],
            "bet_amount": existing[0]["bet_amount"],
            "numbers": existing[0]["numbers"]
        }

    # Deduct from central Main Balance
    await wallet_request(
        "POST",
        "rpc/keno_debit_main_balance",
        json={
            "p_player_id": wallet_player_id,
            "p_amount": data.bet_amount,
            "p_reference": wallet_reference,
            "p_description": "Buna KENO bet"
        }
    )

    # Create the KENO ticket
    try:
        result = await supabase_request(
            "POST",
            "rpc/place_wallet_ticket",
            json={
                "p_player_code": player["player_code"],
                "p_display_name": player_name,
                "p_telegram_id": telegram_id,
                "p_wallet_player_id": wallet_player_id,
                "p_numbers": data.numbers,
                "p_bet_amount": data.bet_amount,
                "p_wallet_reference": wallet_reference
            }
        )

    except Exception as error:
        # Check whether the ticket was actually created
        # before considering a refund.
        try:
            existing = await supabase_request(
                "GET",
                "tickets",
                params={
                    "select": "id,wallet_reference",
                    "wallet_reference": f"eq.{wallet_reference}",
                    "limit": "1"
                }
            )
        except Exception:
            raise HTTPException(
                status_code=503,
                detail="Bet status is uncertain. Please contact support before retrying."
            )

        if not existing:
            await wallet_request(
                "POST",
                "rpc/keno_refund_main_balance",
                json={
                    "p_player_id": wallet_player_id,
                    "p_amount": data.bet_amount,
                    "p_original_reference": wallet_reference,
                    "p_refund_reference": refund_reference
                }
            )

        raise HTTPException(
            status_code=400,
            detail="Unable to create ticket. Check your ticket history."
        )

    # Read the updated central balance
    accounts = await wallet_request(
        "GET",
        "wallet_accounts",
        params={
            "select": "main_balance",
            "player_id": f"eq.{wallet_player_id}",
            "limit": "1"
        }
    )

    return {
        "success": True,
        "ticket": result,
        "ticket_number": result.get("ticket_number") if isinstance(result, dict) else None,
        "bet_amount": data.bet_amount,
        "balance": accounts[0]["main_balance"] if accounts else None
    }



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

