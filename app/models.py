from datetime import datetime
from sqlalchemy import JSON, ForeignKey, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship
from .database import Base


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    phone: Mapped[str] = mapped_column(String(20))
    password_hash: Mapped[str] = mapped_column(String(100))


class Hospital(Base):
    __tablename__ = "hospitals"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(150))
    area: Mapped[str] = mapped_column(String(80))
    address: Mapped[str] = mapped_column(String(255))
    phone: Mapped[str] = mapped_column(String(20))
    latitude: Mapped[float]
    longitude: Mapped[float]
    emergency: Mapped[bool] = mapped_column(default=False)
    features: Mapped[list | None] = mapped_column(JSON)
    about: Mapped[str | None] = mapped_column(String(2000))
    doctors: Mapped[list["Doctor"]] = relationship(back_populates="hospital")
    photos: Mapped[list["HospitalPhoto"]] = relationship(cascade="all, delete-orphan")


class Doctor(Base):
    __tablename__ = "doctors"
    id: Mapped[int] = mapped_column(primary_key=True)
    hospital_id: Mapped[int] = mapped_column(ForeignKey("hospitals.id"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    specialty: Mapped[str] = mapped_column(String(80), index=True)
    experience_years: Mapped[int]
    fee: Mapped[int]
    photo_url: Mapped[str | None] = mapped_column(String(500))
    hospital: Mapped[Hospital] = relationship(back_populates="doctors")


class Slot(Base):
    __tablename__ = "slots"
    __table_args__ = (UniqueConstraint("doctor_id", "start_time"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    doctor_id: Mapped[int] = mapped_column(ForeignKey("doctors.id"), index=True)
    start_time: Mapped[datetime]  # IST
    is_booked: Mapped[bool] = mapped_column(default=False)
    doctor: Mapped[Doctor] = relationship()


class Appointment(Base):
    __tablename__ = "appointments"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    slot_id: Mapped[int] = mapped_column(ForeignKey("slots.id"))
    reason: Mapped[str] = mapped_column(String(500), default="")
    status: Mapped[str] = mapped_column(String(20), default="booked")
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    slot: Mapped[Slot] = relationship()
    cancellation: Mapped["Cancellation | None"] = relationship()


class Cancellation(Base):
    __tablename__ = "cancellations"
    appointment_id: Mapped[int] = mapped_column(ForeignKey("appointments.id"), primary_key=True)
    reason: Mapped[str] = mapped_column(String(500))


class HospitalPhoto(Base):
    __tablename__ = "hospital_photos"
    id: Mapped[int] = mapped_column(primary_key=True)
    hospital_id: Mapped[int] = mapped_column(ForeignKey("hospitals.id"), index=True)
    url: Mapped[str] = mapped_column(String(500))
    public_id: Mapped[str] = mapped_column(String(255))


class HospitalAdmin(Base):
    __tablename__ = "hospital_admins"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(100))
    hospital_id: Mapped[int] = mapped_column(ForeignKey("hospitals.id"), unique=True)


class DoctorSchedule(Base):
    """Times ("HH:MM", IST) that repeat every day."""
    __tablename__ = "doctor_schedules"
    doctor_id: Mapped[int] = mapped_column(ForeignKey("doctors.id"), primary_key=True)
    times: Mapped[list] = mapped_column(JSON)
