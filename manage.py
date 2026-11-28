import argparse
from datetime import timedelta
from getpass import getpass
from secrets import token_urlsafe
from uuid import uuid4

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.auth import hash_password
from app.database import DATA_DIR, UPLOAD_DIR, engine, init_db
from app.models import Attachment, Material, StudyGroup, Subject, User
from app.publications import now
from app.schemas import Registration


ACCESS_FILE = DATA_DIR / "demo-access.txt"


def create_admin(email: str, name: str):
    password = getpass("New password: ")
    if password != getpass("Repeat password: "):
        raise SystemExit("Passwords do not match.")
    data = Registration(full_name=name, email=email, password=password)
    with Session(engine) as session:
        address = str(data.email).casefold()
        if session.scalar(select(User.id).where(User.email == address)) is not None:
            raise SystemExit("This email already has an account.")
        session.add(User(
            full_name=data.full_name, email=address, role="admin",
            password_hash=hash_password(password),
        ))
        session.commit()
    print("Administrator created.")


def demo(if_empty: bool = False):
    accounts = [
        ("student", "Айдана Сейіт", "student@oqu.test"),
        ("teacher", "Данияр Әбіл", "teacher@oqu.test"),
        ("admin", "Портал әкімшісі", "admin@oqu.test"),
    ]
    passwords = {role: token_urlsafe(12) for role, _, _ in accounts}
    created_files = []
    with Session(engine) as session:
        session.execute(text("BEGIN IMMEDIATE"))
        if any(session.scalar(select(model.id).limit(1)) is not None for model in (User, Subject, StudyGroup)):
            if ACCESS_FILE.exists():
                print(ACCESS_FILE)
                return
            if if_empty:
                return
            raise SystemExit("Demo setup requires a new database.")
        group = StudyGroup(name="ИС-241")
        other_group = StudyGroup(name="ИС-242")
        subjects = [Subject(name=name) for name in ("Веб бағдарламалау", "Деректер қоры", "Бағдарламалау негіздері")]
        users = {}
        for role, name, address in accounts:
            users[role] = User(
                full_name=name, email=address, role=role, password_hash=hash_password(passwords[role]),
                group=group if role == "student" else None,
            )
        session.add_all([group, other_group, *subjects, *users.values()])
        session.flush()
        samples = [
            (0, "Хабарландыру: зертханалық жұмыс", "Келесі сабаққа FastAPI маршруты мен жауап үлгісін дайындаңыз. Сабақта сұраныс параметрлері мен деректерді тексеруді қарастырамыз.", "announcement", "published", group.id, None),
            (1, "SQL сұраныстары бойынша тәжірибе", "Сүзгілеу, сұрыптау және кестелерді біріктіру бойынша тапсырмалар. Тапсырманы орындамас бұрын мысалдарды оқып шығыңыз.", "practice", "published", None, None),
            (0, "FastAPI-ге кіріспе", "HTTP әдістері, маршруттар және Swagger UI. Тіркелген қысқаша жазбада алғашқы эндпоинттің мысалы берілген.", "lecture", "published", None, None),
            (2, "Айданаға арналған кеңес", "Алдыңғы жұмыстағы функцияны екі бөлікке бөліп, бос тізім жағдайын тексеріп көріңіз.", "announcement", "published", None, users["student"].id),
            (2, "Тізімдермен жұмыс", "Тізімді сүзу және нәтижені жаңа тізімге жазу бойынша жаттығулар.", "guide", "published", None, None),
            (1, "ИС-242 тобына арналған хабарландыру", "Осы аптадағы кеңеске реляциялық модельдің нобайын дайындаңыз.", "announcement", "published", other_group.id, None),
            (0, "Келесі зертханалық сабақтың жоспары", "Студенттерге арналған сабақ жоспары. Жазба әкімшінің тексеруіне жіберілді.", "announcement", "pending", None, None),
        ]
        try:
            for index, (subject, title, description, kind, state, group_id, recipient_id) in enumerate(samples):
                timestamp = now() - timedelta(days=index)
                material = Material(
                    subject_id=subjects[subject].id, author_id=users["teacher"].id,
                    title=title, description=description, kind=kind, group_id=group_id, recipient_id=recipient_id,
                    status="published" if state == "published" else "draft", created_at=timestamp,
                    published_at=timestamp if state == "published" else None,
                    submitted_at=timestamp if state == "pending" else None,
                )
                session.add(material)
                if kind != "announcement":
                    filename, content = {
                        "practice": ("SQL тапсырмалары.txt", "1. SELECT сұранысын жазыңыз.\n2. WHERE арқылы нәтижелерді сүзіңіз.\n3. Екі кестені JOIN арқылы біріктіріңіз.\n"),
                        "lecture": ("FastAPI конспектісі.txt", "FastAPI\n\nGET маршруты деректерді оқуға арналған.\n@app.get('/health')\ndef health():\n    return {'ok': True}\n"),
                        "guide": ("Тізімдер.txt", "1. Сандар тізімін жасаңыз.\n2. Жұп сандарды жаңа тізімге жазыңыз.\n3. Бос тізімді тексеріңіз.\n"),
                    }[kind]
                    contents = content.encode("utf-8")
                    storage_key = uuid4().hex
                    path = UPLOAD_DIR / storage_key
                    path.write_bytes(contents)
                    created_files.append(path)
                    material.attachments.append(Attachment(
                        original_name=filename, storage_key=storage_key,
                        size_bytes=len(contents), content_type="application/octet-stream",
                    ))
            with ACCESS_FILE.open("w", encoding="utf-8") as access:
                created_files.append(ACCESS_FILE)
                access.write("Oqu Portal | Local demo accounts\n\n")
                for role, _, email in accounts:
                    access.write(f"{role}: {email} / {passwords[role]}\n")
            session.commit()
        except Exception:
            for path in created_files:
                path.unlink(missing_ok=True)
            raise
    print(ACCESS_FILE)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    demo_command = commands.add_parser("demo", help="Create sample content and all three roles in an empty database")
    demo_command.add_argument("--if-empty", action="store_true", help="Skip an existing installation")
    admin = commands.add_parser("admin", help="Create an administrator")
    admin.add_argument("--email", required=True)
    admin.add_argument("--name", required=True)
    args = parser.parse_args()
    init_db()
    if args.command == "demo":
        demo(args.if_empty)
    else:
        create_admin(args.email, args.name)
