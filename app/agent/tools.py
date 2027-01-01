"""Tools the agent may call. They only read; booking stays behind the Confirm button."""
import httpx
import os
from langchain_core.tools import tool
from sqlalchemy import select
from ..assistant import AREAS, clock, day_label, doctor_option, match_names, option
from ..models import Doctor, Hospital, Slot
from ..utils import haversine, now_ist
from .rag import retrieve


def build_tools(db, ui: dict, lat: float | None, lng: float | None):
    def free_slots(doctor_id: int, date: str = ""):
        rows = db.scalars(select(Slot).where(Slot.doctor_id == doctor_id, Slot.is_booked.is_(False),
                                             Slot.start_time > now_ist()).order_by(Slot.start_time))
        return [s for s in rows if not date or str(s.start_time.date()) == date]

    @tool
    async def find_doctors(specialty: str = "", name: str = "", date: str = "", time: str = "") -> str:
        """Find doctors by specialty and/or name (spelling may be wrong), optionally free on date YYYY-MM-DD and time HH:MM."""
        doctors = db.scalars(select(Doctor).order_by(Doctor.name)).all()
        if name:
            doctors, _ = match_names(name, doctors)
            if not doctors:
                return f"No doctor named {name}. Do not list other doctors."
        found = []
        for d in doctors:
            if specialty and d.specialty.lower() != specialty.lower():
                continue
            slots = [s for s in free_slots(d.id, date) if not time or f"{s.start_time:%H:%M}" == time]
            if slots:
                found.append((slots[0].start_time, d))
        found.sort(key=lambda row: row[0])
        ui["options"] = [doctor_option(d) for _, d in found[:8]]
        ui["context"].update(specialty=specialty or None, date=date or None, time=time or None)
        return "\n".join(f"id={d.id} {d.name}, {d.specialty}, {d.hospital.name}, ₹{d.fee}, next {s:%Y-%m-%d %H:%M}"
                         for s, d in found[:8]) or "No doctor is free for that. Suggest another date or time."

    @tool
    async def get_slots(doctor_id: int, date: str = "") -> str:
        """Open slots of one doctor. date is YYYY-MM-DD; empty means the next available date."""
        slots = free_slots(doctor_id)
        if not slots:
            return "This doctor has no open slots."
        dates = sorted({str(s.start_time.date()) for s in slots})
        day = date or dates[0]
        times = [clock(s.start_time) for s in slots if str(s.start_time.date()) == day]
        ui["context"].update(doctor_id=doctor_id, date=day if times else None, time=None)
        ui["options"] = [option(t) for t in times] or [option(day_label(d), d) for d in dates]
        return f"{day}: {', '.join(times)}" if times else f"No slots on {day}. Available dates: {', '.join(dates)}"

    @tool
    async def prepare_booking(doctor_id: int, date: str, time: str) -> str:
        """Show a Confirm button for a slot (date YYYY-MM-DD, time HH:MM 24h). This does not book anything."""
        slot = next((s for s in free_slots(doctor_id, date) if f"{s.start_time:%H:%M}" == time), None)
        if not slot:
            return "That slot is not available. Call get_slots and offer other times."
        ui.update(booking={"slot_id": slot.id}, options=[])
        ui["context"].update(doctor_id=doctor_id, date=date, time=time)
        return f"Ready: {slot.doctor.name}, {date} {time}. Ask the user to tap Confirm booking."

    @tool
    async def find_hospitals(place: str = "", specialty: str = "") -> str:
        """Hospitals with address and phone. place is an area or address, or 'me' for the user's location."""
        point = AREAS.get(place.strip().lower())
        if place.lower() in ("me", "near me", "my location"):
            if lat is None:
                ui["action"] = "location"
                return "Location is needed. Ask the user to allow location access."
            point = (lat, lng)
        elif place and not point:
            async with httpx.AsyncClient(timeout=10) as client:
                r = await client.get("https://geocode.maps.co/search", params={
                    "q": f"{place}, Bengaluru", "api_key": os.getenv("GEOCODE_API_KEY")})
                r.raise_for_status()
                if not r.json():
                    return f"Could not find {place}."
                point = (float(r.json()[0]["lat"]), float(r.json()[0]["lon"]))
        rows = [(haversine(*point, h.latitude, h.longitude) if point else 0, h) for h in db.scalars(select(Hospital))]
        rows = sorted((r for r in rows if r[0] <= 10 and (
            not specialty or any(d.specialty.lower() == specialty.lower() for d in r[1].doctors))), key=lambda r: r[0])
        return "\n".join(f"{h.name}, {h.address}, phone {h.phone}" + (f", {km:.1f} km" if point else "")
                         for km, h in rows[:6]) or "No hospital found within 10 km."

    @tool
    async def search_knowledge(query: str) -> str:
        """Search hospital facilities, descriptions, contacts and doctor profiles."""
        return "\n".join(await retrieve(db, query))

    @tool
    async def open_my_appointments() -> str:
        """Use when the user wants to view, cancel or reschedule their appointments."""
        ui["action"] = "appointments"
        return "Tell the user to use My Appointments."

    return [find_doctors, get_slots, prepare_booking, find_hospitals, search_knowledge, open_my_appointments]
