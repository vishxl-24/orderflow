"""OrderFlow Sentinel – FastAPI Application Entrypoint."""
from contextlib import asynccontextmanager
import os
from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

load_dotenv()

from app.database import create_tables
from app.seed.demo_data import seed_database
from app.api import (
    dashboard,
    orders,
    incidents,
    recovery,
    approvals,
    simulation,
    services,
    audit,
    policies,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    create_tables()
    seed_database()
    yield


app = FastAPI(
    title="OrderFlow Sentinel API",
    description="AI-Powered Self-Healing for Order & API Failures",
    version="1.0.0",
    lifespan=lifespan,
)

configured_origins = os.getenv("FRONTEND_ORIGINS")
allowed_origins = (
    [origin.strip().rstrip("/") for origin in configured_origins.split(",") if origin.strip()]
    if configured_origins is not None
    else ["http://localhost:5173", "http://127.0.0.1:5173"]
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health_check():
    return {"status": "healthy", "service": "orderflow-sentinel-api"}


app.include_router(dashboard.router, prefix="/api")
app.include_router(orders.router, prefix="/api")
app.include_router(incidents.router, prefix="/api")
app.include_router(recovery.router, prefix="/api")
app.include_router(approvals.router, prefix="/api")
app.include_router(simulation.router, prefix="/api")
app.include_router(services.router, prefix="/api")
app.include_router(audit.router, prefix="/api")
app.include_router(policies.router, prefix="/api")
