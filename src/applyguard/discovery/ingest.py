import hashlib

from applyguard.discovery.boards import Opening
from applyguard.memory.db import Database


def content_hash(opening: Opening) -> str:
    payload = "\x1f".join([opening.title, opening.location, opening.url, opening.jd_text])
    return hashlib.sha256(payload.encode()).hexdigest()


def upsert_company(db: Database, company_id: str, name: str, board: str, slug: str) -> None:
    with db.connect() as connection:
        connection.execute(
            "INSERT INTO companies(company_id,name,board,board_slug,enabled) VALUES(?,?,?,?,1) "
            "ON CONFLICT(company_id) DO UPDATE SET name=excluded.name,board=excluded.board,board_slug=excluded.board_slug",
            (company_id, name, board, slug),
        )


def upsert_openings(db: Database, company_id: str, openings: list[Opening]) -> dict[str, int]:
    """Insert or update openings without duplicating stable external IDs."""
    inserted = updated = unchanged = 0
    with db.connect() as connection:
        for opening in openings:
            digest = content_hash(opening)
            existing = connection.execute(
                "SELECT content_hash FROM job_openings WHERE company_id=? AND external_id=?",
                (company_id, opening.external_id),
            ).fetchone()
            if not existing:
                connection.execute(
                    "INSERT INTO job_openings(company_id,external_id,title,location,url,posted_at,content_hash,jd_text,filter_status) VALUES(?,?,?,?,?,?,?,?,?)",
                    (
                        company_id,
                        opening.external_id,
                        opening.title,
                        opening.location,
                        opening.url,
                        opening.posted_at.isoformat() if opening.posted_at else None,
                        digest,
                        opening.jd_text,
                        "rejected_rules",
                    ),
                )
                inserted += 1
            elif existing[0] != digest:
                connection.execute(
                    "UPDATE job_openings SET title=?,location=?,url=?,posted_at=?,content_hash=?,jd_text=? WHERE company_id=? AND external_id=?",
                    (
                        opening.title,
                        opening.location,
                        opening.url,
                        opening.posted_at.isoformat() if opening.posted_at else None,
                        digest,
                        opening.jd_text,
                        company_id,
                        opening.external_id,
                    ),
                )
                updated += 1
            else:
                unchanged += 1
    return {"inserted": inserted, "updated": updated, "unchanged": unchanged}
