from sqlalchemy import Column, Integer, String, BigInteger, Float, DateTime, create_engine, LargeBinary, JSON, text
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker
import datetime
import os
import logging

logger = logging.getLogger("DB")

# --- Database Location ---
# Default to SQLite local file, but must be provided via DATABASE_URL env var.
DATABASE_URL = os.getenv("DATABASE_URL")
if not DATABASE_URL:
    raise RuntimeError("CRITICAL CONFIG ERROR: Environment variable 'DATABASE_URL' is missing.")

# Base class for our database models
Base = declarative_base()

class VAEvent(Base):
    """
    This class defines the table structure for storing Video Analytics (VA) events.
    Every field we receive from the TCP stream is mapped to a column here.
    """
    __tablename__ = "va_events"

    # Primary key for inner database referencing
    id = Column(Integer, primary_key=True, index=True)
    
    # --- EventOutput_v200 Fields (Core Header) ---
    vas_id = Column(String, index=True)      # ID of the Analytics Server
    channel_id = Column(Integer)             # Camera channel number
    app_id = Column(Integer)                 # Application/Algorithm ID
    event_id = Column(Integer)               # Specific event code
    num_zones = Column(Integer)              # Number of zones involved
    zone_ids = Column(String)                # List of zone IDs (stored as "1,2,3")
    clip_size = Column(Integer)              # Video clip size in bytes
    clip_name = Column(String)               # Name of the video clip
    instance_id = Column(BigInteger)         # Unique tracking instance
    start_timestamp = Column(BigInteger, index=True)     # Event start time
    end_timestamp = Column(BigInteger)       # Event end time
    event_priority = Column(Integer)         # Severity level
    object_info = Column(String)             # OCR text (like License Plate)
    event_msg = Column(String)               # Text message (e.g. "Wrong Way")
    event_action = Column(String)            # Action taken (e.g. "Alarm")
    result_flag = Column(Integer)            # Status flag
    object_property_1 = Column(Integer)      # Custom property (often Color)
    object_property_2 = Column(Integer)      # Custom property (often Vehicle Type)
    object_property_3 = Column(Integer)      # Custom property (often Speed Limit)
    object_property_4 = Column(Integer)      # Custom property (often Measured Speed)
    no_of_snaps = Column(Integer)            # Number of snapshots taken

    # --- Image & Forwarding Meta ---
    image_path = Column(String, nullable=True) # Path to the image file on disk
    sent_status = Column(Integer, default=0) # 0: PENDING, 1: SENT TO VMS, 2: FAILED
    sent_at = Column(DateTime, nullable=True)# Timestamp of when it was sent to VMS
    retry_count = Column(Integer, default=0) # Number of times this event was retried
    
    # --- JSON Metadata (Replaces redundant individual columns) ---
    event_info_json = Column(JSON, nullable=True)
    event_extra_data_json = Column(JSON, nullable=True)

    # Metadata for when the record was created in this DB
    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    is_corrupted = Column(Integer, default=0) # 0: NORMAL, 1: CORRUPTED (Missing Critical Fields)

# --- SQLAlchemy Engine Setup ---
# check_same_thread=False is needed for SQLite to work with FastAPI
engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

def init_db():
    """Create the database and tables if they don't exist yet."""
    try:
        Base.metadata.create_all(bind=engine)
        logger.info("Database tables verified/created.")
        # Enable WAL mode for high-concurrency (no loss during high throughput)
        with engine.connect() as conn:
            conn.execute(text("PRAGMA journal_mode=WAL"))
            try:
                # Add retry_count if upgrading an existing dataset
                conn.execute(text("ALTER TABLE va_events ADD COLUMN retry_count INTEGER DEFAULT 0"))
            except Exception:
                pass # column likely exists
            conn.commit()
            logger.info("Database WAL mode enabled.")
    except Exception as e:
        logger.error(f"Failed to initialize database: {e}", exc_info=True)
        raise

def get_db():
    """Dependency for FastAPI to provide a database session to API routes."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
