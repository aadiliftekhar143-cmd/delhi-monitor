"""python -m app.cli create-admin | load-sources <file.csv>"""
import csv
import getpass
import sys

from sqlalchemy import select

from . import auth
from .db import Session, Source, User, init_db
from .sources import KINDS


def create_admin():
    name, phone = input("नाम: ").strip(), auth.normal_phone(input("मोबाइल नंबर: "))
    pw = getpass.getpass("पासवर्ड (कम से कम 10 अक्षर): ")
    if len(phone) != 10 or not name:
        sys.exit("नाम और 10 अंकों का नंबर डालें")
    if auth.secret_problem("admin", pw):
        sys.exit(auth.secret_problem("admin", pw))
    with Session() as db:
        u = db.scalar(select(User).where(User.phone == phone)) or User(phone=phone)
        u.name, u.role, u.active, u.secret = name, "admin", True, auth.hash_secret(pw)
        db.add(u)
        db.commit()
    print("एडमिन बन गया")


def load_sources(path):
    with Session() as db, open(path, encoding="utf-8-sig", newline="") as f:
        n = 0
        for r in csv.DictReader(f):
            if r["kind"] in KINDS and not db.scalar(select(Source.id).where(Source.kind == r["kind"], Source.value == r["value"])):
                db.add(Source(kind=r["kind"], value=r["value"], label=r["label"], active=r["active"] == "1",
                              config={"mode": "upload", "pages": "1-6"} if r["kind"] == "epaper" else {}))
                n += 1
        db.commit()
    print(f"{n} सोर्स जुड़े")


if __name__ == "__main__":
    init_db()
    match sys.argv[1:]:
        case ["create-admin"]:
            create_admin()
        case ["load-sources", path]:
            load_sources(path)
        case _:
            print(__doc__)
