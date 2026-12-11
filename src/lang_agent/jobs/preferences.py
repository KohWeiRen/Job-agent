from .postings import Posting

# PREFERENCES
LOCATIONS = ["singapore", "us-", "us remote", "america", "united states", "australia", "eu", "germany", "poland", "spain", "france", "china"]
ROLE_WORDS = ["software", "forward", "machine learning", "engineer", "generative ai", "ai engineer", "associate", "junior"]
EXCLUDE = ["lead", "principal", "director", "head", "manager", "intern", "internship", "staff"]

def passes_filter(posting: Posting) -> bool:
    
    if posting.location is None: # no location given. instead of excluding, we just let AI decide
        return True
    
    title=posting.title.strip()
    location=posting.location.strip().lower()
    
    role_match = any(word.lower() in title.lower() for word in ROLE_WORDS)
    location_match = any(place.lower() in location.lower() for place in LOCATIONS)
    excluded_match = any(word.lower() in title.lower() for word in EXCLUDE)
    
    return role_match and location_match and not excluded_match