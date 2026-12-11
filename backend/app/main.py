"""OrderFlow Sentinel – FastAPI Application Entrypoint."""
from contextlib import asynccontextmanager
from pathlib import Path
from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

BACKEND_DIR = Path(__file__).resolve().parents[1]
load_dotenv(BACKEND_DIR / ".env")

from app.database import SessionLocal, create_tables
from app.seed.demo_data import seed_database
from app.telecom.resolutions import telecom_runtime
from app.api import (
    dashboard,
    orders,
    incidents,
    recovery,
    approvals,
    investigations,
    simulation,
    services,
    audit,
    policies,
    telecom,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    create_tables()
    seed_database()
    db = SessionLocal()
    try:
        telecom_runtime.hydrate_from_db(db)
    finally:
        db.close()
    yield


app = FastAPI(
    title="OrderFlow Sentinel API",
    description="AI-Powered Self-Healing for Order & API Failures",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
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
app.include_router(investigations.router, prefix="/api")
app.include_router(simulation.router, prefix="/api")
app.include_router(services.router, prefix="/api")
app.include_router(audit.router, prefix="/api")
app.include_router(policies.router, prefix="/api")
app.include_router(telecom.router, prefix="/api")
