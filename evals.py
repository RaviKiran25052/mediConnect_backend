"""Agent evaluation: python evals.py  (needs LLM_API_KEY and your database)"""
import asyncio
from app import schemas
from app.agent.graph import run
from app.database import SessionLocal

CASES = [("Find a skin doctor tomorrow", "find_doctors"), ("Hospitals near ITPL", "find_hospitals"),
         ("Which hospital has a cath lab?", "search_knowledge"), ("I want to cancel my appointment", "open_my_appointments")]


async def main():
    passed = 0
    with SessionLocal() as db:
        for message, expected in CASES:
            result = await run(db, schemas.Chat(message=message), None)
            ok = expected in result.get("trace", [])
            passed += ok
            print("PASS" if ok else "FAIL", message, result.get("trace", result.get("source")))
    print(f"{passed}/{len(CASES)} correct tool choices")


asyncio.run(main())
