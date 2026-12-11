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

