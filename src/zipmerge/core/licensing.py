"""Offline PaidPlan product-v3 checks. No login, registration or file access."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field

from ..platform.cng import public_key, verify_p256
from .updates import PRODUCT

_UUID = re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")
_DIGEST = re.compile(r"[a-f0-9]{64}")
_MAX_INT = (1 << 53) - 1


def _integer(value, low=1, high=_MAX_INT):
    return type(value) is int and low <= value <= high


@dataclass(frozen=True)
class LicensePolicy:
    public_blob: str = field(repr=False)
    version: str
    paid_hours: int
    trial_days: int
    trial_hours: int
    enterprise: bool
    enterprise_seats: int
    enterprise_hours: int

    def __post_init__(self):
        if not (re.fullmatch(r"[1-9][0-9]{0,5}\.x", self.version)
                and _integer(self.paid_hours, 1, 8760) and _integer(self.trial_days, 0, 365)
                and _integer(self.trial_hours, 1, 8760) and type(self.enterprise) is bool
                and _integer(self.enterprise_seats, 1, 100) and _integer(self.enterprise_hours, 1, 720)):
            raise ValueError("Invalid license policy")
        with public_key(self.public_blob):
            pass

    def device_digest(self, system_id: bytes) -> str:
        if not isinstance(system_id, bytes) or not system_id:
            raise ValueError("Missing device identity")
        prefix = f"Meidios/{PRODUCT}/{self.version}/device/".encode()
        return hashlib.sha256(prefix + system_id).hexdigest()


@dataclass(frozen=True, repr=False)
class Binding:
    kind: str
    subject: str
    id: str
    registration: str


@dataclass(frozen=True)
class Grant:
    binding: Binding = field(repr=False)
    issued: int
    until: int
    ends: int | None
    seats: int

    def offline_status(self, now: int, latest: int, elapsed: int = 0) -> tuple[str, int]:
        """Use the persisted time floor plus elapsed seconds since loading it."""
        if not (_integer(now) and _integer(latest, self.issued) and _integer(elapsed, 0)):
            raise ValueError("Invalid lease clock")
        effective = max(now, latest + elapsed)
        if now + 300 < effective:
            return "clock", effective
        return ("expired" if effective >= self.until else "valid"), effective


def _unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("Duplicate grant field")
    return data


def verify_grant(envelope: dict, policy: LicensePolicy, device: str, *, expected: Binding | None = None) -> Grant:
    """Verify original payload bytes before trusting claims. Expiry is checked separately."""
    if not isinstance(envelope, dict):
        raise ValueError("Invalid grant")
    payload, signature = envelope.get("payload"), envelope.get("signature")
    if not (isinstance(payload, str) and len(payload) <= 4096 and len(payload.encode()) <= 4096
            and isinstance(signature, str) and re.fullmatch("[a-f0-9]{128}", signature)):
        raise ValueError("Invalid grant envelope")
    verify_p256(policy.public_blob, payload.encode(), bytes.fromhex(signature))
    data = json.loads(payload, object_pairs_hook=_unique)
    if not isinstance(data, dict):
        raise ValueError("Invalid grant payload")
    if not (data.get("issuer") == f"meidios/{PRODUCT}-v3" and data.get("product") == PRODUCT
            and data.get("version") == policy.version and data.get("device") == device
            and all(isinstance(data.get(k), str) and pattern.fullmatch(data[k])
                    for k, pattern in (("id", _UUID), ("registration", _UUID),
                                       ("subject", _DIGEST), ("device", _DIGEST)))):
        raise ValueError("Invalid entitlement binding")
    kind = data.get("kind")
    binding = Binding(kind, data["subject"], data["id"], data["registration"])
    if expected is not None and binding != expected:
        raise ValueError("Unexpected registration")
    issued, until, ends, seats = (data.get(k) for k in ("issued", "until", "ends", "seats"))
    if not (_integer(issued) and _integer(until, issued + 1) and _integer(seats, 1, 100)):
        raise ValueError("Invalid grant limits")
    if kind == "paid":
        if "ends" in data or until != issued + policy.paid_hours * 3600:
            raise ValueError("Invalid paid lease")
    else:
        if kind == "trial":
            days, hours, count = policy.trial_days, policy.trial_hours, 1
        elif kind == "enterprise" and policy.enterprise:
            days, hours, count = 30, policy.enterprise_hours, policy.enterprise_seats
        else:
            raise ValueError("Unsupported entitlement")
        if (seats != count or not _integer(ends, issued + 1, issued + days * 86400)
                or until != min(ends, issued + hours * 3600)):
            raise ValueError("Invalid limited lease")
    return Grant(binding, issued, until, ends, seats)
