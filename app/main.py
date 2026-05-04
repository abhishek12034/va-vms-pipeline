from fastapi import FastAPI, Depends, Query, HTTPException
from sqlalchemy.orm import Session
from typing import List
from app.db.database import init_db, get_db, VAEvent
from app.schemas.events import VAEventResponse
from app.tcp.va_receiver import VADataReceiver
from app.tcp.vms_server import VMSTCPServer
import logging
import os

from app.utils import setup_logging

# --- Logger Setup ---
setup_logging()
logger = logging.getLogger("API")

# --- Application Instance ---
app = FastAPI(title="VA-VMS Event Pipeline Service")

# --- Configuration Validation ---
def get_env_var(name, default=None, required=True):
    value = os.getenv(name, default)
    if required and value is None:
        error_msg = f"CRITICAL CONFIG ERROR: Environment variable '{name}' is missing."
        logger.critical(error_msg)
        raise RuntimeError(error_msg)
    return value

# --- Configuration & Services ---
try:
    # VA Server details (where we RECEIVE data from).
    VA_HOST = get_env_var("VA_HOST")
    VA_PORT = int(get_env_var("VA_PORT"))
    SAVE_DIR = get_env_var("SAVE_DIR")
    VMS_HOST = get_env_var("VMS_HOST")
    VMS_PORT = int(get_env_var("VMS_PORT"))
    # VMS Performance parameters
    VMS_BATCH_SIZE = int(get_env_var("VMS_BATCH_SIZE"))
    VMS_THROTTLE_SLEEP = float(get_env_var("VMS_THROTTLE_SLEEP"))
    VMS_POLL_INTERVAL = float(get_env_var("VMS_POLL_INTERVAL"))

    # Initialize the two background engines:
    receiver = VADataReceiver(host=VA_HOST, port=VA_PORT, save_dir=SAVE_DIR)
    vms_server = VMSTCPServer(
        host=VMS_HOST, 
        port=VMS_PORT, 
        batch_size=VMS_BATCH_SIZE, 
        throttle_sleep=VMS_THROTTLE_SLEEP, 
        poll_interval=VMS_POLL_INTERVAL
    )
except Exception as e:
    logger.critical(f"Failed to initialize configuration: {e}")
    raise

@app.on_event("startup")
def startup_event():
    """
    Called when FastAPI starts.
    1. Sets up the MySQL database tables.
    2. Starts the background Thread for the VA Receiver.
    3. Starts the background Thread for the VMS TCP Server.
    """
    logger.info("Initializing database...")
    init_db()
    
    logger.info(f"Starting VA Data Receiver listening to {VA_HOST}:{VA_PORT}...")
    receiver.start()
    
    logger.info(f"Starting VMS TCP Server listening on {VMS_HOST}:{VMS_PORT}...")
    vms_server.start()

@app.on_event("shutdown")
def shutdown_event():
    """
    Called when you stop the application (Ctrl+C).
    Ensures all TCP connections are closed cleanly.
    """
    logger.info("Stopping VA Data Receiver...")
    receiver.stop()
    receiver.join(timeout=5)
    
    logger.info("Stopping VMS TCP Server...")
    vms_server.stop()
    vms_server.join(timeout=5)

# --- API Endpoints ---

@app.get("/health", tags=["Utilities"])
def health_check():
    """
    Monitoring endpoint to check if the background services are active.
    """
    return {
        "status": "healthy", 
        "receiver_connected": receiver.connected,
        "vms_clients_count": len(vms_server.clients),
        "va_server": f"{VA_HOST}:{VA_PORT}"
    }

@app.get("/events", response_model=List[VAEventResponse], tags=["Events"])
def get_events(
    skip: int = Query(0, ge=0), 
    limit: int = Query(100, ge=1, le=1000), 
    db: Session = Depends(get_db)
):
    """
    Fetches the history of events stored in the database.
    Order is newest first.
    """
    events = db.query(VAEvent).order_by(VAEvent.created_at.desc()).offset(skip).limit(limit).all()
    return events

@app.get("/events/{event_id}", response_model=VAEventResponse, tags=["Events"])
def get_event(event_id: int, db: Session = Depends(get_db)):
    """
    Fetches details of one specific event by its ID.
    """
    event = db.query(VAEvent).filter(VAEvent.id == event_id).first()
    if event is None:
        raise HTTPException(status_code=404, detail="Event not found")
    return event
