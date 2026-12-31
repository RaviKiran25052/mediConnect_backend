import os
import re
import cloudinary.uploader
import httpx
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.security import HTTPAuthorizationCredentials
import jwt
from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator
from sqlalchemy import Integer, cast, func, select
from sqlalchemy.orm import Session
from .. import auth, models, schemas
from ..database import get_db
from ..seed import DEFAULT_TIMES, add_slots
from ..utils import now_ist

router = APIRouter(prefix="/api/hospital-admin", tags=["hospital admin"])


class Details(BaseModel):
    name: str = Field(min_length=3, max_length=150)
    area: str = Field(min_length=2, max_length=80)
    address: str = Field(min_length=5, max_length=255)
    phone: str = Field(min_length=8, max_length=20)
    about: str = Field("", max_length=2000)
    features: list[str] = Field(default_factory=list, max_length=30)
    emergency: bool = False

    @model_validator(mode="after")
    def emergency_from_features(self):
        self.emergency = "24x7 Emergency" in self.features
        return self


class Register(Details):
    email: EmailStr
    password: str = Field(min_length=8, max_length=72)


class DoctorIn(BaseModel):
    name: str = Field(min_length=3, max_length=100)
    specialty: str = Field(min_length=2, max_length=80)
    experience_years: int = Field(ge=0, le=70)
    fee: int = Field(ge=0, le=100000)


class Schedule(BaseModel):
    times: list[str] = Field(max_length=48)

    @field_validator("times")
    @classmethod
    def check(cls, value):
        if not all(re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t) for t in value):
            raise ValueError("Use HH:MM times")
        return sorted(set(value))


def locate(address: str, area: str) -> tuple[float, float]:
    for query in (f"{address}, {area}, Bengaluru", f"{area}, Bengaluru"):
        try:
            r = httpx.get("https://geocode.maps.co/search", timeout=10,
                          params={"q": query, "api_key": os.getenv("GEOCODE_API_KEY")})
            r.raise_for_status()
            if found := r.json():
                return float(found[0]["lat"]), float(found[0]["lon"])
        except (httpx.HTTPError, ValueError):
            raise HTTPException(502, "Geocoding service unavailable, try again")
    raise HTTPException(422, "Could not find that address or area")


def token(admin) -> dict:
    # "h:" keeps hospital tokens from being accepted as patient tokens
    return {"access_token": auth.create_token(f"h:{admin.id}")}


def current_admin(cred: HTTPAuthorizationCredentials = Depends(auth.bearer), db: Session = Depends(get_db)):
    try:
        kind, value = jwt.decode(cred.credentials, auth.SECRET, algorithms=["HS256"])["sub"].split(":")
        admin = db.get(models.HospitalAdmin, int(value)) if kind == "h" else None
    except (jwt.PyJWTError, KeyError, ValueError):
        admin = None
    if not admin:
        raise HTTPException(401, "Please log in again")
    return admin


def own_doctor(doctor_id: int, admin=Depends(current_admin), db: Session = Depends(get_db)):
    doctor = db.get(models.Doctor, doctor_id)
    if not doctor or doctor.hospital_id != admin.hospital_id:
        raise HTTPException(404, "Doctor not found")
    return doctor


def upload(file: UploadFile, folder: str) -> dict:
    if file.content_type not in ("image/jpeg", "image/png", "image/webp") or (file.size or 0) > 5 * 1024 * 1024:
        raise HTTPException(422, "Use a JPG, PNG or WebP image up to 5 MB")
    try:
        return cloudinary.uploader.upload(file.file, folder=f"mediconnect/{folder}", resource_type="image")
    except Exception as error:
        print("Cloudinary upload failed:", error)
        raise HTTPException(502, "Image upload failed. Check CLOUDINARY_URL")


@router.post("/register", status_code=201)
def register(body: Register, db: Session = Depends(get_db)):
    email = body.email.lower()
    if db.scalar(select(models.HospitalAdmin).where(models.HospitalAdmin.email == email)):
        raise HTTPException(409, "Email already registered")
    if db.scalar(select(models.Hospital).where(func.lower(models.Hospital.name) == body.name.lower())):
        raise HTTPException(409, "A hospital with this name already exists")
    lat, lng = locate(body.address, body.area)
    hospital = models.Hospital(**body.model_dump(exclude={"email", "password"}), latitude=lat, longitude=lng)
    db.add(hospital)
    db.flush()
    admin = models.HospitalAdmin(email=email, password_hash=auth.hash_password(body.password), hospital_id=hospital.id)
    db.add(admin)
    db.commit()
    return token(admin)


@router.post("/login")
def login(body: schemas.Login, db: Session = Depends(get_db)):
    admin = db.scalar(select(models.HospitalAdmin).where(models.HospitalAdmin.email == body.email.lower()))
    if not admin or not auth.verify_password(body.password, admin.password_hash):
        raise HTTPException(401, "Wrong email or password")
    return token(admin)


@router.get("/me")
def me(admin=Depends(current_admin), db: Session = Depends(get_db)):
    h = db.get(models.Hospital, admin.hospital_id)
    schedules = {s.doctor_id: s.times for s in db.scalars(select(models.DoctorSchedule))}
    return {**schemas.HospitalOut.model_validate(h).model_dump(), "doctors": [
        {"id": d.id, "name": d.name, "specialty": d.specialty, "experience_years": d.experience_years,
         "fee": d.fee, "photo_url": d.photo_url, "times": schedules.get(d.id, DEFAULT_TIMES)} for d in h.doctors]}


@router.put("/me")
def edit(body: Details, admin=Depends(current_admin), db: Session = Depends(get_db)):
    h = db.get(models.Hospital, admin.hospital_id)
    if (body.address, body.area) != (h.address, h.area):
        h.latitude, h.longitude = locate(body.address, body.area)
    for key, value in body.model_dump().items():
        setattr(h, key, value)
    db.commit()
    return {"ok": True}


@router.post("/me/photos")
def add_photos(files: list[UploadFile] = File(...), admin=Depends(current_admin), db: Session = Depends(get_db)):
    h = db.get(models.Hospital, admin.hospital_id)
    if len(h.photos) + len(files) > 8:
        raise HTTPException(422, "A hospital can have up to 8 photos")
    for file in files:
        result = upload(file, "hospitals")
        h.photos.append(models.HospitalPhoto(url=result["secure_url"], public_id=result["public_id"]))
        db.commit()
    return {"ok": True}


@router.delete("/me/photos/{photo_id}")
def delete_photo(photo_id: int, admin=Depends(current_admin), db: Session = Depends(get_db)):
    photo = db.get(models.HospitalPhoto, photo_id)
    if not photo or photo.hospital_id != admin.hospital_id:
        raise HTTPException(404, "Photo not found")
    try:
        cloudinary.uploader.destroy(photo.public_id)
    except Exception as error:
        print("Cloudinary delete failed:", error)
    db.delete(photo)
    db.commit()
    return {"ok": True}


@router.post("/doctors", status_code=201)
def add_doctor(body: DoctorIn, admin=Depends(current_admin), db: Session = Depends(get_db)):
    db.add(models.Doctor(**body.model_dump(), hospital_id=admin.hospital_id))
    db.commit()
    add_slots(db)
    return {"ok": True}


@router.put("/doctors/{doctor_id}")
def edit_doctor(body: DoctorIn, doctor=Depends(own_doctor), db: Session = Depends(get_db)):
    for key, value in body.model_dump().items():
        setattr(doctor, key, value)
    db.commit()
    return {"ok": True}


@router.post("/doctors/{doctor_id}/photo")
def doctor_photo(file: UploadFile = File(...), doctor=Depends(own_doctor), db: Session = Depends(get_db)):
    doctor.photo_url = upload(file, "doctors")["secure_url"]
    db.commit()
    return {"ok": True}


@router.put("/doctors/{doctor_id}/schedule")
def set_schedule(body: Schedule, doctor=Depends(own_doctor), db: Session = Depends(get_db)):
    db.merge(models.DoctorSchedule(doctor_id=doctor.id, times=body.times))
    used = dict(db.execute(select(models.Appointment.slot_id, func.sum(
        cast(models.Appointment.status == "booked", Integer))).group_by(models.Appointment.slot_id)).all())
    for slot in db.scalars(select(models.Slot).where(
            models.Slot.doctor_id == doctor.id, models.Slot.start_time > now_ist())):
        keep = f"{slot.start_time:%H:%M}" in body.times
        if used.get(slot.id):
            continue  # patients keep their booked times
        if keep:
            slot.is_booked = False
        elif slot.id in used:
            slot.is_booked = True  # has history, so block it instead of deleting
        else:
            db.delete(slot)
    db.commit()
    add_slots(db)
    return {"ok": True}
