from fastapi import APIRouter, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.auth import Admin, Db
from app.models import StudyGroup, Subject, User
from app.schemas import NameWrite, UserAssignment


router = APIRouter(prefix="/api/admin", tags=["Әкімшілік"])


def commit_change(session: Db, message: str):
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise HTTPException(409, message) from None


@router.get("/subjects")
def subjects(session: Db, _user: Admin):
    return [{"id": item.id, "name": item.name} for item in session.scalars(select(Subject).order_by(Subject.name))]


@router.post("/subjects", status_code=201)
def add_subject(data: NameWrite, session: Db, _user: Admin):
    subject = Subject(name=data.name)
    session.add(subject)
    commit_change(session, "Бұл пән бұрыннан бар.")
    return {"id": subject.id}


def load_subject(session: Db, subject_id: int):
    subject = session.get(Subject, subject_id)
    if subject is None:
        raise HTTPException(404, "Пән табылмады.")
    return subject


@router.put("/subjects/{subject_id}")
def rename_subject(subject_id: int, data: NameWrite, session: Db, _user: Admin):
    subject = load_subject(session, subject_id)
    subject.name = data.name
    commit_change(session, "Бұл пән бұрыннан бар.")
    return {"id": subject.id}


@router.delete("/subjects/{subject_id}", status_code=204)
def remove_subject(subject_id: int, session: Db, _user: Admin):
    session.delete(load_subject(session, subject_id))
    commit_change(session, "Жарияланымдар бар пәнді жою мүмкін емес.")


@router.post("/groups", status_code=201)
def add_group(data: NameWrite, session: Db, _user: Admin):
    group = StudyGroup(name=data.name)
    session.add(group)
    commit_change(session, "Бұл топ бұрыннан бар.")
    return {"id": group.id}


@router.put("/users/{user_id}")
def assign_user(user_id: int, data: UserAssignment, session: Db, _user: Admin):
    user = session.get(User, user_id)
    if user is None:
        raise HTTPException(404, "Қолданушы табылмады.")
    if user.role == "admin":
        raise HTTPException(403, "Әкімшінің рөлін бұл жерден өзгерту мүмкін емес.")
    if data.group_id is not None:
        if data.role != "student" or session.get(StudyGroup, data.group_id) is None:
            raise HTTPException(422, "Топты тек студентке тағайындауға болады.")
    user.role = data.role
    user.group_id = data.group_id
    session.commit()
    return {"id": user.id, "role": user.role, "group_id": user.group_id}
