import os
import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session
from .. import schemas
from ..agent.graph import run
from ..agent.guardrails import rate_limit
from ..database import get_db

router = APIRouter(prefix="/api", tags=["geocode & chat"])
GEO = "https://geocode.maps.co"


async def geocode(path: str, params: dict):
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.get(f"{GEO}/{path}", params={**params, "namedetails": 1, "api_key": os.getenv("GEOCODE_API_KEY")})
            r.raise_for_status()
            return r.json()
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, "Geocoding service unavailable")


@router.get("/geocode/search")
async def forward(q: str = Query(min_length=3, max_length=200)):
    results = await geocode("search", {"q": q})
    return [{"address": x["display_name"], "name": (x.get("namedetails") or {}).get("name", x["display_name"].split(",")[0]), "lat": float(x["lat"]), "lng": float(x["lon"])} for x in results[:5]]


@router.get("/geocode/reverse")
async def reverse(lat: float = Query(ge=-90, le=90), lng: float = Query(ge=-180, le=180)):
    data = await geocode("reverse", {"lat": lat, "lon": lng})
    return {"address": (data.get("namedetails") or {}).get("name") or data.get("display_name", ""), "lat": lat, "lng": lng}


@router.post("/chat")
async def chat(body: schemas.Chat, request: Request, db: Session = Depends(get_db)):
    async def locate(address: str):
        found = await geocode("search", {"q": f"{address}, Bengaluru"})
        return (float(found[0]["lat"]), float(found[0]["lon"])) if found else None

    forwarded = request.headers.get("x-forwarded-for", "")
    rate_limit(forwarded.split(",")[0] or (request.client.host if request.client else "unknown"))
    return await run(db, body, locate)
