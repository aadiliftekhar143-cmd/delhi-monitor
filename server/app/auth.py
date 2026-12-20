import hashlib
import hmac
import re
import secrets
import time
from collections import defaultdict
from datetime import timedelta

from .db import Login, User, utcnow

_fails = defaultdict(list)


def normal_phone(p):
    d = re.sub(r"\D", "", p or "")
    return d[-10:] if len(d) >= 10 else d


def hash_secret(s):
    salt = secrets.token_bytes(16)
    return salt.hex() + ":" + hashlib.scrypt(s.encode(), salt=salt, n=2**14, r=8, p=1).hex()


def check_secret(s, stored):
    salt, want = stored.split(":")
    return hmac.compare_digest(hashlib.scrypt(s.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1).hex(), want)


DUMMY = hash_secret(secrets.token_hex(8))


def secret_problem(role, s):
    if role == "admin":
        return "" if len(s) >= 10 else "एडमिन का पासवर्ड कम से कम 10 अक्षर का रखें"
    return "" if re.fullmatch(r"\d{6}", s) else "PIN 6 अंकों का रखें"


def blocked(key, limit, window=900):
    now = time.time()
    _fails[key] = [t for t in _fails[key] if now - t < window]
    return len(_fails[key]) >= limit


def login(db, phone, secret, ip):
    """-> (token, user) or (None, reason)"""
    phone = normal_phone(phone)
    pair, alone = (phone, ip), (phone, None)
    if blocked(pair, 5) or blocked(alone, 25):
        return None, "बहुत बार गलत डाला गया। 15 मिनट बाद कोशिश करें।"
    user = db.query(User).filter_by(phone=phone, active=True).first()
    if not check_secret(secret or "", user.secret if user else DUMMY) or not user:
        _fails[pair].append(time.time())
        _fails[alone].append(time.time())
        return None, "नंबर या PIN गलत है"
    _fails.pop(pair, None)
    token = secrets.token_urlsafe(32)
    db.add(Login(token_hash=hashlib.sha256(token.encode()).hexdigest(), user_id=user.id,
                 expires=utcnow() + timedelta(days=60)))
    db.commit()
    return token, user


def user_for(db, token):
    row = db.get(Login, hashlib.sha256((token or "").encode()).hexdigest())
    if not row or row.expires < utcnow():
        return None
    user = db.get(User, row.user_id)
    return user if user and user.active else None


def logout(db, token):
    row = db.get(Login, hashlib.sha256((token or "").encode()).hexdigest())
    if row:
        db.delete(row)
        db.commit()
