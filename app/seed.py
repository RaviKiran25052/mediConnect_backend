"""Fictional sample data with approximate coordinates."""
from datetime import datetime, time, timedelta
from sqlalchemy import select
from sqlalchemy.orm import Session
from .models import Doctor, DoctorSchedule, Hospital, Slot
from .utils import now_ist

# name, area, address, latitude, longitude, emergency, [(doctor, specialty, years, fee)]
DATA = [
    ("CityCare Hospital", "Yeshwanthpur", "Tumkur Road, Yeshwanthpur, Bengaluru 560022", 13.0285, 77.5400, True, [
        ("Dr. Ananya Rao", "Cardiology", 14, 800), ("Dr. Kiran Shetty", "General Medicine", 9, 500),
        ("Dr. Farhan Ali", "Orthopedics", 11, 700)]),
    ("Lotus Multispeciality", "Yeshwanthpur", "Mathikere Main Road, Bengaluru 560054", 13.0310, 77.5590, False, [
        ("Dr. Meera Iyer", "Dermatology", 8, 600), ("Dr. Suresh Gowda", "Pediatrics", 16, 650),
        ("Dr. Nisha Menon", "Gynecology", 12, 750)]),
    ("TechPark Hospital", "ITPL", "ITPL Main Road, Whitefield, Bengaluru 560066", 12.9865, 77.7360, True, [
        ("Dr. Rahul Verma", "Neurology", 13, 900), ("Dr. Priya Nair", "General Medicine", 7, 500),
        ("Dr. Arjun Reddy", "Cardiology", 18, 1000)]),
    ("GreenLeaf Clinic", "ITPL", "Hoodi Circle, Bengaluru 560048", 12.9920, 77.7160, False, [
        ("Dr. Arjun Kulkarni", "ENT", 10, 600), ("Dr. Vikram Das", "Orthopedics", 6, 550),
        ("Dr. Latha Prasad", "Dermatology", 15, 700)]),
]


MORE = [
    ("Metro Heart Institute", "Malleshwaram", "Sampige Road, Malleshwaram, Bengaluru 560003", 13.0035, 77.5710, True, [
        ("Dr. Deepak Hegde", "Cardiology", 20, 1100), ("Dr. Shalini Bhat", "General Medicine", 10, 550)]),
    ("Sunrise Children and Women Clinic", "Yeshwanthpur", "MEI Layout, Bengaluru 560073", 13.0420, 77.5150, False, [
        ("Dr. Pooja Jain", "Pediatrics", 9, 600), ("Dr. Rekha Murthy", "Gynecology", 17, 800)]),
    ("Whitefield Neuro Centre", "ITPL", "Whitefield Main Road, Bengaluru 560066", 12.9700, 77.7500, True, [
        ("Dr. Sanjay Kumar", "Neurology", 15, 950), ("Dr. Divya Ramesh", "ENT", 8, 600),
        ("Dr. Imran Khan", "Orthopedics", 12, 750)]),
]


def seed(db: Session):
    """Adds any hospital or doctor that is missing, so it is safe on an existing database."""
    if db.scalar(select(Hospital.id).limit(1)):  # never overwrite dashboard edits
        return add_slots(db)
    hospitals = {h.name.removeprefix("Sample "): h for h in db.scalars(select(Hospital))}
    for number, (name, area, address, lat, lon, emergency, doctors) in enumerate(DATA + MORE, 1):
        name = name.removeprefix("Sample ")
        hospital = hospitals.get(name)
        if not hospital:
            hospital = Hospital(name=name, area=area, address=address, latitude=lat, longitude=lon,
                                emergency=emergency, phone=f"080-0000-00{number:02d}")
            db.add(hospital)
        known = {d.name for d in hospital.doctors}
        hospital.doctors.extend(Doctor(name=n, specialty=sp, experience_years=y, fee=fee)
                                for n, sp, y, fee in doctors if n not in known)
    db.commit()
    add_slots(db)


DEFAULT_TIMES = ["10:00", "11:00", "12:00", "16:00", "17:00", "18:00"]


def add_slots(db: Session, days: int = 7):
    today = now_ist().date()
    existing = set(db.execute(select(Slot.doctor_id, Slot.start_time)).all())
    schedules = {s.doctor_id: s.times for s in db.scalars(select(DoctorSchedule))}
    for doctor_id in db.scalars(select(Doctor.id)).all():
        for d in range(days):
            for value in schedules.get(doctor_id, DEFAULT_TIMES):
                start = datetime.combine(today + timedelta(days=d), time.fromisoformat(value))
                if (doctor_id, start) not in existing:
                    db.add(Slot(doctor_id=doctor_id, start_time=start))
    db.commit()
