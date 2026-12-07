"""FastAPI application entry point."""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware

from app.api.bike import router as bike_router
from app.api.city import router as city_router
from app.api.gira import router as gira_router
from app.api.health import router as health_router
from app.api.info import router as info_router
from app.api.routes import router as routes_router
from app.api.segments import router as segments_router
from app.core.config import get_settings
from app.network.service import NetworkService

settings = get_settings()


VERSION = "0.3.0"


@asynccontextmanager
async def lifespan(app: FastAPI):
    # The network is loaded once from disk; it is never downloaded per request. If the profile's data have
    # not been built yet, the API still starts and the data endpoints answer 503 with the reason.
    try:
        app.state.network = NetworkService.from_files(settings)
        app.state.network_error = None
    except FileNotFoundError as exc:
        app.state.network = None
        app.state.network_error = str(exc)
    yield


app = FastAPI(title="SafePath test application", version=VERSION, lifespan=lifespan)

app.add_middleware(GZipMiddleware, minimum_size=2000)  # segment layers compress about 5-8x
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.api.cors_origins,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)

app.include_router(health_router, prefix="/api")
app.include_router(info_router, prefix="/api")
app.include_router(routes_router, prefix="/api")
app.include_router(segments_router, prefix="/api")
app.include_router(city_router, prefix="/api")
app.include_router(bike_router, prefix="/api")
app.include_router(gira_router, prefix="/api")
