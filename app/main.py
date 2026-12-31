import asyncio
import os
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import inspect, text
from .database import Base, SessionLocal, engine
from .routers import accounts, appointments, assist, catalog, hospital_admin
from .details import ABOUT
from .models import Hospital
from .seed import add_slots, seed


def migrate():
    """create_all does not add columns to existing tables."""
    with engine.begin() as con:
        for table, column, kind in (("hospitals", "features", "JSON"), ("hospitals", "about", "VARCHAR(2000)"), ("doctors", "photo_url", "VARCHAR(500)")):
            if column not in {c["name"] for c in inspect(con).get_columns(table)}:
                con.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {kind}"))


async def top_up_slots():
    def run():
        with SessionLocal() as db:
            add_slots(db)

    while True:
        await asyncio.sleep(6 * 3600)
        try:
            await asyncio.to_thread(run)
        except Exception as error:  # keep the loop alive
            print("Slot top-up failed:", error)


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(engine)
    migrate()
    with SessionLocal() as db:
        seed(db)
        for h in db.query(Hospital).all():
            if h.features is None:
                h.features = ABOUT.get(h.name, [])
        db.commit()
    task = asyncio.create_task(top_up_slots())
    yield
    task.cancel()


app = FastAPI(title="MediConnect API", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=os.getenv("CORS_ORIGINS", "http://localhost:5173,http://localhost:5174").split(","),
                   allow_methods=["*"], allow_headers=["*"])
for r in (accounts, catalog, appointments, assist, hospital_admin):
    app.include_router(r.router)
