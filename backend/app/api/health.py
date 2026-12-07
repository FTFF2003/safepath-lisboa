from fastapi import APIRouter, Request

from app.core.config import get_settings
from app.schemas.health import HealthResponse

router = APIRouter()


@router.get("/health", response_model=HealthResponse)
def health(request: Request) -> HealthResponse:
    from app.main import VERSION

    settings = get_settings()
    graph_path = settings.resolve(settings.network.graph_file)
    return HealthResponse(
        status="ok",
        version=VERSION,
        profile=settings.profile,
        study_area=settings.study_area.place_name,
        network_available=graph_path.exists(),
        network_loaded=getattr(request.app.state, "network", None) is not None,
    )
