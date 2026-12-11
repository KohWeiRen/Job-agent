from psycopg.types.json import Jsonb

from .assessment import Assessment
from .postings import Posting


def insert_into_postings(connection, post: Posting):
    with connection.transaction():
        row = connection.execute("""INSERT INTO postings
                           (identity, source, company, title, url, location, description)
                           VALUES (%s, %s, %s, %s, %s, %s, %s)
                           ON CONFLICT (identity) DO NOTHING
                           RETURNING IDENTITY
                           """,(post.identity, 
                                post.source, 
                                post.company, 
                                post.title, post.url, 
                                post.location, 
                                post.description)).fetchone()
        return row is not None


def update_posting_status(connection,
                          identity: str,
                          status: str):
    with connection.transaction():
        connection.execute("""
                           UPDATE postings
                           SET status = %s
                           WHERE identity = %s
                           """,(status, identity))
        
        
def update_posting_assessment(connection,
                              identity: str,
                              status: str,
                              assessment: Assessment):
    with connection.transaction():
       connection.execute("""
                           UPDATE postings
                           SET status = %s, 
                           score = %s,
                           assessment = %s
                           WHERE identity = %s
                           """,(status, 
                                assessment.score, 
                                Jsonb(assessment.model_dump()), 
                                identity))



def postings_with_status(connection, statuses: list[str]) -> list[tuple[Posting, Assessment | None, str]]:
    """Every posting whose status is one of statuses, rebuilt as a Posting, with its saved
    assessment (None if it has none yet) and its status. Used to find unfinished work."""
    rows = connection.execute("""
                              SELECT identity, source, company, title, url, location, description,
                                     assessment, status
                              FROM postings
                              WHERE status = ANY(%s)
                              ORDER BY score DESC NULLS LAST, first_seen
                              """, (statuses,)).fetchall()
    found = []
    for identity, source, company, title, url, location, description, assessment, status in rows:
        external_id = identity.split(":", 1)[1]  # identity is "source:external_id"
        posting = Posting(source=source, external_id=external_id, company=company, title=title,
                          url=url, location=location, description=description)
        found.append((posting, Assessment.model_validate(assessment) if assessment else None, status))
    return found
