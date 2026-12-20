import os
import tempfile

_tmp = tempfile.mkdtemp()
os.environ.setdefault("DATABASE_URL", f"sqlite:///{_tmp}/t.db")
os.environ.update(DATA_DIR=_tmp + "/data", COOKIE_SECURE="0", DEMO="0", X_BEARER_TOKEN="t", YOUTUBE_API_KEY="t",
                  SERPER_API_KEY="t", APIFY_TOKEN="t", ANTHROPIC_API_KEY="t")
import pytest  # noqa: E402

from app import auth, db as d  # noqa: E402


@pytest.fixture
def db():
    d.Base.metadata.drop_all(d.engine)
    d.init_db()
    auth._fails.clear()
    with d.Session() as s:
        yield s


@pytest.fixture
def team(db):
    people = [d.User(name=n, phone=f"900000000{i}", role=r, secret=auth.hash_secret(p)) for i, (n, r, p) in enumerate(
        [("मालिक", "admin", "lambapassword"), ("अमित", "staff", "111111"), ("बीना", "staff", "222222"), ("चंदन", "staff", "333333")])]
    db.add_all(people)
    db.flush()
    d.set_setting(db, "default_order", [p.id for p in people[1:]])
    db.commit()
    return people
