from pydantic import BaseModel


class HealthResponse(BaseModel):
    status: str
    version: str
    profile: str
    study_area: str
    network_available: bool  # graph file exists for this profile
    network_loaded: bool = False  # the API loaded it at startup
