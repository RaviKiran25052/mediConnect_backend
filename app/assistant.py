"""Chat logic. The LLM (or rules) only reads the message; every fact comes from the database."""
import json
import logging
import os
import re
from datetime import date, datetime, timedelta
from difflib import SequenceMatcher
import httpx
from sqlalchemy import select
from .models import Doctor, Hospital, Slot
from .utils import haversine, now_ist

log = logging.getLogger("uvicorn.error")
EMERGENCY = re.compile(
    r"chest (pain|tightness)|can'?t breathe|(difficulty|trouble) breathing|breathless|stroke|unconscious|"
    r"seizure|severe bleeding|face droop|slurred speech|suicid|kill myself|poison|overdose", re.I)
SPECIALTIES = {
    "Cardiology": "cardio|heart|palpitation|blood pressure", "Dermatology": "dermat|skin|rash|acne|hair fall|itching",
    "Orthopedics": "ortho|bone|joint|knee|back pain|fracture|shoulder", "Neurology": "neuro|headache|migraine|numbness|dizz",
    "ENT": r"ent\b|ear\b|nose|throat|sinus", "Pediatrics": "p(a)?ediatric|child|baby|infant",
    "Gynecology": "gyn|period|pregnan|menstrua",
    "General Medicine": r"general|physician|fever|cold\b|cough|stomach|vomit|fatigue|check ?up|sick|unwell",
}
AREAS = {"yeshwanthpur": (13.028, 77.5409), "yeswanthpur": (13.028, 77.5409), "itpl": (12.9857, 77.7367),
         "whitefield": (12.97, 77.75), "malleshwaram": (13.0035, 77.571)}
INTENTS = [("appointments", r"my (appointment|booking)|cancel|reschedule"), ("contact", r"contact|phone|number|call\b"),
           ("book", r"\bbook|reserve|schedule"), ("slots", r"slot|availab|free time|timing"),
           ("hospitals", r"hospital|clinic"), ("doctors", r"doctor|specialist"),
           ("greet", r"^\W*(hi+|hello|hey|good (morning|afternoon|evening))\b"), ("thanks", r"\bthank")]
MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
WEEKDAYS = "monday tuesday wednesday thursday friday saturday sunday".split()


def parse_date(text: str, today: date) -> str | None:
    if m := re.search(r"\d{4}-\d{2}-\d{2}", text):
        return m[0]
    if "day after tomorrow" in text:
        return str(today + timedelta(2))
    for word, offset in (("tomorrow", 1), ("today", 0)):
        if word in text:
            return str(today + timedelta(offset))
    for i, name in enumerate(WEEKDAYS):
        if name in text:
            return str(today + timedelta((i - today.weekday()) % 7))
    month = rf"({'|'.join(MONTHS)})[a-z]*"
    day = month_no = None
    if m := re.search(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?{month}", text):
        day, month_no = int(m[1]), MONTHS.index(m[2]) + 1
    elif m := re.search(rf"\b{month}\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?\b", text):
        day, month_no = int(m[2]), MONTHS.index(m[1]) + 1
    elif m := re.search(r"\b(\d{1,2})/(\d{1,2})\b", text):
        day, month_no = int(m[1]), int(m[2])
    if day:
        try:
            found = date(today.year, month_no, day)
            return str(found if found >= today else found.replace(year=today.year + 1))
        except ValueError:
            return None
    return None


def parse_time(text: str) -> str | None:
    m = (re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*([ap])\.?m\b", text)
         or re.search(r"\b(\d{1,2}):(\d{2})()", text) or re.search(r"\bat (\d{1,2})()()\b(?!\s*[a-z]{3,}|/)", text))
    if not m:
        return None
    hour, minute, half = int(m[1]), int(m[2] or 0), m[3]
    if half:
        hour = hour % 12 + (12 if half == "p" else 0)
    elif hour < 8:
        hour += 12
    return f"{hour:02d}:{minute:02d}" if hour < 24 and minute < 60 else None


NOT_NAMES = set(("a an the any my me us i appointment appointments slot slots doctor doctors dr on at in for of with to next "
                 "available availability today tomorrow day after this coming please book one some new hospital clinic "
                 "specialist consultation morning evening afternoon son daughter mother father wife husband child hair "
                 "loss pain problem issue ache near list show is are and or " + " ".join(WEEKDAYS + MONTHS) +
                 " january february march april june july august september october november december").split())


def typed_name(text: str) -> str:
    """A name typed without 'Dr', as in 'book ravi'."""
    pattern = r"\b(?:dr\.?|doctor|book|with|see|meet|consult|slots? of|slots? for|appointment for)\s+(?=([a-z]+(?:\s+[a-z]+)?))"
    for found in re.findall(pattern, text):
        if any(re.search(rf"\b({p})", found) for p in SPECIALTIES.values()):
            continue
        words = [w for w in found.split() if w not in NOT_NAMES]
        if words:
            return " ".join(words)
    return ""


def match_names(text: str, items: list, skip: str = ""):
    """Returns (matches, exact). Tolerates spelling mistakes in longer name parts."""
    words = re.findall(r"[a-z]+", text.lower())
    scored = []
    for item in items:
        parts = [p for p in re.findall(r"[a-z]+", item.name.lower()) if len(p) > 2 and p not in skip.split()]
        scores = [max((1.0 if w == p else SequenceMatcher(None, w, p).ratio() if len(w) > 3 and len(p) > 3 else 0
                       for w in words), default=0) for p in parts]
        hits = [s for s in scores if s >= 0.75]
        if hits:
            scored.append((sum(hits), item, min(hits) == 1.0))
    if not scored:
        return [], False
    best = max(s for s, _, _ in scored)
    top = [(item, exact) for s, item, exact in scored if s == best]
    return [i for i, _ in top], len(top) == 1 and top[0][1]


async def ask_llm(body) -> dict:
    now = now_ist()
    system = (f"You read messages for a hospital booking assistant. Today is {now:%A, %Y-%m-%d}. Return JSON with keys: "
              "intent (book, slots, doctors, hospitals, contact, appointments, greet, other or null), doctor, hospital "
              "(names exactly as typed), specialty (one of " + ", ".join(SPECIALTIES) + "), date (YYYY-MM-DD), "
              "time (HH:MM, 24h), address, reply (short friendly text, never a diagnosis or medicine advice). "
              "Use null for anything the latest message does not say.")
    messages = [{"role": "system", "content": system}, *[t.model_dump() for t in body.history],
                {"role": "user", "content": body.message}]
    async with httpx.AsyncClient(timeout=30) as client:
        r = await client.post(
            f"{os.getenv('LLM_BASE_URL', 'https://api.openai.com/v1').rstrip('/')}/chat/completions",
            headers={"Authorization": f"Bearer {os.getenv('LLM_API_KEY', '').strip()}"},
            json={"model": os.getenv("LLM_MODEL", "gpt-4o-mini"), "response_format": {"type": "json_object"},
                  "messages": messages})
        if r.is_error:
            log.error("LLM error %s: %s", r.status_code, r.text[:300])
        r.raise_for_status()
        return json.loads(r.json()["choices"][0]["message"]["content"])


def day_label(value: str) -> str:
    return f"{datetime.fromisoformat(value):%a, %d %b}"


def clock(value: str | datetime) -> str:
    t = value if isinstance(value, datetime) else datetime.strptime(value, "%H:%M")
    return f"{t:%I:%M %p}".lstrip("0")


def doctor_option(d, extra: str = "") -> dict:
    return option(f"{d.name} · {d.specialty} · {d.hospital.name}{extra}", f"doctor #{d.id}")


def option(label: str, send: str | None = None) -> dict:
    return {"label": label, "send": send or label}


async def respond(db, body, locate, use_llm: bool = True) -> dict:
    text = body.message.lower()
    ctx = body.context.model_dump()
    if EMERGENCY.search(text):
        return {"emergency": True, "reply": "This may be an emergency. Call 112 (or 108 for an ambulance) or go "
                "to the nearest emergency department now.", "options": [], "context": {}}

    llm, source = {}, "rules"
    if use_llm and os.getenv("LLM_API_KEY"):
        try:
            llm, source = await ask_llm(body), "llm"
        except (httpx.HTTPError, KeyError, ValueError, TypeError) as error:
            log.error("LLM unavailable, using rules: %r", error)

    today = now_ist().date()
    doctors = db.scalars(select(Doctor).order_by(Doctor.name)).all()
    hospitals = db.scalars(select(Hospital).order_by(Hospital.name)).all()
    intent = next((name for name, pattern in INTENTS if re.search(pattern, text)), None) or llm.get("intent")
    specialty = next((s for s, p in SPECIALTIES.items() if re.search(rf"\b({p})", text)), None)
    specialty = specialty or (llm.get("specialty") if llm.get("specialty") in SPECIALTIES else None)
    day = parse_date(text, today) or parse_date(str(llm.get("date") or ""), today)
    at = parse_time(text) or parse_time(str(llm.get("time") or ""))

    def out(reply, options=(), **extra):
        return {"reply": reply, "options": list(options), "context": ctx, "source": source, **extra}

    # Which doctor or hospital is meant
    picked = re.search(r"doctor #(\d+)", text)  # sent by the doctor buttons
    named = "" if picked else typed_name(text) or str(llm.get("doctor") or "")
    if picked:
        matches, exact = [d for d in doctors if d.id == int(picked[1])], True
    else:
        matches, exact = match_names(named or text, doctors)
        if not named and not exact:  # don't guess a name from ordinary words
            matches = []
    if re.search(r"\b(a|any) (slot|appointment)\b|\bdoctors\b", text) and not (matches or named or specialty):
        ctx.update(doctor_id=None, specialty=None, hospital_id=None, time=None)
    hosp_matches, _ = match_names(str(llm.get("hospital") or "") or text, hospitals,
                                  "hospital clinic multispeciality centre institute sample children women heart neuro whitefield")
    if intent in ("greet", "thanks") and not (matches or specialty or day):
        return out(llm.get("reply") or ("You're welcome. Take care!" if intent == "thanks" else
                   "Hello! I can book appointments, check slots, find hospitals and share contacts."))

    if day or specialty or matches or at:
        intent = intent if intent not in (None, "other", "greet") else ctx["intent"] or "slots"
    ctx["intent"] = intent if intent not in (None, "other") else ctx["intent"]
    intent = ctx["intent"] if (intent in (None, "other") and (day or at)) else intent
    if specialty:
        ctx.update(specialty=specialty, doctor_id=None, time=None)
    if day:
        ctx.update(date=day, time=None)
    if "next available" in text and not day:
        ctx.update(date=None, time=None)
    if at:
        ctx["time"] = at
    if hosp_matches:
        ctx["hospital_id"] = hosp_matches[0].id

    if intent == "appointments":
        return out("You can view, reschedule or cancel in My Appointments.", action="appointments")

    if intent == "contact":
        chosen = hosp_matches or [h for h in hospitals if h.id == ctx["hospital_id"]]
        if not chosen:
            return out("Which hospital's contact do you need?", [option(h.name, f"contact {h.name}") for h in hospitals])
        h = chosen[0]
        return out(f"{h.name}\nPhone: {h.phone}\nAddress: {h.address}" + ("\n24x7 emergency" if h.emergency else ""))

    if intent == "hospitals":
        area = next((a for a in AREAS if a in text), None)
        point = AREAS.get(area)
        address = llm.get("address")
        if not address and (m := re.search(r"\b(?:near|in|at|around)\s+(.+)", text)):
            address = m[1].strip(" ?.")
        if not point and address and address not in ("me", "my location", "here"):
            point = await locate(str(address))
            if not point:
                return out(f"I couldn't find '{address}'. Try a nearby area name.")
        elif not point and body.lat is not None and body.lng is not None:
            point = (body.lat, body.lng)
        elif not point and re.search(r"near|my location", text):
            return out("Please allow location access so I can find hospitals near you.", action="location")
        rows = [(haversine(*point, h.latitude, h.longitude) if point else None, h) for h in hospitals]
        rows = sorted((r for r in rows if not point or r[0] <= 10), key=lambda r: r[0] or 0)
        if specialty:
            rows = [r for r in rows if any(d.specialty == specialty for d in r[1].doctors)]
        if not rows:
            return out("No matching hospital within 10 km. Try another area.")
        lines = [f"• {h.name}, {h.area}" + (f" ({km:.1f} km)" if km is not None else "") for km, h in rows]
        return out("Hospitals:\n" + "\n".join(lines), [option(h.name, f"contact {h.name}") for _, h in rows])

    if intent not in ("book", "slots", "doctors"):
        return out(llm.get("reply") or "I can book appointments, check slots, find doctors or hospitals and share "
                   "contacts. For example: 'Book Dr. Ananya Rao tomorrow at 10 am'.")

    if matches:
        if len(matches) > 1 or not exact:
            ctx["doctor_id"] = None
            title = f"{len(matches)} doctors match. Choose one:" if len(matches) > 1 else "Did you mean this doctor?"
            return out(title, [doctor_option(d) for d in matches])
        ctx.update(doctor_id=matches[0].id, specialty=None)
    elif named.strip():
        ctx.update(doctor_id=None, specialty=None)
        return out(f"There is no doctor named '{named.title()}'. Please check the spelling or try another name.")

    free = {}
    for slot in db.scalars(select(Slot).where(Slot.is_booked.is_(False), Slot.start_time > now_ist())
                           .order_by(Slot.start_time)):
        free.setdefault(slot.doctor_id, []).append(slot)
    day, at = ctx["date"], ctx["time"]
    if day and day < str(today):
        ctx["date"] = None
        return out("That date has passed. Please give today or a later date.")

    doctor = next((d for d in doctors if d.id == ctx["doctor_id"]), None)
    if doctor:
        slots = free.get(doctor.id, [])
        if not slots:
            return out(f"{doctor.name} has no open slots right now.")
        dates = sorted({str(s.start_time.date()) for s in slots})
        if day and day not in dates:
            return out(f"{doctor.name} has no slots on {day_label(day)}. Available dates:",
                       [option(day_label(d), d) for d in dates])
        chosen = day or dates[0]
        ctx["date"] = chosen
        todays = [s for s in slots if str(s.start_time.date()) == chosen]
        times = [option(clock(s.start_time)) for s in todays]
        if at:
            slot = next((s for s in todays if f"{s.start_time:%H:%M}" == at), None)
            if slot:
                return out(f"{doctor.name} is free on {day_label(chosen)} at {clock(at)}. Fee ₹{doctor.fee}. Confirm?",
                           booking={"slot_id": slot.id})
            ctx["time"] = None
            return out(f"{clock(at)} is not available on {day_label(chosen)}. Open times:", times)
        head = f"{doctor.name} ({doctor.hospital.name})"
        head += f" on {day_label(chosen)}:" if day else f". Next available: {day_label(chosen)}, {clock(todays[0].start_time)}."
        return out(head, times + [option(day_label(d), d) for d in dates if d != chosen][:3])

    pool = [d for d in doctors if not ctx["specialty"] or d.specialty == ctx["specialty"]]
    if ctx["hospital_id"] and hosp_matches:
        pool = [d for d in pool if d.hospital_id == ctx["hospital_id"]]
    if not (ctx["specialty"] or day or hosp_matches or intent == "doctors"):
        return out("Which doctor or health problem is this for? You can also give a date.",
                   [option(s) for s in sorted({d.specialty for d in doctors})])
    rows = []
    for d in pool:
        slots = [s for s in free.get(d.id, []) if not day or str(s.start_time.date()) == day]
        if at:
            slots = [s for s in slots if f"{s.start_time:%H:%M}" == at]
        if slots:
            rows.append((slots[0].start_time, d))
    if not rows and at and day:
        others = sorted({f"{s.start_time:%H:%M}" for d in pool for s in free.get(d.id, []) if str(s.start_time.date()) == day})
        if others:
            ctx["time"] = None
            return out(f"No doctor is free at {clock(at)} on {day_label(day)}. Open times:", [option(clock(t)) for t in others])
    if not rows:
        later = sorted({str(s.start_time.date()) for d in pool for s in free.get(d.id, [])})
        ctx.update(date=None, time=None)
        return out("No doctor is free then. Available dates:", [option(day_label(d), d) for d in later])
    rows.sort(key=lambda r: r[0])
    title = f"{ctx['specialty'] or 'All'} doctors" + (f" free on {day_label(day)}" if day else " and their next slot")
    return out(title + ". Choose one:", [doctor_option(d, f" · {start:%d %b} {clock(start)}") for start, d in rows])
