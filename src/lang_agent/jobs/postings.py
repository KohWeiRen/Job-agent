from pydantic import BaseModel, Field, ConfigDict
from datetime import datetime


class Posting(BaseModel):
    
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    
    source: str = Field(min_length=1)
    external_id: str = Field(min_length=1)
    company: str = Field(min_length=1)
    title: str = Field(min_length=1)
    description: str
    # salary: float | None = Field(default = None)
    updated_at: datetime | None = None
    url: str = Field(min_length=1)
    location: str | None = None
    
    @property
    def identity(self) -> str:
        return f"{self.source}:{self.external_id}"
    
    

