#!/usr/bin/env python3
"""VITRO: read the record a team of coding agents leaves behind and report what happened.

Implements specs/verifier/stage-1.md ... stage-4.md:
  vitro room <path>                      who took part, who spoke to whom, delivery, timing
  vitro repo <repository>                the room tied to the git history
  vitro page <repository> <out.html>     one self-contained page for a judge
  vitro keygen <directory>               ECDSA P-256 key pair for seals
  vitro seal ...                         fingerprint room + commit, sign, log in Rekor
  vitro seals <repository> [--online]    check every seal
  vitro duties <repository>              who approved what, self-approval, rejects acted on
  vitro attest <repository> <directory>  in-toto review attestations per accepted commit
  vitro verify <repository>              everything, one verdict: CLEAN / CHECK / SERIOUS

Reading choices where the specification leaves room are marked "READING:".
Only the standard library, plus `cryptography` for seals.
"""
from __future__ import annotations

import base64
import hashlib
import html
import json
import os
import re
import statistics
import subprocess
import sys
import urllib.request
from datetime import datetime, timezone

REQUIRED_TOP = ("exportedAt", "filters", "messages", "room", "scope")
REQUIRED_MSG = ("id", "insertedAt", "messageType", "content", "threadId", "metadata",
                "senderId", "senderType", "senderName")
MENTION = re.compile(r"@\[\[([0-9a-fA-F-]{8,})\]\]")
STAGE_MD = re.compile(r"stage-([1-4])\.md")
SERIOUS = {"unattributed_commit", "stage_order", "human_after_start", "seal_broken",
           "self_approved"}
REKOR = "https://rekor.sigstore.dev"
ACTIVITY_SLACK_S = 600
CARRY_SHARE = 0.9


class InputError(Exception):
    """The input could not be read: exit 2."""


# ---------- time helpers ----------

def parse_t(s: str | None) -> datetime | None:
    if not s:
        return None
    s = s.strip().replace("Z", "+00:00")
    try:
        d = datetime.fromisoformat(s)
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def fmt_t(d: datetime | None) -> str | None:
    if d is None:
        return None
    d = d.astimezone(timezone.utc)
    return d.strftime("%Y-%m-%dT%H:%M:%S.") + f"{d.microsecond // 1000:03d}Z"


def secs(a: datetime, b: datetime) -> float:
    return round((b - a).total_seconds(), 1)


# ---------- section 3: input ----------

def _load_json(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        raise InputError(f"{path}: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("messages"), list):
        raise InputError(f"{path}: no messages list")
    return data


def room_files(path: str) -> tuple[list[str], list[dict]]:
    """Return the files read and problems from section 3."""
    problems: list[dict] = []
    if os.path.isfile(path):
        return [path], problems
    single = os.path.join(path, "room.json")
    numbered = [os.path.join(path, f"room-{n}.json") for n in range(1, 5)
                if os.path.isfile(os.path.join(path, f"room-{n}.json"))]
    if os.path.isfile(single):
        if numbered:
            problems.append({"code": "both_room_forms",
                             "detail": "room.json and " + ", ".join(os.path.basename(p) for p in numbered)})
        return [single], problems
    if not numbered:
        raise InputError(f"{path}: no room.json or room-N.json")
    return numbered, problems


def load_rooms(path: str) -> tuple[list[dict], list[dict], list[dict]]:
    files, problems = room_files(path)
    docs = [_load_json(f) for f in files]
    seen: set[str] = set()
    merged: list[dict] = []
    for d in docs:
        batch = sorted(d["messages"], key=lambda m: str(m.get("insertedAt", "")))
        for m in batch:
            mid = m.get("id")
            if mid in seen:
                continue
            seen.add(mid)
            merged.append(m)
    return docs, merged, problems


# ---------- sections 4-6: the room report ----------

def _seat_maps(msgs: list[dict]) -> tuple[dict, dict]:
    seats: dict[str, dict] = {}
    humans: dict[str, dict] = {}
    for m in msgs:
        sid, kind = m.get("senderId"), m.get("senderType")
        book = seats if kind == "Agent" else humans if kind == "User" else None
        if book is None or sid is None:
            continue
        book.setdefault(sid, {"id": sid, "name": m.get("senderName") or sid, "msgs": []})["msgs"].append(m)
    return seats, humans


def _deliveries(msgs: list[dict], names: dict) -> tuple[dict, list[dict]]:
    addressed = ok = opened = 0
    lat: list[float] = []
    failures: list[dict] = []
    for m in msgs:
        ds = (m.get("metadata") or {}).get("deliveryStatus") if isinstance(m.get("metadata"), dict) else None
        if not isinstance(ds, dict):
            continue
        for to, st in ds.items():
            attempts = (st or {}).get("attempts") or []
            if not attempts:
                continue
            addressed += 1
            last = attempts[-1]
            if last.get("status") == "processing" and not last.get("completedAt") and (st or {}).get("deliveredAt"):
                # READING: delivered (deliveredAt set) but Band never recorded the turn's end.
                # That is not a failed delivery; it is counted as open.
                opened += 1
                continue
            if last.get("status") == "success":
                ok += 1
                a, b = parse_t(m.get("insertedAt")), parse_t(last.get("completedAt"))
                if a and b:
                    lat.append((b - a).total_seconds())
            else:
                failures.append({"message_id": m.get("id"), "to": names.get(to, to),
                                 "error": last.get("error")})
    failures.sort(key=lambda f: str(f["message_id"]))
    rep = {"addressed": addressed, "succeeded": ok, "failed": addressed - ok - opened, "open": opened,
           "median_seconds": round(statistics.median(lat), 1) if lat else None,
           "max_seconds": round(max(lat), 1) if lat else None,
           "failures": failures}
    return rep, failures


def room_report(docs: list[dict], msgs: list[dict], problems: list[dict]) -> dict:
    first = docs[0]
    for d in docs:
        missing = [k for k in REQUIRED_TOP if k not in d]
        if missing:
            problems.append({"code": "not_a_download", "detail": "top-level: " + ", ".join(missing)})
        if d.get("scope") not in (None, "full"):
            problems.append({"code": "filtered", "detail": f"scope {d.get('scope')}"})
    miss_keys = sorted({k for m in msgs for k in REQUIRED_MSG if k not in m})
    if miss_keys:
        problems.append({"code": "not_a_download", "detail": "message keys: " + ", ".join(miss_keys)})

    seats, humans = _seat_maps(msgs)
    names = {sid: s["name"] for sid, s in {**seats, **humans}.items()}
    by_type: dict[str, int] = {}
    for m in msgs:
        by_type[m.get("messageType")] = by_type.get(m.get("messageType"), 0) + 1

    seat_rows = []
    for s in seats.values():
        act = [parse_t(m.get("insertedAt")) for m in s["msgs"] if m.get("messageType") != "participant"]
        act = [a for a in act if a]
        seat_rows.append({"id": s["id"], "name": s["name"], "messages": len(s["msgs"]),
                          "spoke": sum(m.get("messageType") == "text" for m in s["msgs"]),
                          "first_activity": fmt_t(min(act)) if act else None,
                          "last_activity": fmt_t(max(act)) if act else None})
    seat_rows.sort(key=lambda r: (r["name"], r["id"]))

    human_rows = sorted(({"id": h["id"], "name": h["name"], "messages": len(h["msgs"])}
                         for h in humans.values()), key=lambda r: (r["name"], r["id"]))
    human_msgs = []
    for h in humans.values():
        for m in h["msgs"]:
            to = sorted({names.get(x, x) for x in MENTION.findall(m.get("content") or "") if x in seats})
            human_msgs.append({"id": m.get("id"), "at": fmt_t(parse_t(m.get("insertedAt"))),
                               "length": len(m.get("content") or ""), "to": to,
                               "_type": m.get("messageType")})
    human_msgs.sort(key=lambda r: (r["at"] or "", r["id"]))

    firsts = [parse_t(r["first_activity"]) for r in seat_rows if r["first_activity"]]
    lasts = [parse_t(r["last_activity"]) for r in seat_rows if r["last_activity"]]
    delivery = secs(min(firsts), max(lasts)) if firsts and lasts else None
    if len(docs) > 1:
        # READING: with per-stage rooms the kit adds up each room's span (participant guide,
        # "Record the room"), so delivery time is the sum of per-room spans.
        delivery = round(sum(_span(d["messages"]) for d in docs), 1)

    pairs: dict[tuple[str, str], int] = {}
    for s in seats.values():
        for m in s["msgs"]:
            if m.get("messageType") != "text":
                continue
            for to in set(MENTION.findall(m.get("content") or "")):
                if to in seats and to != s["id"]:
                    key = (s["name"], names[to])
                    pairs[key] = pairs.get(key, 0) + 1
    mentions = [{"from": a, "to": b, "count": c} for (a, b), c in sorted(pairs.items())]
    recip = sorted({tuple(sorted((a, b))) for (a, b) in pairs if (b, a) in pairs})

    deliveries, failures = _deliveries(msgs, names)
    if len(seats) < 3:
        problems.append({"code": "too_few_seats", "detail": f"{len(seats)} seats"})
    if not recip:
        problems.append({"code": "no_reciprocal_pair", "detail": "no two seats mention each other"})
    for f in failures:
        problems.append({"code": "delivery_failed", "detail": f"{f['message_id']} to {f['to']}"})

    return {
        "room": {"id": (first.get("room") or {}).get("id"), "title": (first.get("room") or {}).get("title")},
        "exported_at": first.get("exportedAt"),
        "scope": first.get("scope"),
        "messages": len(msgs),
        "by_type": dict(sorted(by_type.items(), key=lambda kv: str(kv[0]))),
        "seats": seat_rows,
        "humans": human_rows,
        "human_messages": [{k: v for k, v in r.items() if not k.startswith("_")} for r in human_msgs],
        "delivery_seconds": delivery,
        "mentions": mentions,
        "reciprocal_pairs": [list(p) for p in recip],
        "deliveries": deliveries,
        "problems": problems,
        "_human_full": human_msgs,
        "_rooms": [{"id": (d.get("room") or {}).get("id"), "title": (d.get("room") or {}).get("title"),
                    "span_seconds": _span(d["messages"])} for d in docs],
    }


def _span(msgs: list[dict]) -> float:
    act = [parse_t(m.get("insertedAt")) for m in msgs
           if m.get("senderType") == "Agent" and m.get("messageType") != "participant"]
    act = [a for a in act if a]
    return secs(min(act), max(act)) if act else 0.0


# ---------- section 7-8: the repository ----------

def git(repo: str, *args: str) -> str:
    res = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True,
                         encoding="utf-8", errors="replace")
    if res.returncode != 0:
        raise InputError(f"git {' '.join(args[:2])}: {res.stderr.strip()[:200]}")
    return res.stdout


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def _scope(repo: str) -> list[str] | None:
    # READING: `.vitro/scope.json` {"paths": [...]} limits which commits count, for a
    # repository that also carries the factory's own tooling and docs next to the result.
    p = os.path.join(repo, ".vitro", "scope.json")
    if os.path.isfile(p):
        with open(p, encoding="utf-8") as fh:
            return list(json.load(fh).get("paths") or [])
    return None


def commits_of(repo: str, seat_names: list[str]) -> list[dict]:
    ident_path = os.path.join(repo, ".vitro", "identities.json")
    idents = {}
    if os.path.isfile(ident_path):
        with open(ident_path, encoding="utf-8") as fh:
            idents = json.load(fh)
    by_norm = {_norm(n): n for n in seat_names}
    scope = _scope(repo)
    try:
        raw = git(repo, "log", "--no-merges", "--numstat", "--format=\x1e%H\x1f%cI\x1f%an\x1f%ae")
    except InputError:
        return []
    out = []
    for block in raw.split("\x1e")[1:]:
        head, *rest = block.strip("\n").split("\n")
        sha, at, an, ae = head.split("\x1f")
        files = added = deleted = 0
        paths = []
        for line in rest:
            parts = line.split("\t")
            if len(parts) != 3:
                continue
            files += 1
            paths.append(parts[2])
            added += int(parts[0]) if parts[0].isdigit() else 0
            deleted += int(parts[1]) if parts[1].isdigit() else 0
        if scope is not None and not any(p == s or p.startswith(s.rstrip("/") + "/") for p in paths for s in scope):
            continue
        seat = idents.get(ae) or idents.get(an) or by_norm.get(_norm(an))
        out.append({"sha": sha, "at": fmt_t(parse_t(at)), "author": an, "email": ae, "seat": seat,
                    "files": files, "added": added, "deleted": deleted, "_paths": paths})
    out.sort(key=lambda c: (c["at"] or "", c["sha"]))
    return out


def repo_report(repo: str) -> dict:
    docs, msgs, problems = load_rooms(repo)
    rep = room_report(docs, msgs, problems)
    seat_names = [s["name"] for s in rep["seats"]]
    commits = commits_of(repo, seat_names)
    share = []
    total_spoke = sum(s["spoke"] for s in rep["seats"]) or 0
    total_lines = sum(c["added"] + c["deleted"] for c in commits) or 0
    for s in rep["seats"]:
        mine = [c for c in commits if c["seat"] == s["name"]]
        share.append({"seat": s["name"], "spoke": s["spoke"], "commits": len(mine),
                      "lines": sum(c["added"] + c["deleted"] for c in mine)})
    share.sort(key=lambda r: r["seat"])

    material = {}
    for m in msgs:
        for n in set(STAGE_MD.findall(m.get("content") or "")):
            t = parse_t(m.get("insertedAt"))
            if t and (int(n) not in material or t < material[int(n)]):
                material[int(n)] = t
    stages = []
    for n in range(1, 5):
        folder = f"stage-{n}"
        if not os.path.isdir(os.path.join(repo, folder)):
            continue
        touching = [c for c in commits if any(p.startswith(folder + "/") for p in c["_paths"])]
        last = max((parse_t(c["at"]) for c in touching), default=None)
        nxt = material.get(n + 1)
        stages.append({"stage": n, "material_at": fmt_t(material.get(n)), "last_change": fmt_t(last),
                       "changed_after_next": bool(nxt and last and nxt < last)})

    seat_win = {s["name"]: (parse_t(s["first_activity"]), parse_t(s["last_activity"])) for s in rep["seats"]}
    for c in commits:
        if c["seat"] is None:
            problems.append({"code": "unattributed_commit", "detail": f"{c['sha'][:12]} {c['author']}"})
            continue
        first, last = seat_win.get(c["seat"], (None, None))
        at = parse_t(c["at"])
        if first and last and at and ((first - at).total_seconds() > ACTIVITY_SLACK_S or at > last):
            problems.append({"code": "outside_activity", "detail": f"{c['sha'][:12]} {c['seat']} at {c['at']}"})
    for r in share:
        if total_spoke and r["spoke"] / total_spoke >= CARRY_SHARE:
            problems.append({"code": "one_seat_carries", "detail": f"{r['seat']} spoke {r['spoke']} of {total_spoke}"})
        if total_lines and r["lines"] / total_lines >= CARRY_SHARE:
            problems.append({"code": "one_seat_carries", "detail": f"{r['seat']} wrote {r['lines']} of {total_lines} lines"})
    for s in stages:
        if s["changed_after_next"]:
            problems.append({"code": "stage_order", "detail": f"stage-{s['stage']} changed {s['last_change']} after stage-{s['stage'] + 1} material"})
    firsts = [parse_t(s["first_activity"]) for s in rep["seats"] if s["first_activity"]]
    start = min(firsts) if firsts else None
    for h in rep["_human_full"]:
        # READING: Band's "<name> joined the conversation" is a `participant` event, not a
        # message a human typed, so it is not a human message here (as for seat activity).
        if h["_type"] == "participant":
            continue
        at = parse_t(h["at"])
        m = next((x for x in msgs if x.get("id") == h["id"]), {})
        if start and at and at > start and not STAGE_MD.search(m.get("content") or ""):
            problems.append({"code": "human_after_start", "detail": f"{h['id']} at {h['at']}"})

    rep["commits"] = [{k: v for k, v in c.items() if not k.startswith("_")} for c in commits]
    rep["share"] = share
    rep["stages"] = stages
    rep["_msgs"] = msgs
    rep["_commits_full"] = commits
    return rep


# ---------- sections 10-13: seals ----------

def fingerprint(msgs: list[dict], upto_id: str) -> str | None:
    lines = []
    found = False
    for m in msgs:
        obj = {k: m.get(k) for k in ("id", "insertedAt", "messageType", "content", "senderId", "senderType", "threadId")}
        lines.append(json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False))
        if m.get("id") == upto_id:
            found = True
            break
    if not found:
        return None
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def _canon(obj: dict) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def keygen(directory: str) -> list[str]:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    os.makedirs(directory, exist_ok=True)
    key = ec.generate_private_key(ec.SECP256R1())
    priv = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption())
    pub = key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    kp, pp = os.path.join(directory, "seal.key"), os.path.join(directory, "seal.pub")
    with open(kp, "wb") as fh:
        fh.write(priv)
    os.chmod(kp, 0o600)
    with open(pp, "wb") as fh:
        fh.write(pub)
    return [kp, pp]


def _rekor_post(url: str, digest_hex: str, sig_b64: str, pub_pem: str) -> dict:
    body = {"apiVersion": "0.0.1", "kind": "hashedrekord", "spec": {
        "signature": {"content": sig_b64, "publicKey": {"content": base64.b64encode(pub_pem.encode()).decode()}},
        "data": {"hash": {"algorithm": "sha256", "value": digest_hex}}}}
    req = urllib.request.Request(url.rstrip("/") + "/api/v1/log/entries", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "Accept": "application/json"},
                                 method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read())
    except Exception as exc:  # the log refused or was unreachable: exit 2 per section 11
        raise InputError(f"transparency log refused the entry: {exc}") from exc
    uuid, entry = next(iter(data.items()))
    return {"url": url, "entry": uuid, "index": entry.get("logIndex"),
            "integrated_at": fmt_t(datetime.fromtimestamp(entry.get("integratedTime", 0), timezone.utc))}


def seal(a: dict) -> dict:
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    docs, msgs, _ = load_rooms(a["room"])
    fp = fingerprint(msgs, a["message"])
    if fp is None:
        raise InputError(f"message {a['message']} not in the room")
    commit = git(a["repo"], "rev-parse", "--verify", a["commit"] + "^{commit}").strip()
    tree = git(a["repo"], "rev-parse", commit + "^{tree}").strip()
    body = {"room_id": a["room_id"], "message_id": a["message"], "room_fingerprint": fp,
            "commit": commit, "tree": tree, "sealed_at": fmt_t(datetime.now(timezone.utc))}
    with open(a["key"], "rb") as fh:
        key = serialization.load_pem_private_key(fh.read(), password=None)
    payload = _canon(body)
    digest = hashlib.sha256(payload).hexdigest()
    sig = key.sign(payload, ec.ECDSA(hashes.SHA256()))
    pub = key.public_key().public_bytes(serialization.Encoding.PEM,
                                        serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    line = dict(body, signature=base64.b64encode(sig).decode(), public_key=pub)
    if a.get("log", REKOR) != "none":
        line["log"] = _rekor_post(a.get("log", REKOR), digest, line["signature"], pub)
    os.makedirs(os.path.join(a["repo"], ".vitro"), exist_ok=True)
    with open(os.path.join(a["repo"], ".vitro", "seals.jsonl"), "a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(line, ensure_ascii=False) + "\n")
    return line


def _rekor_get(url: str, uuid: str) -> dict | None:
    try:
        with urllib.request.urlopen(url.rstrip("/") + "/api/v1/log/entries/" + uuid, timeout=30) as resp:
            return next(iter(json.loads(resp.read()).values()))
    except Exception:
        return None


def check_seals(repo: str, msgs: list[dict], online: bool) -> tuple[list[dict], list[dict]]:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    path = os.path.join(repo, ".vitro", "seals.jsonl")
    if not os.path.isfile(path):
        return [], []
    by_id = {m.get("id"): m for m in msgs}
    rows, problems, prev, keys = [], [], None, set()
    with open(path, encoding="utf-8") as fh:
        lines = [ln for ln in fh.read().splitlines() if ln.strip()]
    for i, ln in enumerate(lines, 1):
        s = json.loads(ln)
        body = {k: s.get(k) for k in ("room_id", "message_id", "room_fingerprint", "commit", "tree", "sealed_at")}
        keys.add(s.get("public_key"))
        m = by_id.get(s.get("message_id"))
        checks = {"message": m is not None,
                  "fingerprint": m is not None and fingerprint(msgs, s["message_id"]) == s.get("room_fingerprint")}
        try:
            checks["commit"] = git(repo, "rev-parse", s["commit"] + "^{tree}").strip() == s.get("tree")
        except InputError:
            checks["commit"] = False
        try:
            pub = serialization.load_pem_public_key(s["public_key"].encode())
            pub.verify(base64.b64decode(s["signature"]), _canon(body), ec.ECDSA(hashes.SHA256()))
            checks["signature"] = True
        except (InvalidSignature, ValueError, KeyError, TypeError):
            checks["signature"] = False
        sa = parse_t(s.get("sealed_at"))
        checks["order"] = bool(sa and (prev is None or sa >= prev) and (m is None or sa >= parse_t(m.get("insertedAt"))))
        prev = sa or prev
        if online and s.get("log"):
            e = _rekor_get(s["log"]["url"], s["log"]["entry"])
            ok = False
            if e:
                spec = json.loads(base64.b64decode(e["body"]))["spec"]
                it = datetime.fromtimestamp(e.get("integratedTime", 0), timezone.utc)
                ok = (spec["signature"]["content"] == s["signature"]
                      and spec["data"]["hash"]["value"] == hashlib.sha256(_canon(body)).hexdigest()
                      and sa is not None and 0 <= (it - sa).total_seconds() <= 600)
            checks["log"] = ok
        else:
            checks["log"] = None
        good = all(v for v in checks.values() if v is not None)
        rows.append({"line": i, "message_id": s.get("message_id"), "commit": s.get("commit"),
                     "sealed_at": s.get("sealed_at"), "checks": checks, "ok": good})
        if not good:
            problems.append({"code": "seal_broken",
                             "detail": f"line {i}: " + ", ".join(k for k, v in checks.items() if v is False)})
    if len(keys) > 1:
        problems.append({"code": "same_key_required", "detail": f"{len(keys)} public keys"})
    return rows, problems


def seals_report(repo: str, online: bool) -> dict:
    rep = repo_report(repo)
    rows, probs = check_seals(repo, rep["_msgs"], online)
    rep["seals"] = rows
    rep["problems"].extend(probs)
    if rows:
        sealed = [r["commit"] for r in rows if r["ok"]]
        last_sealed_at = None
        for c in rep["_commits_full"]:
            if c["sha"] in sealed:
                last_sealed_at = c["at"]
        tail = [c for c in rep["_commits_full"] if last_sealed_at and c["at"] > last_sealed_at
                and any(p.startswith("stage-") for p in c["_paths"])]
        if tail:
            rep["problems"].append({"code": "unsealed_tail", "detail": f"{len(tail)} commits after the last sealed commit"})
    return rep


# ---------- sections 14-16: approvals ----------

def _verdict_words(repo: str) -> dict:
    p = os.path.join(repo, ".vitro", "verdicts.json")
    if os.path.isfile(p):
        with open(p, encoding="utf-8") as fh:
            d = json.load(fh)
        return {"accept": d.get("accept", ["ACCEPTED"]), "reject": d.get("reject", ["REJECTED"])}
    return {"accept": ["ACCEPTED"], "reject": ["REJECTED"]}


def _resolve(repo: str, short: str) -> str | None:
    res = subprocess.run(["git", "-C", repo, "rev-parse", "--disambiguate=" + short], capture_output=True, text=True)
    cands = [x for x in res.stdout.split() if x]
    cands = [c for c in cands if subprocess.run(["git", "-C", repo, "cat-file", "-t", c], capture_output=True,
                                                text=True).stdout.strip() == "commit"]
    return cands[0] if len(cands) == 1 else None


def duties_report(repo: str, online: bool = False) -> dict:
    rep = seals_report(repo, online)
    words = _verdict_words(repo)
    seat_ids = {s["id"]: s["name"] for s in rep["seats"]}
    sealed_ok = {r["commit"] for r in rep.get("seals", []) if r["ok"]}
    has_seals = os.path.isfile(os.path.join(repo, ".vitro", "seals.jsonl"))
    commit_seat = {c["sha"]: c["seat"] for c in rep["_commits_full"]}
    all_seat = _all_commit_seats(repo, [s["name"] for s in rep["seats"]])
    pat = {k: re.compile(r"(?<![A-Za-z])(" + "|".join(map(re.escape, v)) + r")\s+([0-9a-fA-F]{7,40})\b")
           for k, v in words.items()}
    found = []
    for m in rep["_msgs"]:
        if m.get("senderType") != "Agent" or m.get("messageType") != "text":
            continue
        for kind, rx in pat.items():
            for mm in rx.finditer(m.get("content") or ""):
                found.append({"message_id": m.get("id"), "at": fmt_t(parse_t(m.get("insertedAt"))),
                              "seat": seat_ids.get(m.get("senderId")), "kind": kind,
                              "commit": _resolve(repo, mm.group(2).lower())})
    found.sort(key=lambda v: (v["at"] or "", v["message_id"] or ""))
    prev_accept = None
    for i, v in enumerate(found):
        v["authors"] = []
        if v["commit"]:
            rng = [v["commit"]] + (["^" + prev_accept] if prev_accept else [])
            try:
                shas = git(repo, "rev-list", *rng).split()
            except InputError:
                shas = []
            v["authors"] = sorted({all_seat.get(s) for s in shas if all_seat.get(s)})
        v["self_approved"] = bool(v["kind"] == "accept" and v["seat"] in v["authors"]) if v["kind"] == "accept" else False
        if v["kind"] == "reject":
            nxt = next((w for w in found[i + 1:] if w["commit"] != v["commit"]), None)
            t0, t1 = parse_t(v["at"]), parse_t(nxt["at"]) if nxt else None
            v["changed_after_reject"] = any(
                c["seat"] in v["authors"] and parse_t(c["at"]) > t0 and (t1 is None or parse_t(c["at"]) < t1)
                for c in rep["_commits_full"]) if v["authors"] else False
            v["sealed"] = None
        else:
            v["changed_after_reject"] = None
            v["sealed"] = v["commit"] in sealed_ok if v["commit"] else False
            if v["commit"]:
                prev_accept = v["commit"]
        if v["kind"] == "accept" and v["self_approved"]:
            rep["problems"].append({"code": "self_approved", "detail": f"{v['message_id']} {v['seat']}"})
        if v["commit"] is None:
            rep["problems"].append({"code": "unknown_commit", "detail": f"{v['message_id']} {v['kind']}"})
        if v["kind"] == "reject" and v["changed_after_reject"] is False:
            rep["problems"].append({"code": "reject_ignored", "detail": f"{v['message_id']} {v['seat']}"})
        if v["kind"] == "accept" and has_seals and v["sealed"] is False:
            rep["problems"].append({"code": "unsealed_accept", "detail": f"{v['message_id']} {(v['commit'] or '')[:12]}"})
    rep["verdicts"] = [{k: v[k] for k in ("message_id", "at", "seat", "kind", "commit", "authors",
                                          "self_approved", "changed_after_reject", "sealed")} for v in found]
    _ = commit_seat
    return rep


def _all_commit_seats(repo: str, seat_names: list[str]) -> dict:
    """Seat of every commit in the history, scope ignored, for `authors`."""
    by_norm = {_norm(n): n for n in seat_names}
    out = {}
    try:
        raw = git(repo, "log", "--format=%H\x1f%an\x1f%ae")
    except InputError:
        return out
    for line in raw.splitlines():
        sha, an, _ae = line.split("\x1f")
        seat = by_norm.get(_norm(an))
        if seat:
            out[sha] = seat
    return out


def attest(repo: str, directory: str) -> list[str]:
    rep = duties_report(repo)
    os.makedirs(directory, exist_ok=True)
    seals = []
    sp = os.path.join(repo, ".vitro", "seals.jsonl")
    if os.path.isfile(sp):
        with open(sp, encoding="utf-8") as fh:
            seals = [json.loads(x) for x in fh if x.strip()]
    written = []
    name = os.path.basename(os.path.abspath(repo))
    for v in rep["verdicts"]:
        if v["kind"] != "accept" or not v["commit"]:
            continue
        doc = {"_type": "https://in-toto.io/Statement/v1",
               "subject": [{"name": name, "digest": {"gitCommit": v["commit"]}}],
               "predicateType": "https://in-toto.io/attestation/review/v0.1",
               "predicate": {"reviewer": v["seat"], "authors": v["authors"], "self_approved": v["self_approved"],
                             "room_id": rep["room"]["id"], "verdict_message_id": v["message_id"],
                             "verdict_at": v["at"], "room_fingerprint": fingerprint(rep["_msgs"], v["message_id"]),
                             "seal": next((s for s in seals if s.get("commit") == v["commit"]), None)}}
        p = os.path.join(directory, f"{v['commit']}.intoto.json")
        with open(p, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(doc, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        written.append(p)
    return sorted(written)


# ---------- verdict, page, CLI ----------

def overall(problems: list[dict]) -> str:
    if not problems:
        return "CLEAN"
    return "SERIOUS" if any(p["code"] in SERIOUS for p in problems) else "CHECK"


def public(rep: dict) -> dict:
    out = {k: v for k, v in rep.items() if not k.startswith("_")}
    out["problems"] = sorted(rep["problems"], key=lambda p: (p["code"], p["detail"]))
    return out


from vitro_page import render_page  # noqa: E402  (kept in its own file)


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__, file=sys.stderr)
        return 2
    cmd, args = argv[0], argv[1:]
    online = "--online" in args
    args = [a for a in args if a != "--online"]
    try:
        if cmd == "room":
            docs, msgs, probs = load_rooms(args[0])
            rep = room_report(docs, msgs, probs)
            print(json.dumps(public(rep), indent=2, ensure_ascii=False))
            return 1 if rep["problems"] else 0
        if cmd in ("repo", "seals", "duties"):
            rep = {"repo": repo_report, "seals": lambda r: seals_report(r, online),
                   "duties": lambda r: duties_report(r, online)}[cmd](args[0])
            print(json.dumps(public(rep), indent=2, ensure_ascii=False))
            return 1 if rep["problems"] else 0
        if cmd == "page":
            rep = duties_report(args[0], online)
            names = {s["id"]: s["name"] for s in rep["seats"]}
            by_seat: dict[str, list] = {}
            for m in rep["_msgs"]:
                if m.get("senderType") == "Agent" and m.get("messageType") == "text":
                    t = parse_t(m.get("insertedAt"))
                    if t:
                        by_seat.setdefault(names.get(m.get("senderId")), []).append(t)
            pub = public(rep)
            pub["_rooms_public"] = [f"{r['title']} ({(r['id'] or '')[:8]})" for r in rep["_rooms"]]
            title = args[2] if len(args) > 2 else "VITRO report"
            with open(args[1], "w", encoding="utf-8", newline="\n") as fh:
                fh.write(render_page(pub, overall(rep["problems"]), by_seat, title))
            print(args[1])
            return 1 if rep["problems"] else 0
        if cmd == "keygen":
            print("\n".join(keygen(args[0])))
            return 0
        if cmd == "seal":
            opts = dict(zip(args[0::2], args[1::2]))
            line = seal({"room_id": opts["--room-id"], "message": opts["--message"], "room": opts["--room"],
                         "repo": opts["--repo"], "commit": opts["--commit"], "key": opts["--key"],
                         "log": opts.get("--log", REKOR)})
            print(json.dumps(line, ensure_ascii=False))
            return 0
        if cmd == "attest":
            print("\n".join(attest(args[0], args[1])))
            return 0
        if cmd == "verify":
            rep = duties_report(args[0], online)
            p = public(rep)
            codes = sorted({x["code"] for x in p["problems"]})
            print(f"room      {len(p['seats'])} seats, {p['messages']} messages, {len(p['human_messages'])} human messages, delivery {p['delivery_seconds']} s")
            print(f"handoffs  {p['deliveries']['succeeded']}/{p['deliveries']['addressed']} delivered, median {p['deliveries']['median_seconds']} s")
            print(f"commits   {len(p['commits'])}, by seat: " + ", ".join(f"{s['seat']} {s['commits']}" for s in p["share"]))
            print("stages    " + ", ".join(f"{s['stage']}:{'out of order' if s['changed_after_next'] else 'in order'}" for s in p["stages"]))
            print(f"seals     {sum(s['ok'] for s in p['seals'])}/{len(p['seals'])} ok")
            acc = [v for v in p["verdicts"] if v["kind"] == "accept"]
            rej = [v for v in p["verdicts"] if v["kind"] == "reject"]
            print(f"verdicts  {len(acc)} accepted, {len(rej)} rejected, {sum(v['self_approved'] for v in acc)} self-approved")
            print(f"problems  {len(p['problems'])}" + (": " + ", ".join(codes) if codes else ""))
            v = overall(rep["problems"])
            print(v)
            return {"CLEAN": 0, "CHECK": 1, "SERIOUS": 3}[v]
    except InputError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except (IndexError, KeyError) as exc:
        print(f"usage error: {exc}", file=sys.stderr)
        return 2
    print(f"unknown command {cmd}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
