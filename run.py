import uvicorn
import os
from dotenv import load_dotenv

if __name__ == "__main__":
    # --- Step 1: Initialize Environment ---
    # Load configuration from .env file if it exists (e.g., database URLs, port overrides)
    load_dotenv()
    
    # --- Step 2: Launch Application ---
    # We use Uvicorn to run our FastAPI application.
    # "app.main:app" -> Look in folder 'app', file 'main.py', for an object named 'app'.
    # host -> Mandatory: No default like 0.0.0.0
    # port -> Mandatory: No default like 8088
    API_HOST = os.environ.get("API_HOST")
    API_PORT_RAW = os.environ.get("API_PORT")
    
    if not API_HOST or not API_PORT_RAW:
        raise RuntimeError("CRITICAL ERROR: API_HOST and API_PORT must be set in environment variables.")
        
    API_PORT = int(API_PORT_RAW)
    RELOAD = os.getenv("API_RELOAD", "False").lower() == "true"

    uvicorn.run(
        "app.main:app", 
        host=API_HOST, 
        port=API_PORT, 
        reload=RELOAD,
        log_level="info"
    )
